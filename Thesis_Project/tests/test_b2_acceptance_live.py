"""Live read-only acceptance test for Ticket 02 (B2) against frozen CKB_MAS roots."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from common.hashing import sha256_file
from history_audit.asset_reconciliation import FROZEN_TARGETS_64_SHA256
from history_audit._pdb_sources import historical_root
from history_audit.pdb_inventory import (
    PDB_INVENTORY_64_FIELDS,
    assert_no_audit_only_columns,
    extract_model_readable_view,
    run_b2_pdb_inventory,
)


def test_b2_live_ckb_mas_readonly_pdb_inventory_acceptance(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workspace_root = repo_root.parent
    sentinel_files = [
        historical_root(workspace_root, "ExpA_v2") / "inputs" / "targets_64.txt",
        historical_root(workspace_root, "ExpA") / "pipeline_workspace" / "M2" / "A1AG1" / "m2_manifest.json",
        historical_root(workspace_root, "ExpA") / "pipeline_workspace" / "M4" / "A1AG1" / "structures" / "3KQ0" / "decisions" / "evidence_package.json",
        historical_root(workspace_root, "ExpA_v2") / "audit" / "candidate_pool.csv",
        historical_root(workspace_root, "ExpA_v2") / "audit" / "v2_final_candidate_trace.csv",
        historical_root(workspace_root, "ExpA_v2") / "audit" / "v2_final_failures_log.csv",
        historical_root(workspace_root, "ExpA_v2") / "audit" / "v2_final_target_status_64.csv",
    ]
    if not all(p.is_file() for p in sentinel_files):
        pytest.skip("Real CKB_MAS historical roots not present in this environment")

    before_hashes = {str(p): sha256_file(p) for p in sentinel_files}

    result = run_b2_pdb_inventory(
        workspace_root=workspace_root,
        output_dir=tmp_path / "m4_benchmark",
        repo_root=repo_root,
        expected_targets_sha256=FROZEN_TARGETS_64_SHA256,
    )

    after_hashes = {str(p): sha256_file(p) for p in sentinel_files}
    assert after_hashes == before_hashes

    summary = json.loads(result.summary_path.read_text(encoding="utf-8"))
    assert summary["fixed_target_denominator"] == 64
    assert summary["targets_64_sha256"] == FROZEN_TARGETS_64_SHA256
    assert summary["p64_unique_pdb_count"] == 419
    assert summary["c64_target_pdb_pair_count"] == 423
    assert summary["multi_target_pdb_ids"] == ["1NFI", "2O61", "3GUT"]
    assert summary["multi_target_extra_pair_count"] == 4

    batch = summary["batch_reconciliation"]
    assert batch["round1_expa"]["touched_pair_count"] == 324
    assert batch["round1_expa"]["unique_pdb_count"] == 320
    assert batch["round1_expa"]["m2_completed_count"] == 319
    assert batch["round1_expa"]["m2_failed_count"] == 5
    assert batch["round1_expa"]["m4_attempted_count"] == 176
    assert batch["round1_expa"]["metadata_m3_candidates_count"] == 324
    assert batch["round1_expa"]["metadata_m3_skipped_count"] == 46

    assert batch["round2_expa_v2"]["touched_pair_count"] == 255
    assert batch["round2_expa_v2"]["unique_pdb_count"] == 255
    assert batch["round2_expa_v2"]["trace_total_count"] == 255
    assert batch["round2_expa_v2"]["trace_attempted_count"] == 137
    assert batch["round2_expa_v2"]["trace_quota_skipped_count"] == 118
    assert batch["round2_expa_v2"]["on_disk_m4_count"] == 138
    assert [a["pdb_id"] for a in batch["round2_expa_v2"]["stale_disk_artifacts"]] == ["8UW9"]
    assert batch["round2_expa_v2"]["metadata_pool_total"] == 969
    assert batch["round2_expa_v2"]["metadata_pool_eligible"] == 538
    assert batch["round2_expa_v2"]["metadata_pool_excluded"] == 431
    assert batch["round2_expa_v2"]["metadata_pool_top10"] == 518
    assert batch["round2_expa_v2"]["metadata_pool_holo_queue"] == 255

    assert batch["cross_round_overlap_pair_count"] == 156
    assert batch["cross_round_overlap_unique_pdb_count"] == 156
    assert batch["pair_inclusion_exclusion_verified"] is True
    assert batch["pdb_inclusion_exclusion_verified"] is True

    recov = summary["recoverability_counts"]
    assert recov["m2_raw_pdb_recoverable_pairs"] == 345
    assert recov["m2_raw_pdb_recoverable_unique_pdbs"] == 341
    assert recov["m2_missing_raw_pdb_pairs"] == 78
    assert recov["m4_recoverable_official_trace_pairs"] == 239
    assert recov["m4_recoverable_official_trace_unique_pdbs"] == 236
    assert recov["m4_recoverable_including_stale_disk_pairs"] == 240
    assert recov["m4_recoverable_including_stale_disk_unique_pdbs"] == 237

    denom = summary["target_denominator_accounting"]
    assert denom["fixed_target_denominator"] == 64
    assert denom["targets_with_any_touched_pdb"] == 64
    assert denom["targets_with_recoverable_m4_input_any_round"] == 64
    assert len(denom["targets_with_zero_recoverable_m4_input_round2"]) == 16
    assert len(denom["targets_with_zero_m4_accepted_holo_round2"]) == 17
    assert len(denom["per_target_summary"]) == 64

    non_sub = summary["historical_non_substitution_check"]
    assert non_sub["p64_distinct_from_109_176_113"] is True
    assert non_sub["c64_distinct_from_109_176_113"] is True

    with result.tsv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        assert tuple(reader.fieldnames or ()) == PDB_INVENTORY_64_FIELDS
        rows = list(reader)
    assert len(rows) == 423

    by_pair = {(r["target_label"], r["pdb_id"]): r for r in rows}
    assert by_pair[("IKKB", "4E3C")]["round1_m2_status"] == "FAILED"
    assert by_pair[("IKKB", "4E3C")]["m2_input_recoverable"] == "false"

    assert by_pair[("TNFA", "5UUI")]["round1_m2_status"] == "FAILED"
    assert by_pair[("TNFA", "5UUI")]["round2_m2_status"] == "COMPLETED"
    assert by_pair[("TNFA", "5UUI")]["m4_input_availability"] == "RECOVERABLE_ROUND2_ONLY"

    assert by_pair[("IKKA", "5EBZ")]["audit_only_round2_m5_status"] == "FAILED_SURFLEX_PROTOMOL"
    assert by_pair[("IKKA", "5EBZ")]["audit_only_round2_m6_status"] == "MISSING"

    assert by_pair[("AKT1", "8UW9")]["round2_m4_artifact_provenance"] == "DISK_ONLY"
    assert by_pair[("AKT1", "8UW9")]["audit_only_round2_queue_status"] == "STALE_DISK_AFTER_QUOTA_SKIP"

    assert by_pair[("PLK1", "4LKL")]["m4_input_recoverable"] == "true"
    assert by_pair[("PLK1", "4LKL")]["audit_only_round2_m4_effective_decision"] == "NEEDS_REVIEW"

    model_view = extract_model_readable_view(rows)
    assert len(model_view) == 423
    assert_no_audit_only_columns(model_view[0].keys())
