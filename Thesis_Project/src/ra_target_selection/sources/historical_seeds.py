"""Read-only parser and SHA-256 verifier for the frozen 64-target historical seed list (RA-TS-1.1 §2.1, §5.2)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ra_target_selection.config import verify_historical_targets_64
from ra_target_selection.errors import ConfigContractError
from ra_target_selection.sources.base import (
    AccessMode,
    SourceDescriptor,
    SourceStatus,
    build_manifest_entry,
    compute_schema_hash,
    utc_now_iso,
)

HISTORICAL_SEEDS_SOURCE_ID = "historical_targets_64"

# Standard UniProtKB 6- or 10-character primary/secondary accession (with optional isoform suffix)
UNIPROT_ACCESSION_RE = re.compile(
    r"^(?:[OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2})(?:-\d+)?$"
)

_SEED_RECORD_SCHEMA_FIELDS: tuple[str, ...] = (
    "line_number",
    "seed_label",
    "raw_uniprot_id",
    "raw_line",
    "historical_seed",
    "auto_include_in_core",
)


@dataclass(frozen=True)
class HistoricalSeedRecord:
    """One parsed historical seed entry from read-only ``targets_64.txt``."""

    line_number: int
    seed_label: str
    raw_uniprot_id: str
    raw_line: str
    source_record_id: str
    input_sha256: str
    source_id: str = HISTORICAL_SEEDS_SOURCE_ID
    historical_seed: bool = True
    auto_include_in_core: bool = False


@dataclass(frozen=True)
class HistoricalSeedsBundle:
    """Verified read-only historical 64-target seed bundle with schema-valid manifest entry."""

    input_path: Path
    input_sha256: str
    records: tuple[HistoricalSeedRecord, ...]
    manifest_entry: dict[str, Any]


def load_historical_seeds(
    selection_config: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
    expected_count: int | None = 64,
    retrieved_at_utc: str | None = None,
) -> HistoricalSeedsBundle:
    """Verify SHA-256 and parse read-only ``targets_64.txt`` without modifying historical files."""
    seeds_cfg = selection_config.get("historical_seeds")
    if not isinstance(seeds_cfg, Mapping):
        raise ConfigContractError("Missing 'historical_seeds' section in selection config")

    if seeds_cfg.get("auto_include_in_core") is not False:
        raise ConfigContractError(
            "historical_seeds.auto_include_in_core must be strictly false (RA-TS-1.1 §1.2, §5.2)"
        )

    targets_path = verify_historical_targets_64(selection_config, repo_root=repo_root)
    expected_sha256 = str(seeds_cfg["targets_64_sha256"])

    raw_text = targets_path.read_text(encoding="utf-8-sig")
    parsed_records: list[HistoricalSeedRecord] = []
    seen_labels: set[str] = set()
    seen_uniprots: set[str] = set()

    for line_no, line in enumerate(raw_text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        normalized = stripped.replace("：", ":").replace("\u3000", " ")
        if ":" not in normalized:
            raise ConfigContractError(
                f"Malformed line {line_no} in {targets_path}: missing ':' separator ({stripped!r})"
            )

        label_part, rhs_part = normalized.split(":", 1)
        seed_label = label_part.strip()
        raw_uniprot = rhs_part.strip().upper()
        if not seed_label or not raw_uniprot:
            raise ConfigContractError(
                f"Malformed line {line_no} in {targets_path}: empty label or UniProt accession ({stripped!r})"
            )
        if not UNIPROT_ACCESSION_RE.match(raw_uniprot):
            raise ConfigContractError(
                f"Invalid UniProt accession {raw_uniprot!r} on line {line_no} in {targets_path}"
            )

        label_key = seed_label.upper()
        if label_key in seen_labels:
            raise ConfigContractError(
                f"Duplicate historical seed label {seed_label!r} on line {line_no} in {targets_path}"
            )
        if raw_uniprot in seen_uniprots:
            raise ConfigContractError(
                f"Duplicate historical seed UniProt {raw_uniprot!r} on line {line_no} in {targets_path}"
            )
        seen_labels.add(label_key)
        seen_uniprots.add(raw_uniprot)

        parsed_records.append(
            HistoricalSeedRecord(
                line_number=line_no,
                seed_label=seed_label,
                raw_uniprot_id=raw_uniprot,
                raw_line=stripped,
                source_record_id=f"targets_64:line_{line_no:02d}",
                input_sha256=expected_sha256,
            )
        )

    if expected_count is not None and len(parsed_records) != expected_count:
        raise ConfigContractError(
            f"Expected exactly {expected_count} historical seed records in {targets_path}, "
            f"got {len(parsed_records)}"
        )

    descriptor = SourceDescriptor(
        source_id=HISTORICAL_SEEDS_SOURCE_ID,
        required=True,
        enabled=True,
        access_mode=AccessMode.LOCAL_FILE,
        base_url_or_local_path=str(seeds_cfg["targets_64_path"]),
        requested_scope={
            "role": "historical_seed_union",
            "auto_include_in_core": False,
            "expected_count": expected_count,
        },
        query_text_or_request_body=f"read_only_file:{seeds_cfg['targets_64_path']}",
    )
    status = (
        SourceStatus.SUCCESS_COMPLETE
        if parsed_records
        else SourceStatus.SUCCESS_ZERO_RESULTS
    )
    manifest_entry = build_manifest_entry(
        descriptor,
        release_id=f"frozen_sha256:{expected_sha256[:12]}",
        retrieved_at_utc=retrieved_at_utc or utc_now_iso(),
        schema_hash=compute_schema_hash(_SEED_RECORD_SCHEMA_FIELDS),
        page_count=1,
        reported_total=len(parsed_records),
        received_rows=len(parsed_records),
        unique_source_records=len(parsed_records),
        snapshot_hash=expected_sha256,
        status=status,
        completion_proof={
            "cursor_exhausted": True,
            "duplicate_page_detected": False,
            "last_page_short": False,
            "http_status": None,
            "attempts": 1,
            "retry_after_honored": False,
            "error_detail": None,
        },
    )

    return HistoricalSeedsBundle(
        input_path=targets_path,
        input_sha256=expected_sha256,
        records=tuple(parsed_records),
        manifest_entry=manifest_entry,
    )
