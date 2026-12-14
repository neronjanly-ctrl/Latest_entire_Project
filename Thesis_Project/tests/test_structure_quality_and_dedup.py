from __future__ import annotations

import hashlib

import pytest

from ra_target_selection.structure_candidates import (
    StructureCandidateContractError,
    choose_ligand_instance,
    rank_structure_candidates,
    should_expand_review_scope,
)
from ra_target_selection.curation import seal_curation_decision
from ra_target_selection.structure_quality import (
    assess_structure_quality,
    classify_ligand_components,
    build_structure_plan_fragment,
    compare_candidate_diversity,
)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def human_review(*, target_id: str = "UP:P12345", evidence_hash: str | None = None,
                 decision_id: str = "review-1", reason: str = "Reviewed evidence.") -> dict:
    return seal_curation_decision({
        "decision_id": decision_id,
        "target_id": target_id,
        "evidence_id": "evidence-1",
        "evidence_hash": evidence_hash or digest("review-evidence"),
        "decision": "APPROVE",
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T12:00:00Z",
        "review_reason": reason,
    })


def candidate(**overrides):
    row = {
        "target_id": "UP:P12345",
        "pdb_id": "8ABC",
        "input_hash": digest("raw-8ABC"),
        "target_chain_ids": ["A"],
        "coverage_fraction": 0.75,
        "bidirectional_coverage": 0.9,
        "functional_domain_applicable": True,
        "covalent_status": "NON_COVALENT",
        "ccd_screen_confidence": 0.9,
        "resolution_A": 2.4,
        "experimental_method": "X-RAY DIFFRACTION",
        "site_type": "ORTHOSTERIC",
        "ligand_instance_locator": {
            "entity_id": "2",
            "label_asym_id": "B",
            "auth_asym_id": "B",
            "residue_number": 501,
            "ccd_id": "LIG",
        },
        "m4": {
            "status": "COMPLETED",
            "effective_decision_status": "ACCEPT",
            "ligand_status": "CONFIRMED",
            "needs_human_review": False,
            "curation_mode": "deterministic",
            "receptor_nonempty": True,
            "ligand_nonempty": True,
            "receptor_sha256_valid": True,
            "ligand_sha256_valid": True,
            "decision_valid": True,
            "evidence_valid": True,
            "mode_b_overall_valid": True,
        },
        "pocket_residue_ids": ["A:10", "A:11", "A:12", "A:13", "A:14", "A:15",
                               "A:16", "A:17", "A:18", "A:19", "A:20", "A:21"],
        "pocket_ca_coordinates": [[float(i), float(i % 3), 0.0] for i in range(12)],
        "pocket_bfactor_mean": 20.0,
        "pocket_missing_residue_positions": [],
        "pocket_mutation_positions": [],
        "struct_conn_covalent": False,
        "literature_covalent_confirmed": False,
        "ligand_smiles": "CCO",
        "key_atoms_complete": True,
        "site_evidence_verified": True,
        "m4_decision_hash": digest("m4-decision"),
        "review_evidence_hash": digest("review-evidence"),
    }
    row.update(overrides)
    return row


def test_structure_sort_is_deterministic_and_prefers_functional_domain_then_non_covalent():
    rows = [
        candidate(pdb_id="ZZZZ", functional_domain_applicable=False),
        candidate(pdb_id="BBBB", covalent_status="COVALENT"),
        candidate(pdb_id="AAAA", resolution_A=2.8),
        candidate(pdb_id="CCCC", coverage_fraction=0.95, resolution_A=None),
    ]
    ranked = rank_structure_candidates(rows, config={
        "structure": {"prefer_noncovalent_structures": True}
    })
    assert [item["pdb_id"] for item in ranked] == ["AAAA", "CCCC", "BBBB", "ZZZZ"]
    assert [item["queue_rank"] for item in ranked] == [1, 2, 3, 4]


def test_coverage_tiers_follow_frozen_v2_thresholds_and_short_domain_not_length_filtered():
    rows = [
        candidate(pdb_id="HIGH", coverage_fraction=0.55, bidirectional_coverage=0.5,
                  sequence_length=80, covered_residues=44),
        candidate(pdb_id="MED", coverage_fraction=0.25, bidirectional_coverage=0.3),
        candidate(pdb_id="LOW", coverage_fraction=0.16, bidirectional_coverage=0.2),
    ]
    ranked = rank_structure_candidates(rows, config={"structure": {}})
    assert [item["coverage_tier"] for item in ranked] == ["HIGH", "MEDIUM", "LOW"]


