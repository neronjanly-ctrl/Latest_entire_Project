"""Pairwise cross-protein redundancy review with five-condition human signoff (RA-TS-1.1 §8.3)."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from common.hashing import ContractError, validate_json_schema
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.curation import CurationSignatureError, validate_curation_decision
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_REDUNDANCY_SCHEMA = _REPOSITORY_ROOT / "schemas" / "redundancy_decisions.schema.json"
_CONDITION_FIELDS = (
    "condition_1_disease_function_covered",
    "condition_2_no_site_state_pocket_increment",
    "condition_3_no_unique_chemical_increment",
    "condition_4_no_selectivity_clinical_need",
    "condition_5_representative_is_eligible",
)


class RedundancyContractError(ContractError):
    """Raised when pairwise redundancy evidence or removal decisions violate the frozen contract."""


def compute_ligand_jaccard(left_ligand_ids: Iterable[str], right_ligand_ids: Iterable[str]) -> float:
    left = {item.strip() for item in left_ligand_ids if isinstance(item, str) and item.strip()}
    right = {item.strip() for item in right_ligand_ids if isinstance(item, str) and item.strip()}
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _condition_evidence_complete(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    for field in _CONDITION_FIELDS:
        refs = value.get(field)
        if not isinstance(refs, list) or not refs:
            return False
        if any(not isinstance(ref, str) or not ref.strip() for ref in refs):
            return False
    return True


def _pair_precheck(
    row: Mapping[str, Any],
    *,
    homology_identity_min: float,
    homology_coverage_min: float,
    ligand_jaccard_min: float,
) -> dict[str, Any]:
    pair_id = row.get("pair_id")
    left = row.get("left_target_id")
    right = row.get("right_target_id")
    if not isinstance(pair_id, str) or not pair_id.strip():
        raise RedundancyContractError("pair_id must be non-empty")
    if not isinstance(left, str) or not isinstance(right, str) or not left or not right:
        raise RedundancyContractError(f"{pair_id}: left_target_id/right_target_id must be non-empty")
    if left == right or row.get("same_identity") is True:
        return {
            "pair_id": pair_id,
            "left_target_id": left,
            "right_target_id": right,
            "homology_flag": False,
            "homology_review_candidate": False,
            "ligand_jaccard": None,
            "status": "SAME_IDENTITY_MERGE",
            "review_disposition": "SAME_CANONICAL_UNIPROT_IDENTITY",
            "reason_code": "SAME_TARGET_IDENTITY",
            "remove_target_id": None,
            "representative_target_id": left,
        }

    identity = _number(row.get("sequence_identity"))
    coverage = _number(row.get("bidirectional_coverage"))
    same_family = row.get("same_family") is True
    homology_flag = same_family or (
        identity is not None
        and coverage is not None
        and identity >= homology_identity_min
        and coverage >= homology_coverage_min
    )
    ligand_jaccard = _number(row.get("ligand_jaccard"))
    if ligand_jaccard is None:
        left_ligands = row.get("left_ligand_ids")
        right_ligands = row.get("right_ligand_ids")
        if isinstance(left_ligands, (list, tuple)) and isinstance(right_ligands, (list, tuple)):
            ligand_jaccard = compute_ligand_jaccard(left_ligands, right_ligands)

    result = {
        "pair_id": pair_id,
        "left_target_id": left,
        "right_target_id": right,
        "same_family": same_family,
        "sequence_identity": identity,
        "bidirectional_coverage": coverage,
        "homology_flag": homology_flag,
        "homology_review_candidate": homology_flag,
        "ligand_jaccard": ligand_jaccard,
        "remove_target_id": row.get("remove_target_id"),
        "representative_target_id": row.get("representative_target_id"),
        "pair_evidence_hash": row.get("pair_evidence_hash"),
        "condition_evidence": dict(row.get("condition_evidence", {}))
        if isinstance(row.get("condition_evidence"), Mapping) else {},
        "status": None,
        "review_disposition": None,
        "reason_code": None,
    }
    if not homology_flag:
        result.update(
            status="RETAIN_DISTINCT_SEQUENCE",
            review_disposition="HOMOLOGY_THRESHOLD_NOT_MET",
            reason_code="HOMOLOGY_THRESHOLD_NOT_MET",
        )
        return result

    result["status"] = "HOMOLOGY_REVIEW_CANDIDATE"
    if ligand_jaccard is None:
        result.update(
            review_disposition="UNKNOWN_INCREMENT_RETAINED",
            reason_code="LIGAND_JACCARD_UNKNOWN",
        )
        return result
    if ligand_jaccard < ligand_jaccard_min:
        result.update(
            review_disposition="RETAIN_DISTINCT_CHEMICAL_SPACE",
            reason_code="LIGAND_JACCARD_BELOW_THRESHOLD",
        )
        return result

    condition_values = [row.get(field) for field in _CONDITION_FIELDS]
    if any(value is None or not isinstance(value, bool) for value in condition_values):
        result.update(
            review_disposition="UNKNOWN_INCREMENT_RETAINED",
            reason_code="FIVE_CONDITION_EVIDENCE_INCOMPLETE",
        )
        return result
    if any(value is False for value in condition_values):
        result.update(
            review_disposition="RETAIN_INDEPENDENT_INCREMENT",
            reason_code="AT_LEAST_ONE_REDUNDANCY_CONDITION_NOT_MET",
        )
        return result
    if not _condition_evidence_complete(row.get("condition_evidence")):
        result.update(
            review_disposition="UNKNOWN_INCREMENT_RETAINED",
            reason_code="FIVE_CONDITION_CITATIONS_INCOMPLETE",
        )
        return result

    remove_target = row.get("remove_target_id")
    representative = row.get("representative_target_id")
    if not isinstance(remove_target, str) or not isinstance(representative, str):
        result.update(
            review_disposition="HUMAN_REVIEW_REQUIRED_RETAIN",
            reason_code="REPRESENTATIVE_NOT_SPECIFIED",
        )
        return result
    if {remove_target, representative} != {left, right}:
        raise RedundancyContractError(
            f"{pair_id}: representative and removed target must be the two members of the pair"
        )
    result.update(
        review_disposition="PENDING_HUMAN_SIGNOFF",
        reason_code="ALL_FIVE_CONDITIONS_MET_PENDING_HUMAN_SIGNOFF",
    )
    return result


def evaluate_redundancy_pairs(
    pair_records: Iterable[Mapping[str, Any]],
    *,
    approved_human_reviewer_ids: Iterable[str],
    homology_identity_min: float = 0.9,
    homology_coverage_min: float = 0.8,
    ligand_jaccard_min: float = 0.8,
) -> dict[str, Any]:
    """Evaluate explicit pair edges; only direct signed edges to a retained representative may remove."""
    if not (
        0 <= homology_identity_min <= 1
        and 0 <= homology_coverage_min <= 1
        and 0 <= ligand_jaccard_min <= 1
    ):
        raise RedundancyContractError("redundancy thresholds must be within [0,1]")
    if isinstance(approved_human_reviewer_ids, (str, bytes)):
        raise RedundancyContractError("approved_human_reviewer_ids must be an iterable, not a string")
    reviewer_registry = tuple(approved_human_reviewer_ids)

    raw_rows = [dict(row) for row in pair_records]
    pair_ids = [row.get("pair_id") for row in raw_rows]
    if len(pair_ids) != len(set(pair_ids)):
        raise RedundancyContractError("pair_id values must be unique")

    decisions: list[dict[str, Any]] = []
    preliminary_edges: list[dict[str, Any]] = []
    for row in raw_rows:
        result = _pair_precheck(
            row,
            homology_identity_min=homology_identity_min,
            homology_coverage_min=homology_coverage_min,
            ligand_jaccard_min=ligand_jaccard_min,
        )
        if result["review_disposition"] != "PENDING_HUMAN_SIGNOFF":
            decisions.append(result)
            continue

        decision = row.get("curation_decision")
        evidence_hash = row.get("pair_evidence_hash")
        pair_id = str(row["pair_id"])
        remove_target = str(row["remove_target_id"])
        if not isinstance(evidence_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", evidence_hash):
            result.update(
                review_disposition="HUMAN_REVIEW_REQUIRED_RETAIN",
                reason_code="PAIR_EVIDENCE_HASH_MISSING",
            )
            decisions.append(result)
            continue
        if not isinstance(decision, Mapping):
            result.update(
                review_disposition="HUMAN_REVIEW_REQUIRED_RETAIN",
                reason_code="HUMAN_SIGNOFF_MISSING",
            )
            decisions.append(result)
            continue
        try:
            normalized = validate_curation_decision(
                decision,
                expected_evidence_hash=evidence_hash,
                approved_human_reviewer_ids=reviewer_registry,
            )
            if (
                normalized["decision"] != "APPROVE"
                or normalized["target_id"] != remove_target
                or normalized.get("evidence_id") != pair_id
            ):
                raise CurationSignatureError("Signed decision does not bind the exact pair and removed target")
        except CurationSignatureError:
            result.update(
                review_disposition="HUMAN_REVIEW_REQUIRED_RETAIN",
                reason_code="HUMAN_SIGNOFF_INVALID",
            )
            decisions.append(result)
            continue

        result.update(
            review_disposition="SIGNED_REMOVAL_CANDIDATE",
            reason_code="ALL_FIVE_CONDITIONS_HUMAN_SIGNED",
            review_decision_id=normalized["decision_id"],
            reviewer_id=normalized["reviewer_id"],
        )
        preliminary_edges.append(result)
        decisions.append(result)

    removal_targets = {str(row["remove_target_id"]) for row in preliminary_edges}
    terminal_edges: list[dict[str, Any]] = []
    for row in preliminary_edges:
        representative = str(row["representative_target_id"])
        if representative in removal_targets:
            row.update(
                status="HOMOLOGY_REVIEW_CANDIDATE",
                review_disposition="TRANSITIVE_REMOVAL_FORBIDDEN",
                reason_code="REPRESENTATIVE_IS_ITSELF_REMOVED",
            )
        else:
            terminal_edges.append(row)

    representatives_by_remove: dict[str, set[str]] = defaultdict(set)
    for row in terminal_edges:
        representatives_by_remove[str(row["remove_target_id"])].add(
            str(row["representative_target_id"])
        )
    removed: dict[str, str] = {}
    for row in terminal_edges:
        remove_target = str(row["remove_target_id"])
        representative = str(row["representative_target_id"])
        if len(representatives_by_remove[remove_target]) != 1:
            row.update(
                status="HOMOLOGY_REVIEW_CANDIDATE",
                review_disposition="AMBIGUOUS_REPRESENTATIVE_RETAINED",
                reason_code="MULTIPLE_SIGNED_REPRESENTATIVES",
            )
        else:
            row.update(
                status="REDUNDANT_NO_INCREMENT",
                review_disposition="REMOVED_BY_DIRECT_SIGNED_EDGE",
                reason_code="DIRECT_SIGNED_EDGE_TO_RETAINED_REPRESENTATIVE",
            )
            removed[remove_target] = representative

    decisions.sort(key=lambda row: str(row.get("pair_id")))
    result = {
        "schema_version": "1.1",
        "homology_thresholds": {
            "same_family_triggers_review": True,
            "sequence_identity_min": homology_identity_min,
            "bidirectional_coverage_min": homology_coverage_min,
            "ligand_jaccard_min": ligand_jaccard_min,
        },
        "five_condition_fields": list(_CONDITION_FIELDS),
        "pair_decisions": decisions,
        "removed_target_ids": sorted(removed),
        "representative_by_removed_target": dict(sorted(removed.items())),
        "transitive_clustering_removal_allowed": False,
    }
    validate_json_schema(
        result,
        _DEFAULT_REDUNDANCY_SCHEMA,
        error_cls=RedundancyContractError,
        label="Redundancy decisions schema",
    )
    if set(result["removed_target_ids"]) != set(result["representative_by_removed_target"]):
        raise RedundancyContractError("Every removed target must have exactly one retained representative")
    return result


def write_redundancy_decisions(
    result: Mapping[str, Any],
    output_path: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    path = Path(output_path)
    try:
        root = ensure_writable_runtime_dir(path.parent, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise RedundancyContractError(
            f"Redundancy audit must be written outside protected roots: {exc}"
        ) from exc
    root.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=root, prefix=".redundancy.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for row in result["pair_decisions"]:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return path


__all__ = [
    "RedundancyContractError",
    "compute_ligand_jaccard",
    "evaluate_redundancy_pairs",
    "write_redundancy_decisions",
]
