"""Offline-testable production adapter contract for frozen RA-TS-1.1 plans.

The adapter intentionally depends on an injected backend. The web sandbox can validate
ordering, hashes, routing and acceptance semantics without importing local CKB/M4/M5/M6
or invoking SYBYL, Docker, MCCS, .NET, or provider credentials.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from common.hashing import (
    ContractError,
    PlanContractError,
    validate_structure_plan,
    verify_file_sha256,
)
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_TARGET_ID_RE = re.compile(r"^UP:[A-Z0-9]+$")


class ProductionAdapterContractError(ContractError):
    """Raised when a frozen production plan or backend result violates its contract."""


class ProductionBackend(Protocol):
    """Narrow injection seam implemented by the local CKB_process_v2 adapter."""

    def run_m4(self, candidate: Mapping[str, Any], raw_path: Path) -> Mapping[str, Any]: ...

    def generate_pocket(
        self, candidate: Mapping[str, Any], m4_result: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...

    def prepare_payload(
        self,
        candidate: Mapping[str, Any],
        m4_result: Mapping[str, Any],
        pocket_result: Mapping[str, Any],
        *,
        output_dir: Path,
        binding_cavity: str,
    ) -> Mapping[str, Any]: ...

    def docking_smoke(self, model_dir: Path) -> bool: ...


class FingerprintBackend(Protocol):
    """Direct compliant-CSV -> native WF4/WF5 -> queryable FP2 adapter seam."""

    def build_fp2_database(self, provisioned_csv: Path) -> Mapping[str, Any]: ...

    def query_unique_parent_count(self, target_id: str) -> int: ...

    def similarity_smoke(self, target_id: str, provisioned_csv: Path) -> bool: ...


def _validate_plan(plan: Mapping[str, Any], schema_path: Path | str | None) -> None:
    try:
        validate_structure_plan(plan, schema_path)
    except (PlanContractError, ContractError, OSError, ValueError) as exc:
        raise ProductionAdapterContractError(f"selected_structure_plan validation failed: {exc}") from exc


def _preverify_all_inputs(
    plan: Mapping[str, Any],
    structure_files: Mapping[str, Path | str],
) -> dict[tuple[str, str], Path]:
    """Verify every queued input before creating output directories or calling a backend."""
    resolved: dict[tuple[str, str], Path] = {}
    missing_ids: set[str] = set()
    for target in plan["targets"]:
        target_id = target["target_id"]
        for candidate in target["ordered_candidates"]:
            pdb_id = str(candidate["pdb_id"]).strip().upper()
            path_value = structure_files.get(pdb_id)
            if path_value is None:
                missing_ids.add(pdb_id)
                continue
            path = Path(path_value)
            try:
                verify_file_sha256(path, candidate["input_hash"])
            except (OSError, ContractError, ValueError) as exc:
                raise ProductionAdapterContractError(
                    f"{target_id}/{pdb_id} raw structure SHA-256 verification failed: {exc}"
                ) from exc
            resolved[(target_id, pdb_id)] = path
    if missing_ids:
        raise ProductionAdapterContractError(
            "Raw structure file paths are missing for PDB IDs: " + ", ".join(sorted(missing_ids))
        )
    return resolved


def run_structure_production(
    plan: Mapping[str, Any],
    structure_files: Mapping[str, Path | str],
    output_dir: Path | str,
    backend: ProductionBackend,
    *,
    max_models_per_target: int = 3,
    plan_schema_path: Path | str | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Execute M4 -> M5 -> site-aware M6 -> docking smoke in frozen queue order.

    All plan and raw-input hashes are checked before any backend call or production output.
    Failed candidates do not consume a model slot; after the cap, remaining rows are explicitly
    marked NOT_ATTEMPTED_POLICY.
    """
    if isinstance(max_models_per_target, bool) or not isinstance(max_models_per_target, int):
        raise ProductionAdapterContractError("max_models_per_target must be an integer")
    if not 1 <= max_models_per_target <= 3:
        raise ProductionAdapterContractError("max_models_per_target must be within the frozen 1..3 range")
    if not isinstance(plan, Mapping):
        raise ProductionAdapterContractError("selected_structure_plan must be a mapping")
    _validate_plan(plan, plan_schema_path)
    verified_paths = _preverify_all_inputs(plan, structure_files)

    try:
        root = ensure_writable_runtime_dir(
            output_dir,
            repo_root=repo_root or _REPOSITORY_ROOT,
        )
    except ReadOnlyBoundaryError as exc:
        raise ProductionAdapterContractError(
            f"Production output must be outside protected source/history roots: {exc}"
        ) from exc
    root.mkdir(parents=True, exist_ok=True)

    target_results: dict[str, Any] = {}
    for target in plan["targets"]:
        target_id = target["target_id"]
        if not _TARGET_ID_RE.fullmatch(target_id):
            raise ProductionAdapterContractError(f"Invalid canonical target_id {target_id!r}")
        candidate_statuses: dict[str, str] = {}
        successful_pdb_ids: list[str] = []
        successful_models: list[dict[str, Any]] = []

        for index, candidate in enumerate(target["ordered_candidates"]):
            pdb_id = str(candidate["pdb_id"]).strip().upper()
            if len(successful_models) >= max_models_per_target:
                candidate_statuses[pdb_id] = "NOT_ATTEMPTED_POLICY"
                continue

            site_type = candidate["site_type"]
            if site_type not in {"ORTHOSTERIC", "ALLOSTERIC"}:
                raise ProductionAdapterContractError(
                    f"{target_id}/{pdb_id} has unsupported site_type {site_type!r}"
                )
            binding_cavity = site_type.lower()
            raw_path = verified_paths[(target_id, pdb_id)]

            try:
                m4_result = backend.run_m4(candidate, raw_path)
            except Exception as exc:  # backend exceptions are candidate-local technical failures
                candidate_statuses[pdb_id] = "M4_FAILED"
                continue
            if not isinstance(m4_result, Mapping):
                candidate_statuses[pdb_id] = "M4_INVALID_RESULT"
                continue
            if m4_result.get("status") not in {"ACCEPT", "PASS"}:
                candidate_statuses[pdb_id] = "M4_REJECTED"
                continue
            if m4_result.get("structure_grade", candidate["structure_grade"]) not in {"Q1", "Q2"}:
                candidate_statuses[pdb_id] = "M4_QUALITY_REJECTED"
                continue
            if (
                candidate.get("diversity_status") == "DUPLICATE_CANDIDATE"
                or m4_result.get("duplicate") is True
            ):
                candidate_statuses[pdb_id] = "DUPLICATE_SKIPPED"
                continue

            try:
                pocket_result = backend.generate_pocket(candidate, m4_result)
            except Exception:
                candidate_statuses[pdb_id] = "M5_FAILED"
                continue
            if not isinstance(pocket_result, Mapping) or pocket_result.get("status") not in {"PASS", "SUCCESS"}:
                candidate_statuses[pdb_id] = "M5_FAILED"
                continue

            model_rank = len(successful_models) + 1
            model_dir = root / target_id / binding_cavity / f"model_{model_rank}"
            try:
                payload_result = backend.prepare_payload(
                    candidate,
                    m4_result,
                    pocket_result,
                    output_dir=model_dir,
                    binding_cavity=binding_cavity,
                )
            except Exception:
                candidate_statuses[pdb_id] = "M6_FAILED"
                continue
            if not isinstance(payload_result, Mapping) or payload_result.get("status") not in {"PASS", "SUCCESS"}:
                candidate_statuses[pdb_id] = "M6_FAILED"
                continue
            if payload_result.get("properties_binding_cavity") != binding_cavity:
                candidate_statuses[pdb_id] = "M6_SITE_LABEL_MISMATCH"
                continue

            try:
                docking_ok = backend.docking_smoke(Path(payload_result.get("model_dir") or model_dir))
            except Exception:
                docking_ok = False
            if docking_ok is not True:
                candidate_statuses[pdb_id] = "DOCKING_SMOKE_FAILED"
                continue

            candidate_statuses[pdb_id] = "PRODUCTION_PASS"
            successful_pdb_ids.append(pdb_id)
            successful_models.append({
                "model_rank": model_rank,
                "pdb_id": pdb_id,
                "site_type": site_type,
                "site_directory": str(model_dir),
                "input_hash": candidate["input_hash"],
                "m4_decision_hash": candidate["m4_decision_hash"],
                "structure_grade": candidate["structure_grade"],
                "docking_smoke": "PASS",
            })

        target_results[target_id] = {
            "status": "PASS" if successful_models else "FAIL",
            "released_model_count": len(successful_models),
            "successful_pdb_ids": successful_pdb_ids,
            "successful_models": successful_models,
            "candidate_statuses": candidate_statuses,
            "primary_reason_code": "" if successful_models else "NO_PRODUCTION_MODEL",
        }

    return {
        "schema_version": "1.0",
        "plan_sha256": plan["plan_sha256"],
        "production_status": (
            "PASS" if all(row["status"] == "PASS" for row in target_results.values())
            else "PARTIAL" if any(row["status"] == "PASS" for row in target_results.values())
            else "FAIL"
        ),
        "targets": target_results,
        "live_external_tools_invoked": False,
        "backend_mode": "INJECTED",
    }


