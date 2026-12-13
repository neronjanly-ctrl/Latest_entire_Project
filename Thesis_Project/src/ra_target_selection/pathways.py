"""RA-TS-1.1 seven-axis pathway adapter and dual-coverage accounting."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from m4_benchmark.axis_mapping import AxisMappingContractError, build_axis_coverage
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def compute_axis_coverage_metrics(
    covered_axis_ids: Iterable[str],
    coverable_axes_in_e_pre: Iterable[str],
) -> dict[str, Any]:
    covered = set(covered_axis_ids)
    coverable = set(coverable_axes_in_e_pre)
    if not covered.issubset({f"A0{i}" for i in range(1, 8)}):
        raise AxisMappingContractError("covered_axis_ids must be within A01..A07")
    if not coverable.issubset({f"A0{i}" for i in range(1, 8)}):
        raise AxisMappingContractError("coverable_axes_in_e_pre must be within A01..A07")
    return {
        "covered_axis_count": len(covered),
        "core_axis_coverage": len(covered) / 7,
        "coverable_axis_count_in_e_pre": len(coverable),
        "selection_axis_coverage": (
            len(covered & coverable) / len(coverable) if coverable else "NA"
        ),
        "covered_axis_ids": sorted(covered),
        "coverable_axis_ids_in_e_pre": sorted(coverable),
    }


def build_pathway_membership(
    pathway_records: Iterable[Mapping[str, Any]],
    manual_mappings: Iterable[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    eligible_target_ids: Iterable[str],
    approved_human_reviewer_ids: Iterable[str] = (),
) -> dict[str, Any]:
    result = build_axis_coverage(
        pathway_records,
        manual_mappings,
        config,
        approved_human_reviewer_ids=approved_human_reviewer_ids,
    )
    eligible = set(eligible_target_ids)
    covered_axes = {
        axis_id
        for target_id in eligible
        for axis_id in result["targets"].get(target_id, {}).get("axis_ids", [])
    }
    coverable_axes = {
        axis_id
        for axis in config.get("axes", [])
        for axis_id in [axis["axis_id"]]
        if any(
            target_id in eligible and axis_id in target.get("axis_ids", [])
            for target_id, target in result["targets"].items()
        )
    }
    result["coverage_metrics"] = compute_axis_coverage_metrics(covered_axes, coverable_axes)
    result["eligible_target_count"] = len(eligible)
    return result


def write_axis_membership(
    result: Mapping[str, Any],
    output_path: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    path = Path(output_path)
    try:
        root = ensure_writable_runtime_dir(path.parent, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise AxisMappingContractError(f"axis_membership.tsv must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=root, prefix=".axis-membership.", suffix=".tmp")
    rows = []
    for target_id, target in result["targets"].items():
        for axis_id, evidence_rows in target["evidence_by_axis"].items():
            for evidence in evidence_rows:
                rows.append({
                    "target_id": target_id,
                    "axis_id": axis_id,
                    "relation": evidence.get("relation", ""),
                    "evidence_id": evidence["evidence_id"],
                    "source": evidence["source"],
                    "reactome_release": evidence.get("reactome_release") or "",
                    "pathway_id": evidence.get("pathway_id") or "",
                    "sub_branch": evidence.get("sub_branch") or "",
                    "reviewer_id": evidence.get("reviewer_id") or "",
                })
    rows.sort(key=lambda row: (row["target_id"], row["axis_id"], row["relation"], row["evidence_id"]))
    fields = [
        "target_id", "axis_id", "relation", "evidence_id", "source",
        "reactome_release", "pathway_id", "sub_branch", "reviewer_id",
    ]
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return path


__all__ = [
    "AxisMappingContractError",
    "build_axis_coverage",
    "build_pathway_membership",
    "compute_axis_coverage_metrics",
    "write_axis_membership",
]
