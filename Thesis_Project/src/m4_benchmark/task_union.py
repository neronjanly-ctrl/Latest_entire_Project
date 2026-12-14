"""Deterministic four-layer M4 task inventory union and input-variant manifest (B3)."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_UNIPROT_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{4,14}$")
_COMPLEXITY_FIELDS = {
    "HETEROMERIC_ASSEMBLY": ("is_multi_target_pdb", "has_heteromeric_assembly"),
    "APO_PEPTIDE_OR_CATALYTIC_MUTATION": ("is_apo", "has_peptide_ligand", "has_catalytic_mutation"),
    "COFACTOR_OR_METAL": ("has_cofactor_or_metal",),
    "MULTIPLE_LIGANDS": ("has_multiple_ligands",),
    "FUSION_CHIMERA_OR_COVALENT": ("has_fusion_or_chimera", "has_covalent_link"),
    "STANDARD_HOLO": ("is_standard_holo",),
}
_AUDIT_PREFIX = "audit_only_"


class TaskUnionContractError(ValueError):
    """Raised when task identities, input variants, or union contracts are inconsistent."""


@dataclass(frozen=True)
class TaskUnionResult:
    task_inventory: tuple[dict[str, Any], ...]
    input_variant_manifest: tuple[dict[str, Any], ...]
    summary: dict[str, Any]


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _normalize_task_key(record: Mapping[str, Any], label: str) -> tuple[str, str]:
    target = record.get("target_uniprot")
    pdb_id = record.get("pdb_id")
    if not isinstance(target, str) or not _UNIPROT_RE.fullmatch(target.strip().upper()):
        raise TaskUnionContractError(f"{label}.target_uniprot must be a stable UniProt accession")
    if not isinstance(pdb_id, str) or not pdb_id.strip():
        raise TaskUnionContractError(f"{label}.pdb_id must be a non-empty opaque PDB identifier")
    return target.strip().upper(), pdb_id.strip().upper()


def _case_id(task_key: tuple[str, str]) -> str:
    return f"M4-{task_key[0]}-{task_key[1]}"


def _variant_id(task_key: tuple[str, str], input_hash: str) -> str:
    digest = _sha256(_canonical_bytes([task_key[0], task_key[1], input_hash]))
    return f"IV-{digest[:16]}"


def _truthy_metadata(record: Mapping[str, Any], fields: tuple[str, ...]) -> bool:
    return any(record.get(field) is True for field in fields)


def _complexity_tags(record: Mapping[str, Any]) -> list[str]:
    tags = [
        category
        for category, fields in _COMPLEXITY_FIELDS.items()
        if category != "STANDARD_HOLO" and _truthy_metadata(record, fields)
    ]
    if record.get("is_standard_holo") is True:
        tags.append("STANDARD_HOLO")
    return sorted(tags)


def _build_clusters(task_rows: list[dict[str, Any]]) -> None:
    parent = list(range(len(task_rows)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            if root_left < root_right:
                parent[root_right] = root_left
            else:
                parent[root_left] = root_right

    by_target: dict[str, int] = {}
    by_pdb: dict[str, int] = {}
    for index, row in enumerate(task_rows):
        target = row["target_uniprot"]
        pdb_id = row["pdb_id"]
        if target in by_target:
            union(index, by_target[target])
        else:
            by_target[target] = index
        if pdb_id in by_pdb:
            union(index, by_pdb[pdb_id])
        else:
            by_pdb[pdb_id] = index

    components: dict[int, list[str]] = defaultdict(list)
    for index, row in enumerate(task_rows):
        components[find(index)].append(f"{row['target_uniprot']}|{row['pdb_id']}")
    cluster_ids = {
        root: f"CL-{_sha256(_canonical_bytes(sorted(members)))[:16]}"
        for root, members in components.items()
    }
    for index, row in enumerate(task_rows):
        row["cluster_id"] = cluster_ids[find(index)]


def _normalize_variant(
    record: Mapping[str, Any],
    *,
    source_default: str,
) -> dict[str, Any]:
    task_key = _normalize_task_key(record, "input_variant")
    input_hash = record.get("input_hash")
    if not isinstance(input_hash, str) or not _SHA256_RE.fullmatch(input_hash):
        raise TaskUnionContractError("input_variant.input_hash must be a lowercase SHA-256 digest")
    source = record.get("source_batch", source_default)
    if not isinstance(source, str) or not source.strip():
        raise TaskUnionContractError("input_variant.source_batch must be non-empty")
    created_at = record.get("created_at")
    if not isinstance(created_at, str) or not created_at.strip():
        raise TaskUnionContractError("input_variant.created_at must be a non-empty sortable timestamp")
    for field in ("input_complete", "protocol_compliant", "is_original_replayable", "is_holdout16"):
        if not isinstance(record.get(field), bool):
            raise TaskUnionContractError(f"input_variant.{field} must be boolean")
    path = record.get("input_path")
    if not isinstance(path, str) or not path.strip():
        raise TaskUnionContractError("input_variant.input_path must be non-empty")
    return {
        "target_uniprot": task_key[0],
        "pdb_id": task_key[1],
        "input_hash": input_hash,
        "input_variant_id": _variant_id(task_key, input_hash),
        "source_batch": source.strip(),
        "input_path": path.strip(),
        "created_at": created_at.strip(),
        "input_complete": record["input_complete"],
        "protocol_compliant": record["protocol_compliant"],
        "is_original_replayable": record["is_original_replayable"],
        "is_holdout16": record["is_holdout16"],
    }


def _merge_variants(records: Iterable[Mapping[str, Any]], source_default: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    for raw in records:
        item = _normalize_variant(raw, source_default=source_default)
        key = (item["target_uniprot"], item["pdb_id"], item["input_hash"])
        existing = merged.get(key)
        if existing is None:
            item["source_batches"] = [item.pop("source_batch")]
            item["input_paths"] = [item.pop("input_path")]
            merged[key] = item
            continue
        for field in ("input_complete", "protocol_compliant", "is_original_replayable", "is_holdout16"):
            if existing[field] != item[field]:
                raise TaskUnionContractError(
                    f"Conflicting {field} values for identical input hash {item['input_hash']}"
                )
        existing["source_batches"] = sorted(set(existing["source_batches"]) | {item["source_batch"]})
        existing["input_paths"] = sorted(set(existing["input_paths"]) | {item["input_path"]})
        existing["created_at"] = min(existing["created_at"], item["created_at"])
    by_task: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for (target, pdb_id, _), item in merged.items():
        by_task[(target, pdb_id)].append(item)
    for items in by_task.values():
        items.sort(key=lambda item: (item["created_at"], item["input_hash"]))
    return by_task


def _select_primary_variant(
    variants: list[dict[str, Any]],
    *,
    is_holdout16: bool,
) -> tuple[dict[str, Any] | None, str | None]:
    eligible = [
        item for item in variants
        if item["input_complete"] and item["protocol_compliant"]
    ]
    if not eligible:
        return None, None
    if is_holdout16:
        original = [item for item in eligible if item["is_original_replayable"]]
        if original:
            chosen = sorted(original, key=lambda item: (item["created_at"], item["input_hash"]))[0]
            return chosen, "HOLDOUT16_ORIGINAL_REPLAYABLE"
        chosen = max(eligible, key=lambda item: (item["created_at"], item["input_hash"]))
        return chosen, "HOLDOUT16_ORIGINAL_UNAVAILABLE_FALLBACK_LATEST"
    chosen = max(eligible, key=lambda item: (item["created_at"], item["input_hash"]))
    return chosen, "LATEST_COMPLETE_PROTOCOL_COMPLIANT"


def build_m4_task_union(
    *,
    p64_records: Iterable[Mapping[str, Any]],
    p20_records: Iterable[Mapping[str, Any]],
    p64_variants: Iterable[Mapping[str, Any]],
    p20_variants: Iterable[Mapping[str, Any]],
    holdout_case_ids: Iterable[str] = (),
) -> TaskUnionResult:
    """Union P64/C64 and P20/C20 while keeping PDB, task and input-version identities distinct."""
    p64_rows = [dict(row) for row in p64_records]
    p20_rows = [dict(row) for row in p20_records]
    p64_pairs = {_normalize_task_key(row, "P64") for row in p64_rows}
    p20_pairs = {_normalize_task_key(row, "P20") for row in p20_rows}
    if len(p64_pairs) != len(p64_rows):
        raise TaskUnionContractError("P64 contains duplicate target_uniprot + pdb_id task pairs")
    if len(p20_pairs) != len(p20_rows):
        raise TaskUnionContractError("P20 contains duplicate target_uniprot + pdb_id task pairs")

    source_case_ids: dict[tuple[str, str], set[str]] = defaultdict(set)
    holdout_keys = {item.strip() for item in holdout_case_ids if isinstance(item, str) and item.strip()}
    case_to_task: dict[str, tuple[str, str]] = {}
    metadata_by_task: dict[tuple[str, str], dict[str, Any]] = {}
    audit_presence_by_task: dict[tuple[str, str], bool] = defaultdict(bool)
    for source, rows in (("P64", p64_rows), ("P20", p20_rows)):
        for row in rows:
            key = _normalize_task_key(row, source)
            source_case_id = row.get("source_case_id")
            if source_case_id is not None:
                if not isinstance(source_case_id, str) or not source_case_id.strip():
                    raise TaskUnionContractError(f"{source}.source_case_id must be a non-empty string")
                source_case_id = source_case_id.strip()
                previous = case_to_task.get(source_case_id)
                if previous is not None and previous != key:
                    raise TaskUnionContractError(
                        f"case_id {source_case_id!r} maps to multiple target_uniprot + pdb_id tasks"
                    )
                case_to_task[source_case_id] = key
                source_case_ids[key].add(source_case_id)
            current = metadata_by_task.setdefault(key, {})
            current.setdefault("_source_batches", set()).add(source)
            for field, value in row.items():
                if field.startswith(_AUDIT_PREFIX):
                    audit_presence_by_task[key] = True
                    continue
                if field == "source_batches" or field == "source_case_id":
                    continue
                if field not in current or current[field] in (None, "", False):
                    current[field] = value

    variant_by_task = _merge_variants(p64_variants, "P64")
    p20_variant_by_task = _merge_variants(p20_variants, "P20")
    for key, items in p20_variant_by_task.items():
        for item in items:
            same_hash = next(
                (candidate for candidate in variant_by_task.get(key, [])
                 if candidate["input_hash"] == item["input_hash"]),
                None,
            )
            if same_hash is None:
                variant_by_task.setdefault(key, []).append(item)
            else:
                same_hash["source_batches"] = sorted(
                    set(same_hash["source_batches"]) | set(item["source_batches"])
                )
                same_hash["input_paths"] = sorted(
                    set(same_hash["input_paths"]) | set(item["input_paths"])
                )
    for items in variant_by_task.values():
        items.sort(key=lambda item: (item["created_at"], item["input_hash"]))

    task_keys = sorted(p64_pairs | p20_pairs)
    task_rows: list[dict[str, Any]] = []
    variant_rows: list[dict[str, Any]] = []
    for key in task_keys:
        target, pdb_id = key
        case_id = _case_id(key)
        source_ids = sorted(source_case_ids.get(key, set()))
        is_holdout = bool(set(source_ids).intersection(holdout_keys)) or any(
            item["is_holdout16"] for item in variant_by_task.get(key, [])
        )
        variants = variant_by_task.get(key, [])
        chosen, selection_reason = _select_primary_variant(variants, is_holdout16=is_holdout)
        for variant_item in variants:
            variant_rows.append({
                **variant_item,
                "case_id": case_id,
                "target_uniprot": target,
                "pdb_id": pdb_id,
                "is_primary": chosen is not None and variant_item["input_variant_id"] == chosen["input_variant_id"],
                "is_holdout16": is_holdout,
            })
        metadata = metadata_by_task.get(key, {})
        task_rows.append({
            "case_id": case_id,
            "target_uniprot": target,
            "pdb_id": pdb_id,
            "target_label": metadata.get("target_label", ""),
            "task_sources": sorted(metadata.get("_source_batches", set())),
            "source_case_ids": source_ids,
            "cluster_id": "",
            "complexity_pre_tags": _complexity_tags(metadata),
            "is_holdout16": is_holdout,
            "primary_input_variant_id": chosen["input_variant_id"] if chosen else None,
            "primary_input_hash": chosen["input_hash"] if chosen else None,
            "primary_input_path": chosen["input_paths"][0] if chosen else None,
            "primary_selection_reason": selection_reason,
            "input_availability": "AVAILABLE" if chosen else "MISSING_INPUT",
            "historical_audit_summary": {
                "has_historical_status": audit_presence_by_task.get(key, False),
                "audit_fields_retained_outside_model_view": True,
            },
        })

    _build_clusters(task_rows)
    task_rows.sort(key=lambda row: (row["target_uniprot"], row["pdb_id"]))
    variant_rows.sort(key=lambda row: (row["target_uniprot"], row["pdb_id"], row["created_at"], row["input_hash"]))
    pdb64 = {pdb for _, pdb in p64_pairs}
    pdb20 = {pdb for _, pdb in p20_pairs}
    available = sum(row["input_availability"] == "AVAILABLE" for row in task_rows)
    summary = {
        "schema_version": "1.0",
        "p64_unique_pdb_count": len(pdb64),
        "p20_unique_pdb_count": len(pdb20),
        "n_unique_pdb": len(pdb64 | pdb20),
        "c64_task_count": len(p64_pairs),
        "c20_task_count": len(p20_pairs),
        "n_task": len(task_rows),
        "n_input_variants": len(variant_rows),
        "n_planned": len(task_rows),
        "n_available": available,
        "n_missing_input": len(task_rows) - available,
        "legacy_historical_calls_archived_outside_new_budget": 344,
        "task_identity": "target_uniprot + pdb_id",
        "pdb_identity": "opaque pdb_id",
        "input_variant_identity": "target_uniprot + pdb_id + input_hash",
        "cluster_count": len({row["cluster_id"] for row in task_rows}),
    }
    return TaskUnionResult(tuple(task_rows), tuple(variant_rows), summary)


def build_logical_run_id(
    *,
    case_id: str,
    input_variant_id: str,
    group_id: str,
    provider_profile: str,
    replicate_id: str,
) -> str:
    """Derive a stable logical execution ID; transport attempts are deliberately excluded."""
    values = [case_id, input_variant_id, group_id, provider_profile, replicate_id]
    if any(not isinstance(item, str) or not item.strip() for item in values):
        raise TaskUnionContractError("Logical run identity fields must all be non-empty strings")
    return f"RUN-{_sha256(_canonical_bytes(values))[:24]}"


def _atomic_write_text(path: Path, content: str) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _tsv_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def write_task_union_outputs(
    result: TaskUnionResult,
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    """Write deterministic manifests to a protected external runtime directory."""
    try:
        safe_dir = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise TaskUnionContractError(f"Output directory must be outside protected roots: {exc}") from exc
    safe_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "m4_task_inventory.tsv": safe_dir / "m4_task_inventory.tsv",
        "input_variant_manifest.tsv": safe_dir / "input_variant_manifest.tsv",
        "task_union_summary.json": safe_dir / "task_union_summary.json",
    }
    for key, rows in (
        ("m4_task_inventory.tsv", result.task_inventory),
        ("input_variant_manifest.tsv", result.input_variant_manifest),
    ):
        fields = sorted({field for row in rows for field in row})
        from io import StringIO

        buffer = StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _tsv_value(row.get(field)) for field in fields})
        _atomic_write_text(outputs[key], buffer.getvalue())
    _atomic_write_text(
        outputs["task_union_summary.json"],
        json.dumps(result.summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
    )
    return outputs


def _read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RA-KDP B3 M4 task union")
    parser.add_argument("--p64", type=Path, required=True)
    parser.add_argument("--p20", type=Path, required=True)
    parser.add_argument("--p64-variants", type=Path, required=True)
    parser.add_argument("--p20-variants", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    result = build_m4_task_union(
        p64_records=_read_tsv(args.p64),
        p20_records=_read_tsv(args.p20),
        p64_variants=_read_tsv(args.p64_variants),
        p20_variants=_read_tsv(args.p20_variants),
    )
    outputs = write_task_union_outputs(result, args.output_dir)
    print(json.dumps({
        "status": "SYNTHETIC_OR_SUPPLIED_INPUTS_PROCESSED",
        "summary": result.summary,
        "outputs": {key: str(value) for key, value in outputs.items()},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
