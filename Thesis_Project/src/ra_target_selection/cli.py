"""RA-TS-1.1 command-line entry point.

Commands with complete deterministic implementations execute locally. Commands whose live
source or CKB_process_v2 integration is unavailable in the web sandbox return an explicit
BLOCKED_TECHNICAL result rather than fabricating a successful stage.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from ra_target_selection.audit import AuditContractError
from ra_target_selection.panel_selection import (
    build_prequalified_candidates,
    build_selected_structure_plan,
    select_panel,
    write_panel_outputs,
)
from ra_target_selection.preflight import PreflightContractError, run_preflight
from ra_target_selection.release import ReleaseContractError, freeze_release, validate_release
from ra_target_selection.replay import run_offline_replay, write_replay_output
from ra_target_selection.redundancy import evaluate_redundancy_pairs

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_CONFIG = _REPOSITORY_ROOT / "configs" / "selection_config.yaml"
_COMMANDS = (
    "preflight", "discover", "normalize", "evidence", "qualify",
    "select", "prepare", "validate", "freeze", "replay",
)


class CliContractError(ValueError):
    """Raised when a CLI input or run-directory contract is invalid."""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CliContractError(f"Cannot read valid JSON from {path}: {exc}") from exc


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temp.replace(path)


def _blocked_stage(command: str, run_dir: Path, reason: str) -> int:
    run_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema_version": "1.0",
        "stage": command,
        "status": "BLOCKED_TECHNICAL",
        "reason_code": "STAGE_ADAPTER_NOT_AVAILABLE_IN_WEB_SANDBOX",
        "message": reason,
        "production_started": False,
        "source_calls_made": False,
    }
    _write_json(run_dir / f"{command}_status.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 3


def _run_select(run_dir: Path, config_path: Path) -> int:
    inputs_path = run_dir / "selection_inputs.json"
    inputs = _read_json(inputs_path)
    if not isinstance(inputs, dict):
        raise CliContractError("selection_inputs.json must contain an object")
    pathway_membership = inputs["pathway_membership"]
    prequalified = build_prequalified_candidates(
        inputs["s1_candidates"],
        inputs["disease_decisions"],
        inputs["chemistry_summary"],
        inputs["structure_quality_records"],
        inputs["structure_candidate_queues"],
        pathway_membership,
        verified_increment_by_target=inputs.get("verified_increment_by_target"),
        approved_human_reviewer_ids=inputs.get("approved_human_reviewer_ids", []),
    )
    pair_result = evaluate_redundancy_pairs(
        inputs.get("pair_records", []),
        approved_human_reviewer_ids=inputs.get("approved_human_reviewer_ids", []),
    )
    removed = set(pair_result["removed_target_ids"])
    e_nr = [
        row for row in prequalified["e_pre_candidates"]
        if row["target_id"] not in removed
    ]
    max_targets = inputs.get("max_core_targets", 200)
    selection = select_panel(
        e_nr,
        max_core_targets=max_targets,
        coverable_axes_in_e_pre=set().union(
            *(set(row["axis_ids"]) for row in prequalified["e_pre_candidates"])
        ) if prequalified["e_pre_candidates"] else set(),
    )
    metadata = inputs.get("run_metadata", {})
    plan = build_selected_structure_plan(
        selection,
        run_id=metadata.get("run_id", run_dir.name),
        created_at_utc=metadata.get("created_at_utc", ""),
        config_sha256=metadata.get("config_sha256", ""),
    )
    outputs = write_panel_outputs(
        selection,
        plan,
        run_dir / "selection",
    )
    _write_json(run_dir / "prequalified_candidates.json", prequalified)
    _write_json(run_dir / "redundancy_result.json", pair_result)
    _write_json(run_dir / "panel_selection_result.json", selection)
    print(json.dumps({
        "status": "PASS",
        "e_pre_count": prequalified["e_pre_count"],
        "e_nr_count": len(e_nr),
        "selected_count": selection["selected_count"],
        "plan_sha256": plan["plan_sha256"],
        "outputs": {name: str(path) for name, path in outputs.items()},
    }, ensure_ascii=False, indent=2))
    return 0


def _release_inputs(run_dir: Path) -> dict[str, Any]:
    value = _read_json(run_dir / "release_inputs.json")
    if not isinstance(value, dict):
        raise CliContractError("release_inputs.json must contain an object")
    required = (
        "core_target_records", "resolved_config", "source_manifest",
        "production_by_target", "index_snapshot",
    )
    missing = [key for key in required if key not in value]
    if missing:
        raise CliContractError("release_inputs.json missing: " + ", ".join(missing))
    return value


def _run_validate(run_dir: Path) -> int:
    inputs = _release_inputs(run_dir)
    result = validate_release(
        inputs["core_target_records"],
        inputs["resolved_config"],
        inputs["source_manifest"],
        inputs["production_by_target"],
        inputs["index_snapshot"],
    )
    _write_json(run_dir / "validation_report.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["status"] == "PASS":
        return 0
    if result["status"] == "BLOCKED":
        return 4
    return 5


def _run_freeze(run_dir: Path) -> int:
    inputs = _release_inputs(run_dir)
    validation = validate_release(
        inputs["core_target_records"],
        inputs["resolved_config"],
        inputs["source_manifest"],
        inputs["production_by_target"],
        inputs["index_snapshot"],
    )
    _write_json(run_dir / "validation_report.json", validation)
    if not validation["freeze_allowed"]:
        print(json.dumps(validation, ensure_ascii=False, indent=2))
        return 5 if validation["status"] == "FAIL" else 4
    outputs = freeze_release(
        validation,
        inputs["core_target_records"],
        inputs.get("structure_records", []),
        run_dir / "release",
        release_id=inputs.get("release_id", run_dir.name),
        resolved_config=inputs["resolved_config"],
        source_manifest=inputs["source_manifest"],
        source_revision=inputs.get("source_revision", "NOT_RECORDED"),
    )
    print(json.dumps({
        "status": "PASS",
        "release_id": inputs.get("release_id", run_dir.name),
        "outputs": {name: str(path) for name, path in outputs.items()},
    }, ensure_ascii=False, indent=2))
    return 0


def _run_replay(run_dir: Path, out_dir: Path) -> int:
    snapshot_path = run_dir / "offline_replay_snapshot.json"
    snapshot = _read_json(snapshot_path)
    result = run_offline_replay(snapshot, offline=True)
    output_path = out_dir / "offline_replay_result.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_replay_output(result, output_path)
    print(json.dumps({
        "status": result["replay_status"],
        "network_calls": result["network_calls"],
        "output": str(output_path),
        "plan_sha256": result["hashes"]["plan_sha256"],
    }, ensure_ascii=False, indent=2))
    return 0 if result["replay_status"] == "PASS" else 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ra-target-selection")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in _COMMANDS:
        sub = subparsers.add_parser(command)
        sub.add_argument("--config", type=Path, default=_DEFAULT_CONFIG)
        sub.add_argument("--run-dir", type=Path, required=True)
        sub.add_argument("--resume", action="store_true")
        sub.add_argument("--refresh-sources", action="store_true")
        sub.add_argument("--offline", action="store_true")
        if command == "replay":
            sub.add_argument("--out-dir", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        run_dir = args.run_dir.expanduser()
        if args.refresh_sources and run_dir.exists():
            raise CliContractError(
                "--refresh-sources must use a new run directory; existing run directories are never overwritten"
            )
        if args.command == "preflight":
            result = run_preflight(
                args.config,
                run_dir,
                offline=args.offline,
            )
            print(json.dumps({
                "status": result["status"],
                "exit_code": result["exit_code"],
                "outputs": result["outputs"],
                "network_calls": result["network_calls"],
            }, ensure_ascii=False, indent=2))
            return result["exit_code"]
        if args.command == "select":
            return _run_select(run_dir, args.config)
        if args.command == "validate":
            return _run_validate(run_dir)
        if args.command == "freeze":
            return _run_freeze(run_dir)
        if args.command == "replay":
            if not args.offline:
                raise CliContractError("replay requires explicit --offline")
            return _run_replay(run_dir, args.out_dir)
        if args.command == "prepare":
            return _blocked_stage(
                args.command,
                run_dir,
                "The web sandbox has no local CKB_process_v2 M2/M4/M5/M6/M8 runtime or SYBYL/Docker installation. "
                "Use the tested injected ProductionBackend contract; real preparation is not run here.",
            )
        return _blocked_stage(
            args.command,
            run_dir,
            f"The {args.command} live source/curation adapter is not wired into the web CLI. "
            "No source response or scientific decision has been fabricated.",
        )
    except (CliContractError, PreflightContractError, ReleaseContractError, ValueError, OSError) as exc:
        print(json.dumps({
            "status": "CONTRACT_ERROR",
            "reason": str(exc),
            "exit_code": 2,
        }, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["CliContractError", "build_parser", "main"]
