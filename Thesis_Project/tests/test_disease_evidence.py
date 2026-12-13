from __future__ import annotations

from pathlib import Path

import pytest

from ra_target_selection.disease_evidence import (
    DiseaseEvidenceContractError,
    apply_human_final_reviews,
    build_literature_batches,
    build_literature_query,
    build_study_clusters,
    compute_evidence_hash,
    evaluate_provisional_disease_evidence,
    evaluate_s2_candidates,
    export_human_review_queues,
    normalize_disease_evidence,
    sort_literature_hits,
    write_disease_evidence_outputs,
)
from ra_target_selection.curation import (
    CurationSignatureError,
    seal_curation_decision,
)
from ra_target_selection.errors import ReadOnlyBoundaryError


TEST_CONFIG = {"disease": {"primary_id": "MONDO_0008383", "allowed_subtype_ids": []}}


def evidence(
    evidence_id: str,
    *,
    code: str = "RA_MODEL_PERTURBATION",
    pmid: str | None = "100001",
    doi: str | None = None,
    cluster: str | None = None,
    source: str = "source-a",
    direction: str = "POSITIVE",
    document_level: str = "FULL_TEXT",
    review_status: str = "PENDING_HUMAN_REVIEW",
    target_ok: bool = True,
    ra_ok: bool = True,
    gene_mapping_method: str = "FUNCTIONAL_MAPPING",
    target_id: str = "UP:P12345",
) -> dict:
    return {
        "evidence_id": evidence_id,
        "target_id": target_id,
        "disease_id": "MONDO_0008383",
        "source_record_ids": [source],
        "pmid": pmid,
        "doi": doi,
        "study_cluster_id": cluster,
        "publication_date": "2025-01-01",
        "evidence_code": code,
        "species": "Homo sapiens",
        "model_or_patient_material": "RA synovial fibroblast perturbation",
        "target_identity_supported": target_ok,
        "ra_context_supported": ra_ok,
        "intervention_or_variant": "target-specific knockdown",
        "observed_outcome": "Target perturbation changed an RA-relevant phenotype.",
        "direction": direction,
        "gene_mapping_method": gene_mapping_method,
        "causal_claim_scope": "mechanistic association in the stated model",
        "document_level": document_level,
        "evidence_locator": f"https://pubmed.ncbi.nlm.nih.gov/{pmid or 'unknown'}/",
        "evidence_excerpt": "A short, source-locatable evidence excerpt.",
        "limitations": [],
        "contradictory_evidence_ids": [],
        "extractor_profile": "manual-structured-import",
        "extractor_prompt_hash": None,
        "review_status": review_status,
        "reviewer_id": None,
        "reviewed_at": None,
        "review_reason": None,
    }


def evaluate(rows: list[dict], **kwargs) -> dict:
    return evaluate_provisional_disease_evidence(
        "UP:P12345",
        rows,
        search_complete=kwargs.pop("search_complete", True),
        total_hits=kwargs.pop("total_hits", len(rows)),
        reviewed_hits=kwargs.pop("reviewed_hits", len(rows)),
        evidence_sufficient_stop=kwargs.pop("evidence_sufficient_stop", False),
        **kwargs,
    )


def test_d1_requires_positive_direct_evidence_and_remains_provisional() -> None:
    row = evidence("e1", code="CLINICAL_TARGET", direction="POSITIVE")
    result = evaluate([row])

    assert result["disease_grade"] == "D1"
    assert result["provisional_pass"] is True
    assert result["stage_status"] == "PASS"
    assert result["final_review_status"] == "PENDING_HUMAN_FINAL_REVIEW"
    assert result["supporting_evidence_ids"] == ["e1"]


def test_negative_clinical_trial_does_not_satisfy_d1() -> None:
    row = evidence("e1", code="CLINICAL_TARGET", direction="NEGATIVE")
    result = evaluate([row])

    assert result["disease_grade"] is None
    assert result["stage_status"] == "PENDING_REVIEW"
    assert result["primary_reason_code"] == "EVIDENCE_REVIEW_PENDING"


