"""B7 dev-only dry-run capacity planner, dual-quota calculator and GATE-A report builder."""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_CONFIG = _REPOSITORY_ROOT / "configs" / "capacity_pilot_models.yaml"


class CapacityPilotContractError(ValueError):
    """Raised when a pilot, model matrix, quota or gate guard is invalid."""


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[lower])
    weight = position - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def _as_bool(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if value == "true":
        return True
    if value == "false":
        return False
    raise CapacityPilotContractError(f"{label} must be boolean")


def load_model_profiles(path: Path | str | None = None) -> dict[str, Any]:
    config_path = Path(path) if path is not None else _DEFAULT_CONFIG
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise CapacityPilotContractError(f"Cannot load capacity model config: {exc}") from exc
    if not isinstance(config, dict) or not isinstance(config.get("models"), dict):
        raise CapacityPilotContractError("Capacity model config must contain a models mapping")
    return config["models"]


def _validate_models(
    profiles: Mapping[str, Any], environment: Mapping[str, str] | None = None
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    env = dict(os.environ if environment is None else environment)
    formal: dict[str, dict[str, Any]] = {}
    excluded: dict[str, dict[str, Any]] = {}
    for name, raw in profiles.items():
        if not isinstance(raw, Mapping):
            raise CapacityPilotContractError(f"model profile {name!r} must be a mapping")
        profile = dict(raw)
        family = profile.get("family")
        if family not in {"api", "agent"}:
            raise CapacityPilotContractError(f"model profile {name!r} family must be api or agent")
        model_id = profile.get("model_id")
        if not model_id and profile.get("model_id_env"):
            model_id = env.get(str(profile["model_id_env"]), "")
        if not isinstance(model_id, str) or not model_id.strip():
            raise CapacityPilotContractError(f"model profile {name!r} exact model_id is not configured")
        profile["model_id"] = model_id.strip()
        for field in ("max_input_tokens", "max_output_tokens"):
            value = profile.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise CapacityPilotContractError(f"{name}.{field} must be a positive integer")
        if profile.get("include_in_formal_benchmark") is True:
            formal[name] = profile
        elif profile.get("include_in_formal_benchmark") is False:
            excluded[name] = profile
        else:
            raise CapacityPilotContractError(f"{name}.include_in_formal_benchmark must be boolean")
    api_count = sum(profile["family"] == "api" for profile in formal.values())
    agent_count = sum(profile["family"] == "agent" for profile in formal.values())
    if api_count != 3 or agent_count != 2:
        raise CapacityPilotContractError("Formal Plan A/B requires exactly three API and two agent model profiles")
    if "scnet_max" not in excluded:
        raise CapacityPilotContractError("scnet_max must be explicitly excluded from formal benchmark cells")
    return formal, excluded


def build_dry_run_pilot_plan(
    dev_tasks: Iterable[Mapping[str, Any]],
    model_profiles: Mapping[str, Any],
    *,
    environment: Mapping[str, str] | None = None,
    groups: tuple[str, ...] = ("G2", "G3", "G4"),
    formal_n: int = 80,
    plan_b_joint_subset_n: int = 32,
    n_a: int = 10,
    n_r: int = 8,
) -> dict[str, Any]:
    """Create a non-executing pilot plan; no transport, quota, or provider call is performed."""
    tasks = [dict(row) for row in dev_tasks]
    if not 8 <= len(tasks) <= 10:
        raise CapacityPilotContractError("B7 dev pilot must contain 8..10 tasks")
    if formal_n != 80:
        raise CapacityPilotContractError("B7 dev pilot cannot launch or redefine the formal N=80 matrix")
    if not 24 <= plan_b_joint_subset_n <= 40:
        raise CapacityPilotContractError("Plan B joint subset must be within 24..40")
    if n_a != 10 or n_r != 8:
        raise CapacityPilotContractError("Frozen mechanism ablations require n_a=10 and n_r=8")
    if tuple(groups) != ("G2", "G3", "G4"):
        raise CapacityPilotContractError("Formal model matrix groups must be exactly G2, G3, G4")
    seen: set[str] = set()
    case_ids: list[str] = []
    for row in tasks:
        case_id = row.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip() or case_id in seen:
            raise CapacityPilotContractError("dev pilot case_id values must be unique and non-empty")
        seen.add(case_id)
        if _as_bool(row.get("is_holdout16"), f"{case_id}.is_holdout16"):
            raise CapacityPilotContractError(f"Historical Holdout case {case_id!r} is forbidden in dev pilot")
        if row.get("split_role") not in {None, "DEV_PILOT"}:
            raise CapacityPilotContractError(f"{case_id!r} is not marked DEV_PILOT")
        for field in ("input_variant_id", "input_hash", "cluster_id"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise CapacityPilotContractError(f"{case_id!r} missing {field}")
        case_ids.append(case_id)

    formal, excluded = _validate_models(model_profiles, environment)
    model_cells = []
    for name, profile in sorted(formal.items()):
        for group in groups:
            model_cells.append({
                "model_profile": name,
                "model_id": profile["model_id"],
                "family": profile["family"],
                "group_id": group,
                "dev_task_count": len(tasks),
                "estimated_upper_bound_tokens": len(tasks)
                * (profile["max_input_tokens"] + profile["max_output_tokens"]),
                "gateway_mode": "B5_BOUNDED_RETRIEVAL" if group in {"G2", "G3"} else "RETRIEVAL_FORBIDDEN",
            })
    plan_a_logical_tasks = 15 * formal_n + 5 * n_a + 10 * n_r
    plan_b_logical_tasks = (
        9 * formal_n + 6 * plan_b_joint_subset_n + 5 * n_a + 10 * n_r
    )
    return {
        "schema_version": "1.0",
        "plan_status": "DRY_RUN_ONLY",
        "live_execution_status": "WAITING_PI_CONFIRMATION",
        "live_api_calls_made": 0,
        "quota_spent": False,
        "case_ids": sorted(case_ids),
        "case_count": len(case_ids),
        "holdout_case_ids": [],
        "formal_models": {
            name: {
                "model_id": profile["model_id"],
                "family": profile["family"],
                "include_in_formal_benchmark": True,
            }
            for name, profile in sorted(formal.items())
        },
        "excluded_models": {
            name: {
                "model_id": profile["model_id"],
                "family": profile["family"],
                "include_in_formal_benchmark": False,
            }
            for name, profile in sorted(excluded.items())
        },
        "planned_model_group_cells": model_cells,
        "formal_groups": list(groups),
        "formal_n80_launch_allowed": False,
        "plan_a": {
            "formal_n": formal_n,
            "mechanism_ablation_n_a": n_a,
            "repeatability_n_r": n_r,
            "logical_task_formula": "15*N + 5*n_a + 10*n_r",
            "logical_task_count": plan_a_logical_tasks,
        },
        "plan_b": {
            "formal_n_domestic": formal_n,
            "joint_subset_n": plan_b_joint_subset_n,
            "joint_subset_range": [24, 40],
            "mechanism_ablation_n_a": n_a,
            "repeatability_n_r": n_r,
            "logical_task_formula": "9*N + 6*M + 5*n_a + 10*n_r",
            "logical_task_count": plan_b_logical_tasks,
        },
    }


def _workdays_remaining(as_of_date: date, target_date: date) -> int:
    count = 0
    current = as_of_date + timedelta(days=1)
    while current <= target_date:
        if current.weekday() < 5:
            count += 1
        current += timedelta(days=1)
    return count


def _historical_consumption(records: Iterable[Mapping[str, Any]]) -> tuple[dict[str, int], set[str]]:
    consumed: dict[str, int] = defaultdict(int)
    ambiguous: set[str] = set()
    for row in records:
        profile = row.get("provider_profile") or row.get("model_profile")
        if not isinstance(profile, str) or not profile:
            continue
        if row.get("event") == "AMBIGUOUS_BILLING":
            ambiguous.add(profile)
            continue
        usage = row.get("usage", {})
        total = usage.get("total_tokens") if isinstance(usage, Mapping) else row.get("total_tokens")
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            if total not in (None, "not_available", "not_exposed"):
                ambiguous.add(profile)
            continue
        consumed[profile] += total
    return dict(consumed), ambiguous


def _cell_metrics(
    formal_models: Mapping[str, Mapping[str, Any]],
    samples: Iterable[Mapping[str, Any]],
    groups: tuple[str, ...],
) -> dict[str, Any]:
    by_cell: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw in samples:
        row = dict(raw)
        profile = row.get("model_profile")
        group = row.get("group_id")
        if profile not in formal_models or group not in groups:
            continue
        required = ("prompt_tokens", "completion_tokens", "reasoning_tokens")
        if any(
            isinstance(row.get(field), bool)
            or not isinstance(row.get(field), int)
            or row[field] < 0
            for field in required
        ):
            continue
        total = row.get("total_tokens")
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            total = row["prompt_tokens"] + row["completion_tokens"]
        by_cell[f"{profile}|{group}"].append({
            "prompt_tokens": row["prompt_tokens"],
            "completion_tokens": row["completion_tokens"],
            "reasoning_tokens": row["reasoning_tokens"],
            "total_tokens": total,
        })
    metrics: dict[str, Any] = {}
    for profile in formal_models:
        for group in groups:
            key = f"{profile}|{group}"
            rows = by_cell.get(key, [])
            totals = [row["total_tokens"] for row in rows]
            metrics[key] = {
                "tested": bool(rows),
                "sample_count": len(rows),
                "average_total_tokens_including_reasoning": (
                    round(sum(totals) / len(totals), 2) if totals else None
                ),
                "p90_total_tokens_including_reasoning": _percentile(totals, 0.90),
                "p95_total_tokens_including_reasoning": _percentile(totals, 0.95),
                "token_components": {
                    field: round(sum(row[field] for row in rows) / len(rows), 2) if rows else None
                    for field in ("prompt_tokens", "completion_tokens", "reasoning_tokens")
                },
            }
    return metrics


def build_capacity_report(
    dry_run_plan: Mapping[str, Any],
    *,
    token_usage_samples: Iterable[Mapping[str, Any]],
    quota_snapshot: Mapping[str, Mapping[str, Any]],
    historical_ledger_records: Iterable[Mapping[str, Any]],
    gateway_events: Iterable[Mapping[str, Any]] = (),
    agent_handling_records: Iterable[Mapping[str, Any]] = (),
    g0_ref_records: Iterable[Mapping[str, Any]] = (),
    physical_records: Iterable[Mapping[str, Any]] = (),
    soft_cap_tokens: int = 800000,
    safety_buffer_fraction: float = 0.20,
    as_of_date: str | date | None = None,
    historical_ledger_status: str = "READABLE",
) -> dict[str, Any]:
    if dry_run_plan.get("plan_status") != "DRY_RUN_ONLY":
        raise CapacityPilotContractError("Capacity report requires a dry-run plan")
    if isinstance(soft_cap_tokens, bool) or not isinstance(soft_cap_tokens, int) or soft_cap_tokens <= 0:
        raise CapacityPilotContractError("soft_cap_tokens must be a positive integer")
    if not 0.20 <= safety_buffer_fraction < 1:
        raise CapacityPilotContractError("safety_buffer_fraction must be at least the frozen 20% safety buffer")
    if as_of_date is None:
        as_of = date.today()
    elif isinstance(as_of_date, str):
        as_of = date.fromisoformat(as_of_date)
    else:
        as_of = as_of_date
    target_date = date(2027, 1, 10)
    formal_models = {
        name: {"family": value["family"]}
        for name, value in dry_run_plan["formal_models"].items()
    }
    cells = _cell_metrics(formal_models, token_usage_samples, ("G2", "G3", "G4"))

    if historical_ledger_status not in {"READABLE", "NOT_AVAILABLE", "BLOCKED_ENV"}:
        raise CapacityPilotContractError("historical_ledger_status must be READABLE/NOT_AVAILABLE/BLOCKED_ENV")
    historical_consumed, ambiguous_profiles = _historical_consumption(historical_ledger_records)
    quota_by_profile: dict[str, Any] = {}
    for name in formal_models:
        snapshot = quota_snapshot.get(name)
        baseline = snapshot.get("free_quota_baseline_tokens") if isinstance(snapshot, Mapping) else None
        if historical_ledger_status != "READABLE":
            quota_by_profile[name] = {
                "status": "HISTORICAL_LEDGER_NOT_AVAILABLE",
                "free_quota_baseline_tokens": baseline,
                "remaining_tokens": None,
                "historical_consumed_tokens": None,
                "usable_after_20pct_buffer": None,
            }
            continue
        if isinstance(baseline, bool) or not isinstance(baseline, int) or baseline < 0:
            quota_by_profile[name] = {
                "status": "QUOTA_SNAPSHOT_NOT_AVAILABLE",
                "remaining_tokens": None,
                "historical_consumed_tokens": historical_consumed.get(name, 0),
                "usable_after_20pct_buffer": None,
            }
            continue
        remaining = max(0, baseline - historical_consumed.get(name, 0))
        status = "AMBIGUOUS_BILLING_UNRESOLVED" if name in ambiguous_profiles else "ESTIMATED_FROM_QUOTA_BASELINE_AND_READ_ONLY_LEDGER"
        quota_by_profile[name] = {
            "status": status,
            "free_quota_baseline_tokens": baseline,
            "historical_consumed_tokens": historical_consumed.get(name, 0),
            "remaining_tokens": None if name in ambiguous_profiles else remaining,
            "usable_after_20pct_buffer": (
                None if name in ambiguous_profiles else math.floor(remaining * (1 - safety_buffer_fraction))
            ),
        }
    gross_usable = math.floor(soft_cap_tokens * (1 - safety_buffer_fraction))
    actual_known_remaining = [
        row["remaining_tokens"] for row in quota_by_profile.values()
        if row["remaining_tokens"] is not None
    ]
    actual_known_usable = [
        row["usable_after_20pct_buffer"] for row in quota_by_profile.values()
        if row["usable_after_20pct_buffer"] is not None
    ]

    gateway_rows = [dict(row) for row in gateway_events]
    latencies = [
        float(row["latency_ms"]) for row in gateway_rows
        if isinstance(row.get("latency_ms"), (int, float)) and row["latency_ms"] >= 0
    ]
    cache_hits = sum(row.get("cache_hit") is True for row in gateway_rows)
    agent_rows = [dict(row) for row in agent_handling_records]
    agent_metrics = {}
    for provider in ("codex", "antigravity"):
        values = [
            float(row["handling_minutes"]) for row in agent_rows
            if row.get("provider") == provider
            and isinstance(row.get("handling_minutes"), (int, float))
            and row["handling_minutes"] >= 0
        ]
        agent_metrics[provider] = {
            "tested": bool(values),
            "sample_count": len(values),
            "average_handling_minutes": round(sum(values) / len(values), 2) if values else None,
            "p90_handling_minutes": _percentile(values, 0.90),
        }
    g0_rows = [dict(row) for row in g0_ref_records]
    physical_rows = [dict(row) for row in physical_records]
    plan_a_calls = int(dry_run_plan["plan_a"]["logical_task_count"])
    plan_b_calls = int(dry_run_plan["plan_b"]["logical_task_count"])
    return {
        "report_version": "1.0",
        "as_of_date": as_of.isoformat(),
        "remaining_workdays_to_2027_01_10": _workdays_remaining(as_of, target_date),
        "gate_status": "GATE-A_WAITING_PI_DECISION",
        "live_pilot_status": "NOT_EXECUTED_WAITING_PI_CONFIRMATION",
        "formal_n80_status": "BLOCKED_UNTIL_GATE_B",
        "dry_run_plan": dict(dry_run_plan),
        "cell_metrics": cells,
        "tested_model_group_cells": sorted(key for key, value in cells.items() if value["tested"]),
        "untested_model_group_cells": sorted(key for key, value in cells.items() if not value["tested"]),
        "gateway_metrics": {
            "tested": bool(gateway_rows),
            "query_count": len(gateway_rows),
            "average_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
            "p90_latency_ms": _percentile(latencies, 0.90),
            "cache_hit_rate": cache_hits / len(gateway_rows) if gateway_rows else None,
        },
        "agent_metrics": agent_metrics,
        "queue_metrics": {
            provider: {
                "export_average_minutes": (
                    round(sum(float(row["export_minutes"]) for row in agent_rows
                              if row.get("provider") == provider and isinstance(row.get("export_minutes"), (int, float)))
                          / max(1, sum(row.get("provider") == provider and isinstance(row.get("export_minutes"), (int, float))
                                       for row in agent_rows)), 2)
                    if any(row.get("provider") == provider and isinstance(row.get("export_minutes"), (int, float))
                           for row in agent_rows) else None
                ),
                "import_average_minutes": (
                    round(sum(float(row["import_minutes"]) for row in agent_rows
                              if row.get("provider") == provider and isinstance(row.get("import_minutes"), (int, float)))
                          / max(1, sum(row.get("provider") == provider and isinstance(row.get("import_minutes"), (int, float))
                                       for row in agent_rows)), 2)
                    if any(row.get("provider") == provider and isinstance(row.get("import_minutes"), (int, float))
                           for row in agent_rows) else None
                ),
                "daily_throughput_tasks": (
                    round(sum(int(row.get("completed_tasks", 0)) for row in agent_rows if row.get("provider") == provider)
                          / max(1, sum(int(row.get("working_days", 0)) for row in agent_rows if row.get("provider") == provider)), 2)
                    if any(int(row.get("working_days", 0)) > 0 for row in agent_rows if row.get("provider") == provider)
                    else None
                ),
            }
            for provider in ("codex", "antigravity")
        },
        "g0_ref_metrics": {
            "tested_records": len(g0_rows),
            "average_preparse_minutes": (
                round(sum(float(row["preparse_minutes"]) for row in g0_rows) / len(g0_rows), 2)
                if g0_rows and all(isinstance(row.get("preparse_minutes"), (int, float)) for row in g0_rows)
                else None
            ),
            "average_dual_llm_minutes": (
                round(sum(float(row["dual_llm_minutes"]) for row in g0_rows) / len(g0_rows), 2)
                if g0_rows and all(isinstance(row.get("dual_llm_minutes"), (int, float)) for row in g0_rows)
                else None
            ),
            "average_pi_adjudication_minutes": (
                round(sum(float(row["pi_adjudication_minutes"]) for row in g0_rows) / len(g0_rows), 2)
                if g0_rows and all(isinstance(row.get("pi_adjudication_minutes"), (int, float)) for row in g0_rows)
                else None
            ),
        },
        "physical_metrics": {
            "tested_records": len(physical_rows),
            "average_m5_m6_handling_minutes": (
                round(sum(float(row["handling_minutes"]) for row in physical_rows) / len(physical_rows), 2)
                if physical_rows and all(isinstance(row.get("handling_minutes"), (int, float)) for row in physical_rows)
                else None
            ),
            "m5_m6_pass_count": sum(row.get("m5_m6_pass") is True for row in physical_rows),
            "proto_resproto_pass_count": sum(row.get("proto_resproto_pass") is True for row in physical_rows),
            "redocking_rmsd_le_2A_count": sum(
                isinstance(row.get("redocking_rmsd_A"), (int, float))
                and row["redocking_rmsd_A"] <= 2.0 for row in physical_rows
            ),
        },
        "workday_calendar_basis": "WEEKDAYS_ONLY_NO_HOLIDAY_CALENDAR",
        "historical_ledger_status": historical_ledger_status,
        "quota_baselines": {
            "gross_soft_cap": {
                "tokens": soft_cap_tokens,
                "usable_after_20pct_buffer": gross_usable,
            },
            "actual_remaining_free_quota": {
                "status": (
                    "HISTORICAL_LEDGER_NOT_AVAILABLE" if historical_ledger_status != "READABLE"
                    else "AMBIGUOUS_BILLING_UNRESOLVED" if ambiguous_profiles
                    else "PARTIAL" if len(actual_known_remaining) < len(formal_models)
                    else "ESTIMATED_FROM_QUOTA_BASELINE_AND_READ_ONLY_HISTORICAL_LEDGER"
                ),
                "by_profile": quota_by_profile,
                "known_remaining_tokens_sum": (
                    sum(actual_known_remaining) if historical_ledger_status == "READABLE" else None
                ),
                "known_usable_after_20pct_buffer_sum": (
                    sum(actual_known_usable) if historical_ledger_status == "READABLE" else None
                ),
                "ambiguous_profiles": sorted(ambiguous_profiles),
            },
        },
        "plan_comparison": {
            "plan_a_n80_logical_tasks": plan_a_calls,
            "plan_b_n80_m32_logical_tasks": plan_b_calls,
            "plan_b_joint_subset_range": [24, 40],
            "plan_b_joint_subset_n": dry_run_plan["plan_b"]["joint_subset_n"],
            "quota_tight_fallbacks": [
                "Use a same-family model with a verified higher remaining quota.",
                "Reduce Plan B joint subset toward 24 while preserving the frozen evaluation design.",
                "Do not lower max_tokens or remove reasoning tokens from usage accounting to create artificial capacity.",
            ],
        },
    }


def _format_token_count(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) else "N/A"


def render_capacity_report(report: Mapping[str, Any]) -> str:
    cells = report["cell_metrics"]
    actual_quota = report["quota_baselines"]["actual_remaining_free_quota"]
    lines = [
        "# Week 1 Capacity Report",
        "",
        f"- As of: {report['as_of_date']}",
        f"- Remaining workdays to 2027-01-10: {report['remaining_workdays_to_2027_01_10']}",
        f"- Status: {report['gate_status']}",
        f"- Live pilot: {report['live_pilot_status']}",
        f"- Formal N=80: {report['formal_n80_status']}",
        "",
        "## Tested vs untested model × group cells",
        "",
        "| Cell | Tested | Samples | Mean total tokens (incl. reasoning) | P90 | P95 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, value in sorted(cells.items()):
        lines.append(
            f"| {key} | {value['tested']} | {value['sample_count']} | "
            f"{value['average_total_tokens_including_reasoning']} | "
            f"{value['p90_total_tokens_including_reasoning']} | "
            f"{value['p95_total_tokens_including_reasoning']} |"
        )
    lines.extend([
        "",
        "## Dual quota baselines",
        "",
        f"- Gross 800k soft cap: {report['quota_baselines']['gross_soft_cap']['tokens']:,} tokens.",
        f"- Usable after 20% safety buffer: {report['quota_baselines']['gross_soft_cap']['usable_after_20pct_buffer']:,} tokens.",
        f"- Historical usage ledger status: {report['historical_ledger_status']}.",
        f"- Actual remaining quota status: {actual_quota['status']}.",
        f"- Known remaining free quota: {_format_token_count(actual_quota['known_remaining_tokens_sum'])} tokens.",
        f"- Known usable after buffer: {_format_token_count(actual_quota['known_usable_after_20pct_buffer_sum'])} tokens.",
        "",
        "The actual remaining-free-quota estimate subtracts read-only historical ledger usage from provider free-quota baselines. Missing snapshots, missing historical ledgers and ambiguous billing are not treated as zero.",
        "",
        "## Plan A vs Plan B",
        "",
        f"- Plan A (N=80): {report['plan_comparison']['plan_a_n80_logical_tasks']:,} logical tasks.",
        f"- Plan B (N=80 domestic + M={report['plan_comparison']['plan_b_joint_subset_n']} joint): {report['plan_comparison']['plan_b_n80_m32_logical_tasks']:,} logical tasks.",
        "- Plan B joint subset range: 24–40.",
        "",
        "## Operational measurements",
        "",
        f"- Gateway queries: {report['gateway_metrics']['query_count']}; average latency: {report['gateway_metrics']['average_latency_ms']}; cache hit rate: {report['gateway_metrics']['cache_hit_rate']}.",
        f"- Codex handling: {report['agent_metrics']['codex']['average_handling_minutes']} min/task.",
        f"- Antigravity handling: {report['agent_metrics']['antigravity']['average_handling_minutes']} min/task.",
        f"- G0-Ref timing records: {report['g0_ref_metrics']['tested_records']}.",
        f"- M5/M6 physical records: {report['physical_metrics']['tested_records']}.",
        "",
        "## Decision and gate",
        "",
        "This report is a dry-run capacity assessment. No live API calls or quota spending were performed. The 8–10 task pilot requires explicit principal-investigator confirmation before execution.",
        "",
        "**Stop at GATE-A** pending the PI decision on Plan A vs Plan B. Formal N=80 execution remains blocked until GATE-B approval.",
        "",
    ])
    return "\n".join(lines)


def write_capacity_outputs(
    report: Mapping[str, Any],
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    try:
        root = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise CapacityPilotContractError(f"Capacity outputs must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    plan_path = root / "dry_run_pilot_plan.json"
    report_path = root / "week1_capacity_report.md"
    plan = report["dry_run_plan"]
    _atomic_write(plan_path, json.dumps(plan, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n")
    _atomic_write(report_path, render_capacity_report(report).encode("utf-8"))
    return {"dry_run_pilot_plan.json": plan_path, "week1_capacity_report.md": report_path}


def _atomic_write(path: Path, content: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def assert_formal_run_allowed(*, gate_b_approved: bool) -> None:
    if gate_b_approved is not True:
        raise CapacityPilotContractError("Formal N=80 matrix is blocked until GATE-B approval")


def _read_jsonl_read_only(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise CapacityPilotContractError(f"Invalid historical ledger JSON at line {line_number}") from exc
            if not isinstance(row, dict):
                raise CapacityPilotContractError(f"Historical ledger line {line_number} must be an object")
            rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    import csv

    parser = argparse.ArgumentParser(description="RA-KDP B7 capacity pilot dry-run")
    parser.add_argument("--dev-pilot", type=Path, required=True)
    parser.add_argument("--models-config", type=Path, default=_DEFAULT_CONFIG)
    parser.add_argument("--quota-snapshot", type=Path)
    parser.add_argument("--historical-ledger", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    with args.dev_pilot.open(encoding="utf-8", newline="") as handle:
        tasks = list(csv.DictReader(handle, delimiter="\t"))
    config = yaml.safe_load(args.models_config.read_text(encoding="utf-8"))
    profiles = config["models"]
    plan = build_dry_run_pilot_plan(tasks, profiles)
    quota_snapshot = {}
    if args.quota_snapshot and args.quota_snapshot.is_file():
        quota_snapshot = json.loads(args.quota_snapshot.read_text(encoding="utf-8"))
    configured_ledger = args.historical_ledger
    if configured_ledger is None:
        configured_ledger = (_REPOSITORY_ROOT / str(config.get("historical_usage_ledger", ""))).resolve()
    ledger_records: list[dict[str, Any]] = []
    ledger_status = "BLOCKED_ENV"
    if configured_ledger and configured_ledger.is_file():
        ledger_records = _read_jsonl_read_only(configured_ledger)
        ledger_status = "READABLE"
    report = build_capacity_report(
        plan,
        token_usage_samples=[],
        quota_snapshot=quota_snapshot,
        historical_ledger_records=ledger_records,
        historical_ledger_status=ledger_status,
        soft_cap_tokens=int(config.get("soft_cap_tokens", 800000)),
    )
    outputs = write_capacity_outputs(report, args.output_dir)
    print(json.dumps({"status": "DRY_RUN_ONLY", "outputs": {key: str(value) for key, value in outputs.items()}},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
