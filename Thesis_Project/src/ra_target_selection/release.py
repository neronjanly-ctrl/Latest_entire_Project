"""Release validation and immutable RA-TS-1.1 handoff artifact generation."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from common.hashing import ContractError, sha256_file
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

CORE_TARGET_COLUMNS = (
    "target_id", "gene_id", "hgnc_id", "gene_symbol", "uniprot_id", "taxon_id",
    "disease_grade", "evidence_ids", "independent_study_count", "axis_ids",
    "best_structure_grade", "accepted_model_count", "n_activity_records",
    "n_active_unique", "n_active_unique_fp_ready", "active_scaffold_count",
    "n_site_supported", "n_site_unknown", "redundancy_disposition",
    "inclusion_reason", "docking_smoke_status", "similarity_smoke_status",
    "final_review_id", "release_id",
)
STRUCTURE_MANIFEST_COLUMNS = (
    "model_id", "target_id", "pdb_id", "site_type", "model_rank",
    "input_hash", "structure_grade", "target_chain_ids",
    "ligand_instance_locator", "pocket_path", "properties_path", "m4_decision_hash",
)
_REQUIRED_SOURCE_GROUPS = {
    "open_targets": {"open_targets", "opentargets"},
    "gwas_catalog": {"gwas_catalog"},
    "literature": {"europe_pmc", "pubmed"},
    "hgnc": {"hgnc"},
    "uniprot": {"uniprot"},
    "rcsb_pdb": {"rcsb", "rcsb_pdb"},
    "pdbe_sifts": {"sifts", "pdbe_sifts"},
    "pdb_ccd": {"ccd", "pdb_ccd"},
    "chembl": {"chembl"},
    "reactome": {"reactome"},
}
_COMPLETE_SOURCE_STATUSES = {"SUCCESS_COMPLETE", "SUCCESS_ZERO_RESULTS"}


class ReleaseContractError(ContractError):
    """Raised when release validation or freeze artifact contracts are violated."""


def _walk_nulls(value: Any, path: str = "$") -> list[str]:
    unresolved: list[str] = []
    if value is None:
        unresolved.append(path)
    elif isinstance(value, Mapping):
        for key, child in value.items():
            unresolved.extend(_walk_nulls(child, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            unresolved.extend(_walk_nulls(child, f"{path}[{index}]"))
    return unresolved


def _is_nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _axis_mapping_ready(resolved_config: Mapping[str, Any]) -> bool:
    pathway = resolved_config.get("pathways")
    axes = pathway.get("axes") if isinstance(pathway, Mapping) else None
    if not isinstance(axes, list) or len(axes) != 7:
        return False
    seen: set[str] = set()
    for axis in axes:
        if not isinstance(axis, Mapping):
            return False
        axis_id = axis.get("id") or axis.get("axis_id")
        if axis_id not in {f"A0{i}" for i in range(1, 8)} or axis_id in seen:
            return False
        seen.add(axis_id)
        reactome_ids = axis.get("reactome_pathways", [])
        manual = axis.get("approved_manual_mappings", [])
        if not reactome_ids and not manual:
            return False
    return seen == {f"A0{i}" for i in range(1, 8)}


def _index_sets(index_snapshot: Mapping[str, Any]) -> dict[str, set[str]]:
    keys = (
        "core_target_ids", "proteins_csv_target_ids",
        "model_target_ids", "fp2_target_ids",
    )
    result: dict[str, set[str]] = {}
    for key in keys:
        values = index_snapshot.get(key)
        if not isinstance(values, (list, tuple, set)):
            raise ReleaseContractError(f"index_snapshot.{key} must be a collection of target IDs")
        if any(not isinstance(value, str) or not value.startswith("UP:") for value in values):
            raise ReleaseContractError(f"index_snapshot.{key} contains a non-canonical target ID")
        result[key] = set(values)
    return result


def validate_release(
    core_target_records: Iterable[Mapping[str, Any]],
    resolved_config: Mapping[str, Any],
    source_manifest: Iterable[Mapping[str, Any]],
    production_by_target: Mapping[str, Mapping[str, Any]],
    index_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate science, production, sources, and all four target indexes before freeze."""
    records = [dict(row) for row in core_target_records]
    errors: list[dict[str, Any]] = []
    blockers: list[dict[str, Any]] = []
    target_ids = [row.get("target_id") for row in records]
    if any(not isinstance(target_id, str) or not target_id.startswith("UP:") for target_id in target_ids):
        errors.append({"reason_code": "INVALID_TARGET_ID", "message": "Core target IDs must be canonical UP:<accession>."})
    if len(target_ids) != len(set(target_ids)):
        errors.append({"reason_code": "DUPLICATE_CORE_TARGET", "message": "core_targets.tsv target_id values must be unique."})
    if len(records) > 200:
        errors.append({"reason_code": "CORE_TARGET_LIMIT_EXCEEDED", "message": "Core target count exceeds 200."})
    for row in records:
        missing_columns = [field for field in CORE_TARGET_COLUMNS if field not in row]
        if missing_columns:
            errors.append({
                "reason_code": "CORE_TARGET_SCHEMA_INCOMPLETE",
                "target_id": row.get("target_id"),
                "missing_columns": missing_columns,
            })
        if not _is_nonnegative_int(row.get("n_active_unique_fp_ready")) or row.get("n_active_unique_fp_ready") < 15:
            errors.append({
                "reason_code": "LIGAND_COUNT_BELOW_THRESHOLD",
                "target_id": row.get("target_id"),
                "message": "core_targets.tsv must report at least 15 queryable FP2-ready unique parents.",
            })
        if row.get("best_structure_grade") not in {"Q1", "Q2"}:
            errors.append({
                "reason_code": "NO_QUALIFIED_STRUCTURE",
                "target_id": row.get("target_id"),
            })
        if not isinstance(row.get("axis_ids"), (list, tuple)) or not row.get("axis_ids"):
            blockers.append({
                "reason_code": "PATHWAY_MAPPING_PENDING",
                "target_id": row.get("target_id"),
            })

    null_paths = _walk_nulls(resolved_config)
    if null_paths:
        blockers.append({
            "reason_code": "UNRESOLVED_CONFIG",
            "message": "resolved_config.json contains unresolved null values.",
            "locations": null_paths,
        })
    if not _axis_mapping_ready(resolved_config):
        blockers.append({
            "reason_code": "PATHWAY_MAPPING_EMPTY_OR_INCOMPLETE",
            "message": "All seven axes require at least one verified Reactome pathway or approved manual mapping.",
        })

    if isinstance(source_manifest, Mapping):
        manifest_wrapper = dict(source_manifest)
        source_rows = [dict(row) for row in manifest_wrapper.get("sources", [])]
        if manifest_wrapper.get("run_completeness_status") != "SOURCE_COMPLETE":
            blockers.append({
                "reason_code": "SOURCE_INCOMPLETE",
                "message": "source_manifest.run_completeness_status is not SOURCE_COMPLETE.",
            })
        if manifest_wrapper.get("missing_or_failed_required_sources"):
            blockers.append({
                "reason_code": "SOURCE_INCOMPLETE",
                "message": "source_manifest reports missing_or_failed_required_sources.",
                "items": manifest_wrapper["missing_or_failed_required_sources"],
            })
    else:
        source_rows = [dict(row) for row in source_manifest]
    source_ids = [row.get("source_id") for row in source_rows]
    if len(source_ids) != len(set(source_ids)):
        blockers.append({
            "reason_code": "SOURCE_MANIFEST_DUPLICATE",
            "message": "source_manifest must contain one record per source_id.",
        })
    by_source = {row.get("source_id"): row for row in source_rows}
    for group_id, aliases in sorted(_REQUIRED_SOURCE_GROUPS.items()):
        matched = [by_source[source_id] for source_id in aliases if source_id in by_source]
        if not any(
            row.get("required") is True and row.get("status") in _COMPLETE_SOURCE_STATUSES
            for row in matched
        ):
            blockers.append({
                "reason_code": "SOURCE_INCOMPLETE",
                "source_group": group_id,
                "accepted_source_ids": sorted(aliases),
                "message": "Required source group is absent or not completely retrieved.",
            })

    for target_id in sorted(value for value in target_ids if isinstance(value, str)):
        record = next((row for row in records if row.get("target_id") == target_id), {})
        production = production_by_target.get(target_id)
        if not isinstance(production, Mapping):
            blockers.append({
                "reason_code": "PRODUCTION_NOT_EVALUATED",
                "target_id": target_id,
                "message": "No production validation record exists for this target.",
            })
            continue
        checks = (
            (record.get("disease_grade") in {"D1", "D2"}, "DISEASE_REVIEW_UNRESOLVED"),
            (record.get("taxon_id") in {9606, "9606"}, "NON_HUMAN_OR_IDENTITY_UNRESOLVED"),
            (record.get("final_review_id") not in (None, ""), "FINAL_REVIEW_MISSING"),
            (production.get("final_review_status") == "FINAL_APPROVED", "FINAL_REVIEW_NOT_APPROVED"),
            (production.get("status") == "PASS", "PRODUCTION_FAILED"),
            (_is_nonnegative_int(production.get("accepted_model_count"))
             and 1 <= production.get("accepted_model_count") <= 3, "MODEL_COUNT_OUT_OF_RANGE"),
            (production.get("accepted_model_count") == record.get("accepted_model_count"),
             "STRUCTURE_MODEL_COUNT_MISMATCH"),
            (_is_nonnegative_int(record.get("n_active_unique_fp_ready"))
             and record.get("n_active_unique_fp_ready") >= 15, "LIGAND_COUNT_BELOW_THRESHOLD"),
            (production.get("docking_smoke_status") == "PASS", "DOCKING_SMOKE_FAILED"),
            (production.get("similarity_smoke_status") == "PASS", "SIMILARITY_SMOKE_FAILED"),
            (_is_nonnegative_int(production.get("queryable_fp2_parent_count"))
             and production.get("queryable_fp2_parent_count") >= 15, "LIGAND_COUNT_BELOW_THRESHOLD"),
        )
        for passed, reason in checks:
            if not passed:
                errors.append({
                    "reason_code": reason,
                    "target_id": target_id,
                    "message": f"Release requirement {reason} is not satisfied.",
                })

    try:
        indexes = _index_sets(index_snapshot)
        core = indexes["core_target_ids"]
        record_ids = {target_id for target_id in target_ids if isinstance(target_id, str)}
        if core != record_ids:
            errors.append({
                "reason_code": "INDEX_MISMATCH",
                "index": "core_targets.tsv",
                "missing_target_ids": sorted(record_ids - core),
                "orphan_target_ids": sorted(core - record_ids),
                "message": "Core index must match the released core target records.",
            })
        for key, values in indexes.items():
            if values != core:
                errors.append({
                    "reason_code": "INDEX_MISMATCH",
                    "index": key,
                    "missing_target_ids": sorted(core - values),
                    "orphan_target_ids": sorted(values - core),
                    "message": "Core targets, Proteins.csv, model directories and FP2 target index must match bidirectionally.",
                })
    except ReleaseContractError as exc:
        errors.append({"reason_code": "INDEX_MISMATCH", "message": str(exc)})

    status = "FAIL" if errors else "BLOCKED" if blockers else "PASS"
    return {
        "schema_version": "1.0",
        "status": status,
        "freeze_allowed": status == "PASS",
        "core_target_count": len(records),
        "errors": errors,
        "blockers": blockers,
        "source_count": len(source_rows),
        "required_source_groups": {key: sorted(value) for key, value in _REQUIRED_SOURCE_GROUPS.items()},
        "index_consistency": not any(row["reason_code"] == "INDEX_MISMATCH" for row in errors),
    }


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(value)


