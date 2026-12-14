from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from common.hashing import ContractError
from ra_target_selection.chemistry import (
    ChemistryContractError,
    convert_concentration_to_nm,
    process_chemistry_records,
    write_chemistry_outputs,
)
from ra_target_selection.errors import ReadOnlyBoundaryError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((PROJECT_ROOT / "configs" / "selection_config.yaml").read_text(encoding="utf-8"))


def fp2_ok(smiles: str) -> tuple[bool, str]:
    return True, hashlib.sha256(smiles.encode("utf-8")).hexdigest()


def make_row(
    *,
    activity_id: str = "ACT-1",
    parent: int = 1,
    molecule: int | None = None,
    smiles: str = "CCO",
    value: float = 100.0,
    unit: str = "nM",
    endpoint: str = "Ki",
    relation: str = "=",
    assay_id: str = "ASSAY-1",
    document_id: str | None = "DOC-1",
    assay_type: str = "B",
    target_id: str = "UP:P12345",
    target_type: str = "SINGLE PROTEIN",
    target_taxon_id: int = 9606,
    components: list[str] | None = None,
    confidence: int = 9,
    binding_scope: str = "TARGET_ONLY_SITE_UNKNOWN",
    **overrides,
) -> dict:
    row = {
        "activity_id": activity_id,
        "target_id": target_id,
        "target_type": target_type,
        "target_taxon_id": target_taxon_id,
        "target_component_accessions": components or [target_id.removeprefix("UP:")],
        "confidence_score": confidence,
        "target_relation": "DIRECT",
        "assay_type": assay_type,
        "assay_id": assay_id,
        "standard_type": endpoint,
        "standard_relation": relation,
        "standard_value": value,
        "standard_units": unit,
        "data_validity_comment": None,
        "molecule_chembl_id": f"CHEMBL{(molecule or parent + 10000):05d}",
        "parent_chembl_id": f"CHEMBL{parent:05d}",
        "parent_smiles": smiles,
        "document_chembl_id": document_id,
        "comparable_condition": "condition-a",
        "binding_scope": binding_scope,
        "protein_symbol": "TEST",
        "organism_symbol": "Homo_sapiens",
        "activity_comment": None,
        "activity_classification": None,
        "is_polymer": False,
        "is_peptide": False,
    }
    row.update(overrides)
    return row


def run(rows: list[dict], *, validator=fp2_ok):
    return process_chemistry_records(rows, config=CONFIG, fp2_validator=validator)


def summary_for(result, target_id: str = "UP:P12345") -> dict:
    return next(row for row in result.chemistry_summary if row["target_id"] == target_id)


def compound_for(result, parent_inchikey: str) -> dict:
    return next(row for row in result.reference_compounds if row["parent_inchikey"] == parent_inchikey)


def test_concentration_conversion_uses_only_the_frozen_molar_whitelist() -> None:
    assert convert_concentration_to_nm(1, "M") == pytest.approx(1_000_000_000)
    assert convert_concentration_to_nm(1, "mM") == pytest.approx(1_000_000)
    assert convert_concentration_to_nm(10, "uM") == pytest.approx(10_000)
    assert convert_concentration_to_nm(10, "µM") == pytest.approx(10_000)
    assert convert_concentration_to_nm(10000, "nM") == pytest.approx(10000)
    assert convert_concentration_to_nm(10000, "pM") == pytest.approx(10)
    with pytest.raises(ChemistryContractError):
        convert_concentration_to_nm(1, "ug/mL")
    with pytest.raises(ChemistryContractError):
        convert_concentration_to_nm(float("nan"), "nM")


def test_missing_join_contract_field_fails_closed() -> None:
    row = make_row()
    del row["confidence_score"]
    with pytest.raises(ContractError):
        run([row])


def test_fractional_taxon_and_confidence_values_are_not_truncated_to_valid_integers() -> None:
    with pytest.raises(ContractError):
        run([make_row(target_taxon_id=9606.5)])
    with pytest.raises(ContractError):
        run([make_row(confidence=9.5)])


