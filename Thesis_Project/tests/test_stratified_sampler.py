from __future__ import annotations

import json

import pytest

from m4_benchmark.stratified_sampler import (
    SamplingContractError,
    build_benchmark_sampling_plan,
    load_sampling_config,
    write_benchmark_sampling_outputs,
)


def build_inputs(count=120, holdout_count=16):
    tasks = []
    variants = []
    for index in range(count):
        target = f"P{index + 10000:05d}"
        pdb = f"{index % 9000 + 1000:04d}"
        cluster = f"CL-{index // 2:04d}"
        holdout = index < holdout_count
        tags = []
        if index % 17 == 0:
            tags.append("HETEROMERIC_ASSEMBLY")
        if index % 19 == 0:
            tags.append("COFACTOR_OR_METAL")
        if index % 23 == 0:
            tags.append("FUSION_CHIMERA_OR_COVALENT")
        if not tags:
            tags = ["STANDARD_HOLO"]
        variant_id = f"IV-{index:04d}"
        digest = f"{index + 1:064x}"
        tasks.append({
            "case_id": f"M4-{target}-{pdb}",
            "target_uniprot": target,
            "pdb_id": pdb,
            "cluster_id": cluster,
            "complexity_pre_tags": json.dumps(tags),
            "is_holdout16": str(holdout).lower(),
            "input_availability": "AVAILABLE" if index != count - 1 else "MISSING_INPUT",
            "primary_input_variant_id": variant_id if index != count - 1 else "",
            "primary_input_hash": digest if index != count - 1 else "",
        })
        variants.append({
            "case_id": f"M4-{target}-{pdb}",
            "target_uniprot": target,
            "pdb_id": pdb,
            "input_variant_id": variant_id,
            "input_hash": digest,
            "is_primary": "true" if index != count - 1 else "false",
            "is_holdout16": str(holdout).lower(),
        })
    return tasks, variants


def test_default_plan_selects_n80_and_separate_eight_task_dev_pilot():
    tasks, variants = build_inputs()
    config = {
        "seed": 20261211,
        "formal_n": 80,
        "allowed_formal_n": [80, 100, 120],
        "max_formal_n": 120,
        "dev_pilot_n": 8,
        "plan_b_joint_subset_range": [24, 40],
        "n_a": 10,
        "n_r": 8,
        "scnet_max": {"include_in_formal_benchmark": False},
    }

    result = build_benchmark_sampling_plan(tasks, variants, config)
    assert len(result.dev_pilot) == 8
    assert len(result.benchmark_manifest) == 80
    assert result.summary["n_planned"] == 120
    assert result.summary["n_available"] == 119
    assert result.summary["n_selected"] == 80
    assert result.summary["n_evaluable"] == 80
    assert result.summary["n_executed"] == 0
    assert result.summary["sampling_status"] == "CANDIDATE_PRE_GATE_B"


def test_holdout16_never_enters_dev_pilot_and_remains_historical_regression():
    tasks, variants = build_inputs()
    result = build_benchmark_sampling_plan(
        tasks, variants,
        {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
         "scnet_max": {"include_in_formal_benchmark": False}},
    )
    dev_ids = {row["case_id"] for row in result.dev_pilot}
    assert not any(row["is_holdout16"] for row in result.dev_pilot)
    regression = [row for row in result.benchmark_manifest if row["split_role"] == "HISTORICAL_REGRESSION"]
    assert len(regression) == 16
    assert not dev_ids.intersection(row["case_id"] for row in regression)


def test_cluster_ids_are_never_split_between_dev_and_formal():
    tasks, variants = build_inputs()
    result = build_benchmark_sampling_plan(
        tasks, variants,
        {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
         "scnet_max": {"include_in_formal_benchmark": False}},
    )
    dev_clusters = {row["cluster_id"] for row in result.dev_pilot}
    formal_clusters = {row["cluster_id"] for row in result.benchmark_manifest}
    assert not dev_clusters.intersection(formal_clusters)


