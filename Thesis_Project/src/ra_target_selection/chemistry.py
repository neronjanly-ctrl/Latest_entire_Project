"""Deterministic ChEMBL chemistry curation and sensitivity analysis (RA-TS-1.1 §7)."""

from __future__ import annotations

import csv
import json
import math
import os
import re
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

from common.hashing import ContractError, canonical_json_bytes
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import TechnicalBlockedError

_UNIT_TO_NM: dict[str, float] = {
    "M": 1_000_000_000.0,
    "mM": 1_000_000.0,
    "uM": 1_000.0,
    "µM": 1_000.0,
    "nM": 1.0,
    "pM": 0.001,
}
_ENDPOINTS = ("Ki", "Kd", "IC50")
_BINDING_SCOPES = frozenset(
    {
        "SAME_SITE_SUPPORTED",
        "TARGET_ONLY_SITE_UNKNOWN",
        "KNOWN_DIFFERENT_SITE",
        "INCOMPATIBLE_ENTITY",
    }
)
_COMPATIBLE_BINDING_SCOPES = frozenset({"SAME_SITE_SUPPORTED", "TARGET_ONLY_SITE_UNKNOWN"})
_DIRECT_RELATIONS = frozenset({"D", "DIRECT", "DIRECT_SINGLE_PROTEIN"})
_CHEMBL_ID_RE = re.compile(r"^CHEMBL\d+$", re.IGNORECASE)
_INCHIKEY_RE = re.compile(r"^[A-Z]{14}-[A-Z]{10}-[A-Z]$")
_HEAVY_METAL_ATOMIC_NUMBERS = frozenset(
    {
        21, 22, 23, 24, 25, 26, 27, 28, 29, 30,
        39, 40, 41, 42, 43, 44, 45, 46, 47, 48,
        72, 73, 74, 75, 76, 77, 78, 79, 80, 82, 83,
    }
)
_REQUIRED_INPUT_FIELDS = frozenset(
    {
        "activity_id",
        "target_id",
        "target_type",
        "target_taxon_id",
        "target_component_accessions",
        "confidence_score",
        "assay_type",
        "assay_id",
        "standard_type",
        "standard_relation",
        "standard_value",
        "standard_units",
        "data_validity_comment",
        "molecule_chembl_id",
        "parent_chembl_id",
        "document_chembl_id",
    }
)
_DERIVED_ACTIVITY_FIELDS = (
    "reason_codes",
    "processing_status",
    "value_nM",
    "pActivity",
    "parent_inchikey",
    "canonical_isomeric_smiles",
    "bemis_murcko_scaffold",
    "molecular_weight_da",
    "mw_over_1000_flag",
    "fp2_status",
    "duplicate_record",
    "c01_c06_pass",
    "filtered_assay",
)


class ChemistryContractError(ContractError):
    """Raised when a normalized ChEMBL chemistry record violates its frozen contract."""

    exit_code = 2


class ChemistryDependencyError(TechnicalBlockedError):
    """Raised when the frozen RDKit runtime is unavailable."""

    pass


@dataclass(frozen=True)
class ChemistryResult:
    """Deterministic chemistry ledgers, summaries, and WF4/WF5 provisioned compounds."""

    activity_records: tuple[dict[str, Any], ...]
    reference_compounds: tuple[dict[str, Any], ...]
    inactive_audit_records: tuple[dict[str, Any], ...]
    chemistry_summary: tuple[dict[str, Any], ...]
    chemistry_sensitivity: tuple[dict[str, Any], ...]
    provisioned_compounds_by_target: Mapping[str, tuple[dict[str, Any], ...]]
    target_labels: Mapping[str, tuple[str, str]]


@dataclass(frozen=True)
class _Structure:
    parent_inchikey: str
    canonical_isomeric_smiles: str
    bemis_murcko_scaffold: str
    scaffold_key: str
    molecular_weight_da: float
    mw_over_1000_flag: bool
    compatibility_reasons: tuple[str, ...]


@dataclass(frozen=True)
class _PreparedRecord:
    output_index: int
    activity_id: str
    target_id: str
    parent_chembl_id: str
    molecule_chembl_id: str
    assay_id: str
    endpoint: str
    comparable_condition: str
    relation: str
    value_nM: float
    p_activity: float
    document_id: str | None
    binding_scope: str
    annotation: str | None
    structure: _Structure
    filtered_assay: bool
    endpoint_measurement: bool
    inactive_audit: bool
    aggregation_duplicate: bool = False


def convert_concentration_to_nm(value: Any, unit: str) -> float:
    """Convert a positive finite concentration using only the frozen molar-unit whitelist."""
    if unit not in _UNIT_TO_NM:
        raise ChemistryContractError(f"Unsupported concentration unit: {unit!r}")
    if isinstance(value, bool):
        raise ChemistryContractError("Concentration value must be numeric, not boolean")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ChemistryContractError(f"Invalid concentration value: {value!r}") from exc
    if not math.isfinite(number) or number <= 0:
        raise ChemistryContractError(f"Concentration must be finite and positive: {value!r}")
    return number * _UNIT_TO_NM[unit]


