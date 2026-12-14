from __future__ import annotations

import pytest

from ra_target_selection.audit import (
    FunnelInvariantError,
    build_candidate_audit,
    render_target_card,
)
from ra_target_selection.panel_selection import (
    PanelSelectionContractError,
    build_prequalified_candidates,
    build_selected_structure_plan,
    revise_panel_after_production,
    run_sensitivity_analysis,
    select_panel,
)
from ra_target_selection.pathways import (
    AxisMappingContractError,
    build_pathway_membership,
    compute_axis_coverage_metrics,
)
from ra_target_selection.replay import (
    OfflineReplayViolationError,
    run_offline_replay,
)


def structure_candidate(pdb_id="1ABC"):
    return {
        "queue_rank": 1,
        "pdb_id": pdb_id,
        "input_hash": "a" * 64,
        "target_chain_ids": ["A"],
        "ligand_instance_locator": {
            "entity_id": "1",
            "label_asym_id": "A",
            "auth_asym_id": "A",
            "residue_number": 101,
            "ccd_id": "LIG",
        },
        "site_type": "ORTHOSTERIC",
        "covalent_status": "NON_COVALENT",
        "structure_grade": "Q1",
        "m4_decision_hash": "b" * 64,
        "diversity_status": "PRIMARY_MODEL",
    }


def candidate(
    accession="P11111",
    *,
    axes=("A01",),
    disease_grade="D1",
    structure_grade="Q1",
    n_active=20,
    n_ki_kd=20,
    scaffold_count=5,
    ki_kd_scaffold_count=None,
    structure_evaluated=True,
):
    return {
        "target_id": f"UP:{accession}",
        "uniprot_id": accession,
        "gene_symbol": f"GENE_{accession}",
        "target_label": f"GENE_{accession}",
        "disease_grade": disease_grade,
        "structure_grade": structure_grade,
        "verified_increment": False,
        "axis_ids": list(axes),
        "active_scaffold_count": scaffold_count,
        "ki_kd_active_scaffold_count": (
            ki_kd_scaffold_count if ki_kd_scaffold_count is not None
            else min(scaffold_count, max(1, n_ki_kd))
        ),
        "n_active_unique_fp_ready": n_active,
        "n_ki_kd_active_unique_fp_ready": n_ki_kd,
        "structure_evaluated": structure_evaluated,
        "structure_status": "PASS" if structure_evaluated else "NOT_EVALUATED",
        "prequalified": True,
        "ordered_candidates": [structure_candidate()],
    }


def pathway_scope():
    return {
        "reactome_release": "Reactome-2026-12",
        "human_signoff_required_before_freeze": True,
        "human_signoff": {
            "reviewer_id": "PI-001",
            "signed_at_utc": "2026-12-13T12:00:00Z",
            "notes": "Frozen test pathway scope.",
        },
        "allowed_relations": [
            "DIRECT_PARTICIPANT", "SUPPORTED_UPSTREAM", "SUPPORTED_DOWNSTREAM"
        ],
        "broad_ancestor_blacklist": [
            {"name": "Immune System", "stable_id": None},
            {"name": "Signal Transduction", "stable_id": None},
        ],
        "axes": [
            {
                "axis_id": f"A0{i}",
                "name": f"Axis {i}",
                "sub_branches": [f"branch_{i}"],
                "reactome_pathways": [f"R-HSA-{1000+i}"],
                "manual_literature_mappings": [],
            }
            for i in range(1, 8)
        ],
    }


def pathway(target, axis_number, evidence_id):
    return {
        "target_uniprot": target,
        "pathway_id": f"R-HSA-{1000+axis_number}",
        "pathway_name": f"Specific pathway {axis_number}",
        "reactome_release": "Reactome-2026-12",
        "relation": "DIRECT_PARTICIPANT",
        "is_inferred": False,
        "is_ortholog": False,
        "evidence_id": evidence_id,
    }


def test_t18_one_target_can_cover_three_axes_without_inflating_target_count():
    records = [
        pathway("P11111", 1, "A-e1"),
        pathway("P11111", 3, "A-e3"),
        pathway("P11111", 4, "A-e4"),
        pathway("P22222", 2, "B-e2"),
    ]
    result = build_pathway_membership(
        records,
        [],
        pathway_scope(),
        eligible_target_ids=["UP:P11111", "UP:P22222"],
        core_target_ids=["UP:P11111"],
    )
    metrics = result["coverage_metrics"]
    assert result["eligible_target_count"] == 2
    assert result["core_target_count"] == 1
    assert result["targets"]["UP:P11111"]["distinct_supported_axes"] == 3
    assert metrics["covered_axis_count"] == 3
    assert metrics["core_axis_coverage"] == 3 / 7
    assert metrics["selection_axis_coverage"] == 3 / 4


