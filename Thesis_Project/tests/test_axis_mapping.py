from __future__ import annotations

from m4_benchmark.axis_mapping import build_axis_coverage, AxisMappingContractError
from ra_target_selection.curation import seal_curation_decision


def scope_config():
    return {
        "reactome_release": "Reactome-2026-12",
        "human_signoff_required_before_freeze": True,
        "human_signoff": {
            "reviewer_id": "PI-001",
            "signed_at_utc": "2026-12-13T12:00:00Z",
            "notes": "Frozen test pathway scope.",
        },
        "allowed_relations": ["DIRECT_PARTICIPANT", "SUPPORTED_UPSTREAM", "SUPPORTED_DOWNSTREAM"],
        "broad_ancestor_blacklist": [{"name": "Immune System", "stable_id": None}],
        "axes": [
            {"axis_id": "A01", "name": "JAK-STAT", "sub_branches": ["JAK_family"],
             "reactome_pathways": ["R-HSA-1001"], "manual_literature_mappings": []},
            {"axis_id": "A02", "name": "TNF/NF-kB", "sub_branches": ["canonical_NFkB"],
             "reactome_pathways": ["R-HSA-1002"], "manual_literature_mappings": []},
            {"axis_id": "A03", "name": "BTK/SYK", "sub_branches": ["BCR_signaling"],
             "reactome_pathways": ["R-HSA-1003"], "manual_literature_mappings": []},
            {"axis_id": "A04", "name": "IL-6/IL-17", "sub_branches": ["IL-6"],
             "reactome_pathways": ["R-HSA-1004"], "manual_literature_mappings": []},
            {"axis_id": "A05", "name": "Arachidonic acid", "sub_branches": ["prostaglandin_COX_synthesis"],
             "reactome_pathways": ["R-HSA-1005"], "manual_literature_mappings": []},
            {"axis_id": "A06", "name": "Citrullination", "sub_branches": ["protein_citrullination"],
             "reactome_pathways": [], "manual_literature_mappings": []},
            {"axis_id": "A07", "name": "Bone remodeling", "sub_branches": ["bone_resorption"],
             "reactome_pathways": ["R-HSA-1007"], "manual_literature_mappings": []},
        ],
    }


def pathway(target="P11111", pathway_id="R-HSA-1001", **extra):
    return {
        "target_uniprot": target,
        "pathway_id": pathway_id,
        "pathway_name": "Specific verified pathway",
        "reactome_release": "Reactome-2026-12",
        "relation": "DIRECT_PARTICIPANT",
        "is_inferred": False,
        "is_ortholog": False,
        "evidence_id": "ev-1",
        **extra,
    }


def test_only_frozen_release_verified_axis_pathways_count():
    result = build_axis_coverage([pathway()], [], scope_config())
    target = result["targets"]["UP:P11111"]
    assert target["axis_ids"] == ["A01"]
    assert target["coverage_status"] == "VERIFIED"
    assert target["evidence_by_axis"]["A01"][0]["pathway_id"] == "R-HSA-1001"


def test_null_reactome_release_blocks_automatic_pathway_coverage():
    config = scope_config()
    config["reactome_release"] = None
    result = build_axis_coverage([pathway()], [], config)
    assert result["targets"]["UP:P11111"]["axis_ids"] == []
    assert result["targets"]["UP:P11111"]["coverage_status"] == "PENDING_SOURCE_FREEZE"


def test_t17_broad_ancestor_pathway_is_never_axis_evidence():
    row = pathway(pathway_id="R-HSA-BROAD", pathway_name="Immune System")
    result = build_axis_coverage([row], [], scope_config())
    assert result["targets"]["UP:P11111"]["axis_ids"] == []
    assert result["rejected_records"][0]["reason_code"] == "BROAD_ANCESTOR_EXCLUDED"


def test_only_three_frozen_relations_are_accepted():
    row = pathway(relation="PPI_NEIGHBOR")
    result = build_axis_coverage([row], [], scope_config())
    assert result["targets"]["UP:P11111"]["axis_ids"] == []
    assert result["rejected_records"][0]["reason_code"] == "RELATION_OUTSIDE_FROZEN_SCOPE"


def test_inferred_and_ortholog_records_do_not_count():
    inferred = pathway(evidence_id="ev-inferred", is_inferred=True)
    ortholog = pathway(evidence_id="ev-ortholog", is_ortholog=True)
    result = build_axis_coverage([inferred, ortholog], [], scope_config())
    assert result["targets"]["UP:P11111"]["axis_ids"] == []
    assert {row["reason_code"] for row in result["rejected_records"]} == {
        "INFERRED_EVIDENCE_NOT_COUNTED", "ORTHOLOG_EVIDENCE_NOT_COUNTED"
    }


