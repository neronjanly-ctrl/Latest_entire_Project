"""Deterministic two-stage <=200 target panel, plan signing, fallback and sensitivity (RA-TS-1.1 §8-§9)."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from common.hashing import ContractError, compute_plan_sha256, validate_json_schema, validate_structure_plan
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.curation import CurationSignatureError, validate_curation_decision
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_AXIS_IDS = {f"A0{i}" for i in range(1, 8)}
_TARGET_ID_RE = re.compile(r"^UP:([A-Z0-9]+)$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DEFAULT_PANEL_SCHEMA = _REPOSITORY_ROOT / "schemas" / "panel_selection_result.schema.json"
_RANKING_KEY_NAMES = (
    "disease_grade_d1_before_d2",
    "structure_grade_q1_before_q2",
    "verified_increment_true_first",
    "distinct_supported_axes_desc",
    "active_scaffold_count_desc",
    "n_active_unique_fp_ready_desc",
    "target_id_asc",
)


class PanelSelectionContractError(ContractError):
    """Raised when E_pre/E_nr, panel selection, sensitivity or plan inputs violate RA-TS-1.1."""


def _nonnegative_int(value: Any, field: str, target_id: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PanelSelectionContractError(f"{target_id}.{field} must be a non-negative integer")
    return value


def _normalize_candidate(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PanelSelectionContractError("Each E_nr candidate must be a mapping")
    row = dict(raw)
    target_id = row.get("target_id")
    if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id):
        raise PanelSelectionContractError("target_id must use canonical UP:<UniProt accession> format")
    if row.get("disease_grade") not in {"D1", "D2"}:
        raise PanelSelectionContractError(f"{target_id}.disease_grade must be D1 or D2")
    if row.get("structure_grade") not in {"Q1", "Q2"}:
        raise PanelSelectionContractError(f"{target_id}.structure_grade must be Q1 or Q2")
    axes = row.get("axis_ids")
    if not isinstance(axes, (list, tuple)) or not axes:
        raise PanelSelectionContractError(f"{target_id}.axis_ids must contain at least one frozen axis")
    if any(axis not in _AXIS_IDS for axis in axes) or len(axes) != len(set(axes)):
        raise PanelSelectionContractError(f"{target_id}.axis_ids must be unique members of A01..A07")
    increment = row.get("verified_increment", False)
    if not isinstance(increment, bool):
        raise PanelSelectionContractError(f"{target_id}.verified_increment must be boolean")
    row["verified_increment"] = increment
    row["axis_ids"] = sorted(axes)
    row["distinct_supported_axes"] = len(row["axis_ids"])
    row["active_scaffold_count"] = _nonnegative_int(
        row.get("active_scaffold_count"), "active_scaffold_count", target_id
    )
    row["n_active_unique_fp_ready"] = _nonnegative_int(
        row.get("n_active_unique_fp_ready"), "n_active_unique_fp_ready", target_id
    )
    if "eligible" in row and row["eligible"] is not True:
        raise PanelSelectionContractError(f"{target_id} is not an E_pre eligible candidate")
    return row


def build_prequalified_candidates(
    s1_candidates: Iterable[Mapping[str, Any]],
    disease_decisions: Iterable[Mapping[str, Any]],
    chemistry_summary: Iterable[Mapping[str, Any]],
    structure_quality_records: Iterable[Mapping[str, Any]],
    structure_candidate_queues: Mapping[str, Iterable[Mapping[str, Any]]],
    pathway_membership: Mapping[str, Any],
    *,
    min_active_unique_fp_ready: int = 15,
    verified_increment_by_target: Mapping[str, Any] | None = None,
    approved_human_reviewer_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Join the signed S1/S2, A4 chemistry, A5 structure and A6 axis outputs into E_pre."""
    if min_active_unique_fp_ready != 15:
        raise PanelSelectionContractError("The formal E_pre chemistry threshold is frozen at 15")
    if not isinstance(structure_candidate_queues, Mapping):
        raise PanelSelectionContractError("structure_candidate_queues must map target_id to ordered candidates")
    targets_map = pathway_membership.get("targets")
    if not isinstance(targets_map, Mapping):
        raise PanelSelectionContractError("pathway_membership.targets must be a mapping")
    increments = verified_increment_by_target or {}
    if isinstance(approved_human_reviewer_ids, (str, bytes)):
        raise PanelSelectionContractError("approved_human_reviewer_ids must be an iterable, not a string")
    reviewer_registry = tuple(approved_human_reviewer_ids)
    unknown_increment_targets = set(increments).difference(s1_candidates if isinstance(s1_candidates, Mapping) else ())
    # Target membership is checked after S1 indexing; do not consume the input iterable here.

    def index_rows(rows: Iterable[Mapping[str, Any]], label: str) -> dict[str, dict[str, Any]]:
        indexed: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, Mapping):
                raise PanelSelectionContractError(f"{label} rows must be mappings")
            target_id = row.get("target_id")
            if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id):
                raise PanelSelectionContractError(f"{label} row has invalid target_id {target_id!r}")
            if target_id in indexed:
                raise PanelSelectionContractError(f"{label} has duplicate target_id {target_id!r}")
            indexed[target_id] = dict(row)
        return indexed

    s1 = index_rows(s1_candidates, "S1")
    unknown_increment_targets = set(increments).difference(s1)
    if unknown_increment_targets:
        raise PanelSelectionContractError(
            "Increment reviews reference targets outside S1: " + ", ".join(sorted(unknown_increment_targets))
        )
    s2 = index_rows(disease_decisions, "S2")
    chemistry = index_rows(chemistry_summary, "A4 chemistry summary")
    quality_by_target: dict[str, list[dict[str, Any]]] = {}
    for raw in structure_quality_records:
        if not isinstance(raw, Mapping):
            raise PanelSelectionContractError("A5 structure quality records must be mappings")
        target_id = raw.get("target_id")
        if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id):
            raise PanelSelectionContractError(f"A5 structure quality row has invalid target_id {target_id!r}")
        quality_by_target.setdefault(target_id, []).append(dict(raw))

    excluded: list[dict[str, Any]] = []
    e_pre: list[dict[str, Any]] = []
    for target_id in sorted(s1):
        identity = s1[target_id]
        if str(identity.get("taxon_id")) != "9606" or identity.get("stage_status") != "PASS":
            excluded.append({"target_id": target_id, "reason_code": "NON_HUMAN_OR_IDENTITY_NOT_PASSED"})
            continue

        disease = s2.get(target_id)
        if disease is None:
            excluded.append({"target_id": target_id, "reason_code": "EVIDENCE_REVIEW_PENDING"})
            continue
        if (
            disease.get("stage_status") != "PASS"
            or disease.get("final_review_status") != "FINAL_APPROVED"
            or disease.get("disease_grade") not in {"D1", "D2"}
        ):
            reason = disease.get("primary_reason_code") or (
                "EVIDENCE_REVIEW_PENDING"
                if disease.get("stage_status") == "PENDING_REVIEW"
                else "RA_EVIDENCE_INSUFFICIENT"
            )
            excluded.append({"target_id": target_id, "reason_code": reason})
            continue

        chemistry_row = chemistry.get(target_id)
        if chemistry_row is None:
            excluded.append({"target_id": target_id, "reason_code": "CHEMISTRY_NOT_EVALUATED"})
            continue
        if chemistry_row.get("stage_status") != "PASS":
            excluded.append({
                "target_id": target_id,
                "reason_code": chemistry_row.get("primary_reason_code") or "LIGAND_COUNT_BELOW_THRESHOLD",
            })
            continue
        active_count = chemistry_row.get("n_active_unique_fp_ready")
        if isinstance(active_count, bool) or not isinstance(active_count, int) or active_count < min_active_unique_fp_ready:
            excluded.append({"target_id": target_id, "reason_code": "LIGAND_COUNT_BELOW_THRESHOLD"})
            continue

        quality_rows = quality_by_target.get(target_id, [])
        qualified_quality = [
            row for row in quality_rows
            if row.get("stage_status") == "PASS" and row.get("structure_grade") in {"Q1", "Q2"}
        ]
        if not qualified_quality:
            pending = any(row.get("stage_status") == "PENDING_REVIEW" for row in quality_rows)
            excluded.append({
                "target_id": target_id,
                "reason_code": "STRUCTURE_QUALITY_UNRESOLVED" if pending else "NO_QUALIFIED_STRUCTURE",
            })
            continue

        axis_record = targets_map.get(target_id, {})
        axis_ids = sorted(set(axis_record.get("axis_ids", [])))
        if not axis_ids:
            reason = (
                "PATHWAY_MAPPING_PENDING"
                if axis_record.get("coverage_status") == "PENDING_SOURCE_FREEZE"
                else "OUTSIDE_FROZEN_FUNCTIONAL_SCOPE"
            )
            excluded.append({"target_id": target_id, "reason_code": reason})
            continue

        queue = structure_candidate_queues.get(target_id, [])
        if not isinstance(queue, (list, tuple)):
            raise PanelSelectionContractError(f"{target_id} structure queue must be a list")
        quality_by_pdb: dict[str, dict[str, Any]] = {}
        for quality in qualified_quality:
            pdb_key = str(quality.get("pdb_id", "")).strip().upper()
            if not pdb_key:
                raise PanelSelectionContractError(f"{target_id} qualified structure quality row requires pdb_id")
            if pdb_key in quality_by_pdb:
                raise PanelSelectionContractError(f"{target_id} has duplicate quality records for PDB {pdb_key}")
            quality_by_pdb[pdb_key] = quality
        ordered_candidates: list[dict[str, Any]] = []
        seen_pdbs: set[str] = set()
        for raw_candidate in queue:
            if not isinstance(raw_candidate, Mapping):
                raise PanelSelectionContractError(f"{target_id} structure queue items must be mappings")
            item = dict(raw_candidate)
            pdb_id = item.get("pdb_id")
            if not isinstance(pdb_id, str) or not pdb_id.strip():
                raise PanelSelectionContractError(f"{target_id} structure queue item requires pdb_id")
            pdb_key = pdb_id.strip().upper()
            if pdb_key in seen_pdbs:
                raise PanelSelectionContractError(f"{target_id} structure queue contains duplicate PDB {pdb_key}")
            seen_pdbs.add(pdb_key)
            quality = quality_by_pdb.get(pdb_key)
            if quality is None:
                continue
            item["structure_grade"] = quality["structure_grade"]
            for field in ("input_hash", "m4_decision_hash"):
                quality_value = quality.get(field)
                queue_value = item.get(field)
                if queue_value and quality_value and queue_value != quality_value:
                    raise PanelSelectionContractError(
                        f"{target_id}/{pdb_key} {field} mismatch between structure queue and quality record"
                    )
                if not queue_value:
                    item[field] = quality_value
            if not item.get("covalent_status"):
                item["covalent_status"] = quality.get("covalent_status", "NON_COVALENT")
            if not item.get("diversity_status"):
                item["diversity_status"] = "DIVERSITY_UNRESOLVED"
            queue_rank = item.get("queue_rank")
            if isinstance(queue_rank, bool) or not isinstance(queue_rank, int) or queue_rank < 1:
                raise PanelSelectionContractError(f"{target_id}/{pdb_key} queue_rank must be a positive integer")
            ordered_candidates.append(item)
        if not ordered_candidates:
            excluded.append({"target_id": target_id, "reason_code": "NO_QUALIFIED_STRUCTURE_IN_REVIEW_SCOPE"})
            continue

        best_grade = "Q1" if any(row["structure_grade"] == "Q1" for row in qualified_quality) else "Q2"
        gene_symbol = identity.get("gene_symbol") or identity.get("approved_symbol") or identity.get("target_label")
        uniprot_id = identity.get("uniprot_id") or target_id[3:]
        target_label = identity.get("target_label") or gene_symbol or uniprot_id
        increment_review = increments.get(target_id)
        verified_increment = False
        increment_review_metadata: dict[str, Any] = {}
        if increment_review is not None:
            if isinstance(increment_review, bool):
                if increment_review:
                    raise PanelSelectionContractError(
                        f"{target_id} verified_increment=True requires a signed human evidence record"
                    )
            elif isinstance(increment_review, Mapping):
                if not isinstance(increment_review.get("verified"), bool):
                    raise PanelSelectionContractError(f"{target_id} increment review requires boolean verified")
                if increment_review["verified"]:
                    evidence_id = increment_review.get("evidence_id")
                    evidence_hash = increment_review.get("evidence_hash")
                    decision = increment_review.get("review_decision")
                    if not isinstance(evidence_id, str) or not evidence_id.strip():
                        raise PanelSelectionContractError(f"{target_id} increment review requires evidence_id")
                    if not isinstance(evidence_hash, str) or not _SHA256_RE.fullmatch(evidence_hash):
                        raise PanelSelectionContractError(f"{target_id} increment review requires lowercase evidence_hash")
                    try:
                        signed = validate_curation_decision(
                            decision,
                            expected_evidence_hash=evidence_hash,
                            approved_human_reviewer_ids=reviewer_registry,
                        )
                    except CurationSignatureError as exc:
                        raise PanelSelectionContractError(
                            f"{target_id} increment review signature invalid: {exc}"
                        ) from exc
                    if (
                        signed["target_id"] != target_id
                        or signed.get("evidence_id") != evidence_id
                        or signed["decision"] != "APPROVE"
                    ):
                        raise PanelSelectionContractError(
                            f"{target_id} increment review must bind the target, evidence and APPROVE decision"
                        )
                    verified_increment = True
                    increment_review_metadata = {
                        "verified_increment_evidence_id": evidence_id,
                        "verified_increment_reviewer_id": signed["reviewer_id"],
                        "verified_increment_decision_id": signed["decision_id"],
                    }
            else:
                raise PanelSelectionContractError(
                    f"{target_id} increment review must be false or a signed review object"
                )

        e_pre.append({
            **identity,
            "target_id": target_id,
            "uniprot_id": uniprot_id,
            "gene_symbol": gene_symbol,
            "target_label": target_label,
            "disease_grade": disease["disease_grade"],
            "disease_evidence_ids": sorted(disease.get("supporting_evidence_ids", [])),
            "independent_study_count": disease.get("independent_study_count"),
            "n_activity_records": chemistry_row.get("n_activity_records"),
            "n_active_unique": chemistry_row.get("n_active_unique"),
            "n_active_unique_fp_ready": active_count,
            "active_scaffold_count": chemistry_row.get("active_scaffold_count"),
            "ki_kd_active_scaffold_count": chemistry_row.get("ki_kd_active_scaffold_count"),
            "structure_grade": best_grade,
            "structure_status": "PASS",
            "axis_ids": axis_ids,
            "distinct_supported_axes": len(axis_ids),
            "verified_increment": verified_increment,
            **increment_review_metadata,
            "ordered_candidates": sorted(
                ordered_candidates,
                key=lambda row: (int(row.get("queue_rank", 0)), str(row["pdb_id"]).casefold(), str(row["pdb_id"])),
            ),
            "eligible": True,
        })

    return {
        "schema_version": "1.1",
        "e_pre_count": len(e_pre),
        "e_pre_candidates": sorted(e_pre, key=lambda row: row["target_id"]),
        "excluded_candidates": sorted(excluded, key=lambda row: (row["target_id"], row["reason_code"])),
    }


