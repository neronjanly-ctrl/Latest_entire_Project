from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from common.hashing import compute_plan_sha256
from ra_target_selection.production_adapter import (
    ProductionAdapterContractError,
    run_chemistry_fingerprint_branch,
    run_structure_production,
)
from ra_target_selection.panel_selection import build_selected_structure_plan


def candidate(pdb_id: str, *, site_type: str = "ORTHOSTERIC", queue_rank: int = 1):
    return {
        "queue_rank": queue_rank,
        "pdb_id": pdb_id,
        "input_hash": hashlib.sha256(f"raw-{pdb_id}".encode()).hexdigest(),
        "target_chain_ids": ["A"],
        "ligand_instance_locator": {
            "entity_id": "1",
            "label_asym_id": "A",
            "auth_asym_id": "A",
            "residue_number": 101,
            "ccd_id": "LIG",
        },
        "site_type": site_type,
        "covalent_status": "NON_COVALENT",
        "structure_grade": "Q1",
        "m4_decision_hash": "b" * 64,
        "diversity_status": "PRIMARY_MODEL",
    }


def make_plan(candidates, target_id="UP:P11111"):
    selection = {
        "selected": [{
            "target_id": target_id,
            "uniprot_id": target_id[3:],
            "gene_symbol": "GENE1",
            "target_label": "GENE1",
            "selection_rank": 1,
            "axis_ids": ["A01"],
            "ordered_candidates": candidates,
        }]
    }
    return build_selected_structure_plan(
        selection,
        run_id="a7-test",
        created_at_utc="2026-12-14T00:00:00Z",
        config_sha256="c" * 64,
    )


class FakeBackend:
    def __init__(self, *, m4_status=None, m5_status=None, m6_status=None, docking=True):
        self.m4_status = m4_status or {}
        self.m5_status = m5_status or {}
        self.m6_status = m6_status or {}
        self.docking = docking
        self.calls = []
        self.payload_dirs = []

    def run_m4(self, candidate, raw_path):
        self.calls.append(("m4", candidate["pdb_id"]))
        return {
            "status": self.m4_status.get(candidate["pdb_id"], "ACCEPT"),
            "structure_grade": "Q1",
            "decision_hash": "d" * 64,
            "diversity_status": candidate["diversity_status"],
        }

    def generate_pocket(self, candidate, m4_result):
        self.calls.append(("m5", candidate["pdb_id"]))
        return {"status": self.m5_status.get(candidate["pdb_id"], "PASS")}

    def prepare_payload(self, candidate, m4_result, pocket_result, *, output_dir, binding_cavity):
        self.calls.append(("m6", candidate["pdb_id"]))
        self.payload_dirs.append((Path(output_dir), binding_cavity))
        return {
            "status": self.m6_status.get(candidate["pdb_id"], "PASS"),
            "model_dir": str(output_dir),
            "properties_binding_cavity": binding_cavity,
        }

    def docking_smoke(self, model_dir):
        self.calls.append(("docking_smoke", Path(model_dir).name))
        return self.docking


class FakeFingerprintBackend:
    def __init__(self, count):
        self.count = count
        self.calls = []

    def build_fp2_database(self, provisioned_csv):
        self.calls.append(("wf4_wf5", Path(provisioned_csv)))
        return {"status": "PASS"}

    def query_unique_parent_count(self, target_id):
        self.calls.append(("query_count", target_id))
        return self.count

    def similarity_smoke(self, target_id, provisioned_csv):
        self.calls.append(("similarity_smoke", target_id))
        return True


def write_raw_files(tmp_path, candidates):
    root = tmp_path / "raw"
    root.mkdir()
    paths = {}
    for row in candidates:
        path = root / f"{row['pdb_id']}.cif"
        path.write_bytes(f"raw-{row['pdb_id']}".encode())
        paths[row["pdb_id"]] = path
    return paths


def test_input_sha_mismatch_stops_before_any_production_backend_call(tmp_path):
    rows = [candidate("1ABC")]
    plan = make_plan(rows)
    paths = write_raw_files(tmp_path, rows)
    paths["1ABC"].write_bytes(b"tampered")
    backend = FakeBackend()

    with pytest.raises(ProductionAdapterContractError, match="SHA-256"):
        run_structure_production(plan, paths, tmp_path / "out", backend)

    assert backend.calls == []
    assert not (tmp_path / "out").exists()


