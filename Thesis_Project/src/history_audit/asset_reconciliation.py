"""Ticket 01 (B1): Read-only Round-1/Round-2 historical asset audit and denominator reconciliation."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator

from history_audit._asset_catalog import (
    HISTORY_ASSET_MANIFEST_FIELDS,
    AssetSpec,
    HistoryAssetRecord,
    ReadableStatus,
    audit_history_assets,
    default_historical_asset_specs,
    validate_history_asset_rows,
)
from history_audit._historical_paths import historical_root, workspace_relative_path
from history_audit._io_guard import (
    ReadOnlyViolationError,
    atomic_write_json,
    atomic_write_tsv,
    canonical_json_sha256,
    ensure_safe_output_dir,
    file_sha256,
    platform_readonly_external_roots,
)

SCRIPT_VERSION = "history_audit.asset_reconciliation@0.1.1"
FROZEN_TARGETS_64_SHA256 = "d07265a6aeeaff6ae914054167643e8ef7df917978644c9b4d4fd399dff1715c"
G0_REF_CANONICAL_NAME = (
    "证据锚定的人机协同参考标准（Evidence-Anchored Adjudicated Reference, G0-Ref）"
)
ADJUDICATION_SOURCE_ENUM: tuple[str, ...] = (
    "DETERMINISTIC_ONLY",
    "DUAL_LLM_AGREE_VERIFIED",
    "DUAL_LLM_CONFLICT_HUMAN_RESOLVED",
)
FORBIDDEN_G0_PHRASES: tuple[str, ...] = ("纯人工专家盲标", "双盲双人标注")

CheckStatus = Literal["PASS", "FAIL"]
_UNIPROT_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{4,14}$")

RECONCILIATION_REPORT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": [
        "reconciliation_passed",
        "discrepancies",
        "fixed_target_denominator",
        "reference_standard_policy",
    ],
    "properties": {
        "reconciliation_passed": {"type": "boolean"},
        "discrepancies": {"type": "array", "items": {"type": "string"}},
        "fixed_target_denominator": {"type": "integer", "minimum": 0},
        "reference_standard_policy": {
            "type": "object",
            "required": [
                "historical_manual_role",
                "g0_ref_name",
                "g0_ref_distinct_from_historical_manual",
                "adjudication_source_enum",
                "g0_ref_three_layer_protocol",
            ],
            "properties": {
                "g0_ref_distinct_from_historical_manual": {"const": True},
                "g0_ref_three_layer_protocol": {"type": "array", "minItems": 3, "maxItems": 3},
            },
        },
        "report_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    },
}
_REPORT_VALIDATOR = Draft202012Validator(RECONCILIATION_REPORT_SCHEMA)


@dataclass(frozen=True)
class SeedTarget:
    """Canonical target seed entry parsed from frozen `targets_64.txt`."""

    target_label: str
    uniprot_id: str


@dataclass(frozen=True)
class Targets64Verification:
    """Verification outcome for the frozen 64-target historical evaluation seed list."""

    path: str
    exists: bool
    sha256: str | None
    expected_sha256: str | None
    sha256_matches: bool | None
    entry_count: int
    unique_uniprot_count: int
    targets: tuple[SeedTarget, ...]
    errors: tuple[str, ...]

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


@dataclass(frozen=True)
class B1AuditOutputs:
    """Paths and verification summary emitted by Ticket 01 (B1)."""

    manifest_path: Path
    reconciliation_path: Path
    check_path: Path
    status: CheckStatus
    asset_count: int
    missing_assets: int


def parse_targets_64(
    path: Path,
    *,
    expected_sha256: str | None = None,
) -> Targets64Verification:
    """Parse and verify the frozen 64-target list (`Label: UniProt`) read-only."""
    errors: list[str] = []
    if not path.is_file():
        return Targets64Verification(
            path=str(path),
            exists=False,
            sha256=None,
            expected_sha256=expected_sha256.lower() if expected_sha256 else None,
            sha256_matches=False if expected_sha256 else None,
            entry_count=0,
            unique_uniprot_count=0,
            targets=(),
            errors=(f"Missing frozen targets file: {path}",),
        )

    actual_sha = file_sha256(path)
    normalized_expected = expected_sha256.lower() if expected_sha256 else None
    sha_matches: bool | None = None
    if normalized_expected is not None:
        sha_matches = actual_sha == normalized_expected
        if not sha_matches:
            errors.append(
                f"SHA256 mismatch for {path.name}: expected {normalized_expected}, got {actual_sha}"
            )

    targets: list[SeedTarget] = []
    seen_labels: set[str] = set()
    seen_uniprots: set[str] = set()

    for lineno, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if ":" not in line:
            errors.append(f"Malformed target line {lineno} (missing ':'): {line!r}")
            continue
        label_raw, uniprot_raw = line.split(":", 1)
        label = label_raw.strip()
        uniprot = uniprot_raw.strip().upper()
        if not label or not uniprot or not _UNIPROT_RE.match(uniprot):
            errors.append(f"Malformed target line {lineno}: {line!r}")
            continue
        if label in seen_labels:
            errors.append(f"Duplicate target label on line {lineno}: {label}")
        if uniprot in seen_uniprots:
            errors.append(f"Duplicate UniProt accession on line {lineno}: {uniprot}")
        seen_labels.add(label)
        seen_uniprots.add(uniprot)
        targets.append(SeedTarget(target_label=label, uniprot_id=uniprot))

    if len(targets) != 64:
        errors.append(f"Expected 64 non-empty target entries, found {len(targets)}")

    return Targets64Verification(
        path=str(path),
        exists=True,
        sha256=actual_sha,
        expected_sha256=normalized_expected,
        sha256_matches=sha_matches,
        entry_count=len(targets),
        unique_uniprot_count=len(seen_uniprots),
        targets=tuple(targets),
        errors=tuple(errors),
    )


def _read_json_file(path: Path, discrepancies: list[str]) -> dict[str, Any] | None:
    if not path.is_file():
        discrepancies.append(f"Missing required reconciliation source: {path}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        discrepancies.append(f"Failed to parse JSON {path}: {exc}")
        return None
    if not isinstance(data, dict):
        discrepancies.append(f"Expected JSON object in {path}")
        return None
    return data


def _extract_int(
    mapping: Mapping[str, Any] | None,
    path: Sequence[str],
    *,
    label: str,
    discrepancies: list[str],
) -> int | None:
    current: Any = mapping
    for key in path:
        if not isinstance(current, Mapping) or key not in current:
            discrepancies.append(f"Missing required field {label} ({'.'.join(path)})")
            return None
        current = current[key]
    if isinstance(current, bool) or not isinstance(current, int):
        discrepancies.append(f"Invalid integer field {label}: {current!r}")
        return None
    return current


def _find_summary_row(
    summary_table: Sequence[Mapping[str, Any]],
    prefix: str,
    *,
    label: str,
    discrepancies: list[str],
) -> Mapping[str, Any] | None:
    for row in summary_table:
        if str(row.get("analysis_set") or "").startswith(prefix):
            return row
    discrepancies.append(f"Missing summary_table row for {label} (prefix={prefix!r})")
    return None


def _sum_non_aggregate_n(by_mode: Mapping[str, Any], mode_key: str) -> int:
    mode_map = by_mode.get(mode_key)
    if not isinstance(mode_map, Mapping):
        return 0
    return sum(
        int(val.get("n", 0))
        for profile, val in mode_map.items()
        if not profile.startswith("_") and isinstance(val, Mapping)
    )


def _build_reference_standard_policy() -> dict[str, Any]:
    return {
        "historical_manual_role": "EVALUATED_HISTORICAL_METHOD_READ_ONLY",
        "historical_manual_retroactive_edits_allowed": False,
        "g0_ref_name": G0_REF_CANONICAL_NAME,
        "g0_ref_distinct_from_historical_manual": True,
        "adjudication_source_enum": list(ADJUDICATION_SOURCE_ENUM),
        "required_traceability_fields": ["adjudication_source", "evidence_refs"],
        "g0_ref_three_layer_protocol": [
            {
                "layer": 1,
                "name": "deterministic_pre_parsing",
                "summary": (
                    "gemmi/RCSB API automated extraction of struct_conn covalent bonds, "
                    "resolution, missing residues, altloc, crystallization artifacts, "
                    "and biological assembly metadata."
                ),
            },
            {
                "layer": 2,
                "name": "isolated_dual_llm_evidence_and_pi_adjudication",
                "summary": (
                    "Strictly isolated offline Gemini + GPT independent evidence gathering "
                    "from raw RCSB/UniProt/primary literature with mandatory evidence_refs, "
                    "followed by principal-investigator citation verification and conflict adjudication."
                ),
            },
            {
                "layer": 3,
                "name": "parallel_reference_free_physical_metrics",
                "summary": (
                    "Parallel reporting of M5/M6 execution success rate, valid proto/resproto "
                    "generation rate, and cognate ligand redocking RMSD <= 2.0 A."
                ),
            },
        ],
    }


def validate_reconciliation_report(report: Mapping[str, Any]) -> None:
    """Validate reconciliation JSON contract and forbid disallowed G0-Ref mislabeling."""
    errors = sorted(_REPORT_VALIDATOR.iter_errors(report), key=lambda e: list(e.path))
    if errors:
        raise ValueError(f"Invalid reconciliation report: {errors[0].message}")
    serialized = json.dumps(report, ensure_ascii=False)
    for forbidden in FORBIDDEN_G0_PHRASES:
        if forbidden in serialized:
            raise ValueError(f"Forbidden G0 terminology detected in report: {forbidden}")


def reconcile_round1_round2_metrics(
    workspace_root: Path,
    *,
    expected_targets_sha256: str | None = None,
) -> dict[str, Any]:
    """Reconcile Round-1, Round-2, and legacy 20-case M4 denominators strictly read-only."""
    discrepancies: list[str] = []

    expa_root = historical_root(workspace_root, "ExpA")
    expa_v2_root = historical_root(workspace_root, "ExpA_v2")
    v2_targets_path = expa_v2_root / "inputs" / "targets_64.txt"
    v1_targets_path = expa_root / "inputs" / "RA_KnowledgeBase_64_targets.txt"
    v2_targets_check = parse_targets_64(v2_targets_path, expected_sha256=expected_targets_sha256)
    v1_targets_check = parse_targets_64(v1_targets_path, expected_sha256=expected_targets_sha256)
    if not v2_targets_check.is_valid:
        discrepancies.extend(f"ExpA_v2 targets_64: {err}" for err in v2_targets_check.errors)
    if not v1_targets_check.is_valid:
        discrepancies.extend(f"ExpA targets_64: {err}" for err in v1_targets_check.errors)
    if (
        v2_targets_check.sha256
        and v1_targets_check.sha256
        and v2_targets_check.sha256 != v1_targets_check.sha256
    ):
        discrepancies.append(
            "ExpA and ExpA_v2 64-target input SHA-256 mismatch: "
            f"{v1_targets_check.sha256} != {v2_targets_check.sha256}"
        )

    expa_audit = _read_json_file(expa_root / "audit/audit_summary.json", discrepancies)
    expa_summary = _read_json_file(
        expa_root / "analysis/summary_statistics.json", discrepancies
    )
    v1_funnel = _read_json_file(
        expa_v2_root / "audit/v1_strict_holo_funnel.json", discrepancies
    )
    v2_summary = _read_json_file(
        expa_v2_root / "analysis/summary_statistics.json", discrepancies
    )
    bench_manifest = _read_json_file(
        historical_root(workspace_root, "CKB_process_v2") / "benchmark/dataset/benchmark_manifest.json",
        discrepancies,
    )
    legacy_344 = _read_json_file(
        historical_root(workspace_root, "CKB_RuntimeData")
        / "llm_benchmark/metrics/evaluation_holdout_test_final_344.json",
        discrepancies,
    )

    status_csv_path = expa_v2_root / "audit/v2_final_target_status_64.csv"
    failures_csv_path = expa_v2_root / "audit/v2_final_failures_log.csv"
    csv_target_pairs: set[tuple[str, str]] = set()
    csv_target_rows = 0
    csv_m4_accept_models = 0
    csv_m4_accept_targets = 0
    csv_m5_valid_models = 0
    csv_m6_valid_models = 0
    csv_m6_valid_targets = 0
    if status_csv_path.is_file():
        with status_csv_path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                csv_target_rows += 1
                label = (row.get("target_label") or "").strip()
                uniprot = (row.get("uniprot_id") or "").strip().upper()
                csv_target_pairs.add((label, uniprot))
                acc = int(row.get("accepted_holo_count") or 0)
                m5 = int(row.get("m5_validated_count") or 0)
                m6 = int(row.get("m6_validated_count") or 0)
                csv_m4_accept_models += acc
                csv_m5_valid_models += m5
                csv_m6_valid_models += m6
                if acc > 0:
                    csv_m4_accept_targets += 1
                if m6 > 0:
                    csv_m6_valid_targets += 1
    else:
        discrepancies.append(f"Missing required reconciliation source: {status_csv_path}")

    if v2_targets_check.is_valid and csv_target_rows > 0:
        seed_pairs = {(t.target_label, t.uniprot_id) for t in v2_targets_check.targets}
        if csv_target_pairs != seed_pairs:
            discrepancies.append(
                "ExpA_v2 target status CSV target set does not match targets_64.txt "
                f"(missing={len(seed_pairs - csv_target_pairs)}, extra={len(csv_target_pairs - seed_pairs)})"
            )

    m5_failure_models: list[dict[str, str]] = []
    if failures_csv_path.is_file():
        seen_m5_pairs: set[tuple[str, str]] = set()
        with failures_csv_path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                if (row.get("stage") or "").strip().upper() == "M5":
                    pair = (
                        (row.get("target_label") or "").strip(),
                        (row.get("pdb_id") or "").strip(),
                    )
                    if pair not in seen_m5_pairs:
                        seen_m5_pairs.add(pair)
                        m5_failure_models.append(
                            {
                                "target_label": pair[0],
                                "pdb_id": pair[1],
                                "stage": "M5",
                                "status": (row.get("status") or "").strip(),
                                "reason": (row.get("reason") or "").strip(),
                            }
                        )
    else:
        discrepancies.append(f"Missing required reconciliation source: {failures_csv_path}")

    if any(
        x is None
        for x in (expa_audit, expa_summary, v1_funnel, v2_summary, bench_manifest, legacy_344)
    ):
        return {
            "reconciliation_passed": False,
            "discrepancies": discrepancies,
            "fixed_target_denominator": v2_targets_check.entry_count,
            "reference_standard_policy": _build_reference_standard_policy(),
        }

    assert expa_audit is not None
    assert expa_summary is not None
    assert v1_funnel is not None
    assert v2_summary is not None
    assert bench_manifest is not None
    assert legacy_344 is not None

    # Verify fixed 64-target denominator across all historical summaries
    v2_denom = _extract_int(
        v2_summary, ("target_denominator",), label="v2_summary.target_denominator", discrepancies=discrepancies
    )
    v1_denom = _extract_int(
        v1_funnel, ("target_denominator",), label="v1_funnel.target_denominator", discrepancies=discrepancies
    )
    manual_denom = _extract_int(
        expa_audit, ("manual", "proteins"), label="expa_audit.manual.proteins", discrepancies=discrepancies
    )
    auto_denom = _extract_int(
        expa_audit, ("automated", "proteins"), label="expa_audit.automated.proteins", discrepancies=discrepancies
    )
    for name, val in (
        ("v2_summary", v2_denom),
        ("v1_funnel", v1_denom),
        ("expa_audit.manual", manual_denom),
        ("expa_audit.automated", auto_denom),
    ):
        if val is not None and val != 64:
            discrepancies.append(f"Expected fixed target denominator 64 in {name}, found {val}")

    expa_summary_table = expa_summary.get("summary_table", [])
    if not isinstance(expa_summary_table, list):
        discrepancies.append("Invalid ExpA summary_table (expected list)")
        expa_summary_table = []

    # Historical Manual reconciliation
    manual_total_v1 = _extract_int(
        expa_audit, ("manual", "total_models"), label="expa_audit.manual.total_models", discrepancies=discrepancies
    )
    manual_has_lig = _extract_int(
        expa_audit,
        ("manual", "redock_eligible_models"),
        label="expa_audit.manual.redock_eligible_models",
        discrepancies=discrepancies,
    )
    manual_total_v2 = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "manual_reference", "total_models"),
        label="v2_summary.manual_reference.total_models",
        discrepancies=discrepancies,
    )
    manual_completed_v2 = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "manual_reference", "redock_completed"),
        label="v2_summary.manual_reference.redock_completed",
        discrepancies=discrepancies,
    )
    manual_targets_v2 = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "manual_reference", "targets_with_ge1_redock_ok"),
        label="v2_summary.manual_reference.targets_with_ge1_redock_ok",
        discrepancies=discrepancies,
    )
    manual_sens_v2 = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "manual_reference", "sensitivity_pass"),
        label="v2_summary.manual_reference.sensitivity_pass",
        discrepancies=discrepancies,
    )
    manual_v1_row = _find_summary_row(
        expa_summary_table, "Manual — Primary", label="ExpA Manual Primary", discrepancies=discrepancies
    )
    manual_completed_v1 = (
        _extract_int(manual_v1_row, ("n",), label="ExpA Manual Primary.n", discrepancies=discrepancies)
        if manual_v1_row is not None
        else None
    )
    manual_targets_v1 = (
        _extract_int(
            manual_v1_row,
            ("unique_proteins",),
            label="ExpA Manual Primary.unique_proteins",
            discrepancies=discrepancies,
        )
        if manual_v1_row is not None
        else None
    )
    if manual_total_v1 is not None and manual_total_v2 is not None and manual_total_v1 != manual_total_v2:
        discrepancies.append(
            f"Historical Manual total_models mismatch: ExpA={manual_total_v1} vs ExpA_v2={manual_total_v2}"
        )
    if (
        manual_completed_v1 is not None
        and manual_completed_v2 is not None
        and manual_completed_v1 != manual_completed_v2
    ):
        discrepancies.append(
            f"Historical Manual redock_completed mismatch: ExpA={manual_completed_v1} vs ExpA_v2={manual_completed_v2}"
        )
    if (
        manual_targets_v1 is not None
        and manual_targets_v2 is not None
        and manual_targets_v1 != manual_targets_v2
    ):
        discrepancies.append(
            f"Historical Manual target coverage mismatch: ExpA={manual_targets_v1} vs ExpA_v2={manual_targets_v2}"
        )

    # ExpA v1 reconciliation
    v1_total_models = _extract_int(
        expa_audit, ("automated", "total_models"), label="expa_audit.automated.total_models", discrepancies=discrepancies
    )
    v1_funnel_inspected = _extract_int(
        v1_funnel, ("total_models_inspected",), label="v1_funnel.total_models_inspected", discrepancies=discrepancies
    )
    v1_all_lig_models = _extract_int(
        v1_funnel,
        ("layers", "has_ligand_file", "model_count"),
        label="v1_funnel.has_ligand_file.model_count",
        discrepancies=discrepancies,
    )
    v1_all_lig_targets = _extract_int(
        v1_funnel,
        ("layers", "has_ligand_file", "unique_target_count"),
        label="v1_funnel.has_ligand_file.unique_target_count",
        discrepancies=discrepancies,
    )
    v1_dropped_needs_review = _extract_int(
        v1_funnel,
        ("has_ligand_but_needs_review", "model_count"),
        label="v1_funnel.has_ligand_but_needs_review.model_count",
        discrepancies=discrepancies,
    )
    v1_strict_models = _extract_int(
        v1_funnel,
        ("layers", "m4_strict_accept_holo", "model_count"),
        label="v1_funnel.m4_strict_accept_holo.model_count",
        discrepancies=discrepancies,
    )
    v1_strict_targets = _extract_int(
        v1_funnel,
        ("layers", "m4_strict_accept_holo", "unique_target_count"),
        label="v1_funnel.m4_strict_accept_holo.unique_target_count",
        discrepancies=discrepancies,
    )
    v1_summary_all_lig_models = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v1_historical_ligand_file", "has_ligand_file", "models"),
        label="v2_summary.v1_historical_ligand_file.models",
        discrepancies=discrepancies,
    )
    v1_summary_all_lig_targets = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v1_historical_ligand_file", "has_ligand_file", "targets"),
        label="v2_summary.v1_historical_ligand_file.targets",
        discrepancies=discrepancies,
    )
    v1_summary_strict_models = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v1_strict_accept_holo", "redock_completed", "models"),
        label="v2_summary.v1_strict.redock_completed.models",
        discrepancies=discrepancies,
    )
    v1_summary_strict_targets = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v1_strict_accept_holo", "redock_completed", "targets"),
        label="v2_summary.v1_strict.redock_completed.targets",
        discrepancies=discrepancies,
    )
    if v1_total_models is not None and v1_funnel_inspected is not None and v1_total_models != v1_funnel_inspected:
        discrepancies.append(
            f"ExpA v1 total_models mismatch: audit={v1_total_models} vs funnel={v1_funnel_inspected}"
        )
    if (
        v1_all_lig_models is not None
        and v1_dropped_needs_review is not None
        and v1_strict_models is not None
        and v1_all_lig_models - v1_dropped_needs_review != v1_strict_models
    ):
        discrepancies.append(
            f"ExpA v1 arithmetic mismatch: {v1_all_lig_models} - {v1_dropped_needs_review} != {v1_strict_models}"
        )
    if (
        v1_all_lig_models is not None
        and v1_summary_all_lig_models is not None
        and v1_all_lig_models != v1_summary_all_lig_models
    ):
        discrepancies.append(
            f"ExpA v1 all-ligand models mismatch: funnel={v1_all_lig_models} vs summary={v1_summary_all_lig_models}"
        )
    if (
        v1_all_lig_targets is not None
        and v1_summary_all_lig_targets is not None
        and v1_all_lig_targets != v1_summary_all_lig_targets
    ):
        discrepancies.append(
            f"ExpA v1 all-ligand targets mismatch: funnel={v1_all_lig_targets} vs summary={v1_summary_all_lig_targets}"
        )
    if (
        v1_strict_models is not None
        and v1_summary_strict_models is not None
        and v1_strict_models != v1_summary_strict_models
    ):
        discrepancies.append(
            f"ExpA v1 Strict ACCEPT models mismatch: funnel={v1_strict_models} vs summary={v1_summary_strict_models}"
        )
    if (
        v1_strict_targets is not None
        and v1_summary_strict_targets is not None
        and v1_strict_targets != v1_summary_strict_targets
    ):
        discrepancies.append(
            f"ExpA v1 Strict ACCEPT targets mismatch: funnel={v1_strict_targets} vs summary={v1_summary_strict_targets}"
        )

    # ExpA v2 reconciliation
    v2_m4_models = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v2_strict_accept_holo", "m4_strict_accept_holo", "models"),
        label="v2_summary.v2_strict.m4_models",
        discrepancies=discrepancies,
    )
    v2_m4_targets = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v2_strict_accept_holo", "m4_strict_accept_holo", "targets"),
        label="v2_summary.v2_strict.m4_targets",
        discrepancies=discrepancies,
    )
    v2_m6_models = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v2_strict_accept_holo", "m5_m6_complete_holo", "models"),
        label="v2_summary.v2_strict.m5_m6_models",
        discrepancies=discrepancies,
    )
    v2_m6_targets = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v2_strict_accept_holo", "m5_m6_complete_holo", "targets"),
        label="v2_summary.v2_strict.m5_m6_targets",
        discrepancies=discrepancies,
    )
    v2_redock_models = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v2_strict_accept_holo", "redock_completed", "models"),
        label="v2_summary.v2_strict.redock_models",
        discrepancies=discrepancies,
    )
    v2_redock_targets = _extract_int(
        v2_summary,
        ("unified_6layer_funnel", "v2_strict_accept_holo", "redock_completed", "targets"),
        label="v2_summary.v2_strict.redock_targets",
        discrepancies=discrepancies,
    )
    if csv_target_rows != 64:
        discrepancies.append(f"ExpA_v2 target status CSV row count expected 64, found {csv_target_rows}")
    if (
        v2_m4_models is not None
        and v2_m4_targets is not None
        and (csv_m4_accept_models != v2_m4_models or csv_m4_accept_targets != v2_m4_targets)
    ):
        discrepancies.append(
            f"ExpA_v2 M4 ACCEPT mismatch: CSV=({csv_m4_accept_models}, {csv_m4_accept_targets}) "
            f"vs summary=({v2_m4_models}, {v2_m4_targets})"
        )
    if (
        v2_m6_models is not None
        and v2_m6_targets is not None
        and (csv_m6_valid_models != v2_m6_models or csv_m6_valid_targets != v2_m6_targets)
    ):
        discrepancies.append(
            f"ExpA_v2 M6 validated mismatch: CSV=({csv_m6_valid_models}, {csv_m6_valid_targets}) "
            f"vs summary=({v2_m6_models}, {v2_m6_targets})"
        )
    if (
        v2_m6_models is not None
        and v2_redock_models is not None
        and (v2_m6_models != v2_redock_models or v2_m6_targets != v2_redock_targets)
    ):
        discrepancies.append(
            f"ExpA_v2 M6 vs redock_completed mismatch: ({v2_m6_models},{v2_m6_targets}) "
            f"vs ({v2_redock_models},{v2_redock_targets})"
        )
    v2_m5_loss = (
        csv_m4_accept_models - csv_m5_valid_models if csv_target_rows > 0 else 0
    )
    v2_m6_post_m5_loss = csv_m5_valid_models - csv_m6_valid_models
    if v2_m5_loss != len(m5_failure_models):
        discrepancies.append(
            f"ExpA_v2 M5 loss mismatch: (M4={csv_m4_accept_models} - M5={csv_m5_valid_models} = {v2_m5_loss}) "
            f"vs failures_log M5 entries={len(m5_failure_models)}"
        )
    if v2_m6_post_m5_loss != 0:
        discrepancies.append(
            f"Unexpected post-M5 M6 loss detected: M5={csv_m5_valid_models} vs M6={csv_m6_valid_models}"
        )

    # Paired comparisons reconciliation
    v1_matched_row = _find_summary_row(
        expa_summary_table,
        "Matched Same-PDB+Ligand — Manual",
        label="ExpA v1 Matched Same-PDB+Ligand",
        discrepancies=discrepancies,
    )
    v1_fixed_row = _find_summary_row(
        expa_summary_table,
        "Fixed-Reference Same-Frame — Manual",
        label="ExpA v1 Fixed-Reference Same-Frame",
        discrepancies=discrepancies,
    )
    v1_matched_n = (
        _extract_int(v1_matched_row, ("n",), label="manual_vs_v1.same_pdb_same_ligand_n", discrepancies=discrepancies)
        if v1_matched_row is not None
        else None
    )
    v1_matched_targets = (
        _extract_int(
            v1_matched_row,
            ("unique_proteins",),
            label="manual_vs_v1.same_pdb_same_ligand_targets",
            discrepancies=discrepancies,
        )
        if v1_matched_row is not None
        else None
    )
    v1_fixed_n = (
        _extract_int(v1_fixed_row, ("n",), label="manual_vs_v1.fixed_ref_same_frame_n", discrepancies=discrepancies)
        if v1_fixed_row is not None
        else None
    )
    v1_fixed_targets = (
        _extract_int(
            v1_fixed_row,
            ("unique_proteins",),
            label="manual_vs_v1.fixed_ref_same_frame_targets",
            discrepancies=discrepancies,
        )
        if v1_fixed_row is not None
        else None
    )
    m_v2_total = _extract_int(
        v2_summary,
        ("paired_statistics", "manual_vs_v2", "total_pdb_matched_pairs"),
        label="manual_vs_v2.total_pdb_matched_pairs",
        discrepancies=discrepancies,
    )
    m_v2_same = _extract_int(
        v2_summary,
        ("paired_statistics", "manual_vs_v2", "same_pdb_same_ligand_both_ok_n"),
        label="manual_vs_v2.same_pdb_same_ligand_both_ok_n",
        discrepancies=discrepancies,
    )
    m_v2_fixed = _extract_int(
        v2_summary,
        ("paired_statistics", "manual_vs_v2", "fixed_ref_same_frame_n"),
        label="manual_vs_v2.fixed_ref_same_frame_n",
        discrepancies=discrepancies,
    )
    v1_v2_total = _extract_int(
        v2_summary,
        ("paired_statistics", "v1_strict_vs_v2", "total_pdb_matched_pairs"),
        label="v1_strict_vs_v2.total_pdb_matched_pairs",
        discrepancies=discrepancies,
    )
    v1_v2_same = _extract_int(
        v2_summary,
        ("paired_statistics", "v1_strict_vs_v2", "same_pdb_same_ligand_both_ok_n"),
        label="v1_strict_vs_v2.same_pdb_same_ligand_both_ok_n",
        discrepancies=discrepancies,
    )
    v1_v2_fixed = _extract_int(
        v2_summary,
        ("paired_statistics", "v1_strict_vs_v2", "fixed_ref_same_frame_n"),
        label="v1_strict_vs_v2.fixed_ref_same_frame_n",
        discrepancies=discrepancies,
    )

    # Legacy 20-case M4 benchmark reconciliation (aggregate counts only; zero case predictions read)
    legacy_total_cases = _extract_int(
        bench_manifest, ("split_counts", "total"), label="benchmark_manifest.total", discrepancies=discrepancies
    )
    legacy_dev_cases = _extract_int(
        bench_manifest, ("split_counts", "dev"), label="benchmark_manifest.dev", discrepancies=discrepancies
    )
    legacy_holdout_cases = _extract_int(
        bench_manifest,
        ("split_counts", "holdout_test"),
        label="benchmark_manifest.holdout_test",
        discrepancies=discrepancies,
    )
    by_mode = legacy_344.get("by_mode_and_profile", {})
    if not isinstance(by_mode, Mapping):
        discrepancies.append("Missing or invalid by_mode_and_profile in legacy 344 metrics")
        by_mode = {}
    mode_a_n = _sum_non_aggregate_n(by_mode, "mode_a")
    mode_b_n = _sum_non_aggregate_n(by_mode, "mode_b")
    mode_a_native_n = _sum_non_aggregate_n(by_mode, "mode_a_native")
    rep_section = legacy_344.get("repeatability", {})
    repeatability_extra_n = 0
    if isinstance(rep_section, Mapping):
        for mode_key in ("mode_a", "mode_b"):
            mode_rep = rep_section.get(mode_key)
            if isinstance(mode_rep, Mapping):
                for prof_key, prof_val in mode_rep.items():
                    if not prof_key.startswith("_") and isinstance(prof_val, Mapping):
                        repeatability_extra_n += 2 * int(prof_val.get("cases_with_replicates", 0))
    legacy_core_n = mode_a_n + mode_b_n
    legacy_calls_total = legacy_core_n + repeatability_extra_n + mode_a_native_n
    if legacy_calls_total != 344:
        discrepancies.append(
            f"Legacy M4 formal calls expected 344, computed {legacy_calls_total} "
            f"(core={legacy_core_n}, rep_extra={repeatability_extra_n}, mode_a_native={mode_a_native_n})"
        )

    return {
        "reconciliation_passed": len(discrepancies) == 0,
        "discrepancies": discrepancies,
        "fixed_target_denominator": v2_denom if v2_denom is not None else 0,
        "denominator_scope_note": (
            "ExpA/ExpA_v2 counts describe structure preparation and redocking on the fixed 64 historical "
            "evaluation targets and MUST NOT be equated with RA Core Targets passing v1.1 disease + >=15 ligand gates."
        ),
        "targets_64_verification": {
            "expa_v2_path": workspace_relative_path(v2_targets_path, workspace_root),
            "expa_v1_path": workspace_relative_path(v1_targets_path, workspace_root),
            "entry_count": v2_targets_check.entry_count,
            "unique_uniprot_count": v2_targets_check.unique_uniprot_count,
            "sha256": v2_targets_check.sha256,
            "sha256_matches_frozen": v2_targets_check.sha256_matches,
            "expa_v1_matches_expa_v2_sha256": (
                v2_targets_check.sha256 is not None
                and v2_targets_check.sha256 == v1_targets_check.sha256
            ),
        },
        "historical_manual": {
            "total_models": manual_total_v1,
            "has_ligand_file_models": manual_has_lig,
            "redock_completed_models": manual_completed_v2,
            "targets_with_ge1_redock_ok": manual_targets_v2,
            "post_hoc_sensitivity_pass_models": manual_sens_v2,
        },
        "expa_v1": {
            "total_models": v1_total_models,
            "all_ligand_file_models": v1_all_lig_models,
            "all_ligand_file_targets": v1_all_lig_targets,
            "needs_review_or_fallback_dropped_models": v1_dropped_needs_review,
            "strict_accept_models": v1_strict_models,
            "strict_accept_targets": v1_strict_targets,
        },
        "expa_v2": {
            "m4_accept_models": v2_m4_models,
            "m4_accept_targets": v2_m4_targets,
            "m5_validated_models": csv_m5_valid_models,
            "m5_loss_models": v2_m5_loss,
            "m5_failure_details": m5_failure_models,
            "strict_accept_models": v2_redock_models,
            "strict_accept_targets": v2_redock_targets,
        },
        "paired_comparisons": {
            "manual_vs_v1": {
                "gate_scope": "HISTORICAL_V1_ALL_LIGAND_SUPPLEMENTARY",
                "same_pdb_same_ligand_n": v1_matched_n,
                "same_pdb_same_ligand_targets": v1_matched_targets,
                "fixed_ref_same_frame_n": v1_fixed_n,
                "fixed_ref_same_frame_targets": v1_fixed_targets,
            },
            "manual_vs_v2": {
                "gate_scope": "UNIFIED_STRICT_ACCEPT_PRIMARY",
                "total_pdb_matched_pairs": m_v2_total,
                "same_pdb_same_ligand_n": m_v2_same,
                "fixed_ref_same_frame_n": m_v2_fixed,
            },
            "v1_strict_vs_v2": {
                "gate_scope": "UNIFIED_STRICT_ACCEPT_PRIMARY",
                "total_pdb_matched_pairs": v1_v2_total,
                "same_pdb_same_ligand_n": v1_v2_same,
                "fixed_ref_same_frame_n": v1_v2_fixed,
            },
        },
        "legacy_m4_benchmark": {
            "total_cases": legacy_total_cases,
            "dev_cases": legacy_dev_cases,
            "holdout_cases": legacy_holdout_cases,
            "formal_calls_core": legacy_core_n,
            "formal_calls_repeatability_extra": repeatability_extra_n,
            "formal_calls_mode_a_native": mode_a_native_n,
            "formal_calls_total": legacy_calls_total,
            "excluded_from_current_round_budget": True,
            "legacy_mode_a_validator_caveat": (
                "Legacy Mode A and Mode B shared the same JSON Schema and Validator; "
                "legacy Mode A is NOT an unvalidated LLM baseline."
            ),
        },
        "reference_standard_policy": _build_reference_standard_policy(),
    }


def default_readonly_historical_roots(workspace_root: Path) -> tuple[Path, ...]:
    """Return all strictly read-only historical roots, sibling git worktrees, and RA-KDP root."""
    relocated_roots: tuple[Path, ...] = ()
    if workspace_root.name.casefold() == "latest_entire_project":
        parent = workspace_root.parent
        relocated_roots = tuple(parent / name for name in (
            "EXP1_", "ExpA", "ExpA_v2", "CKB_DataProcess", "CKB_process_v2", "CKB_RuntimeData",
        ))
    return (
        *relocated_roots,
        workspace_root / "ExpA",
        workspace_root / "ExpA_v2",
        workspace_root / "CKB_DataProcess",
        workspace_root / "CKB_process_v2",
        workspace_root / "CKB_RuntimeData" / "llm_benchmark",
        workspace_root / "Thesis_Project",
        workspace_root / "Thesis_Project_wave1a",
        workspace_root / "Thesis_Project_wave1b",
        *platform_readonly_external_roots(),
    )


def default_exact_forbidden_output_dirs(workspace_root: Path) -> tuple[Path, ...]:
    """Reject writing directly into roots containing secrets or top-level workspace directories."""
    return (
        workspace_root,
        workspace_root / "CKB_RuntimeData",
    )


def run_b1_audit(
    *,
    workspace_root: Path,
    output_dir: Path,
    repo_root: Path,
    expected_targets_sha256: str = FROZEN_TARGETS_64_SHA256,
    asset_specs: Sequence[AssetSpec] | None = None,
    execution_command: str = "python -m history_audit.asset_reconciliation",
) -> B1AuditOutputs:
    """Run B1 historical asset manifest generation and Round-1/Round-2 reconciliation."""
    if not expected_targets_sha256 or not expected_targets_sha256.strip():
        raise ValueError("expected_targets_sha256 must be a non-empty SHA-256 hex digest")

    safe_out = ensure_safe_output_dir(
        output_dir,
        repo_root=repo_root,
        readonly_roots=default_readonly_historical_roots(workspace_root),
        exact_forbidden_dirs=default_exact_forbidden_output_dirs(workspace_root),
    )
    selected_specs = default_historical_asset_specs() if asset_specs is None else tuple(asset_specs)

    targets_check = parse_targets_64(
        historical_root(workspace_root, "ExpA_v2") / "inputs" / "targets_64.txt",
        expected_sha256=expected_targets_sha256,
    )
    records = audit_history_assets(workspace_root, specs=selected_specs)
    rows = [record.to_tsv_row() for record in records]
    validate_history_asset_rows(rows)
    missing_assets = sum(1 for rec in records if rec.readable_status != "READABLE")

    reconciliation = reconcile_round1_round2_metrics(
        workspace_root,
        expected_targets_sha256=expected_targets_sha256,
    )
    reconciliation["generated_at_utc"] = datetime.now(UTC).isoformat()
    reconciliation["report_sha256"] = canonical_json_sha256(
        reconciliation,
        strip_keys=("report_sha256", "generated_at_utc"),
    )
    validate_reconciliation_report(reconciliation)

    manifest_path = safe_out / "history_asset_manifest.tsv"
    reconciliation_path = safe_out / "history_reconciliation_report.json"
    check_path = safe_out / "b1_t01_part1_check.json"

    atomic_write_tsv(manifest_path, HISTORY_ASSET_MANIFEST_FIELDS, rows)
    atomic_write_json(reconciliation_path, reconciliation)

    overall_pass = (
        targets_check.is_valid
        and missing_assets == 0
        and bool(reconciliation.get("reconciliation_passed"))
    )
    status: CheckStatus = "PASS" if overall_pass else "FAIL"

    check_payload = {
        "check_id": "T01_PART1",
        "ticket": "01-b1-history-asset-audit-and-reconciliation",
        "status": status,
        "script_version": SCRIPT_VERSION,
        "execution_command": execution_command,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "targets_64_valid": targets_check.is_valid,
        "targets_64_entry_count": targets_check.entry_count,
        "targets_64_sha256": targets_check.sha256,
        "targets_64_sha256_matches": targets_check.sha256_matches,
        "targets_64_errors": list(targets_check.errors),
        "asset_count": len(records),
        "missing_assets": missing_assets,
        "reconciliation_passed": bool(reconciliation.get("reconciliation_passed")),
        "discrepancies": list(reconciliation.get("discrepancies", ())),
        "manifest_sha256": file_sha256(manifest_path),
        "reconciliation_sha256": file_sha256(reconciliation_path),
        "reconciliation_content_sha256": reconciliation["report_sha256"],
        "evidence_paths": {
            "history_asset_manifest": str(manifest_path),
            "history_reconciliation_report": str(reconciliation_path),
        },
    }
    atomic_write_json(check_path, check_payload)

    return B1AuditOutputs(
        manifest_path=manifest_path,
        reconciliation_path=reconciliation_path,
        check_path=check_path,
        status=status,
        asset_count=len(records),
        missing_assets=missing_assets,
    )


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="B1 read-only historical asset manifest and Round-1/Round-2 reconciliation."
    )
    default_repo = Path(__file__).resolve().parents[2]
    default_workspace = default_repo.parent
    parser.add_argument("--workspace-root", type=Path, default=default_workspace)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=default_workspace / "Thesis_Runtime" / "m4_benchmark",
    )
    parser.add_argument("--repo-root", type=Path, default=default_repo)
    parser.add_argument(
        "--expected-targets-sha256",
        type=str,
        default=FROZEN_TARGETS_64_SHA256,
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_cli_parser().parse_args(argv)
    cmd = "python -m history_audit.asset_reconciliation"
    if argv:
        cmd = f"{cmd} {' '.join(argv)}"
    outputs = run_b1_audit(
        workspace_root=args.workspace_root,
        output_dir=args.output_dir,
        repo_root=args.repo_root,
        expected_targets_sha256=args.expected_targets_sha256,
        execution_command=cmd,
    )
    print(
        json.dumps(
            {
                "status": outputs.status,
                "asset_count": outputs.asset_count,
                "missing_assets": outputs.missing_assets,
                "manifest_path": str(outputs.manifest_path),
                "reconciliation_path": str(outputs.reconciliation_path),
                "check_path": str(outputs.check_path),
            },
            ensure_ascii=False,
        )
    )
    return 0 if outputs.status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ADJUDICATION_SOURCE_ENUM",
    "FORBIDDEN_G0_PHRASES",
    "FROZEN_TARGETS_64_SHA256",
    "G0_REF_CANONICAL_NAME",
    "HISTORY_ASSET_MANIFEST_FIELDS",
    "RECONCILIATION_REPORT_SCHEMA",
    "SCRIPT_VERSION",
    "AssetSpec",
    "B1AuditOutputs",
    "CheckStatus",
    "HistoryAssetRecord",
    "ReadOnlyViolationError",
    "ReadableStatus",
    "SeedTarget",
    "Targets64Verification",
    "audit_history_assets",
    "default_exact_forbidden_output_dirs",
    "default_historical_asset_specs",
    "default_readonly_historical_roots",
    "ensure_safe_output_dir",
    "main",
    "parse_targets_64",
    "reconcile_round1_round2_metrics",
    "run_b1_audit",
    "validate_history_asset_rows",
    "validate_reconciliation_report",
]