def test_unreviewed_manual_literature_mapping_cannot_count():
    manual = {
        "target_uniprot": "P11111", "axis_id": "A06", "sub_branch": "protein_citrullination",
        "mapping_id": "manual-1", "evidence_id": "lit-1", "evidence_hash": "a" * 64,
        "relation": "DIRECT_PARTICIPANT", "pmid": "123456", "excerpt_locator": "p. 4, paragraph 2",
        "review_decision": None,
    }
    result = build_axis_coverage([], [manual], scope_config(), approved_human_reviewer_ids=["PI-001"])
    assert "A06" not in result["targets"]["UP:P11111"]["axis_ids"]
    assert result["rejected_records"][0]["reason_code"] == "MANUAL_MAPPING_NOT_HUMAN_SIGNED"


def test_signed_manual_a06_mapping_counts_only_after_allowlisted_human_review():
    decision = seal_curation_decision({
        "decision_id": "decision-1",
        "target_id": "UP:P11111",
        "evidence_id": "lit-1",
        "evidence_hash": "a" * 64,
        "decision": "APPROVE",
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T12:00:00Z",
        "review_reason": "Verified primary mechanistic literature.",
    })
    manual = {
        "target_uniprot": "P11111", "axis_id": "A06", "sub_branch": "protein_citrullination",
        "mapping_id": "manual-1", "evidence_id": "lit-1", "evidence_hash": "a" * 64,
        "relation": "DIRECT_PARTICIPANT", "pmid": "123456", "excerpt_locator": "p. 4, paragraph 2",
        "review_decision": decision,
    }
    result = build_axis_coverage([], [manual], scope_config(), approved_human_reviewer_ids=["PI-001"])
    assert result["targets"]["UP:P11111"]["axis_ids"] == ["A06"]
    assert result["targets"]["UP:P11111"]["coverage_status"] == "VERIFIED"


def test_manual_mapping_rejects_ai_signature_and_hash_mismatch():
    decision = seal_curation_decision({
        "decision_id": "decision-1", "target_id": "UP:P11111", "evidence_id": "lit-1",
        "evidence_hash": "a" * 64, "decision": "APPROVE", "reviewer_id": "Gemini",
        "reviewer_profile": "human", "reviewed_at": "2026-12-13T12:00:00Z",
        "review_reason": "Automated approval.",
    })
    manual = {
        "target_uniprot": "P11111", "axis_id": "A06", "sub_branch": "protein_citrullination",
        "mapping_id": "manual-1", "evidence_id": "lit-1", "evidence_hash": "b" * 64,
        "relation": "DIRECT_PARTICIPANT", "pmid": "123456", "excerpt_locator": "p. 4, paragraph 2",
        "review_decision": decision,
    }
    result = build_axis_coverage([], [manual], scope_config(), approved_human_reviewer_ids=["PI-001"])
    assert result["targets"]["UP:P11111"]["axis_ids"] == []
    assert result["rejected_records"][0]["reason_code"] == "MANUAL_MAPPING_SIGNATURE_INVALID"


def test_unknown_axis_and_ad_hoc_other_axis_are_rejected():
    manual = {
        "target_uniprot": "P11111", "axis_id": "OTHER", "sub_branch": "misc",
        "mapping_id": "manual-1", "evidence_id": "lit-1", "evidence_hash": "a" * 64,
        "relation": "DIRECT_PARTICIPANT", "pmid": "123456", "excerpt_locator": "p. 4, paragraph 2",
        "review_decision": None,
    }
    with __import__("pytest").raises(AxisMappingContractError, match="axis_id"):
        build_axis_coverage([], [manual], scope_config(), approved_human_reviewer_ids=["PI-001"])



def test_unsigned_reactome_scope_never_counts_even_with_release_and_pathway_match():
    config = scope_config()
    config["human_signoff"] = None
    result = build_axis_coverage([pathway()], [], config)
    target = result["targets"]["UP:P11111"]
    assert target["axis_ids"] == []
    assert target["coverage_status"] == "PENDING_SOURCE_FREEZE"
    assert result["source_freeze_ready"] is False
    assert result["rejected_records"][0]["reason_code"] == "PATHWAY_SCOPE_HUMAN_SIGNOFF_PENDING"



def test_missing_inference_or_ortholog_flags_do_not_count_as_verified_pathway_evidence():
    row = pathway()
    row.pop("is_inferred")
    result = build_axis_coverage([row], [], scope_config())
    assert result["targets"]["UP:P11111"]["axis_ids"] == []
    assert result["rejected_records"][0]["reason_code"] == "INFERENCE_STATUS_UNKNOWN"
