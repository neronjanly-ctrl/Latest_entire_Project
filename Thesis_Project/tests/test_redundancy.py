from __future__ import annotations

from m4_benchmark.redundancy import (
    RedundancyContractError,
    compute_ligand_jaccard,
    evaluate_redundancy_pairs,
)
from ra_target_selection.curation import seal_curation_decision


def decision(remove_id, pair_id, evidence_hash, reviewer="PI-001"):
    return seal_curation_decision({
        "decision_id": f"decision-{pair_id}",
        "target_id": remove_id,
        "evidence_id": pair_id,
        "evidence_hash": evidence_hash,
        "decision": "APPROVE",
        "reviewer_id": reviewer,
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T12:00:00Z",
        "review_reason": "Five-condition cross-protein redundancy review completed.",
    })


def pair(left, right, *, remove=None, representative=None, pair_id=None, **extra):
    pair_id = pair_id or f"{left}-{right}"
    row = {
        "pair_id": pair_id,
        "left_target_id": left,
        "right_target_id": right,
        "sequence_identity": 0.95,
        "bidirectional_coverage": 0.90,
        "left_ligand_ids": ["L1", "L2", "L3", "L4", "L5"],
        "right_ligand_ids": ["L1", "L2", "L3", "L4", "L5"],
        "independent_disease_mechanism": False,
        "distinct_site_or_state": False,
        "selectivity_need": False,
        "remove_target_id": remove or right,
        "representative_target_id": representative or left,
        "pair_evidence_hash": "a" * 64,
    }
    row.update(extra)
    if "curation_decision" not in row and remove:
        row["curation_decision"] = decision(remove, pair_id, row["pair_evidence_hash"])
    return row


def test_ligand_jaccard_is_set_based_and_empty_sets_are_unknown():
    assert compute_ligand_jaccard(["A", "B", "B"], ["A", "B", "C"]) == 2 / 3
    assert compute_ligand_jaccard([], []) == 0.0


def test_same_identity_is_merged_without_cross_protein_deletion():
    result = evaluate_redundancy_pairs(
        [{"pair_id": "same-identity", "left_target_id": "UP:P11111", "right_target_id": "UP:P11111", "same_identity": True}],
        approved_human_reviewer_ids=["PI-001"],
    )
    assert result["pair_decisions"][0]["status"] == "SAME_IDENTITY_MERGE"
    assert result["removed_target_ids"] == []


def test_homology_flag_alone_never_deletes_a_target():
    row = pair("UP:P11111", "UP:P22222", remove="UP:P22222",
               right_ligand_ids=["L1", "L2"])
    result = evaluate_redundancy_pairs([row], approved_human_reviewer_ids=["PI-001"])
    decision_row = result["pair_decisions"][0]
    assert decision_row["homology_flag"] is True
    assert decision_row["status"] == "RETAIN_DISTINCT_CHEMICAL_SPACE"
    assert result["removed_target_ids"] == []


def test_all_five_conditions_and_human_signoff_are_required_for_removal():
    row = pair("UP:P11111", "UP:P22222", remove="UP:P22222")
    result = evaluate_redundancy_pairs([row], approved_human_reviewer_ids=["PI-001"])
    assert result["removed_target_ids"] == ["UP:P22222"]
    assert result["representative_by_removed_target"]["UP:P22222"] == "UP:P11111"


def test_unknown_increment_fields_default_to_retain():
    row = pair("UP:P11111", "UP:P22222", remove="UP:P22222")
    row["distinct_site_or_state"] = None
    result = evaluate_redundancy_pairs([row], approved_human_reviewer_ids=["PI-001"])
    assert result["pair_decisions"][0]["status"] == "UNKNOWN_INCREMENT_RETAINED"
    assert result["removed_target_ids"] == []


def test_cross_protein_removal_requires_allowlisted_human_signature():
    row = pair("UP:P11111", "UP:P22222", remove="UP:P22222", curation_decision=None)
    result = evaluate_redundancy_pairs([row], approved_human_reviewer_ids=["PI-001"])
    assert result["pair_decisions"][0]["status"] == "HUMAN_REVIEW_REQUIRED_RETAIN"
    assert result["removed_target_ids"] == []


def test_human_signature_must_bind_pair_hash_and_remove_target():
    row = pair("UP:P11111", "UP:P22222", remove="UP:P22222")
    row["pair_evidence_hash"] = "b" * 64
    result = evaluate_redundancy_pairs([row], approved_human_reviewer_ids=["PI-001"])
    assert result["pair_decisions"][0]["status"] == "HUMAN_REVIEW_REQUIRED_RETAIN"
    assert result["removed_target_ids"] == []


def test_t16_no_transitive_clustering_removal_without_direct_edge_to_retained_representative():
    ab = pair("UP:P11111", "UP:P22222", remove="UP:P22222", pair_id="A-B")
    bc = pair("UP:P22222", "UP:P33333", remove="UP:P33333", representative="UP:P22222", pair_id="B-C")
    result = evaluate_redundancy_pairs([ab, bc], approved_human_reviewer_ids=["PI-001"])

    assert result["removed_target_ids"] == ["UP:P22222"]
    c_decision = next(row for row in result["pair_decisions"] if row["pair_id"] == "B-C")
    assert c_decision["status"] == "TRANSITIVE_REMOVAL_FORBIDDEN"
    assert "UP:P33333" not in result["removed_target_ids"]


def test_direct_signed_c_to_a_edge_allows_c_removal_to_retained_a():
    ab = pair("UP:P11111", "UP:P22222", remove="UP:P22222", pair_id="A-B")
    bc = pair("UP:P22222", "UP:P33333", remove="UP:P33333", representative="UP:P22222", pair_id="B-C")
    ac = pair("UP:P11111", "UP:P33333", remove="UP:P33333", representative="UP:P11111", pair_id="A-C")
    result = evaluate_redundancy_pairs([ab, bc, ac], approved_human_reviewer_ids=["PI-001"])

    assert set(result["removed_target_ids"]) == {"UP:P22222", "UP:P33333"}
    c_to_b = next(row for row in result["pair_decisions"] if row["pair_id"] == "B-C")
    c_to_a = next(row for row in result["pair_decisions"] if row["pair_id"] == "A-C")
    assert c_to_b["status"] == "TRANSITIVE_REMOVAL_FORBIDDEN"
    assert c_to_a["status"] == "REDUNDANT_NO_INCREMENT"


def test_representative_must_be_one_of_the_pair_and_unknowns_never_remove():
    invalid = pair("UP:P11111", "UP:P22222", remove="UP:P22222",
                   representative="UP:P33333")
    with __import__("pytest").raises(RedundancyContractError, match="representative"):
        evaluate_redundancy_pairs([invalid], approved_human_reviewer_ids=["PI-001"])


def test_independent_mechanism_or_selectivity_need_forces_retain():
    rows = [
        pair("UP:P11111", "UP:P22222", remove="UP:P22222",
             independent_disease_mechanism=True),
        pair("UP:P11111", "UP:P33333", remove="UP:P33333",
             selectivity_need=True, pair_id="A-C"),
    ]
    result = evaluate_redundancy_pairs(rows, approved_human_reviewer_ids=["PI-001"])
    assert result["removed_target_ids"] == []
    assert all(row["status"] == "RETAIN_INDEPENDENT_INCREMENT" for row in result["pair_decisions"])
