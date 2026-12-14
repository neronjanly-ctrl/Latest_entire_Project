"""Ticket 02 (B2): Read-only 64-target Round-1 & Round-2 full PDB inventory builder."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from common.hashing import (
    ContractError,
    canonical_json_bytes,
    sha256_bytes,
    sha256_file,
    validate_json_schema,
    verify_file_sha256,
)
from history_audit._io_guard import (
    ReadOnlyViolationError,
    atomic_write_json,
    atomic_write_tsv,
    ensure_safe_output_dir,
)
from history_audit._pdb_sources import (
    Round1PairData,
    Round2PairData,
    collect_round1_expa_records,
    collect_round2_expa_v2_records,
    find_cached_mmcif,
    historical_root,
)
from history_audit.asset_reconciliation import (
    FROZEN_TARGETS_64_SHA256,
    SeedTarget,
    default_exact_forbidden_output_dirs,
    default_readonly_historical_roots,
    parse_targets_64,
)

SCRIPT_VERSION = "history_audit.pdb_inventory@0.1.0"
AUDIT_ONLY_PREFIX = "audit_only_"
_SCHEMAS_DIR = Path(__file__).resolve().parent / "_schemas"
_ROWS_SCHEMA_PATH = _SCHEMAS_DIR / "pdb_inventory_64_rows.schema.json"
_SUMMARY_SCHEMA_PATH = _SCHEMAS_DIR / "pdb_inventory_64_summary.schema.json"

MODEL_READABLE_INVENTORY_FIELDS: tuple[str, ...] = (
    "target_id",
    "target_label",
    "target_uniprot",
    "pdb_id",
    "is_multi_target_pdb",
    "source_batches",
    "in_round1_expa",
    "in_round2_expa_v2",
    "inventory_inclusion_reasons",
    "round1_m2_status",
    "round2_m2_status",
    "m2_input_recoverable",
    "m2_raw_pdb_relpath",
    "m2_raw_pdb_sha256",
    "round1_m2_raw_pdb_relpath",
    "round1_m2_raw_pdb_sha256",
    "round1_m2_split_chain_count",
    "round1_m2_split_component_count",
    "round2_m2_raw_pdb_relpath",
    "round2_m2_raw_pdb_sha256",
    "round2_m2_split_chain_count",
    "round2_m2_split_component_count",
    "mmcif_cache_relpath",
    "mmcif_cache_sha256",
    "m4_input_recoverable",
    "m4_input_official_trace_recoverable",
    "m4_input_availability",
    "round1_m4_evidence_relpath",
    "round1_m4_evidence_sha256",
    "round2_m4_evidence_relpath",
    "round2_m4_evidence_sha256",
    "round2_m4_artifact_provenance",
    "experimental_method",
    "resolution_angstrom",
    "primary_file_sha256",
)

AUDIT_ONLY_HISTORICAL_FIELDS: tuple[str, ...] = (
    "audit_only_round1_m4_status",
    "audit_only_round1_m4_curation_mode",
    "audit_only_round1_m4_effective_decision",
    "audit_only_round1_m4_ligand_status",
    "audit_only_round1_strict_accept_holo",
    "audit_only_round1_redock_status",
    "audit_only_round1_top1_rmsd_a",
    "audit_only_round2_queue_status",
    "audit_only_round2_m4_status",
    "audit_only_round2_m4_source",
    "audit_only_round2_m4_curation_mode",
    "audit_only_round2_m4_effective_decision",
    "audit_only_round2_m4_ligand_status",
    "audit_only_round2_accepted_into_holo_library",
    "audit_only_round2_holo_rejection_reason",
    "audit_only_round2_stop_reason",
    "audit_only_round2_m5_status",
    "audit_only_round2_m6_status",
    "audit_only_round2_redock_status",
    "audit_only_round2_top1_rmsd_a",
    "audit_only_historical_failure_or_non_accept",
)

PDB_INVENTORY_64_FIELDS: tuple[str, ...] = (
    MODEL_READABLE_INVENTORY_FIELDS + AUDIT_ONLY_HISTORICAL_FIELDS
)


@dataclass(frozen=True)
class PdbInventoryRecord:
    """Single `(target_uniprot, pdb_id)` inventory row with segregated audit-only metadata."""

    target_id: str
    target_label: str
    target_uniprot: str
    pdb_id: str
    is_multi_target_pdb: bool
    source_batches: str
    in_round1_expa: bool
    in_round2_expa_v2: bool
    inventory_inclusion_reasons: str
    round1_m2_status: str
    round2_m2_status: str
    m2_input_recoverable: bool
    m2_raw_pdb_relpath: str
    m2_raw_pdb_sha256: str
    round1_m2_raw_pdb_relpath: str
    round1_m2_raw_pdb_sha256: str
    round1_m2_split_chain_count: int
    round1_m2_split_component_count: int
    round2_m2_raw_pdb_relpath: str
    round2_m2_raw_pdb_sha256: str
    round2_m2_split_chain_count: int
    round2_m2_split_component_count: int
    mmcif_cache_relpath: str
    mmcif_cache_sha256: str
    m4_input_recoverable: bool
    m4_input_official_trace_recoverable: bool
    m4_input_availability: str
    round1_m4_evidence_relpath: str
    round1_m4_evidence_sha256: str
    round2_m4_evidence_relpath: str
    round2_m4_evidence_sha256: str
    round2_m4_artifact_provenance: str
    experimental_method: str
    resolution_angstrom: str
    primary_file_sha256: str
    audit_only_round1_m4_status: str
    audit_only_round1_m4_curation_mode: str
    audit_only_round1_m4_effective_decision: str
    audit_only_round1_m4_ligand_status: str
    audit_only_round1_strict_accept_holo: str
    audit_only_round1_redock_status: str
    audit_only_round1_top1_rmsd_a: str
    audit_only_round2_queue_status: str
    audit_only_round2_m4_status: str
    audit_only_round2_m4_source: str
    audit_only_round2_m4_curation_mode: str
    audit_only_round2_m4_effective_decision: str
    audit_only_round2_m4_ligand_status: str
    audit_only_round2_accepted_into_holo_library: str
    audit_only_round2_holo_rejection_reason: str
    audit_only_round2_stop_reason: str
    audit_only_round2_m5_status: str
    audit_only_round2_m6_status: str
    audit_only_round2_redock_status: str
    audit_only_round2_top1_rmsd_a: str
    audit_only_historical_failure_or_non_accept: bool

    def to_schema_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_tsv_row(self) -> dict[str, Any]:
        raw = asdict(self)
        return {
            key: ("true" if val else "false") if isinstance(val, bool) else val
            for key, val in raw.items()
        }


@dataclass(frozen=True)
class PdbInventoryBuildResult:
    """In-memory result of traversing Round-1 & Round-2 64-target PDB assets."""

    records: tuple[PdbInventoryRecord, ...]
    summary: dict[str, Any]
    targets: tuple[SeedTarget, ...]


def _classify_m4_availability(
    *,
    r1_m4_ok: bool,
    r2_m4_official_ok: bool,
    r2_m4_disk_ok: bool,
    m2_ok: bool,
) -> str:
    if r1_m4_ok and r2_m4_official_ok:
        return "RECOVERABLE_BOTH_ROUNDS"
    if r1_m4_ok:
        return "RECOVERABLE_ROUND1_ONLY"
    if r2_m4_official_ok:
        return "RECOVERABLE_ROUND2_ONLY"
    if r2_m4_disk_ok:
        return "RECOVERABLE_DISK_ONLY"
    if m2_ok:
        return "MISSING_M4_ONLY"
    return "MISSING_M2_AND_M4"


def _has_historical_failure_or_non_accept(
    r1: Round1PairData | None,
    r2: Round2PairData | None,
) -> bool:
    if r1 is not None:
        if r1.m2_status == "FAILED":
            return True
        if r1.m4_attempted:
            dec = r1.m4_snapshot.hist_effective_decision.upper()
            if dec and dec != "ACCEPT":
                return True
            if r1.hist_strict_accept_holo == "false":
                return True
            if r1.m4_snapshot.hist_ligand_status == "NO_CONFIRMED_COCRYSTAL_LIGAND":
                return True
    if r2 is not None:
        if r2.m2_status == "FAILED":
            return True
        if r2.hist_queue_status in ("SKIPPED_AFTER_QUOTA_REACHED", "STALE_DISK_AFTER_QUOTA_SKIP"):
            return True
        if r2.hist_effective_decision and r2.hist_effective_decision.upper() != "ACCEPT":
            return True
        if r2.hist_accepted_into_holo == "false":
            return True
        if r2.hist_holo_rejection_reason:
            return True
        if r2.hist_m5_status and "FAIL" in r2.hist_m5_status.upper():
            return True
        if r2.hist_m6_status and r2.hist_m6_status.upper() in ("MISSING", "FAILED"):
            return True
    return False


def build_pdb_inventory_64(
    workspace_root: Path,
    *,
    expected_targets_sha256: str = FROZEN_TARGETS_64_SHA256,
) -> PdbInventoryBuildResult:
    """Build the full read-only Round-1 + Round-2 PDB inventory for the fixed 64 targets."""
    targets_path = historical_root(workspace_root, "ExpA_v2") / "inputs" / "targets_64.txt"
    verified_sha = verify_file_sha256(targets_path, expected_targets_sha256)
    targets_check = parse_targets_64(targets_path, expected_sha256=verified_sha)
    if not targets_check.is_valid:
        raise ContractError(
            "Invalid frozen targets_64.txt: " + "; ".join(targets_check.errors)
        )

    seed_targets = targets_check.targets
    uniprot_to_target = {t.uniprot_id: t for t in seed_targets}

    r1_col = collect_round1_expa_records(workspace_root, seed_targets)
    r2_col = collect_round2_expa_v2_records(workspace_root, seed_targets)

    all_keys = sorted(set(r1_col.pairs) | set(r2_col.pairs))
    pdb_to_uniprots: dict[str, set[str]] = defaultdict(set)
    for uniprot, pid in all_keys:
        pdb_to_uniprots[pid].add(uniprot)

    records: list[PdbInventoryRecord] = []
    mmcif_cache: dict[str, tuple[str, str]] = {}

    for uniprot, pid in all_keys:
        target = uniprot_to_target[uniprot]
        r1 = r1_col.pairs.get((uniprot, pid))
        r2 = r2_col.pairs.get((uniprot, pid))

        in_r1 = r1 is not None
        in_r2 = r2 is not None
        batches = [name for name, present in (("ExpA", in_r1), ("ExpA_v2", in_r2)) if present]
        inclusion_tags = sorted(
            (r1.inclusion_tags if r1 else set()) | (r2.inclusion_tags if r2 else set())
        )

        r1_m2 = r1.m2_snapshot if r1 else None
        r2_m2 = r2.m2_snapshot if r2 else None
        r1_m4 = r1.m4_snapshot if r1 else None
        r2_m4 = r2.m4_snapshot if r2 else None

        # Prefer official Round-2 M2 raw PDB when present, else Round-1, else Round-2 disk artifact
        if r2 is not None and r2_m2 is not None and r2_m2.recoverable and r2.m4_official_attempted:
            pref_m2_rel, pref_m2_sha = r2_m2.raw_pdb_relpath, r2_m2.raw_pdb_sha256
        elif r1_m2 is not None and r1_m2.recoverable:
            pref_m2_rel, pref_m2_sha = r1_m2.raw_pdb_relpath, r1_m2.raw_pdb_sha256
        elif r2_m2 is not None and r2_m2.recoverable:
            pref_m2_rel, pref_m2_sha = r2_m2.raw_pdb_relpath, r2_m2.raw_pdb_sha256
        else:
            pref_m2_rel, pref_m2_sha = "", ""

        if pid not in mmcif_cache:
            mmcif_cache[pid] = find_cached_mmcif(workspace_root, pid)
        cif_rel, cif_sha = mmcif_cache[pid]

        r1_m4_ok = bool(r1_m4 is not None and r1_m4.recoverable)
        r2_m4_disk_ok = bool(r2_m4 is not None and r2_m4.recoverable)
        r2_m4_official_ok = bool(r2 is not None and r2.m4_official_attempted and r2_m4_disk_ok)
        if r2_m4_official_ok:
            r2_m4_prov = "TRACE_INDEXED"
        elif r2_m4_disk_ok:
            r2_m4_prov = "DISK_ONLY"
        else:
            r2_m4_prov = "NONE"

        m2_ok = bool(pref_m2_sha)
        m4_ok = r1_m4_ok or r2_m4_disk_ok
        m4_official_ok = r1_m4_ok or r2_m4_official_ok

        method = (
            (r2.experimental_method if r2 and r2.experimental_method else "")
            or (r1.experimental_method if r1 and r1.experimental_method else "")
        )
        resolution = (
            (r2.resolution_angstrom if r2 and r2.resolution_angstrom else "")
            or (r1.resolution_angstrom if r1 and r1.resolution_angstrom else "")
        )

        primary_file_sha = pref_m2_sha or cif_sha

        records.append(
            PdbInventoryRecord(
                target_id=f"UP:{uniprot}",
                target_label=target.target_label,
                target_uniprot=uniprot,
                pdb_id=pid,
                is_multi_target_pdb=len(pdb_to_uniprots[pid]) > 1,
                source_batches=";".join(batches),
                in_round1_expa=in_r1,
                in_round2_expa_v2=in_r2,
                inventory_inclusion_reasons=";".join(inclusion_tags),
                round1_m2_status=r1.m2_status if r1 else "NOT_IN_BATCH",
                round2_m2_status=r2.m2_status if r2 else "NOT_IN_BATCH",
                m2_input_recoverable=m2_ok,
                m2_raw_pdb_relpath=pref_m2_rel,
                m2_raw_pdb_sha256=pref_m2_sha,
                round1_m2_raw_pdb_relpath=r1_m2.raw_pdb_relpath if r1_m2 else "",
                round1_m2_raw_pdb_sha256=r1_m2.raw_pdb_sha256 if r1_m2 else "",
                round1_m2_split_chain_count=r1_m2.split_chain_count if r1_m2 else 0,
                round1_m2_split_component_count=r1_m2.split_component_count if r1_m2 else 0,
                round2_m2_raw_pdb_relpath=r2_m2.raw_pdb_relpath if r2_m2 else "",
                round2_m2_raw_pdb_sha256=r2_m2.raw_pdb_sha256 if r2_m2 else "",
                round2_m2_split_chain_count=r2_m2.split_chain_count if r2_m2 else 0,
                round2_m2_split_component_count=r2_m2.split_component_count if r2_m2 else 0,
                mmcif_cache_relpath=cif_rel,
                mmcif_cache_sha256=cif_sha,
                m4_input_recoverable=m4_ok,
                m4_input_official_trace_recoverable=m4_official_ok,
                m4_input_availability=_classify_m4_availability(
                    r1_m4_ok=r1_m4_ok,
                    r2_m4_official_ok=r2_m4_official_ok,
                    r2_m4_disk_ok=r2_m4_disk_ok,
                    m2_ok=m2_ok,
                ),
                round1_m4_evidence_relpath=r1_m4.evidence_relpath if r1_m4 else "",
                round1_m4_evidence_sha256=r1_m4.evidence_sha256 if r1_m4 else "",
                round2_m4_evidence_relpath=r2_m4.evidence_relpath if r2_m4 else "",
                round2_m4_evidence_sha256=r2_m4.evidence_sha256 if r2_m4 else "",
                round2_m4_artifact_provenance=r2_m4_prov,
                experimental_method=method,
                resolution_angstrom=resolution,
                primary_file_sha256=primary_file_sha,
                audit_only_round1_m4_status=(
                    r1_m4.hist_m4_status
                    if (r1 and r1.m4_attempted and r1_m4 and r1_m4.hist_m4_status)
                    else ("ATTEMPTED" if (r1 and r1.m4_attempted) else "")
                ),
                audit_only_round1_m4_curation_mode=r1_m4.hist_curation_mode if r1_m4 else "",
                audit_only_round1_m4_effective_decision=(
                    r1_m4.hist_effective_decision if r1_m4 else ""
                ),
                audit_only_round1_m4_ligand_status=r1_m4.hist_ligand_status if r1_m4 else "",
                audit_only_round1_strict_accept_holo=r1.hist_strict_accept_holo if r1 else "",
                audit_only_round1_redock_status=r1.hist_redock_status if r1 else "",
                audit_only_round1_top1_rmsd_a=r1.hist_top1_rmsd_a if r1 else "",
                audit_only_round2_queue_status=r2.hist_queue_status if r2 else "NOT_IN_QUEUE",
                audit_only_round2_m4_status=r2.hist_m4_status if r2 else "",
                audit_only_round2_m4_source=r2.hist_m4_source if r2 else "",
                audit_only_round2_m4_curation_mode=r2.hist_m4_curation_mode if r2 else "",
                audit_only_round2_m4_effective_decision=(
                    r2.hist_effective_decision if r2 else ""
                ),
                audit_only_round2_m4_ligand_status=r2.hist_ligand_status if r2 else "",
                audit_only_round2_accepted_into_holo_library=(
                    r2.hist_accepted_into_holo if r2 else ""
                ),
                audit_only_round2_holo_rejection_reason=(
                    r2.hist_holo_rejection_reason if r2 else ""
                ),
                audit_only_round2_stop_reason=r2.hist_stop_reason if r2 else "",
                audit_only_round2_m5_status=r2.hist_m5_status if r2 else "",
                audit_only_round2_m6_status=r2.hist_m6_status if r2 else "",
                audit_only_round2_redock_status=r2.hist_redock_status if r2 else "",
                audit_only_round2_top1_rmsd_a=r2.hist_top1_rmsd_a if r2 else "",
                audit_only_historical_failure_or_non_accept=_has_historical_failure_or_non_accept(
                    r1, r2
                ),
            )
        )

    summary = _build_reconciliation_summary(
        seed_targets=seed_targets,
        targets_sha256=verified_sha,
        records=records,
        r1_col=r1_col,
        r2_col=r2_col,
        pdb_to_uniprots=pdb_to_uniprots,
    )
    return PdbInventoryBuildResult(
        records=tuple(records),
        summary=summary,
        targets=seed_targets,
    )


def _build_reconciliation_summary(
    *,
    seed_targets: tuple[SeedTarget, ...],
    targets_sha256: str,
    records: list[PdbInventoryRecord],
    r1_col: Any,
    r2_col: Any,
    pdb_to_uniprots: dict[str, set[str]],
) -> dict[str, Any]:
    r1_pair_keys = {(r.target_uniprot, r.pdb_id) for r in records if r.in_round1_expa}
    r2_pair_keys = {(r.target_uniprot, r.pdb_id) for r in records if r.in_round2_expa_v2}
    overlap_pair_keys = r1_pair_keys & r2_pair_keys

    r1_pdbs = {r.pdb_id for r in records if r.in_round1_expa}
    r2_pdbs = {r.pdb_id for r in records if r.in_round2_expa_v2}
    all_pdbs = r1_pdbs | r2_pdbs
    overlap_pdbs = r1_pdbs & r2_pdbs

    multi_target_pdbs = sorted(pid for pid, ups in pdb_to_uniprots.items() if len(ups) > 1)

    records_by_uniprot: dict[str, list[PdbInventoryRecord]] = defaultdict(list)
    for rec in records:
        records_by_uniprot[rec.target_uniprot].append(rec)

    per_target_summary: list[dict[str, Any]] = []
    zero_touched: list[dict[str, str]] = []
    zero_m4_any: list[dict[str, str]] = []
    zero_m4_r1: list[dict[str, str]] = []
    zero_m4_r2: list[dict[str, str]] = []

    for target in seed_targets:
        t_recs = records_by_uniprot.get(target.uniprot_id, [])
        t_id = f"UP:{target.uniprot_id}"
        r1_m2_ok = sum(1 for r in t_recs if r.round1_m2_status == "COMPLETED")
        r1_m2_fail = sum(1 for r in t_recs if r.round1_m2_status == "FAILED")
        r1_m4_rec = sum(1 for r in t_recs if bool(r.round1_m4_evidence_sha256))
        r2_trace_cnt = sum(
            1
            for r in t_recs
            if r.audit_only_round2_queue_status != "NOT_IN_QUEUE"
        )
        r2_quota_skip = sum(
            1
            for r in t_recs
            if r.audit_only_round2_queue_status
            in ("SKIPPED_AFTER_QUOTA_REACHED", "STALE_DISK_AFTER_QUOTA_SKIP")
        )
        r2_m2_ok = sum(1 for r in t_recs if bool(r.round2_m2_raw_pdb_sha256))
        r2_m4_off = sum(
            1 for r in t_recs if r.round2_m4_artifact_provenance == "TRACE_INDEXED"
        )
        r2_m4_disk = sum(1 for r in t_recs if bool(r.round2_m4_evidence_sha256))
        comb_m2_ok = sum(1 for r in t_recs if r.m2_input_recoverable)
        comb_m4_off = sum(1 for r in t_recs if r.m4_input_official_trace_recoverable)
        comb_m4_disk = sum(1 for r in t_recs if r.m4_input_recoverable)

        per_target_summary.append(
            {
                "target_id": t_id,
                "target_label": target.target_label,
                "target_uniprot": target.uniprot_id,
                "touched_pdb_count": len(t_recs),
                "round1_m2_ok_count": r1_m2_ok,
                "round1_m2_failed_count": r1_m2_fail,
                "round1_m4_recoverable_count": r1_m4_rec,
                "round2_trace_count": r2_trace_cnt,
                "round2_quota_skipped_count": r2_quota_skip,
                "round2_m2_recoverable_count": r2_m2_ok,
                "round2_m4_recoverable_official_count": r2_m4_off,
                "round2_m4_recoverable_disk_count": r2_m4_disk,
                "combined_m2_recoverable_count": comb_m2_ok,
                "combined_m4_recoverable_official_count": comb_m4_off,
                "combined_m4_recoverable_disk_count": comb_m4_disk,
                "has_recoverable_m4_input": comb_m4_disk > 0,
            }
        )

        ref = {
            "target_id": t_id,
            "target_label": target.target_label,
            "target_uniprot": target.uniprot_id,
        }
        if len(t_recs) == 0:
            zero_touched.append(ref)
        if comb_m4_disk == 0:
            zero_m4_any.append(
                {
                    **ref,
                    "reason": (
                        "NO_TOUCHED_PDB"
                        if len(t_recs) == 0
                        else "NO_RECOVERABLE_M4_EVIDENCE_PACKAGE"
                    ),
                }
            )
        if r1_m4_rec == 0:
            zero_m4_r1.append(ref)
        if r2_m4_disk == 0:
            zero_m4_r2.append(ref)

    pair_inclusion_exclusion_ok = (
        len(r1_pair_keys) + len(r2_pair_keys) - len(overlap_pair_keys) == len(records)
    )
    pdb_inclusion_exclusion_ok = len(r1_pdbs) + len(r2_pdbs) - len(overlap_pdbs) == len(all_pdbs)

    return {
        "schema_version": "1.0",
        "script_version": SCRIPT_VERSION,
        "fixed_target_denominator": len(seed_targets),
        "targets_64_sha256": targets_sha256,
        "p64_unique_pdb_count": len(all_pdbs),
        "c64_target_pdb_pair_count": len(records),
        "multi_target_pdb_ids": multi_target_pdbs,
        "multi_target_extra_pair_count": len(records) - len(all_pdbs),
        "batch_reconciliation": {
            "round1_expa": {
                "touched_pair_count": len(r1_pair_keys),
                "unique_pdb_count": len(r1_pdbs),
                "m2_requested_count": r1_col.m2_requested_count,
                "m2_completed_count": r1_col.m2_completed_count,
                "m2_failed_count": r1_col.m2_failed_count,
                "m4_attempted_count": r1_col.m4_attempted_count,
                "metadata_m3_candidates_count": r1_col.metadata_candidates_count,
                "metadata_m3_skipped_count": r1_col.metadata_skipped_count,
                "metadata_m3_skipped_reasons": r1_col.metadata_skipped_reasons,
            },
            "round2_expa_v2": {
                "touched_pair_count": len(r2_pair_keys),
                "unique_pdb_count": len(r2_pdbs),
                "trace_total_count": r2_col.trace_total_count,
                "trace_attempted_count": r2_col.trace_attempted_count,
                "trace_quota_skipped_count": r2_col.trace_quota_skipped_count,
                "on_disk_m4_count": r2_col.on_disk_m4_count,
                "stale_disk_artifacts": list(r2_col.stale_disk_artifacts),
                "metadata_pool_total": r2_col.metadata_pool_total,
                "metadata_pool_eligible": r2_col.metadata_pool_eligible,
                "metadata_pool_excluded": r2_col.metadata_pool_excluded,
                "metadata_pool_top10": r2_col.metadata_pool_top10,
                "metadata_pool_holo_queue": r2_col.metadata_pool_holo_queue,
            },
            "cross_round_overlap_pair_count": len(overlap_pair_keys),
            "cross_round_overlap_unique_pdb_count": len(overlap_pdbs),
            "pair_inclusion_exclusion_verified": pair_inclusion_exclusion_ok,
            "pdb_inclusion_exclusion_verified": pdb_inclusion_exclusion_ok,
        },
        "recoverability_counts": {
            "m2_raw_pdb_recoverable_pairs": sum(1 for r in records if r.m2_input_recoverable),
            "m2_raw_pdb_recoverable_unique_pdbs": len(
                {r.pdb_id for r in records if r.m2_input_recoverable}
            ),
            "m2_missing_raw_pdb_pairs": sum(1 for r in records if not r.m2_input_recoverable),
            "mmcif_cache_available_pairs": sum(1 for r in records if bool(r.mmcif_cache_sha256)),
            "m4_recoverable_official_trace_pairs": sum(
                1 for r in records if r.m4_input_official_trace_recoverable
            ),
            "m4_recoverable_official_trace_unique_pdbs": len(
                {r.pdb_id for r in records if r.m4_input_official_trace_recoverable}
            ),
            "m4_recoverable_including_stale_disk_pairs": sum(
                1 for r in records if r.m4_input_recoverable
            ),
            "m4_recoverable_including_stale_disk_unique_pdbs": len(
                {r.pdb_id for r in records if r.m4_input_recoverable}
            ),
            "historical_failure_or_non_accept_pairs": sum(
                1 for r in records if r.audit_only_historical_failure_or_non_accept
            ),
        },
        "target_denominator_accounting": {
            "fixed_target_denominator": len(seed_targets),
            "targets_with_any_touched_pdb": len(seed_targets) - len(zero_touched),
            "targets_with_zero_touched_pdb": zero_touched,
            "targets_with_recoverable_m4_input_any_round": len(seed_targets) - len(zero_m4_any),
            "targets_with_zero_recoverable_m4_input_any_round": zero_m4_any,
            "targets_with_zero_recoverable_m4_input_round1": zero_m4_r1,
            "targets_with_zero_recoverable_m4_input_round2": zero_m4_r2,
            "targets_with_zero_m4_accepted_holo_round2": list(
                r2_col.zero_holo_targets_from_status_csv
            ),
            "per_target_summary": per_target_summary,
        },
        "historical_non_substitution_check": {
            "forbidden_substituted_model_counts": {
                "historical_manual_models": 109,
                "expa_v1_m4_models": 176,
                "expa_v2_strict_accept_models": 113,
            },
            "p64_unique_pdb_count": len(all_pdbs),
            "c64_target_pdb_pair_count": len(records),
            "p64_distinct_from_109_176_113": len(all_pdbs) not in (109, 176, 113),
            "c64_distinct_from_109_176_113": len(records) not in (109, 176, 113),
            "scope_note": (
                "|P64| counts deduplicated opaque PDB IDs touched across Round-1 and Round-2 "
                "for the fixed 64 targets and MUST NOT be substituted with historical model/redocking "
                "counts (109 manual, 176 ExpA v1, or 113 ExpA v2 Strict ACCEPT)."
            ),
        },
        "column_segregation": {
            "audit_only_prefix": AUDIT_ONLY_PREFIX,
            "model_readable_columns": list(MODEL_READABLE_INVENTORY_FIELDS),
            "audit_only_columns": list(AUDIT_ONLY_HISTORICAL_FIELDS),
            "disjoint_verified": set(MODEL_READABLE_INVENTORY_FIELDS).isdisjoint(
                set(AUDIT_ONLY_HISTORICAL_FIELDS)
            ),
        },
    }


def assert_no_audit_only_columns(columns: Iterable[str]) -> None:
    """Raise `ContractError` if any historical audit-only column appears in a model-readable view."""
    audit_set = set(AUDIT_ONLY_HISTORICAL_FIELDS)
    leaked = sorted(
        col for col in columns if col.startswith(AUDIT_ONLY_PREFIX) or col in audit_set
    )
    if leaked:
        raise ContractError(
            f"Historical audit-only columns leaked into model-readable view: {leaked}"
        )


def extract_model_readable_view(
    rows: Sequence[PdbInventoryRecord | Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Project inventory rows strictly onto non-leaking model-readable columns."""
    projected: list[dict[str, Any]] = []
    for item in rows:
        source = item.to_schema_dict() if isinstance(item, PdbInventoryRecord) else dict(item)
        view_row = {col: source[col] for col in MODEL_READABLE_INVENTORY_FIELDS}
        assert_no_audit_only_columns(view_row.keys())
        projected.append(view_row)
    return projected