def test_plan_hash_mismatch_stops_before_any_production_backend_call(tmp_path):
    rows = [candidate("1ABC")]
    plan = make_plan(rows)
    plan["targets"][0]["target_label"] = "tampered"
    paths = write_raw_files(tmp_path, rows)
    backend = FakeBackend()

    with pytest.raises(ProductionAdapterContractError, match="plan_sha256"):
        run_structure_production(plan, paths, tmp_path / "out", backend)

    assert backend.calls == []


def test_allosteric_and_orthosteric_candidates_route_to_real_site_directories(tmp_path):
    rows = [
        candidate("1ABC", site_type="ALLOSTERIC", queue_rank=1),
        candidate("2ABC", site_type="ORTHOSTERIC", queue_rank=2),
    ]
    plan = make_plan(rows)
    paths = write_raw_files(tmp_path, rows)
    backend = FakeBackend()

    result = run_structure_production(plan, paths, tmp_path / "out", backend)

    assert result["targets"]["UP:P11111"]["released_model_count"] == 2
    assert backend.payload_dirs[0][0].as_posix().endswith("UP:P11111/allosteric/model_1")
    assert backend.payload_dirs[0][1] == "allosteric"
    assert backend.payload_dirs[1][0].as_posix().endswith("UP:P11111/orthosteric/model_2")
    assert backend.payload_dirs[1][1] == "orthosteric"


def test_failed_candidates_backfill_in_order_and_tail_is_not_attempted(tmp_path):
    rows = [candidate(f"{i}ABC", queue_rank=i) for i in range(1, 6)]
    plan = make_plan(rows)
    paths = write_raw_files(tmp_path, rows)
    backend = FakeBackend(
        m4_status={"1ABC": "REJECT"},
        m5_status={"2ABC": "FAILED"},
        m6_status={"3ABC": "FAILED"},
    )

    result = run_structure_production(plan, paths, tmp_path / "out", backend, max_models_per_target=2)

    target = result["targets"]["UP:P11111"]
    assert target["released_model_count"] == 2
    assert target["successful_pdb_ids"] == ["4ABC", "5ABC"]
    assert target["candidate_statuses"]["1ABC"] == "M4_REJECTED"
    assert target["candidate_statuses"]["2ABC"] == "M5_FAILED"
    assert target["candidate_statuses"]["3ABC"] == "M6_FAILED"
    assert target["candidate_statuses"]["4ABC"] == "PRODUCTION_PASS"
    assert target["candidate_statuses"]["5ABC"] == "PRODUCTION_PASS"


def test_three_successful_models_mark_remaining_queue_as_not_attempted_policy(tmp_path):
    rows = [candidate(f"{i}ABC", queue_rank=i) for i in range(1, 6)]
    plan = make_plan(rows)
    paths = write_raw_files(tmp_path, rows)
    backend = FakeBackend()

    result = run_structure_production(plan, paths, tmp_path / "out", backend)

    target = result["targets"]["UP:P11111"]
    assert target["released_model_count"] == 3
    assert target["candidate_statuses"]["4ABC"] == "NOT_ATTEMPTED_POLICY"
    assert target["candidate_statuses"]["5ABC"] == "NOT_ATTEMPTED_POLICY"
    assert ("m4", "4ABC") not in backend.calls


def test_fp2_count_is_queried_not_inferred_from_csv_or_file_presence(tmp_path):
    csv_path = tmp_path / "GENE_Homo_sapiens_ProvisionedCompounds.csv"
    csv_path.write_text("ID,Smiles,IsActive\nCHEMBL1,CCO,true\n", encoding="utf-8")
    backend = FakeFingerprintBackend(14)

    with pytest.raises(ProductionAdapterContractError, match="15"):
        run_chemistry_fingerprint_branch("UP:P11111", csv_path, backend)

    assert [call[0] for call in backend.calls] == ["wf4_wf5", "query_count"]


