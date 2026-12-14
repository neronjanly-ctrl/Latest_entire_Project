"""T01–T28 acceptance matrix builder from actual pytest JUnit evidence."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import os
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_ACCEPTANCE_FILES = (
    "test_identity_and_scopes.py",
    "test_disease_evidence.py",
    "test_chemistry.py",
    "test_structure_quality_and_dedup.py",
    "test_axis_mapping.py",
    "test_redundancy.py",
    "test_pathways_redundancy_panel_replay.py",
    "test_production_adapter_and_release.py",
)
_TEST_ID_RE = re.compile(r"^test_t(0[1-9]|1[0-9]|2[0-8])_")


class AcceptanceContractError(ValueError):
    """Raised when T01–T28 coverage or JUnit evidence is incomplete or malformed."""


def build_acceptance_test_index(test_root: Path | str) -> dict[str, list[str]]:
    """Discover the frozen T01–T28 node IDs from the dedicated W1+W3 acceptance files."""
    root = Path(test_root)
    index: dict[str, list[str]] = defaultdict(list)
    for filename in _ACCEPTANCE_FILES:
        path = root / filename
        if not path.is_file():
            raise AcceptanceContractError(f"Required acceptance test file is missing: {path}")
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"^def (test_[A-Za-z0-9_]+)\(", text, flags=re.MULTILINE):
            test_name = match.group(1)
            id_match = _TEST_ID_RE.match(test_name)
            if id_match:
                index[f"T{id_match.group(1)}"].append(f"{filename}::{test_name}")
    expected = {f"T{i:02d}" for i in range(1, 29)}
    missing = sorted(expected.difference(index))
    if missing:
        raise AcceptanceContractError("T01–T28 test coverage is missing: " + ", ".join(missing))
    return {key: sorted(values) for key, values in sorted(index.items())}


def _junit_results(junit_xml: Path | str) -> dict[str, str]:
    path = Path(junit_xml)
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise AcceptanceContractError(f"Cannot parse pytest JUnit XML {path}: {exc}") from exc
    results: dict[str, str] = {}
    for case in root.iter("testcase"):
        name = case.attrib.get("name", "")
        outcome = "PASS"
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "FAIL"
        elif case.find("skipped") is not None:
            outcome = "NOT_RUN"
        results[name] = outcome
    return results


def build_acceptance_manifest(
    test_root: Path | str,
    junit_xml: Path | str,
    *,
    historical_asset_status: str,
    run_id: str = "",
) -> dict[str, Any]:
    if historical_asset_status not in {"PASS", "BLOCKED_ENV", "NOT_RUN", "FAIL"}:
        raise AcceptanceContractError("historical_asset_status must be PASS/BLOCKED_ENV/NOT_RUN/FAIL")
    index = build_acceptance_test_index(test_root)
    results = _junit_results(junit_xml)
    checks = []
    for test_id, node_ids in index.items():
        statuses = []
        for node_id in node_ids:
            test_name = node_id.split("::", 1)[1]
            statuses.append(results.get(test_name, "NOT_RUN"))
        if "FAIL" in statuses:
            status = "FAIL"
        elif "NOT_RUN" in statuses or not statuses:
            status = "NOT_RUN"
        else:
            status = "PASS"
        checks.append({
            "check_id": test_id,
            "status": status,
            "test_node_ids": node_ids,
            "observed_test_statuses": statuses,
        })

    history_status = "BLOCKED" if historical_asset_status == "BLOCKED_ENV" else historical_asset_status
    checks.append({
        "check_id": "HISTORICAL_ASSET_SHA256",
        "status": history_status,
        "evidence": "External read-only EXP1_/ExpA_v2/inputs/targets_64.txt",
        "note": "A blocked or unrun historical-root check is never represented as PASS.",
    })
    statuses = [row["status"] for row in checks]
    overall = (
        "FAIL" if "FAIL" in statuses
        else "BLOCKED" if any(status in {"BLOCKED", "NOT_RUN"} for status in statuses)
        else "PASS"
    )
    return {
        "schema_version": "1.0",
        "protocol_version": "RA-TS-1.1",
        "run_id": run_id,
        "overall_status": overall,
        "acceptance_check_count": len(checks),
        "t01_t28_all_pass": all(row["status"] == "PASS" for row in checks if row["check_id"].startswith("T")),
        "checks": checks,
        "source": "pytest JUnit XML; no inferred or fabricated PASS statuses",
    }


def write_acceptance_manifest(
    manifest: dict[str, Any],
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    try:
        root = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise AcceptanceContractError(f"Acceptance output must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    path = root / "acceptance_manifest.json"
    fd, temp_name = tempfile.mkstemp(dir=root, prefix=".acceptance-manifest.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the RA-TS-1.1 T01–T28 acceptance manifest")
    parser.add_argument("--test-root", type=Path, required=True)
    parser.add_argument("--junit-xml", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--historical-asset-status", choices=("PASS", "BLOCKED_ENV", "NOT_RUN", "FAIL"),
                        required=True)
    parser.add_argument("--run-id", default="")
    args = parser.parse_args(argv)
    manifest = build_acceptance_manifest(
        args.test_root,
        args.junit_xml,
        historical_asset_status=args.historical_asset_status,
        run_id=args.run_id,
    )
    output = write_acceptance_manifest(manifest, args.output_dir)
    print(json.dumps({
        "overall_status": manifest["overall_status"],
        "t01_t28_all_pass": manifest["t01_t28_all_pass"],
        "output": str(output),
    }, ensure_ascii=False, indent=2))
    return 0 if manifest["overall_status"] == "PASS" else 4 if manifest["overall_status"] == "BLOCKED" else 5


__all__ = [
    "AcceptanceContractError",
    "build_acceptance_manifest",
    "build_acceptance_test_index",
    "write_acceptance_manifest",
]


if __name__ == "__main__":
    raise SystemExit(main())