def _atomic_write(path: Path, content: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _tsv_bytes(rows: Iterable[Mapping[str, Any]], columns: tuple[str, ...]) -> bytes:
    from io import StringIO

    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, delimiter="\t", lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _cell(row.get(column)) for column in columns})
    return stream.getvalue().encode("utf-8")


def freeze_release(
    validation_result: Mapping[str, Any],
    core_target_records: Iterable[Mapping[str, Any]],
    structure_records: Iterable[Mapping[str, Any]],
    output_dir: Path | str,
    *,
    release_id: str,
    resolved_config: Mapping[str, Any] | None = None,
    source_manifest: Iterable[Mapping[str, Any]] = (),
    source_revision: str = "NOT_RECORDED",
    repo_root: Path | None = None,
) -> dict[str, Path]:
    """Write release tables and manifests only after a successful validate gate."""
    if validation_result.get("status") != "PASS" or validation_result.get("freeze_allowed") is not True:
        raise ReleaseContractError("freeze is blocked: validate_release must return PASS")
    if not isinstance(release_id, str) or not release_id.strip():
        raise ReleaseContractError("release_id must be non-empty")
    records = [dict(row) for row in core_target_records]
    structures = [dict(row) for row in structure_records]
    accepted_by_target = {
        str(row["target_id"]): int(row["accepted_model_count"])
        for row in records
    }
    structure_counts: dict[str, int] = {}
    seen_model_ids: set[str] = set()
    for row in structures:
        target_id = row.get("target_id")
        model_id = row.get("model_id")
        if target_id not in accepted_by_target:
            raise ReleaseContractError(f"Structure manifest contains orphan target_id {target_id!r}")
        if not isinstance(model_id, str) or not model_id.strip() or model_id in seen_model_ids:
            raise ReleaseContractError("Structure manifest model_id values must be unique and non-empty")
        seen_model_ids.add(model_id)
        if row.get("site_type") not in {"ORTHOSTERIC", "ALLOSTERIC"}:
            raise ReleaseContractError(f"{model_id} must carry the actual ORTHOSTERIC/ALLOSTERIC site_type")
        structure_counts[target_id] = structure_counts.get(target_id, 0) + 1
    if structure_counts != accepted_by_target:
        raise ReleaseContractError(
            f"Structure manifest counts do not match accepted_model_count: "
            f"expected={accepted_by_target}, actual={structure_counts}"
        )
    try:
        root = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise ReleaseContractError(f"Release output must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)

    core_path = root / "core_targets.tsv"
    structure_path = root / "structure_manifest.tsv"
    _atomic_write(core_path, _tsv_bytes(records, CORE_TARGET_COLUMNS))
    _atomic_write(structure_path, _tsv_bytes(structures, STRUCTURE_MANIFEST_COLUMNS))

    artifact_hashes = {
        core_path.name: sha256_file(core_path),
        structure_path.name: sha256_file(structure_path),
    }
    release_manifest = {
        "schema_version": "1.0",
        "release_id": release_id,
        "protocol_version": "RA-TS-1.1",
        "source_revision": source_revision,
        "validation_status": "PASS",
        "core_target_count": len(records),
        "structure_model_count": len(structures),
        "resolved_config_sha256": (
            hashlib.sha256(json.dumps(resolved_config, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
            if resolved_config is not None else None
        ),
        "source_manifest_sha256": (
            hashlib.sha256(json.dumps(list(source_manifest), ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        ),
        "artifact_sha256": artifact_hashes,
    }
    release_path = root / "release_manifest.json"
    _atomic_write(
        release_path,
        (json.dumps(release_manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8"),
    )
    artifact_hashes[release_path.name] = sha256_file(release_path)

    acceptance_manifest = {
        "schema_version": "1.0",
        "release_id": release_id,
        "overall_status": "PASS",
        "checks": [
            {"check_id": "RELEASE_VALIDATE", "status": "PASS", "evidence": "validate_release"},
            {"check_id": "CORE_TARGETS_TSV", "status": "PASS", "evidence": core_path.name},
            {"check_id": "STRUCTURE_MANIFEST_TSV", "status": "PASS", "evidence": structure_path.name},
        ],
        "artifact_sha256": artifact_hashes,
    }
    acceptance_path = root / "acceptance_manifest.json"
    _atomic_write(
        acceptance_path,
        (json.dumps(acceptance_manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8"),
    )
    return {
        core_path.name: core_path,
        structure_path.name: structure_path,
        release_path.name: release_path,
        acceptance_path.name: acceptance_path,
    }


__all__ = [
    "CORE_TARGET_COLUMNS",
    "STRUCTURE_MANIFEST_COLUMNS",
    "ReleaseContractError",
    "freeze_release",
    "validate_release",
]