def test_fp2_branch_requires_similarity_smoke_after_minimum_count(tmp_path):
    csv_path = tmp_path / "GENE_Homo_sapiens_ProvisionedCompounds.csv"
    csv_path.write_text(
        "ID,Smiles,IsActive\n" + "".join(f"CHEMBL{i},CCO,true\n" for i in range(1, 16)),
        encoding="utf-8",
    )
    backend = FakeFingerprintBackend(15)

    result = run_chemistry_fingerprint_branch("UP:P11111", csv_path, backend)

    assert result["status"] == "PASS"
    assert result["queried_unique_parent_count"] == 15
    assert [call[0] for call in backend.calls] == ["wf4_wf5", "query_count", "similarity_smoke"]



def release_fixture(tmp_path):
    from ra_target_selection.release import CORE_TARGET_COLUMNS

    record = {field: "" for field in CORE_TARGET_COLUMNS}
    record.update({
        "target_id": "UP:P11111",
        "gene_id": "ENSG000001",
        "hgnc_id": "HGNC:1",
        "gene_symbol": "GENE1",
        "uniprot_id": "P11111",
        "taxon_id": "9606",
        "disease_grade": "D1",
        "evidence_ids": ["E1", "E2"],
        "independent_study_count": 2,
        "axis_ids": ["A01"],
        "best_structure_grade": "Q1",
        "accepted_model_count": 1,
        "n_activity_records": 30,
        "n_active_unique": 20,
        "n_active_unique_fp_ready": 20,
        "active_scaffold_count": 8,
        "n_site_supported": 12,
        "n_site_unknown": 8,
        "redundancy_disposition": "RETAIN",
        "inclusion_reason": "D1 evidence; A01 coverage; Q1 structure; 20 queryable FP2 parents.",
        "docking_smoke_status": "PASS",
        "similarity_smoke_status": "PASS",
        "final_review_id": "PI-RELEASE-001",
        "release_id": "RA-KDP-2026-12-14",
    })
    resolved = {
        "protocol_version": "RA-TS-1.1",
        "source_releases": {"chembl": "CHEMBL-36", "reactome": "Reactome-2026-12"},
        "pathways": {"axes": [{"id": f"A0{i}", "reactome_pathways": [f"R-HSA-{i}"]} for i in range(1, 8)]},
        "tools": {"python": "3.12.3", "rdkit": "2026.9.3", "m4": "M4-verified"},
    }
    sources = [
        {"source_id": name, "required": True, "status": "SUCCESS_COMPLETE", "release_id": f"{name}-release"}
        for name in ("opentargets", "gwas_catalog", "europe_pmc", "hgnc", "uniprot", "rcsb", "sifts", "ccd", "chembl", "reactome")
    ]
    production = {
        "UP:P11111": {
            "status": "PASS", "accepted_model_count": 1,
            "docking_smoke_status": "PASS", "similarity_smoke_status": "PASS",
            "queryable_fp2_parent_count": 20, "final_review_status": "FINAL_APPROVED",
        }
    }
    indexes = {
        "core_target_ids": ["UP:P11111"],
        "proteins_csv_target_ids": ["UP:P11111"],
        "model_target_ids": ["UP:P11111"],
        "fp2_target_ids": ["UP:P11111"],
    }
    return [record], resolved, sources, production, indexes


def test_t25_release_validate_detects_orphan_indexes_and_requires_clean_rebuild(tmp_path):
    from ra_target_selection.release import validate_release

    records, resolved, sources, production, indexes = release_fixture(tmp_path)
    indexes["proteins_csv_target_ids"] = ["UP:P11111", "UP:P99999"]
    result = validate_release(records, resolved, sources, production, indexes)
    assert result["status"] == "FAIL"
    assert any(error["reason_code"] == "INDEX_MISMATCH" for error in result["errors"])
    assert result["freeze_allowed"] is False


def test_freeze_refuses_unresolved_null_and_empty_seven_axis_mapping(tmp_path):
    from ra_target_selection.release import validate_release

    records, resolved, sources, production, indexes = release_fixture(tmp_path)
    resolved["source_releases"]["reactome"] = None
    resolved["pathways"]["axes"][0]["reactome_pathways"] = []
    result = validate_release(records, resolved, sources, production, indexes)
    assert result["status"] == "BLOCKED"
    assert result["freeze_allowed"] is False


