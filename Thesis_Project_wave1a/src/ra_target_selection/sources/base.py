"""Scope loaders, source_manifest lifecycle, and pagination/retry/schema fault guards (RA-TS-1.1 §3.1-§3.3)."""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from common.hashing import (
    ContractError,
    canonical_json_bytes,
    sha256_bytes,
    validate_json_schema,
)
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import (
    ConfigContractError,
    ExitCode,
    TechnicalBlockedError,
)
from ra_target_selection.models import ReasonCode, StageStatus

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_DISEASE_SCOPE_SCHEMA_PATH = _REPO_ROOT / "schemas" / "disease_scope.schema.json"
_DEFAULT_PATHWAY_SCOPE_SCHEMA_PATH = _REPO_ROOT / "schemas" / "pathway_scope.schema.json"
_DEFAULT_SOURCE_MANIFEST_SCHEMA_PATH = _REPO_ROOT / "schemas" / "source_manifest.schema.json"

_FORBIDDEN_RELEASE_TOKENS = frozenset({"latest", "current"})
_RETRYABLE_HTTP_STATUSES = frozenset({429})

# Required Stage-1 discovery & identity sources per RA-TS-1.1 §3.1
S1_REQUIRED_SOURCE_IDS: frozenset[str] = frozenset(
    {
        "open_targets",
        "gwas_catalog",
        "europe_pmc",
        "hgnc",
        "uniprot",
        "historical_targets_64",
    }
)


class SourceStatus(str, Enum):
    """Per-source acquisition statuses mandated by RA-TS-1.1 §3.3."""

    SUCCESS_COMPLETE = "SUCCESS_COMPLETE"
    SUCCESS_ZERO_RESULTS = "SUCCESS_ZERO_RESULTS"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"
    DISABLED = "DISABLED"


_SUCCESS_STATUS_VALUES = frozenset(
    {SourceStatus.SUCCESS_COMPLETE.value, SourceStatus.SUCCESS_ZERO_RESULTS.value}
)
_FAILURE_STATUS_VALUES = frozenset({SourceStatus.FAILED.value, SourceStatus.PARTIAL.value})


class RunCompletenessStatus(str, Enum):
    """Run-level source completeness status (RA-TS-1.1 §3.1)."""

    SOURCE_COMPLETE = "SOURCE_COMPLETE"
    SOURCE_INCOMPLETE = "SOURCE_INCOMPLETE"


class AccessMode(str, Enum):
    """Supported data source access modes in source_manifest.json."""

    LOCAL_FILE = "LOCAL_FILE"
    LOCAL_SNAPSHOT = "LOCAL_SNAPSHOT"
    HTTP_REST = "HTTP_REST"
    HTTP_GRAPHQL = "HTTP_GRAPHQL"
    BULK_DOWNLOAD = "BULK_DOWNLOAD"


