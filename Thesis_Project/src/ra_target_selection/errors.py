"""Standard CLI exit codes and exception hierarchy for RA target selection (RA-TS-1.1 §11.2)."""

from __future__ import annotations

from enum import IntEnum

from common.hashing import (
    ContractError,
    FileHashMismatchError,
    PlanContractError,
)


class ExitCode(IntEnum):
    """Standard process exit codes mandated by RA-TS-1.1 Section 11.2."""

    OK = 0
    CONTRACT_ERROR = 2
    TECHNICAL_BLOCKED = 3
    REVIEW_OR_SCOPE_PENDING = 4
    RELEASE_VALIDATION_FAILED = 5


class SelectionError(Exception):
    """Base exception carrying a deterministic RA-TS-1.1 CLI exit code."""

    exit_code: ExitCode = ExitCode.CONTRACT_ERROR


class ConfigContractError(ContractError, SelectionError):
    """Raised when YAML/JSON configuration fails loading or JSON Schema validation."""

    exit_code: ExitCode = ExitCode.CONTRACT_ERROR


class ReadOnlyBoundaryError(ContractError, SelectionError):
    """Raised when an operation targets the git repository or a read-only historical root."""

    exit_code: ExitCode = ExitCode.CONTRACT_ERROR


class TechnicalBlockedError(SelectionError):
    """Raised on upstream source, network, pagination, or external tool failure (exit code 3)."""

    exit_code: ExitCode = ExitCode.TECHNICAL_BLOCKED


class ReviewPendingError(SelectionError):
    """Raised when unresolved human review or incomplete scope prevents advancement (exit code 4)."""

    exit_code: ExitCode = ExitCode.REVIEW_OR_SCOPE_PENDING


class ReleaseValidationError(SelectionError):
    """Raised when final release validation fails (exit code 5)."""

    exit_code: ExitCode = ExitCode.RELEASE_VALIDATION_FAILED


__all__ = [
    "ConfigContractError",
    "ContractError",
    "ExitCode",
    "FileHashMismatchError",
    "PlanContractError",
    "ReadOnlyBoundaryError",
    "ReleaseValidationError",
    "ReviewPendingError",
    "SelectionError",
    "TechnicalBlockedError",
]
