"""RA-TS-1.1 seven-axis pathway adapter and dual-coverage accounting."""

from __future__ import annotations

import csv
import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from m4_benchmark.axis_mapping import AxisMappingContractError, build_axis_coverage
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_AXIS_IDS = {f"A0{i}" for i in range(1, 8)}


def compute_axis_coverage_metrics(
    core_covered_axis_ids: Iterable[str],
    coverable_axes_in_e_pre: Iterable[str],
) -> dict[str, Any]:
    """Keep total seven-axis coverage distinct from coverage among E_pre-coverable axes."""
    covered = set(core_covered_axis_ids)
    coverable = set(coverable_axes_in_e_pre)
    if not covered.issubset(_AXIS_IDS):
        raise AxisMappingContractError("core_covered_axis_ids must be within A01..A07")
    if not coverable.issubset(_AXIS_IDS):
        raise AxisMappingContractError("coverable_axes_in_e_pre must be within A01..A07")
    if not covered.issubset(coverable):
        raise AxisMappingContractError("core-covered axes must be a subset of E_pre-coverable axes")
    return {
        "covered_axis_count": len(covered),
        "core_axis_coverage": len(covered) / 7,
        "coverable_axis_count_in_e_pre": len(coverable),
        "selection_axis_coverage": (
            len(covered) / len(coverable) if coverable else "NA"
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
    core_target_ids: Iterable[str],
    approved_human_reviewer_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Map all evidence, then calculate E_pre coverability and final-core coverage separately."""
    result = build_axis_coverage(
        pathway_records,
        manual_mappings,
        config,
        approved_human_reviewer_ids=approved_human_reviewer_ids,
    )
    eligible = set(eligible_target_ids)
    core = set(core_target_ids)
    if not core.issubset(eligible):
        raise AxisMappingContractError("core_target_ids must be a subset of eligible_target_ids (E_pre)")
    for target_id in sorted((eligible | core).difference(result["targets"])):
        result["targets"][target_id] = {
            "target_id": target_id,
            "axis_ids": [],
            "distinct_supported_axes": 0,
            "evidence_by_axis": {},
            "coverage_status": (
                "PENDING_SOURCE_FREEZE" if result["reactome_release"] is None
                else "NO_VERIFIED_AXIS_COVERAGE"
            ),
        }

    eligible_axes_by_target = {
        target_id: set(result["targets"][target_id]["axis_ids"])
        for target_id in eligible
    }
    core_axes_by_target = {
        target_id: set(result["targets"][target_id]["axis_ids"])
        for target_id in core
    }
    coverable_axes = set().union(*eligible_axes_by_target.values()) if eligible_axes_by_target else set()
    covered_axes = set().union(*core_axes_by_target.values()) if core_axes_by_target else set()

    per_axis: dict[str, Any] = {}
    for axis_id in sorted(_AXIS_IDS):
        eligible_axis_targets = {
            target_id for target_id, axis_ids in eligible_axes_by_target.items() if axis_id in axis_ids
        }
        core_axis_targets = {
            target_id for target_id, axis_ids in core_axes_by_target.items() if axis_id in axis_ids
        }
        relation_counts: dict[str, int] = {}
        for relation in (
            "DIRECT_PARTICIPANT",
            "SUPPORTED_UPSTREAM",
            "SUPPORTED_DOWNSTREAM",
        ):
            relation_targets = {
                target_id
                for target_id in core_axis_targets
                for evidence in result["targets"][target_id]["evidence_by_axis"].get(axis_id, [])
                if evidence.get("relation") == relation
            }
            relation_counts[relation] = len(relation_targets)
        per_axis[axis_id] = {
            "eligible_target_count": len(eligible_axis_targets),
            "core_target_count": len(core_axis_targets),
            "direct_participant_target_count": relation_counts["DIRECT_PARTICIPANT"],
            "supported_upstream_target_count": relation_counts["SUPPORTED_UPSTREAM"],
            "supported_downstream_target_count": relation_counts["SUPPORTED_DOWNSTREAM"],
        }

    result["coverage_metrics"] = compute_axis_coverage_metrics(covered_axes, coverable_axes)
    result["per_axis_counts"] = per_axis
    result["eligible_target_count"] = len(eligible)
    result["core_target_count"] = len(core)
    return result


def write_axis_membership(
    result: Mapping[str, Any],
    output_path: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    """Write a stable evidence-level TSV outside protected source/history roots."""
    path = Path(output_path)
    try:
        root = ensure_writable_runtime_dir(path.parent, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise AxisMappingContractError(
            f"axis_membership.tsv must be outside protected roots: {exc}"
        ) from exc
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
                    "pmid": evidence.get("pmid") or "",
                    "doi": evidence.get("doi") or "",
                    "excerpt_locator": evidence.get("excerpt_locator") or "",
                    "sub_branch": evidence.get("sub_branch") or "",
                    "reviewer_id": evidence.get("reviewer_id") or "",
                })
    rows.sort(
        key=lambda row: (
            row["target_id"], row["axis_id"], row["relation"], row["evidence_id"]
        )
    )
    fields = [
        "target_id", "axis_id", "relation", "evidence_id", "source",
        "reactome_release", "pathway_id", "pmid", "doi", "excerpt_locator",
        "sub_branch", "reviewer_id",
    ]
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=fields, delimiter="\t", lineterminator="\n"
            )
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