def test_human_confirmed_negative_clinical_result_is_not_d1() -> None:
    row = evidence(
        "e1", code="CLINICAL_TARGET", direction="NEGATIVE", review_status="HUMAN_CONFIRMED"
    )
    row["reviewer_id"] = "PI-001"
    row["reviewed_at"] = "2026-12-13T08:00:00Z"
    row["review_reason"] = "Confirmed that the trial result was negative."
    result = evaluate([row])

    assert result["disease_grade"] == "D3"
    assert result["stage_status"] == "FAIL"


def test_t03_locus_nearest_only_is_d3_after_complete_search() -> None:
    row = evidence("e1", code="LOCUS_NEAREST_ONLY", gene_mapping_method="LOCUS_NEAREST")
    result = evaluate([row])

    assert result["disease_grade"] == "D3"
    assert result["stage_status"] == "FAIL"
    assert result["primary_reason_code"] == "RA_EVIDENCE_INSUFFICIENT"
    assert result["provisional_pass"] is False


def test_t04_same_pmid_from_two_sources_is_one_independent_cluster() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="123456", source="opentargets"),
        evidence("e2", code="RA_MECHANISM", pmid="123456", source="disgenet"),
    ]
    clusters = build_study_clusters(rows)
    result = evaluate(rows)

    assert len(clusters) == 1
    assert result["independent_study_count"] == 1
    assert result["disease_grade"] == "D3"


def test_t05_two_pmids_in_same_cohort_are_one_linked_cluster() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="123456", cluster="COHORT-7"),
        evidence("e2", code="RA_MECHANISM", pmid="234567", cluster="COHORT-7"),
    ]
    clusters = build_study_clusters(rows)
    result = evaluate(rows)

    assert len(clusters) == 1
    assert clusters[0]["linked_cohort"] is True
    assert sorted(clusters[0]["pmids"]) == ["123456", "234567"]
    assert result["independent_study_count"] == 1
    assert result["disease_grade"] == "D3"


def test_d2_requires_two_independent_clusters_and_a_model_perturbation() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    result = evaluate(rows)

    assert result["disease_grade"] == "D2"
    assert result["independent_study_count"] == 2
    assert result["provisional_pass"] is True
    assert result["final_review_status"] == "PENDING_HUMAN_FINAL_REVIEW"