def test_t20_top30_expansion_only_when_top10_has_zero_qualified_models():
    assert should_expand_review_scope(qualified_model_count=0, reviewed_count=10, total_count=25)
    assert not should_expand_review_scope(qualified_model_count=1, reviewed_count=10, total_count=25)
    assert not should_expand_review_scope(qualified_model_count=0, reviewed_count=25, total_count=25)


def test_ligand_altloc_prefers_highest_occupancy_then_stable_altloc_tiebreak():
    selected = choose_ligand_instance([
        {"entity_id":"2","label_asym_id":"B","auth_asym_id":"B","residue_number":501,
         "ccd_id":"LIG","altloc":"B","occupancy":0.7},
        {"entity_id":"2","label_asym_id":"B","auth_asym_id":"B","residue_number":501,
         "ccd_id":"LIG","altloc":"A","occupancy":0.7},
        {"entity_id":"2","label_asym_id":"B","auth_asym_id":"B","residue_number":502,
         "ccd_id":"LIG","altloc":None,"occupancy":0.9},
    ])
    assert selected["residue_number"] == 502
    tied = choose_ligand_instance([
        {"entity_id":"2","label_asym_id":"B","auth_asym_id":"B","residue_number":501,
         "ccd_id":"LIG","altloc":"B","occupancy":0.7},
        {"entity_id":"2","label_asym_id":"B","auth_asym_id":"B","residue_number":501,
         "ccd_id":"LIG","altloc":"A","occupancy":0.7},
    ])
    assert tied["altloc"] == "A"


def test_t13_m4_holo_gate_rejects_empty_ligand_hash_mismatch_and_human_review():
    for patch in (
        {"ligand_nonempty": False},
        {"ligand_sha256_valid": False},
        {"needs_human_review": True},
        {"mode_b_overall_valid": False},
    ):
        row = candidate()
        row["m4"].update(patch)
        result = assess_structure_quality(row, config={"structure": {}})
        assert result["structure_grade"] == "QX"
        assert result["stage_status"] == "FAIL"


def test_covalent_complex_is_excluded_without_signed_human_exception():
    row = candidate(struct_conn_covalent=True)
    result = assess_structure_quality(row, config={"structure": {}})
    assert result["covalent_status"] == "COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING"
    assert result["structure_grade"] == "QX"


def test_covalent_human_exception_can_enter_as_q2_only_with_verified_signature():
    row = candidate(struct_conn_covalent=True)
    result = assess_structure_quality(
        row, config={"structure": {}},
        human_exception=human_review(reason="COVALENT_HUMAN_EXCEPTION: reviewed covalent exception."),
        approved_human_reviewer_ids=("PI-001",),
    )
    assert result["covalent_status"] == "COVALENT_HUMAN_EXCEPTION"
    assert result["structure_grade"] == "Q2"


def test_missing_site_type_is_contract_error_not_implicit_orthosteric():
    row = candidate()
    row["site_type"] = None
    with pytest.raises(StructureCandidateContractError):
        assess_structure_quality(row, config={"structure": {}})


def test_t14_xray_over_3_angstrom_and_any_cryoem_require_human_review_for_q2():
    xray = assess_structure_quality(candidate(resolution_A=3.2), config={"structure": {}})
    cryo = assess_structure_quality(candidate(experimental_method="ELECTRON MICROSCOPY",
                                              resolution_A=2.0), config={"structure": {}})
    assert xray["structure_grade"] == "QX"
    assert xray["review_reason_codes"] == ["X_RAY_RESOLUTION_OVER_PREFERRED"]
    assert cryo["structure_grade"] == "QX"
    assert "CRYO_EM_LOCAL_QUALITY_REVIEW_REQUIRED" in cryo["review_reason_codes"]


def test_signed_q2_review_promotes_exception_without_relabeling_q1():
    row = candidate(resolution_A=3.2)
    result = assess_structure_quality(
        row, config={"structure": {}},
        human_review=human_review(reason="Reviewed diffraction and pocket density."),
        approved_human_reviewer_ids=("PI-001",),
    )
    assert result["structure_grade"] == "Q2"
    assert result["stage_status"] == "PASS"


def test_gap_or_catalytic_mutation_within_pocket_flank_requires_review():
    row = candidate(pocket_missing_residue_positions=[9])
    result = assess_structure_quality(row, config={"structure": {}})
    assert result["structure_grade"] == "QX"
    assert "POCKET_FLANK_GAP_REVIEW_REQUIRED" in result["review_reason_codes"]


