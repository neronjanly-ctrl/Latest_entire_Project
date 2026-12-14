"""Unit tests for Ticket 01 (B1): Historical Asset Audit & Reconciliation."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from history_audit._io_guard import file_sha256
from history_audit.asset_reconciliation import (
    HISTORY_ASSET_MANIFEST_FIELDS,
    AssetSpec,
    ReadOnlyViolationError,
    audit_history_assets,
    default_historical_asset_specs,
    ensure_safe_output_dir,
    parse_targets_64,
    reconcile_round1_round2_metrics,
    run_b1_audit,
)


def _write_valid_targets_64(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"{'IKKA' if i == 47 else f'T{i:02d}'}: P{10000 + i}"
        for i in range(1, 65)
    ]
    text = "\n".join(lines) + "\n"
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_parse_targets_64_validates_count_format_and_sha256(tmp_path: Path) -> None:
    targets_file = tmp_path / "targets_64.txt"
    expected_hash = _write_valid_targets_64(targets_file)

    result = parse_targets_64(targets_file, expected_sha256=expected_hash)

    assert result.entry_count == 64
    assert result.unique_uniprot_count == 64
    assert result.sha256 == expected_hash
    assert result.sha256_matches is True
    assert result.is_valid is True
    assert result.errors == ()
    assert result.targets[0].target_label == "T01"
    assert result.targets[0].uniprot_id == "P10001"


def test_parse_targets_64_flags_count_mismatch_and_wrong_hash(tmp_path: Path) -> None:
    targets_file = tmp_path / "targets_short.txt"
    targets_file.write_text("A1AG1: P02763\nMALFORMED_LINE\n", encoding="utf-8")

    result = parse_targets_64(targets_file, expected_sha256="0" * 64)

    assert result.entry_count == 1
    assert result.sha256_matches is False
    assert result.is_valid is False
    assert any("expected 64" in err.lower() for err in result.errors)
    assert any("malformed" in err.lower() for err in result.errors)
    assert any("sha256" in err.lower() for err in result.errors)


def test_ensure_safe_output_dir_blocks_repo_readonly_roots_and_exact_forbidden(
    tmp_path: Path,
) -> None:
    repo_root = tmp_path / "Thesis_Project_wave1b"
    repo_root.mkdir()
    exp_a = tmp_path / "ExpA"
    exp_a.mkdir()
    ckb_runtime = tmp_path / "CKB_RuntimeData"
    ckb_runtime.mkdir()
    runtime_out = tmp_path / "Thesis_Runtime" / "m4_benchmark"
    wave1b_runtime = ckb_runtime / "thesis_wave1b"

    with pytest.raises(ReadOnlyViolationError):
        ensure_safe_output_dir(repo_root / "reports", repo_root=repo_root, readonly_roots=[exp_a])

    with pytest.raises(ReadOnlyViolationError):
        ensure_safe_output_dir(exp_a / "audit", repo_root=repo_root, readonly_roots=[exp_a])

    with pytest.raises(ReadOnlyViolationError):
        ensure_safe_output_dir(
            ckb_runtime,
            repo_root=repo_root,
            readonly_roots=[exp_a, ckb_runtime / "llm_benchmark"],
            exact_forbidden_dirs=[ckb_runtime],
        )

    assert (
        ensure_safe_output_dir(
            runtime_out,
            repo_root=repo_root,
            readonly_roots=[exp_a],
            exact_forbidden_dirs=[ckb_runtime],
        )
        == runtime_out.resolve()
    )
    assert (
        ensure_safe_output_dir(
            wave1b_runtime,
            repo_root=repo_root,
            readonly_roots=[exp_a, ckb_runtime / "llm_benchmark"],
            exact_forbidden_dirs=[ckb_runtime],
        )
        == wave1b_runtime.resolve()
    )


def test_audit_history_assets_hashes_readable_files_and_flags_missing(tmp_path: Path) -> None:
    sample = tmp_path / "ExpA_v2" / "inputs" / "sample.txt"
    sample.parent.mkdir(parents=True)
    sample.write_bytes(b"hello\n")

    specs = [
        AssetSpec(
            asset_id="expa_v2_sample",
            relative_path="ExpA_v2/inputs/sample.txt",
            asset_category="seed_input",
            version="expA_v2",
            source_batch="ExpA_v2",
        ),
        AssetSpec(
            asset_id="expa_missing_report",
            relative_path="ExpA/missing_report.md",
            asset_category="report",
            version="expA_v1",
            source_batch="ExpA",
        ),
    ]

    records = audit_history_assets(tmp_path, specs=specs)

    assert len(records) == 2
    readable = records[0]
    assert readable.asset_id == "expa_v2_sample"
    assert readable.readable_status == "READABLE"
    assert readable.sha256 == "5891b5b522d5df086d0ff0b110fbd9d21bb4fc7163af34d08286a2e846f6be03"
    assert readable.size_bytes == 6
    assert readable.missing_reason == ""

    missing = records[1]
    assert missing.asset_id == "expa_missing_report"
    assert missing.readable_status == "MISSING"
    assert missing.sha256 == ""
    assert missing.size_bytes == 0
    assert "not found" in missing.missing_reason.lower()


def test_audit_history_assets_refuses_secret_files_and_default_catalog_covers_all_roots(
    tmp_path: Path,
) -> None:
    secret_file = tmp_path / "CKB_RuntimeData" / "secrets.env"
    secret_file.parent.mkdir(parents=True)
    secret_file.write_text("BAILIAN_API_KEY=do_not_read\n", encoding="utf-8")

    with pytest.raises(ValueError, match="secret"):
        audit_history_assets(
            tmp_path,
            specs=[
                AssetSpec(
                    asset_id="bad_secret",
                    relative_path="CKB_RuntimeData/secrets.env",
                    asset_category="secret",
                    version="v1",
                    source_batch="CKB_RuntimeData",
                )
            ],
        )

    default_specs = default_historical_asset_specs()
    batches = {spec.source_batch for spec in default_specs}
    assert {
        "ExpA",
        "ExpA_v2",
        "CKB_DataProcess",
        "CKB_process_v2",
        "CKB_RuntimeData/llm_benchmark",
    } <= batches
    assert all(
        "secret" not in spec.relative_path.lower() and not spec.relative_path.endswith(".env")
        for spec in default_specs
    )


def _build_synthetic_reconciliation_workspace(
    root: Path,
    *,
    m6_override_drop: int = 0,
    drop_manual_summary_fields: bool = False,
) -> str:
    def write_json(rel: str, payload: object) -> None:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    targets_sha = _write_valid_targets_64(root / "ExpA_v2" / "inputs" / "targets_64.txt")
    (root / "ExpA" / "inputs").mkdir(parents=True, exist_ok=True)
    (root / "ExpA" / "inputs" / "RA_KnowledgeBase_64_targets.txt").write_bytes(
        (root / "ExpA_v2" / "inputs" / "targets_64.txt").read_bytes()
    )

    write_json(
        "ExpA/audit/audit_summary.json",
        {
            "manual": {
                "proteins": 64,
                "total_models": 109,
                "redock_eligible_models": 105,
                "manuscript_screen_pass_models": 65,
            },
            "automated": {
                "proteins": 64,
                "total_models": 176,
                "redock_eligible_models": 77,
                "manuscript_screen_pass_models": 65,
            },
        },
    )
    summary_rows = [
        {"analysis_set": "Automated (SCNet-Max) — Primary (All Completed)", "n": 77, "unique_proteins": 40},
        {"analysis_set": "Matched Same-PDB+Ligand — Manual (own ref, n=37)", "n": 37, "unique_proteins": 32},
        {"analysis_set": "Fixed-Reference Same-Frame — Manual (n=32)", "n": 32, "unique_proteins": 27},
    ]
    if not drop_manual_summary_fields:
        summary_rows.insert(
            0,
            {"analysis_set": "Manual — Primary (All Completed)", "n": 104, "unique_proteins": 63},
        )
    write_json("ExpA/analysis/summary_statistics.json", {"summary_table": summary_rows})

    write_json(
        "ExpA_v2/audit/v1_strict_holo_funnel.json",
        {
            "target_denominator": 64,
            "total_models_inspected": 176,
            "has_ligand_but_needs_review": {"model_count": 10, "unique_target_count": 9},
            "layers": {
                "has_ligand_file": {"model_count": 77, "unique_target_count": 40},
                "m4_strict_accept_holo": {"model_count": 67, "unique_target_count": 36},
            },
        },
    )
    manual_ref: dict[str, int] = {
        "total_models": 109,
        "has_ligand_file": 105,
        "sensitivity_pass": 65,
    }
    if not drop_manual_summary_fields:
        manual_ref["redock_completed"] = 104
        manual_ref["targets_with_ge1_redock_ok"] = 63

    write_json(
        "ExpA_v2/analysis/summary_statistics.json",
        {
            "target_denominator": 64,
            "unified_6layer_funnel": {
                "v1_historical_ligand_file": {
                    "has_ligand_file": {"models": 77, "targets": 40},
                    "needs_review_with_ligand": {"models": 10, "targets": 9},
                },
                "v1_strict_accept_holo": {
                    "m4_strict_accept_holo": {"models": 67, "targets": 36},
                    "redock_completed": {"models": 67, "targets": 36},
                },
                "v2_strict_accept_holo": {
                    "m4_strict_accept_holo": {"models": 114, "targets": 47},
                    "m5_m6_complete_holo": {"models": 113, "targets": 46},
                    "redock_completed": {"models": 113, "targets": 46},
                },
                "manual_reference": manual_ref,
            },
            "paired_statistics": {
                "manual_vs_v2": {
                    "total_pdb_matched_pairs": 55,
                    "same_pdb_same_ligand_both_ok_n": 52,
                    "fixed_ref_same_frame_n": 45,
                },
                "v1_strict_vs_v2": {
                    "total_pdb_matched_pairs": 66,
                    "same_pdb_same_ligand_both_ok_n": 66,
                    "fixed_ref_same_frame_n": 66,
                },
            },
        },
    )

    status_csv = root / "ExpA_v2" / "audit" / "v2_final_target_status_64.csv"
    status_csv.parent.mkdir(parents=True, exist_ok=True)
    with status_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "target_label",
                "uniprot_id",
                "accepted_holo_count",
                "m5_validated_count",
                "m6_validated_count",
            ],
        )
        writer.writeheader()
        counts = [3] * 30 + [2] * 7 + [1] * 10 + [0] * 17
        for idx, acc in enumerate(counts, start=1):
            m5 = 0 if idx == 47 else acc
            m6 = 0 if idx == 47 else max(0, acc - (m6_override_drop if idx == 1 else 0))
            writer.writerow(
                {
                    "target_label": "IKKA" if idx == 47 else f"T{idx:02d}",
                    "uniprot_id": f"P{10000 + idx}",
                    "accepted_holo_count": acc,
                    "m5_validated_count": m5,
                    "m6_validated_count": m6,
                }
            )

    failures_csv = root / "ExpA_v2" / "audit" / "v2_final_failures_log.csv"
    with failures_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["target_label", "pdb_id", "stage", "status", "reason"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "target_label": "IKKA",
                "pdb_id": "5EBZ",
                "stage": "M5",
                "status": "FAILED_SURFLEX_PROTOMOL",
                "reason": "M5_FAILED",
            }
        )
        writer.writerow(
            {
                "target_label": "IKKA",
                "pdb_id": "5EBZ",
                "stage": "M6",
                "status": "MISSING",
                "reason": "M6_FAILED",
            }
        )

    write_json(
        "CKB_process_v2/benchmark/dataset/benchmark_manifest.json",
        {
            "split_counts": {"dev": 4, "holdout_test": 16, "total": 20},
            "repeatability_subset_case_ids": ["c1", "c2", "c3", "c4", "c5"],
            "cases": [{"case_id": f"case_{i}"} for i in range(20)],
        },
    )
    write_json(
        "CKB_RuntimeData/llm_benchmark/metrics/evaluation_holdout_test_final_344.json",
        {
            "by_mode_and_profile": {
                "mode_a": {f"m{i}": {"n": 16} for i in range(6)},
                "mode_b": {f"m{i}": {"n": 16} for i in range(6)},
                "mode_a_native": {f"m{i}": {"n": 8} for i in range(4)},
            },
            "repeatability": {
                "mode_a": {f"m{i}": {"cases_with_replicates": 5} for i in range(6)},
                "mode_b": {f"m{i}": {"cases_with_replicates": 5} for i in range(6)},
            },
        },
    )
    return targets_sha


def test_reconcile_round1_round2_metrics_verifies_denominators_and_g0_ref_policy(
    tmp_path: Path,
) -> None:
    targets_sha = _build_synthetic_reconciliation_workspace(tmp_path)

    report = reconcile_round1_round2_metrics(tmp_path, expected_targets_sha256=targets_sha)

    assert report["reconciliation_passed"] is True
    assert report["discrepancies"] == []
    assert report["fixed_target_denominator"] == 64
    assert report["targets_64_verification"]["sha256_matches_frozen"] is True

    assert report["historical_manual"]["total_models"] == 109
    assert report["historical_manual"]["redock_completed_models"] == 104
    assert report["historical_manual"]["targets_with_ge1_redock_ok"] == 63

    assert report["expa_v1"]["total_models"] == 176
    assert report["expa_v1"]["all_ligand_file_models"] == 77
    assert report["expa_v1"]["strict_accept_models"] == 67
    assert report["expa_v1"]["strict_accept_targets"] == 36

    assert report["expa_v2"]["m4_accept_models"] == 114
    assert report["expa_v2"]["m4_accept_targets"] == 47
    assert report["expa_v2"]["m5_loss_models"] == 1
    assert report["expa_v2"]["strict_accept_models"] == 113
    assert report["expa_v2"]["strict_accept_targets"] == 46

    assert report["paired_comparisons"]["manual_vs_v1"]["gate_scope"] == "HISTORICAL_V1_ALL_LIGAND_SUPPLEMENTARY"
    assert report["paired_comparisons"]["manual_vs_v1"]["same_pdb_same_ligand_n"] == 37
    assert report["paired_comparisons"]["manual_vs_v1"]["fixed_ref_same_frame_n"] == 32
    assert report["paired_comparisons"]["manual_vs_v2"]["same_pdb_same_ligand_n"] == 52
    assert report["paired_comparisons"]["manual_vs_v2"]["fixed_ref_same_frame_n"] == 45
    assert report["paired_comparisons"]["v1_strict_vs_v2"]["same_pdb_same_ligand_n"] == 66
    assert report["paired_comparisons"]["v1_strict_vs_v2"]["fixed_ref_same_frame_n"] == 66

    assert report["legacy_m4_benchmark"]["total_cases"] == 20
    assert report["legacy_m4_benchmark"]["dev_cases"] == 4
    assert report["legacy_m4_benchmark"]["holdout_cases"] == 16
    assert report["legacy_m4_benchmark"]["formal_calls_total"] == 344
    assert report["legacy_m4_benchmark"]["excluded_from_current_round_budget"] is True

    policy = report["reference_standard_policy"]
    assert policy["g0_ref_distinct_from_historical_manual"] is True
    assert "Evidence-Anchored Adjudicated Reference" in policy["g0_ref_name"]
    assert len(policy["g0_ref_three_layer_protocol"]) == 3
    serialized = json.dumps(report, ensure_ascii=False)
    assert "纯人工专家盲标" not in serialized
    assert "双盲双人标注" not in serialized


def test_reconcile_round1_round2_metrics_detects_cross_file_missing_and_hash_mismatches(
    tmp_path: Path,
) -> None:
    targets_sha = _build_synthetic_reconciliation_workspace(tmp_path, m6_override_drop=1)
    report_drop = reconcile_round1_round2_metrics(tmp_path, expected_targets_sha256=targets_sha)
    assert report_drop["reconciliation_passed"] is False
    assert any("m6" in item.lower() for item in report_drop["discrepancies"])

    report_bad_hash = reconcile_round1_round2_metrics(tmp_path, expected_targets_sha256="0" * 64)
    assert report_bad_hash["reconciliation_passed"] is False
    assert any("sha256" in item.lower() for item in report_bad_hash["discrepancies"])

    missing_root = tmp_path / "missing_manual_fields"
    targets_sha_missing = _build_synthetic_reconciliation_workspace(
        missing_root, drop_manual_summary_fields=True
    )
    report_missing = reconcile_round1_round2_metrics(
        missing_root, expected_targets_sha256=targets_sha_missing
    )
    assert report_missing["reconciliation_passed"] is False
    assert any("manual" in item.lower() for item in report_missing["discrepancies"])


def test_run_b1_audit_writes_reproducible_outputs_and_enforces_readonly_guards(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "CKB_MAS"
    targets_sha = _build_synthetic_reconciliation_workspace(workspace)
    repo_root = workspace / "Thesis_Project_wave1b"
    repo_root.mkdir(parents=True)
    output_dir_a = workspace / "Thesis_Runtime" / "run_a"
    output_dir_b = workspace / "Thesis_Runtime" / "run_b"

    before_hashes = sorted(
        (str(p.relative_to(workspace)), file_sha256(p))
        for p in workspace.rglob("*")
        if p.is_file()
    )

    custom_specs = [
        AssetSpec(
            "expa_v2_targets_64_input",
            "ExpA_v2/inputs/targets_64.txt",
            "seed_input",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_audit_summary",
            "ExpA/audit/audit_summary.json",
            "audit_summary",
            "expA_v1",
            "ExpA",
        ),
    ]

    result_a = run_b1_audit(
        workspace_root=workspace,
        output_dir=output_dir_a,
        repo_root=repo_root,
        expected_targets_sha256=targets_sha,
        asset_specs=custom_specs,
    )
    result_b = run_b1_audit(
        workspace_root=workspace,
        output_dir=output_dir_b,
        repo_root=repo_root,
        expected_targets_sha256=targets_sha,
        asset_specs=custom_specs,
    )

    with result_a.manifest_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        assert tuple(reader.fieldnames or ()) == HISTORY_ASSET_MANIFEST_FIELDS
        rows = list(reader)
    assert len(rows) == 2
    assert all(row["readable_status"] == "READABLE" for row in rows)

    recon_a = json.loads(result_a.reconciliation_path.read_text(encoding="utf-8"))
    recon_b = json.loads(result_b.reconciliation_path.read_text(encoding="utf-8"))
    assert recon_a["report_sha256"] == recon_b["report_sha256"]

    check_payload = json.loads(result_a.check_path.read_text(encoding="utf-8"))
    assert check_payload["check_id"] == "T01_PART1"
    assert check_payload["status"] == "PASS"
    assert check_payload["targets_64_valid"] is True
    assert check_payload["targets_64_sha256_matches"] is True
    assert check_payload["reconciliation_passed"] is True
    assert check_payload["missing_assets"] == 0
    assert check_payload["script_version"]
    assert check_payload["execution_command"]

    after_hashes = sorted(
        (str(p.relative_to(workspace)), file_sha256(p))
        for p in workspace.rglob("*")
        if p.is_file() and not str(p.relative_to(workspace)).startswith("Thesis_Runtime")
    )
    assert after_hashes == before_hashes

    with pytest.raises(ReadOnlyViolationError):
        run_b1_audit(
            workspace_root=workspace,
            output_dir=repo_root / "forbidden_out",
            repo_root=repo_root,
            expected_targets_sha256=targets_sha,
            asset_specs=custom_specs,
        )

    with pytest.raises(ReadOnlyViolationError):
        run_b1_audit(
            workspace_root=workspace,
            output_dir=workspace / "ExpA" / "audit",
            repo_root=repo_root,
            expected_targets_sha256=targets_sha,
            asset_specs=custom_specs,
        )

    with pytest.raises(ValueError, match="expected_targets_sha256"):
        run_b1_audit(
            workspace_root=workspace,
            output_dir=output_dir_a,
            repo_root=repo_root,
            expected_targets_sha256="",
            asset_specs=custom_specs,
        )
