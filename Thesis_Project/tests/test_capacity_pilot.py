from __future__ import annotations

import json

import pytest

from m4_benchmark.capacity_pilot import (
    CapacityPilotContractError,
    build_capacity_report,
    build_dry_run_pilot_plan,
    assert_formal_run_allowed,
    render_capacity_report,
    write_capacity_outputs,
)


def dev_tasks(n=8):
    return [
        {
            "case_id": f"M4-P{10000+i:05d}-{i+1:04d}",
            "target_uniprot": f"P{10000+i:05d}",
            "pdb_id": f"{i+1:04d}",
            "cluster_id": f"CL-{i:04d}",
            "input_variant_id": f"IV-{i:04d}",
            "input_hash": f"{i+1:064x}",
            "is_holdout16": False,
            "split_role": "DEV_PILOT",
        }
        for i in range(n)
    ]


def model_profiles():
    return {
        "qwen": {"model_id": "qwen-model-exact", "family": "api", "include_in_formal_benchmark": True,
                 "max_input_tokens": 32768, "max_output_tokens": 16384},
        "deepseek": {"model_id": "deepseek-model-exact", "family": "api", "include_in_formal_benchmark": True,
                     "max_input_tokens": 32768, "max_output_tokens": 16384},
        "glm": {"model_id": "glm-model-exact", "family": "api", "include_in_formal_benchmark": True,
                "max_input_tokens": 32768, "max_output_tokens": 16384},
        "codex": {"model_id": "codex-exact", "family": "agent", "include_in_formal_benchmark": True,
                  "max_input_tokens": 32768, "max_output_tokens": 16384},
        "antigravity": {"model_id": "antigravity-exact", "family": "agent", "include_in_formal_benchmark": True,
                        "max_input_tokens": 32768, "max_output_tokens": 16384},
        "scnet_max": {"model_id": "scnet-exact", "family": "api", "include_in_formal_benchmark": False,
                      "max_input_tokens": 32768, "max_output_tokens": 16384},
    }


def test_dry_run_plan_requires_eight_to_ten_non_holdout_tasks_and_exact_models():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    assert len(plan["case_ids"]) == 8
    assert "scnet_max" not in plan["formal_models"]
    assert len(plan["planned_model_group_cells"]) == 15
    assert plan["live_execution_status"] == "WAITING_PI_CONFIRMATION"
    assert plan["formal_n80_launch_allowed"] is False


def test_any_historical_holdout_case_is_rejected_from_dev_pilot():
    tasks = dev_tasks()
    tasks[0]["is_holdout16"] = True
    with pytest.raises(CapacityPilotContractError, match="Holdout"):
        build_dry_run_pilot_plan(tasks, model_profiles())


def test_dry_run_rejects_wrong_dev_count_or_missing_exact_model_ids():
    with pytest.raises(CapacityPilotContractError, match="8..10"):
        build_dry_run_pilot_plan(dev_tasks(7), model_profiles())
    incomplete = model_profiles()
    incomplete["glm"]["model_id"] = ""
    with pytest.raises(CapacityPilotContractError, match="exact model_id"):
        build_dry_run_pilot_plan(dev_tasks(), incomplete)


def test_formal_n80_run_is_hard_blocked_until_gate_b_approval():
    with pytest.raises(CapacityPilotContractError, match="GATE-B"):
        assert_formal_run_allowed(gate_b_approved=False)
    assert_formal_run_allowed(gate_b_approved=True)


def test_token_quantiles_include_reasoning_tokens_and_distinguish_untested_cells():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    samples = [
        {"model_profile": "qwen", "group_id": "G2", "prompt_tokens": 100,
         "completion_tokens": 50, "reasoning_tokens": 25, "total_tokens": 150},
        {"model_profile": "qwen", "group_id": "G2", "prompt_tokens": 200,
         "completion_tokens": 100, "reasoning_tokens": 75, "total_tokens": 300},
    ]
    report = build_capacity_report(
        plan,
        token_usage_samples=samples,
        quota_snapshot={"qwen": {"remaining_free_tokens": 500000}},
        historical_ledger_records=[],
        as_of_date="2026-12-13",
    )
    qwen_g2 = report["cell_metrics"]["qwen|G2"]
    assert qwen_g2["tested"] is True
    assert qwen_g2["average_total_tokens_including_reasoning"] == 225
    assert qwen_g2["p90_total_tokens_including_reasoning"] >= 150
    assert report["cell_metrics"]["qwen|G3"]["tested"] is False
    assert "reasoning_tokens" in qwen_g2["token_components"]


