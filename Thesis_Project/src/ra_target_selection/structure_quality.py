"""Strict M4 Holo gates, structure quality, covalent/site review, and pocket diversity (A5)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from common.hashing import ContractError
from ra_target_selection.curation import CurationSignatureError, validate_curation_decision
from ra_target_selection.structure_candidates import StructureCandidateContractError


class StructureQualityContractError(ContractError):
    """Raised when structure quality evidence or review inputs violate the frozen contract."""

    exit_code = 2


_SHA256_FIELDS = ("input_hash", "m4_decision_hash")
_ALLOWED_SITE_TYPES = {"ORTHOSTERIC", "ALLOSTERIC"}



_LIGAND_ROLE_PRIORITY = {
    "PHARMACOLOGICAL_SMALL_MOLECULE": 0,
    "HEME": 1,
    "COFACTOR": 2,
    "METAL": 3,
    "SOLVENT": 4,
    "BUFFER_ADDITIVE": 5,
    "PEPTIDE": 6,
}


def classify_ligand_components(components: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Separate drug-like pharmacological ligands from heme, cofactors, metals and additives."""
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for index, component in enumerate(components):
        if not isinstance(component, Mapping):
            raise StructureQualityContractError(f"ligand component {index} must be an object")
        row = dict(component)
        ccd_id = row.get("ccd_id")
        role = row.get("component_role")
        if not isinstance(ccd_id, str) or not ccd_id.strip():
            raise StructureQualityContractError(f"ligand component {index} requires ccd_id")
        if role not in _LIGAND_ROLE_PRIORITY:
            raise StructureQualityContractError(f"unsupported component_role {role!r}")
        key = (ccd_id.strip().upper(), str(row.get("instance_id", "")))
        if key in seen:
            continue
        seen.add(key)
        row["ccd_id"] = ccd_id.strip().upper()
        rows.append(row)
    pharmacological = [
        row for row in rows
        if row["component_role"] == "PHARMACOLOGICAL_SMALL_MOLECULE"
        and row.get("is_organic") is True
        and row.get("is_polymer") is not True
        and row.get("is_peptide") is not True
    ]
    retained_supporting = [
        row for row in rows if row["component_role"] != "PHARMACOLOGICAL_SMALL_MOLECULE"
    ]
    return {
        "has_pharmacological_ligand": bool(pharmacological),
        "pharmacological_ligands": sorted(
            pharmacological, key=lambda row: (row["ccd_id"], str(row.get("instance_id", "")))
        ),
        "retained_supporting_components": sorted(
            retained_supporting, key=lambda row: (row["component_role"], row["ccd_id"])
        ),
        "rejected_as_heme_or_cofactor_only": not pharmacological,
        "reason_code": None if pharmacological else "NO_PHARMACOLOGICAL_SMALL_MOLECULE",
    }