class SourceHttpError(TechnicalBlockedError):
    """Raised by a source adapter when an HTTP request returns an error status (e.g. 429, 503)."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.retry_after_seconds = retry_after_seconds


class SourceTimeoutError(TechnicalBlockedError):
    """Raised by a source adapter on upstream request timeout."""


class SourceSchemaChangedError(TechnicalBlockedError):
    """Raised when an upstream response schema deviates from the frozen expected schema."""

    failure_code: ReasonCode = ReasonCode.SCHEMA_CHANGED

    def __init__(
        self,
        message: str,
        *,
        expected_schema_hash: str | None = None,
        actual_schema_hash: str | None = None,
    ) -> None:
        super().__init__(message)
        self.expected_schema_hash = expected_schema_hash
        self.actual_schema_hash = actual_schema_hash


class PaginationIncompleteError(TechnicalBlockedError):
    """Raised when pagination breaks mid-stream or returns inconsistent page metadata."""

    failure_code: ReasonCode = ReasonCode.PAGINATION_INCOMPLETE

    def __init__(
        self,
        message: str,
        *,
        resume_cursor: str | None = None,
        received_rows: int = 0,
        reported_total: int | None = None,
    ) -> None:
        super().__init__(message)
        self.resume_cursor = resume_cursor
        self.received_rows = received_rows
        self.reported_total = reported_total


@dataclass(frozen=True)
class SourceDescriptor:
    """Static source request descriptor shared across manifest entries and fetch runs."""

    source_id: str
    required: bool
    enabled: bool
    access_mode: AccessMode
    base_url_or_local_path: str
    requested_scope: Any
    query_text_or_request_body: str | None = None


@dataclass(frozen=True)
class SourcePage:
    """One fetched page returned by an injected source boundary callable."""

    records: tuple[Mapping[str, Any], ...] | Sequence[Mapping[str, Any]]
    next_cursor: str | None = None
    reported_total: int | None = None
    page_size: int | None = None
    schema_signature: Any = None
    schema_hash: str | None = None
    http_status: int = 200
    release_id: str | None = None


@dataclass(frozen=True)
class SourceFetchResult:
    """Outcome of fetching a paginated source, including manifest entry and cache status."""

    manifest_entry: dict[str, Any]
    records: tuple[dict[str, Any], ...]
    stage_status: StageStatus
    exit_code: ExitCode
    failure_code: ReasonCode | None
    cache_written: bool
    cache_path: Path | None
    retry_sleep_delays: tuple[float, ...]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 Z format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    return value


def to_plain_data(value: Any) -> Any:
    """Recursively convert deeply immutable mappings/tuples (e.g. MappingProxyType) into plain dict/list."""
    if isinstance(value, Mapping):
        return {k: to_plain_data(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain_data(item) for item in value]
    return value


def compute_schema_hash(schema_signature: Any) -> str:
    """Compute canonical SHA-256 of a schema signature (field-name list/set or structured schema)."""
    if isinstance(schema_signature, (set, frozenset)):
        normalized: Any = sorted(str(item) for item in schema_signature)
    elif isinstance(schema_signature, Sequence) and not isinstance(schema_signature, (str, bytes)):
        plain_seq = to_plain_data(schema_signature)
        if all(isinstance(item, str) for item in plain_seq):
            normalized = sorted(set(plain_seq))
        else:
            normalized = plain_seq
    else:
        normalized = to_plain_data(schema_signature)
    return sha256_bytes(canonical_json_bytes(normalized))


def atomic_write_bytes(path: Path, data: bytes, *, repo_root: Path | None = None) -> Path:
    """Atomically write ``data`` to ``path`` after verifying it lies outside read-only/git roots."""
    resolved = path.resolve()
    ensure_writable_runtime_dir(resolved.parent, repo_root=repo_root)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(resolved.parent), prefix=f".{resolved.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, resolved)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return resolved


def _load_validated_yaml_mapping(
    config_path: Path | str,
    schema_path: Path,
    *,
    label: str,
) -> MappingProxyType[str, Any]:
    cfg_file = Path(config_path)
    try:
        raw_text = cfg_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigContractError(f"Failed to read {label} at {cfg_file}: {exc}") from exc

    try:
        loaded = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigContractError(f"Invalid YAML in {cfg_file}: {exc}") from exc

    if not isinstance(loaded, dict):
        raise ConfigContractError(f"{label} at {cfg_file} must be a YAML mapping")

    validate_json_schema(
        loaded,
        schema_path,
        error_cls=ConfigContractError,
        label=f"{label} schema validation",
    )
    return _freeze_value(loaded)


def _check_not_forbidden_release(
    release_id: Any,
    *,
    field_label: str,
    error_cls: type[ContractError] = ContractError,
) -> None:
    if isinstance(release_id, str) and release_id.strip().lower() in _FORBIDDEN_RELEASE_TOKENS:
        raise error_cls(
            f"{field_label} must not use mutable alias {release_id!r}; record a frozen release or null"
        )


def load_disease_scope(
    config_path: Path | str,
    schema_path: Path | str | None = None,
) -> MappingProxyType[str, Any]:
    """Load and validate ``disease_scope.yaml``, returning a deeply immutable mapping."""
    resolved_schema = (
        Path(schema_path) if schema_path is not None else _DEFAULT_DISEASE_SCOPE_SCHEMA_PATH
    )
    return _load_validated_yaml_mapping(config_path, resolved_schema, label="Disease scope")


def load_pathway_scope(
    config_path: Path | str,
    schema_path: Path | str | None = None,
) -> MappingProxyType[str, Any]:
    """Load and validate ``pathway_scope.yaml``, returning a deeply immutable mapping."""
    resolved_schema = (
        Path(schema_path) if schema_path is not None else _DEFAULT_PATHWAY_SCOPE_SCHEMA_PATH
    )
    loaded = _load_validated_yaml_mapping(config_path, resolved_schema, label="Pathway scope")
    _check_not_forbidden_release(
        loaded.get("reactome_release"),
        field_label="pathway_scope.reactome_release",
        error_cls=ConfigContractError,
    )
    for axis in loaded["axes"]:
        for pathway in axis["reactome_pathways"]:
            _check_not_forbidden_release(
                pathway.get("reactome_release"),
                field_label=f"pathway_scope.axes[{axis['axis_id']}].reactome_release",
                error_cls=ConfigContractError,
            )
    return loaded


def build_manifest_entry(
    descriptor: SourceDescriptor,
    *,
    release_id: str | None,
    retrieved_at_utc: str | None,
    schema_hash: str | None,
    page_count: int,
    reported_total: int | None,
    received_rows: int,
    unique_source_records: int,
    snapshot_hash: str | None,
    status: SourceStatus,
    failure_code: ReasonCode | None = None,
    resume_cursor: str | None = None,
    completion_proof: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one normalized ``source_manifest.json`` source entry from a ``SourceDescriptor``."""
    query_text = descriptor.query_text_or_request_body
    query_hash = (
        sha256_bytes(query_text.encode("utf-8")) if query_text is not None else None
    )
    return {
        "source_id": descriptor.source_id,
        "required": descriptor.required,
        "enabled": descriptor.enabled,
        "access_mode": descriptor.access_mode.value,
        "base_url_or_local_path": descriptor.base_url_or_local_path,
        "release_id": release_id,
        "retrieved_at_utc": retrieved_at_utc,
        "query_text_or_request_body": query_text,
        "query_hash": query_hash,
        "schema_hash": schema_hash,
        "requested_scope": to_plain_data(descriptor.requested_scope),
        "page_count": page_count,
        "reported_total": reported_total,
        "received_rows": received_rows,
        "unique_source_records": unique_source_records,
        "raw_or_normalized_snapshot_hash": snapshot_hash,
        "status": status.value,
        "failure_code": failure_code.value if failure_code is not None else None,
        "resume_cursor": resume_cursor,
        "completion_proof": completion_proof,
    }


