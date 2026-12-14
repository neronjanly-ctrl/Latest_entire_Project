from __future__ import annotations

import csv
import json

import pytest

from m4_benchmark.task_union import (
    TaskUnionContractError,
    build_logical_run_id,
    build_m4_task_union,
    write_task_union_outputs,
)


def p64(target, pdb, **extra):
    return {
        "target_uniprot": target,
        "pdb_id": pdb,
        "target_label": target,
        "is_multi_target_pdb": False,
        "source_batches": "ExpA",
        "m2_input_recoverable": True,
        **extra,
    }


def p20(target, pdb, source_case_id, **extra):
    return {
        "target_uniprot": target,
        "pdb_id": pdb,
        "source_case_id": source_case_id,
        "source_batch": "M4_20",
        **extra,
    }


def variant(target, pdb, digest, *, source, created, complete=True, compliant=True,
            original=False, holdout=False, path=None, **metadata):
    return {
        "target_uniprot": target,
        "pdb_id": pdb,
        "input_hash": digest,
        "source_batch": source,
        "input_path": path or f"{source}/{pdb}/{digest[:8]}.json",
        "created_at": created,
        "input_complete": complete,
        "protocol_compliant": compliant,
        "is_original_replayable": original,
        "is_holdout16": holdout,
        **metadata,
    }


def test_four_layer_union_keeps_pdb_and_task_denominators_separate():
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC"), p64("P22222", "1ABC"), p64("P11111", "2ABC")],
        p20_records=[p20("P11111", "1ABC", "old-01"), p20("P33333", "3ABC", "old-02")],
        p64_variants=[],
        p20_variants=[],
    )

    assert result.summary["p64_unique_pdb_count"] == 2
    assert result.summary["p20_unique_pdb_count"] == 2
    assert result.summary["n_unique_pdb"] == 3
    assert result.summary["c64_task_count"] == 3
    assert result.summary["c20_task_count"] == 2
    assert result.summary["n_task"] == 4
    assert len(result.task_inventory) == 4
    assert len({row["case_id"] for row in result.task_inventory}) == 4
    assert len({(row["target_uniprot"], row["pdb_id"]) for row in result.task_inventory}) == 4


def test_identical_hash_variants_merge_sources_without_inflating_task_or_variant_counts():
    digest = "a" * 64
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC")],
        p20_records=[p20("P11111", "1ABC", "historic-case-1")],
        p64_variants=[variant("P11111", "1ABC", digest, source="P64", created="2025-01-01")],
        p20_variants=[variant("P11111", "1ABC", digest, source="P20", created="2025-01-01")],
    )

    assert len(result.task_inventory) == 1
    assert len(result.input_variant_manifest) == 1
    assert result.input_variant_manifest[0]["source_batches"] == ["P20", "P64"]
    assert result.summary["n_task"] == 1
    assert result.summary["n_input_variants"] == 1


def test_holdout16_prefers_original_replayable_input_over_newer_variant():
    result = build_m4_task_union(
        p64_records=[],
        p20_records=[p20("P11111", "1ABC", "holdout-01")],
        p64_variants=[],
        p20_variants=[
            variant("P11111", "1ABC", "a" * 64, source="P20", created="2024-01-01",
                    original=True, holdout=True),
            variant("P11111", "1ABC", "b" * 64, source="P20", created="2026-12-01",
                    holdout=True),
        ],
        holdout_case_ids=["holdout-01"],
    )

    task = result.task_inventory[0]
    assert task["primary_input_hash"] == "a" * 64
    assert task["primary_selection_reason"] == "HOLDOUT16_ORIGINAL_REPLAYABLE"


def test_non_holdout_prefers_latest_complete_protocol_compliant_variant():
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC")],
        p20_records=[],
        p64_variants=[
            variant("P11111", "1ABC", "a" * 64, source="P64", created="2026-01-01"),
            variant("P11111", "1ABC", "b" * 64, source="P64", created="2026-12-01"),
            variant("P11111", "1ABC", "c" * 64, source="P64", created="2026-12-31",
                    complete=False),
            variant("P11111", "1ABC", "d" * 64, source="P64", created="2026-12-30",
                    compliant=False),
        ],
        p20_variants=[],
    )

    task = result.task_inventory[0]
    assert task["primary_input_hash"] == "b" * 64
    assert task["primary_selection_reason"] == "LATEST_COMPLETE_PROTOCOL_COMPLIANT"