def test_d2_without_model_perturbation_does_not_pass() -> None:
    rows = [
        evidence("e1", code="RA_MECHANISM", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    rows[0]["intervention_or_variant"] = None
    rows[1]["intervention_or_variant"] = None
    result = evaluate(rows)

    assert result["disease_grade"] == "D3"


def test_ra_mechanism_with_target_specific_intervention_can_satisfy_d2_functional_arm() -> None:
    rows = [
        evidence("e1", code="RA_MECHANISM", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    rows[0]["intervention_or_variant"] = "target-specific inhibition"
    rows[1]["intervention_or_variant"] = None
    result = evaluate(rows)

    assert result["disease_grade"] == "D2"
    assert result["independent_study_count"] == 2


def test_ra_mechanism_generic_intervention_does_not_satisfy_d2_functional_arm() -> None:
    rows = [
        evidence("e1", code="RA_MECHANISM", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    rows[0]["intervention_or_variant"] = "general inhibitor treatment"
    rows[1]["intervention_or_variant"] = None
    result = evaluate(rows)

    assert result["disease_grade"] == "D3"
    assert result["stage_status"] == "FAIL"


def test_incomplete_search_never_becomes_d3() -> None:
    row = evidence("e1", code="EXPRESSION_ONLY")
    result = evaluate(
        [row], search_complete=False, total_hits=31, reviewed_hits=30
    )

    assert result["disease_grade"] is None
    assert result["stage_status"] == "PENDING_REVIEW"
    assert result["primary_reason_code"] == "SEARCH_SCOPE_INCOMPLETE"
    assert result["provisional_pass"] is False


def test_incomplete_search_can_stop_only_after_sufficient_support_is_recorded() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    result = evaluate(
        [row], search_complete=True, total_hits=100, reviewed_hits=30,
        evidence_sufficient_stop=True,
    )

    assert result["disease_grade"] == "D1"
    assert result["provisional_pass"] is True


def test_unconfirmed_abstract_or_unresolved_identity_is_pending_not_d3() -> None:
    abstract = evidence("e1", code="CLINICAL_TARGET", document_level="ABSTRACT")
    identity = evidence("e2", code="RA_MODEL_PERTURBATION", pmid="200002", target_ok=False)

    result_abstract = evaluate([abstract])
    result_identity = evaluate([identity])

    assert result_abstract["stage_status"] == "PENDING_REVIEW"
    assert result_abstract["primary_reason_code"] == "EVIDENCE_REVIEW_PENDING"
    assert result_identity["stage_status"] == "PENDING_REVIEW"
    assert result_identity["primary_reason_code"] == "EVIDENCE_REVIEW_PENDING"


def test_retracted_record_never_contributes_a_support_cluster() -> None:
    row = evidence("e1", code="RA_MODEL_PERTURBATION", review_status="RETRACTED")
    result = evaluate([row])

    assert result["disease_grade"] == "D3"
    assert result["independent_study_count"] == 0


def test_duplicate_evidence_id_and_missing_minimum_field_are_contract_errors() -> None:
    row = evidence("e1")
    with pytest.raises(DiseaseEvidenceContractError):
        normalize_disease_evidence([row, row])

    incomplete = evidence("e2")
    del incomplete["evidence_locator"]
    with pytest.raises(DiseaseEvidenceContractError):
        normalize_disease_evidence([incomplete])



def test_d1_human_evidence_codes_require_human_species_even_after_confirmation() -> None:
    for code in ("CLINICAL_TARGET", "HUMAN_GENETIC_FUNCTIONAL", "RA_HUMAN_PERTURBATION"):
        row = evidence("e1", code=code)
        row["species"] = "Mus musculus"
        row["review_status"] = "HUMAN_CONFIRMED"
        row["reviewer_id"] = "PI-001"
        row["reviewed_at"] = "2026-12-13T08:00:00Z"
        row["review_reason"] = "Verified species and evidence context."
        result = evaluate([row])
        assert result["disease_grade"] == "D3"
        assert result["stage_status"] == "FAIL"


def test_human_confirmed_evidence_requires_an_explicit_utc_timestamp() -> None:
    row = evidence("e1", review_status="HUMAN_CONFIRMED")
    row["reviewer_id"] = "PI-001"
    row["reviewed_at"] = "2026-12-13T08:00:00"
    row["review_reason"] = "Reviewed source evidence."
    with pytest.raises(DiseaseEvidenceContractError):
        normalize_disease_evidence([row])


def test_ai_cannot_mark_an_evidence_record_human_confirmed() -> None:
    row = evidence("e1", review_status="HUMAN_CONFIRMED")
    row["reviewer_id"] = "AI reviewer"
    row["reviewed_at"] = "2026-12-13T08:00:00Z"
    row["review_reason"] = "Attempted automated confirmation."
    with pytest.raises(DiseaseEvidenceContractError):
        normalize_disease_evidence([row])


def test_sufficient_evidence_cannot_bypass_unreviewed_database_anchored_sources() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    pending = evaluate_provisional_disease_evidence(
        "UP:P12345", [row], search_complete=True, total_hits=100, reviewed_hits=30,
        evidence_sufficient_stop=True, anchored_source_record_ids=["anchored-1"],
        reviewed_source_record_ids=[],
    )
    assert pending["stage_status"] == "PENDING_REVIEW"
    assert pending["primary_reason_code"] == "SEARCH_SCOPE_INCOMPLETE"
    assert pending["missing_anchored_source_record_ids"] == ["anchored-1"]

    passed = evaluate_provisional_disease_evidence(
        "UP:P12345", [row], search_complete=True, total_hits=100, reviewed_hits=30,
        evidence_sufficient_stop=True, anchored_source_record_ids=["anchored-1"],
        reviewed_source_record_ids=["anchored-1"],
    )
    assert passed["provisional_pass"] is True
    assert passed["evidence_sufficient_stop"] is True


def test_s2_search_status_rejects_string_booleans_instead_of_coercing_them() -> None:
    candidate = {"target_id": "UP:P12345", "taxon_id": 9606, "stage_status": "PASS"}
    with pytest.raises(DiseaseEvidenceContractError):
        evaluate_s2_candidates(
            [candidate], [],
            search_status_by_target={"UP:P12345": {"search_complete": "false"}},
            config={"disease": {"primary_id": "MONDO_0008383", "allowed_subtype_ids": []}},
        )


def test_literature_batches_continue_until_all_database_anchored_hits_are_reviewed() -> None:
    hits = [
        {"pmid": f"{index:04d}", "publication_date": "2025-01-01", "source_record_id": f"src-{index}"}
        for index in range(1, 41)
    ]
    batches = build_literature_batches(
        hits, batch_size=30, evidence_sufficient_stop_at=32,
        anchored_source_record_ids=["src-40"],
    )
    assert [len(batch["hits"]) for batch in batches] == [30, 10]
    assert batches[-1]["end_hit_1based"] == 40
    assert batches[-1]["evidence_sufficient_stop"] is True
    assert batches[-1]["all_database_anchored_sources_reviewed"] is True
    assert batches[-1]["hits"][-1]["database_anchored"] is True

    with pytest.raises(DiseaseEvidenceContractError):
        build_literature_batches(hits, anchored_source_record_ids=["missing-source"])


def test_query_rejects_bare_ra_and_short_ambiguous_symbols() -> None:
    query = build_literature_query(
        "TNF",
        verified_protein_full_name="Tumor necrosis factor",
        explicit_aliases=["TNF-alpha"],
        approved_ra_synonyms=["rheumatoid arthritis", "seropositive rheumatoid arthritis"],
    )
    assert '"rheumatoid arthritis"' in query
    assert '"TNF"' in query
    assert '"RA"' not in query
    with pytest.raises(DiseaseEvidenceContractError):
        build_literature_query("RA")
    with pytest.raises(DiseaseEvidenceContractError):
        build_literature_query("IL")
    with pytest.raises(DiseaseEvidenceContractError):
        build_literature_query("TNF", approved_ra_synonyms=["RA"])


def test_literature_hits_sort_by_date_desc_then_pmid_asc() -> None:
    hits = [
        {"pmid": "300", "publication_date": "2024-01-01"},
        {"pmid": "200", "publication_date": "2025-02-01"},
        {"pmid": "100", "publication_date": "2025-02-01"},
        {"pmid": "050", "publication_date": None},
    ]
    assert [item["pmid"] for item in sort_literature_hits(hits)] == ["100", "200", "300", "050"]


def test_literature_batch_boundaries_are_30_and_stop_at_the_sufficient_hit() -> None:
    hits = [
        {"pmid": str(1000 + index), "publication_date": f"2025-{(index // 28) + 1:02d}-01"}
        for index in range(65)
    ]
    batches = build_literature_batches(hits, batch_size=30, evidence_sufficient_stop_at=32)

    assert [len(batch["hits"]) for batch in batches] == [30, 2]
    assert batches[0]["next_batch_required"] is True
    assert batches[1]["evidence_sufficient_stop"] is True
    assert batches[1]["end_hit_1based"] == 32
    assert len(build_literature_batches(hits, batch_size=30)) == 3


def test_review_queue_exports_all_shortlist_and_seeded_max_10_per_exclusion_stratum(tmp_path) -> None:
    shortlist_evidence = evidence("e-short", code="CLINICAL_TARGET")
    shortlist_decision = evaluate([shortlist_evidence])
    excluded_decisions = []
    excluded_evidence = []
    for index in range(25):
        target_id = f"UP:X{index:05d}"
        row = evidence(
            f"e-{index}", code="EXPRESSION_ONLY", pmid=str(500000 + index), target_id=target_id
        )
        excluded_evidence.append(row)
        decision = evaluate_provisional_disease_evidence(
            target_id, [row], search_complete=True, total_hits=1, reviewed_hits=1
        )
        decision["failure_stage"] = "S2_DISEASE_EVIDENCE"
        excluded_decisions.append(decision)

    result1 = export_human_review_queues(
        [shortlist_decision, *excluded_decisions],
        [shortlist_evidence, *excluded_evidence],
        shortlist_target_ids=["UP:P12345"],
        output_dir=tmp_path,
    )
    result2 = export_human_review_queues(
        [shortlist_decision, *excluded_decisions],
        [shortlist_evidence, *excluded_evidence],
        shortlist_target_ids=["UP:P12345"],
    )

    assert len(result1["s2_shortlist_100pct_review"]) == 1
    assert len(result1["s2_exclusion_audit_seed20261211"]) == 10
    assert result1["s2_exclusion_audit_seed20261211"] == result2["s2_exclusion_audit_seed20261211"]
    assert all("evidence_ids" in row for row in result1["s2_exclusion_audit_seed20261211"])
    assert (tmp_path / "review_queues" / "s2_shortlist_100pct_review.jsonl").is_file()
    assert (tmp_path / "review_queues" / "s2_exclusion_audit_seed20261211.jsonl").is_file()


def test_disease_outputs_refuse_to_write_inside_the_source_repository(tmp_path) -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    decision = evaluate([row])
    repository_root = Path(__file__).resolve().parents[1]

    with pytest.raises(ReadOnlyBoundaryError):
        write_disease_evidence_outputs(repository_root / "forbidden-run", [row], [decision])

    with pytest.raises(ReadOnlyBoundaryError):
        export_human_review_queues(
            [decision], [row], shortlist_target_ids=["UP:P12345"],
            output_dir=repository_root / "forbidden-review-queues",
        )

    allowed = write_disease_evidence_outputs(tmp_path / "runtime", [row], [decision])
    assert allowed["disease_evidence"].is_file()


def _target_review(evidence_rows: list[dict], decision: str = "APPROVE") -> dict:
    ordered = sorted(evidence_rows, key=lambda item: item["evidence_id"])
    evidence_hash = compute_evidence_hash(ordered)
    row = {
        "decision_id": "review-001",
        "target_id": "UP:P12345",
        "evidence_id": None,
        "evidence_hash": evidence_hash,
        "decision": decision,
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T08:00:00Z",
        "review_reason": "Reviewed the cited source records and confirmed the target-level RA evidence.",
        "supporting_evidence_ids": [item["evidence_id"] for item in ordered] if decision == "APPROVE" else [],
    }
    return seal_curation_decision(row)


def test_final_review_requires_allowlisted_human_and_evidence_hash() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    provisional = evaluate([row])
    review = _target_review([row])
    result = apply_human_final_reviews(
        [row], [provisional], [review], shortlist_target_ids=["UP:P12345"],
        approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
    )
    final = result["disease_decisions"][0]

    assert final["stage_status"] == "PASS"
    assert final["final_review_status"] == "FINAL_APPROVED"
    assert final["disease_grade"] == "D1"
    assert result["disease_evidence"][0]["review_status"] == "HUMAN_CONFIRMED"

    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [review], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=[], config=TEST_CONFIG,
        )


def test_ai_self_signing_stale_hash_and_missing_final_review_are_rejected() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    provisional = evaluate([row])
    ai_review = _target_review([row])
    ai_review["reviewer_id"] = "Codex"
    ai_review = seal_curation_decision({key: value for key, value in ai_review.items() if key != "signature_hash"})
    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [ai_review], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=["Codex"], config=TEST_CONFIG,
        )

    stale = dict(_target_review([row]))
    stale["evidence_hash"] = "0" * 64
    stale = seal_curation_decision({key: value for key, value in stale.items() if key != "signature_hash"})
    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [stale], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
        )

    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
        )



def test_doi_links_cross_source_records_without_pmid_and_cluster_key_priority() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="123456", doi="https://doi.org/10.1000/ABC", source="db-a"),
        evidence("e2", code="RA_MECHANISM", pmid=None, doi="doi:10.1000/abc", source="db-b"),
    ]
    clusters = build_study_clusters(rows)

    assert len(clusters) == 1
    assert clusters[0]["cluster_key"] == "PMID:123456"
    assert clusters[0]["source_record_ids"] == ["db-a", "db-b"]
    assert clusters[0]["linked_cohort"] is False


