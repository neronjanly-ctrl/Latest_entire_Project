"""Unit tests for Ticket 02 (B2): 64-Target Round-1 & Round-2 Full PDB Inventory."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import pytest

from common.hashing import ContractError, FileHashMismatchError, sha256_file
from history_audit._io_guard import ReadOnlyViolationError, ensure_safe_output_dir
from history_audit.asset_reconciliation import default_readonly_historical_roots
from history_audit.pdb_inventory import (
    AUDIT_ONLY_HISTORICAL_FIELDS,
    MODEL_READABLE_INVENTORY_FIELDS,
    PDB_INVENTORY_64_FIELDS,
    assert_no_audit_only_columns,
    build_pdb_inventory_64,
    extract_model_readable_view,
    main,
    run_b2_pdb_inventory,
    validate_pdb_inventory_rows,
    validate_pdb_inventory_summary,
)

_PLATFORM_RA_KDP_ROOT = "C:/RA-KDP" if sys.platform == "win32" else "/mnt/c/RA-KDP"


@pytest.mark.parametrize(
    "subpath",
    ["", "GenericComputationPlatform/sub", "MasterProtein", "RatCvsSimulation"],
)
def test_history_audit_readonly_guard_blocks_ra_kdp_root_on_current_platform(
    tmp_path: Path,
    subpath: str,
) -> None:
    repo_root = tmp_path / "Thesis_Project_wave1b"
    repo_root.mkdir()
    forbidden = Path(f"{_PLATFORM_RA_KDP_ROOT}/{subpath}" if subpath else _PLATFORM_RA_KDP_ROOT)

    with pytest.raises(ReadOnlyViolationError):
        ensure_safe_output_dir(
            forbidden,
            repo_root=repo_root,
            readonly_roots=default_readonly_historical_roots(tmp_path),
        )

    # Even if a caller omits RA-KDP from readonly_roots, ensure_safe_output_dir enforces it.
    with pytest.raises(ReadOnlyViolationError):
        ensure_safe_output_dir(forbidden, repo_root=repo_root, readonly_roots=())


def test_history_audit_readonly_guard_blocks_windows_ra_kdp_branch_without_posix_misresolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = tmp_path / "Thesis_Project_wave1b"
    repo_root.mkdir()

    if sys.platform != "win32":
        monkeypatch.chdir(tmp_path)
        harmless_rel = tmp_path / "C:" / "RA-KDP" / "sub"
        assert (
            ensure_safe_output_dir(
                harmless_rel,
                repo_root=repo_root,
                readonly_roots=default_readonly_historical_roots(tmp_path),
            )
            == harmless_rel.resolve()
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(ReadOnlyViolationError):
        ensure_safe_output_dir(
            Path("C:/RA-KDP/MasterProtein"),
            repo_root=repo_root,
            readonly_roots=default_readonly_historical_roots(tmp_path),
        )


def _write_synthetic_targets_64(workspace: Path) -> str:
    targets_path = workspace / "ExpA_v2" / "inputs" / "targets_64.txt"
    targets_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"T{i:02d}: P{10000 + i}" for i in range(1, 65)]
    text = "\n".join(lines) + "\n"
    targets_path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _write_bytes(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def test_build_pdb_inventory_64_enforces_targets_64_sha256(tmp_path: Path) -> None:
    _write_synthetic_targets_64(tmp_path)

    with pytest.raises(FileHashMismatchError) as exc_info:
        build_pdb_inventory_64(tmp_path, expected_targets_sha256="0" * 64)
    assert exc_info.value.exit_code == 2


def test_build_pdb_inventory_64_dedupes_batches_preserves_opaque_ids_failures_and_zero_input_targets(
    tmp_path: Path,
) -> None:
    targets_sha = _write_synthetic_targets_64(tmp_path)

    # T01 (P10001): 3KQ0 in both R1 and R2; extended opaque pdb_00008xyz in R1 non-ACCEPT
    r1_3kq0_sha = _write_bytes(
        tmp_path / "ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/3KQ0/3KQ0.pdb",
        b"HEADER    R1 3KQ0\nEND\n",
    )
    _write_bytes(
        tmp_path / "ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/3KQ0/A_AminoAcids.pdb",
        b"ATOM      1  CA  ALA A   1\nEND\n",
    )
    _write_bytes(
        tmp_path / "ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/3KQ0/A_LIG_101.pdb",
        b"HETATM    1  C1  LIG A 101\nEND\n",
    )
    r1_3kq0_ev_sha = _write_bytes(
        tmp_path / "ExpA/pipeline_workspace/M4/T01/structures/3KQ0/decisions/evidence_package.json",
        b'{"pdb_id":"3KQ0","target_uniprot_id":"P10001"}\n',
    )
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M4/T01/structures/3KQ0/decisions/structure_decision.json",
        {
            "pdb_id": "3KQ0",
            "status": "COMPLETED",
            "curation_mode": "hybrid_llm_mode_b",
            "effective_decision_status": "ACCEPT",
            "ligand_status": "CONFIRMED",
        },
    )

    ext_id = "pdb_00008xyz"
    r1_ext_sha = _write_bytes(
        tmp_path / f"ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/{ext_id}/{ext_id}.pdb",
        b"HEADER    EXTENDED PDB\nEND\n",
    )
    _write_bytes(
        tmp_path / f"ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/{ext_id}/A_AminoAcids.pdb",
        b"ATOM      1  CA  ALA A   1\nEND\n",
    )
    r1_ext_ev_sha = _write_bytes(
        tmp_path / f"ExpA/pipeline_workspace/M4/T01/structures/{ext_id}/decisions/evidence_package.json",
        json.dumps({"pdb_id": ext_id, "target_uniprot_id": "P10001"}).encode("utf-8"),
    )
    _write_json(
        tmp_path / f"ExpA/pipeline_workspace/M4/T01/structures/{ext_id}/decisions/structure_decision.json",
        {
            "pdb_id": ext_id,
            "status": "COMPLETED",
            "curation_mode": "hybrid_deterministic_fallback",
            "effective_decision_status": "NEEDS_REVIEW",
            "ligand_status": "NO_CONFIRMED_COCRYSTAL_LIGAND",
        },
    )
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M2/T01/m2_manifest.json",
        {
            "target_label": "T01",
            "requested_identifiers": ["3KQ0", ext_id],
            "completed_pdb_ids": ["3KQ0", ext_id],
            "failed_pdb_ids": [],
            "structures": [
                {"pdb_id": "3KQ0", "status": "COMPLETED"},
                {"pdb_id": ext_id, "status": "COMPLETED"},
            ],
        },
    )
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M4/T01/m4_manifest.json",
        {"target_label": "T01", "structures": [{"pdb_id": "3KQ0"}, {"pdb_id": ext_id}]},
    )

    # Round-2 also touches T01/3KQ0
    r2_3kq0_sha = _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M2/T01/per_pdb/3KQ0/downloaded_raw/T01/3KQ0/3KQ0.pdb",
        b"HEADER    R1 3KQ0\nEND\n",
    )
    _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M2/T01/per_pdb/3KQ0/downloaded_raw/T01/3KQ0/A_AminoAcids.pdb",
        b"ATOM      1  CA  ALA A   1\nEND\n",
    )
    r2_3kq0_ev_sha = _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M4/T01/structures/3KQ0/decisions/evidence_package.json",
        b'{"pdb_id":"3KQ0","target_uniprot_id":"P10001","v":2}\n',
    )
    _write_json(
        tmp_path / "ExpA_v2/pipeline_workspace/M2/T01/m2_v2_manifest.json",
        {"target_label": "T01", "attempted_pdb_ids": ["3KQ0"], "completed_pdb_ids": ["3KQ0"], "failed_pdb_ids": []},
    )

    # T02 (P10002): shares 3KQ0 (multi-target PDB) in Round-1 only
    _write_bytes(
        tmp_path / "ExpA/pipeline_workspace/M2/T02/downloaded_raw/T02/3KQ0/3KQ0.pdb",
        b"HEADER    R1 3KQ0\nEND\n",
    )
    _write_bytes(
        tmp_path / "ExpA/pipeline_workspace/M4/T02/structures/3KQ0/decisions/evidence_package.json",
        b'{"pdb_id":"3KQ0","target_uniprot_id":"P10002"}\n',
    )
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M2/T02/m2_manifest.json",
        {
            "target_label": "T02",
            "requested_identifiers": ["3KQ0"],
            "completed_pdb_ids": ["3KQ0"],
            "failed_pdb_ids": [],
            "structures": [{"pdb_id": "3KQ0", "status": "COMPLETED"}],
        },
    )
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M4/T02/m4_manifest.json",
        {"target_label": "T02", "structures": [{"pdb_id": "3KQ0"}]},
    )

    # T03 (P10003): Round-1 M2 FAILED opaque ID with zero recoverable M2 or M4 inputs
    failed_id = "EXT-FAIL-0001"
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M2/T03/m2_manifest.json",
        {
            "target_label": "T03",
            "requested_identifiers": [failed_id],
            "completed_pdb_ids": [],
            "failed_pdb_ids": [failed_id],
            "structures": [{"pdb_id": failed_id, "status": "FAILED", "original_pdb": None}],
        },
    )

    _write_csv(
        tmp_path / "ExpA_v2/audit/v2_final_candidate_trace.csv",
        [
            "target_label",
            "uniprot_id",
            "pdb_id",
            "m2_status",
            "m4_status",
            "m4_source",
            "m4_curation_mode",
            "effective_decision_status",
            "ligand_status",
            "accepted_into_holo_library",
            "holo_rejection_reason",
            "stop_reason",
            "m5_status",
            "m6_status",
        ],
        [
            {
                "target_label": "T01",
                "uniprot_id": "P10001",
                "pdb_id": "3KQ0",
                "m2_status": "COMPLETED",
                "m4_status": "COMPLETED",
                "m4_source": "LIVE_M4_RUN",
                "m4_curation_mode": "hybrid_llm_mode_b",
                "effective_decision_status": "ACCEPT",
                "ligand_status": "CONFIRMED",
                "accepted_into_holo_library": "True",
                "holo_rejection_reason": "",
                "stop_reason": "",
                "m5_status": "POCKET_MOL2_VALIDATED",
                "m6_status": "PAYLOAD_VALIDATED",
            }
        ],
    )

    inventory = build_pdb_inventory_64(tmp_path, expected_targets_sha256=targets_sha)

    # 4 real (target_uniprot, pdb_id) rows; ZERO fabricated rows for T04..T64
    assert len(inventory.records) == 4
    by_key = {(rec.target_uniprot, rec.pdb_id): rec for rec in inventory.records}
    assert set(by_key) == {
        ("P10001", "3KQ0"),
        ("P10001", ext_id),
        ("P10002", "3KQ0"),
        ("P10003", failed_id),
    }

    # Cross-batch dedupe on T01/3KQ0
    t01_3kq0 = by_key[("P10001", "3KQ0")]
    assert t01_3kq0.target_id == "UP:P10001"
    assert t01_3kq0.source_batches == "ExpA;ExpA_v2"
    assert t01_3kq0.in_round1_expa is True
    assert t01_3kq0.in_round2_expa_v2 is True
    assert t01_3kq0.is_multi_target_pdb is True
    assert t01_3kq0.m2_input_recoverable is True
    assert t01_3kq0.m4_input_recoverable is True
    assert t01_3kq0.round1_m2_raw_pdb_sha256 == r1_3kq0_sha
    assert t01_3kq0.round2_m2_raw_pdb_sha256 == r2_3kq0_sha
    assert t01_3kq0.round1_m4_evidence_sha256 == r1_3kq0_ev_sha
    assert t01_3kq0.round2_m4_evidence_sha256 == r2_3kq0_ev_sha
    assert t01_3kq0.round1_m2_split_chain_count == 1
    assert t01_3kq0.round1_m2_split_component_count == 1

    # Opaque non-4-char extended PDB ID preserved with non-ACCEPT historical status
    t01_ext = by_key[("P10001", ext_id)]
    assert t01_ext.pdb_id == ext_id
    assert t01_ext.source_batches == "ExpA"
    assert t01_ext.is_multi_target_pdb is False
    assert t01_ext.round1_m2_raw_pdb_sha256 == r1_ext_sha
    assert t01_ext.round1_m4_evidence_sha256 == r1_ext_ev_sha
    assert t01_ext.audit_only_round1_m4_effective_decision == "NEEDS_REVIEW"
    assert t01_ext.audit_only_historical_failure_or_non_accept is True

    # Shared PDB across T01 and T02 not merged at pair level, but deduped in |P64|
    assert by_key[("P10002", "3KQ0")].is_multi_target_pdb is True
    assert inventory.summary["p64_unique_pdb_count"] == 3
    assert inventory.summary["c64_target_pdb_pair_count"] == 4
    assert inventory.summary["multi_target_pdb_ids"] == ["3KQ0"]

    # Failed M2 record preserved without fabricating M4 input
    t03_fail = by_key[("P10003", failed_id)]
    assert t03_fail.round1_m2_status == "FAILED"
    assert t03_fail.m2_input_recoverable is False
    assert t03_fail.m4_input_recoverable is False
    assert t03_fail.round1_m2_raw_pdb_sha256 == ""
    assert t03_fail.audit_only_historical_failure_or_non_accept is True

    # Fixed 64-target denominator explicitly accounts for zero-M4-input targets without fabricating rows
    acct = inventory.summary["target_denominator_accounting"]
    assert acct["fixed_target_denominator"] == 64
    assert acct["targets_with_recoverable_m4_input_any_round"] == 2
    assert len(acct["targets_with_zero_recoverable_m4_input_any_round"]) == 62
    assert len(acct["targets_with_zero_touched_pdb"]) == 61
    assert len(acct["per_target_summary"]) == 64
    assert any(t["target_label"] == "T03" for t in acct["targets_with_zero_recoverable_m4_input_any_round"])
    assert not any(t["target_label"] == "T03" for t in acct["targets_with_zero_touched_pdb"])


def test_build_pdb_inventory_64_preserves_quota_skipped_stale_disk_m5_failure_and_mmcif_cache(
    tmp_path: Path,
) -> None:
    targets_sha = _write_synthetic_targets_64(tmp_path)

    # T01: 8SKIP quota-skipped with NO local files; 8STALE quota-skipped WITH stale on-disk M2+M4
    stale_pdb_sha = _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M2/T01/per_pdb/8STALE/downloaded_raw/T01/8STALE/8STALE.pdb",
        b"HEADER    STALE STAGE C\nEND\n",
    )
    stale_ev_sha = _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M4/T01/structures/8STALE/decisions/evidence_package.json",
        b'{"pdb_id":"8STALE","target_uniprot_id":"P10001"}\n',
    )
    stale_cif_sha = _write_bytes(
        tmp_path / "ExpA_v2/runtime_data/shared_api_cache/mmcif/8STALE.cif",
        b"data_8STALE\n#\n",
    )

    # T02: 5EBZ M4-accepted in R2 but failed M5 & missing M6 in v2_final_failures_log.csv
    _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M2/T02/per_pdb/5EBZ/downloaded_raw/T02/5EBZ/5EBZ.pdb",
        b"HEADER    5EBZ\nEND\n",
    )
    _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M4/T02/structures/5EBZ/decisions/evidence_package.json",
        b'{"pdb_id":"5EBZ","target_uniprot_id":"P10002"}\n',
    )

    # T03: 5UUI failed R1 M2 download, then succeeded in R2 M2+M4 as APO (non-ACCEPT holo)
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M2/T03/m2_manifest.json",
        {
            "target_label": "T03",
            "requested_identifiers": ["5UUI"],
            "completed_pdb_ids": [],
            "failed_pdb_ids": ["5UUI"],
            "structures": [{"pdb_id": "5UUI", "status": "FAILED", "original_pdb": None}],
        },
    )
    r2_5uui_sha = _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M2/T03/per_pdb/5UUI/downloaded_raw/T03/5UUI/5UUI.pdb",
        b"HEADER    5UUI R2 RECOVERED\nEND\n",
    )
    _write_bytes(
        tmp_path / "ExpA_v2/pipeline_workspace/M4/T03/structures/5UUI/decisions/evidence_package.json",
        b'{"pdb_id":"5UUI","target_uniprot_id":"P10003"}\n',
    )
    r1_cif_sha = _write_bytes(
        tmp_path / "CKB_RuntimeData/shared_api_cache/mmcif/5UUI.cif",
        b"data_5UUI\n#\n",
    )

    _write_csv(
        tmp_path / "ExpA_v2/audit/v2_final_candidate_trace.csv",
        [
            "target_label",
            "uniprot_id",
            "pdb_id",
            "m2_status",
            "m4_status",
            "m4_source",
            "m4_curation_mode",
            "effective_decision_status",
            "ligand_status",
            "accepted_into_holo_library",
            "holo_rejection_reason",
            "stop_reason",
            "m5_status",
            "m6_status",
        ],
        [
            {
                "target_label": "T01",
                "uniprot_id": "P10001",
                "pdb_id": "8SKIP",
                "m2_status": "SKIPPED_AFTER_QUOTA_REACHED",
                "m4_status": "SKIPPED_AFTER_QUOTA_REACHED",
                "m4_source": "",
                "m4_curation_mode": "",
                "effective_decision_status": "",
                "ligand_status": "",
                "accepted_into_holo_library": "False",
                "holo_rejection_reason": "",
                "stop_reason": "REACHED_MAX_3_ACCEPT_HOLO",
                "m5_status": "",
                "m6_status": "",
            },
            {
                "target_label": "T01",
                "uniprot_id": "P10001",
                "pdb_id": "8STALE",
                "m2_status": "SKIPPED_AFTER_QUOTA_REACHED",
                "m4_status": "SKIPPED_AFTER_QUOTA_REACHED",
                "m4_source": "",
                "m4_curation_mode": "",
                "effective_decision_status": "",
                "ligand_status": "",
                "accepted_into_holo_library": "False",
                "holo_rejection_reason": "",
                "stop_reason": "REACHED_MAX_3_ACCEPT_HOLO",
                "m5_status": "",
                "m6_status": "",
            },
            {
                "target_label": "T02",
                "uniprot_id": "P10002",
                "pdb_id": "5EBZ",
                "m2_status": "COMPLETED",
                "m4_status": "COMPLETED",
                "m4_source": "LIVE_M4_RUN",
                "m4_curation_mode": "hybrid_llm_mode_b",
                "effective_decision_status": "ACCEPT",
                "ligand_status": "CONFIRMED",
                "accepted_into_holo_library": "True",
                "holo_rejection_reason": "",
                "stop_reason": "",
                "m5_status": "FAILED_SURFLEX_PROTOMOL",
                "m6_status": "",
            },
            {
                "target_label": "T03",
                "uniprot_id": "P10003",
                "pdb_id": "5UUI",
                "m2_status": "COMPLETED",
                "m4_status": "COMPLETED",
                "m4_source": "LIVE_M4_RUN",
                "m4_curation_mode": "hybrid_llm_mode_b",
                "effective_decision_status": "ACCEPT",
                "ligand_status": "NO_CONFIRMED_COCRYSTAL_LIGAND",
                "accepted_into_holo_library": "False",
                "holo_rejection_reason": "M4_NO_CONFIRMED_LIGAND_APO",
                "stop_reason": "",
                "m5_status": "",
                "m6_status": "",
            },
        ],
    )
    _write_csv(
        tmp_path / "ExpA_v2/audit/v2_final_failures_log.csv",
        ["target_label", "pdb_id", "stage", "status", "reason"],
        [
            {"target_label": "T02", "pdb_id": "5EBZ", "stage": "M5", "status": "FAILED_SURFLEX_PROTOMOL", "reason": "M5_FAILED"},
            {"target_label": "T02", "pdb_id": "5EBZ", "stage": "M6", "status": "MISSING", "reason": "M6_FAILED"},
        ],
    )

    inventory = build_pdb_inventory_64(tmp_path, expected_targets_sha256=targets_sha)
    by_key = {(rec.target_uniprot, rec.pdb_id): rec for rec in inventory.records}

    # 8SKIP: quota-skipped with missing local input
    r_skip = by_key[("P10001", "8SKIP")]
    assert r_skip.m2_input_recoverable is False
    assert r_skip.m4_input_recoverable is False
    assert r_skip.m4_input_availability == "MISSING_M2_AND_M4"
    assert r_skip.audit_only_round2_queue_status == "SKIPPED_AFTER_QUOTA_REACHED"
    assert r_skip.audit_only_round2_stop_reason == "REACHED_MAX_3_ACCEPT_HOLO"
    assert r_skip.audit_only_historical_failure_or_non_accept is True

    # 8STALE: quota-skipped in trace, yet recoverable on disk (tracked transparently)
    r_stale = by_key[("P10001", "8STALE")]
    assert r_stale.m2_input_recoverable is True
    assert r_stale.round2_m2_raw_pdb_sha256 == stale_pdb_sha
    assert r_stale.mmcif_cache_sha256 == stale_cif_sha
    assert r_stale.m4_input_recoverable is True
    assert r_stale.m4_input_official_trace_recoverable is False
    assert r_stale.round2_m4_evidence_sha256 == stale_ev_sha
    assert r_stale.round2_m4_artifact_provenance == "DISK_ONLY"
    assert r_stale.m4_input_availability == "RECOVERABLE_DISK_ONLY"
    assert r_stale.audit_only_round2_queue_status == "STALE_DISK_AFTER_QUOTA_SKIP"
    assert len(inventory.summary["batch_reconciliation"]["round2_expa_v2"]["stale_disk_artifacts"]) == 1

    # 5EBZ: M5 failure & M6 missing preserved in audit_only columns
    r_5ebz = by_key[("P10002", "5EBZ")]
    assert r_5ebz.audit_only_round2_m5_status == "FAILED_SURFLEX_PROTOMOL"
    assert r_5ebz.audit_only_round2_m6_status == "MISSING"
    assert r_5ebz.audit_only_historical_failure_or_non_accept is True
    assert "FAILURE" not in r_5ebz.inventory_inclusion_reasons

    # 5UUI: failed R1 M2, recovered in R2 M2+M4, cached mmCIF from CKB_RuntimeData
    r_5uui = by_key[("P10003", "5UUI")]
    assert r_5uui.source_batches == "ExpA;ExpA_v2"
    assert r_5uui.round1_m2_status == "FAILED"
    assert r_5uui.round2_m2_status == "COMPLETED"
    assert r_5uui.m2_raw_pdb_sha256 == r2_5uui_sha
    assert r_5uui.mmcif_cache_sha256 == r1_cif_sha
    assert r_5uui.m4_input_availability == "RECOVERABLE_ROUND2_ONLY"
    assert r_5uui.audit_only_round2_holo_rejection_reason == "M4_NO_CONFIRMED_LIGAND_APO"

    # Model-readable view strictly excludes EVERY audit_only_* column & historical answer term
    assert set(MODEL_READABLE_INVENTORY_FIELDS).isdisjoint(set(AUDIT_ONLY_HISTORICAL_FIELDS))
    assert all(col.startswith("audit_only_") for col in AUDIT_ONLY_HISTORICAL_FIELDS)
    assert all(not col.startswith("audit_only_") for col in MODEL_READABLE_INVENTORY_FIELDS)

    model_view = extract_model_readable_view(inventory.records)
    assert len(model_view) == len(inventory.records)
    for row in model_view:
        assert tuple(row.keys()) == MODEL_READABLE_INVENTORY_FIELDS
        assert_no_audit_only_columns(row.keys())
        serialized = json.dumps(row)
        for forbidden_token in ("FAILED_SURFLEX_PROTOMOL", "M4_NO_CONFIRMED_LIGAND_APO", "REACHED_MAX_3_ACCEPT_HOLO", "STALE_STAGE_C"):
            assert forbidden_token not in serialized

    with pytest.raises(ContractError) as exc_info:
        assert_no_audit_only_columns([*MODEL_READABLE_INVENTORY_FIELDS, "audit_only_round1_redock_status"])
    assert exc_info.value.exit_code == 2


def test_validate_pdb_inventory_schemas_accepts_opaque_ids_and_rejects_contract_violations(
    tmp_path: Path,
) -> None:
    targets_sha = _write_synthetic_targets_64(tmp_path)
    ext_id = "EXT-OPAQUE-PDB-00001234"
    _write_bytes(
        tmp_path / f"ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/{ext_id}/{ext_id}.pdb",
        b"HEADER    EXT\nEND\n",
    )
    _write_json(
        tmp_path / "ExpA/pipeline_workspace/M2/T01/m2_manifest.json",
        {
            "target_label": "T01",
            "requested_identifiers": [ext_id],
            "completed_pdb_ids": [ext_id],
            "failed_pdb_ids": [],
            "structures": [{"pdb_id": ext_id, "status": "COMPLETED"}],
        },
    )

    inventory = build_pdb_inventory_64(tmp_path, expected_targets_sha256=targets_sha)
    schema_rows = [rec.to_schema_dict() for rec in inventory.records]
    validate_pdb_inventory_rows(schema_rows)
    validate_pdb_inventory_summary(inventory.summary)

    # Bad SHA-256 digest in row -> ContractError (exit code 2)
    bad_hash_rows = [{**schema_rows[0], "m2_raw_pdb_sha256": "NOT_A_SHA256"}]
    with pytest.raises(ContractError) as hash_exc:
        validate_pdb_inventory_rows(bad_hash_rows)
    assert hash_exc.value.exit_code == 2

    # Unexpected extra property -> ContractError
    extra_col_rows = [{**schema_rows[0], "unexpected_extra": "boom"}]
    with pytest.raises(ContractError):
        validate_pdb_inventory_rows(extra_col_rows)

    # Missing required summary field -> ContractError
    bad_summary = {k: v for k, v in inventory.summary.items() if k != "p64_unique_pdb_count"}
    with pytest.raises(ContractError) as sum_exc:
        validate_pdb_inventory_summary(bad_summary)
    assert sum_exc.value.exit_code == 2


def test_run_b2_pdb_inventory_writes_deterministic_outputs_enforces_readonly_and_cli(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    workspace = tmp_path / "CKB_MAS"
    targets_sha = _write_synthetic_targets_64(workspace)
    repo_root = workspace / "Thesis_Project_wave1b"
    repo_root.mkdir(parents=True)

    _write_bytes(
        workspace / "ExpA/pipeline_workspace/M2/T01/downloaded_raw/T01/3KQ0/3KQ0.pdb",
        b"HEADER    3KQ0\nEND\n",
    )
    _write_bytes(
        workspace / "ExpA/pipeline_workspace/M4/T01/structures/3KQ0/decisions/evidence_package.json",
        b'{"pdb_id":"3KQ0","target_uniprot_id":"P10001"}\n',
    )
    _write_json(
        workspace / "ExpA/pipeline_workspace/M2/T01/m2_manifest.json",
        {
            "target_label": "T01",
            "requested_identifiers": ["3KQ0"],
            "completed_pdb_ids": ["3KQ0"],
            "failed_pdb_ids": [],
            "structures": [{"pdb_id": "3KQ0", "status": "COMPLETED"}],
        },
    )
    _write_json(
        workspace / "ExpA/pipeline_workspace/M4/T01/m4_manifest.json",
        {"target_label": "T01", "structures": [{"pdb_id": "3KQ0"}]},
    )

    before_hashes = sorted(
        (str(p.relative_to(workspace)), sha256_file(p))
        for p in workspace.rglob("*")
        if p.is_file()
    )

    out_a = workspace / "Thesis_Runtime" / "run_a"
    out_b = workspace / "Thesis_Runtime" / "run_b"
    res_a = run_b2_pdb_inventory(
        workspace_root=workspace,
        output_dir=out_a,
        repo_root=repo_root,
        expected_targets_sha256=targets_sha,
    )
    res_b = run_b2_pdb_inventory(
        workspace_root=workspace,
        output_dir=out_b,
        repo_root=repo_root,
        expected_targets_sha256=targets_sha,
    )

    assert res_a.tsv_path.name == "pdb_inventory_64.tsv"
    assert res_a.summary_path.name == "pdb_inventory_64_summary.json"
    assert res_a.tsv_path.read_bytes() == res_b.tsv_path.read_bytes()
    assert res_a.tsv_sha256 == res_b.tsv_sha256 == sha256_file(res_a.tsv_path)

    with res_a.tsv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        assert tuple(reader.fieldnames or ()) == PDB_INVENTORY_64_FIELDS
        rows = list(reader)
    assert len(rows) == 1
    assert rows[0]["pdb_id"] == "3KQ0"
    assert rows[0]["m4_input_recoverable"] == "true"

    sum_a = json.loads(res_a.summary_path.read_text(encoding="utf-8"))
    sum_b = json.loads(res_b.summary_path.read_text(encoding="utf-8"))
    assert sum_a["summary_sha256"] == sum_b["summary_sha256"]
    assert sum_a["inventory_tsv_sha256"] == res_a.tsv_sha256
    assert sum_a["p64_unique_pdb_count"] == 1
    assert sum_a["fixed_target_denominator"] == 64

    # CLI entry point produces matching output and exits 0
    cli_out = workspace / "Thesis_Runtime" / "run_cli"
    rc = main(
        [
            "--workspace-root",
            str(workspace),
            "--output-dir",
            str(cli_out),
            "--repo-root",
            str(repo_root),
            "--expected-targets-sha256",
            targets_sha,
        ]
    )
    assert rc == 0
    cli_stdout = json.loads(capsys.readouterr().out)
    assert cli_stdout["p64_unique_pdb_count"] == 1
    assert cli_stdout["c64_target_pdb_pair_count"] == 1

    # Read-only boundaries strictly enforced
    for bad_dir in (
        repo_root / "out",
        workspace / "ExpA" / "audit",
        workspace / "ExpA_v2" / "audit",
        workspace / "CKB_RuntimeData",
        Path(_PLATFORM_RA_KDP_ROOT) / "MasterProtein",
    ):
        with pytest.raises(ReadOnlyViolationError):
            run_b2_pdb_inventory(
                workspace_root=workspace,
                output_dir=bad_dir,
                repo_root=repo_root,
                expected_targets_sha256=targets_sha,
            )

    # All historical files completely unchanged (pre/post SHA-256 invariance)
    after_hashes = sorted(
        (str(p.relative_to(workspace)), sha256_file(p))
        for p in workspace.rglob("*")
        if p.is_file() and not str(p.relative_to(workspace)).startswith("Thesis_Runtime")
    )
    assert after_hashes == before_hashes



