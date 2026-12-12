"""Tests for selection_config validation, read-only boundaries, enums, and WSL RDKit environment."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from common.hashing import sha256_file
from ra_target_selection.config import (
    ensure_writable_runtime_dir,
    load_selection_config,
    verify_historical_targets_64,
)
from ra_target_selection.errors import (
    ConfigContractError,
    ContractError,
    ExitCode,
    FileHashMismatchError,
    PlanContractError,
    ReadOnlyBoundaryError,
)
from ra_target_selection.models import (
    DiagnosticFlag,
    QueueStatus,
    ReasonCode,
    StageStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SELECTION_CONFIG_PATH = REPO_ROOT / "configs" / "selection_config.yaml"
LOCKFILE_PATH = REPO_ROOT / "configs" / "requirements_wave1a.lock"
M0_TARGETS_64_SHA256 = "d07265a6aeeaff6ae914054167643e8ef7df917978644c9b4d4fd399dff1715c"


def test_load_selection_config_validates_frozen_yaml_and_is_immutable() -> None:
    cfg = load_selection_config(SELECTION_CONFIG_PATH)

    assert cfg["protocol_version"] == "RA-TS-1.1"
    assert cfg["species_taxon_id"] == 9606
    assert cfg["max_core_targets"] == 200
    assert cfg["chemistry"]["assay_type"] == "B"
    assert cfg["chemistry"]["max_molecular_weight_da"] == 1500.0
    assert cfg["chemistry"]["molecular_weight_report_flag_da"] == 1000.0
    assert cfg["structure"]["covalent_default_code"] == "COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING"
    assert cfg["structure"]["allowed_site_types"] == ("ORTHOSTERIC", "ALLOSTERIC")

    with pytest.raises(TypeError):
        cfg["max_core_targets"] = 500  # type: ignore[index]
    with pytest.raises(TypeError):
        cfg["chemistry"]["assay_type"] = "F"  # type: ignore[index]


def test_load_selection_config_rejects_schema_violations(tmp_path: Path) -> None:
    raw: dict[str, Any] = yaml.safe_load(SELECTION_CONFIG_PATH.read_text(encoding="utf-8"))
    bad = copy.deepcopy(raw)
    bad["chemistry"]["assay_type"] = "F"
    bad_path = tmp_path / "bad_selection_config.yaml"
    bad_path.write_text(yaml.safe_dump(bad, sort_keys=False), encoding="utf-8")

    with pytest.raises(ConfigContractError) as exc_info:
        load_selection_config(bad_path)
    assert isinstance(exc_info.value, ContractError)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_verify_historical_targets_64_matches_m0_sha256_and_rejects_mismatch() -> None:
    cfg = load_selection_config(SELECTION_CONFIG_PATH)
    targets_path = verify_historical_targets_64(cfg, repo_root=REPO_ROOT)

    assert targets_path.is_file()
    assert targets_path.name == "targets_64.txt"
    assert cfg["historical_seeds"]["targets_64_sha256"] == M0_TARGETS_64_SHA256
    assert sha256_file(targets_path) == M0_TARGETS_64_SHA256

    raw = yaml.safe_load(SELECTION_CONFIG_PATH.read_text(encoding="utf-8"))
    raw["historical_seeds"]["targets_64_sha256"] = "0" * 64
    with pytest.raises(FileHashMismatchError) as exc_info:
        verify_historical_targets_64(raw, repo_root=REPO_ROOT)
    assert isinstance(exc_info.value, ContractError)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_all_contract_and_hash_errors_share_unified_contract_error_base() -> None:
    assert issubclass(PlanContractError, ContractError)
    assert issubclass(FileHashMismatchError, ContractError)
    assert issubclass(ConfigContractError, ContractError)
    assert issubclass(ReadOnlyBoundaryError, ContractError)


@pytest.mark.parametrize(
    "forbidden_rel",
    [
        ".",
        "src/ra_target_selection",
        "../Thesis_Project",
        "../Thesis_Project/out",
        "../CKB_process_v2/output",
        "../ExpA/runs",
        "../ExpA_v2/runs",
        "../CKB_DataProcess/tmp",
        "../GenericComputationPlatform/out",
    ],
)
def test_ensure_writable_runtime_dir_blocks_repo_and_readonly_historical_roots(
    forbidden_rel: str,
) -> None:
    forbidden = (REPO_ROOT / forbidden_rel).resolve()
    with pytest.raises(ReadOnlyBoundaryError) as exc_info:
        ensure_writable_runtime_dir(forbidden, repo_root=REPO_ROOT)
    assert isinstance(exc_info.value, ContractError)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


_PLATFORM_RA_KDP_ROOT = "C:/RA-KDP" if sys.platform == "win32" else "/mnt/c/RA-KDP"


@pytest.mark.parametrize(
    "subpath",
    [
        "",
        "GenericComputationPlatform/sub",
        "MasterProtein",
        "RatCvsSimulation",
    ],
)
def test_ensure_writable_runtime_dir_blocks_full_ra_kdp_root(subpath: str) -> None:
    forbidden_abs = f"{_PLATFORM_RA_KDP_ROOT}/{subpath}" if subpath else _PLATFORM_RA_KDP_ROOT
    with pytest.raises(ReadOnlyBoundaryError) as exc_info:
        ensure_writable_runtime_dir(forbidden_abs, repo_root=REPO_ROOT)
    assert isinstance(exc_info.value, ContractError)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_ensure_writable_runtime_dir_exercises_nt_ra_kdp_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(ReadOnlyBoundaryError) as exc_info:
        ensure_writable_runtime_dir("C:/RA-KDP/MasterProtein", repo_root=REPO_ROOT)
    assert isinstance(exc_info.value, ContractError)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_ensure_writable_runtime_dir_blocks_sibling_main_repo_from_any_worktree(
    tmp_path: Path,
) -> None:
    synthetic_worktree = tmp_path / "Thesis_Project_wave1a"
    for target in (tmp_path / "Thesis_Project", tmp_path / "Thesis_Project" / "out"):
        with pytest.raises(ReadOnlyBoundaryError) as exc_info:
            ensure_writable_runtime_dir(target, repo_root=synthetic_worktree)
        assert isinstance(exc_info.value, ContractError)
        assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_ensure_writable_runtime_dir_does_not_misresolve_windows_drive_path_on_posix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX-only regression for foreign Windows drive path resolution")

    monkeypatch.chdir(tmp_path)
    harmless_rel = tmp_path / "C:" / "RA-KDP" / "sub"
    assert ensure_writable_runtime_dir(harmless_rel, repo_root=REPO_ROOT) == harmless_rel.resolve()


def test_ensure_writable_runtime_dir_allows_external_thesis_runtime_and_designated_ckb_run(
    tmp_path: Path,
) -> None:
    external_run = (REPO_ROOT / "../Thesis_Runtime/target_selection/run_smoke").resolve()
    ckb_run = (REPO_ROOT / "../CKB_RuntimeData/wave1a_run_smoke").resolve()
    assert ensure_writable_runtime_dir(external_run, repo_root=REPO_ROOT) == external_run
    assert ensure_writable_runtime_dir(ckb_run, repo_root=REPO_ROOT) == ckb_run
    assert ensure_writable_runtime_dir(tmp_path / "isolated_run", repo_root=REPO_ROOT) == (
        tmp_path / "isolated_run"
    ).resolve()


@pytest.mark.parametrize(
    "relative_to_ckb_mas",
    [
        "EXP1_/ExpA", "EXP1_/ExpA_v2/inputs", "EXP1_/ExpA_v2/runs/new",
        "CKB_process_v2/output", "CKB_DataProcess/tmp", "CKB_RuntimeData",
        "CKB_RuntimeData/existing_run", "ExpA_v2/runs",
        "Latest_entire_Project/Thesis_Project_wave1b/output",
    ],
)
def test_relocated_workspace_blocks_real_historical_roots_and_sibling_worktree(
    tmp_path: Path, relative_to_ckb_mas: str,
) -> None:
    ckb_mas = tmp_path / "CKB_MAS"
    repo = ckb_mas / "Latest_entire_Project" / "Thesis_Project_wave1a"
    with pytest.raises(ReadOnlyBoundaryError):
        ensure_writable_runtime_dir(ckb_mas / relative_to_ckb_mas, repo_root=repo)


def test_relocated_workspace_allows_new_runtime_but_blocks_symlink_to_history(
    tmp_path: Path,
) -> None:
    ckb_mas = tmp_path / "CKB_MAS"
    workspace = ckb_mas / "Latest_entire_Project"
    repo = workspace / "Thesis_Project_wave1a"
    runtime = workspace / "Thesis_Runtime"
    runtime.mkdir(parents=True)
    historical = ckb_mas / "EXP1_" / "ExpA_v2"
    historical.mkdir(parents=True)
    link = runtime / "linked_history"
    link.symlink_to(historical, target_is_directory=True)
    with pytest.raises(ReadOnlyBoundaryError):
        ensure_writable_runtime_dir(link / "new_run", repo_root=repo)
    allowed = runtime / "target_selection" / "new_run"
    assert ensure_writable_runtime_dir(allowed, repo_root=repo) == allowed.resolve()
    unrelated = ckb_mas / "CKB_DataProcess_notes" / "new_run"
    assert ensure_writable_runtime_dir(unrelated, repo_root=repo) == unrelated.resolve()


def test_unified_status_exit_code_reason_and_diagnostic_enums() -> None:
    assert int(ExitCode.OK) == 0
    assert int(ExitCode.CONTRACT_ERROR) == 2
    assert int(ExitCode.TECHNICAL_BLOCKED) == 3
    assert int(ExitCode.REVIEW_OR_SCOPE_PENDING) == 4
    assert int(ExitCode.RELEASE_VALIDATION_FAILED) == 5

    assert {s.value for s in StageStatus} == {
        "PASS",
        "FAIL",
        "PENDING_REVIEW",
        "BLOCKED_TECHNICAL",
        "NOT_EVALUATED",
    }
    assert QueueStatus.NOT_ATTEMPTED_POLICY.value == "NOT_ATTEMPTED_POLICY"

    # Master Spec v1.1 §5.2 minimum exclusion codes all present in ReasonCode
    for code in (
        "NON_HUMAN",
        "UNRESOLVED_ID",
        "RA_EVIDENCE_INSUFFICIENT",
        "NO_QUALIFIED_STRUCTURE",
        "NO_RELIABLE_POCKET",
        "LIGAND_COUNT_BELOW_THRESHOLD",
        "ACTIVITY_MAPPING_AMBIGUOUS",
        "REDUNDANT_NO_INCREMENT",
        "CAPACITY_LIMIT",
        "PREPARATION_FAILED",
        "REVIEW_UNRESOLVED",
        "COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING",
    ):
        assert ReasonCode(code).value == code

    # Retained disclosure & compound-level audit flags separated from ReasonCode
    assert DiagnosticFlag.CROSS_ENDPOINT_SHIFT.value == "CROSS_ENDPOINT_SHIFT"
    assert DiagnosticFlag.INACTIVE_AUDIT_ONLY.value == "INACTIVE_AUDIT_ONLY"
    assert DiagnosticFlag.DIAGNOSTIC_ONLY_F_ASSAY.value == "DIAGNOSTIC_ONLY_F_ASSAY"
    assert DiagnosticFlag.IDENTITY_AMBIGUOUS.value == "IDENTITY_AMBIGUOUS"
    assert "CROSS_ENDPOINT_SHIFT" not in {r.value for r in ReasonCode}
    assert "INACTIVE_AUDIT_ONLY" not in {r.value for r in ReasonCode}


def test_wsl_python_runtime_lockfile_and_rdkit_smoke() -> None:
    assert sys.version_info >= (3, 11), f"Expected Python >=3.11, got {sys.version}"
    assert LOCKFILE_PATH.is_file(), "configs/requirements_wave1a.lock must exist"
    lock_text = LOCKFILE_PATH.read_text(encoding="utf-8")
    for pkg_prefix in ("rdkit==", "PyYAML==", "jsonschema==", "pytest=="):
        assert pkg_prefix in lock_text

    from rdkit import Chem
    from rdkit.Chem.Scaffolds import MurckoScaffold

    # L-alanine vs D-alanine: distinct full Standard InChIKeys sharing the 14-char connectivity block
    l_ala = Chem.MolFromSmiles("N[C@@H](C)C(=O)O")
    d_ala = Chem.MolFromSmiles("N[C@H](C)C(=O)O")
    assert l_ala is not None and d_ala is not None
    key_l = Chem.MolToInchiKey(l_ala)
    key_d = Chem.MolToInchiKey(d_ala)
    assert key_l == "QNAYBMKLOCPYGJ-REOHCLBHSA-N"
    assert key_d == "QNAYBMKLOCPYGJ-UWTATZPHSA-N"
    assert key_l[:14] == key_d[:14]
    assert key_l != key_d

    # Aspirin Bemis-Murcko scaffold is benzene
    aspirin = Chem.MolFromSmiles("CC(=O)Oc1ccccc1C(=O)O")
    assert aspirin is not None
    scaffold = MurckoScaffold.GetScaffoldForMol(aspirin)
    assert Chem.MolToSmiles(scaffold, canonical=True) == "c1ccccc1"