def test_search_sufficient_stop_does_not_override_incomplete_retrieval() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    result = evaluate(
        [row], search_complete=False, total_hits=100, reviewed_hits=30,
        evidence_sufficient_stop=True,
    )
    assert result["stage_status"] == "PENDING_REVIEW"
    assert result["primary_reason_code"] == "SEARCH_SCOPE_INCOMPLETE"


def test_human_genetic_functional_colocalization_can_support_d1() -> None:
    row = evidence(
        "e1", code="HUMAN_GENETIC_FUNCTIONAL", gene_mapping_method="COLOCALIZATION"
    )
    result = evaluate([row])
    assert result["disease_grade"] == "D1"
    assert result["provisional_pass"] is True


def test_human_genetic_nearest_or_reported_gene_only_mapping_cannot_satisfy_d1() -> None:
    for mapping in ("nearest_gene", "GWAS_REPORTED_GENE"):
        row = evidence("e1", code="HUMAN_GENETIC_FUNCTIONAL", gene_mapping_method=mapping)
        result = evaluate([row])
        assert result["disease_grade"] == "D3"
        assert result["stage_status"] == "FAIL"


def test_disease_evidence_output_is_cluster_annotated_and_hash_checked(tmp_path) -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="123456", source="db-a"),
        evidence("e2", code="RA_MECHANISM", pmid="123456", source="db-b"),
    ]
    decision = evaluate(rows)
    paths = write_disease_evidence_outputs(tmp_path, rows, [decision])
    stored = [__import__("json").loads(line) for line in paths["disease_evidence"].read_text().splitlines()]

    assert paths["disease_decisions"].is_file()
    assert all(row["study_cluster_key"] == "PMID:123456" for row in stored)
    assert all(row["cluster_source_record_ids"] == ["db-a", "db-b"] for row in stored)

    stale = dict(decision)
    stale["evidence_hash"] = "f" * 64
    with pytest.raises(DiseaseEvidenceContractError):
        write_disease_evidence_outputs(tmp_path / "bad", rows, [stale])


