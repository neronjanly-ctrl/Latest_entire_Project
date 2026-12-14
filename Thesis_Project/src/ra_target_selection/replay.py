"""Zero-network decision replay from frozen snapshots (RA-TS-1.1 §13)."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from common.hashing import ContractError, canonical_json_bytes, sha256_bytes, validate_json_schema
from m4_benchmark.redundancy import evaluate_redundancy_pairs
from ra_target_selection.audit import build_candidate_audit
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError
from ra_target_selection.panel_selection import (
    build_selected_structure_plan,
    revise_panel_after_production,
    run_sensitivity_analysis,
    select_panel,
)
from ra_target_selection.pathways import build_pathway_membership


_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_SNAPSHOT_SCHEMA = _REPOSITORY_ROOT / "schemas" / "offline_replay_snapshot.schema.json"


class ReplayContractError(ContractError):
    """Raised when a frozen replay snapshot is incomplete or violates its contract."""


class OfflineReplayViolationError(ReplayContractError):
    """Raised when a replay is not explicitly constrained to offline mode."""

    exit_code = 2


class ReplayMismatchError(ReplayContractError):
    """Raised when replayed members, order, counts or hashes differ from frozen expected values."""

    exit_code = 2


def _required_mapping(snapshot: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    value = snapshot.get(field)
    if not isinstance(value, Mapping):
        raise ReplayContractError(f"snapshot.{field} must be an object")
    return value


def _required_list(snapshot: Mapping[str, Any], field: str) -> list[Any]:
    value = snapshot.get(field)
    if not isinstance(value, list):
        raise ReplayContractError(f"snapshot.{field} must be an array")
    return value


def _sha256(value: Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def run_offline_replay(
    snapshot: Mapping[str, Any],
    *,
    offline: bool,
    plan_schema_path: Path | str | None = None,
    snapshot_schema_path: Path | str | None = None,
) -> dict[str, Any]:
    """Recompute pathway membership, redundancy, panel, plan and audit without any network-capable adapter."""
    if offline is not True:
        raise OfflineReplayViolationError("Decision replay requires explicit offline=True")
    if not isinstance(snapshot, Mapping):
        raise ReplayContractError("snapshot must be a mapping")
    schema_file = Path(snapshot_schema_path) if snapshot_schema_path is not None else _DEFAULT_SNAPSHOT_SCHEMA
    validate_json_schema(
        snapshot,
        schema_file,
        error_cls=ReplayContractError,
        label="Offline replay snapshot schema",
    )
    if snapshot.get("schema_version") != "1.1":
        raise ReplayContractError("snapshot.schema_version must be 1.1")

    metadata = _required_mapping(snapshot, "run_metadata")
    run_id = metadata.get("run_id")
    created_at_utc = metadata.get("created_at_utc")
    config_sha256 = metadata.get("config_sha256")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ReplayContractError("run_metadata.run_id must be non-empty")
    if not isinstance(created_at_utc, str) or not created_at_utc.strip():
        raise ReplayContractError("run_metadata.created_at_utc must be non-empty")
    if not isinstance(config_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", config_sha256):
        raise ReplayContractError("run_metadata.config_sha256 must be a lowercase SHA-256 digest")

    pathway_scope = _required_mapping(snapshot, "pathway_scope")
    pathway_records = _required_list(snapshot, "pathway_records")
    manual_mappings = _required_list(snapshot, "manual_mappings")
    candidates = _required_list(snapshot, "candidate_records")
    pair_records = _required_list(snapshot, "pair_records")
    reviewers = snapshot.get("approved_human_reviewer_ids", [])
    if not isinstance(reviewers, list) or any(not isinstance(item, str) for item in reviewers):
        raise ReplayContractError("approved_human_reviewer_ids must be a list of reviewer IDs")

    candidate_ids = []
    for row in candidates:
        if not isinstance(row, Mapping):
            raise ReplayContractError("candidate_records must contain objects")
        target_id = row.get("target_id")
        if not isinstance(target_id, str) or not target_id.startswith("UP:"):
            raise ReplayContractError("every candidate_record requires canonical target_id")
        if row.get("prequalified") is not True:
            raise ReplayContractError(
                f"{target_id} must be explicitly marked prequalified in the frozen E_pre snapshot"
            )
        candidate_ids.append(target_id)
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ReplayContractError("candidate_records contains duplicate target_id")

    max_core_targets = snapshot.get("max_core_targets", 200)
    if isinstance(max_core_targets, bool) or not isinstance(max_core_targets, int) or not 0 <= max_core_targets <= 200:
        raise ReplayContractError("max_core_targets must be an integer in [0, 200]")

    # All following functions are pure/local. This module deliberately imports no HTTP or provider client.
    initial_membership = build_pathway_membership(
        pathway_records,
        manual_mappings,
        pathway_scope,
        eligible_target_ids=candidate_ids,
        core_target_ids=(),
        approved_human_reviewer_ids=reviewers,
    )
    axis_by_target = initial_membership["targets"]
    mapped_candidates = []
    for raw in candidates:
        row = dict(raw)
        mapped = axis_by_target.get(row["target_id"], {})
        row["axis_ids"] = list(mapped.get("axis_ids", []))
        row["distinct_supported_axes"] = len(row["axis_ids"])
        mapped_candidates.append(row)

    outside_scope_ids = sorted(
        row["target_id"] for row in mapped_candidates if not row["axis_ids"]
    )
    pending_scope_ids = sorted(
        target_id for target_id in outside_scope_ids
        if axis_by_target.get(target_id, {}).get("coverage_status") == "PENDING_SOURCE_FREEZE"
    )
    out_of_scope_ids = sorted(set(outside_scope_ids).difference(pending_scope_ids))
    e_pre = [row for row in mapped_candidates if row["axis_ids"]]
    redundancy = evaluate_redundancy_pairs(
        pair_records,
        approved_human_reviewer_ids=reviewers,
    )
    removed = set(redundancy["removed_target_ids"])
    e_nr = [row for row in e_pre if row["target_id"] not in removed]
    e_pre_coverable_axes = set().union(
        *(set(row["axis_ids"]) for row in e_pre)
    ) if e_pre else set()

    panel = select_panel(
        e_nr,
        max_core_targets=max_core_targets,
        coverable_axes_in_e_pre=e_pre_coverable_axes,
    )
    selected_ids = panel["selected_target_ids"]
    final_membership = build_pathway_membership(
        pathway_records,
        manual_mappings,
        pathway_scope,
        eligible_target_ids=[row["target_id"] for row in e_pre],
        core_target_ids=selected_ids,
        approved_human_reviewer_ids=reviewers,
    )
    plan = build_selected_structure_plan(
        panel,
        run_id=run_id,
        created_at_utc=created_at_utc,
        config_sha256=config_sha256,
        schema_path=plan_schema_path,
    )

    stage_inputs = snapshot.get("stage_inputs", {})
    stage_outcomes = snapshot.get("stage_outcomes", {})
    if not isinstance(stage_inputs, Mapping) or not isinstance(stage_outcomes, Mapping):
        raise ReplayContractError("stage_inputs and stage_outcomes must be mappings")
    extra_reasons: dict[str, list[str]] = {}
    for target_id in pending_scope_ids:
        extra_reasons[target_id] = ["PATHWAY_MAPPING_PENDING"]
    for target_id in out_of_scope_ids:
        extra_reasons[target_id] = ["OUTSIDE_FROZEN_FUNCTIONAL_SCOPE"]
    for target_id in redundancy["removed_target_ids"]:
        extra_reasons[target_id] = sorted(set(extra_reasons.get(target_id, [])) | {"REDUNDANT_NO_INCREMENT"})
    for target_id in panel["capacity_limited_target_ids"]:
        extra_reasons[target_id] = sorted(set(extra_reasons.get(target_id, [])) | {"CAPACITY_LIMIT"})
    audit = build_candidate_audit(
        mapped_candidates,
        stage_inputs=stage_inputs,
        stage_outcomes=stage_outcomes,
        extra_reason_codes_by_target=extra_reasons,
    )

    revision = None
    production_status = snapshot.get("production_status_by_target")
    if production_status is not None:
        if not isinstance(production_status, Mapping):
            raise ReplayContractError("production_status_by_target must be a mapping")
        revision = revise_panel_after_production(
            e_pre,
            panel,
            production_status,
            redundancy,
            max_core_targets=max_core_targets,
        )

    sensitivity = None
    sensitivity_candidates = snapshot.get("sensitivity_candidates")
    if sensitivity_candidates is not None:
        if not isinstance(sensitivity_candidates, list):
            raise ReplayContractError("sensitivity_candidates must be an array")
        sensitivity = run_sensitivity_analysis(
            sensitivity_candidates,
            max_core_targets=max_core_targets,
        )

    result = {
        "schema_version": "1.1",
        "replay_status": "PASS",
        "offline": True,
        "network_calls": 0,
        "run_id": run_id,
        "e_pre_target_ids": sorted(row["target_id"] for row in e_pre),
        "e_nr_target_ids": sorted(row["target_id"] for row in e_nr),
        "outside_frozen_functional_scope_target_ids": out_of_scope_ids,
        "pathway_mapping_pending_target_ids": pending_scope_ids,
        "redundancy_result": redundancy,
        "panel_result": panel,
        "pathway_result": final_membership,
        "selected_structure_plan": plan,
        "candidate_audit": audit,
        "panel_revision_result": revision,
        "sensitivity_result": sensitivity,
        "hashes": {
            "candidate_set_sha256": panel["candidate_set_sha256"],
            "selection_trace_sha256": _sha256(panel["trace"]),
            "candidate_audit_sha256": _sha256(audit["candidate_audit_rows"]),
            "funnel_metrics_sha256": _sha256(audit["funnel_metrics"]),
            "pathway_membership_sha256": _sha256(final_membership),
            "redundancy_decisions_sha256": _sha256(redundancy["pair_decisions"]),
            "panel_revision_trace_sha256": _sha256(revision["panel_revision_trace"]) if revision else None,
            "sensitivity_result_sha256": _sha256(sensitivity) if sensitivity else None,
            "plan_sha256": plan["plan_sha256"],
        },
        "comparison": {
            "status": "NOT_REQUESTED",
            "differences": [],
        },
    }

    expected = snapshot.get("expected")
    if expected is not None:
        if not isinstance(expected, Mapping):
            raise ReplayContractError("snapshot.expected must be an object")
        comparisons = {
            "selected_target_ids": result["panel_result"]["selected_target_ids"],
            "redundancy_removed_target_ids": result["redundancy_result"]["removed_target_ids"],
            "candidate_set_sha256": result["hashes"]["candidate_set_sha256"],
            "selection_trace_sha256": result["hashes"]["selection_trace_sha256"],
            "candidate_audit_sha256": result["hashes"]["candidate_audit_sha256"],
            "funnel_metrics_sha256": result["hashes"]["funnel_metrics_sha256"],
            "pathway_membership_sha256": result["hashes"]["pathway_membership_sha256"],
            "redundancy_decisions_sha256": result["hashes"]["redundancy_decisions_sha256"],
            "plan_sha256": result["hashes"]["plan_sha256"],
        }
        if result["hashes"]["panel_revision_trace_sha256"] is not None:
            comparisons["panel_revision_trace_sha256"] = result["hashes"]["panel_revision_trace_sha256"]
        if result["hashes"]["sensitivity_result_sha256"] is not None:
            comparisons["sensitivity_result_sha256"] = result["hashes"]["sensitivity_result_sha256"]
        differences = []
        for key, actual in comparisons.items():
            if key in expected and expected[key] != actual:
                differences.append({
                    "field": key,
                    "expected": expected[key],
                    "actual": actual,
                })
        result["comparison"] = {
            "status": "PASS" if not differences else "MISMATCH",
            "differences": differences,
        }
        if differences:
            raise ReplayMismatchError(
                "Offline replay differs from frozen expected values: "
                + "; ".join(row["field"] for row in differences)
            )
    return result


def write_replay_output(
    replay_result: Mapping[str, Any],
    output_path: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    path = Path(output_path)
    try:
        root = ensure_writable_runtime_dir(
            path.parent,
            repo_root=repo_root or _REPOSITORY_ROOT,
        )
    except ReadOnlyBoundaryError as exc:
        raise ReplayContractError(f"Replay output must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=root, prefix=f".{path.name}.", suffix=".tmp")
    try:
        payload = json.dumps(
            replay_result,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        ).encode("utf-8") + b"\n"
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="RA-TS-1.1 zero-network offline decision replay"
    )
    parser.add_argument("--offline", action="store_true", required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plan-schema", type=Path)
    parser.add_argument("--snapshot-schema", type=Path)
    args = parser.parse_args(argv)
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    result = run_offline_replay(
        snapshot,
        offline=args.offline,
        plan_schema_path=args.plan_schema,
        snapshot_schema_path=args.snapshot_schema,
    )
    path = write_replay_output(result, args.output)
    print(json.dumps({
        "status": result["replay_status"],
        "offline": result["offline"],
        "network_calls": result["network_calls"],
        "output": str(path),
        "plan_sha256": result["hashes"]["plan_sha256"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "OfflineReplayViolationError",
    "ReplayContractError",
    "ReplayMismatchError",
    "run_offline_replay",
    "write_replay_output",
]