def _ranking_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        0 if row["disease_grade"] == "D1" else 1,
        0 if row["structure_grade"] == "Q1" else 1,
        0 if row["verified_increment"] else 1,
        -int(row["distinct_supported_axes"]),
        -int(row["active_scaffold_count"]),
        -int(row["n_active_unique_fp_ready"]),
        str(row["target_id"]),
    )


def _candidate_set_hash(rows: Iterable[Mapping[str, Any]]) -> str:
    import hashlib

    stable = [
        {
            "target_id": row["target_id"],
            "disease_grade": row["disease_grade"],
            "structure_grade": row["structure_grade"],
            "verified_increment": row["verified_increment"],
            "axis_ids": row["axis_ids"],
            "active_scaffold_count": row["active_scaffold_count"],
            "n_active_unique_fp_ready": row["n_active_unique_fp_ready"],
        }
        for row in sorted(rows, key=lambda item: str(item["target_id"]))
    ]
    return hashlib.sha256(
        json.dumps(stable, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def select_panel(
    candidates: Iterable[Mapping[str, Any]],
    *,
    max_core_targets: int = 200,
    initial_covered_axes: Iterable[str] = (),
    coverable_axes_in_e_pre: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Run coverage-first then supplemental deterministic selection; never invent an axis or score."""
    if isinstance(max_core_targets, bool) or not isinstance(max_core_targets, int) or not 0 <= max_core_targets <= 200:
        raise PanelSelectionContractError("max_core_targets must be an integer in [0, 200]")
    rows = [_normalize_candidate(row) for row in candidates]
    target_ids = [row["target_id"] for row in rows]
    if len(target_ids) != len(set(target_ids)):
        raise PanelSelectionContractError("E_nr target_id values must be unique")
    rows.sort(key=lambda row: row["target_id"])
    initial_axes = set(initial_covered_axes)
    if not initial_axes.issubset(_AXIS_IDS):
        raise PanelSelectionContractError("initial_covered_axes must be within A01..A07")
    if coverable_axes_in_e_pre is None:
        coverable_axes = set().union(*(set(row["axis_ids"]) for row in rows)) if rows else set()
    else:
        coverable_axes = set(coverable_axes_in_e_pre)
        if not coverable_axes.issubset(_AXIS_IDS):
            raise PanelSelectionContractError("coverable_axes_in_e_pre must be within A01..A07")
    set_hash = _candidate_set_hash(rows)
    remaining = {row["target_id"]: row for row in rows}
    selected: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    covered = set(initial_axes)
    coverage_stage_target_ids: list[str] = []

    while len(selected) < max_core_targets:
        axis_counts = {
            axis_id: sum(axis_id in row["axis_ids"] for row in remaining.values())
            for axis_id in coverable_axes.difference(covered)
        }
        available_axes = [axis for axis, count in axis_counts.items() if count > 0]
        if not available_axes:
            break
        axis_id = min(available_axes, key=lambda axis: (axis_counts[axis], axis))
        axis_candidates = [
            row for row in remaining.values() if axis_id in row["axis_ids"]
        ]
        chosen = min(axis_candidates, key=_ranking_key)
        before = sorted(covered)
        covered.update(chosen["axis_ids"])
        selected_row = dict(chosen)
        selected_row["selection_rank"] = len(selected) + 1
        selected_row["selection_reason"] = f"COVERAGE_STAGE:{axis_id}"
        selected.append(selected_row)
        coverage_stage_target_ids.append(chosen["target_id"])
        trace.append({
            "event": "SELECTED_COVERAGE",
            "candidate_set_sha256": set_hash,
            "axis_id": axis_id,
            "axis_candidate_count": axis_counts[axis_id],
            "covered_axes_before": before,
            "covered_axes_after": sorted(covered),
            "target_id": chosen["target_id"],
            "selection_rank": len(selected),
            "ranking_key": list(_ranking_key(chosen)),
            "reason_code": "RARE_COVERABLE_AXIS_REPRESENTATIVE",
        })
        del remaining[chosen["target_id"]]

    supplemental_order = sorted(remaining.values(), key=_ranking_key)
    for chosen in supplemental_order:
        if len(selected) >= max_core_targets:
            break
        selected_row = dict(chosen)
        selected_row["selection_rank"] = len(selected) + 1
        selected_row["selection_reason"] = "SUPPLEMENTAL_STAGE:FIXED_SEVEN_KEY_RANKING"
        before = sorted(covered)
        covered.update(chosen["axis_ids"])
        selected.append(selected_row)
        trace.append({
            "event": "SELECTED_SUPPLEMENT",
            "candidate_set_sha256": set_hash,
            "covered_axes_before": before,
            "covered_axes_after": sorted(covered),
            "target_id": chosen["target_id"],
            "selection_rank": len(selected),
            "ranking_key": list(_ranking_key(chosen)),
            "reason_code": "FIXED_SEVEN_KEY_RANKING",
        })

    selected_ids = {row["target_id"] for row in selected}
    capacity_limited = sorted(set(target_ids).difference(selected_ids))
    dispositions = {
        target_id: (
            "SELECTED" if target_id in selected_ids else "CAPACITY_LIMIT"
        )
        for target_id in sorted(target_ids)
    }
    result = {
        "schema_version": "1.1",
        "selection_status": "COMPLETED",
        "max_core_targets": max_core_targets,
        "e_nr_count": len(rows),
        "selected_count": len(selected),
        "selected_target_ids": [row["target_id"] for row in selected],
        "coverage_stage_target_ids": coverage_stage_target_ids,
        "supplemental_stage_target_ids": [
            row["target_id"] for row in selected if row["selection_reason"].startswith("SUPPLEMENTAL")
        ],
        "capacity_limited_target_ids": capacity_limited,
        "candidate_dispositions": dispositions,
        "candidate_set_sha256": set_hash,
        "coverable_axes_in_e_pre": sorted(coverable_axes),
        "core_covered_axes": sorted(covered.intersection(coverable_axes)),
        "core_axis_coverage": len(covered.intersection(coverable_axes)) / 7,
        "selection_axis_coverage": (
            len(covered.intersection(coverable_axes)) / len(coverable_axes)
            if coverable_axes else "NA"
        ),
        "selected": selected,
        "trace": trace,
        "ranking_key_names": list(_RANKING_KEY_NAMES),
        "random_seed_used": False,
    }
    validate_json_schema(
        result,
        _DEFAULT_PANEL_SCHEMA,
        error_cls=PanelSelectionContractError,
        label="Panel selection result schema",
    )
    if result["selected_count"] != len(result["selected_target_ids"]):
        raise PanelSelectionContractError("selected_count must equal selected_target_ids length")
    if result["selected_count"] > result["max_core_targets"]:
        raise PanelSelectionContractError("selected_count exceeds max_core_targets")
    return result


def build_selected_structure_plan(
    selection_result: Mapping[str, Any],
    *,
    run_id: str,
    created_at_utc: str,
    config_sha256: str,
    schema_path: Path | str | None = None,
) -> dict[str, Any]:
    """Build and validate the frozen S3B -> S3C structure plan using the shared canonical hash."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise PanelSelectionContractError("run_id must be non-empty")
    if not isinstance(created_at_utc, str) or not created_at_utc.strip():
        raise PanelSelectionContractError("created_at_utc must be non-empty")
    try:
        parsed_created_at = datetime.fromisoformat(created_at_utc.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PanelSelectionContractError("created_at_utc must be an ISO-8601 UTC timestamp") from exc
    if parsed_created_at.tzinfo is None or parsed_created_at.utcoffset() != timezone.utc.utcoffset(parsed_created_at):
        raise PanelSelectionContractError("created_at_utc must include a UTC offset")
    if not isinstance(config_sha256, str) or not _SHA256_RE.fullmatch(config_sha256):
        raise PanelSelectionContractError("config_sha256 must be a lowercase SHA-256 digest")
    selected = selection_result.get("selected")
    if not isinstance(selected, list):
        raise PanelSelectionContractError("selection_result.selected must be a list")
    targets = []
    for row in selected:
        target_id = row["target_id"]
        match = _TARGET_ID_RE.fullmatch(target_id)
        if match is None:
            raise PanelSelectionContractError(f"Invalid target_id in selected panel: {target_id!r}")
        uniprot_id = row.get("uniprot_id") or match.group(1)
        if uniprot_id != match.group(1):
            raise PanelSelectionContractError(f"{target_id}.uniprot_id must match target_id")
        gene_symbol = row.get("gene_symbol") or row.get("target_label")
        target_label = row.get("target_label") or gene_symbol
        if not isinstance(gene_symbol, str) or not gene_symbol.strip():
            raise PanelSelectionContractError(f"{target_id} requires a gene_symbol for selected_targets.txt")
        if not isinstance(target_label, str) or not target_label.strip():
            raise PanelSelectionContractError(f"{target_id} requires target_label")
        candidates = row.get("ordered_candidates")
        if not isinstance(candidates, list) or not candidates:
            raise PanelSelectionContractError(f"{target_id} requires at least one ordered structure candidate")
        if any(not isinstance(item, Mapping) for item in candidates):
            raise PanelSelectionContractError(f"{target_id}.ordered_candidates must contain mappings")
        candidate_rows = [dict(item) for item in candidates]
        queue_ranks = [item.get("queue_rank") for item in candidate_rows]
        if any(isinstance(rank, bool) or not isinstance(rank, int) or rank < 1 for rank in queue_ranks):
            raise PanelSelectionContractError(f"{target_id}.ordered_candidates queue_rank must be positive integers")
        if len(queue_ranks) != len(set(queue_ranks)):
            raise PanelSelectionContractError(f"{target_id}.ordered_candidates queue_rank values must be unique")
        normalized_candidates = []
        seen_pdb_ids: set[str] = set()
        for index, item in enumerate(sorted(candidate_rows, key=lambda value: value["queue_rank"])):
            required = (
                "queue_rank", "pdb_id", "input_hash", "target_chain_ids",
                "ligand_instance_locator", "site_type", "covalent_status",
                "structure_grade", "m4_decision_hash", "diversity_status",
            )
            missing = [field for field in required if field not in item]
            if missing:
                raise PanelSelectionContractError(
                    f"{target_id}.ordered_candidates[{index}] missing: {', '.join(missing)}"
                )
            pdb_key = str(item["pdb_id"]).strip().upper()
            if pdb_key in seen_pdb_ids:
                raise PanelSelectionContractError(f"{target_id} has duplicate pdb_id {pdb_key}")
            seen_pdb_ids.add(pdb_key)
            normalized_candidates.append({field: item[field] for field in required})
        targets.append({
            "target_id": target_id,
            "uniprot_id": uniprot_id,
            "target_label": target_label,
            "selection_rank": int(row["selection_rank"]),
            "axis_ids": sorted(set(row["axis_ids"])),
            "max_models": 3,
            "ordered_candidates": normalized_candidates,
        })
    targets.sort(key=lambda item: item["selection_rank"])
    plan: dict[str, Any] = {
        "schema_version": "1.1",
        "protocol_version": "RA-TS-1.1",
        "run_id": run_id,
        "created_at_utc": created_at_utc,
        "config_sha256": config_sha256,
        "targets": targets,
    }
    plan["plan_sha256"] = compute_plan_sha256(plan)
    resolved_schema = (
        Path(schema_path) if schema_path is not None
        else _REPOSITORY_ROOT / "schemas" / "selected_structure_plan.schema.json"
    )
    validate_structure_plan(plan, resolved_schema)
    return plan


def revise_panel_after_production(
    all_prequalified_candidates: Iterable[Mapping[str, Any]],
    initial_selection: Mapping[str, Any],
    production_status_by_target: Mapping[str, str],
    redundancy_result: Mapping[str, Any],
    *,
    max_core_targets: int = 200,
) -> dict[str, Any]:
    """Lock successful/pending selections and deterministically refill failed representatives' vacancies."""
    all_rows = [_normalize_candidate(row) for row in all_prequalified_candidates]
    by_id = {row["target_id"]: row for row in all_rows}
    if len(by_id) != len(all_rows):
        raise PanelSelectionContractError("all_prequalified_candidates contains duplicate target_id")
    initial_rows = initial_selection.get("selected")
    if not isinstance(initial_rows, list):
        raise PanelSelectionContractError("initial_selection.selected must be a list")
    initial_ids = {row["target_id"] for row in initial_rows}
    unknown_status = set(production_status_by_target).difference(initial_ids)
    missing_status = initial_ids.difference(production_status_by_target)
    if unknown_status:
        raise PanelSelectionContractError(
            "Production statuses reference targets outside the initial panel: " + ", ".join(sorted(unknown_status))
        )
    if missing_status:
        raise PanelSelectionContractError(
            "Every initial panel target requires an explicit production status: " + ", ".join(sorted(missing_status))
        )
    missing_candidates = initial_ids.difference(by_id)
    if missing_candidates:
        raise PanelSelectionContractError(
            "Initial panel targets are missing from all_prequalified_candidates: " + ", ".join(sorted(missing_candidates))
        )
    allowed_statuses = {"PASS", "FAIL", "PENDING_REVIEW", "BLOCKED_TECHNICAL"}
    if any(value not in allowed_statuses for value in production_status_by_target.values()):
        raise PanelSelectionContractError("Production status must be PASS/FAIL/PENDING_REVIEW/BLOCKED_TECHNICAL")

    locked_ids = sorted(
        target_id for target_id in initial_ids
        if production_status_by_target.get(target_id) == "PASS"
    )
    pending_ids = sorted(
        target_id for target_id in initial_ids
        if production_status_by_target.get(target_id) in {"PENDING_REVIEW", "BLOCKED_TECHNICAL"}
    )
    failed_ids = sorted(
        target_id for target_id in initial_ids
        if production_status_by_target.get(target_id) == "FAIL"
    )
    removed_map = redundancy_result.get("representative_by_removed_target", {})
    if not isinstance(removed_map, Mapping):
        raise PanelSelectionContractError("redundancy_result.representative_by_removed_target must be a mapping")
    reenabled_ids = sorted(
        target_id for target_id, representative in removed_map.items()
        if representative in failed_ids and target_id in by_id
    )
    removed_ids = set(redundancy_result.get("removed_target_ids", []))
    reserved_ids = set(locked_ids) | set(pending_ids) | set(failed_ids)
    pool = [
        row for row in all_rows
        if row["target_id"] not in reserved_ids
        and (
            row["target_id"] not in removed_ids
            or row["target_id"] in reenabled_ids
        )
    ]
    locked_axes = set().union(
        *(set(by_id[target_id]["axis_ids"]) for target_id in locked_ids + pending_ids)
    ) if locked_ids or pending_ids else set()
    remaining_slots = max(0, max_core_targets - len(locked_ids) - len(pending_ids))
    reselected = select_panel(
        pool,
        max_core_targets=remaining_slots,
        initial_covered_axes=locked_axes,
        coverable_axes_in_e_pre=set().union(*(set(row["axis_ids"]) for row in all_rows)) if all_rows else set(),
    )
    final_ids = locked_ids + pending_ids + reselected["selected_target_ids"]
    final_rows = []
    for rank, target_id in enumerate(final_ids, start=1):
        row = dict(by_id[target_id])
        row["selection_rank"] = rank
        row["selection_reason"] = (
            "LOCKED_PRODUCTION_SUCCESS" if target_id in locked_ids
            else "PENDING_PRODUCTION_REVIEW" if target_id in pending_ids
            else "FAILURE_FALLBACK_RESELECTION"
        )
        final_rows.append(row)
    revision_trace = {
        "revision": 1,
        "failed_target_ids": failed_ids,
        "locked_success_target_ids": locked_ids,
        "pending_target_ids": pending_ids,
        "reenabled_redundant_candidate_ids": reenabled_ids,
        "newly_selected_target_ids": reselected["selected_target_ids"],
        "final_target_ids": final_ids,
        "selection_trace": reselected["trace"],
        "reason_code": "PRODUCTION_FAILURE_FALLBACK_WITH_LOCKED_SUCCESSES",
    }
    return {
        "schema_version": "1.1",
        "revision_status": "PENDING_REVIEW" if pending_ids else "REVISED",
        "selected_target_ids": final_ids,
        "selected": final_rows,
        "failed_target_ids": failed_ids,
        "locked_success_target_ids": locked_ids,
        "pending_target_ids": pending_ids,
        "reenabled_redundant_candidate_ids": reenabled_ids,
        "panel_revision_trace": revision_trace,
    }


def run_sensitivity_analysis(
    candidates: Iterable[Mapping[str, Any]],
    *,
    max_core_targets: int = 200,
    thresholds: tuple[int, ...] = (10, 15, 20),
) -> dict[str, Any]:
    """Independently reselect 10/15/20 and Ki/Kd-only panels, disclosing unevaluated 10–14 structures."""
    if thresholds != (10, 15, 20):
        raise PanelSelectionContractError("Sensitivity thresholds are frozen as (10, 15, 20)")
    rows = [dict(row) for row in candidates]
    ids = [row.get("target_id") for row in rows]
    if len(ids) != len(set(ids)):
        raise PanelSelectionContractError("Sensitivity candidates must have unique target_id")
    modes = {
        "ALL_ENDPOINTS": "n_active_unique_fp_ready",
        "KI_KD_ONLY": "n_ki_kd_active_unique_fp_ready",
    }
    reports: dict[str, Any] = {}
    output_rows: list[dict[str, Any]] = []
    for mode, count_field in modes.items():
        scaffold_field = (
            "ki_kd_active_scaffold_count" if mode == "KI_KD_ONLY"
            else "active_scaffold_count"
        )
        counts: dict[str, int] = {}
        scaffold_counts: dict[str, int] = {}
        for row in rows:
            target_id = row.get("target_id")
            if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id):
                raise PanelSelectionContractError("Sensitivity candidates require canonical target_id")
            counts[target_id] = _nonnegative_int(
                row.get(count_field), count_field, target_id
            )
            scaffold_counts[target_id] = _nonnegative_int(
                row.get(scaffold_field), scaffold_field, target_id
            )
        chemistry_sets = {
            threshold: {target_id for target_id, count in counts.items() if count >= threshold}
            for threshold in thresholds
        }
        if not (
            chemistry_sets[20].issubset(chemistry_sets[15])
            and chemistry_sets[15].issubset(chemistry_sets[10])
        ):
            raise PanelSelectionContractError(f"{mode} chemistry eligibility violates 10/15/20 nesting")

        mode_report: dict[str, Any] = {}
        previous_chemistry_set: set[str] | None = None
        previous_joint_set: set[str] | None = None
        for threshold in thresholds:
            chemistry_eligible = chemistry_sets[threshold]
            joint_candidates: list[dict[str, Any]] = []
            not_evaluated: list[str] = []
            structure_failed: list[str] = []
            for row in rows:
                target_id = str(row["target_id"])
                if target_id not in chemistry_eligible:
                    continue
                structure_evaluated = row.get("structure_evaluated")
                if not isinstance(structure_evaluated, bool):
                    raise PanelSelectionContractError(
                        f"{target_id}.structure_evaluated must be an explicit boolean"
                    )
                if not structure_evaluated:
                    not_evaluated.append(target_id)
                    continue
                if row.get("structure_status") != "PASS" or row.get("structure_grade") not in {"Q1", "Q2"}:
                    structure_failed.append(target_id)
                    continue
                if not row.get("axis_ids"):
                    structure_failed.append(target_id)
                    continue
                joint_candidates.append({
                    **row,
                    "n_active_unique_fp_ready": counts[target_id],
                    "active_scaffold_count": scaffold_counts[target_id],
                })
            joint_ids = {str(row["target_id"]) for row in joint_candidates}
            if previous_chemistry_set is not None and not previous_chemistry_set.issuperset(chemistry_eligible):
                raise PanelSelectionContractError(f"{mode} chemistry nesting failure at threshold {threshold}")
            if previous_joint_set is not None and not joint_ids.issubset(previous_joint_set):
                raise PanelSelectionContractError(f"{mode} joint eligibility nesting failure at threshold {threshold}")
            previous_chemistry_set = chemistry_eligible
            previous_joint_set = joint_ids

            selection = select_panel(
                joint_candidates,
                max_core_targets=max_core_targets,
                coverable_axes_in_e_pre=set().union(
                    *(set(row["axis_ids"]) for row in joint_candidates)
                ) if joint_candidates else set(),
            )
            mode_report[str(threshold)] = {
                "chemistry_eligible_target_ids": sorted(chemistry_eligible),
                "joint_eligible_target_ids": sorted(joint_ids),
                "structure_not_evaluated_target_ids": sorted(not_evaluated),
                "structure_failed_or_unmapped_target_ids": sorted(structure_failed),
                "panel_target_ids": selection["selected_target_ids"],
                "panel_count": selection["selected_count"],
                "capacity_limited_target_ids": selection["capacity_limited_target_ids"],
                "panel_selection_trace": selection["trace"],
            }
            for target_id in sorted(counts):
                output_rows.append({
                    "mode": mode,
                    "minimum_active_unique_fp_ready": threshold,
                    "target_id": target_id,
                    "chemistry_eligible": target_id in chemistry_eligible,
                    "joint_eligible": target_id in joint_ids,
                    "structure_not_evaluated": target_id in not_evaluated,
                    "panel_selected": target_id in selection["selected_target_ids"],
                    "selection_rank": (
                        selection["selected_target_ids"].index(target_id) + 1
                        if target_id in selection["selected_target_ids"] else None
                    ),
                })
        reports[mode] = mode_report

    return {
        "schema_version": "1.1",
        "thresholds": list(thresholds),
        "modes": reports,
        "rows": output_rows,
        "interpretation": (
            "Chemistry and joint-eligibility sets are nested; each <=200 panel is independently selected "
            "and is not required to be nested. Targets with 10–14 active compounds and no structure "
            "assessment are explicitly STRUCTURE_NOT_EVALUATED."
        ),
    }


def write_panel_outputs(
    selection_result: Mapping[str, Any],
    plan: Mapping[str, Any],
    output_dir: Path | str,
    *,
    revision_result: Mapping[str, Any] | None = None,
    sensitivity_result: Mapping[str, Any] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    """Write deterministic S3B handoff artifacts outside all protected repository/history roots."""
    try:
        root = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise PanelSelectionContractError(f"Panel outputs must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Path] = {}

    trace_path = root / "panel_selection_trace.jsonl"
    trace_text = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        for row in selection_result["trace"]
    )
    _atomic_write(trace_path, trace_text.encode("utf-8"))
    outputs[trace_path.name] = trace_path

    selected_text = "".join(
        f"{row.get('gene_symbol') or row.get('target_label')}: {row.get('uniprot_id') or row['target_id'][3:]}\n"
        for row in selection_result["selected"]
    )
    targets_path = root / "selected_targets.txt"
    _atomic_write(targets_path, selected_text.encode("utf-8"))
    outputs[targets_path.name] = targets_path

    plan_path = root / "selected_structure_plan.json"
    _atomic_write(plan_path, (json.dumps(plan, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8"))
    outputs[plan_path.name] = plan_path

    if revision_result is not None:
        revision_path = root / "panel_revision_trace.jsonl"
        _atomic_write(
            revision_path,
            (json.dumps(revision_result["panel_revision_trace"], ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"),
        )
        outputs[revision_path.name] = revision_path

    if sensitivity_result is not None:
        sensitivity_path = root / "panel_sensitivity_report.tsv"
        rows = sensitivity_result["rows"]
        fields = (
            "mode", "minimum_active_unique_fp_ready", "target_id",
            "chemistry_eligible", "joint_eligible", "structure_not_evaluated",
            "panel_selected", "selection_rank",
        )
        import csv
        from io import StringIO

        stream = StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        _atomic_write(sensitivity_path, stream.getvalue().encode("utf-8"))
        outputs[sensitivity_path.name] = sensitivity_path
    return outputs


def _atomic_write(path: Path, content: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


__all__ = [
    "PanelSelectionContractError",
    "build_prequalified_candidates",
    "build_selected_structure_plan",
    "revise_panel_after_production",
    "run_sensitivity_analysis",
    "select_panel",
    "write_panel_outputs",
]
