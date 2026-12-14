"""Seven-axis Reactome and human-signed literature mapping (A6)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from ra_target_selection.curation import CurationSignatureError, validate_curation_decision


class AxisMappingContractError(ValueError):
    """Raised when the frozen seven-axis mapping contract is malformed."""


def _normalize_text(value: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _target_id(target_uniprot: Any) -> str:
    if not isinstance(target_uniprot, str) or not re.fullmatch(
        r"[A-Z0-9][A-Z0-9_-]{4,14}", target_uniprot.strip().upper()
    ):
        raise AxisMappingContractError("target_uniprot must be a stable UniProt accession")
    return f"UP:{target_uniprot.strip().upper()}"


def _axis_index(config: Mapping[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    axes = config.get("axes")
    if not isinstance(axes, list) or len(axes) != 7:
        raise AxisMappingContractError("pathway scope must define exactly seven frozen axes")
    by_id: dict[str, dict[str, Any]] = {}
    pathway_to_axis: dict[str, str] = {}
    for axis in axes:
        if not isinstance(axis, Mapping):
            raise AxisMappingContractError("each axis definition must be a mapping")
        axis_id = axis.get("axis_id")
        if not isinstance(axis_id, str) or not re.fullmatch(r"A0[1-7]", axis_id):
            raise AxisMappingContractError(f"Invalid frozen axis_id {axis_id!r}; ad-hoc OTHER axis is forbidden")
        if axis_id in by_id:
            raise AxisMappingContractError(f"Duplicate frozen axis_id {axis_id!r}")
        by_id[axis_id] = dict(axis)
        pathways = axis.get("reactome_pathways", [])
        if not isinstance(pathways, list):
            raise AxisMappingContractError(f"{axis_id}.reactome_pathways must be a list")
        for pathway_id in pathways:
            if not isinstance(pathway_id, str) or not pathway_id.strip():
                raise AxisMappingContractError(f"{axis_id} contains an invalid Reactome stable ID")
            if pathway_id in pathway_to_axis:
                raise AxisMappingContractError(f"Reactome pathway {pathway_id!r} maps to multiple axes")
            pathway_to_axis[pathway_id] = axis_id
    if set(by_id) != {f"A0{i}" for i in range(1, 8)}:
        raise AxisMappingContractError("Frozen axis IDs must be exactly A01..A07")
    return by_id, pathway_to_axis


def _broad_ancestor_keys(config: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    entries = config.get("broad_ancestor_blacklist", [])
    names: set[str] = set()
    stable_ids: set[str] = set()
    for item in entries:
        if not isinstance(item, Mapping):
            continue
        if item.get("name"):
            names.add(_normalize_text(item["name"]))
        if item.get("stable_id"):
            stable_ids.add(str(item["stable_id"]).strip())
    return names, stable_ids


def build_axis_coverage(
    pathway_records: Iterable[Mapping[str, Any]],
    manual_mappings: Iterable[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    approved_human_reviewer_ids: Iterable[str] = (),
) -> dict[str, Any]:
    """Map only frozen Reactome relations or allowlisted PI-signed literature evidence to A01..A07."""
    if not isinstance(config, Mapping):
        raise AxisMappingContractError("pathway scope config must be a mapping")
    axes, pathway_to_axis = _axis_index(config)
    release = config.get("reactome_release")
    signoff_required = config.get("human_signoff_required_before_freeze", True)
    if not isinstance(signoff_required, bool):
        raise AxisMappingContractError("human_signoff_required_before_freeze must be boolean")
    signoff = config.get("human_signoff")
    signoff_valid = False
    if isinstance(signoff, Mapping):
        reviewer_id = signoff.get("reviewer_id")
        signed_at = signoff.get("signed_at_utc")
        notes = signoff.get("notes")
        if all(isinstance(value, str) and value.strip() for value in (reviewer_id, signed_at, notes)):
            try:
                parsed_signed_at = datetime.fromisoformat(signed_at.replace("Z", "+00:00"))
                signoff_valid = (
                    parsed_signed_at.tzinfo is not None
                    and parsed_signed_at.utcoffset() == timezone.utc.utcoffset(parsed_signed_at)
                )
            except ValueError:
                signoff_valid = False
    source_freeze_ready = release is not None and (not signoff_required or signoff_valid)
    allowed_relations = set(config.get("allowed_relations", []))
    if allowed_relations != {
        "DIRECT_PARTICIPANT", "SUPPORTED_UPSTREAM", "SUPPORTED_DOWNSTREAM"
    }:
        raise AxisMappingContractError("allowed_relations must match the three frozen v1.1 relations")
    broad_names, broad_ids = _broad_ancestor_keys(config)
    evidence_by_target: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    rejected: list[dict[str, Any]] = []
    rejected_targets: set[str] = set()
    pending_targets: set[str] = set()
    pending_manual_targets: set[str] = set()

    for raw in pathway_records:
        if not isinstance(raw, Mapping):
            raise AxisMappingContractError("Reactome pathway record must be an object")
        target = _target_id(raw.get("target_uniprot"))
        pathway_id = str(raw.get("pathway_id") or "").strip()
        pathway_name = str(raw.get("pathway_name") or "")
        reason: str | None = None
        if pathway_id in broad_ids or _normalize_text(pathway_name) in broad_names:
            reason = "BROAD_ANCESTOR_EXCLUDED"
        elif not isinstance(raw.get("is_inferred"), bool) or not isinstance(raw.get("is_ortholog"), bool):
            reason = "INFERENCE_STATUS_UNKNOWN"
        elif raw.get("is_inferred") is True:
            reason = "INFERRED_EVIDENCE_NOT_COUNTED"
        elif raw.get("is_ortholog") is True:
            reason = "ORTHOLOG_EVIDENCE_NOT_COUNTED"
        elif raw.get("is_enrichment_only") is True:
            reason = "ENRICHMENT_ONLY_NOT_COUNTED"
        elif raw.get("relation") not in allowed_relations:
            reason = "RELATION_OUTSIDE_FROZEN_SCOPE"
        elif not source_freeze_ready:
            reason = "PATHWAY_SCOPE_HUMAN_SIGNOFF_PENDING" if release is not None else "REACTOME_RELEASE_NOT_FROZEN"
            pending_targets.add(target)
        elif raw.get("reactome_release") != release:
            reason = "REACTOME_RELEASE_MISMATCH"
        elif pathway_id not in pathway_to_axis:
            reason = "OUTSIDE_FROZEN_FUNCTIONAL_SCOPE"
        if reason:
            rejected_targets.add(target)
            rejected.append({
                "target_id": target,
                "evidence_id": raw.get("evidence_id"),
                "pathway_id": pathway_id,
                "reason_code": reason,
            })
            continue
        axis_id = pathway_to_axis[pathway_id]
        sub_branch = raw.get("sub_branch")
        if sub_branch is not None and sub_branch not in axes[axis_id].get("sub_branches", []):
            rejected_targets.add(target)
            rejected.append({
                "target_id": target,
                "evidence_id": raw.get("evidence_id"),
                "pathway_id": pathway_id,
                "reason_code": "SUB_BRANCH_OUTSIDE_FROZEN_AXIS",
            })
            continue
        evidence_id = raw.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            raise AxisMappingContractError("Reactome mapping evidence_id must be non-empty")
        evidence_by_target[target][axis_id].append({
            "evidence_id": evidence_id.strip(),
            "source": "REACTOME",
            "reactome_release": release,
            "pathway_id": pathway_id,
            "pathway_name": pathway_name,
            "relation": raw["relation"],
            "sub_branch": sub_branch,
            "evidence_locator": raw.get("evidence_locator"),
        })

    for raw in manual_mappings:
        if not isinstance(raw, Mapping):
            raise AxisMappingContractError("manual literature mapping must be an object")
        target = _target_id(raw.get("target_uniprot"))
        axis_id = raw.get("axis_id")
        if axis_id not in axes:
            raise AxisMappingContractError(
                f"manual mapping axis_id {axis_id!r} is not one of A01..A07; ad-hoc OTHER is forbidden"
            )
        sub_branch = raw.get("sub_branch")
        if sub_branch not in axes[axis_id].get("sub_branches", []):
            raise AxisMappingContractError(
                f"manual mapping sub_branch {sub_branch!r} is not frozen under {axis_id}"
            )
        evidence_id = raw.get("evidence_id")
        evidence_hash = raw.get("evidence_hash")
        decision = raw.get("review_decision")
        relation = raw.get("relation")
        if not source_freeze_ready:
            rejected_targets.add(target)
            pending_targets.add(target)
            pending_manual_targets.add(target)
            rejected.append({
                "target_id": target,
                "evidence_id": evidence_id,
                "axis_id": axis_id,
                "reason_code": "PATHWAY_SCOPE_HUMAN_SIGNOFF_PENDING" if release is not None else "REACTOME_RELEASE_NOT_FROZEN",
            })
            continue
        if relation not in allowed_relations:
            rejected_targets.add(target)
            rejected.append({
                "target_id": target,
                "evidence_id": evidence_id,
                "axis_id": axis_id,
                "reason_code": "RELATION_OUTSIDE_FROZEN_SCOPE",
            })
            continue
        if not (isinstance(raw.get("pmid"), str) and raw["pmid"].strip()
                or isinstance(raw.get("doi"), str) and raw["doi"].strip()):
            raise AxisMappingContractError("manual mapping must include a PMID or DOI")
        if not isinstance(raw.get("excerpt_locator"), str) or not raw["excerpt_locator"].strip():
            raise AxisMappingContractError("manual mapping must include excerpt_locator")
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            raise AxisMappingContractError("manual mapping evidence_id must be non-empty")
        if not isinstance(evidence_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", evidence_hash):
            raise AxisMappingContractError("manual mapping evidence_hash must be lowercase SHA-256")
        if not isinstance(decision, Mapping):
            rejected_targets.add(target)
            pending_manual_targets.add(target)
            rejected.append({
                "target_id": target,
                "evidence_id": evidence_id,
                "axis_id": axis_id,
                "reason_code": "MANUAL_MAPPING_NOT_HUMAN_SIGNED",
            })
            continue
        try:
            normalized = validate_curation_decision(
                decision,
                expected_evidence_hash=evidence_hash,
                approved_human_reviewer_ids=approved_human_reviewer_ids,
            )
            if (
                normalized["decision"] != "APPROVE"
                or normalized["target_id"] != target
                or normalized.get("evidence_id") != evidence_id
            ):
                raise CurationSignatureError("Manual mapping approval does not bind the target/evidence")
        except CurationSignatureError:
            rejected_targets.add(target)
            pending_manual_targets.add(target)
            rejected.append({
                "target_id": target,
                "evidence_id": evidence_id,
                "axis_id": axis_id,
                "reason_code": "MANUAL_MAPPING_SIGNATURE_INVALID",
            })
            continue
        evidence_by_target[target][axis_id].append({
            "evidence_id": evidence_id,
            "source": "HUMAN_SIGNED_LITERATURE",
            "mapping_id": raw.get("mapping_id"),
            "relation": relation,
            "pmid": raw.get("pmid"),
            "doi": raw.get("doi"),
            "excerpt_locator": raw.get("excerpt_locator"),
            "sub_branch": sub_branch,
            "review_decision_id": normalized["decision_id"],
            "reviewer_id": normalized["reviewer_id"],
            "evidence_hash": evidence_hash,
        })

    targets: dict[str, Any] = {}
    for target in sorted(set(evidence_by_target) | pending_targets | rejected_targets):
        by_axis = evidence_by_target.get(target, {})
        axis_ids = sorted(by_axis)
        if axis_ids:
            status = "VERIFIED"
        elif target in pending_targets:
            status = "PENDING_SOURCE_FREEZE"
        elif target in pending_manual_targets:
            status = "PENDING_HUMAN_REVIEW"
        else:
            status = "NO_VERIFIED_AXIS_COVERAGE"
        targets[target] = {
            "target_id": target,
            "axis_ids": axis_ids,
            "distinct_supported_axes": len(axis_ids),
            "evidence_by_axis": {
                axis_id: sorted(
                    by_axis[axis_id],
                    key=lambda row: (str(row.get("evidence_id")), str(row.get("pathway_id", ""))),
                )
                for axis_id in axis_ids
            },
            "coverage_status": status,
        }
    return {
        "schema_version": "1.0",
        "reactome_release": release,
        "axis_ids": sorted(axes),
        "targets": targets,
        "rejected_records": sorted(
            rejected,
            key=lambda row: (
                str(row.get("target_id")), str(row.get("evidence_id")), str(row.get("reason_code"))
            ),
        ),
        "coverage_status": "MAPPING_COMPLETE" if source_freeze_ready else "SOURCE_FREEZE_PENDING",
        "source_freeze_ready": source_freeze_ready,
        "human_signoff_valid": signoff_valid,
    }


__all__ = ["AxisMappingContractError", "build_axis_coverage"]