def test_release_freeze_emits_24_column_core_table_and_manifests(tmp_path):
    from ra_target_selection.release import freeze_release, validate_release, CORE_TARGET_COLUMNS

    records, resolved, sources, production, indexes = release_fixture(tmp_path)
    validation = validate_release(records, resolved, sources, production, indexes)
    assert validation["freeze_allowed"] is True
    outputs = freeze_release(
        validation,
        records,
        [{"model_id": "UP:P11111|1ABC|ORTHOSTERIC|1", "target_id": "UP:P11111",
          "pdb_id": "1ABC", "site_type": "ORTHOSTERIC", "model_rank": 1}],
        tmp_path / "runtime" / "release",
        release_id="RA-KDP-2026-12-14",
    )
    import csv
    with outputs["core_targets.tsv"].open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        assert tuple(reader.fieldnames) == CORE_TARGET_COLUMNS
        assert len(list(reader)) == 1
    assert outputs["release_manifest.json"].is_file()
    assert outputs["acceptance_manifest.json"].is_file()



def test_offline_preflight_marks_online_endpoints_not_run_and_never_claims_pass(tmp_path):
    from ra_target_selection.preflight import run_preflight

    result = run_preflight(
        Path(__file__).resolve().parents[1] / "configs" / "selection_config.yaml",
        tmp_path / "runtime" / "preflight",
        offline=True,
        tool_probe=lambda name, config: {"status": "PASS", "version": "test"},
        endpoint_probe=lambda name, url: (_ for _ in ()).throw(AssertionError("offline preflight must not probe")),
        historical_seed_probe=lambda config: {"status": "BLOCKED_ENV", "reason": "fixture has no historical root"},
    )
    assert result["status"] == "BLOCKED"
    assert all(row["status"] == "NOT_RUN" for row in result["endpoints"].values())
    assert result["network_calls"] == 0
    assert (tmp_path / "runtime" / "preflight" / "resolved_config.json").is_file()
    assert (tmp_path / "runtime" / "preflight" / "production_profile.json").is_file()


def test_online_preflight_records_endpoint_failures_without_fabricating_release_ids(tmp_path):
    from ra_target_selection.preflight import run_preflight

    result = run_preflight(
        Path(__file__).resolve().parents[1] / "configs" / "selection_config.yaml",
        tmp_path / "runtime" / "preflight",
        offline=False,
        tool_probe=lambda name, config: {"status": "PASS", "version": "test"},
        endpoint_probe=lambda name, url: {"status": "BLOCKED", "reason": "simulated unavailable"},
        historical_seed_probe=lambda config: {"status": "BLOCKED_ENV", "reason": "not mounted"},
    )
    assert result["status"] == "BLOCKED"
    assert result["network_calls"] == len(result["endpoints"])
    assert result["resolved_config"]["chemistry"]["source_release"] is None
    assert result["resolved_config"]["pathways"]["source_release"] is None



def test_cli_exposes_all_ten_frozen_ra_ts_commands():
    from ra_target_selection.cli import build_parser

    parser = build_parser()
    action = next(action for action in parser._actions if getattr(action, "choices", None))
    assert set(action.choices) == {
        "preflight", "discover", "normalize", "evidence", "qualify",
        "select", "prepare", "validate", "freeze", "replay",
    }


def test_cli_prepare_is_explicitly_blocked_without_local_ckb_runtime(tmp_path):
    from ra_target_selection.cli import main

    run_dir = tmp_path / "runtime" / "prepare"
    exit_code = main(["prepare", "--run-dir", str(run_dir)])
    report = json.loads((run_dir / "prepare_status.json").read_text(encoding="utf-8"))
    assert exit_code == 3
    assert report["status"] == "BLOCKED_TECHNICAL"
    assert report["production_started"] is False


def test_cli_refresh_sources_refuses_to_overwrite_an_existing_run(tmp_path):
    from ra_target_selection.cli import main

    run_dir = tmp_path / "existing-run"
    run_dir.mkdir()
    assert main(["discover", "--run-dir", str(run_dir), "--refresh-sources"]) == 2
