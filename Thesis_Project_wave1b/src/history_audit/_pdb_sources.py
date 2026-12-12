"""Read-only Round-1 (`ExpA`) and Round-2 (`ExpA_v2`) PDB/M2/M4 artifact collectors for B2."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from common.hashing import sha256_file
from history_audit._historical_paths import historical_root
from history_audit._historical_paths import workspace_relative_path as _relpath_posix
from history_audit.asset_reconciliation import SeedTarget


def normalize_opaque_pdb_id(raw: Any) -> str:
    """Validate and trim an opaque PDB identifier without imposing a 4-char regex."""
    text = str(raw).strip() if raw is not None else ""
    if not text:
        raise ValueError("PDB identifier must be a non-empty opaque string")
    if any(ch in text for ch in ("/", "\\", "\t", "\n", "\r", "\x00")) or text in (".", ".."):
        raise ValueError(f"Invalid path or control character in PDB identifier: {raw!r}")
    return text


def _find_case_tolerant_file(directory: Path, filename: str) -> Path | None:
    exact = directory / filename
    if exact.is_file():
        return exact
    stem, suffix = Path(filename).stem, Path(filename).suffix
    for variant in (f"{stem.upper()}{suffix}", f"{stem.lower()}{suffix}"):
        candidate = directory / variant
        if candidate.is_file():
            return candidate
    return None


def _read_json_object(path: Path) -> dict[str, Any] | None:
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


@dataclass(frozen=True)
class M2ArtifactSnapshot:
    """Verified on-disk M2 raw PDB and split file state for one (target, pdb_id)."""

    raw_pdb_relpath: str = ""
    raw_pdb_sha256: str = ""
    split_chain_count: int = 0
    split_component_count: int = 0

    @property
    def recoverable(self) -> bool:
        return bool(self.raw_pdb_relpath and self.raw_pdb_sha256)


@dataclass(frozen=True)
class M4EvidenceSnapshot:
    """Verified on-disk M4 zero-coordinate evidence package and optional historical decision."""

    evidence_relpath: str = ""
    evidence_sha256: str = ""
    hist_m4_status: str = ""
    hist_curation_mode: str = ""
    hist_effective_decision: str = ""
    hist_ligand_status: str = ""

    @property
    def recoverable(self) -> bool:
        return bool(self.evidence_relpath and self.evidence_sha256)


@dataclass
class Round1PairData:
    """Aggregated read-only facts for one `(target_uniprot, pdb_id)` in Round-1 (`ExpA`)."""

    inclusion_tags: set[str] = field(default_factory=set)
    m2_status: str = "NOT_IN_BATCH"
    m2_snapshot: M2ArtifactSnapshot = field(default_factory=M2ArtifactSnapshot)
    m4_attempted: bool = False
    m4_snapshot: M4EvidenceSnapshot = field(default_factory=M4EvidenceSnapshot)
    experimental_method: str = ""
    resolution_angstrom: str = ""
    hist_strict_accept_holo: str = ""
    hist_redock_status: str = ""
    hist_top1_rmsd_a: str = ""


@dataclass
class Round2PairData:
    """Aggregated read-only facts for one `(target_uniprot, pdb_id)` in Round-2 (`ExpA_v2`)."""

    inclusion_tags: set[str] = field(default_factory=set)
    in_trace: bool = False
    m2_status: str = "NOT_IN_BATCH"
    m2_snapshot: M2ArtifactSnapshot = field(default_factory=M2ArtifactSnapshot)
    m4_official_attempted: bool = False
    m4_on_disk: bool = False
    m4_snapshot: M4EvidenceSnapshot = field(default_factory=M4EvidenceSnapshot)
    experimental_method: str = ""
    resolution_angstrom: str = ""
    hist_queue_status: str = "NOT_IN_QUEUE"
    hist_m4_status: str = ""
    hist_m4_source: str = ""
    hist_m4_curation_mode: str = ""
    hist_effective_decision: str = ""
    hist_ligand_status: str = ""
    hist_accepted_into_holo: str = ""
    hist_holo_rejection_reason: str = ""
    hist_stop_reason: str = ""
    hist_m5_status: str = ""
    hist_m6_status: str = ""
    hist_redock_status: str = ""
    hist_top1_rmsd_a: str = ""


@dataclass(frozen=True)
class Round1Collection:
    """All Round-1 (`ExpA`) touched pairs and M3 metadata funnel counters."""

    pairs: dict[tuple[str, str], Round1PairData]
    metadata_candidates_count: int
    metadata_skipped_count: int
    metadata_skipped_reasons: dict[str, int]
    m2_requested_count: int
    m2_completed_count: int
    m2_failed_count: int
    m4_attempted_count: int
    metadata_by_pair: dict[tuple[str, str], tuple[str, str]]


@dataclass(frozen=True)
class Round2Collection:
    """All Round-2 (`ExpA_v2`) touched pairs and M3 metadata funnel counters."""

    pairs: dict[tuple[str, str], Round2PairData]
    metadata_pool_total: int
    metadata_pool_eligible: int
    metadata_pool_excluded: int
    metadata_pool_top10: int
    metadata_pool_holo_queue: int
    trace_total_count: int
    trace_attempted_count: int
    trace_quota_skipped_count: int
    on_disk_m4_count: int
    stale_disk_artifacts: tuple[dict[str, str], ...]
    metadata_by_pair: dict[tuple[str, str], tuple[str, str]]
    zero_holo_targets_from_status_csv: tuple[str, ...]


def inspect_m2_dir(pdb_dir: Path, pdb_id: str, workspace_root: Path) -> M2ArtifactSnapshot:
    """Inspect an on-disk M2 structure directory and hash its raw PDB file."""
    if not pdb_dir.is_dir():
        return M2ArtifactSnapshot()

    raw_pdb = _find_case_tolerant_file(pdb_dir, f"{pdb_id}.pdb")
    raw_rel = ""
    raw_sha = ""
    raw_name_lower = ""
    if raw_pdb is not None and raw_pdb.stat().st_size > 0:
        raw_rel = _relpath_posix(raw_pdb, workspace_root)
        raw_sha = sha256_file(raw_pdb)
        raw_name_lower = raw_pdb.name.lower()

    chain_count = 0
    component_count = 0
    for child in sorted(pdb_dir.iterdir()):
        if not child.is_file() or child.suffix.lower() != ".pdb" or child.stat().st_size == 0:
            continue
        if child.name.lower() == raw_name_lower:
            continue
        if child.name.endswith("_AminoAcids.pdb"):
            chain_count += 1
        else:
            component_count += 1

    return M2ArtifactSnapshot(
        raw_pdb_relpath=raw_rel,
        raw_pdb_sha256=raw_sha,
        split_chain_count=chain_count,
        split_component_count=component_count,
    )


def inspect_m4_structure_dir(struct_dir: Path, workspace_root: Path) -> M4EvidenceSnapshot:
    """Inspect an on-disk M4 structure directory for evidence package and historical decision."""
    decisions_dir = struct_dir / "decisions"
    if not decisions_dir.is_dir():
        return M4EvidenceSnapshot()

    ev_path = decisions_dir / "evidence_package.json"
    ev_rel = ""
    ev_sha = ""
    if _read_json_object(ev_path) is not None:
        ev_rel = _relpath_posix(ev_path, workspace_root)
        ev_sha = sha256_file(ev_path)

    dec_obj = _read_json_object(decisions_dir / "structure_decision.json") or {}
    return M4EvidenceSnapshot(
        evidence_relpath=ev_rel,
        evidence_sha256=ev_sha,
        hist_m4_status=str(dec_obj.get("status") or "").strip(),
        hist_curation_mode=str(dec_obj.get("curation_mode") or "").strip(),
        hist_effective_decision=str(dec_obj.get("effective_decision_status") or "").strip(),
        hist_ligand_status=str(dec_obj.get("ligand_status") or "").strip(),
    )


def find_cached_mmcif(workspace_root: Path, pdb_id: str) -> tuple[str, str]:
    """Locate a cached mmCIF file under Round-2 or Round-1 non-secret API cache roots."""
    cache_dirs = (
        historical_root(workspace_root, "ExpA_v2") / "runtime_data" / "shared_api_cache" / "mmcif",
        historical_root(workspace_root, "CKB_RuntimeData") / "shared_api_cache" / "mmcif",
    )
    for cache_dir in cache_dirs:
        if not cache_dir.is_dir():
            continue
        cif_path = _find_case_tolerant_file(cache_dir, f"{pdb_id}.cif")
        if cif_path is not None and cif_path.stat().st_size > 0:
            return _relpath_posix(cif_path, workspace_root), sha256_file(cif_path)
    return "", ""


def _resolve_seed_uniprot(
    label: str,
    raw_uniprot: str,
    label_to_uniprot: Mapping[str, str],
) -> str | None:
    expected = label_to_uniprot.get(label)
    if expected is None:
        return None
    cleaned = raw_uniprot.strip().upper()
    if cleaned and cleaned != expected:
        raise ValueError(
            f"UniProt mismatch for target {label!r}: seed={expected!r}, artifact={cleaned!r}"
        )
    return expected


def collect_round1_expa_records(
    workspace_root: Path,
    seed_targets: Sequence[SeedTarget],
) -> Round1Collection:
    """Traverse Round-1 (`ExpA`) M2/M3/M4 workspaces and historical audit tables read-only."""
    label_to_uniprot = {t.target_label: t.uniprot_id for t in seed_targets}
    expa_root = historical_root(workspace_root, "ExpA")
    pw_root = expa_root / "pipeline_workspace"

    pairs: dict[tuple[str, str], Round1PairData] = {}
    metadata_by_pair: dict[tuple[str, str], tuple[str, str]] = {}
    metadata_candidates_count = 0
    metadata_skipped_count = 0
    metadata_skipped_reasons: dict[str, int] = {}
    m2_requested_pairs: set[tuple[str, str]] = set()
    m2_completed_pairs: set[tuple[str, str]] = set()
    m2_failed_pairs: set[tuple[str, str]] = set()
    m4_attempted_pairs: set[tuple[str, str]] = set()

    for target in seed_targets:
        lbl = target.target_label
        uniprot = target.uniprot_id

        # 1. M3 discovery metadata (not all skipped enter M2; candidates feed metadata enrichment)
        m3_pool = _read_json_object(pw_root / "M3" / lbl / "candidate_pool.json")
        if m3_pool is not None:
            for cand in m3_pool.get("candidates", ()):
                if isinstance(cand, Mapping) and cand.get("pdb_id"):
                    pid = normalize_opaque_pdb_id(cand["pdb_id"])
                    metadata_candidates_count += 1
                    method = str(cand.get("experimental_method") or "").strip()
                    res = (
                        ""
                        if cand.get("resolution_angstrom") is None
                        else str(cand.get("resolution_angstrom")).strip()
                    )
                    metadata_by_pair[(uniprot, pid)] = (method, res)
            for skipped in m3_pool.get("skipped", ()):
                if isinstance(skipped, Mapping):
                    metadata_skipped_count += 1
                    raw_reason = str(skipped.get("reason") or "UNKNOWN").strip()
                    bucket = raw_reason.split(":", 1)[0] if ":" in raw_reason else raw_reason
                    metadata_skipped_reasons[bucket] = metadata_skipped_reasons.get(bucket, 0) + 1

        # 2. M2 manifest + on-disk downloaded_raw dirs
        m2_dir = pw_root / "M2" / lbl
        m2_manifest = _read_json_object(m2_dir / "m2_manifest.json")
        raw_target_dir = m2_dir / "downloaded_raw" / lbl
        m2_pdbs_here: set[str] = set()
        failed_here: set[str] = set()
        completed_here: set[str] = set()

        if m2_manifest is not None:
            for raw_pid in m2_manifest.get("requested_identifiers", ()):
                pid = normalize_opaque_pdb_id(raw_pid)
                m2_pdbs_here.add(pid)
                m2_requested_pairs.add((uniprot, pid))
            for raw_pid in m2_manifest.get("completed_pdb_ids", ()):
                pid = normalize_opaque_pdb_id(raw_pid)
                m2_pdbs_here.add(pid)
                completed_here.add(pid)
            for raw_pid in m2_manifest.get("failed_pdb_ids", ()):
                pid = normalize_opaque_pdb_id(raw_pid)
                m2_pdbs_here.add(pid)
                failed_here.add(pid)
            for st in m2_manifest.get("structures", ()):
                if isinstance(st, Mapping) and st.get("pdb_id"):
                    pid = normalize_opaque_pdb_id(st["pdb_id"])
                    m2_pdbs_here.add(pid)
                    st_status = str(st.get("status") or "").strip().upper()
                    if st_status == "FAILED":
                        failed_here.add(pid)
                    elif st_status == "COMPLETED":
                        completed_here.add(pid)

        if raw_target_dir.is_dir():
            for child in sorted(raw_target_dir.iterdir()):
                if child.is_dir():
                    m2_pdbs_here.add(normalize_opaque_pdb_id(child.name))

        for pid in sorted(m2_pdbs_here):
            key = (uniprot, pid)
            rec = pairs.setdefault(key, Round1PairData())
            if key in m2_requested_pairs:
                rec.inclusion_tags.add("R1_M2_INDEXED")
            else:
                rec.inclusion_tags.add("R1_M2_ON_DISK")
            snap = inspect_m2_dir(raw_target_dir / pid, pid, workspace_root)
            rec.m2_snapshot = snap
            if pid in failed_here and not snap.recoverable:
                rec.m2_status = "FAILED"
                m2_failed_pairs.add(key)
            elif snap.recoverable:
                rec.m2_status = "COMPLETED"
                m2_completed_pairs.add(key)
            elif pid in completed_here:
                rec.m2_status = "FAILED"
                m2_failed_pairs.add(key)
            else:
                rec.m2_status = "FAILED"
                m2_failed_pairs.add(key)

        # 3. M4 manifest + on-disk structures
        m4_dir = pw_root / "M4" / lbl
        m4_manifest = _read_json_object(m4_dir / "m4_manifest.json")
        m4_structs_dir = m4_dir / "structures"
        m4_pdbs_here: set[str] = set()
        if m4_manifest is not None:
            for st in m4_manifest.get("structures", ()):
                if isinstance(st, Mapping) and st.get("pdb_id"):
                    m4_pdbs_here.add(normalize_opaque_pdb_id(st["pdb_id"]))
        if m4_structs_dir.is_dir():
            for child in sorted(m4_structs_dir.iterdir()):
                if child.is_dir():
                    m4_pdbs_here.add(normalize_opaque_pdb_id(child.name))

        for pid in sorted(m4_pdbs_here):
            key = (uniprot, pid)
            rec = pairs.setdefault(key, Round1PairData())
            rec.inclusion_tags.add("R1_M4_INDEXED")
            rec.m4_attempted = True
            m4_attempted_pairs.add(key)
            rec.m4_snapshot = inspect_m4_structure_dir(m4_structs_dir / pid, workspace_root)

    # 4. Audit-only Round-1 strict holo & redocking metadata (strictly isolated into audit_only cols)
    for row in _read_csv_rows(historical_root(workspace_root, "ExpA_v2") / "audit" / "v1_strict_holo_baseline.csv"):
        lbl = (row.get("target_label") or "").strip()
        up = _resolve_seed_uniprot(lbl, row.get("uniprot_id") or "", label_to_uniprot)
        raw_pid = (row.get("pdb_id") or "").strip()
        if up is None or not raw_pid:
            continue
        key = (up, normalize_opaque_pdb_id(raw_pid))
        if key in pairs:
            rec = pairs[key]
            strict_raw = (row.get("strict_accept_holo") or "").strip().lower()
            if strict_raw in ("true", "false"):
                rec.hist_strict_accept_holo = strict_raw
            if not rec.hist_redock_status and (row.get("redock_status") or "").strip():
                rec.hist_redock_status = (row.get("redock_status") or "").strip()
            if not rec.hist_top1_rmsd_a and (row.get("top1_rmsd_a") or "").strip():
                rec.hist_top1_rmsd_a = (row.get("top1_rmsd_a") or "").strip()

    for row in _read_csv_rows(expa_root / "analysis" / "auto_detailed_results.csv"):
        protein_id = (row.get("protein_id") or "").strip()
        lbl = protein_id.removesuffix("_HUMAN")
        up = _resolve_seed_uniprot(lbl, row.get("uniprot_id") or "", label_to_uniprot)
        raw_pid = (row.get("pdb_id") or "").strip()
        if up is None or not raw_pid:
            continue
        key = (up, normalize_opaque_pdb_id(raw_pid))
        if key in pairs:
            rec = pairs[key]
            status_val = (row.get("status") or "").strip()
            if status_val:
                rec.hist_redock_status = status_val
            elif not rec.hist_redock_status and (row.get("eligibility_status") or "").strip():
                rec.hist_redock_status = "NOT_ATTEMPTED"
            rmsd_val = (row.get("top1_rmsd_a") or "").strip()
            if rmsd_val and rmsd_val.lower() != "nan":
                rec.hist_top1_rmsd_a = rmsd_val

    # Fill pre-decision metadata on R1 pairs
    for key, rec in pairs.items():
        if key in metadata_by_pair:
            rec.experimental_method, rec.resolution_angstrom = metadata_by_pair[key]

    return Round1Collection(
        pairs=pairs,
        metadata_candidates_count=metadata_candidates_count,
        metadata_skipped_count=metadata_skipped_count,
        metadata_skipped_reasons=dict(sorted(metadata_skipped_reasons.items())),
        m2_requested_count=len(m2_requested_pairs),
        m2_completed_count=len(m2_completed_pairs),
        m2_failed_count=len(m2_failed_pairs),
        m4_attempted_count=len(m4_attempted_pairs),
        metadata_by_pair=metadata_by_pair,
    )


def collect_round2_expa_v2_records(
    workspace_root: Path,
    seed_targets: Sequence[SeedTarget],
) -> Round2Collection:
    """Traverse Round-2 (`ExpA_v2`) candidate trace, failures, M2/M4 workspaces, and audit tables."""
    label_to_uniprot = {t.target_label: t.uniprot_id for t in seed_targets}
    uniprot_to_label = {t.uniprot_id: t.target_label for t in seed_targets}
    v2_root = historical_root(workspace_root, "ExpA_v2")
    pw_root = v2_root / "pipeline_workspace"

    pairs: dict[tuple[str, str], Round2PairData] = {}
    metadata_by_pair: dict[tuple[str, str], tuple[str, str]] = {}

    # 1. Metadata discovery pool (candidate_pool.csv) for funnel reconciliation & pre-decision metadata
    pool_total = 0
    pool_eligible = 0
    pool_excluded = 0
    pool_top10 = 0
    pool_holo = 0
    for row in _read_csv_rows(v2_root / "audit" / "candidate_pool.csv"):
        lbl = (row.get("target_label") or "").strip()
        up = _resolve_seed_uniprot(lbl, row.get("uniprot_id") or "", label_to_uniprot)
        raw_pid = (row.get("pdb_id") or "").strip()
        if up is None or not raw_pid:
            continue
        pid = normalize_opaque_pdb_id(raw_pid)
        pool_total += 1
        if (row.get("pool_status") or "").strip().upper() == "ELIGIBLE":
            pool_eligible += 1
        else:
            pool_excluded += 1
        if (row.get("in_top10_review_scope") or "").strip().lower() == "true":
            pool_top10 += 1
        if (row.get("enters_candidate_holo_queue") or "").strip().lower() == "true":
            pool_holo += 1
        method = (row.get("experimental_method") or "").strip()
        res = (row.get("resolution_angstrom") or "").strip()
        if res.lower() == "nan":
            res = ""
        metadata_by_pair[(up, pid)] = (method, res)

    # 2. Official Round-2 candidate holo trace (v2_final_candidate_trace.csv: attempted + quota-skipped)
    trace_total = 0
    trace_attempted = 0
    trace_quota_skipped = 0
    for row in _read_csv_rows(v2_root / "audit" / "v2_final_candidate_trace.csv"):
        lbl = (row.get("target_label") or "").strip()
        up = _resolve_seed_uniprot(lbl, row.get("uniprot_id") or "", label_to_uniprot)
        raw_pid = (row.get("pdb_id") or "").strip()
        if up is None or not raw_pid:
            continue
        pid = normalize_opaque_pdb_id(raw_pid)
        key = (up, pid)
        rec = pairs.setdefault(key, Round2PairData())
        rec.in_trace = True
        rec.inclusion_tags.add("R2_CANDIDATE_INDEXED")
        trace_total += 1

        trace_m2 = (row.get("m2_status") or "").strip().upper()
        trace_m4 = (row.get("m4_status") or "").strip().upper()
        if trace_m4 == "SKIPPED_AFTER_QUOTA_REACHED" or trace_m2 == "SKIPPED_AFTER_QUOTA_REACHED":
            trace_quota_skipped += 1
            rec.hist_queue_status = "SKIPPED_AFTER_QUOTA_REACHED"
            rec.m2_status = "NOT_DOWNLOADED"
        else:
            trace_attempted += 1
            rec.m4_official_attempted = True
            rec.hist_queue_status = "ATTEMPTED"
            rec.m2_status = "COMPLETED" if trace_m2 == "COMPLETED" else (trace_m2 or "FAILED")

        rec.hist_m4_status = (row.get("m4_status") or "").strip()
        rec.hist_m4_source = (row.get("m4_source") or "").strip()
        rec.hist_m4_curation_mode = (row.get("m4_curation_mode") or "").strip()
        rec.hist_effective_decision = (row.get("effective_decision_status") or "").strip()
        rec.hist_ligand_status = (row.get("ligand_status") or "").strip()
        acc_raw = (row.get("accepted_into_holo_library") or "").strip().lower()
        rec.hist_accepted_into_holo = acc_raw if acc_raw in ("true", "false") else ""
        rec.hist_holo_rejection_reason = (row.get("holo_rejection_reason") or "").strip()
        rec.hist_stop_reason = (row.get("stop_reason") or "").strip()
        rec.hist_m5_status = (row.get("m5_status") or "").strip()
        rec.hist_m6_status = (row.get("m6_status") or "").strip()

        res_val = (row.get("resolution_angstrom") or "").strip()
        if res_val and res_val.lower() != "nan":
            rec.resolution_angstrom = res_val

    # 3. Round-2 failures log (v2_final_failures_log.csv: e.g. IKKA/5EBZ M5/M6 failures)
    for row in _read_csv_rows(v2_root / "audit" / "v2_final_failures_log.csv"):
        lbl = (row.get("target_label") or "").strip()
        up = label_to_uniprot.get(lbl)
        raw_pid = (row.get("pdb_id") or "").strip()
        if up is None or not raw_pid:
            continue
        pid = normalize_opaque_pdb_id(raw_pid)
        key = (up, pid)
        rec = pairs.setdefault(key, Round2PairData())
        rec.inclusion_tags.add("R2_STAGE_INDEXED")
        stage = (row.get("stage") or "").strip().upper()
        status_val = (row.get("status") or "").strip()
        if stage == "M2" and status_val:
            rec.m2_status = "FAILED"
        elif stage == "M4" and status_val and not rec.hist_m4_status:
            rec.hist_m4_status = status_val
        elif stage == "M5" and status_val:
            rec.hist_m5_status = status_val
        elif stage == "M6" and status_val:
            rec.hist_m6_status = status_val

    # 4. Traverse on-disk Round-2 M2 (per_pdb/) and M4 (structures/) across all 64 targets
    stale_disk_artifacts: list[dict[str, str]] = []
    on_disk_m4_pairs: set[tuple[str, str]] = set()
    for target in seed_targets:
        lbl = target.target_label
        uniprot = target.uniprot_id

        m2_dir = pw_root / "M2" / lbl
        m2_manifest = _read_json_object(m2_dir / "m2_v2_manifest.json")
        m2_pdbs_here: set[str] = set()
        if m2_manifest is not None:
            for key_name in ("attempted_pdb_ids", "completed_pdb_ids", "failed_pdb_ids"):
                for raw_pid in m2_manifest.get(key_name, ()):
                    m2_pdbs_here.add(normalize_opaque_pdb_id(raw_pid))
        per_pdb_dir = m2_dir / "per_pdb"
        if per_pdb_dir.is_dir():
            for child in sorted(per_pdb_dir.iterdir()):
                if child.is_dir():
                    m2_pdbs_here.add(normalize_opaque_pdb_id(child.name))

        for pid in sorted(m2_pdbs_here):
            key = (uniprot, pid)
            rec = pairs.setdefault(key, Round2PairData())
            raw_dir = per_pdb_dir / pid / "downloaded_raw" / lbl / pid
            snap = inspect_m2_dir(raw_dir, pid, workspace_root)
            rec.m2_snapshot = snap
            if snap.recoverable:
                rec.inclusion_tags.add("R2_M2_ON_DISK")
                if rec.hist_queue_status == "SKIPPED_AFTER_QUOTA_REACHED":
                    rec.m2_status = "ON_DISK_ONLY"
                    rec.hist_queue_status = "STALE_DISK_AFTER_QUOTA_SKIP"
                else:
                    rec.m2_status = "COMPLETED"
            elif rec.m2_status == "NOT_IN_BATCH":
                rec.m2_status = "FAILED"

        m4_structs_dir = pw_root / "M4" / lbl / "structures"
        if m4_structs_dir.is_dir():
            for child in sorted(m4_structs_dir.iterdir()):
                if not child.is_dir():
                    continue
                pid = normalize_opaque_pdb_id(child.name)
                key = (uniprot, pid)
                rec = pairs.setdefault(key, Round2PairData())
                snap = inspect_m4_structure_dir(child, workspace_root)
                rec.m4_snapshot = snap
                if snap.recoverable:
                    rec.m4_on_disk = True
                    on_disk_m4_pairs.add(key)
                    rec.inclusion_tags.add("R2_M4_ON_DISK")
                    if not rec.m4_official_attempted:
                        if rec.hist_queue_status == "SKIPPED_AFTER_QUOTA_REACHED":
                            rec.hist_queue_status = "STALE_DISK_AFTER_QUOTA_SKIP"
                        stale_disk_artifacts.append(
                            {
                                "target_id": f"UP:{uniprot}",
                                "target_label": uniprot_to_label[uniprot],
                                "target_uniprot": uniprot,
                                "pdb_id": pid,
                                "evidence_relpath": snap.evidence_relpath,
                                "official_trace_m4_status": rec.hist_m4_status or "NOT_IN_TRACE",
                            }
                        )

    # 5. Audit-only Round-2 redocking metadata (v2_detailed_results.csv)
    for row in _read_csv_rows(v2_root / "analysis" / "v2_detailed_results.csv"):
        protein_id = (row.get("protein_id") or "").strip()
        lbl = (row.get("target_label") or protein_id.removesuffix("_HUMAN")).strip()
        up = _resolve_seed_uniprot(lbl, row.get("uniprot_id") or "", label_to_uniprot)
        raw_pid = (row.get("pdb_id") or "").strip()
        if up is None or not raw_pid:
            continue
        key = (up, normalize_opaque_pdb_id(raw_pid))
        if key in pairs:
            rec = pairs[key]
            status_val = (row.get("status") or "").strip()
            if status_val:
                rec.hist_redock_status = status_val
            rmsd_val = (row.get("top1_rmsd_a") or "").strip()
            if rmsd_val and rmsd_val.lower() != "nan":
                rec.hist_top1_rmsd_a = rmsd_val

    # 6. Zero-holo target list from v2_final_target_status_64.csv (cross-check)
    zero_holo_targets: list[str] = []
    for row in _read_csv_rows(v2_root / "audit" / "v2_final_target_status_64.csv"):
        lbl = (row.get("target_label") or "").strip()
        if lbl in label_to_uniprot and int(row.get("accepted_holo_count") or 0) == 0:
            zero_holo_targets.append(lbl)

    # Enrich pre-decision metadata from candidate_pool.csv
    for key, rec in pairs.items():
        if key in metadata_by_pair:
            method, res = metadata_by_pair[key]
            if method and not rec.experimental_method:
                rec.experimental_method = method
            if res and not rec.resolution_angstrom:
                rec.resolution_angstrom = res

    stale_disk_artifacts.sort(key=lambda item: (item["target_uniprot"], item["pdb_id"]))
    return Round2Collection(
        pairs=pairs,
        metadata_pool_total=pool_total,
        metadata_pool_eligible=pool_eligible,
        metadata_pool_excluded=pool_excluded,
        metadata_pool_top10=pool_top10,
        metadata_pool_holo_queue=pool_holo,
        trace_total_count=trace_total,
        trace_attempted_count=trace_attempted,
        trace_quota_skipped_count=trace_quota_skipped,
        on_disk_m4_count=len(on_disk_m4_pairs),
        stale_disk_artifacts=tuple(stale_disk_artifacts),
        metadata_by_pair=metadata_by_pair,
        zero_holo_targets_from_status_csv=tuple(sorted(zero_holo_targets)),
    )