def test_t23_zero_coverable_axes_are_na_not_one_hundred_percent():
    metrics = compute_axis_coverage_metrics([], [])
    assert metrics["core_axis_coverage"] == 0
    assert metrics["selection_axis_coverage"] == "NA"


def test_t21_rare_axis_coverage_precedes_supplemental_ranking_under_200_cap():
    rows = [
        candidate(
            f"P{10000+i:05d}",
            axes=("A01", "A06") if i == 204 else ("A01",),
            n_active=30 + i,
        )
        for i in range(205)
    ]
    result = select_panel(rows, max_core_targets=200)
    assert result["selected_count"] == 200
    assert "UP:P10204" in result["coverage_stage_target_ids"]
    assert result["candidate_dispositions"]["UP:P10204"] == "SELECTED"
    assert len(result["capacity_limited_target_ids"]) == 5


def test_t22_failed_redundancy_representative_reenables_directly_replaced_candidate():
    a = candidate("P11111", axes=("A01",), n_active=30)
    b = candidate("P22222", axes=("A02",), n_active=25)
    c = candidate("P33333", axes=("A01",), n_active=20)
    initial = select_panel([a, c], max_core_targets=2)
    redundancy = {
        "removed_target_ids": ["UP:P22222"],
        "representative_by_removed_target": {"UP:P22222": "UP:P11111"},
    }
    revised = revise_panel_after_production(
        [a, b, c],
        initial,
        {"UP:P11111": "FAIL", "UP:P33333": "PASS"},
        redundancy,
        max_core_targets=2,
    )
    assert revised["locked_success_target_ids"] == ["UP:P33333"]
    assert revised["reenabled_redundant_candidate_ids"] == ["UP:P22222"]
    assert revised["selected_target_ids"] == ["UP:P33333", "UP:P22222"]


def test_t27_sensitivity_sets_nest_but_independently_selected_panels_need_not():
    rows = [
        candidate("P11111", axes=("A01",), n_active=20, n_ki_kd=20),
        candidate("P22222", axes=("A01",), n_active=20, n_ki_kd=18),
        candidate("P33333", axes=("A02",), n_active=15, n_ki_kd=15),
        candidate("P44444", axes=("A03",), n_active=12, n_ki_kd=10, structure_evaluated=False),
    ]
    result = run_sensitivity_analysis(rows, max_core_targets=1)
    all_endpoints = result["modes"]["ALL_ENDPOINTS"]
    assert set(all_endpoints["20"]["chemistry_eligible_target_ids"]).issubset(
        all_endpoints["15"]["chemistry_eligible_target_ids"]
    )
    assert all_endpoints["10"]["structure_not_evaluated_target_ids"] == ["UP:P44444"]
    assert all_endpoints["15"]["panel_target_ids"] == ["UP:P33333"]
    assert all_endpoints["20"]["panel_target_ids"] == ["UP:P11111"]
    assert set(all_endpoints["15"]["panel_target_ids"]).isdisjoint(
        all_endpoints["20"]["panel_target_ids"]
    )


def test_t28_empty_eligible_set_is_valid_and_returns_zero_targets():
    result = select_panel([], max_core_targets=200)
    assert result["selected_target_ids"] == []
    assert result["selected_count"] == 0
    assert result["capacity_limited_target_ids"] == []
    assert result["selection_axis_coverage"] == "NA"


def test_structure_plan_uses_shared_canonical_hash_and_schema_validation():
    result = select_panel([candidate()], max_core_targets=200)
    plan = build_selected_structure_plan(
        result,
        run_id="a6-test-run",
        created_at_utc="2026-12-14T00:00:00Z",
        config_sha256="c" * 64,
    )
    assert len(plan["plan_sha256"]) == 64
    assert plan["targets"][0]["target_id"] == "UP:P11111"
    assert plan["targets"][0]["ordered_candidates"][0]["site_type"] == "ORTHOSTERIC"