def test_boolean_concentration_is_not_coerced_to_one_nanomolar() -> None:
    result = run([make_row(value=True)])
    assert "INVALID_VALUE" in result.activity_records[0]["reason_codes"]
    assert summary_for(result)["n_active_unique_fp_ready"] == 0


def test_non_single_protein_or_non_unique_component_never_maps_to_a_target() -> None:
    complex_row = make_row(target_type="PROTEIN COMPLEX", components=["P12345", "Q11111"])
    multi_component_row = make_row(
        activity_id="ACT-2", parent=2, components=["P12345", "Q11111"]
    )
    result = run([complex_row, multi_component_row])
    assert summary_for(result)["n_parent_molecules"] == 0
    assert all("NO_DIRECT_TARGET_MAPPING" in row["reason_codes"] for row in result.activity_records)


def test_low_confidence_or_non_direct_target_relation_is_excluded() -> None:
    low_confidence = make_row(confidence=8)
    propagated = make_row(activity_id="ACT-2", parent=2, target_relation="INDIRECT")
    result = run([low_confidence, propagated])
    assert summary_for(result)["n_active_unique_fp_ready"] == 0
    assert "ACTIVITY_MAPPING_AMBIGUOUS" in result.activity_records[0]["reason_codes"]
    assert "NO_DIRECT_TARGET_MAPPING" in result.activity_records[1]["reason_codes"]


def test_functional_assays_are_diagnostic_only_and_never_provisioned() -> None:
    result = run([make_row(assay_type="F")])
    summary = summary_for(result)
    assert summary["n_f_assay_diagnostic"] == 1
    assert summary["n_active_unique_fp_ready"] == 0
    assert "DIAGNOSTIC_ONLY_F_ASSAY" in result.activity_records[0]["reason_codes"]
    assert result.provisioned_compounds_by_target["UP:P12345"] == ()


def test_endpoint_relation_and_mass_units_are_independently_rejected() -> None:
    rows = [
        make_row(activity_id="ACT-1", parent=1, relation="<"),
        make_row(activity_id="ACT-2", parent=2, endpoint="EC50"),
        make_row(activity_id="ACT-3", parent=3, unit="ug/mL"),
        make_row(activity_id="ACT-4", parent=4, unit="µg/mL"),
    ]
    result = run(rows)
    assert summary_for(result)["n_active_unique_fp_ready"] == 0
    assert "NON_EQUAL_RELATION" in result.activity_records[0]["reason_codes"]
    assert "ENDPOINT_NOT_SUPPORTED" in result.activity_records[1]["reason_codes"]
    assert "UNIT_NOT_ALLOWED" in result.activity_records[2]["reason_codes"]
    assert "UNIT_NOT_ALLOWED" in result.activity_records[3]["reason_codes"]


def test_t06_sixteen_activity_rows_collapse_to_twelve_unique_parent_molecules() -> None:
    smiles = [
        "CCO", "CCC", "CCCC", "CCCCC", "c1ccccc1", "Cc1ccccc1",
        "CC(=O)O", "CC(=O)C", "CCN", "CCCN", "CCOC", "CCCOC",
    ]
    rows = [
        make_row(activity_id=f"ACT-{index + 1}", parent=index + 1, smiles=smile)
        for index, smile in enumerate(smiles)
    ]
    for index in range(4):
        rows.append(
            make_row(
                activity_id=f"ACT-DUP-{index + 1}",
                parent=index + 1,
                molecule=20000 + index,
                smiles=smiles[index],
                document_id=f"DOC-DUP-{index + 1}",
                assay_id=f"ASSAY-DUP-{index + 1}",
            )
        )
    result = run(rows)
    summary = summary_for(result)
    assert summary["n_activity_records"] == 16
    assert summary["n_parent_molecules"] == 12
    assert summary["n_active_unique"] == 12
    assert summary["n_active_unique_fp_ready"] == 12
    assert summary["stage_status"] == "FAIL"
    assert summary["primary_reason_code"] == "LIGAND_COUNT_BELOW_THRESHOLD"