def run_chemistry_fingerprint_branch(
    target_id: str,
    provisioned_csv: Path | str,
    backend: FingerprintBackend,
    *,
    minimum_queryable_parents: int = 15,
) -> dict[str, Any]:
    """Run compliant CSV through native FP2 generation and verify actual queryability."""
    if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id):
        raise ProductionAdapterContractError("target_id must use canonical UP:<UniProt accession> format")
    if minimum_queryable_parents != 15:
        raise ProductionAdapterContractError("The formal FP2 readiness threshold is frozen at 15")
    csv_path = Path(provisioned_csv)
    if not csv_path.is_file():
        raise ProductionAdapterContractError(f"Compliant provisioned CSV does not exist: {csv_path}")
    try:
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            required = {"ID", "Smiles", "IsActive"}
            if reader.fieldnames is None or not required.issubset(set(reader.fieldnames)):
                raise ProductionAdapterContractError(
                    "Provisioned CSV must contain WF4/WF5 columns ID,Smiles,IsActive"
                )
            rows = list(reader)
    except OSError as exc:
        raise ProductionAdapterContractError(f"Cannot read provisioned CSV: {exc}") from exc
    if not rows:
        raise ProductionAdapterContractError("Provisioned CSV contains no compound rows")
    for index, row in enumerate(rows, start=2):
        if (
            not isinstance(row.get("ID"), str)
            or not row["ID"].startswith("CHEMBL")
            or not isinstance(row.get("Smiles"), str)
            or not row["Smiles"].strip()
            or row.get("IsActive") not in {"true", "false", "True", "False", "1", "0"}
        ):
            raise ProductionAdapterContractError(
                f"Provisioned CSV row {index} violates the native WF4/WF5 CSV contract"
            )

    try:
        build_result = backend.build_fp2_database(csv_path)
    except Exception as exc:
        raise ProductionAdapterContractError(f"WF4/WF5 fingerprint build failed: {exc}") from exc
    if not isinstance(build_result, Mapping) or build_result.get("status") not in {"PASS", "SUCCESS"}:
        raise ProductionAdapterContractError("WF4/WF5 did not report successful FP2 generation")
    try:
        queryable_count = backend.query_unique_parent_count(target_id)
    except Exception as exc:
        raise ProductionAdapterContractError(f"Actual FP2 parent query failed: {exc}") from exc
    if isinstance(queryable_count, bool) or not isinstance(queryable_count, int) or queryable_count < 0:
        raise ProductionAdapterContractError("FP2 query_unique_parent_count must return a non-negative integer")
    if queryable_count < minimum_queryable_parents:
        raise ProductionAdapterContractError(
            f"Only {queryable_count} unique parent compounds are queryable; minimum is {minimum_queryable_parents}"
        )
    try:
        smoke_ok = backend.similarity_smoke(target_id, csv_path)
    except Exception as exc:
        raise ProductionAdapterContractError(f"Similarity smoke test failed: {exc}") from exc
    if smoke_ok is not True:
        raise ProductionAdapterContractError("Similarity smoke test did not pass")
    return {
        "target_id": target_id,
        "status": "PASS",
        "provisioned_csv": str(csv_path),
        "wf4_wf5_status": "PASS",
        "queried_unique_parent_count": queryable_count,
        "similarity_smoke": "PASS",
    }


__all__ = [
    "FingerprintBackend",
    "ProductionAdapterContractError",
    "ProductionBackend",
    "run_chemistry_fingerprint_branch",
    "run_structure_production",
]