def test_duplicate_requires_all_frozen_metrics_and_same_site_and_scaffold():
    left = candidate()
    right = candidate(pdb_id="8ABD")
    result = compare_candidate_diversity(left, right, config={"structure": {}})
    assert result["diversity_status"] == "DUPLICATE_CANDIDATE"
    assert result["pocket_jaccard"] == 1.0
    assert result["ca_rmsd_A"] == pytest.approx(0.0)
    right["site_type"] = "ALLOSTERIC"
    assert compare_candidate_diversity(left, right, config={"structure": {}})["diversity_status"] == "DIVERSE_INCREMENT"


def test_insufficient_common_residues_is_unresolved_not_duplicate_or_diverse():
    left = candidate(pocket_residue_ids=["A:1","A:2","A:3"])
    right = candidate(pdb_id="8ABD", pocket_residue_ids=["A:1","A:2","A:3"])
    result = compare_candidate_diversity(left, right, config={"structure": {}})
    assert result["diversity_status"] == "DIVERSITY_UNRESOLVED"


def test_plan_fragment_rejects_duplicate_pdb_and_requires_hash_site_and_locator():
    rows = [candidate(pdb_id="8ABC"), candidate(pdb_id="8ABC")]
    with pytest.raises(StructureCandidateContractError):
        build_structure_plan_fragment("UP:P12345", rows, max_models=3)
    row = candidate()
    del row["input_hash"]
    with pytest.raises(StructureCandidateContractError):
        build_structure_plan_fragment("UP:P12345", [row], max_models=3)


def test_t19_queue_backfills_failed_and_duplicate_candidates_then_marks_tail_policy():
    rows = [
        candidate(pdb_id="8AAA", m4={"status":"COMPLETED","effective_decision_status":"ACCEPT",
                 "ligand_status":"CONFIRMED","needs_human_review":False,"curation_mode":"deterministic",
                 "receptor_nonempty":True,"ligand_nonempty":True,"receptor_sha256_valid":True,
                 "ligand_sha256_valid":True,"decision_valid":True,"evidence_valid":True,"mode_b_overall_valid":True}),
        candidate(pdb_id="8AAB", pocket_residue_ids=["A:1","A:2","A:3"]),
        candidate(pdb_id="8AAC", m4={"status":"FAILED"}),
        candidate(pdb_id="8AAD", site_type="ALLOSTERIC"),
        candidate(pdb_id="8AAE"),
    ]
    fragment = build_structure_plan_fragment(
        "UP:P12345", rows, max_models=2,
        production_attempts={"8AAA":"PASS","8AAB":"PASS","8AAC":"FAIL","8AAD":"PASS","8AAE":"NOT_ATTEMPTED"},
    )
    assert [row["pdb_id"] for row in fragment["ordered_candidates"] if row.get("selected")] == ["8AAA","8AAD"]
    assert fragment["candidate_status_by_pdb"]["8AAE"] == "NOT_ATTEMPTED_POLICY"



def test_t12_pharmacological_ligand_is_separated_from_heme_metal_and_buffer():
    result = classify_ligand_components([
        {"ccd_id":"HEM","component_role":"HEME","is_organic":True},
        {"ccd_id":"ZN","component_role":"METAL","is_organic":False},
        {"ccd_id":"SO4","component_role":"BUFFER_ADDITIVE","is_organic":False},
        {"ccd_id":"LIG","component_role":"PHARMACOLOGICAL_SMALL_MOLECULE","is_organic":True},
    ])
    assert result["has_pharmacological_ligand"] is True
    assert [row["ccd_id"] for row in result["pharmacological_ligands"]] == ["LIG"]
    assert {row["ccd_id"] for row in result["retained_supporting_components"]} == {"HEM", "ZN", "SO4"}


def test_t12_heme_only_complex_does_not_qualify_as_pharmacological_holo():
    result = classify_ligand_components([
        {"ccd_id":"HEM","component_role":"HEME","is_organic":True},
        {"ccd_id":"ZN","component_role":"METAL","is_organic":False},
    ])
    assert result["has_pharmacological_ligand"] is False
    assert result["rejected_as_heme_or_cofactor_only"] is True
    assert result["reason_code"] == "NO_PHARMACOLOGICAL_SMALL_MOLECULE"