def test_t07_one_unresolved_same_endpoint_conflict_reduces_fifteen_to_fourteen() -> None:
    rows = [
        make_row(activity_id=f"ACT-{index}", parent=index, smiles="C" * (index + 2), value=100)
        for index in range(1, 16)
    ]
    rows.append(
        make_row(
            activity_id="ACT-CONFLICT",
            parent=1,
            molecule=30001,
            smiles="CCC",
            value=15000,
            assay_id="ASSAY-2",
            document_id="DOC-2",
        )
    )
    result = run(rows)
    summary = summary_for(result)
    assert summary["n_active_unique"] == 14
    assert summary["n_active_unique_fp_ready"] == 14
    assert summary["primary_reason_code"] == "LIGAND_COUNT_BELOW_THRESHOLD"
    conflicted = next(row for row in result.reference_compounds if row["parent_chembl_id"] == "CHEMBL00001")
    assert "ACTIVITY_CONFLICT" in conflicted["reason_codes"]


def test_t08_activity_threshold_and_exact_unit_boundaries_are_preserved() -> None:
    rows = [
        make_row(activity_id="ACT-1", parent=1, smiles="CCO", value=10, unit="uM"),
        make_row(activity_id="ACT-2", parent=2, smiles="CCC", value=10000, unit="nM"),
        make_row(activity_id="ACT-3", parent=3, smiles="CCCC", value=10000, unit="pM"),
        make_row(activity_id="ACT-4", parent=4, smiles="CCCCC", value=10000.01, unit="nM"),
        make_row(activity_id="ACT-5", parent=5, smiles="CCN", value=1, unit="ug/mL"),
    ]
    result = run(rows)
    values = {row["activity_id"]: row["value_nM"] for row in result.activity_records}
    assert values["ACT-1"] == pytest.approx(10000)
    assert values["ACT-2"] == pytest.approx(10000)
    assert values["ACT-3"] == pytest.approx(10)
    assert values["ACT-4"] == pytest.approx(10000.01)
    assert values["ACT-5"] is None
    assert summary_for(result)["n_active_unique_fp_ready"] == 3


def test_t09_censored_endpoint_and_functional_assay_keep_distinct_diagnostics() -> None:
    rows = [
        make_row(activity_id="ACT-1", parent=1, relation="<"),
        make_row(activity_id="ACT-2", parent=2, endpoint="EC50"),
        make_row(activity_id="ACT-3", parent=3, assay_type="F"),
    ]
    result = run(rows)
    summary = summary_for(result)
    assert summary["n_f_assay_diagnostic"] == 1
    assert summary["n_active_unique_fp_ready"] == 0
    assert "NON_EQUAL_RELATION" in result.activity_records[0]["reason_codes"]
    assert "ENDPOINT_NOT_SUPPORTED" in result.activity_records[1]["reason_codes"]
    assert "DIAGNOSTIC_ONLY_F_ASSAY" in result.activity_records[2]["reason_codes"]


def test_t10_complex_associations_are_not_duplicated_across_subunits() -> None:
    row = make_row(
        target_type="PROTEIN COMPLEX",
        components=["P12345", "Q11111", "O22222"],
    )
    result = run([row])
    assert summary_for(result)["n_active_unique_fp_ready"] == 0
    assert "NO_DIRECT_TARGET_MAPPING" in result.activity_records[0]["reason_codes"]


def test_t11_fp2_failure_does_not_count_toward_the_fifteen_compound_gate() -> None:
    rows = [
        make_row(activity_id=f"ACT-{index}", parent=index, smiles="CCO" if index == 1 else "C" * (index + 2))
        for index in range(1, 16)
    ]

    def one_fp_failure(smiles: str) -> tuple[bool, str | None]:
        if smiles == "CCO":
            return False, None
        return fp2_ok(smiles)

    result = run(rows, validator=one_fp_failure)
    summary = summary_for(result)
    assert summary["n_active_unique"] == 15
    assert summary["n_active_unique_fp_ready"] == 14
    sensitivity = result.chemistry_sensitivity[0]
    assert sensitivity["passes_10"] is True
    assert sensitivity["passes_15"] is False
    assert sensitivity["passes_20"] is False
    assert sensitivity["ki_kd_passes_10"] is True
    assert sensitivity["ki_kd_passes_15"] is False
    assert sensitivity["ki_kd_passes_20"] is False
    failed = next(row for row in result.reference_compounds if row["parent_chembl_id"] == "CHEMBL00001")
    assert "FP_GENERATION_FAILED" in failed["reason_codes"]


