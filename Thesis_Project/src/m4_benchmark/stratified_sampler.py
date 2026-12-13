"""Deterministic cluster-isolated M4 benchmark sampler and pre-GATE-B manifests (B4)."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_COMPLEXITY_PRIORITY = (
    "HETEROMERIC_ASSEMBLY",
    "APO_PEPTIDE_OR_CATALYTIC_MUTATION",
    "COFACTOR_OR_METAL",
    "MULTIPLE_LIGANDS",
    "FUSION_CHIMERA_OR_COVALENT",
    "STANDARD_HOLO",
)
_ADJUDICATION_SOURCES = (
    "DETERMINISTIC_ONLY",
    "DUAL_LLM_AGREE_VERIFIED",
    "DUAL_LLM_CONFLICT_HUMAN_RESOLVED",
)


class SamplingContractError(ValueError):
    """Raised when task, input-variant, split-isolation or frozen sampling rules fail."""


@dataclass(frozen=True)
class SamplingResult:
    benchmark_manifest: tuple[dict[str, Any], ...]
    dev_pilot: tuple[dict[str, Any], ...]
    unselected: tuple[dict[str, Any], ...]
    summary: dict[str, Any]


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _seeded_key(seed: int, value: str) -> str:
    return _sha256(f"{seed}|{value}".encode("utf-8"))


def _parse_bool(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if value == "true":
        return True
    if value == "false":
        return False
    raise SamplingContractError(f"{label} must be boolean")


def _parse_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise SamplingContractError(f"complexity_pre_tags is not valid JSON: {exc}") from exc
    else:
        parsed = value
    if not isinstance(parsed, list) or any(item not in _COMPLEXITY_PRIORITY for item in parsed):
        raise SamplingContractError("complexity_pre_tags must contain only frozen v1.1 categories")
    return sorted(set(parsed), key=_COMPLEXITY_PRIORITY.index)


def load_sampling_config(path: Path | str | None = None) -> dict[str, Any]:
    config_path = Path(path) if path is not None else _REPOSITORY_ROOT / "configs" / "benchmark_sampling_plan.yaml"
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise SamplingContractError(f"Cannot load sampling config: {exc}") from exc
    if not isinstance(config, dict):
        raise SamplingContractError("Sampling config must be a YAML mapping")
    return config


def _validate_config(config: Mapping[str, Any]) -> tuple[int, int, int, int, int]:
    seed = config.get("seed")
    formal_n = config.get("formal_n")
    max_n = config.get("max_formal_n", 120)
    dev_n = config.get("dev_pilot_n", 8)
    n_a = config.get("n_a", 10)
    n_r = config.get("n_r", 8)
    for key, value in (
        ("seed", seed), ("formal_n", formal_n), ("max_formal_n", max_n),
        ("dev_pilot_n", dev_n), ("n_a", n_a), ("n_r", n_r),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SamplingContractError(f"{key} must be an integer")
    allowed = config.get("allowed_formal_n", [80, 100, 120])
    if formal_n not in allowed or formal_n > max_n or formal_n > 120:
        raise SamplingContractError("formal_n must be one of 80/100/120 and never exceed 120")
    if dev_n not in config.get("dev_pilot_allowed_n", [8, 9, 10]):
        raise SamplingContractError("dev_pilot_n must be 8, 9 or 10")
    if not 0 <= seed <= 2**32 - 1:
        raise SamplingContractError("seed must be a valid non-negative 32-bit integer")
    if n_a != 10 or n_r != 8:
        raise SamplingContractError("Frozen mechanism ablations require n_a=10 and n_r=8")
    scnet = config.get("scnet_max", {})
    if not isinstance(scnet, Mapping) or scnet.get("include_in_formal_benchmark") is not False:
        raise SamplingContractError("scnet_max must remain include_in_formal_benchmark=false")
    return seed, formal_n, dev_n, n_a, n_r


def _normalize_inputs(
    task_inventory: Iterable[Mapping[str, Any]],
    input_variant_manifest: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    tasks: list[dict[str, Any]] = []
    by_case: dict[str, dict[str, Any]] = {}
    for raw in task_inventory:
        row = dict(raw)
        case_id = row.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip() or case_id in by_case:
            raise SamplingContractError("task inventory case_id must be unique and non-empty")
        for field in ("target_uniprot", "pdb_id", "cluster_id"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise SamplingContractError(f"task {case_id!r} missing {field}")
        row["case_id"] = case_id.strip()
        row["cluster_id"] = row["cluster_id"].strip()
        row["is_holdout16"] = _parse_bool(row.get("is_holdout16"), f"{case_id}.is_holdout16")
        row["complexity_pre_tags"] = _parse_tags(row.get("complexity_pre_tags", []))
        row["is_available"] = (
            row.get("input_availability") == "AVAILABLE"
            and isinstance(row.get("primary_input_variant_id"), str)
            and bool(row.get("primary_input_variant_id"))
            and isinstance(row.get("primary_input_hash"), str)
            and bool(row.get("primary_input_hash"))
        )
        by_case[row["case_id"]] = row
        tasks.append(row)

    primary_by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw in input_variant_manifest:
        row = dict(raw)
        case_id = row.get("case_id")
        if case_id not in by_case:
            raise SamplingContractError(f"input variant references unknown case_id {case_id!r}")
        is_primary = _parse_bool(row.get("is_primary"), f"{case_id}.is_primary")
        if is_primary:
            primary_by_case[case_id].append(row)

    for row in tasks:
        primary = primary_by_case.get(row["case_id"], [])
        if row["is_available"]:
            if len(primary) != 1:
                raise SamplingContractError(
                    f"available task {row['case_id']} must have exactly one primary input variant"
                )
            variant = primary[0]
            if (
                variant.get("input_variant_id") != row.get("primary_input_variant_id")
                or variant.get("input_hash") != row.get("primary_input_hash")
            ):
                raise SamplingContractError(
                    f"primary input variant/hash mismatch for task {row['case_id']}"
                )
        elif primary:
            raise SamplingContractError(
                f"unavailable task {row['case_id']} cannot expose a primary input variant"
            )
    tasks.sort(key=lambda row: row["case_id"])
    return tasks, by_case


def _cluster_holdout_ids(tasks: list[dict[str, Any]]) -> set[str]:
    return {row["cluster_id"] for row in tasks if row["is_holdout16"]}


def _ordered_candidates(
    rows: list[dict[str, Any]], seed: int
) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: (_seeded_key(seed, row["case_id"]), row["case_id"]))


def _choose_dev_pilot(
    tasks: list[dict[str, Any]], *, seed: int, dev_n: int
) -> tuple[list[dict[str, Any]], set[str]]:
    holdout_clusters = _cluster_holdout_ids(tasks)
    eligible = [
        row for row in tasks
        if row["is_available"] and not row["is_holdout16"] and row["cluster_id"] not in holdout_clusters
    ]
    candidates = _ordered_candidates(eligible, seed)
    selected: list[dict[str, Any]] = []
    selected_clusters: set[str] = set()
    for row in candidates:
        if row["cluster_id"] in selected_clusters:
            continue
        selected.append(row)
        selected_clusters.add(row["cluster_id"])
        if len(selected) == dev_n:
            break
    if len(selected) < dev_n:
        for row in candidates:
            if row["case_id"] not in {item["case_id"] for item in selected}:
                selected.append(row)
                selected_clusters.add(row["cluster_id"])
                if len(selected) == dev_n:
                    break
    return selected, selected_clusters


def _select_formal(
    candidates: list[dict[str, Any]], *, seed: int, formal_n: int
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    selected: list[dict[str, Any]] = []
    reasons: dict[str, str] = {}
    by_case = {row["case_id"]: row for row in candidates}

    holdout = sorted(
        (row for row in candidates if row["is_holdout16"]),
        key=lambda row: row["case_id"],
    )
    if len(holdout) > formal_n:
        raise SamplingContractError("formal_n is smaller than the historical Holdout regression set")
    for row in holdout:
        selected.append(row)
        reasons[row["case_id"]] = "HISTORICAL_REGRESSION_RETAINED"

    strata = {
        tag: [row for row in candidates if tag in row["complexity_pre_tags"] and row["case_id"] not in reasons]
        for tag in _COMPLEXITY_PRIORITY
    }
    complex_tags = [tag for tag in _COMPLEXITY_PRIORITY if tag != "STANDARD_HOLO"]
    complex_tags.sort(
        key=lambda tag: (len(strata[tag]), _COMPLEXITY_PRIORITY.index(tag))
    )
    minimum = 5
    for tag in [*complex_tags, "STANDARD_HOLO"]:
        available = _ordered_candidates(strata[tag], seed)
        need = min(minimum, len(available))
        for row in available:
            if len(selected) >= formal_n or need <= 0:
                break
            if row["case_id"] in reasons:
                continue
            selected.append(row)
            reasons[row["case_id"]] = f"COMPLEXITY_STRATUM:{tag}"
            need -= 1

    target_counts = Counter(row["target_uniprot"] for row in selected)
    cluster_counts = Counter(row["cluster_id"] for row in selected)
    remaining = [row for row in candidates if row["case_id"] not in reasons]
    remaining.sort(
        key=lambda row: (
            target_counts[row["target_uniprot"]],
            cluster_counts[row["cluster_id"]],
            _seeded_key(seed, row["case_id"]),
            row["case_id"],
        )
    )
    for row in remaining:
        if len(selected) >= formal_n:
            break
        selected.append(row)
        reasons[row["case_id"]] = "TARGET_CLUSTER_COVERAGE"
        target_counts[row["target_uniprot"]] += 1
        cluster_counts[row["cluster_id"]] += 1

    selected.sort(key=lambda row: row["case_id"])
    return selected, reasons


def build_benchmark_sampling_plan(
    task_inventory: Iterable[Mapping[str, Any]],
    input_variant_manifest: Iterable[Mapping[str, Any]],
    config: Mapping[str, Any] | None = None,
) -> SamplingResult:
    """Build deterministic dev-pilot and candidate formal manifests with cluster-level isolation."""
    frozen = dict(config) if config is not None else load_sampling_config()
    seed, formal_n, dev_n, n_a, n_r = _validate_config(frozen)
    tasks, _ = _normalize_inputs(task_inventory, input_variant_manifest)
    holdout_rows = [row for row in tasks if row["is_holdout16"]]
    expected_holdout = int(frozen.get("historical_holdout", {}).get("expected_count", 16))
    if len(holdout_rows) != expected_holdout:
        raise SamplingContractError(
            f"Expected {expected_holdout} historical Holdout cases, found {len(holdout_rows)}"
        )

    dev_rows, dev_clusters = _choose_dev_pilot(tasks, seed=seed, dev_n=dev_n)
    dev_ids = {row["case_id"] for row in dev_rows}
    holdout_clusters = _cluster_holdout_ids(tasks)
    formal_candidates = [
        row for row in tasks
        if row["is_available"] and row["cluster_id"] not in dev_clusters
    ]
    selected, selection_reasons = _select_formal(
        formal_candidates, seed=seed, formal_n=formal_n
    )

    dev_manifest = [
        {
            "case_id": row["case_id"],
            "target_uniprot": row["target_uniprot"],
            "pdb_id": row["pdb_id"],
            "cluster_id": row["cluster_id"],
            "input_variant_id": row["primary_input_variant_id"],
            "input_hash": row["primary_input_hash"],
            "complexity_pre_tags": row["complexity_pre_tags"],
            "is_holdout16": False,
            "split_role": "DEV_PILOT",
            "selection_design": "NON_PROBABILITY_REPRESENTATIVE",
            "selection_probability": None,
            "seed": seed,
        }
        for row in dev_rows
    ]
    benchmark_manifest = [
        {
            "case_id": row["case_id"],
            "target_uniprot": row["target_uniprot"],
            "pdb_id": row["pdb_id"],
            "cluster_id": row["cluster_id"],
            "input_variant_id": row["primary_input_variant_id"],
            "input_hash": row["primary_input_hash"],
            "complexity_pre_tags": row["complexity_pre_tags"],
            "is_holdout16": row["is_holdout16"],
            "split_role": "HISTORICAL_REGRESSION" if row["is_holdout16"] else "POST_FREEZE_EVALUATION",
            "selection_reason": selection_reasons[row["case_id"]],
            "selection_design": "NON_PROBABILITY_REPRESENTATIVE",
            "selection_probability": None,
            "seed": seed,
            "sampling_status": "CANDIDATE_PRE_GATE_B",
        }
        for row in selected
    ]
    selected_ids = {row["case_id"] for row in selected}
    unselected = []
    for row in tasks:
        if row["case_id"] in selected_ids or row["case_id"] in dev_ids:
            continue
        if not row["is_available"]:
            reason = "MISSING_PRIMARY_INPUT"
        elif row["cluster_id"] in dev_clusters:
            reason = "DEV_CLUSTER_EXCLUDED"
        else:
            reason = "FORMAL_N_LIMIT"
        unselected.append({
            "case_id": row["case_id"],
            "target_uniprot": row["target_uniprot"],
            "pdb_id": row["pdb_id"],
            "cluster_id": row["cluster_id"],
            "is_holdout16": row["is_holdout16"],
            "reason": reason,
        })

    dev_cluster_set = {row["cluster_id"] for row in dev_manifest}
    formal_cluster_set = {row["cluster_id"] for row in benchmark_manifest}
    if dev_cluster_set.intersection(formal_cluster_set):
        raise SamplingContractError("Cluster leakage detected between dev and formal manifests")
    if any(row["is_holdout16"] for row in dev_manifest):
        raise SamplingContractError("Historical Holdout leakage detected in dev pilot")
    if len({row["case_id"] for row in benchmark_manifest}) != len(benchmark_manifest):
        raise SamplingContractError("Duplicate task selected into formal manifest")

    n_planned = len(tasks)
    n_available = sum(row["is_available"] for row in tasks)
    n_selected = len(benchmark_manifest)
    n_evaluable = sum(bool(row["input_hash"] and row["input_variant_id"]) for row in benchmark_manifest)
    n_executed = 0
    na, nr = n_a, n_r
    plan_a_total = 15 * n_selected + 5 * na + 10 * nr
    plan_a_agent = 6 * n_selected + 2 * na + 4 * nr
    plan_a_api = 9 * n_selected + 3 * na + 6 * nr
    joint_range = frozen.get("plan_b_joint_subset_range", [24, 40])
    joint_subset_n = int(frozen.get("plan_b_joint_subset_n", 32))
    if (
        not isinstance(joint_range, list) or len(joint_range) != 2
        or not all(isinstance(value, int) for value in joint_range)
        or not joint_range[0] <= joint_subset_n <= joint_range[1]
    ):
        raise SamplingContractError("Plan B joint subset size must be within the frozen 24..40 range")
    plan_b_agent = 6 * joint_subset_n + 2 * na + 4 * nr
    plan_b_api = 9 * n_selected + 3 * na + 6 * nr
    plan_b_total = plan_b_agent + plan_b_api
    available_strata = {
        tag: sum(tag in row["complexity_pre_tags"] for row in formal_candidates)
        for tag in _COMPLEXITY_PRIORITY
    }
    selected_strata = {
        tag: sum(tag in row["complexity_pre_tags"] for row in selected)
        for tag in _COMPLEXITY_PRIORITY
    }
    stratum_shortfalls = {
        tag: max(0, min(5, available_strata[tag]) - selected_strata[tag])
        for tag in _COMPLEXITY_PRIORITY if available_strata[tag]
    }
    manifest_payload = {
        "seed": seed,
        "benchmark_manifest": benchmark_manifest,
        "dev_pilot": dev_manifest,
        "unselected": unselected,
    }
    manifest_hash = _sha256(_canonical_json(manifest_payload))
    g0_ref = {
        "name": "Evidence-Anchored Adjudicated Reference",
        "chinese_name": "证据锚定的人机协同参考标准",
        "adjudication_source_enum": list(_ADJUDICATION_SOURCES),
        "required_traceability_fields": ["adjudication_source", "evidence_refs"],
        "unresolved_label": "GT_UNRESOLVED",
        "pre_freeze_substitution_log_required": True,
        "reference_free_metrics": {
            "m5_m6_execution_success": True,
            "proto_resproto_generation": True,
            "redocking_rmsd_max_A": 2.0,
        },
    }
    summary = {
        "schema_version": "1.0",
        "sampling_status": "CANDIDATE_PRE_GATE_B",
        "formal_launch_blocked_until_gate_b": True,
        "seed": seed,
        "n_requested_formal": formal_n,
        "n_planned": n_planned,
        "n_available": n_available,
        "n_selected": n_selected,
        "n_evaluable": n_evaluable,
        "n_executed": n_executed,
        "n_dev_pilot_selected": len(dev_manifest),
        "n_unselected": len(unselected),
        "n_historical_holdout16_selected": sum(row["is_holdout16"] for row in benchmark_manifest),
        "n_targets_covered": len({row["target_uniprot"] for row in benchmark_manifest}),
        "n_clusters_covered": len(formal_cluster_set),
        "dev_cluster_count": len(dev_cluster_set),
        "manifest_sha256": manifest_hash,
        "selection_design": "NON_PROBABILITY_REPRESENTATIVE",
        "plan_b_joint_subset_range": joint_range,
        "plan_b_joint_subset_n": joint_subset_n,
        "plan_b_total_logical_calls": plan_b_total,
        "plan_b_agent_calls": plan_b_agent,
        "plan_b_api_calls": plan_b_api,
        "complexity_stratum_available_counts": available_strata,
        "complexity_stratum_selected_counts": selected_strata,
        "complexity_stratum_shortfalls_vs_minimum_5": stratum_shortfalls,
        "mechanism_ablation_n_a": na,
        "mechanism_ablation_n_r": nr,
        "validator_replay_additional_calls": 0,
        "plan_a_total_logical_calls": plan_a_total,
        "plan_a_agent_calls": plan_a_agent,
        "plan_a_api_calls": plan_a_api,
        "scnet_max_include_in_formal_benchmark": False,
        "g0_ref": g0_ref,
    }
    return SamplingResult(
        tuple(benchmark_manifest),
        tuple(dev_manifest),
        tuple(unselected),
        summary,
    )


def _atomic_write(path: Path, content: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _tsv_bytes(rows: tuple[dict[str, Any], ...]) -> bytes:
    from io import StringIO

    fields = sorted({field for row in rows for field in row})
    if not fields:
        fields = ["case_id", "target_uniprot", "pdb_id", "cluster_id"]
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({
            field: (
                json.dumps(row.get(field), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                if isinstance(row.get(field), (list, dict))
                else "true" if row.get(field) is True
                else "false" if row.get(field) is False
                else "" if row.get(field) is None
                else row.get(field)
            )
            for field in fields
        })
    return buffer.getvalue().encode("utf-8")


def write_benchmark_sampling_outputs(
    result: SamplingResult,
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    try:
        root = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise SamplingContractError(f"Sampling outputs must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "benchmark_manifest.tsv": root / "benchmark_manifest.tsv",
        "dev_pilot_tasks.tsv": root / "dev_pilot_tasks.tsv",
        "unselected_tasks.tsv": root / "unselected_tasks.tsv",
        "sampling_summary.json": root / "sampling_summary.json",
    }
    _atomic_write(outputs["benchmark_manifest.tsv"], _tsv_bytes(result.benchmark_manifest))
    _atomic_write(outputs["dev_pilot_tasks.tsv"], _tsv_bytes(result.dev_pilot))
    _atomic_write(outputs["unselected_tasks.tsv"], _tsv_bytes(result.unselected))
    _atomic_write(
        outputs["sampling_summary.json"],
        json.dumps(result.summary, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n",
    )
    return outputs


def _read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RA-KDP B4 deterministic stratified sampler")
    parser.add_argument("--task-inventory", type=Path, required=True)
    parser.add_argument("--input-variants", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=_REPOSITORY_ROOT / "configs" / "benchmark_sampling_plan.yaml")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    result = build_benchmark_sampling_plan(
        _read_tsv(args.task_inventory),
        _read_tsv(args.input_variants),
        load_sampling_config(args.config),
    )
    outputs = write_benchmark_sampling_outputs(result, args.output_dir)
    print(json.dumps({"summary": result.summary, "outputs": {key: str(value) for key, value in outputs.items()}},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
