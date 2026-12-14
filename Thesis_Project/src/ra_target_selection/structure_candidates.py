"""Deterministic experimental structure discovery, ranking, and ligand-instance selection (A5)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from common.hashing import ContractError


class StructureCandidateContractError(ContractError):
    """Raised when a structure candidate violates the frozen S3A input contract."""

    exit_code = 2


_COVALENT_MARKERS = {"COVALENT", "COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING"}
_COVERAGE_ORDER = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "UNCLASSIFIED": 0}


def _section(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if config is None:
        return {}
    if not isinstance(config, Mapping):
        raise StructureCandidateContractError("config must be a mapping")
    value = config.get("structure", config)
    if not isinstance(value, Mapping):
        raise StructureCandidateContractError("config.structure must be a mapping")
    return value


def _finite_number(value: Any, *, label: str, allow_none: bool = False) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool):
        raise StructureCandidateContractError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise StructureCandidateContractError(f"{label} must be a finite number") from exc
    if not math.isfinite(number):
        raise StructureCandidateContractError(f"{label} must be finite")
    return number


def classify_coverage_tier(candidate: Mapping[str, Any]) -> str:
    """Apply the frozen v2 coverage thresholds without imposing a protein-length floor."""
    coverage = _finite_number(candidate.get("coverage_fraction"), label="coverage_fraction", allow_none=True)
    residues = _finite_number(candidate.get("covered_residues"), label="covered_residues", allow_none=True)
    coverage = coverage or 0.0
    residues = residues or 0.0
    if coverage >= 0.5 or residues >= 200:
        return "HIGH"
    if coverage >= 0.2 or residues >= 80:
        return "MEDIUM"
    if coverage >= 0.15 or residues >= 20:
        return "LOW"
    return "UNCLASSIFIED"


def rank_structure_candidates(
    candidates: Iterable[Mapping[str, Any]],
    *,
    config: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return a stable queue ordered by domain applicability, covalency, coverage, CCD, resolution, ID."""
    section = _section(config)
    prefer_noncovalent = section.get("prefer_noncovalent_structures", True)
    if not isinstance(prefer_noncovalent, bool):
        raise StructureCandidateContractError("prefer_noncovalent_structures must be boolean")
    rows: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for index, raw in enumerate(candidates):
        if not isinstance(raw, Mapping):
            raise StructureCandidateContractError(f"candidate {index} must be an object")
        row = dict(raw)
        pdb_id = row.get("pdb_id")
        target_id = row.get("target_id")
        if not isinstance(pdb_id, str) or not pdb_id.strip():
            raise StructureCandidateContractError(f"candidate {index} has no opaque pdb_id")
        if not isinstance(target_id, str) or not target_id.strip():
            raise StructureCandidateContractError(f"candidate {index} has no target_id")
        key = (target_id.strip(), pdb_id.strip().upper())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        row["pdb_id"] = pdb_id.strip()
        row["coverage_tier"] = classify_coverage_tier(row)
        row["coverage_rank"] = _COVERAGE_ORDER[row["coverage_tier"]]
        row["functional_domain_applicable"] = row.get("functional_domain_applicable") is True
        covalent = str(row.get("covalent_status", "NON_COVALENT")).upper() in _COVALENT_MARKERS
        row["covalent_sort_rank"] = 1 if covalent and prefer_noncovalent else 0
        row["ccd_screen_confidence"] = _finite_number(
            row.get("ccd_screen_confidence", 0.0), label="ccd_screen_confidence"
        )
        row["resolution_A"] = _finite_number(
            row.get("resolution_A"), label="resolution_A", allow_none=True
        )
        rows.append(row)

    rows.sort(
        key=lambda row: (
            not row["functional_domain_applicable"],
            row["covalent_sort_rank"],
            -row["coverage_rank"],
            -float(row["ccd_screen_confidence"]),
            row["resolution_A"] is None,
            row["resolution_A"] if row["resolution_A"] is not None else math.inf,
            row["pdb_id"].casefold(),
            row["pdb_id"],
        )
    )
    for rank, row in enumerate(rows, start=1):
        row["queue_rank"] = rank
    return rows


def should_expand_review_scope(
    *,
    qualified_model_count: int,
    reviewed_count: int,
    total_count: int,
) -> bool:
    """Expand Top-10 to Top-30 only when the first scope yields zero qualified models."""
    values = (qualified_model_count, reviewed_count, total_count)
    if any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in values):
        raise StructureCandidateContractError("review counts must be non-negative integers")
    if reviewed_count > total_count or qualified_model_count > reviewed_count:
        raise StructureCandidateContractError("review counts are internally inconsistent")
    return qualified_model_count == 0 and reviewed_count >= 10 and total_count > reviewed_count


def choose_ligand_instance(instances: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Select one exact ligand instance by occupancy, then stable locator/altloc ordering."""
    rows: list[dict[str, Any]] = []
    for index, raw in enumerate(instances):
        if not isinstance(raw, Mapping):
            raise StructureCandidateContractError(f"ligand instance {index} must be an object")
        row = dict(raw)
        for field in ("entity_id", "label_asym_id", "auth_asym_id", "residue_number", "ccd_id"):
            if field not in row or row[field] is None or str(row[field]).strip() == "":
                raise StructureCandidateContractError(f"ligand instance is missing {field}")
        occupancy = _finite_number(row.get("occupancy", 0.0), label="occupancy")
        if occupancy < 0 or occupancy > 1:
            raise StructureCandidateContractError("ligand occupancy must be within [0, 1]")
        row["occupancy"] = occupancy
        row["altloc"] = row.get("altloc")
        rows.append(row)
    if not rows:
        raise StructureCandidateContractError("at least one ligand instance is required")
    rows.sort(
        key=lambda row: (
            -row["occupancy"],
            str(row["entity_id"]),
            str(row["label_asym_id"]),
            str(row["auth_asym_id"]),
            int(row["residue_number"]),
            str(row.get("altloc") or ""),
            str(row["ccd_id"]),
        )
    )
    selected = rows[0]
    return {key: value for key, value in selected.items() if key != "occupancy"} | {
        "occupancy": selected["occupancy"]
    }


__all__ = [
    "StructureCandidateContractError",
    "classify_coverage_tier",
    "choose_ligand_instance",
    "rank_structure_candidates",
    "should_expand_review_scope",
]
