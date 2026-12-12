"""Shared utilities (schema validation, hashing, atomic I/O) for RA-KDP thesis packages."""

from common.hashing import (
    PLAN_SHA256_KEY,
    ContractError,
    FileHashMismatchError,
    PlanContractError,
    canonical_json_bytes,
    compute_plan_sha256,
    sha256_bytes,
    sha256_file,
    validate_json_schema,
    validate_structure_plan,
    verify_file_sha256,
    verify_plan_sha256,
)

__all__ = [
    "PLAN_SHA256_KEY",
    "ContractError",
    "FileHashMismatchError",
    "PlanContractError",
    "canonical_json_bytes",
    "compute_plan_sha256",
    "sha256_bytes",
    "sha256_file",
    "validate_json_schema",
    "validate_structure_plan",
    "verify_file_sha256",
    "verify_plan_sha256",
]