def test_full_standard_inchikey_preserves_distinct_stereoisomers() -> None:
    rows = [
        make_row(activity_id="ACT-R", parent=1, smiles="N[C@@H](C)C(=O)O"),
        make_row(activity_id="ACT-S", parent=2, smiles="N[C@H](C)C(=O)O"),
    ]
    result = run(rows)
    assert len(result.reference_compounds) == 2
    assert len({row["parent_inchikey"] for row in result.reference_compounds}) == 2
    assert all(len(row["parent_inchikey"]) > 14 for row in result.reference_compounds)


def test_same_endpoint_pactivity_is_median_aggregated_without_cross_endpoint_averaging() -> None:
    rows = [
        make_row(activity_id="ACT-KI-1", parent=1, value=10, endpoint="Ki"),
        make_row(activity_id="ACT-KI-2", parent=1, molecule=20001, value=100, endpoint="Ki"),
        make_row(activity_id="ACT-IC50", parent=1, molecule=20002, value=1000, endpoint="IC50", assay_id="ASSAY-IC50"),
    ]
    result = run(rows)
    compound = result.reference_compounds[0]
    assert compound["endpoint_pactivity_medians"]["Ki"] == pytest.approx(7.5)
    assert compound["endpoint_pactivity_medians"]["IC50"] == pytest.approx(6.0)
    assert "Ki" in compound["endpoint_pactivity_medians"]
    assert "IC50" in compound["endpoint_pactivity_medians"]


def test_cross_endpoint_shift_retains_higher_priority_ki_or_kd_activity() -> None:
    rows = [
        make_row(activity_id="ACT-KI", parent=1, value=50, endpoint="Ki"),
        make_row(activity_id="ACT-IC50", parent=1, molecule=20001, value=25000, endpoint="IC50", assay_id="ASSAY-IC50"),
    ]
    result = run(rows)
    compound = result.reference_compounds[0]
    assert "CROSS_ENDPOINT_SHIFT" in compound["reason_codes"]
    assert summary_for(result)["n_cross_endpoint_shift"] == 1
    assert summary_for(result)["n_active_unique_fp_ready"] == 1


def test_cross_endpoint_reverse_shift_is_an_activity_conflict() -> None:
    rows = [
        make_row(activity_id="ACT-KI", parent=1, value=25000, endpoint="Ki"),
        make_row(activity_id="ACT-IC50", parent=1, molecule=20001, value=50, endpoint="IC50", assay_id="ASSAY-IC50"),
    ]
    result = run(rows)
    compound = result.reference_compounds[0]
    assert "ACTIVITY_CONFLICT" in compound["reason_codes"]
    assert summary_for(result)["n_active_unique_fp_ready"] == 0


def test_explicit_inactive_annotation_conflicts_with_active_numeric_measurement() -> None:
    row = make_row(activity_classification="INACTIVE", value=50)
    result = run([row])
    assert "ACTIVITY_CONFLICT" in result.reference_compounds[0]["reason_codes"]
    assert summary_for(result)["n_active_unique_fp_ready"] == 0


def test_explicit_high_threshold_inactive_records_are_audit_only() -> None:
    rows = [
        make_row(activity_id="ACT-EQ", parent=1, value=50000, relation="="),
        make_row(activity_id="ACT-GT", parent=2, value=50000, relation=">"),
        make_row(activity_id="ACT-GE", parent=3, value=50000, relation=">="),
    ]
    result = run(rows)
    assert len(result.inactive_audit_records) == 3
    assert summary_for(result)["n_active_unique_fp_ready"] == 0
    assert all("INACTIVE_AUDIT_ONLY" in row["reason_codes"] for row in result.inactive_audit_records)
    assert result.provisioned_compounds_by_target["UP:P12345"] == ()