def _evaluate_manifest_completeness(
    plain_entries: Sequence[Mapping[str, Any]],
    expected_required_source_ids: Collection[str] | None = None,
    declared_missing_required: Collection[str] = (),
) -> tuple[RunCompletenessStatus, list[str], list[str]]:
    present_ids = {str(entry["source_id"]) for entry in plain_entries}
    missing_or_failed_required = {
        str(entry["source_id"])
        for entry in plain_entries
        if entry.get("required") and entry.get("status") not in _SUCCESS_STATUS_VALUES
    }
    if expected_required_source_ids is not None:
        for req_id in expected_required_source_ids:
            if req_id not in present_ids:
                missing_or_failed_required.add(req_id)
    else:
        for declared_id in declared_missing_required:
            if declared_id not in present_ids:
                missing_or_failed_required.add(declared_id)

    failed_optional = sorted(
        str(entry["source_id"])
        for entry in plain_entries
        if (not entry.get("required"))
        and entry.get("enabled")
        and entry.get("status") in _FAILURE_STATUS_VALUES
    )
    missing_required_sorted = sorted(missing_or_failed_required)
    completeness = (
        RunCompletenessStatus.SOURCE_INCOMPLETE
        if (missing_required_sorted or failed_optional)
        else RunCompletenessStatus.SOURCE_COMPLETE
    )
    return completeness, missing_required_sorted, failed_optional


