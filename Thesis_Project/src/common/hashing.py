"""Shared canonical JSON hashing, schema checking, and plan validation (CheckPoint-0.1).

Canonical ``plan_sha256`` rule shared across Wave 1A (W1+W3) and Wave 1B (W2+W4):
1. Remove the top-level ``plan_sha256`` key without mutating caller input.
2. Serialize with ``json.dumps(obj, sort_keys=True, ensure_ascii=False,
   separators=(",", ":"), allow_nan=False).encode("utf-8")``.
3. Compute lowercase hexadecimal SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

PLAN_SHA256_KEY = "plan_sha256"
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_SIZE = 65536
_DEFAULT_PLAN_SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "schemas"
    / "selected_structure_plan.schema.json"
)


class ContractError(ValueError):
    """Unified contract violation mapping to CLI exit code 2 across Wave 1A/1B."""

    exit_code: int = 2


class PlanContractError(ContractError):
    """Raised when a ``selected_structure_plan.json`` violates schema, hash, or uniqueness rules."""


class FileHashMismatchError(ContractError):
    """Raised when an input file is missing or its SHA-256 does not match ``expected_sha256``."""

    def __init__(
        self,
        message: str,
        *,
        path: Path,
        expected_sha256: str,
        actual_sha256: str | None,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.expected_sha256 = expected_sha256
        self.actual_sha256 = actual_sha256


def canonical_json_bytes(obj: Any) -> bytes:
    """Serialize ``obj`` into canonical compact UTF-8 JSON bytes (rejects NaN/Inf)."""
    return json.dumps(
        obj,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    """Return lowercase 64-character hexadecimal SHA-256 digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    """Compute streaming lowercase hexadecimal SHA-256 digest of a file."""
    file_path = Path(path)
    hasher = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(_CHUNK_SIZE):
            hasher.update(chunk)
    return hasher.hexdigest()


def verify_file_sha256(path: Path | str, expected_sha256: str) -> str:
    """Re-hash ``path`` from disk bytes and assert exact lowercase SHA-256 equality."""
    file_path = Path(path)
    if not isinstance(expected_sha256, str) or not _SHA256_HEX_RE.match(expected_sha256):
        raise FileHashMismatchError(
            f"Expected SHA-256 for {file_path} is not a valid lowercase 64-hex digest: {expected_sha256!r}",
            path=file_path,
            expected_sha256=str(expected_sha256),
            actual_sha256=None,
        )
    if not file_path.is_file():
        raise FileHashMismatchError(
            f"Input file missing for SHA-256 verification: {file_path}",
            path=file_path,
            expected_sha256=expected_sha256,
            actual_sha256=None,
        )
    actual = sha256_file(file_path)
    if actual != expected_sha256:
        raise FileHashMismatchError(
            f"SHA-256 mismatch for {file_path}: expected {expected_sha256}, got {actual}",
            path=file_path,
            expected_sha256=expected_sha256,
            actual_sha256=actual,
        )
    return actual


def validate_json_schema(
    instance: Any,
    schema_path: Path | str,
    *,
    error_cls: type[ContractError] = ContractError,
    label: str = "Schema validation",
) -> None:
    """Validate ``instance`` against a Draft 2020-12 JSON Schema file."""
    resolved_schema = Path(schema_path)
    try:
        schema = json.loads(resolved_schema.read_text(encoding="utf-8"))
    except OSError as exc:
        raise error_cls(f"Failed to read schema at {resolved_schema}: {exc}") from exc

    validator = Draft202012Validator(schema)
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda err: (
            tuple((0, p) if isinstance(p, int) else (1, str(p)) for p in err.absolute_path),
            err.message,
        ),
    )
    if errors:
        first = errors[0]
        loc = ".".join(str(p) for p in first.absolute_path) or "<root>"
        raise error_cls(f"{label} failed at {loc}: {first.message}")


def compute_plan_sha256(plan: Mapping[str, Any]) -> str:
    """Compute canonical ``plan_sha256`` after stripping the top-level self key."""
    stripped = {k: v for k, v in plan.items() if k != PLAN_SHA256_KEY}
    return sha256_bytes(canonical_json_bytes(stripped))


def verify_plan_sha256(plan: Mapping[str, Any]) -> bool:
    """Return True iff ``plan['plan_sha256']`` matches its canonical digest."""
    recorded = plan.get(PLAN_SHA256_KEY)
    if not isinstance(recorded, str) or not _SHA256_HEX_RE.match(recorded):
        return False
    return recorded == compute_plan_sha256(plan)


def validate_structure_plan(
    plan: Mapping[str, Any],
    schema_path: Path | str | None = None,
) -> None:
    """Validate a ``selected_structure_plan`` against schema, canonical hash, and PDB uniqueness."""
    resolved_schema = Path(schema_path) if schema_path is not None else _DEFAULT_PLAN_SCHEMA_PATH
    validate_json_schema(
        plan,
        resolved_schema,
        error_cls=PlanContractError,
        label="Schema validation",
    )

    try:
        expected_digest = compute_plan_sha256(plan)
    except (TypeError, ValueError) as exc:
        raise PlanContractError(f"Canonical plan_sha256 serialization failed: {exc}") from exc

    recorded_digest = plan.get(PLAN_SHA256_KEY)
    if recorded_digest != expected_digest:
        raise PlanContractError(
            f"plan_sha256 mismatch: recorded {recorded_digest!r}, computed {expected_digest!r}"
        )

    seen_pdb_by_target: dict[str, set[str]] = {}
    for target in plan["targets"]:
        target_id = str(target["target_id"])
        seen_pdbs = seen_pdb_by_target.setdefault(target_id, set())
        for candidate in target["ordered_candidates"]:
            raw_pdb = str(candidate["pdb_id"])
            norm_pdb = raw_pdb.strip().upper()
            if norm_pdb in seen_pdbs:
                raise PlanContractError(
                    f"Duplicate pdb_id {raw_pdb!r} within target_id {target_id!r} is forbidden"
                )
            seen_pdbs.add(norm_pdb)