def test_c09_rejects_inorganic_heavy_metal_peptide_and_overweight_structures() -> None:
    peptide = "NCC(=O)" + "NCC(=O)" * 11 + "O"
    rows = [
        make_row(activity_id="ACT-NA", parent=1, smiles="Cl[Na]"),
        make_row(activity_id="ACT-PT", parent=2, smiles="[Pt+2](Cl)(Cl)(Cl)Cl"),
        make_row(activity_id="ACT-PEPTIDE", parent=3, smiles=peptide),
        make_row(activity_id="ACT-OVER", parent=4, smiles="C" * 110),
        make_row(activity_id="ACT-1000-1500", parent=5, smiles="C" * 85),
    ]
    result = run(rows)
    by_id = {row["activity_id"]: row for row in result.activity_records}
    assert "INORGANIC_COMPOUND" in by_id["ACT-NA"]["reason_codes"]
    assert "UNSUPPORTED_HEAVY_METAL_COMPLEX" in by_id["ACT-PT"]["reason_codes"]
    assert "POLYMER_OR_MACROPEPTIDE" in by_id["ACT-PEPTIDE"]["reason_codes"]
    assert "MOLECULAR_WEIGHT_ABOVE_MAXIMUM" in by_id["ACT-OVER"]["reason_codes"]
    assert by_id["ACT-1000-1500"]["mw_over_1000_flag"] is True
    assert summary_for(result)["n_mw_1000_to_1500"] == 1


def test_binding_scope_excludes_known_different_site_and_incompatible_entity() -> None:
    rows = [
        make_row(activity_id="ACT-OK", parent=1, binding_scope="TARGET_ONLY_SITE_UNKNOWN"),
        make_row(activity_id="ACT-DIFF", parent=2, binding_scope="KNOWN_DIFFERENT_SITE"),
        make_row(activity_id="ACT-ENTITY", parent=3, binding_scope="INCOMPATIBLE_ENTITY"),
    ]
    result = run(rows)
    assert summary_for(result)["n_active_unique_fp_ready"] == 1
    by_activity_id = {row["activity_id"]: row for row in result.activity_records}
    assert "ENTITY_SITE_INCOMPATIBLE" in by_activity_id["ACT-DIFF"]["reason_codes"]
    assert "ENTITY_SITE_INCOMPATIBLE" in by_activity_id["ACT-ENTITY"]["reason_codes"]


def test_duplicate_citation_rows_are_retained_in_audit_but_not_double_aggregated() -> None:
    rows = [
        make_row(activity_id="ACT-1", parent=1, value=100, document_id="DOC-SAME"),
        make_row(activity_id="ACT-2", parent=1, molecule=20001, value=100, document_id="DOC-SAME"),
    ]
    result = run(rows)
    assert summary_for(result)["n_activity_records"] == 2
    assert summary_for(result)["n_active_unique_fp_ready"] == 1
    assert sum(row["n_measurements"] for row in result.reference_compounds[0]["assay_endpoint_summaries"]) == 1


def test_pmid_is_the_cross_document_citation_dedup_key_when_available() -> None:
    rows = [
        make_row(activity_id="ACT-1", parent=1, value=100, document_id="DOC-A", pmid="123456"),
        make_row(activity_id="ACT-2", parent=1, molecule=20001, value=100, document_id="DOC-B", pmid="123456"),
    ]
    result = run(rows)
    assert sum(
        row["n_measurements"]
        for row in result.reference_compounds[0]["assay_endpoint_summaries"]
    ) == 1


def test_ki_kd_only_sensitivity_is_reported_separately_from_ic50_coverage() -> None:
    rows = [
        make_row(activity_id="ACT-KI", parent=1, smiles="CCO", endpoint="Ki", value=50),
        make_row(activity_id="ACT-IC50", parent=2, smiles="CCC", endpoint="IC50", value=50),
    ]
    result = run(rows)
    sensitivity = result.chemistry_sensitivity[0]
    assert sensitivity["n_active_unique_fp_ready"] == 2
    assert sensitivity["n_ki_kd_active_unique_fp_ready"] == 1
    assert sensitivity["passes_10"] is False
    assert sensitivity["ki_kd_passes_10"] is False