def validate_pdb_inventory_rows(rows: Sequence[Mapping[str, Any]]) -> None:
    """Validate serialized inventory rows against Draft 2020-12 schema via `common.hashing`."""
    validate_json_schema(
        list(rows),
        _ROWS_SCHEMA_PATH,
        error_cls=ContractError,
        label="pdb_inventory_64 rows schema validation",
    )


def validate_pdb_inventory_summary(summary: Mapping[str, Any]) -> None:
    """Validate reconciliation summary JSON against Draft 2020-12 schema via `common.hashing`."""
    validate_json_schema(
        dict(summary),
        _SUMMARY_SCHEMA_PATH,
        error_cls=ContractError,
        label="pdb_inventory_64 summary schema validation",
    )


@dataclass(frozen=True)
class B2InventoryOutputs:
    """Persisted artifact paths and deterministic digests emitted by Ticket 02 (B2)."""

    tsv_path: Path
    summary_path: Path
    tsv_sha256: str
    summary_sha256: str
    p64_unique_pdb_count: int
    c64_target_pdb_pair_count: int
    fixed_target_denominator: int


def run_b2_pdb_inventory(
    *,
    workspace_root: Path,
    output_dir: Path,
    repo_root: Path,
    expected_targets_sha256: str = FROZEN_TARGETS_64_SHA256,
    execution_command: str = "python -m history_audit.pdb_inventory",
) -> B2InventoryOutputs:
    """Build, schema-validate, and atomically write `pdb_inventory_64.tsv` and summary JSON."""
    safe_out = ensure_safe_output_dir(
        output_dir,
        repo_root=repo_root,
        readonly_roots=default_readonly_historical_roots(workspace_root),
        exact_forbidden_dirs=default_exact_forbidden_output_dirs(workspace_root),
    )

    built = build_pdb_inventory_64(
        workspace_root,
        expected_targets_sha256=expected_targets_sha256,
    )
    schema_rows = [rec.to_schema_dict() for rec in built.records]
    validate_pdb_inventory_rows(schema_rows)

    tsv_path = safe_out / "pdb_inventory_64.tsv"
    summary_path = safe_out / "pdb_inventory_64_summary.json"

    tsv_rows = [rec.to_tsv_row() for rec in built.records]
    atomic_write_tsv(tsv_path, PDB_INVENTORY_64_FIELDS, tsv_rows)
    tsv_sha = sha256_file(tsv_path)

    summary = dict(built.summary)
    summary["inventory_tsv_sha256"] = tsv_sha
    summary["execution_command"] = execution_command
    summary["generated_at_utc"] = datetime.now(UTC).isoformat()
    canonical_stripped = {
        k: v
        for k, v in summary.items()
        if k not in ("summary_sha256", "generated_at_utc", "execution_command")
    }
    summary["summary_sha256"] = sha256_bytes(canonical_json_bytes(canonical_stripped))
    validate_pdb_inventory_summary(summary)

    atomic_write_json(summary_path, summary)

    return B2InventoryOutputs(
        tsv_path=tsv_path,
        summary_path=summary_path,
        tsv_sha256=tsv_sha,
        summary_sha256=summary["summary_sha256"],
        p64_unique_pdb_count=int(summary["p64_unique_pdb_count"]),
        c64_target_pdb_pair_count=int(summary["c64_target_pdb_pair_count"]),
        fixed_target_denominator=int(summary["fixed_target_denominator"]),
    )


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="B2 read-only 64-target Round-1 & Round-2 full PDB inventory builder."
    )
    default_repo = Path(__file__).resolve().parents[2]
    default_workspace = default_repo.parent
    parser.add_argument("--workspace-root", type=Path, default=default_workspace)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=default_workspace / "Thesis_Runtime" / "m4_benchmark",
    )
    parser.add_argument("--repo-root", type=Path, default=default_repo)
    parser.add_argument(
        "--expected-targets-sha256",
        type=str,
        default=FROZEN_TARGETS_64_SHA256,
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_cli_parser().parse_args(argv)
    cmd = "python -m history_audit.pdb_inventory"
    if argv:
        cmd = f"{cmd} {' '.join(argv)}"
    outputs = run_b2_pdb_inventory(
        workspace_root=args.workspace_root,
        output_dir=args.output_dir,
        repo_root=args.repo_root,
        expected_targets_sha256=args.expected_targets_sha256,
        execution_command=cmd,
    )
    print(
        json.dumps(
            {
                "tsv_path": str(outputs.tsv_path),
                "summary_path": str(outputs.summary_path),
                "tsv_sha256": outputs.tsv_sha256,
                "summary_sha256": outputs.summary_sha256,
                "p64_unique_pdb_count": outputs.p64_unique_pdb_count,
                "c64_target_pdb_pair_count": outputs.c64_target_pdb_pair_count,
                "fixed_target_denominator": outputs.fixed_target_denominator,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "AUDIT_ONLY_HISTORICAL_FIELDS",
    "AUDIT_ONLY_PREFIX",
    "MODEL_READABLE_INVENTORY_FIELDS",
    "PDB_INVENTORY_64_FIELDS",
    "SCRIPT_VERSION",
    "B2InventoryOutputs",
    "PdbInventoryBuildResult",
    "PdbInventoryRecord",
    "ReadOnlyViolationError",
    "assert_no_audit_only_columns",
    "build_pdb_inventory_64",
    "extract_model_readable_view",
    "main",
    "run_b2_pdb_inventory",
    "validate_pdb_inventory_rows",
    "validate_pdb_inventory_summary",
]
