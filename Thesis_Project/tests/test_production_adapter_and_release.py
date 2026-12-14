from __future__ import annotations

import hashlib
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