def test_no_fp2_validator_never_claims_fingerprint_readiness() -> None:
    result = run([make_row()], validator=None)
    assert summary_for(result)["n_active_unique"] == 1
    assert summary_for(result)["n_active_unique_fp_ready"] == 0
    assert result.reference_compounds[0]["fp2_status"] == "NOT_VALIDATED"


def test_fp2_validator_hash_is_an_opaque_adapter_value_not_a_fake_readiness_inference() -> None:
    result = run([make_row()], validator=lambda _smiles: (True, "openbabel-fp2:sha256:abc"))
    assert summary_for(result)["n_active_unique_fp_ready"] == 1
    assert result.reference_compounds[0]["fp2_hash"] == "openbabel-fp2:sha256:abc"


def test_output_writer_emits_the_frozen_artifact_set_and_wf45_csv_contract(tmp_path: Path) -> None:
    result = run([make_row()])
    output_dir = tmp_path / "runtime" / "chemistry"
    paths = write_chemistry_outputs(result, output_dir, repo_root=tmp_path / "repo")
    assert (output_dir / "activity_records.jsonl").is_file()
    assert (output_dir / "reference_compounds.tsv").is_file()
    assert (output_dir / "inactive_audit_records.tsv").is_file()
    assert (output_dir / "chemistry_summary.tsv").is_file()
    assert (output_dir / "chemistry_sensitivity.tsv").is_file()
    assert (output_dir / "chemistry_review_queue.tsv").is_file()
    provisioned = output_dir / "TEST_Homo_sapiens_ProvisionedCompounds.csv"
    with provisioned.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["ID", "Smiles", "IsActive"]
        rows = list(reader)
    assert len(rows) == 1
    assert rows[0]["ID"].startswith("CHEMBL")
    assert rows[0]["IsActive"] == "1"
    assert set(paths) >= {"activity_records.jsonl", "reference_compounds.tsv", "chemistry_summary.tsv"}


def test_c01_to_c06_assay_count_survives_a_later_structure_identity_failure() -> None:
    result = run([make_row(smiles="C(")])
    summary = summary_for(result)
    assert summary["n_filtered_assays"] == 1
    assert summary["n_parent_molecules"] == 0
    assert "IDENTITY_AMBIGUOUS" in result.activity_records[0]["reason_codes"]


def test_c06_validity_anomaly_and_ambiguous_mixture_enter_human_review_queue(tmp_path: Path) -> None:
    rows = [
        make_row(
            activity_id="ACT-C06",
            parent=1,
            smiles="CCO",
            data_validity_comment="suspected measurement error",
        ),
        make_row(
            activity_id="ACT-MIXTURE",
            parent=2,
            smiles="CCO.CCN",
        ),
    ]
    result = run(rows)
    by_activity_id = {row["activity_id"]: row for row in result.activity_records}
    assert "DATA_VALIDITY_REVIEW_REQUIRED" in by_activity_id["ACT-C06"]["reason_codes"]
    assert "IDENTITY_AMBIGUOUS" in by_activity_id["ACT-MIXTURE"]["reason_codes"]

    output_dir = tmp_path / "runtime" / "chemistry-review"
    write_chemistry_outputs(result, output_dir, repo_root=tmp_path / "repo")
    with (output_dir / "chemistry_review_queue.tsv").open(encoding="utf-8", newline="") as handle:
        review_rows = list(csv.DictReader(handle, delimiter="\t"))
    assert {row["activity_id"] for row in review_rows} == {"ACT-C06", "ACT-MIXTURE"}


def test_output_writer_refuses_to_write_inside_the_source_repository(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    result = run([make_row()])
    with pytest.raises(ReadOnlyBoundaryError):
        write_chemistry_outputs(result, repo_root / "runtime", repo_root=repo_root)