def validate_source_manifest(
    manifest: Mapping[str, Any],
    schema_path: Path | str | None = None,
    *,
    expected_required_source_ids: Collection[str] | None = None,
) -> None:
    """Validate ``source_manifest.json`` against schema and cross-field completeness invariants."""
    plain = to_plain_data(manifest)
    resolved_schema = (
        Path(schema_path) if schema_path is not None else _DEFAULT_SOURCE_MANIFEST_SCHEMA_PATH
    )
    validate_json_schema(
        plain,
        resolved_schema,
        error_cls=ContractError,
        label="Source manifest schema validation",
    )

    seen_source_ids: set[str] = set()
    for entry in plain["sources"]:
        source_id = entry["source_id"]
        if source_id in seen_source_ids:
            raise ContractError(f"Duplicate source_id {source_id!r} in source_manifest")
        seen_source_ids.add(source_id)

        _check_not_forbidden_release(
            entry.get("release_id"),
            field_label=f"source_manifest.sources[{source_id}].release_id",
            error_cls=ContractError,
        )

        status = entry["status"]
        reported_total = entry["reported_total"]
        received_rows = entry["received_rows"]
        if (
            status == SourceStatus.SUCCESS_COMPLETE.value
            and reported_total is not None
            and received_rows < reported_total
        ):
            raise ContractError(
                f"Source {source_id!r} claims SUCCESS_COMPLETE with received_rows={received_rows} "
                f"< reported_total={reported_total}"
            )
        if status == SourceStatus.SUCCESS_ZERO_RESULTS.value and reported_total not in (None, 0):
            raise ContractError(
                f"Source {source_id!r} claims SUCCESS_ZERO_RESULTS with reported_total={reported_total}"
            )

    expected_completeness, expected_missing_required, expected_failed_optional = (
        _evaluate_manifest_completeness(
            plain["sources"],
            expected_required_source_ids=expected_required_source_ids,
            declared_missing_required=plain["missing_or_failed_required_sources"],
        )
    )
    actual_completeness = plain["run_completeness_status"]
    if actual_completeness != expected_completeness.value:
        raise ContractError(
            f"run_completeness_status mismatch: recorded {actual_completeness!r}, "
            f"expected {expected_completeness.value!r}"
        )
    if sorted(plain["missing_or_failed_required_sources"]) != expected_missing_required:
        raise ContractError(
            "missing_or_failed_required_sources does not match required source statuses"
        )
    if sorted(plain["failed_enabled_optional_sources"]) != expected_failed_optional:
        raise ContractError(
            "failed_enabled_optional_sources does not match enabled optional source statuses"
        )


def build_source_manifest(
    *,
    run_id: str,
    source_entries: Sequence[Mapping[str, Any]],
    protocol_version: str = "RA-TS-1.1",
    created_at_utc: str | None = None,
    expected_required_source_ids: Collection[str] | None = None,
    schema_path: Path | str | None = None,
) -> dict[str, Any]:
    """Assemble and validate a deterministic ``source_manifest.json`` payload."""
    plain_entries = sorted(
        (to_plain_data(entry) for entry in source_entries),
        key=lambda item: str(item.get("source_id", "")),
    )
    completeness, missing_required, failed_optional = _evaluate_manifest_completeness(
        plain_entries,
        expected_required_source_ids=expected_required_source_ids,
    )
    manifest: dict[str, Any] = {
        "schema_version": "1.1",
        "protocol_version": protocol_version,
        "run_id": run_id,
        "created_at_utc": created_at_utc or utc_now_iso(),
        "run_completeness_status": completeness.value,
        "missing_or_failed_required_sources": missing_required,
        "failed_enabled_optional_sources": failed_optional,
        "sources": plain_entries,
    }
    validate_source_manifest(
        manifest,
        schema_path=schema_path,
        expected_required_source_ids=expected_required_source_ids,
    )
    return manifest