\ndef _section(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if config is None:
        return {}
    if not isinstance(config, Mapping):
        raise StructureQualityContractError("config must be a mapping")
    section = config.get("structure", config)
    if not isinstance(section, Mapping):
        raise StructureQualityContractError("config.structure must be a mapping")
    return section


def _review_is_approved(
    review: Mapping[str, Any] | None,
    *,
    target_id: str,
    evidence_hash: str | None,
    approved_human_reviewer_ids: Iterable[str],
    required_marker: str | None = None,
) -> bool:
    if not isinstance(review, Mapping) or not evidence_hash:
        return False
    try:
        validated = validate_curation_decision(
            review,
            expected_evidence_hash=evidence_hash,
            approved_human_reviewer_ids=approved_human_reviewer_ids,
        )
    except CurationSignatureError:
        return False
    if validated["target_id"] != target_id or validated["decision"] != "APPROVE":
        return False
    if required_marker and required_marker.casefold() not in validated["review_reason"].casefold():
        return False
    return True


def _m4_gate(m4: Any) -> tuple[bool, list[str]]:
    if not isinstance(m4, Mapping):
        return False, ["M4_EVIDENCE_MISSING"]
    checks = {
        "status": m4.get("status") == "COMPLETED",
        "effective_decision_status": m4.get("effective_decision_status") == "ACCEPT",
        "ligand_status": m4.get("ligand_status") == "CONFIRMED",
        "needs_human_review": m4.get("needs_human_review") is False,
        "curation_mode": m4.get("curation_mode") != "hybrid_deterministic_fallback",
        "receptor_nonempty": m4.get("receptor_nonempty") is True,
        "ligand_nonempty": m4.get("ligand_nonempty") is True,
        "receptor_sha256_valid": m4.get("receptor_sha256_valid") is True,
        "ligand_sha256_valid": m4.get("ligand_sha256_valid") is True,
        "decision_valid": m4.get("decision_valid") is True,
        "evidence_valid": m4.get("evidence_valid") is True,
        "mode_b_overall_valid": m4.get("mode_b_overall_valid") is True,
    }
    failed = [f"M4_GATE_{name.upper()}" for name, passed in checks.items() if not passed]
    return not failed, failed


def _is_cryo_em(method: Any) -> bool:
    normalized = str(method or "").casefold().replace("-", "").replace("_", "")
    return "electron microscopy" in normalized or "cryoem" in normalized or "cryo em" in normalized


def assess_structure_quality(
    candidate: Mapping[str, Any],
    *,
    config: Mapping[str, Any] | None = None,
    human_review: Mapping[str, Any] | None = None,
    human_exception: Mapping[str, Any] | None = None,
    approved_human_reviewer_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Apply M4 strict Holo, covalent, explicit-site, and Q1/Q2/QX gates."""
    if not isinstance(candidate, Mapping):
        raise StructureQualityContractError("candidate must be an object")
    row = dict(candidate)
    section = _section(config)
    target_id = row.get("target_id")
    if not isinstance(target_id, str) or not target_id.strip():
        raise StructureQualityContractError("target_id is required")
    site_type = row.get("site_type")
    if site_type not in _ALLOWED_SITE_TYPES:
        raise StructureCandidateContractError("site_type must be explicitly ORTHOSTERIC or ALLOSTERIC")
    for field in _SHA256_FIELDS:
        value = row.get(field)
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise StructureCandidateContractError(f"{field} must be a lowercase SHA-256 digest")

    gate_pass, gate_reasons = _m4_gate(row.get("m4"))
    reasons = list(gate_reasons)
    covalent_detected = (
        row.get("struct_conn_covalent") is True
        or row.get("literature_covalent_confirmed") is True
        or str(row.get("covalent_status", "")).upper() in {"COVALENT", "TRUE"}
    )
    covalent_status = "NON_COVALENT"
    covalent_exception = False
    if covalent_detected:
        evidence_hash = row.get("review_evidence_hash")
        covalent_exception = _review_is_approved(
            human_exception,
            target_id=target_id,
            evidence_hash=evidence_hash,
            approved_human_reviewer_ids=approved_human_reviewer_ids,
            required_marker="COVALENT_HUMAN_EXCEPTION",
        )
        if covalent_exception:
            covalent_status = "COVALENT_HUMAN_EXCEPTION"
        else:
            covalent_status = "COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING"
            reasons.append("COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING")

    resolution = row.get("resolution_A")
    try:
        resolution = float(resolution) if resolution is not None else None
    except (TypeError, ValueError) as exc:
        raise StructureQualityContractError("resolution_A must be numeric or null") from exc
    if resolution is not None and (not math.isfinite(resolution) or resolution <= 0):
        raise StructureQualityContractError("resolution_A must be positive and finite")

    review_reasons: list[str] = []
    method = row.get("experimental_method")
    if _is_cryo_em(method):
        review_reasons.append("CRYO_EM_LOCAL_QUALITY_REVIEW_REQUIRED")
    elif str(method or "").upper() in {"X-RAY DIFFRACTION", "X-RAY", "XRAY"}:
        preferred = float(section.get("xray_preferred_resolution_A", 3.0))
        if resolution is None:
            review_reasons.append("X_RAY_RESOLUTION_MISSING")
        elif resolution > preferred:
            review_reasons.append("X_RAY_RESOLUTION_OVER_PREFERRED")
    elif resolution is None:
        review_reasons.append("EXPERIMENTAL_RESOLUTION_MISSING")

    flank = int(section.get("gap_review_sequence_flank", 2))
    pocket_positions = set(row.get("pocket_residue_positions", []))
    gap_positions = set(row.get("pocket_missing_residue_positions", []))
    mutation_positions = set(row.get("pocket_mutation_positions", []))
    if pocket_positions:
        relevant_gaps = {
            gap for gap in gap_positions
            if any(abs(int(gap) - int(position)) <= flank for position in pocket_positions)
        }
        relevant_mutations = {
            mutation for mutation in mutation_positions
            if any(abs(int(mutation) - int(position)) <= flank for position in pocket_positions)
        }
    else:
        relevant_gaps = gap_positions
        relevant_mutations = mutation_positions
    if relevant_gaps:
        review_reasons.append("POCKET_FLANK_GAP_REVIEW_REQUIRED")
    if relevant_mutations:
        review_reasons.append("POCKET_CATALYTIC_MUTATION_REVIEW_REQUIRED")

    quality_review_ok = _review_is_approved(
        human_review,
        target_id=target_id,
        evidence_hash=row.get("review_evidence_hash"),
        approved_human_reviewer_ids=approved_human_reviewer_ids,
    )
    exception_review_ok = not covalent_detected or covalent_exception
    quality_exception_present = bool(review_reasons)
    if not gate_pass or not exception_review_ok:
        grade = "QX"
    elif quality_exception_present and not quality_review_ok:
        grade = "QX"
        reasons.extend(review_reasons)
    elif quality_exception_present or covalent_exception:
        grade = "Q2"
    else:
        grade = "Q1"

    passed = grade in {"Q1", "Q2"}
    return {
        "target_id": target_id,
        "pdb_id": row.get("pdb_id"),
        "site_type": site_type,
        "covalent_status": covalent_status,
        "structure_grade": grade,
        "stage_status": "PASS" if passed else ("PENDING_REVIEW" if gate_pass and (quality_exception_present or covalent_detected) else "FAIL"),
        "reason_codes": sorted(set(reasons)),
        "review_reason_codes": sorted(set(review_reasons)),
        "m4_gate_pass": gate_pass,
        "quality_review_approved": quality_review_ok,
        "covalent_exception_approved": covalent_exception,
        "input_hash": row["input_hash"],
        "m4_decision_hash": row["m4_decision_hash"],
    }


def _scaffold(smiles: Any) -> str | None:
    if not isinstance(smiles, str) or not smiles.strip():
        return None
    try:
        from rdkit import Chem
        from rdkit.Chem.Scaffolds import MurckoScaffold
    except ImportError as exc:
        raise StructureQualityContractError("RDKit is required for Bemis-Murcko scaffold comparison") from exc
    molecule = Chem.MolFromSmiles(smiles)
    if molecule is None:
        raise StructureQualityContractError(f"Invalid ligand_smiles: {smiles!r}")
    scaffold = MurckoScaffold.GetScaffoldForMol(molecule)
    return Chem.MolToSmiles(scaffold, canonical=True, isomericSmiles=True)


def _kabsch_rmsd(left: list[list[float]], right: list[list[float]]) -> float:
    import numpy as np

    a = np.asarray(left, dtype=float)
    b = np.asarray(right, dtype=float)
    if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 3:
        raise StructureQualityContractError("aligned C-alpha coordinates must have matching Nx3 shapes")
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise StructureQualityContractError("C-alpha coordinates must be finite")
    a_center = a.mean(axis=0)
    b_center = b.mean(axis=0)
    a0 = a - a_center
    b0 = b - b_center
    covariance = a0.T @ b0
    u, _, vt = np.linalg.svd(covariance)
    correction = np.eye(3)
    correction[2, 2] = np.linalg.det(u @ vt)
    rotation = u @ correction @ vt
    aligned = a0 @ rotation
    return float(np.sqrt(np.mean(np.sum((aligned - b0) ** 2, axis=1))))


def compare_candidate_diversity(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare mapped pocket residues, bidirectional coverage, Kabsch RMSD, scaffold and site."""
    section = _section(config)
    a_ids = list(left.get("pocket_residue_ids", []))
    b_ids = list(right.get("pocket_residue_ids", []))
    a_set, b_set = set(a_ids), set(b_ids)
    union = a_set | b_set
    intersection = a_set & b_set
    jaccard = len(intersection) / len(union) if union else 0.0
    common = len(intersection)
    min_common = int(section.get("duplicate_pocket_common_residues_min", 10))
    if common < min_common:
        return {"diversity_status": "DIVERSITY_UNRESOLVED", "pocket_jaccard": jaccard,
                "common_residues": common, "ca_rmsd_A": None, "reason_code": "INSUFFICIENT_COMMON_POCKET_RESIDUES"}
    a_coords = left.get("pocket_ca_coordinates")
    b_coords = right.get("pocket_ca_coordinates")
    if not isinstance(a_coords, list) or not isinstance(b_coords, list):
        return {"diversity_status": "DIVERSITY_UNRESOLVED", "pocket_jaccard": jaccard,
                "common_residues": common, "ca_rmsd_A": None, "reason_code": "POCKET_CA_COORDINATES_MISSING"}
    a_map = dict(zip(a_ids, a_coords, strict=False))
    b_map = dict(zip(b_ids, b_coords, strict=False))
    if any(key not in a_map or key not in b_map for key in intersection):
        return {"diversity_status": "DIVERSITY_UNRESOLVED", "pocket_jaccard": jaccard,
                "common_residues": common, "ca_rmsd_A": None, "reason_code": "POCKET_CA_MAPPING_INCOMPLETE"}
    try:
        rmsd = _kabsch_rmsd([a_map[key] for key in sorted(intersection)],
                            [b_map[key] for key in sorted(intersection)])
    except (ValueError, TypeError, StructureQualityContractError):
        return {"diversity_status": "DIVERSITY_UNRESOLVED", "pocket_jaccard": jaccard,
                "common_residues": common, "ca_rmsd_A": None, "reason_code": "POCKET_CA_ALIGNMENT_UNRESOLVED"}
    a_coverage = common / len(a_set) if a_set else 0.0
    b_coverage = common / len(b_set) if b_set else 0.0
    bidir = min(a_coverage, b_coverage)
    same_site = left.get("site_type") == right.get("site_type")
    same_state = left.get("structure_state", "UNKNOWN") == right.get("structure_state", "UNKNOWN")
    same_scaffold = _scaffold(left.get("ligand_smiles")) == _scaffold(right.get("ligand_smiles"))
    key_difference = bool(set(left.get("key_sidechain_differences", [])) | set(right.get("key_sidechain_differences", [])))
    duplicate = (
        jaccard >= float(section.get("duplicate_pocket_jaccard_min", 0.8))
        and common >= min_common
        and bidir >= float(section.get("duplicate_pocket_bidirectional_coverage_min", 0.8))
        and rmsd <= float(section.get("duplicate_pocket_ca_rmsd_max_A", 1.0))
        and same_scaffold
        and same_site
        and same_state
        and not key_difference
    )
    return {
        "diversity_status": "DUPLICATE_CANDIDATE" if duplicate else "DIVERSE_INCREMENT",
        "pocket_jaccard": jaccard,
        "common_residues": common,
        "bidirectional_coverage": bidir,
        "ca_rmsd_A": rmsd,
        "same_scaffold": same_scaffold,
        "same_site_type": same_site,
        "same_structure_state": same_state,
        "reason_code": "ALL_DUPLICATE_CRITERIA_MET" if duplicate else "INFORMATIONAL_DIFFERENCE",
    }


def build_structure_plan_fragment(
    target_id: str,
    candidates: Iterable[Mapping[str, Any]],
    *,
    max_models: int = 3,
    production_attempts: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build the target-level ordered candidate fragment with no duplicate PDB IDs and explicit tail policy."""
    if not isinstance(target_id, str) or not target_id.strip():
        raise StructureCandidateContractError("target_id is required")
    if isinstance(max_models, bool) or not isinstance(max_models, int) or not 1 <= max_models <= 3:
        raise StructureCandidateContractError("max_models must be an integer from 1 to 3")
    rows = [dict(row) for row in candidates]
    seen: set[str] = set()
    for row in rows:
        pdb_id = row.get("pdb_id")
        if not isinstance(pdb_id, str) or not pdb_id.strip():
            raise StructureCandidateContractError("every candidate requires an opaque pdb_id")
        key = pdb_id.strip().upper()
        if key in seen:
            raise StructureCandidateContractError(f"duplicate pdb_id {pdb_id!r} for {target_id!r}")
        seen.add(key)
        if row.get("target_id") != target_id:
            raise StructureCandidateContractError("candidate target_id does not match plan target_id")
        for field in ("input_hash", "m4_decision_hash"):
            value = row.get(field)
            if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
                raise StructureCandidateContractError(f"{field} must be a lowercase SHA-256 digest")
        if row.get("site_type") not in _ALLOWED_SITE_TYPES:
            raise StructureCandidateContractError("site_type must be explicit")
        if not isinstance(row.get("ligand_instance_locator"), Mapping):
            raise StructureCandidateContractError("ligand_instance_locator is required")

    attempts = dict(production_attempts or {})
    selected: list[dict[str, Any]] = []
    status_by_pdb: dict[str, str] = {}
    previous: list[dict[str, Any]] = []
    for row in rows:
        pdb_id = row["pdb_id"]
        if len(selected) >= max_models:
            status_by_pdb[pdb_id] = "NOT_ATTEMPTED_POLICY"
            continue
        quality = assess_structure_quality(row)
        if quality["structure_grade"] not in {"Q1", "Q2"}:
            status_by_pdb[pdb_id] = quality["reason_codes"][0] if quality["reason_codes"] else "STRUCTURE_QUALITY_UNRESOLVED"
            continue
        duplicate = False
        unresolved = False
        for chosen in previous:
            diversity = compare_candidate_diversity(chosen, row)
            if diversity["diversity_status"] == "DUPLICATE_CANDIDATE":
                duplicate = True
                break
            if diversity["diversity_status"] == "DIVERSITY_UNRESOLVED":
                unresolved = True
        if duplicate:
            status_by_pdb[pdb_id] = "DUPLICATE_CANDIDATE"
            continue
        if unresolved:
            status_by_pdb[pdb_id] = "DIVERSITY_UNRESOLVED"
            continue
        attempt = attempts.get(pdb_id, "NOT_ATTEMPTED")
        if attempt != "PASS":
            status_by_pdb[pdb_id] = "PRODUCTION_FAILED" if attempt == "FAIL" else "NOT_ATTEMPTED_POLICY"
            continue
        item = {
            "queue_rank": len(selected) + 1,
            "pdb_id": pdb_id,
            "input_hash": row["input_hash"],
            "target_chain_ids": row.get("target_chain_ids", []),
            "ligand_instance_locator": dict(row["ligand_instance_locator"]),
            "site_type": row["site_type"],
            "covalent_status": quality["covalent_status"],
            "structure_grade": quality["structure_grade"],
            "m4_decision_hash": row["m4_decision_hash"],
            "diversity_status": "PRIMARY_MODEL" if not selected else "DIVERSE_INCREMENT",
            "selected": True,
        }
        selected.append(item)
        previous.append(row)
        status_by_pdb[pdb_id] = "SELECTED"
    return {
        "target_id": target_id,
        "max_models": max_models,
        "ordered_candidates": selected,
        "candidate_status_by_pdb": status_by_pdb,
        "selected_model_count": len(selected),
    }


__all__ = [
    "StructureQualityContractError",
    "assess_structure_quality",
    "build_structure_plan_fragment",
    "compare_candidate_diversity",
]