def test_d2_final_human_review_preserves_two_independent_clusters() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    provisional = evaluate(rows)
    review = _target_review(rows)
    result = apply_human_final_reviews(
        rows, [provisional], [review], shortlist_target_ids=["UP:P12345"],
        approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
    )

    assert result["disease_decisions"][0]["disease_grade"] == "D2"
    assert result["disease_decisions"][0]["final_review_status"] == "FINAL_APPROVED"
    assert {row["review_status"] for row in result["disease_evidence"]} == {"HUMAN_CONFIRMED"}


def test_curation_payload_tampering_breaks_signature_checksum() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    provisional = evaluate([row])
    review = _target_review([row])
    review["review_reason"] = "Tampered after sealing."
    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [review], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
        )


def test_target_approval_cannot_override_evidence_level_request_for_more_evidence() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    provisional = evaluate([row])
    target_review = _target_review([row])
    evidence_review = {
        "decision_id": "review-evidence-001",
        "target_id": "UP:P12345",
        "evidence_id": "e1",
        "evidence_hash": compute_evidence_hash([row]),
        "decision": "REQUEST_MORE_EVIDENCE",
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T08:00:00Z",
        "review_reason": "The source requires additional verification.",
    }
    evidence_review = seal_curation_decision(evidence_review)

    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [target_review, evidence_review],
            shortlist_target_ids=["UP:P12345"], approved_human_reviewer_ids=["PI-001"],
            config=TEST_CONFIG,
        )


