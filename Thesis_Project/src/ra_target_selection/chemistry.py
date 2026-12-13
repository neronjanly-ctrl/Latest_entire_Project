"""Deterministic W1 ChEMBL chemistry curation and sensitivity analysis (RA-TS-1.1 §7)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from common.hashing import ContractError


class ChemistryContractError(ContractError):
    """Raised when a normalized ChEMBL chemistry record violates its frozen contract."""

    exit_code = 2


@dataclass(frozen=True)
class ChemistryResult:
    activity_records: tuple[dict[str, Any], ...]
    reference_compounds: tuple[dict[str, Any], ...]
    inactive_audit_records: tuple[dict[str, Any], ...]
    chemistry_summary: tuple[dict[str, Any], ...]
    chemistry_sensitivity: tuple[dict[str, Any], ...]
    provisioned_compounds_by_target: Mapping[str, tuple[dict[str, Any], ...]]


def convert_concentration_to_nm(value: Any, unit: str) -> float:
    factors = {"M": 1e9, "mM": 1e6, "uM": 1e3, "µM": 1e3, "nM": 1.0, "pM": 1e-3}
    if unit not in factors:
        raise ChemistryContractError(f"Unsupported concentration unit: {unit!r}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ChemistryContractError(f"Invalid concentration value: {value!r}") from exc
    if not number > 0 or number == float("inf") or number != number:
        raise ChemistryContractError(f"Concentration must be finite and positive: {value!r}")
    return number * factors[unit]


def process_chemistry_records(
    records: Any,
    *,
    config: Mapping[str, Any],
    fp2_validator: Callable[[str], tuple[bool, str | None]] | None = None,
) -> ChemistryResult:
    raise NotImplementedError("A4 RED phase: implement one frozen chemistry slice at a time")


def write_chemistry_outputs(
    result: ChemistryResult,
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    raise NotImplementedError("A4 RED phase: implement deterministic runtime artifact writing")
