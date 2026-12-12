"""Read-only historical asset catalog, hashing, and runtime schema validation for B1."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator

from history_audit._historical_paths import historical_path, workspace_relative_path
from history_audit._io_guard import file_sha256

ReadableStatus = Literal["READABLE", "MISSING", "UNREADABLE"]

HISTORY_ASSET_MANIFEST_FIELDS: tuple[str, ...] = (
    "asset_id",
    "historical_path",
    "asset_category",
    "version",
    "sha256",
    "size_bytes",
    "readable_status",
    "missing_reason",
    "source_batch",
)

HISTORY_ASSET_ROW_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": list(HISTORY_ASSET_MANIFEST_FIELDS),
    "properties": {
        "asset_id": {"type": "string", "minLength": 1},
        "historical_path": {"type": "string", "minLength": 1},
        "asset_category": {"type": "string", "minLength": 1},
        "version": {"type": "string", "minLength": 1},
        "sha256": {"type": "string", "pattern": "^(|[0-9a-f]{64})$"},
        "size_bytes": {"type": "integer", "minimum": 0},
        "readable_status": {"type": "string", "enum": ["READABLE", "MISSING", "UNREADABLE"]},
        "missing_reason": {"type": "string"},
        "source_batch": {"type": "string", "minLength": 1},
    },
}

_ASSET_ROW_VALIDATOR = Draft202012Validator(HISTORY_ASSET_ROW_SCHEMA)


@dataclass(frozen=True)
class AssetSpec:
    """Declarative entry describing one read-only historical asset to audit."""

    asset_id: str
    relative_path: str
    asset_category: str
    version: str
    source_batch: str


@dataclass(frozen=True)
class HistoryAssetRecord:
    """Single row of `history_asset_manifest.tsv`."""

    asset_id: str
    historical_path: str
    asset_category: str
    version: str
    sha256: str
    size_bytes: int
    readable_status: ReadableStatus
    missing_reason: str
    source_batch: str

    def to_tsv_row(self) -> dict[str, Any]:
        return asdict(self)


def _is_forbidden_secret_path(relative_path: str) -> bool:
    name = Path(relative_path.lower().replace("\\", "/")).name
    return name.endswith(".env") or "secret" in name


def _build_asset_record(
    spec: AssetSpec,
    *,
    normalized_rel: str,
    sha256: str,
    size_bytes: int,
    readable_status: ReadableStatus,
    missing_reason: str,
) -> HistoryAssetRecord:
    return HistoryAssetRecord(
        asset_id=spec.asset_id,
        historical_path=normalized_rel,
        asset_category=spec.asset_category,
        version=spec.version,
        sha256=sha256,
        size_bytes=size_bytes,
        readable_status=readable_status,
        missing_reason=missing_reason,
        source_batch=spec.source_batch,
    )


def validate_history_asset_rows(rows: Sequence[Mapping[str, Any]]) -> None:
    """Validate manifest rows against `HISTORY_ASSET_ROW_SCHEMA` before persistence."""
    for idx, row in enumerate(rows):
        errors = sorted(_ASSET_ROW_VALIDATOR.iter_errors(row), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            raise ValueError(f"Invalid history_asset_manifest row {idx}: {first.message}")


def default_historical_asset_specs() -> tuple[AssetSpec, ...]:
    """Return the canonical read-only historical asset catalog across all legacy roots."""
    return (
        # ExpA (Round 1)
        AssetSpec(
            "expa_targets_64_input",
            "ExpA/inputs/RA_KnowledgeBase_64_targets.txt",
            "seed_input",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_target_mapping_64",
            "ExpA/inputs/target_mapping_64.json",
            "seed_mapping",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_report",
            "ExpA/ExpA_64靶点人工与自动化Redocking对照实验报告.md",
            "report",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_audit_summary",
            "ExpA/audit/audit_summary.json",
            "audit_summary",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_manual_models_audit",
            "ExpA/audit/manual_models_audit.csv",
            "model_audit",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_auto_models_audit",
            "ExpA/audit/auto_models_audit.csv",
            "model_audit",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_summary_statistics_csv",
            "ExpA/analysis/summary_statistics.csv",
            "summary_statistics",
            "expA_v1",
            "ExpA",
        ),
        AssetSpec(
            "expa_summary_statistics_json",
            "ExpA/analysis/summary_statistics.json",
            "summary_statistics",
            "expA_v1",
            "ExpA",
        ),
        # ExpA_v2 (Round 2)
        AssetSpec(
            "expa_v2_targets_64_input",
            "ExpA_v2/inputs/targets_64.txt",
            "seed_input",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_report",
            "ExpA_v2/reports/ExpA_v2_第二轮自动化与对照实验完整报告.md",
            "report",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_target_status_64",
            "ExpA_v2/audit/v2_final_target_status_64.csv",
            "target_status",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_candidate_trace",
            "ExpA_v2/audit/v2_final_candidate_trace.csv",
            "candidate_trace",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_failures_log",
            "ExpA_v2/audit/v2_final_failures_log.csv",
            "failure_log",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_v1_strict_funnel",
            "ExpA_v2/audit/v1_strict_holo_funnel.json",
            "funnel_audit",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_stage_d_summary",
            "ExpA_v2/audit/stage_d_64t_run_summary.json",
            "run_summary",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_summary_statistics_csv",
            "ExpA_v2/analysis/summary_statistics.csv",
            "summary_statistics",
            "expA_v2",
            "ExpA_v2",
        ),
        AssetSpec(
            "expa_v2_summary_statistics_json",
            "ExpA_v2/analysis/summary_statistics.json",
            "summary_statistics",
            "expA_v2",
            "ExpA_v2",
        ),
        # CKB_DataProcess (v1 production + original M4 benchmark)
        AssetSpec(
            "ckb_dp_readme",
            "CKB_DataProcess/README.md",
            "code_doc",
            "ckb_dataprocess_v1",
            "CKB_DataProcess",
        ),
        AssetSpec(
            "ckb_dp_m4_protocol",
            "CKB_DataProcess/docs/M4_BENCHMARK_PROTOCOL.md",
            "benchmark_protocol",
            "m4_protocol_v1.0",
            "CKB_DataProcess",
        ),
        AssetSpec(
            "ckb_dp_acceptance_report",
            "CKB_DataProcess/docs/EXPERIMENT_ACCEPTANCE_REPORT.md",
            "acceptance_report",
            "m4_protocol_v1.0",
            "CKB_DataProcess",
        ),
        AssetSpec(
            "ckb_dp_progress_checkpoint",
            "CKB_DataProcess/docs/PROGRESS_CHECKPOINT.md",
            "checkpoint",
            "m4_protocol_v1.0",
            "CKB_DataProcess",
        ),
        # CKB_process_v2 (v2 production + frozen M4 protocol/dataset)
        AssetSpec(
            "ckb_v2_pipeline",
            "CKB_process_v2/pipeline.py",
            "pipeline_code",
            "ckb_process_v2",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_default_toml",
            "CKB_process_v2/configs/default.toml",
            "pipeline_config",
            "ckb_process_v2",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_models_toml",
            "CKB_process_v2/configs/models.toml",
            "model_registry",
            "m4_protocol_v1.0",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_m4_protocol",
            "CKB_process_v2/docs/M4_BENCHMARK_PROTOCOL.md",
            "benchmark_protocol",
            "m4_protocol_v1.0",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_progress_checkpoint",
            "CKB_process_v2/docs/PROGRESS_CHECKPOINT.md",
            "checkpoint",
            "m4_protocol_v1.0",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_m4_decision_schema",
            "CKB_process_v2/benchmark/schemas/m4_decision.schema.json",
            "schema",
            "m4_decision_v1.0",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_benchmark_manifest_20",
            "CKB_process_v2/benchmark/dataset/benchmark_manifest.json",
            "benchmark_dataset",
            "m4_benchmark_v1.0",
            "CKB_process_v2",
        ),
        AssetSpec(
            "ckb_v2_benchmark_gt_20",
            "CKB_process_v2/benchmark/dataset/benchmark_gt.json",
            "historical_gt_isolated",
            "m4_benchmark_v1.0",
            "CKB_process_v2",
        ),
        # CKB_RuntimeData/llm_benchmark (frozen legacy M4 runtime evidence & ledgers)
        AssetSpec(
            "legacy_m4_capabilities_snapshot",
            "CKB_RuntimeData/llm_benchmark/capabilities_snapshot.json",
            "capability_snapshot",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
        AssetSpec(
            "legacy_m4_dataset_prep_report",
            "CKB_RuntimeData/llm_benchmark/dataset_preparation_report.json",
            "dataset_preparation",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
        AssetSpec(
            "legacy_m4_usage_ledger",
            "CKB_RuntimeData/llm_benchmark/llm_usage_ledger.jsonl",
            "legacy_usage_ledger",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
        AssetSpec(
            "legacy_m4_final_ledger_summary",
            "CKB_RuntimeData/llm_benchmark/metrics/final_ledger_summary.json",
            "legacy_ledger_summary",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
        AssetSpec(
            "legacy_m4_eval_final_344",
            "CKB_RuntimeData/llm_benchmark/metrics/evaluation_holdout_test_final_344.json",
            "legacy_benchmark_metrics",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
        AssetSpec(
            "legacy_m4_eval_core_192",
            "CKB_RuntimeData/llm_benchmark/metrics/evaluation_holdout_test_core192.json",
            "legacy_benchmark_metrics",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
        AssetSpec(
            "legacy_m4_eval_native_32",
            "CKB_RuntimeData/llm_benchmark/metrics/evaluation_holdout_test_mode_a_native32.json",
            "legacy_benchmark_metrics",
            "m4_benchmark_v1.0",
            "CKB_RuntimeData/llm_benchmark",
        ),
    )


def audit_history_assets(
    workspace_root: Path,
    *,
    specs: Sequence[AssetSpec] | None = None,
) -> list[HistoryAssetRecord]:
    """Inspect historical assets read-only, recording SHA-256 and availability status."""
    selected_specs = default_historical_asset_specs() if specs is None else tuple(specs)
    records: list[HistoryAssetRecord] = []

    for spec in selected_specs:
        if _is_forbidden_secret_path(spec.relative_path):
            raise ValueError(
                f"Refusing to audit or hash secret/environment file: {spec.relative_path}"
            )
        target_path = historical_path(workspace_root, spec.relative_path)
        normalized_rel = workspace_relative_path(target_path, workspace_root)
        if not target_path.exists():
            records.append(
                _build_asset_record(
                    spec,
                    normalized_rel=normalized_rel,
                    sha256="",
                    size_bytes=0,
                    readable_status="MISSING",
                    missing_reason=f"File not found under workspace root: {normalized_rel}",
                )
            )
            continue
        if not target_path.is_file():
            records.append(
                _build_asset_record(
                    spec,
                    normalized_rel=normalized_rel,
                    sha256="",
                    size_bytes=0,
                    readable_status="UNREADABLE",
                    missing_reason=f"Expected file but found non-file path: {normalized_rel}",
                )
            )
            continue
        try:
            records.append(
                _build_asset_record(
                    spec,
                    normalized_rel=normalized_rel,
                    sha256=file_sha256(target_path),
                    size_bytes=target_path.stat().st_size,
                    readable_status="READABLE",
                    missing_reason="",
                )
            )
        except OSError as exc:
            records.append(
                _build_asset_record(
                    spec,
                    normalized_rel=normalized_rel,
                    sha256="",
                    size_bytes=0,
                    readable_status="UNREADABLE",
                    missing_reason=f"OSError reading {normalized_rel}: {exc}",
                )
            )

    return records