def test_d2_model_perturbation_with_unknown_model_material_is_pending() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    rows[0]["model_or_patient_material"] = "unknown"
    result = evaluate(rows)

    assert result["disease_grade"] is None
    assert result["stage_status"] == "PENDING_REVIEW"
    assert result["primary_reason_code"] == "EVIDENCE_REVIEW_PENDING"


def test_human_genetic_functional_prediction_does_not_support_d1() -> None:
    row = evidence(
        "e1", code="HUMAN_GENETIC_FUNCTIONAL", gene_mapping_method="functional prediction"
    )
    result = evaluate([row])

    assert result["disease_grade"] == "D3"
    assert result["stage_status"] == "FAIL"


def test_target_specific_intervention_flag_requires_a_boolean() -> None:
    row = evidence("e1", code="RA_MECHANISM")
    row["target_specific_intervention"] = "true"

    with pytest.raises(DiseaseEvidenceContractError):
        normalize_disease_evidence([row])


def test_curation_reviewer_allowlist_rejects_a_string_argument() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    provisional = evaluate([row])
    review = _target_review([row])

    with pytest.raises(CurationSignatureError):
        apply_human_final_reviews(
            [row], [provisional], [review], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids="PI-001", config=TEST_CONFIG,
        )


def test_s2_candidate_engine_requires_frozen_disease_scope_and_rejects_off_scope_evidence() -> None:
    candidate = {"target_id": "UP:P12345", "taxon_id": 9606, "stage_status": "PASS"}
    row = evidence("e1", code="CLINICAL_TARGET")
    row["disease_id"] = "MONDO_0000001"

    with pytest.raises(DiseaseEvidenceContractError, match="outside the frozen RA scope"):
        evaluate_s2_candidates(
            [candidate], [row],
            search_status_by_target={
                "UP:P12345": {"search_complete": True, "total_hits": 1, "reviewed_hits": 1}
            },
            config={"disease": {"primary_id": "MONDO_0008383", "allowed_subtype_ids": []}},
        )


