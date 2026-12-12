"""Live read-only acceptance test for Ticket 01 (B1 / T01 Part 1) against frozen CKB_MAS roots."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from history_audit._historical_paths import historical_root
from history_audit._io_guard import file_sha256
from history_audit.asset_reconciliation import (
    FROZEN_TARGETS_64_SHA256,
    run_b1_audit,
)


def test_b1_live_ckb_mas_readonly_reconciliation_acceptance(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workspace_root = repo_root.parent
    sentinel_files = [
        historical_root(workspace_root, "ExpA_v2") / "inputs" / "targets_64.txt",
        historical_root(workspace_root, "ExpA") / "audit" / "audit_summary.json",
        historical_root(workspace_root, "ExpA_v2") / "analysis" / "summary_statistics.json",
        historical_root(workspace_root, "CKB_process_v2") / "benchmark" / "dataset" / "benchmark_manifest.json",
    ]
    if not all(p.is_file() for p in sentinel_files):
        pytest.skip("Real CKB_MAS historical roots not present in this environment")

    before_hashes = {str(p): file_sha256(p) for p in sentinel_files}

    result = run_b1_audit(
        workspace_root=workspace_root,
        output_dir=tmp_path / "m4_benchmark",
        repo_root=repo_root,
        expected_targets_sha256=FROZEN_TARGETS_64_SHA256,
    )

    after_hashes = {str(p): file_sha256(p) for p in sentinel_files}
    assert after_hashes == before_hashes

    check_payload = json.loads(result.check_path.read_text(encoding="utf-8"))
    assert check_payload["status"] == "PASS"
    assert check_payload["missing_assets"] == 0
    assert check_payload["targets_64_sha256"] == FROZEN_TARGETS_64_SHA256
    assert check_payload["targets_64_sha256_matches"] is True

    recon = json.loads(result.reconciliation_path.read_text(encoding="utf-8"))
    assert recon["reconciliation_passed"] is True
    assert recon["fixed_target_denominator"] == 64
    assert recon["expa_v1"]["strict_accept_models"] == 67
    assert recon["expa_v1"]["strict_accept_targets"] == 36
    assert recon["expa_v2"]["m4_accept_models"] == 114
    assert recon["expa_v2"]["strict_accept_models"] == 113
    assert recon["expa_v2"]["strict_accept_targets"] == 46
    assert recon["legacy_m4_benchmark"]["formal_calls_total"] == 344