def write_source_manifest(
    manifest: Mapping[str, Any],
    output_path: Path | str,
    *,
    schema_path: Path | str | None = None,
    expected_required_source_ids: Collection[str] | None = None,
    repo_root: Path | None = None,
) -> Path:
    """Validate and atomically write ``source_manifest.json`` in UTF-8 / LF / sorted-key format."""
    plain = to_plain_data(manifest)
    validate_source_manifest(
        plain,
        schema_path=schema_path,
        expected_required_source_ids=expected_required_source_ids,
    )
    serialized = (
        json.dumps(plain, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    return atomic_write_bytes(Path(output_path), serialized, repo_root=repo_root)


def read_source_manifest(
    manifest_path: Path | str,
    *,
    schema_path: Path | str | None = None,
    expected_required_source_ids: Collection[str] | None = None,
) -> dict[str, Any]:
    """Read and validate ``source_manifest.json`` from disk."""
    path = Path(manifest_path)
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"Failed to read source_manifest at {path}: {exc}") from exc
    validate_source_manifest(
        loaded,
        schema_path=schema_path,
        expected_required_source_ids=expected_required_source_ids,
    )
    return loaded


def raise_for_source_failure(result: SourceFetchResult) -> None:
    """Raise ``TechnicalBlockedError`` (exit code 3) if ``result`` ended in a technical failure."""
    if result.stage_status == StageStatus.BLOCKED_TECHNICAL:
        entry = result.manifest_entry
        detail = (entry.get("completion_proof") or {}).get("error_detail") or ""
        raise TechnicalBlockedError(
            f"Source {entry['source_id']!r} blocked with status={entry['status']} "
            f"failure_code={entry['failure_code']} resume_cursor={entry['resume_cursor']!r}"
            + (f": {detail}" if detail else "")
        )


def _is_retryable_http_status(http_status: int) -> bool:
    return http_status in _RETRYABLE_HTTP_STATUSES or 500 <= http_status < 600


def _resolve_page_schema_hash(page: SourcePage, plain_records: list[dict[str, Any]]) -> str | None:
    if page.schema_hash is not None:
        return page.schema_hash
    if page.schema_signature is not None:
        return compute_schema_hash(page.schema_signature)
    if plain_records:
        all_keys = sorted({str(key) for rec in plain_records for key in rec.keys()})
        return compute_schema_hash(all_keys)
    return None


def fetch_paginated_source(
    *,
    source_id: str,
    required: bool,
    enabled: bool,
    access_mode: AccessMode,
    base_url_or_local_path: str,
    requested_scope: Mapping[str, Any] | str,
    query_text_or_request_body: str | None,
    fetch_page: Callable[[str | None], SourcePage],
    expected_schema_hash: str | None = None,
    expected_required_keys: Collection[str] | None = None,
    source_retries: int = 3,
    respect_retry_after: bool = True,
    cache_dir: Path | str | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    now_utc_fn: Callable[[], str] | None = None,
    repo_root: Path | None = None,
) -> SourceFetchResult:
    """Fetch all pages from a source with retry, Retry-After, pagination, schema, and cache guards.

    Technical failures (HTTP 429/5xx, timeouts, incomplete pagination, duplicate pages, schema
    drift, or mid-run release drift) NEVER write an empty or partial success cache file; they
    return ``StageStatus.BLOCKED_TECHNICAL`` with ``ExitCode.TECHNICAL_BLOCKED`` and preserve
    ``resume_cursor`` for replay/recovery.
    """
    if source_retries < 0:
        raise ContractError("source_retries must be non-negative")
    descriptor = SourceDescriptor(
        source_id=source_id,
        required=required,
        enabled=enabled,
        access_mode=access_mode,
        base_url_or_local_path=base_url_or_local_path,
        requested_scope=to_plain_data(requested_scope),
        query_text_or_request_body=query_text_or_request_body,
    )

    if not enabled:
        entry = build_manifest_entry(
            descriptor,
            release_id=None,
            retrieved_at_utc=None,
            schema_hash=expected_schema_hash,
            page_count=0,
            reported_total=None,
            received_rows=0,
            unique_source_records=0,
            snapshot_hash=None,
            status=SourceStatus.DISABLED,
        )
        return SourceFetchResult(
            manifest_entry=entry,
            records=(),
            stage_status=StageStatus.NOT_EVALUATED,
            exit_code=ExitCode.OK,
            failure_code=None,
            cache_written=False,
            cache_path=None,
            retry_sleep_delays=(),
        )

    clock = now_utc_fn or utc_now_iso
    sleeper = sleep_fn or time.sleep
    retrieved_at = clock()

    collected_records: list[dict[str, Any]] = []
    unique_record_hashes: set[str] = set()
    seen_page_hashes: set[str] = set()
    seen_cursors: set[str | None] = set()
    retry_delays: list[float] = []

    page_count = 0
    total_attempts = 0
    reported_total: int | None = None
    observed_release_id: str | None = None
    observed_schema_hash: str | None = expected_schema_hash
    last_http_status: int | None = None
    retry_after_honored = False
    last_page_short = False
    current_cursor: str | None = None

    def _blocked_result(
        *,
        failure_code: ReasonCode,
        resume_cursor: str | None,
        duplicate_page_detected: bool = False,
        error_detail: str,
    ) -> SourceFetchResult:
        status = SourceStatus.PARTIAL if collected_records else SourceStatus.FAILED
        entry = build_manifest_entry(
            descriptor,
            release_id=observed_release_id,
            retrieved_at_utc=retrieved_at,
            schema_hash=observed_schema_hash,
            page_count=page_count,
            reported_total=reported_total,
            received_rows=len(collected_records),
            unique_source_records=len(unique_record_hashes),
            snapshot_hash=None,
            status=status,
            failure_code=failure_code,
            resume_cursor=resume_cursor,
            completion_proof={
                "cursor_exhausted": False,
                "duplicate_page_detected": duplicate_page_detected,
                "last_page_short": False,
                "http_status": last_http_status,
                "attempts": total_attempts,
                "retry_after_honored": retry_after_honored,
                "error_detail": error_detail,
            },
        )
        return SourceFetchResult(
            manifest_entry=entry,
            records=tuple(collected_records),
            stage_status=StageStatus.BLOCKED_TECHNICAL,
            exit_code=ExitCode.TECHNICAL_BLOCKED,
            failure_code=failure_code,
            cache_written=False,
            cache_path=None,
            retry_sleep_delays=tuple(retry_delays),
        )

    while True:
        if current_cursor in seen_cursors:
            return _blocked_result(
                failure_code=ReasonCode.PAGINATION_INCOMPLETE,
                resume_cursor=current_cursor,
                duplicate_page_detected=True,
                error_detail=f"Cursor loop detected: repeated cursor {current_cursor!r}",
            )
        seen_cursors.add(current_cursor)

        page: SourcePage | None = None
        for retry_idx in range(source_retries + 1):
            total_attempts += 1
            try:
                page = fetch_page(current_cursor)
                last_http_status = page.http_status
                if not 200 <= page.http_status < 300:
                    raise SourceHttpError("Unsuccessful source response", http_status=page.http_status)
                break
            except SourceSchemaChangedError as exc:
                observed_schema_hash = exc.actual_schema_hash or observed_schema_hash
                return _blocked_result(
                    failure_code=ReasonCode.SCHEMA_CHANGED,
                    resume_cursor=current_cursor,
                    error_detail=str(exc),
                )
            except PaginationIncompleteError as exc:
                return _blocked_result(
                    failure_code=ReasonCode.PAGINATION_INCOMPLETE,
                    resume_cursor=exc.resume_cursor if exc.resume_cursor is not None else current_cursor,
                    error_detail=str(exc),
                )
            except SourceHttpError as exc:
                last_http_status = exc.http_status
                can_retry = _is_retryable_http_status(exc.http_status) and retry_idx < source_retries
                if not can_retry:
                    return _blocked_result(
                        failure_code=ReasonCode.SOURCE_UNAVAILABLE,
                        resume_cursor=current_cursor,
                        error_detail=f"HTTP {exc.http_status}: {exc}",
                    )
                if respect_retry_after and exc.retry_after_seconds is not None and exc.retry_after_seconds >= 0:
                    delay = float(exc.retry_after_seconds)
                    retry_after_honored = True
                else:
                    delay = float(2**retry_idx)
                retry_delays.append(delay)
                sleeper(delay)
            except (SourceTimeoutError, TimeoutError) as exc:
                if retry_idx >= source_retries:
                    return _blocked_result(
                        failure_code=ReasonCode.SOURCE_UNAVAILABLE,
                        resume_cursor=current_cursor,
                        error_detail=f"Timeout: {exc}",
                    )
                delay = float(2**retry_idx)
                retry_delays.append(delay)
                sleeper(delay)

        assert page is not None

        _check_not_forbidden_release(
            page.release_id,
            field_label=f"source[{source_id}].release_id",
            error_cls=ContractError,
        )
        if page.release_id is not None:
            if observed_release_id is None:
                observed_release_id = page.release_id
            elif page.release_id != observed_release_id:
                return _blocked_result(
                    failure_code=ReasonCode.CHECKPOINT_MISMATCH,
                    resume_cursor=current_cursor,
                    error_detail=(
                        f"Release changed mid-pagination from {observed_release_id!r} "
                        f"to {page.release_id!r}"
                    ),
                )

        plain_page_records = [to_plain_data(rec) for rec in page.records]

        page_schema_hash = _resolve_page_schema_hash(page, plain_page_records)
        if observed_schema_hash is not None and page_schema_hash is not None:
            if page_schema_hash != observed_schema_hash:
                previous_schema_hash = observed_schema_hash
                observed_schema_hash = page_schema_hash
                return _blocked_result(
                    failure_code=ReasonCode.SCHEMA_CHANGED,
                    resume_cursor=current_cursor,
                    error_detail=(
                        f"Schema hash mismatch: expected {previous_schema_hash}, "
                        f"got {page_schema_hash}"
                    ),
                )
        if expected_required_keys is not None:
            required_key_set = set(expected_required_keys)
            for rec in plain_page_records:
                missing_keys = sorted(required_key_set - set(rec.keys()))
                if missing_keys:
                    return _blocked_result(
                        failure_code=ReasonCode.SCHEMA_CHANGED,
                        resume_cursor=current_cursor,
                        error_detail=f"Missing required schema keys: {missing_keys}",
                    )
        if page_schema_hash is not None:
            observed_schema_hash = page_schema_hash

        if plain_page_records:
            page_hash = sha256_bytes(canonical_json_bytes(plain_page_records))
            if page_hash in seen_page_hashes:
                return _blocked_result(
                    failure_code=ReasonCode.PAGINATION_INCOMPLETE,
                    resume_cursor=current_cursor,
                    duplicate_page_detected=True,
                    error_detail="Duplicate page content detected during pagination",
                )
            seen_page_hashes.add(page_hash)

        if page.reported_total is not None:
            if reported_total is None:
                reported_total = page.reported_total
            elif page.reported_total != reported_total:
                return _blocked_result(
                    failure_code=ReasonCode.PAGINATION_INCOMPLETE,
                    resume_cursor=current_cursor,
                    error_detail=(
                        f"reported_total changed mid-pagination from {reported_total} "
                        f"to {page.reported_total}"
                    ),
                )

        page_count += 1
        for rec in plain_page_records:
            collected_records.append(rec)
            unique_record_hashes.add(sha256_bytes(canonical_json_bytes(rec)))

        # Reset per page so completion_proof strictly reflects the final page
        last_page_short = bool(page.page_size is not None and len(plain_page_records) < page.page_size)

        if page.next_cursor is None or page.next_cursor == "":
            break
        if not plain_page_records:
            return _blocked_result(
                failure_code=ReasonCode.PAGINATION_INCOMPLETE,
                resume_cursor=page.next_cursor,
                error_detail="Empty page returned while next_cursor remained non-empty",
            )
        current_cursor = page.next_cursor

    if reported_total is not None and len(collected_records) < reported_total:
        return _blocked_result(
            failure_code=ReasonCode.PAGINATION_INCOMPLETE,
            resume_cursor=current_cursor,
            error_detail=(
                f"Pagination terminated early: received_rows={len(collected_records)} "
                f"< reported_total={reported_total}"
            ),
        )

    snapshot_hash = sha256_bytes(canonical_json_bytes(collected_records))
    final_status = (
        SourceStatus.SUCCESS_COMPLETE
        if collected_records
        else SourceStatus.SUCCESS_ZERO_RESULTS
    )
    entry = build_manifest_entry(
        descriptor,
        release_id=observed_release_id,
        retrieved_at_utc=retrieved_at,
        schema_hash=observed_schema_hash,
        page_count=page_count,
        reported_total=reported_total,
        received_rows=len(collected_records),
        unique_source_records=len(unique_record_hashes),
        snapshot_hash=snapshot_hash,
        status=final_status,
        completion_proof={
            "cursor_exhausted": True,
            "duplicate_page_detected": False,
            "last_page_short": last_page_short,
            "http_status": last_http_status,
            "attempts": total_attempts,
            "retry_after_honored": retry_after_honored,
            "error_detail": None,
        },
    )

    cache_written = False
    cache_path: Path | None = None
    if cache_dir is not None:
        cache_key = sha256_bytes(
            canonical_json_bytes(
                {
                    "source_id": source_id,
                    "release_id": observed_release_id,
                    "query_hash": entry["query_hash"],
                    "schema_hash": observed_schema_hash,
                    "requested_scope": descriptor.requested_scope,
                }
            )
        )
        cache_payload = {
            "source_id": source_id,
            "release_id": observed_release_id,
            "retrieved_at_utc": retrieved_at,
            "query_hash": entry["query_hash"],
            "schema_hash": observed_schema_hash,
            "requested_scope": descriptor.requested_scope,
            "status": final_status.value,
            "snapshot_hash": snapshot_hash,
            "records": collected_records,
        }
        cache_target = Path(cache_dir) / f"{source_id}_{cache_key[:16]}.json"
        cache_bytes = (
            json.dumps(cache_payload, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
            + "\n"
        ).encode("utf-8")
        cache_path = atomic_write_bytes(cache_target, cache_bytes, repo_root=repo_root)
        cache_written = True

    return SourceFetchResult(
        manifest_entry=entry,
        records=tuple(collected_records),
        stage_status=StageStatus.PASS,
        exit_code=ExitCode.OK,
        failure_code=None,
        cache_written=cache_written,
        cache_path=cache_path,
        retry_sleep_delays=tuple(retry_delays),
    )