def _chemistry_config(config: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(config, Mapping):
        raise ChemistryContractError("config must be a mapping")
    section = config.get("chemistry", config)
    if not isinstance(section, Mapping):
        raise ChemistryContractError("config.chemistry must be a mapping")

    required = {
        "target_type",
        "assay_type",
        "diagnostic_only_assay_types",
        "confidence_score",
        "endpoints",
        "allowed_concentration_units",
        "allow_mass_concentration_conversion",
        "active_max_nM",
        "active_min_pActivity",
        "min_active_unique_fp_ready",
        "sensitivity_min_counts",
        "ki_kd_only_sensitivity_enabled",
        "duplicate_aggregation",
        "allow_cross_endpoint_averaging",
        "same_endpoint_crossing_action",
        "cross_endpoint_ki_kd_active_ic50_inactive_action",
        "cross_endpoint_ki_kd_inactive_ic50_active_action",
        "unresolved_activity_conflict",
        "inactive_audit_min_nM",
        "inactive_audit_exclude_from_primary",
        "exclude_inorganic_carbon_free",
        "exclude_unsupported_heavy_metal_complexes",
        "exclude_polymers_and_macropeptides",
        "max_molecular_weight_da",
        "molecular_weight_report_flag_da",
        "parent_identity_key",
        "fingerprint",
        "bindingdb_enabled",
        "legacy_wf1_wf3_forbidden_for_counting",
    }
    missing = sorted(required.difference(section.keys()))
    if missing:
        raise ChemistryContractError(
            f"Chemistry config is missing required keys: {', '.join(missing)}"
        )

    frozen_values = {
        "target_type": "SINGLE PROTEIN",
        "assay_type": "B",
        "confidence_score": 9,
        "active_max_nM": 10000,
        "active_min_pActivity": 5.0,
        "min_active_unique_fp_ready": 15,
        "inactive_audit_min_nM": 30000,
        "max_molecular_weight_da": 1500.0,
        "molecular_weight_report_flag_da": 1000.0,
        "parent_identity_key": "standard_inchikey_full",
        "fingerprint": "FP2",
        "duplicate_aggregation": "pActivity_median_within_assay_endpoint",
        "same_endpoint_crossing_action": "exclude_as_activity_conflict",
        "cross_endpoint_ki_kd_active_ic50_inactive_action": (
            "retain_and_flag_cross_endpoint_shift"
        ),
        "cross_endpoint_ki_kd_inactive_ic50_active_action": "exclude_as_activity_conflict",
        "unresolved_activity_conflict": "exclude_from_count",
    }
    for key, expected in frozen_values.items():
        if section.get(key) != expected:
            raise ChemistryContractError(
                f"Frozen chemistry config mismatch for {key!r}: "
                f"expected {expected!r}, got {section.get(key)!r}"
            )

    boolean_rules = (
        "allow_mass_concentration_conversion",
        "allow_cross_endpoint_averaging",
        "inactive_audit_exclude_from_primary",
        "exclude_inorganic_carbon_free",
        "exclude_unsupported_heavy_metal_complexes",
        "exclude_polymers_and_macropeptides",
        "ki_kd_only_sensitivity_enabled",
        "legacy_wf1_wf3_forbidden_for_counting",
    )
    expected_booleans = {
        "allow_mass_concentration_conversion": False,
        "allow_cross_endpoint_averaging": False,
        "inactive_audit_exclude_from_primary": True,
        "exclude_inorganic_carbon_free": True,
        "exclude_unsupported_heavy_metal_complexes": True,
        "exclude_polymers_and_macropeptides": True,
        "ki_kd_only_sensitivity_enabled": True,
        "legacy_wf1_wf3_forbidden_for_counting": True,
    }
    for key in boolean_rules:
        if section.get(key) is not expected_booleans[key]:
            raise ChemistryContractError(
                f"Frozen chemistry config requires {key}={expected_booleans[key]!r}"
            )

    endpoints = tuple(section["endpoints"])
    if set(endpoints) != set(_ENDPOINTS):
        raise ChemistryContractError(f"Chemistry endpoints must be exactly {_ENDPOINTS!r}")
    units = tuple(section["allowed_concentration_units"])
    if set(units) != set(_UNIT_TO_NM):
        raise ChemistryContractError(
            "allowed_concentration_units must match the frozen pure-molar whitelist"
        )
    diagnostic_types = section["diagnostic_only_assay_types"]
    if not isinstance(diagnostic_types, (list, tuple)) or "F" not in diagnostic_types:
        raise ChemistryContractError("diagnostic_only_assay_types must include F")
    if section["bindingdb_enabled"] is not False:
        raise ChemistryContractError("A4 chemistry input is frozen to ChEMBL; BindingDB must remain disabled")

    thresholds = tuple(section["sensitivity_min_counts"])
    if thresholds != (10, 15, 20):
        raise ChemistryContractError("sensitivity_min_counts must be [10, 15, 20]")
    return section


def _required_text(row: Mapping[str, Any], field: str, location: str) -> str:
    value = row.get(field)
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not str(value).strip():
        raise ChemistryContractError(f"{location}: {field} must be a non-empty string or ID")
    return str(value).strip()


def _exact_integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or not number.is_integer():
        return None
    return int(number)


def _validate_input_records(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(records, (str, bytes, Mapping)):
        raise ChemistryContractError("records must be an iterable of activity-record mappings")
    try:
        materialized = list(records)
    except TypeError as exc:
        raise ChemistryContractError("records must be iterable") from exc

    validated: list[dict[str, Any]] = []
    activity_id_payloads: dict[str, bytes] = {}
    for index, raw in enumerate(materialized):
        location = f"activity row {index + 1}"
        if not isinstance(raw, Mapping):
            raise ChemistryContractError(f"{location} must be a mapping")
        missing = sorted(_REQUIRED_INPUT_FIELDS.difference(raw.keys()))
        if missing:
            raise ChemistryContractError(
                f"{location}: missing required ChEMBL join fields: {', '.join(missing)}"
            )
        row = dict(raw)
        row["activity_id"] = _required_text(row, "activity_id", location)
        row["assay_id"] = _required_text(row, "assay_id", location)
        row["target_id"] = _required_text(row, "target_id", location)
        if not row["target_id"].startswith("UP:") or not row["target_id"][3:]:
            raise ChemistryContractError(f"{location}: target_id must use UP:<canonical accession>")
        row["molecule_chembl_id"] = _required_text(row, "molecule_chembl_id", location).upper()
        row["parent_chembl_id"] = _required_text(row, "parent_chembl_id", location).upper()
        if not _CHEMBL_ID_RE.fullmatch(row["molecule_chembl_id"]):
            raise ChemistryContractError(f"{location}: invalid molecule_chembl_id")
        if not _CHEMBL_ID_RE.fullmatch(row["parent_chembl_id"]):
            raise ChemistryContractError(f"{location}: invalid parent_chembl_id")

        components = row.get("target_component_accessions")
        if not isinstance(components, (list, tuple)) or any(
            not isinstance(item, str) for item in components
        ):
            raise ChemistryContractError(
                f"{location}: target_component_accessions must be a list of accessions"
            )
        row["target_component_accessions"] = [item.strip().upper() for item in components]

        for field in ("target_taxon_id", "confidence_score"):
            parsed = _exact_integer(row[field])
            if parsed is None:
                raise ChemistryContractError(f"{location}: {field} must be an exact integer")
            row[field] = parsed

        smiles = row.get("parent_smiles") or row.get("canonical_smiles")
        if not isinstance(smiles, str) or not smiles.strip():
            raise ChemistryContractError(
                f"{location}: parent_smiles or canonical_smiles is required"
            )
        row["_chemistry_parent_smiles"] = smiles.strip()
        document = row.get("document_chembl_id")
        row["document_chembl_id"] = (
            str(document).strip() if document is not None and str(document).strip() else None
        )

        try:
            payload = canonical_json_bytes(_json_safe(row))
        except (TypeError, ValueError) as exc:
            raise ChemistryContractError(
                f"{location}: activity record is not JSON-compatible: {exc}"
            ) from exc
        activity_id = row["activity_id"]
        previous = activity_id_payloads.get(activity_id)
        if previous is not None and previous != payload:
            raise ChemistryContractError(
                f"{location}: activity_id {activity_id!r} maps to conflicting activity rows"
            )
        activity_id_payloads[activity_id] = payload
        validated.append(row)
    return validated


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        safe_items = [_json_safe(item) for item in value]
        return sorted(
            safe_items,
            key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False),
        )
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            return "NaN"
        return "Infinity" if value > 0 else "-Infinity"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _target_mapping_reason(row: Mapping[str, Any], config: Mapping[str, Any]) -> str | None:
    target_type = str(row.get("target_type") or "").strip().upper()
    if target_type != str(config["target_type"]).upper():
        return "NO_DIRECT_TARGET_MAPPING"
    if row["target_taxon_id"] != 9606:
        return "NO_DIRECT_TARGET_MAPPING"

    components = row["target_component_accessions"]
    accession = row["target_id"][3:].strip().upper()
    if len(components) != 1 or components[0] != accession:
        return "NO_DIRECT_TARGET_MAPPING"

    if "target_component_count" in row and row["target_component_count"] is not None:
        component_count = _exact_integer(row["target_component_count"])
        if component_count != 1:
            return "NO_DIRECT_TARGET_MAPPING"

    component_taxa = row.get("target_component_taxon_ids")
    if component_taxa is not None:
        if not isinstance(component_taxa, (list, tuple)) or len(component_taxa) != 1:
            return "NO_DIRECT_TARGET_MAPPING"
        component_taxon = _exact_integer(component_taxa[0])
        if component_taxon != 9606:
            return "NO_DIRECT_TARGET_MAPPING"

    if "target_relation" in row and row["target_relation"] is not None:
        relation = str(row["target_relation"]).strip().upper()
        if relation not in _DIRECT_RELATIONS:
            return "NO_DIRECT_TARGET_MAPPING"
    if row["confidence_score"] != int(config["confidence_score"]):
        return "ACTIVITY_MAPPING_AMBIGUOUS"
    return None


def _rdkit_modules() -> tuple[Any, Any, Any, Any, Any]:
    try:
        from rdkit import Chem
        from rdkit.Chem import Descriptors, rdMolDescriptors
        from rdkit.Chem.MolStandardize import rdMolStandardize
        from rdkit.Chem.Scaffolds import MurckoScaffold
    except ImportError as exc:
        raise ChemistryDependencyError(
            "RDKit is required by A4; install the frozen configs/requirements_wave1a.lock"
        ) from exc
    return Chem, Descriptors, rdMolDescriptors, rdMolStandardize, MurckoScaffold


def _optional_bool(row: Mapping[str, Any], field: str) -> bool:
    value = row.get(field)
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in {0, 1}:
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no", ""}:
            return False
    raise ChemistryContractError(f"{field} must be a boolean when provided")


def _normalize_parent_structure(row: Mapping[str, Any], config: Mapping[str, Any]) -> _Structure:
    Chem, Descriptors, rdMolDescriptors, rdMolStandardize, MurckoScaffold = _rdkit_modules()
    smiles = row["_chemistry_parent_smiles"]
    molecule = Chem.MolFromSmiles(smiles)
    if molecule is None:
        raise ChemistryContractError("IDENTITY_AMBIGUOUS: RDKit could not parse parent SMILES")

    has_heavy_metal = any(
        atom.GetAtomicNum() in _HEAVY_METAL_ATOMIC_NUMBERS for atom in molecule.GetAtoms()
    )
    fragments = Chem.GetMolFrags(molecule, asMols=True, sanitizeFrags=True)
    organic_fragments = [
        fragment
        for fragment in fragments
        if any(atom.GetAtomicNum() == 6 for atom in fragment.GetAtoms())
    ]
    if len(organic_fragments) > 1:
        raise ChemistryContractError(
            "IDENTITY_AMBIGUOUS: parent structure contains multiple independent organic fragments"
        )

    compatibility_reasons: list[str] = []
    if has_heavy_metal and config["exclude_unsupported_heavy_metal_complexes"]:
        compatibility_reasons.append("UNSUPPORTED_HEAVY_METAL_COMPLEX")

    if not organic_fragments:
        if not has_heavy_metal and config["exclude_inorganic_carbon_free"]:
            compatibility_reasons.append("INORGANIC_COMPOUND")
        try:
            inchi_key = Chem.MolToInchiKey(molecule)
            canonical_smiles = Chem.MolToSmiles(molecule, canonical=True, isomericSmiles=True)
        except Exception as exc:
            raise ChemistryContractError(
                "IDENTITY_AMBIGUOUS: unable to identify inorganic parent structure"
            ) from exc
        if not inchi_key:
            raise ChemistryContractError("IDENTITY_AMBIGUOUS: Standard InChIKey is unavailable")
        return _Structure(
            parent_inchikey=inchi_key,
            canonical_isomeric_smiles=canonical_smiles,
            bemis_murcko_scaffold="",
            scaffold_key="INORGANIC",
            molecular_weight_da=float(Descriptors.MolWt(molecule)),
            mw_over_1000_flag=float(Descriptors.MolWt(molecule))
            > float(config["molecular_weight_report_flag_da"]),
            compatibility_reasons=tuple(sorted(set(compatibility_reasons))),
        )

    try:
        cleaned = rdMolStandardize.Cleanup(molecule)
        parent = rdMolStandardize.FragmentParent(cleaned)
        parent_fragments = Chem.GetMolFrags(parent, asMols=True, sanitizeFrags=True)
        parent_organic = [
            fragment
            for fragment in parent_fragments
            if any(atom.GetAtomicNum() == 6 for atom in fragment.GetAtoms())
        ]
        if len(parent_organic) != 1:
            raise ChemistryContractError(
                "IDENTITY_AMBIGUOUS: RDKit parent standardization did not yield one organic parent"
            )
        if any(
            atom.GetAtomicNum() in _HEAVY_METAL_ATOMIC_NUMBERS for atom in parent.GetAtoms()
        ) and config["exclude_unsupported_heavy_metal_complexes"]:
            compatibility_reasons.append("UNSUPPORTED_HEAVY_METAL_COMPLEX")

        molecule_type = str(row.get("molecule_type") or "").strip().upper()
        polymer_types = {"POLYMER", "PROTEIN", "BIOPOLYMER", "OLIGOSACCHARIDE"}
        is_polymer = _optional_bool(row, "is_polymer") or molecule_type in polymer_types
        is_peptide = _optional_bool(row, "is_peptide")
        amide_bonds = int(rdMolDescriptors.CalcNumAmideBonds(parent))
        molecular_weight = float(Descriptors.MolWt(parent))

        if config["exclude_polymers_and_macropeptides"] and (
            is_polymer or (is_peptide and (amide_bonds > 10 or molecular_weight > 500.0))
            or amide_bonds >= 10
        ):
            compatibility_reasons.append("POLYMER_OR_MACROPEPTIDE")
        if molecular_weight > float(config["max_molecular_weight_da"]):
            compatibility_reasons.append("MOLECULAR_WEIGHT_ABOVE_MAXIMUM")

        canonical_smiles = Chem.MolToSmiles(parent, canonical=True, isomericSmiles=True)
        inchi_key = Chem.MolToInchiKey(parent)
        if not _INCHIKEY_RE.fullmatch(inchi_key or ""):
            raise ChemistryContractError(
                "IDENTITY_AMBIGUOUS: full Standard InChIKey could not be generated"
            )
        scaffold = MurckoScaffold.GetScaffoldForMol(parent)
        scaffold_smiles = (
            Chem.MolToSmiles(scaffold, canonical=True, isomericSmiles=True)
            if scaffold is not None and scaffold.GetNumAtoms()
            else ""
        )
    except ChemistryContractError:
        raise
    except Exception as exc:
        raise ChemistryContractError(
            f"IDENTITY_AMBIGUOUS: RDKit parent normalization failed ({type(exc).__name__})"
        ) from exc

    return _Structure(
        parent_inchikey=inchi_key,
        canonical_isomeric_smiles=canonical_smiles,
        bemis_murcko_scaffold=scaffold_smiles,
        scaffold_key=scaffold_smiles or "ACYCLIC",
        molecular_weight_da=molecular_weight,
        mw_over_1000_flag=molecular_weight
        > float(config["molecular_weight_report_flag_da"]),
        compatibility_reasons=tuple(sorted(set(compatibility_reasons))),
    )


def _citation_identifier(row: Mapping[str, Any]) -> str | None:
    pmid = row.get("pmid")
    if pmid is not None and str(pmid).strip():
        normalized_pmid = re.sub(r"^pmid\s*:\s*", "", str(pmid).strip(), flags=re.IGNORECASE)
        return f"PMID:{normalized_pmid}"
    doi = row.get("doi")
    if doi is not None and str(doi).strip():
        normalized_doi = str(doi).strip().casefold()
        normalized_doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", normalized_doi)
        normalized_doi = re.sub(r"^doi\s*:\s*", "", normalized_doi)
        return f"DOI:{normalized_doi}"
    document_id = row.get("document_chembl_id")
    if document_id is not None and str(document_id).strip():
        return f"CHEMBL_DOC:{str(document_id).strip().upper()}"
    return None


def _activity_annotation(row: Mapping[str, Any]) -> str | None:
    classification = str(row.get("activity_classification") or "").strip().upper()
    if classification in {"INACTIVE", "NOT_ACTIVE", "NO_ACTIVITY", "NEGATIVE"}:
        return "INACTIVE"
    if classification in {"ACTIVE", "POTENT", "POSITIVE"}:
        return "ACTIVE"
    comment = str(row.get("activity_comment") or "").strip().casefold()
    if re.search(r"\b(inactive|not active|no activity|no binding|no inhibition|no effect)\b", comment):
        return "INACTIVE"
    return None


def _condition_key(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(_json_safe(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return str(value).strip()


def _new_activity_output(row: Mapping[str, Any]) -> dict[str, Any]:
    output = _json_safe(row)
    output.pop("_chemistry_parent_smiles", None)
    for field in _DERIVED_ACTIVITY_FIELDS:
        output[field] = [] if field == "reason_codes" else None
    output["processing_status"] = "EXCLUDED"
    output["fp2_status"] = "NOT_ATTEMPTED"
    output["duplicate_record"] = False
    output["c01_c06_pass"] = False
    output["filtered_assay"] = False
    return output


def _add_reason(output: dict[str, Any], reason: str) -> None:
    reasons = set(output.get("reason_codes") or [])
    reasons.add(reason)
    output["reason_codes"] = sorted(reasons)


def _prepare_record(
    row: Mapping[str, Any],
    output_index: int,
    config: Mapping[str, Any],
) -> tuple[_PreparedRecord | None, dict[str, Any], str | None]:
    output = _new_activity_output(row)
    mapping_reason = _target_mapping_reason(row, config)
    if mapping_reason:
        _add_reason(output, mapping_reason)
        output["processing_status"] = "EXCLUDED_TARGET_MAPPING"
        return None, output, None

    assay_type = str(row.get("assay_type") or "").strip().upper()
    if assay_type in {str(value).upper() for value in config["diagnostic_only_assay_types"]}:
        _add_reason(output, "DIAGNOSTIC_ONLY_F_ASSAY")
        output["processing_status"] = "DIAGNOSTIC_ONLY"
        return None, output, "F"
    if assay_type != str(config["assay_type"]).upper():
        _add_reason(output, "ASSAY_TYPE_NOT_BINDING")
        output["processing_status"] = "EXCLUDED_ASSAY_TYPE"
        return None, output, None

    endpoint_lookup = {str(value).casefold(): str(value) for value in config["endpoints"]}
    endpoint = endpoint_lookup.get(str(row.get("standard_type") or "").strip().casefold())
    if endpoint is None:
        _add_reason(output, "ENDPOINT_NOT_SUPPORTED")
        output["processing_status"] = "EXCLUDED_ENDPOINT"
        return None, output, None

    unit = row.get("standard_units")
    if unit not in config["allowed_concentration_units"] or unit not in _UNIT_TO_NM:
        _add_reason(output, "UNIT_NOT_ALLOWED")
        output["processing_status"] = "EXCLUDED_UNIT"
        return None, output, None
    try:
        value_nm = convert_concentration_to_nm(row.get("standard_value"), str(unit))
    except ChemistryContractError:
        _add_reason(output, "INVALID_VALUE")
        output["processing_status"] = "EXCLUDED_VALUE"
        return None, output, None

    relation = str(row.get("standard_relation") or "").strip()
    inactive_audit = (
        value_nm > float(config["inactive_audit_min_nM"]) and relation in {"=", ">", ">="}
    )
    if relation != "=" and not inactive_audit:
        _add_reason(output, "NON_EQUAL_RELATION")
        output["processing_status"] = "EXCLUDED_RELATION"
        return None, output, None

    validity_comment = row.get("data_validity_comment")
    if validity_comment is not None and str(validity_comment).strip():
        if str(validity_comment).strip().casefold() != "manually validated":
            _add_reason(output, "DATA_VALIDITY_REVIEW_REQUIRED")
            output["processing_status"] = "PENDING_DATA_VALIDITY_REVIEW"
            return None, output, None

    output["c01_c06_pass"] = relation == "="
    output["filtered_assay"] = relation == "="
    output["value_nM"] = value_nm
    output["pActivity"] = -math.log10(value_nm * 1e-9)

    binding_scope = str(row.get("binding_scope") or "TARGET_ONLY_SITE_UNKNOWN").strip().upper()
    if binding_scope not in _BINDING_SCOPES:
        raise ChemistryContractError(
            f"activity {row['activity_id']}: unsupported binding_scope {binding_scope!r}"
        )

    try:
        structure = _normalize_parent_structure(row, config)
    except ChemistryContractError as exc:
        message = str(exc)
        reason = next(
            (
                code
                for code in (
                    "IDENTITY_AMBIGUOUS",
                    "UNSUPPORTED_HEAVY_METAL_COMPLEX",
                    "INORGANIC_COMPOUND",
                    "POLYMER_OR_MACROPEPTIDE",
                    "MOLECULAR_WEIGHT_ABOVE_MAXIMUM",
                )
                if code in message
            ),
            "IDENTITY_AMBIGUOUS",
        )
        _add_reason(output, reason)
        output["processing_status"] = "EXCLUDED_STRUCTURE"
        return None, output, None

    value_pactivity = -math.log10(value_nm * 1e-9)
    output["value_nM"] = value_nm
    output["pActivity"] = value_pactivity
    output["parent_inchikey"] = structure.parent_inchikey
    output["canonical_isomeric_smiles"] = structure.canonical_isomeric_smiles
    output["bemis_murcko_scaffold"] = structure.bemis_murcko_scaffold
    output["molecular_weight_da"] = structure.molecular_weight_da
    output["mw_over_1000_flag"] = structure.mw_over_1000_flag
    output["binding_scope"] = binding_scope
    output["comparable_condition_key"] = _condition_key(row.get("comparable_condition"))

    for reason in structure.compatibility_reasons:
        _add_reason(output, reason)
    if structure.compatibility_reasons:
        output["processing_status"] = "EXCLUDED_CHEMISTRY_COMPATIBILITY"
    if binding_scope in {"KNOWN_DIFFERENT_SITE", "INCOMPATIBLE_ENTITY"}:
        _add_reason(output, "ENTITY_SITE_INCOMPATIBLE")
        output["processing_status"] = "EXCLUDED_BINDING_SCOPE"

    if inactive_audit:
        _add_reason(output, "INACTIVE_AUDIT_ONLY")
        if relation != "=":
            _add_reason(output, "NON_EQUAL_RELATION")
        output["processing_status"] = "INACTIVE_AUDIT_ONLY"
    elif value_nm > float(config["active_max_nM"]):
        _add_reason(output, "NOT_ACTIVE_THRESHOLD")
        output["processing_status"] = "INACTIVE_MEASUREMENT"
    else:
        output["processing_status"] = "READY_FOR_ACTIVITY_AGGREGATION"

    output["fp2_status"] = "NOT_ATTEMPTED"
    prepared = _PreparedRecord(
        output_index=output_index,
        activity_id=row["activity_id"],
        target_id=row["target_id"],
        parent_chembl_id=row["parent_chembl_id"],
        molecule_chembl_id=row["molecule_chembl_id"],
        assay_id=row["assay_id"],
        endpoint=endpoint,
        comparable_condition=output["comparable_condition_key"],
        relation=relation,
        value_nM=value_nm,
        p_activity=value_pactivity,
        document_id=_citation_identifier(row),
        binding_scope=binding_scope,
        annotation=_activity_annotation(row),
        structure=structure,
        filtered_assay=relation == "=",
        endpoint_measurement=relation == "=" or inactive_audit,
        inactive_audit=inactive_audit,
    )
    return prepared, output, None


def _measurement_dedup_key(
    prepared: _PreparedRecord,
) -> tuple[Any, ...]:
    if prepared.document_id:
        return (
            "citation",
            prepared.target_id,
            prepared.structure.parent_inchikey,
            prepared.assay_id,
            prepared.endpoint,
            prepared.comparable_condition,
            round(prepared.value_nM, 12),
            prepared.relation,
            prepared.document_id,
            prepared.annotation,
        )
    return (
        "record",
        prepared.target_id,
        prepared.structure.parent_inchikey,
        prepared.assay_id,
        prepared.endpoint,
        prepared.comparable_condition,
        round(prepared.value_nM, 12),
        prepared.relation,
        prepared.molecule_chembl_id,
        prepared.annotation,
    )


def _endpoint_state(rows: list[_PreparedRecord], active_max_nM: float) -> str:
    if not rows:
        return "NOT_EVALUATED"
    has_active = any(row.value_nM <= active_max_nM for row in rows)
    has_inactive = any(row.value_nM > active_max_nM for row in rows)
    has_explicit_inactive = any(row.annotation == "INACTIVE" for row in rows)
    has_explicit_active = any(row.annotation == "ACTIVE" for row in rows)
    if (
        (has_active and has_inactive)
        or (has_active and has_explicit_inactive)
        or (has_inactive and has_explicit_active)
    ):
        return "CONFLICT"
    if has_active:
        return "ACTIVE"
    if has_inactive or has_explicit_inactive:
        return "INACTIVE"
    return "NOT_EVALUATED"


def _assay_endpoint_summaries(
    rows: list[_PreparedRecord],
    active_max_nM: float,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    grouped: dict[tuple[str, str, str], list[_PreparedRecord]] = defaultdict(list)
    for row in rows:
        if row.relation == "=":
            grouped[(row.assay_id, row.endpoint, row.comparable_condition)].append(row)

    summaries: list[dict[str, Any]] = []
    endpoint_group_medians: dict[str, list[float]] = defaultdict(list)
    for (assay_id, endpoint, condition), group_rows in sorted(grouped.items()):
        p_activities = [row.p_activity for row in group_rows]
        group_state = _endpoint_state(group_rows, active_max_nM)
        median_p_activity = float(median(p_activities))
        endpoint_group_medians[endpoint].append(median_p_activity)
        summaries.append(
            {
                "assay_id": assay_id,
                "endpoint": endpoint,
                "comparable_condition": condition,
                "n_measurements": len(group_rows),
                "median_pactivity": median_p_activity,
                "endpoint_state": group_state,
                "activity_ids": sorted({row.activity_id for row in group_rows}),
            }
        )
    endpoint_medians = {
        endpoint: float(median(values))
        for endpoint, values in sorted(endpoint_group_medians.items())
        if values
    }
    return summaries, endpoint_medians


def _fp2_result(
    smiles: str,
    validator: Callable[[str], tuple[bool, str | None]] | None,
) -> tuple[str, str | None, str | None]:
    if validator is None:
        return "NOT_VALIDATED", None, None
    try:
        response = validator(smiles)
    except Exception as exc:
        return "FAILED", None, type(exc).__name__
    if not isinstance(response, tuple) or len(response) != 2:
        raise ChemistryContractError("fp2_validator must return (ok: bool, fp_hash: str | None)")
    ok, fp_hash = response
    if not isinstance(ok, bool):
        raise ChemistryContractError("fp2_validator result[0] must be a boolean")
    if fp_hash is not None and not isinstance(fp_hash, str):
        raise ChemistryContractError("fp2_validator result[1] must be a string or None")
    if fp_hash is not None and not fp_hash.strip():
        fp_hash = None
    if ok:
        return "READY", fp_hash, None
    return "FAILED", fp_hash, "FP2_VALIDATION_FAILED"


def _parent_compound(
    target_id: str,
    inchikey: str,
    rows: list[_PreparedRecord],
    activity_outputs: list[dict[str, Any]],
    config: Mapping[str, Any],
    fp2_validator: Callable[[str], tuple[bool, str | None]] | None,
) -> dict[str, Any]:
    structure = rows[0].structure
    parent_ids = sorted({row.parent_chembl_id for row in rows})
    molecule_ids = sorted({row.molecule_chembl_id for row in rows})
    all_reason_codes = {
        reason
        for row in rows
        for reason in activity_outputs[row.output_index]["reason_codes"]
    }
    structure_reasons = set(structure.compatibility_reasons)
    compatible_rows = [
        row
        for row in rows
        if row.binding_scope in _COMPATIBLE_BINDING_SCOPES
        and not row.structure.compatibility_reasons
        and row.endpoint_measurement
        and not activity_outputs[row.output_index]["duplicate_record"]
    ]

    if not compatible_rows and any(
        row.binding_scope in {"KNOWN_DIFFERENT_SITE", "INCOMPATIBLE_ENTITY"} for row in rows
    ):
        all_reason_codes.add("ENTITY_SITE_INCOMPATIBLE")
    elif compatible_rows:
        all_reason_codes.discard("ENTITY_SITE_INCOMPATIBLE")
    all_reason_codes.update(structure_reasons)

    endpoint_rows: dict[str, list[_PreparedRecord]] = defaultdict(list)
    for row in compatible_rows:
        endpoint_rows[row.endpoint].append(row)
    endpoint_states = {
        endpoint: _endpoint_state(endpoint_rows.get(endpoint, []), float(config["active_max_nM"]))
        for endpoint in _ENDPOINTS
    }
    same_endpoint_conflict = any(state == "CONFLICT" for state in endpoint_states.values())
    high_active = any(endpoint_states[endpoint] == "ACTIVE" for endpoint in ("Ki", "Kd"))
    high_inactive = any(endpoint_states[endpoint] == "INACTIVE" for endpoint in ("Ki", "Kd"))
    ic50_state = endpoint_states["IC50"]
    cross_endpoint_shift = high_active and ic50_state == "INACTIVE"
    reverse_cross_endpoint_conflict = (
        not high_active and high_inactive and ic50_state == "ACTIVE"
    )
    activity_conflict = same_endpoint_conflict or reverse_cross_endpoint_conflict

    has_active_endpoint = high_active or ic50_state == "ACTIVE"
    structure_blocked = bool(structure_reasons)
    scope_blocked = not compatible_rows
    is_active = has_active_endpoint and not activity_conflict and not structure_blocked and not scope_blocked

    assay_summaries, endpoint_pactivity_medians = _assay_endpoint_summaries(
        compatible_rows, float(config["active_max_nM"])
    )
    if activity_conflict:
        all_reason_codes.add("ACTIVITY_CONFLICT")
        for row in compatible_rows:
            _add_reason(activity_outputs[row.output_index], "ACTIVITY_CONFLICT")
            activity_outputs[row.output_index]["processing_status"] = "EXCLUDED_ACTIVITY_CONFLICT"
    if cross_endpoint_shift and is_active:
        all_reason_codes.add("CROSS_ENDPOINT_SHIFT")
        for row in compatible_rows:
            _add_reason(activity_outputs[row.output_index], "CROSS_ENDPOINT_SHIFT")

    binding_scopes = sorted({row.binding_scope for row in compatible_rows})
    binding_scope = (
        "SAME_SITE_SUPPORTED"
        if "SAME_SITE_SUPPORTED" in binding_scopes
        else "TARGET_ONLY_SITE_UNKNOWN"
        if binding_scopes
        else next((row.binding_scope for row in rows), "TARGET_ONLY_SITE_UNKNOWN")
    )

    fp2_status = "NOT_APPLICABLE"
    fp2_hash: str | None = None
    fp2_error: str | None = None
    if is_active:
        fp2_status, fp2_hash, fp2_error = _fp2_result(
            structure.canonical_isomeric_smiles, fp2_validator
        )
        if fp2_status == "FAILED":
            all_reason_codes.add("FP_GENERATION_FAILED")
            for row in compatible_rows:
                _add_reason(activity_outputs[row.output_index], "FP_GENERATION_FAILED")
                activity_outputs[row.output_index]["fp2_status"] = "FAILED"
                activity_outputs[row.output_index]["processing_status"] = "FP2_FAILED"
        elif fp2_status == "READY":
            for row in compatible_rows:
                activity_outputs[row.output_index]["fp2_status"] = "READY"
        else:
            for row in compatible_rows:
                activity_outputs[row.output_index]["fp2_status"] = "NOT_VALIDATED"

    if structure_blocked:
        compound_status = "EXCLUDED_CHEMISTRY_COMPATIBILITY"
    elif scope_blocked:
        compound_status = "EXCLUDED_BINDING_SCOPE"
    elif activity_conflict:
        compound_status = "ACTIVITY_CONFLICT"
    elif is_active:
        compound_status = "ACTIVE"
    elif endpoint_rows:
        compound_status = "INACTIVE"
    else:
        compound_status = "NO_ELIGIBLE_ACTIVITY"

    return {
        "target_id": target_id,
        "parent_chembl_id": parent_ids[0],
        "parent_chembl_ids": parent_ids,
        "molecule_chembl_ids": molecule_ids,
        "parent_inchikey": inchikey,
        "canonical_isomeric_smiles": structure.canonical_isomeric_smiles,
        "bemis_murcko_scaffold": structure.bemis_murcko_scaffold,
        "scaffold_key": structure.scaffold_key,
        "molecular_weight_da": structure.molecular_weight_da,
        "mw_over_1000_flag": structure.mw_over_1000_flag,
        "binding_scope": binding_scope,
        "endpoint_states": endpoint_states,
        "endpoint_pactivity_medians": endpoint_pactivity_medians,
        "assay_endpoint_summaries": assay_summaries,
        "independent_activity_ids": sorted(
            {activity_outputs[row.output_index]["activity_id"] for row in rows}
        ),
        "n_activity_records": len(rows),
        "reason_codes": sorted(all_reason_codes),
        "compound_status": compound_status,
        "is_active": is_active,
        "has_ki_kd_active": high_active and not activity_conflict,
        "cross_endpoint_shift": cross_endpoint_shift and is_active,
        "fp2_status": fp2_status,
        "fp2_hash": fp2_hash,
        "fp2_error_type": fp2_error,
    }


def _target_labels(rows: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    values: dict[str, dict[str, set[str]]] = defaultdict(
        lambda: {"protein": set(), "organism": set()}
    )
    for row in rows:
        target_id = row["target_id"]
        protein = row.get("protein_symbol") or row.get("gene_symbol")
        organism = row.get("organism_symbol")
        if isinstance(protein, str) and protein.strip():
            values[target_id]["protein"].add(protein.strip())
        if isinstance(organism, str) and organism.strip():
            values[target_id]["organism"].add(organism.strip())
    labels: dict[str, tuple[str, str]] = {}
    for target_id, fields in values.items():
        if len(fields["protein"]) > 1 or len(fields["organism"]) > 1:
            raise ChemistryContractError(
                f"Conflicting protein/organism labels for target_id {target_id!r}"
            )
        labels[target_id] = (
            next(iter(fields["protein"]), ""),
            next(iter(fields["organism"]), ""),
        )
    return labels


def process_chemistry_records(
    records: Iterable[Mapping[str, Any]],
    *,
    config: Mapping[str, Any],
    fp2_validator: Callable[[str], tuple[bool, str | None]] | None = None,
) -> ChemistryResult:
    """Apply frozen C01-C10 rules to normalized ChEMBL rows without calling legacy WF1-WF3.

    Required input fields describe the already joined UniProt -> target/components -> assay ->
    activity -> molecule/parent -> document record. RDKit standardizes the ChEMBL parent;
    FP2 readiness is counted only when an explicit validator reports success.
    """
    chemistry = _chemistry_config(config)
    input_rows = _validate_input_records(records)
    if not input_rows:
        return ChemistryResult((), (), (), (), (), {}, {})

    activity_outputs: list[dict[str, Any]] = []
    prepared_rows: list[_PreparedRecord] = []
    f_assays_by_target: dict[str, set[str]] = defaultdict(set)
    filtered_assays_by_target: dict[str, set[str]] = defaultdict(set)
    raw_count_by_target: dict[str, int] = defaultdict(int)

    for index, row in enumerate(input_rows):
        raw_count_by_target[row["target_id"]] += 1
        prepared, output, diagnostic_assay_type = _prepare_record(row, index, chemistry)
        activity_outputs.append(output)
        if diagnostic_assay_type == "F":
            f_assays_by_target[row["target_id"]].add(row["assay_id"])
        if output.get("filtered_assay"):
            filtered_assays_by_target[row["target_id"]].add(row["assay_id"])
        if prepared is not None:
            prepared_rows.append(prepared)

    # Detect a ChEMBL parent ID that points to more than one standardized full InChIKey.
    parent_id_to_keys: dict[str, set[str]] = defaultdict(set)
    for row in prepared_rows:
        parent_id_to_keys[row.parent_chembl_id].add(row.structure.parent_inchikey)
    ambiguous_parent_ids = {
        parent_id for parent_id, keys in parent_id_to_keys.items() if len(keys) > 1
    }
    if ambiguous_parent_ids:
        for row in prepared_rows:
            if row.parent_chembl_id in ambiguous_parent_ids:
                _add_reason(activity_outputs[row.output_index], "IDENTITY_AMBIGUOUS")
                activity_outputs[row.output_index]["processing_status"] = "EXCLUDED_PARENT_IDENTITY"

    # Preserve every raw activity row, but prevent duplicate activity IDs/citations inflating counts.
    seen_raw_payloads: set[bytes] = set()
    seen_measurements: set[tuple[Any, ...]] = set()
    prepared_with_dedup: list[_PreparedRecord] = []
    for row in prepared_rows:
        output = activity_outputs[row.output_index]
        raw_payload = canonical_json_bytes(_json_safe(input_rows[row.output_index]))
        duplicate = raw_payload in seen_raw_payloads
        seen_raw_payloads.add(raw_payload)
        measurement_key = _measurement_dedup_key(row)
        if not duplicate and measurement_key in seen_measurements:
            duplicate = True
        if not duplicate:
            seen_measurements.add(measurement_key)
        output["duplicate_record"] = duplicate
        prepared_with_dedup.append(
            _PreparedRecord(
                output_index=row.output_index,
                activity_id=row.activity_id,
                target_id=row.target_id,
                parent_chembl_id=row.parent_chembl_id,
                molecule_chembl_id=row.molecule_chembl_id,
                assay_id=row.assay_id,
                endpoint=row.endpoint,
                comparable_condition=row.comparable_condition,
                relation=row.relation,
                value_nM=row.value_nM,
                p_activity=row.p_activity,
                document_id=row.document_id,
                binding_scope=row.binding_scope,
                annotation=row.annotation,
                structure=row.structure,
                filtered_assay=row.filtered_assay,
                endpoint_measurement=row.endpoint_measurement,
                inactive_audit=row.inactive_audit,
                aggregation_duplicate=duplicate,
            )
        )

    parent_groups: dict[tuple[str, str], list[_PreparedRecord]] = defaultdict(list)
    for row in prepared_with_dedup:
        if row.parent_chembl_id in ambiguous_parent_ids:
            continue
        parent_groups[(row.target_id, row.structure.parent_inchikey)].append(row)

    compounds: list[dict[str, Any]] = []
    compounds_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (target_id, inchikey), group_rows in sorted(parent_groups.items()):
        compound = _parent_compound(
            target_id,
            inchikey,
            group_rows,
            activity_outputs,
            chemistry,
            fp2_validator,
        )
        compounds.append(compound)
        compounds_by_target[target_id].append(compound)

    targets = sorted(raw_count_by_target)
    provisioned_by_target: dict[str, tuple[dict[str, Any], ...]] = {}
    summary_rows: list[dict[str, Any]] = []
    sensitivity_rows: list[dict[str, Any]] = []

    for target_id in targets:
        target_compounds = compounds_by_target.get(target_id, [])
        active_compounds = [item for item in target_compounds if item["is_active"]]
        fp_ready_compounds = [
            item for item in active_compounds if item["fp2_status"] == "READY"
        ]
        ki_kd_ready = [
            item
            for item in fp_ready_compounds
            if item["has_ki_kd_active"]
        ]
        shifted = [item for item in active_compounds if item["cross_endpoint_shift"]]
        high_mw = [
            item
            for item in active_compounds
            if float(item["molecular_weight_da"])
            > float(chemistry["molecular_weight_report_flag_da"])
            and float(item["molecular_weight_da"])
            <= float(chemistry["max_molecular_weight_da"])
        ]
        scaffold_counts: dict[str, int] = defaultdict(int)
        for item in active_compounds:
            scaffold_counts[item["scaffold_key"]] += 1
        active_count = len(active_compounds)
        max_scaffold_fraction = (
            max(scaffold_counts.values()) / active_count if active_count else 0.0
        )
        active_scaffold_count = len(scaffold_counts)
        ki_kd_active_scaffold_count = len({item["scaffold_key"] for item in ki_kd_ready})

        threshold = int(chemistry["min_active_unique_fp_ready"])
        stage_status = "PASS" if len(fp_ready_compounds) >= threshold else "FAIL"
        primary_reason = None if stage_status == "PASS" else "LIGAND_COUNT_BELOW_THRESHOLD"

        summary_rows.append(
            {
                "target_id": target_id,
                "n_activity_records": raw_count_by_target[target_id],
                "n_filtered_assays": len(filtered_assays_by_target[target_id]),
                "n_parent_molecules": len(target_compounds),
                "n_active_unique": len(active_compounds),
                "n_active_unique_fp_ready": len(fp_ready_compounds),
                "active_scaffold_count": active_scaffold_count,
                "ki_kd_active_scaffold_count": ki_kd_active_scaffold_count,
                "max_scaffold_fraction": max_scaffold_fraction,
                "n_f_assay_diagnostic": len(f_assays_by_target[target_id]),
                "n_cross_endpoint_shift": len(shifted),
                "n_mw_1000_to_1500": len(high_mw),
                "stage_status": stage_status,
                "primary_reason_code": primary_reason,
            }
        )

        sensitivity = {
            "target_id": target_id,
            "n_active_unique_fp_ready": len(fp_ready_compounds),
            "n_ki_kd_active_unique_fp_ready": len(ki_kd_ready),
            "ki_kd_active_scaffold_count": ki_kd_active_scaffold_count,
        }
        for minimum in chemistry["sensitivity_min_counts"]:
            sensitivity[f"passes_{minimum}"] = len(fp_ready_compounds) >= int(minimum)
            sensitivity[f"ki_kd_passes_{minimum}"] = len(ki_kd_ready) >= int(minimum)
        sensitivity_rows.append(sensitivity)

        provisioned = [
            {
                "ID": item["parent_chembl_id"],
                "Smiles": item["canonical_isomeric_smiles"],
                "IsActive": 1,
            }
            for item in sorted(fp_ready_compounds, key=lambda value: value["parent_chembl_id"])
        ]
        provisioned_by_target[target_id] = tuple(provisioned)

    for output in activity_outputs:
        output["reason_codes"] = sorted(set(output["reason_codes"] or []))

    activity_outputs.sort(
        key=lambda item: (
            str(item.get("target_id", "")),
            str(item.get("activity_id", "")),
            str(item.get("molecule_chembl_id", "")),
        )
    )
    inactive_outputs = [
        row for row in activity_outputs if "INACTIVE_AUDIT_ONLY" in row["reason_codes"]
    ]
    compounds.sort(key=lambda item: (item["target_id"], item["parent_inchikey"]))

    return ChemistryResult(
        activity_records=tuple(activity_outputs),
        reference_compounds=tuple(compounds),
        inactive_audit_records=tuple(inactive_outputs),
        chemistry_summary=tuple(summary_rows),
        chemistry_sensitivity=tuple(sensitivity_rows),
        provisioned_compounds_by_target=provisioned_by_target,
        target_labels=_target_labels(input_rows),
    )


def _tabular_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        return json.dumps(_json_safe(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    lines = [
        json.dumps(
            _json_safe(row),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        for row in rows
    ]
    _atomic_write_text(path, "\n".join(lines) + ("\n" if lines else ""))


def _write_tsv(
    path: Path,
    rows: Iterable[Mapping[str, Any]],
    *,
    required_fields: Iterable[str] = (),
) -> None:
    materialized = list(rows)
    fieldnames = sorted(
        set(required_fields).union(str(key) for row in materialized for key in row)
    )
    from io import StringIO

    stream = StringIO(newline="")
    writer = csv.DictWriter(
        stream,
        fieldnames=fieldnames,
        delimiter="\t",
        lineterminator="\n",
        extrasaction="ignore",
    )
    if fieldnames:
        writer.writeheader()
        for row in materialized:
            writer.writerow({key: _tabular_cell(row.get(key)) for key in fieldnames})
    _atomic_write_text(path, stream.getvalue())


def _safe_filename_part(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value.strip())
    return cleaned.strip("._-") or "unknown"


def write_chemistry_outputs(
    result: ChemistryResult,
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    """Write deterministic chemistry ledgers outside the source and historical repositories."""
    if not isinstance(result, ChemistryResult):
        raise ChemistryContractError("result must be a ChemistryResult")
    resolved_output = ensure_writable_runtime_dir(output_dir, repo_root=repo_root)
    resolved_output.mkdir(parents=True, exist_ok=True)

    outputs: dict[str, Path] = {}
    review_queue = [
        row
        for row in result.activity_records
        if {"IDENTITY_AMBIGUOUS", "DATA_VALIDITY_REVIEW_REQUIRED"}.intersection(
            row.get("reason_codes", [])
        )
    ]
    tabular_artifacts = {
        "reference_compounds.tsv": (
            result.reference_compounds,
            (
                "target_id", "parent_chembl_id", "parent_inchikey",
                "canonical_isomeric_smiles", "bemis_murcko_scaffold",
                "molecular_weight_da", "binding_scope", "endpoint_states",
                "endpoint_pactivity_medians", "reason_codes", "compound_status",
                "fp2_status", "fp2_hash",
            ),
        ),
        "inactive_audit_records.tsv": (
            result.inactive_audit_records,
            ("activity_id", "target_id", "parent_chembl_id", "standard_type",
             "standard_relation", "standard_value", "standard_units", "reason_codes"),
        ),
        "chemistry_summary.tsv": (
            result.chemistry_summary,
            (
                "target_id", "n_activity_records", "n_filtered_assays",
                "n_parent_molecules", "n_active_unique", "n_active_unique_fp_ready",
                "active_scaffold_count", "ki_kd_active_scaffold_count", "max_scaffold_fraction",
                "n_f_assay_diagnostic", "n_cross_endpoint_shift",
                "n_mw_1000_to_1500", "stage_status", "primary_reason_code",
            ),
        ),
        "chemistry_sensitivity.tsv": (
            result.chemistry_sensitivity,
            (
                "target_id", "n_active_unique_fp_ready",
                "n_ki_kd_active_unique_fp_ready", "ki_kd_active_scaffold_count", "passes_10", "passes_15",
                "passes_20", "ki_kd_passes_10", "ki_kd_passes_15",
                "ki_kd_passes_20",
            ),
        ),
        "chemistry_review_queue.tsv": (
            review_queue,
            (
                "activity_id", "target_id", "parent_chembl_id",
                "molecule_chembl_id", "reason_codes", "processing_status",
                "standard_value", "standard_units", "parent_smiles",
            ),
        ),
    }
    activity_path = resolved_output / "activity_records.jsonl"
    _write_jsonl(activity_path, result.activity_records)
    outputs[activity_path.name] = activity_path

    for filename, (rows, required_fields) in tabular_artifacts.items():
        path = resolved_output / filename
        _write_tsv(path, rows, required_fields=required_fields)
        outputs[filename] = path

    used_csv_paths: set[Path] = set()
    for target_id, compounds in sorted(result.provisioned_compounds_by_target.items()):
        if not compounds:
            continue
        protein_symbol, organism_symbol = result.target_labels.get(target_id, ("", ""))
        if not protein_symbol or not organism_symbol:
            raise ChemistryContractError(
                f"WF4/WF5 export requires protein_symbol and organism_symbol for {target_id!r}"
            )
        filename = (
            f"{_safe_filename_part(protein_symbol)}_"
            f"{_safe_filename_part(organism_symbol)}_ProvisionedCompounds.csv"
        )
        path = resolved_output / filename
        if path in used_csv_paths:
            raise ChemistryContractError(f"Provisioned-compound filename collision: {filename}")
        used_csv_paths.add(path)

        from io import StringIO

        stream = StringIO(newline="")
        writer = csv.DictWriter(
            stream,
            fieldnames=["ID", "Smiles", "IsActive"],
            lineterminator="\n",
        )
        writer.writeheader()
        for compound in sorted(compounds, key=lambda item: str(item["ID"])):
            chembl_id = str(compound.get("ID") or "")
            smiles = compound.get("Smiles")
            if not _CHEMBL_ID_RE.fullmatch(chembl_id):
                raise ChemistryContractError(
                    f"WF4/WF5 provisioned ID must be a parent CHEMBL ID: {chembl_id!r}"
                )
            if not isinstance(smiles, str) or not smiles.strip():
                raise ChemistryContractError("WF4/WF5 provisioned Smiles must be non-empty")
            if compound.get("IsActive") != 1:
                raise ChemistryContractError("WF4/WF5 provisioned compounds must use IsActive=1")
            writer.writerow({"ID": chembl_id, "Smiles": smiles, "IsActive": 1})
        _atomic_write_text(path, stream.getvalue())
        outputs[filename] = path

    return outputs


__all__ = [
    "ChemistryContractError",
    "ChemistryDependencyError",
    "ChemistryResult",
    "convert_concentration_to_nm",
    "process_chemistry_records",
    "write_chemistry_outputs",
]