def test_dual_quota_baselines_apply_twenty_percent_safety_buffer():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    report = build_capacity_report(
        plan,
        token_usage_samples=[],
        quota_snapshot={"qwen": {"free_quota_baseline_tokens": 100000}},
        historical_ledger_records=[{"provider_profile": "qwen", "usage": {"total_tokens": 25000}}],
        historical_ledger_status="READABLE",
        soft_cap_tokens=800000,
        as_of_date="2026-12-13",
    )
    assert report["quota_baselines"]["gross_soft_cap"]["tokens"] == 800000
    assert report["quota_baselines"]["actual_remaining_free_quota"]["by_profile"]["qwen"]["remaining_tokens"] == 75000
    assert report["quota_baselines"]["actual_remaining_free_quota"]["by_profile"]["qwen"]["usable_after_20pct_buffer"] == 60000
    assert report["quota_baselines"]["gross_soft_cap"]["usable_after_20pct_buffer"] == 640000


def test_ambiguous_billing_is_not_silently_treated_as_zero_usage():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    report = build_capacity_report(
        plan,
        token_usage_samples=[],
        quota_snapshot={"qwen": {"free_quota_baseline_tokens": 100000}},
        historical_ledger_records=[
            {"provider_profile": "qwen", "event": "AMBIGUOUS_BILLING", "usage": {"total_tokens": "not_available"}}
        ],
        historical_ledger_status="READABLE",
        as_of_date="2026-12-13",
    )
    assert report["quota_baselines"]["actual_remaining_free_quota"]["by_profile"]["qwen"]["status"] == "AMBIGUOUS_BILLING_UNRESOLVED"


def test_gateway_agent_g0_and_physical_metrics_distinguish_tested_from_untested():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    report = build_capacity_report(
        plan,
        token_usage_samples=[],
        quota_snapshot={},
        historical_ledger_records=[],
        gateway_events=[{"latency_ms": 10, "cache_hit": True}, {"latency_ms": 30, "cache_hit": False}],
        agent_handling_records=[{"provider": "codex", "handling_minutes": 5},
                                 {"provider": "antigravity", "handling_minutes": 7}],
        g0_ref_records=[{"preparse_minutes": 2, "dual_llm_minutes": 10, "pi_adjudication_minutes": 5}],
        physical_records=[{"m5_m6_pass": True, "proto_resproto_pass": True, "redocking_rmsd_A": 1.8}],
        as_of_date="2026-12-13",
    )
    assert report["gateway_metrics"]["query_count"] == 2
    assert report["gateway_metrics"]["cache_hit_rate"] == 0.5
    assert report["agent_metrics"]["codex"]["average_handling_minutes"] == 5
    assert report["g0_ref_metrics"]["tested_records"] == 1
    assert report["physical_metrics"]["tested_records"] == 1


def test_capacity_report_contains_plan_a_b_workdays_and_waits_at_gate_a(tmp_path):
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    report = build_capacity_report(
        plan, token_usage_samples=[], quota_snapshot={}, historical_ledger_records=[],
        as_of_date="2026-12-13",
    )
    markdown = render_capacity_report(report)
    assert "Plan A" in markdown and "Plan B" in markdown
    assert "1,330" in markdown
    assert "GATE-A" in markdown
    assert report["remaining_workdays_to_2027_01_10"] > 0
    outputs = write_capacity_outputs(report, tmp_path)
    assert outputs["dry_run_pilot_plan.json"].is_file()
    assert outputs["week1_capacity_report.md"].is_file()


def test_checked_in_model_profile_config_has_scnet_formal_exclusion():
    from m4_benchmark.capacity_pilot import load_model_profiles

    profiles = load_model_profiles()
    assert profiles["scnet_max"]["include_in_formal_benchmark"] is False



def test_actual_quota_is_not_reported_when_historical_ledger_is_unavailable():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    report = build_capacity_report(
        plan,
        token_usage_samples=[],
        quota_snapshot={"qwen": {"free_quota_baseline_tokens": 100000}},
        historical_ledger_records=[],
        historical_ledger_status="NOT_AVAILABLE",
        as_of_date="2026-12-13",
    )
    actual = report["quota_baselines"]["actual_remaining_free_quota"]
    assert actual["status"] == "HISTORICAL_LEDGER_NOT_AVAILABLE"
    assert actual["by_profile"]["qwen"]["remaining_tokens"] is None



def test_quota_safety_buffer_cannot_be_reduced_below_twenty_percent():
    plan = build_dry_run_pilot_plan(dev_tasks(), model_profiles())
    with pytest.raises(CapacityPilotContractError, match="20%"):
        build_capacity_report(
            plan, token_usage_samples=[], quota_snapshot={}, historical_ledger_records=[],
            safety_buffer_fraction=0.10, as_of_date="2026-12-13",
        )