def test_missing_inputs_remain_in_planned_denominator_not_available_denominator():
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC"), p64("P22222", "2ABC")],
        p20_records=[],
        p64_variants=[variant("P11111", "1ABC", "a" * 64, source="P64", created="2026-01-01")],
        p20_variants=[],
    )

    assert result.summary["n_planned"] == 2
    assert result.summary["n_available"] == 1
    missing = next(row for row in result.task_inventory if row["pdb_id"] == "2ABC")
    assert missing["input_availability"] == "MISSING_INPUT"
    assert missing["primary_input_hash"] is None


def test_connected_components_link_shared_target_or_shared_pdb_transitively():
    result = build_m4_task_union(
        p64_records=[
            p64("P11111", "1ABC"),
            p64("P11111", "2ABC"),
            p64("P22222", "2ABC"),
            p64("P33333", "3ABC"),
        ],
        p20_records=[],
        p64_variants=[],
        p20_variants=[],
    )
    clusters = {row["cluster_id"] for row in result.task_inventory}
    linked = [row for row in result.task_inventory if row["pdb_id"] in {"1ABC", "2ABC"}]
    isolated = next(row for row in result.task_inventory if row["pdb_id"] == "3ABC")
    assert len(clusters) == 2
    assert len({row["cluster_id"] for row in linked}) == 1
    assert isolated["cluster_id"] != linked[0]["cluster_id"]


def test_complexity_pre_tags_use_metadata_only_and_allow_multiple_categories():
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC", is_multi_target_pdb=True,
                         has_cofactor_or_metal=True, has_multiple_ligands=True,
                         has_fusion_or_chimera=True, has_covalent_link=True)],
        p20_records=[],
        p64_variants=[],
        p20_variants=[],
    )
    tags = result.task_inventory[0]["complexity_pre_tags"]
    assert "HETEROMERIC_ASSEMBLY" in tags
    assert "COFACTOR_OR_METAL" in tags
    assert "MULTIPLE_LIGANDS" in tags
    assert "FUSION_CHIMERA_OR_COVALENT" in tags
    assert "MODEL_OUTPUT" not in tags


def test_audit_only_historical_columns_are_not_copied_into_model_readable_task_fields():
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC", audit_only_round1_m4_status="ACCEPT",
                         audit_only_round2_m4_status="FAILED")],
        p20_records=[],
        p64_variants=[],
        p20_variants=[],
    )
    task = result.task_inventory[0]
    assert "audit_only_round1_m4_status" not in task
    assert "audit_only_round2_m4_status" not in task
    assert task["historical_audit_summary"]["has_historical_status"] is True


def test_case_id_mapping_conflict_and_bad_hash_are_rejected():
    with pytest.raises(TaskUnionContractError, match="case_id"):
        build_m4_task_union(
            p64_records=[],
            p20_records=[
                p20("P11111", "1ABC", "case-1"),
                p20("P22222", "2ABC", "case-1"),
            ],
            p64_variants=[],
            p20_variants=[],
        )

    with pytest.raises(TaskUnionContractError, match="SHA-256"):
        build_m4_task_union(
            p64_records=[p64("P11111", "1ABC")],
            p20_records=[],
            p64_variants=[variant("P11111", "1ABC", "bad-hash", source="P64", created="2026-01-01")],
            p20_variants=[],
        )


def test_logical_run_id_separates_provider_group_and_replicate_from_transport_attempt():
    one = build_logical_run_id(
        case_id="M4-P11111-1ABC", input_variant_id="IV-1", group_id="G2",
        provider_profile="qwen", replicate_id="1",
    )
    same = build_logical_run_id(
        case_id="M4-P11111-1ABC", input_variant_id="IV-1", group_id="G2",
        provider_profile="qwen", replicate_id="1",
    )
    other = build_logical_run_id(
        case_id="M4-P11111-1ABC", input_variant_id="IV-1", group_id="G2",
        provider_profile="qwen", replicate_id="2",
    )
    assert one == same
    assert one != other


def test_output_writer_emits_task_and_variant_manifests_with_reconciled_summary(tmp_path):
    result = build_m4_task_union(
        p64_records=[p64("P11111", "1ABC")],
        p20_records=[],
        p64_variants=[variant("P11111", "1ABC", "a" * 64, source="P64", created="2026-01-01")],
        p20_variants=[],
    )
    outputs = write_task_union_outputs(result, tmp_path)
    assert outputs["m4_task_inventory.tsv"].is_file()
    assert outputs["input_variant_manifest.tsv"].is_file()
    with outputs["m4_task_inventory.tsv"].open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    assert len(rows) == 1
    assert rows[0]["primary_input_hash"] == "a" * 64
    summary = json.loads(outputs["task_union_summary.json"].read_text())
    assert summary["n_planned"] == 1
    assert summary["n_available"] == 1