def test_offline_replay_reconstructs_members_trace_audit_and_plan_hash():
    rows = [candidate("P11111", axes=("A01",)), candidate("P22222", axes=("A02",))]
    snapshot = {
        "schema_version": "1.1",
        "run_metadata": {
            "run_id": "offline-a6-test",
            "created_at_utc": "2026-12-14T00:00:00Z",
            "config_sha256": "c" * 64,
        },
        "pathway_scope": pathway_scope(),
        "pathway_records": [
            pathway("P11111", 1, "e1"),
            pathway("P22222", 2, "e2"),
        ],
        "manual_mappings": [],
        "approved_human_reviewer_ids": ["PI-001"],
        "candidate_records": rows,
        "pair_records": [],
        "max_core_targets": 200,
        "stage_inputs": {},
        "stage_outcomes": {},
    }
    first = run_offline_replay(snapshot, offline=True)
    snapshot["expected"] = {
        "selected_target_ids": first["panel_result"]["selected_target_ids"],
        "redundancy_removed_target_ids": first["redundancy_result"]["removed_target_ids"],
        "candidate_set_sha256": first["hashes"]["candidate_set_sha256"],
        "selection_trace_sha256": first["hashes"]["selection_trace_sha256"],
        "candidate_audit_sha256": first["hashes"]["candidate_audit_sha256"],
        "funnel_metrics_sha256": first["hashes"]["funnel_metrics_sha256"],
        "pathway_membership_sha256": first["hashes"]["pathway_membership_sha256"],
        "redundancy_decisions_sha256": first["hashes"]["redundancy_decisions_sha256"],
        "plan_sha256": first["hashes"]["plan_sha256"],
    }
    replayed = run_offline_replay(snapshot, offline=True)
    assert replayed["replay_status"] == "PASS"
    assert replayed["network_calls"] == 0
    assert replayed["comparison"]["status"] == "PASS"
    assert replayed["hashes"]["plan_sha256"] == first["hashes"]["plan_sha256"]


def test_replay_refuses_to_run_without_explicit_offline_mode():
    with pytest.raises(OfflineReplayViolationError, match="offline=True"):
        run_offline_replay({}, offline=False)


def test_funnel_conservation_and_primary_reason_priority():
    result = build_candidate_audit(
        [
            {"target_id": "UP:P11111"},
            {"target_id": "UP:P22222"},
        ],
        stage_inputs={
            "S1_IDENTITY": ["UP:P11111", "UP:P22222"],
            "S2_DISEASE": ["UP:P11111"],
        },
        stage_outcomes={
            "S1_IDENTITY": {
                "UP:P11111": {"status": "PASS"},
                "UP:P22222": {"status": "FAIL", "reason_codes": ["NON_HUMAN"]},
            },
            "S2_DISEASE": {"UP:P11111": {"status": "PASS"}},
        },
    )
    assert result["all_funnel_invariants_pass"] is True
    row_b = next(row for row in result["candidate_audit_rows"] if row["target_id"] == "UP:P22222")
    assert row_b["primary_reason_code"] == "NON_HUMAN"
    assert row_b["disease_status"] == "NOT_EVALUATED"


def test_funnel_mismatch_fails_closed_instead_of_fabricating_counts():
    with pytest.raises(FunnelInvariantError, match="outcome/input identity mismatch"):
        build_candidate_audit(
            [{"target_id": "UP:P11111"}],
            stage_inputs={"S1_IDENTITY": ["UP:P11111"]},
            stage_outcomes={"S1_IDENTITY": {}},
        )


def test_target_card_has_all_eight_required_sections_and_explicit_missing_fields():
    card = render_target_card({"target_id": "UP:P11111", "gene_symbol": "GENE1"})
    assert card.count("## ") == 9
    assert "NOT_RECORDED_IN_FROZEN_INPUT" in card
    assert "8. Production" in card



def test_e_pre_adapter_requires_signed_disease_grade_chemistry_structure_and_axis():
    membership = build_pathway_membership(
        [pathway("P11111", 1, "e1")],
        [],
        pathway_scope(),
        eligible_target_ids=["UP:P11111"],
        core_target_ids=[],
    )
    result = build_prequalified_candidates(
        [{
            "target_id": "UP:P11111", "taxon_id": "9606", "stage_status": "PASS",
            "gene_symbol": "GENE1", "uniprot_id": "P11111",
        }],
        [{
            "target_id": "UP:P11111", "stage_status": "PASS",
            "final_review_status": "FINAL_APPROVED", "disease_grade": "D1",
            "supporting_evidence_ids": ["D1-E1"], "independent_study_count": 2,
        }],
        [{
            "target_id": "UP:P11111", "stage_status": "PASS",
            "n_activity_records": 40, "n_active_unique": 20,
            "n_active_unique_fp_ready": 20, "active_scaffold_count": 8,
            "ki_kd_active_scaffold_count": 6,
        }],
        [{
            "target_id": "UP:P11111", "pdb_id": "1ABC",
            "stage_status": "PASS", "structure_grade": "Q1",
            "input_hash": "a" * 64, "m4_decision_hash": "b" * 64,
            "covalent_status": "NON_COVALENT",
        }],
        {"UP:P11111": [structure_candidate()]},
        membership,
    )
    assert result["e_pre_count"] == 1
    row = result["e_pre_candidates"][0]
    assert row["target_id"] == "UP:P11111"
    assert row["axis_ids"] == ["A01"]
    assert row["disease_grade"] == "D1"
    assert row["n_active_unique_fp_ready"] == 20
    assert row["structure_grade"] == "Q1"