def test_human_approval_recomputes_independent_cluster_count_for_selected_evidence() -> None:
    rows = [
        evidence("e1", code="CLINICAL_TARGET", pmid="111111", cluster="study-a"),
        evidence("e2", code="CLINICAL_TARGET", pmid="222222", cluster="study-b"),
    ]
    provisional = evaluate(rows)
    review = _target_review(rows)
    review["supporting_evidence_ids"] = ["e1"]
    review = seal_curation_decision({key: value for key, value in review.items() if key != "signature_hash"})
    result = apply_human_final_reviews(
        rows, [provisional], [review], shortlist_target_ids=["UP:P12345"],
        approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
    )

    final = result["disease_decisions"][0]
    assert provisional["independent_study_count"] == 2
    assert final["independent_study_count"] == 1
    assert final["supporting_evidence_ids"] == ["e1"]


def test_final_review_rejects_stale_provisional_decision_hash() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    provisional = evaluate([row])
    provisional["evidence_hash"] = "0" * 64
    review = _target_review([row])

    with pytest.raises(DiseaseEvidenceContractError, match="Provisional decision evidence_hash is stale"):
        apply_human_final_reviews(
            [row], [provisional], [review], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
        )


def test_final_review_rechecks_approved_evidence_against_frozen_disease_scope() -> None:
    row = evidence("e1", code="CLINICAL_TARGET")
    row["disease_id"] = "MONDO_0000001"
    provisional = evaluate([row])
    review = _target_review([row])

    with pytest.raises(DiseaseEvidenceContractError, match="outside the frozen RA scope"):
        apply_human_final_reviews(
            [row], [provisional], [review], shortlist_target_ids=["UP:P12345"],
            approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
        )