def test_same_inputs_and_seed_produce_byte_stable_manifests():
    tasks, variants = build_inputs()
    config = {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
              "scnet_max": {"include_in_formal_benchmark": False}}
    first = build_benchmark_sampling_plan(tasks, variants, config)
    second = build_benchmark_sampling_plan(tasks, variants, config)
    assert first.benchmark_manifest == second.benchmark_manifest
    assert first.dev_pilot == second.dev_pilot
    assert first.summary["manifest_sha256"] == second.summary["manifest_sha256"]


def test_each_selected_task_has_exactly_one_primary_input_variant():
    tasks, variants = build_inputs()
    result = build_benchmark_sampling_plan(
        tasks, variants,
        {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
         "scnet_max": {"include_in_formal_benchmark": False}},
    )
    for selected in [*result.benchmark_manifest, *result.dev_pilot]:
        assert selected["input_variant_id"]
        assert selected["input_hash"]


def test_complexity_priority_and_non_probability_design_are_recorded():
    tasks, variants = build_inputs()
    result = build_benchmark_sampling_plan(
        tasks, variants,
        {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
         "scnet_max": {"include_in_formal_benchmark": False}},
    )
    selected = result.benchmark_manifest
    assert any("HETEROMERIC_ASSEMBLY" in row["complexity_pre_tags"] for row in selected)
    assert all(row["selection_design"] == "NON_PROBABILITY_REPRESENTATIVE" for row in selected)
    assert all(row["selection_probability"] is None for row in selected)


def test_manifest_records_plan_a_b_formulas_and_g0_ref_protocol():
    tasks, variants = build_inputs()
    result = build_benchmark_sampling_plan(
        tasks, variants,
        {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
         "scnet_max": {"include_in_formal_benchmark": False}},
    )
    assert result.summary["plan_a_total_logical_calls"] == 1330
    assert result.summary["plan_a_agent_calls"] == 532
    assert result.summary["plan_a_api_calls"] == 798
    assert result.summary["plan_b_total_logical_calls"] == 1042
    assert result.summary["plan_b_agent_calls"] == 244
    assert result.summary["plan_b_api_calls"] == 798
    assert result.summary["complexity_stratum_shortfalls_vs_minimum_5"] is not None
    assert result.summary["g0_ref"]["adjudication_source_enum"] == [
        "DETERMINISTIC_ONLY", "DUAL_LLM_AGREE_VERIFIED", "DUAL_LLM_CONFLICT_HUMAN_RESOLVED"
    ]
    assert result.summary["g0_ref"]["unresolved_label"] == "GT_UNRESOLVED"
    assert result.summary["g0_ref"]["reference_free_metrics"]["redocking_rmsd_max_A"] == 2.0


def test_sampling_rejects_formal_n_above_120_or_scnet_max_included():
    tasks, variants = build_inputs()
    with pytest.raises(SamplingContractError, match="120"):
        build_benchmark_sampling_plan(
            tasks, variants,
            {"seed": 20261211, "formal_n": 121, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
             "scnet_max": {"include_in_formal_benchmark": False}},
        )
    with pytest.raises(SamplingContractError, match="scnet_max"):
        build_benchmark_sampling_plan(
            tasks, variants,
            {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
             "scnet_max": {"include_in_formal_benchmark": True}},
        )


def test_output_writer_creates_candidate_manifest_and_dev_pilot(tmp_path):
    tasks, variants = build_inputs()
    result = build_benchmark_sampling_plan(
        tasks, variants,
        {"seed": 20261211, "formal_n": 80, "dev_pilot_n": 8, "n_a": 10, "n_r": 8,
         "scnet_max": {"include_in_formal_benchmark": False}},
    )
    outputs = write_benchmark_sampling_outputs(result, tmp_path)
    assert outputs["benchmark_manifest.tsv"].is_file()
    assert outputs["dev_pilot_tasks.tsv"].is_file()
    summary = json.loads(outputs["sampling_summary.json"].read_text())
    assert summary["sampling_status"] == "CANDIDATE_PRE_GATE_B"


def test_checked_in_sampling_config_is_machine_readable():
    config = load_sampling_config()
    assert config["seed"] == 20261211
    assert config["formal_n"] == 80
    assert config["max_formal_n"] == 120