def test_e_pre_adapter_does_not_promote_provisional_disease_pass_without_human_final_review():
    membership = build_pathway_membership(
        [pathway("P11111", 1, "e1")],
        [],
        pathway_scope(),
        eligible_target_ids=["UP:P11111"],
        core_target_ids=[],
    )
    result = build_prequalified_candidates(
        [{
            "target_id": "UP:P11111", "taxon_id": "9606", "stage_status": "PASS",
            "gene_symbol": "GENE1", "uniprot_id": "P11111",
        }],
        [{
            "target_id": "UP:P11111", "stage_status": "PENDING_REVIEW",
            "final_review_status": "PENDING_MORE_EVIDENCE", "disease_grade": "D1",
        }],
        [{
            "target_id": "UP:P11111", "stage_status": "PASS",
            "n_active_unique_fp_ready": 20, "active_scaffold_count": 5,
        }],
        [{
            "target_id": "UP:P11111", "pdb_id": "1ABC",
            "stage_status": "PASS", "structure_grade": "Q1",
        }],
        {"UP:P11111": [structure_candidate()]},
        membership,
    )
    assert result["e_pre_count"] == 0
    assert result["excluded_candidates"][0]["reason_code"] == "EVIDENCE_REVIEW_PENDING"



def test_earlier_pending_review_is_not_overwritten_by_later_scientific_failure():
    result = build_candidate_audit(
        [{"target_id": "UP:P11111"}],
        stage_inputs={
            "S2_DISEASE": ["UP:P11111"],
            "S3A_CHEMISTRY": ["UP:P11111"],
        },
        stage_outcomes={
            "S2_DISEASE": {
                "UP:P11111": {
                    "status": "PENDING_REVIEW",
                    "reason_codes": ["EVIDENCE_REVIEW_PENDING"],
                }
            },
            "S3A_CHEMISTRY": {
                "UP:P11111": {
                    "status": "FAIL",
                    "reason_codes": ["LIGAND_COUNT_BELOW_THRESHOLD"],
                }
            },
        },
    )
    assert result["candidate_audit_rows"][0]["primary_reason_code"] == "EVIDENCE_REVIEW_PENDING"


def test_earlier_technical_block_is_not_overwritten_by_later_scientific_failure():
    result = build_candidate_audit(
        [{"target_id": "UP:P11111"}],
        stage_inputs={
            "S1_IDENTITY": ["UP:P11111"],
            "S2_DISEASE": ["UP:P11111"],
        },
        stage_outcomes={
            "S1_IDENTITY": {
                "UP:P11111": {
                    "status": "BLOCKED_TECHNICAL",
                    "reason_codes": ["SOURCE_UNAVAILABLE"],
                }
            },
            "S2_DISEASE": {
                "UP:P11111": {
                    "status": "FAIL",
                    "reason_codes": ["RA_EVIDENCE_INSUFFICIENT"],
                }
            },
        },
    )
    assert result["candidate_audit_rows"][0]["primary_reason_code"] == "SOURCE_UNAVAILABLE"



def test_ki_kd_only_sensitivity_uses_ki_kd_scaffold_diversity_for_ranking():
    rows = [
        candidate(
            "P11111", axes=("A01",), n_active=20, n_ki_kd=20,
            scaffold_count=10, ki_kd_scaffold_count=2,
        ),
        candidate(
            "P22222", axes=("A01",), n_active=20, n_ki_kd=20,
            scaffold_count=5, ki_kd_scaffold_count=8,
        ),
    ]
    result = run_sensitivity_analysis(rows, max_core_targets=1)
    assert result["modes"]["ALL_ENDPOINTS"]["15"]["panel_target_ids"] == ["UP:P11111"]
    assert result["modes"]["KI_KD_ONLY"]["15"]["panel_target_ids"] == ["UP:P22222"]