def test_d2_requires_two_clusters_supporting_the_same_ra_mechanism_scope() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    rows[1]["causal_claim_scope"] = "a distinct and unrelated RA mechanism"
    result = evaluate(rows)

    assert result["disease_grade"] == "D3"
    assert result["stage_status"] == "FAIL"


def test_d2_mechanism_scope_normalization_ignores_case_and_punctuation() -> None:
    rows = [
        evidence("e1", code="RA_MODEL_PERTURBATION", pmid="111111", cluster="study-a"),
        evidence("e2", code="RA_MECHANISM", pmid="222222", cluster="study-b"),
    ]
    rows[1]["causal_claim_scope"] = "MECHANISTIC ASSOCIATION IN THE STATED MODEL!"
    result = evaluate(rows)

    assert result["disease_grade"] == "D2"
    assert "D2_SAME_CAUSAL_CLAIM_SCOPE" in result["matched_rules"]


def test_exclusion_audit_decisions_are_preserved_without_promoting_targets() -> None:
    row = evidence("e1", code="EXPRESSION_ONLY")
    provisional = evaluate([row])
    audit_review = {
        "decision_id": "audit-001",
        "target_id": "UP:P12345",
        "evidence_id": None,
        "evidence_hash": compute_evidence_hash([row]),
        "decision": "REJECT",
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T08:00:00Z",
        "review_reason": "Confirmed that the reviewed evidence remains indirect and does not meet D1/D2.",
        "supporting_evidence_ids": [],
    }
    audit_review = seal_curation_decision(audit_review)

    result = apply_human_final_reviews(
        [row], [provisional], [audit_review], shortlist_target_ids=[],
        exclusion_audit_target_ids=["UP:P12345"],
        approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
    )
    final = result["disease_decisions"][0]

    assert final["stage_status"] == "FAIL"
    assert final["disease_grade"] == "D3"
    assert final["audit_review_status"] == "EXCLUSION_CONFIRMED"
    assert final["audit_review_id"] == "audit-001"


def test_exclusion_audit_approval_is_recorded_as_reassessment_not_release() -> None:
    row = evidence("e1", code="EXPRESSION_ONLY")
    provisional = evaluate([row])
    audit_review = {
        "decision_id": "audit-002",
        "target_id": "UP:P12345",
        "evidence_id": None,
        "evidence_hash": compute_evidence_hash([row]),
        "decision": "APPROVE",
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T08:00:00Z",
        "review_reason": "This record should be reassessed for disease relevance.",
        "supporting_evidence_ids": ["e1"],
    }
    audit_review = seal_curation_decision(audit_review)

    result = apply_human_final_reviews(
        [row], [provisional], [audit_review], shortlist_target_ids=[],
        exclusion_audit_target_ids=["UP:P12345"],
        approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
    )
    final = result["disease_decisions"][0]

    assert final["stage_status"] == "FAIL"
    assert final["disease_grade"] == "D3"
    assert final["audit_review_status"] == "AUDIT_APPROVED_REQUIRES_REASSESSMENT"
    assert final["final_review_status"] == "NOT_REQUIRED"


def test_exclusion_audit_review_requires_explicit_sample_membership() -> None:
    row = evidence("e1", code="EXPRESSION_ONLY")
    provisional = evaluate([row])
    audit_review = {
        "decision_id": "audit-003",
        "target_id": "UP:P12345",
        "evidence_id": None,
        "evidence_hash": compute_evidence_hash([row]),
        "decision": "REJECT",
        "reviewer_id": "PI-001",
        "reviewer_profile": "human",
        "reviewed_at": "2026-12-13T08:00:00Z",
        "review_reason": "Confirmed exclusion.",
        "supporting_evidence_ids": [],
    }
    audit_review = seal_curation_decision(audit_review)

    with pytest.raises(CurationSignatureError, match="outside the shortlist and exclusion-audit sample"):
        apply_human_final_reviews(
            [row], [provisional], [audit_review], shortlist_target_ids=[],
            approved_human_reviewer_ids=["PI-001"], config=TEST_CONFIG,
        )
