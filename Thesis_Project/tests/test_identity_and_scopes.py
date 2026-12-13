"""Tests for Ticket 02 (A2): scope/manifest schemas, source guards (T24), historical seeds, and S1 identity normalization (T01, T02)."""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from common.hashing import ContractError, FileHashMismatchError, sha256_file, validate_json_schema
from ra_target_selection.config import load_selection_config
from ra_target_selection.errors import (
    ConfigContractError,
    ExitCode,
    ReadOnlyBoundaryError,
    TechnicalBlockedError,
)
from ra_target_selection.identity import (
    HgncEntry,
    IdentityReferenceSnapshot,
    RawCandidateRecord,
    UniProtEntry,
    evaluate_disease_scope,
    historical_seeds_to_raw_candidates,
    normalize_candidates,
    write_s1_outputs,
)
from ra_target_selection.models import ReasonCode, StageStatus
from ra_target_selection.sources.base import (
    S1_REQUIRED_SOURCE_IDS,
    AccessMode,
    PaginationIncompleteError,
    SourceHttpError,
    SourcePage,
    SourceSchemaChangedError,
    SourceStatus,
    build_source_manifest,
    compute_schema_hash,
    fetch_paginated_source,
    load_disease_scope,
    load_pathway_scope,
    raise_for_source_failure,
    read_source_manifest,
    to_plain_data,
    validate_source_manifest,
    write_source_manifest,
)
from ra_target_selection.sources.historical_seeds import (
    HistoricalSeedRecord,
    HistoricalSeedsBundle,
    load_historical_seeds,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DISEASE_SCOPE_PATH = REPO_ROOT / "configs" / "disease_scope.yaml"
PATHWAY_SCOPE_PATH = REPO_ROOT / "configs" / "pathway_scope.yaml"
DISEASE_SCHEMA_PATH = REPO_ROOT / "schemas" / "disease_scope.schema.json"
PATHWAY_SCHEMA_PATH = REPO_ROOT / "schemas" / "pathway_scope.schema.json"
SOURCE_MANIFEST_SCHEMA_PATH = REPO_ROOT / "schemas" / "source_manifest.schema.json"


# ---------------------------------------------------------------------------
# Slice 1: Scope & Source Manifest Schemas / YAML Loaders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table,field", [
    ("hgnc", "hgnc_id"), ("hgnc", "symbol"), ("hgnc", "locus_group"), ("hgnc", "status"),
    ("uniprot", "accession"), ("uniprot", "taxon_id"),
    ("uniprot", "reviewed"), ("uniprot", "entry_status"),
])
@pytest.mark.parametrize("missing_column", [False, True])
def test_review_snapshot_missing_identity_evidence_is_contract_error(
    tmp_path: Path, table: str, field: str, missing_column: bool,
) -> None:
    rows = {
        "hgnc": {"hgnc_id": "HGNC:6190", "symbol": "JAK1", "uniprot_ids": "P23458",
                 "locus_group": "protein-coding gene", "status": "Approved"},
        "uniprot": {"accession": "P23458", "taxon_id": "9606", "reviewed": "true",
                    "entry_status": "ACTIVE", "hgnc_id": "HGNC:6190"},
    }
    if missing_column:
        del rows[table][field]
    else:
        rows[table][field] = ""
    for name, row in rows.items():
        with (tmp_path / f"{name}.tsv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(row), delimiter="\t")
            writer.writeheader()
            writer.writerow(row)
    with pytest.raises(ContractError):
        IdentityReferenceSnapshot.from_tsv_files(tmp_path / "hgnc.tsv", tmp_path / "uniprot.tsv")


@pytest.mark.parametrize("http_status", [429, 503, 404])
def test_review_returned_http_failure_cannot_be_cached_as_success(
    tmp_path: Path, http_status: int,
) -> None:
    attempts = []
    def fetch(cursor):
        attempts.append(cursor)
        return SourcePage(records=(), http_status=http_status)
    result = fetch_paginated_source(
        source_id="test_source", required=True, enabled=True, access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://example.invalid", requested_scope={},
        query_text_or_request_body=None, fetch_page=fetch, source_retries=1,
        cache_dir=tmp_path / "cache", sleep_fn=lambda _: None,
    )
    assert result.exit_code == ExitCode.TECHNICAL_BLOCKED
    assert result.failure_code == ReasonCode.SOURCE_UNAVAILABLE
    assert result.manifest_entry["status"] == SourceStatus.FAILED.value
    assert len(attempts) == (2 if http_status in (429, 503) else 1)
    assert not result.cache_written
    assert not list(tmp_path.rglob("*.json"))


def test_review_observed_schema_drift_blocks_without_preconfigured_hash(tmp_path: Path) -> None:
    pages = {
        None: SourcePage(records=({"id": "first", "gene": "JAK1"},), next_cursor="p2"),
        "p2": SourcePage(records=({"id": "second", "renamed_gene": "SYK"},)),
    }
    result = fetch_paginated_source(
        source_id="test_source", required=True, enabled=True, access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://example.invalid", requested_scope={},
        query_text_or_request_body=None, fetch_page=lambda cursor: pages[cursor],
        cache_dir=tmp_path / "cache",
    )
    assert result.exit_code == ExitCode.TECHNICAL_BLOCKED
    assert result.failure_code == ReasonCode.SCHEMA_CHANGED
    assert result.manifest_entry["status"] == SourceStatus.PARTIAL.value
    assert result.manifest_entry["resume_cursor"] == "p2"
    assert len(result.records) == 1
    assert not result.cache_written
    assert not list(tmp_path.rglob("*.json"))


def test_disease_scope_yaml_validates_against_schema_and_is_immutable() -> None:
    scope = load_disease_scope(DISEASE_SCOPE_PATH)

    assert scope["protocol_version"] == "RA-TS-1.1"
    assert scope["primary_disease"]["id"] == "MONDO_0008383"
    drug_response_rule = next(
        item for item in scope["excluded_phenotypes"]
        if item["category"] == "DRUG_RESPONSE_OR_PHARMACOGENOMICS"
    )
    assert drug_response_rule["allowed_ra_context_disease_ids"] == ()
    assert scope["include_all_descendants"] is False
    assert scope["allowed_subtypes"] == ()
    assert scope["propagation_policy"]["separate_direct_and_propagated"] is True
    assert scope["propagation_policy"]["tag_propagated_field"] == "propagated"
    excluded_categories = {item["category"] for item in scope["excluded_phenotypes"]}
    assert {
        "RHEUMATOID_FACTOR_MEASUREMENT",
        "AUTOANTIBODY_TITER",
        "DRUG_RESPONSE_OR_PHARMACOGENOMICS",
        "RA_COMPLICATION_OR_COMORBIDITY",
        "MIXED_OR_COMPOSITE_PHENOTYPE",
    }.issubset(excluded_categories)

    with pytest.raises(TypeError):
        scope["include_all_descendants"] = True  # type: ignore[index]

    plain = to_plain_data(scope)
    assert isinstance(plain, dict)
    validate_json_schema(plain, DISEASE_SCHEMA_PATH)


def test_disease_scope_rejects_enabling_all_descendants(tmp_path: Path) -> None:
    raw = yaml.safe_load(DISEASE_SCOPE_PATH.read_text(encoding="utf-8"))
    bad = copy.deepcopy(raw)
    bad["include_all_descendants"] = True
    bad_path = tmp_path / "bad_disease_scope.yaml"
    bad_path.write_text(yaml.safe_dump(bad, sort_keys=False), encoding="utf-8")

    with pytest.raises(ConfigContractError) as exc_info:
        load_disease_scope(bad_path)
    assert isinstance(exc_info.value, ContractError)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_pathway_scope_yaml_validates_frozen_seven_axes_without_fabricated_ids() -> None:
    scope = load_pathway_scope(PATHWAY_SCOPE_PATH)

    assert scope["protocol_version"] == "RA-TS-1.1"
    assert scope["reactome_release"] is None
    assert scope["allow_broad_ancestor_coverage"] is False
    assert scope["allow_ppi_neighbor_expansion"] is False
    assert scope["allow_enrichment_only_coverage"] is False
    assert scope["allow_unreviewed_manual_mappings"] is False
    assert tuple(axis["axis_id"] for axis in scope["axes"]) == (
        "A01",
        "A02",
        "A03",
        "A04",
        "A05",
        "A06",
        "A07",
    )
    # Spec §8.2 forbids fabricating Reactome stable IDs from memory before preflight freeze
    for axis in scope["axes"]:
        assert axis["reactome_pathways"] == ()
        assert axis["manual_literature_mappings"] == ()

    blacklist_names = {entry["name"] for entry in scope["broad_ancestor_blacklist"]}
    assert "Immune System" in blacklist_names
    assert "Signal Transduction" in blacklist_names

    with pytest.raises(TypeError):
        scope["allow_ppi_neighbor_expansion"] = True  # type: ignore[index]

    plain = to_plain_data(scope)
    validate_json_schema(plain, PATHWAY_SCHEMA_PATH)


@pytest.mark.parametrize(
    ("mutator", "label"),
    [
        (lambda d: d.__setitem__("allow_ppi_neighbor_expansion", True), "ppi_expansion"),
        (lambda d: d.__setitem__("reactome_release", "current"), "current_release"),
        (lambda d: d.__setitem__("reactome_release", "latest"), "latest_release"),
        (lambda d: d["axes"].pop(), "missing_axis"),
    ],
)
def test_pathway_scope_rejects_contract_violations(
    tmp_path: Path,
    mutator: Any,
    label: str,
) -> None:
    raw = yaml.safe_load(PATHWAY_SCOPE_PATH.read_text(encoding="utf-8"))
    bad = copy.deepcopy(raw)
    mutator(bad)
    bad_path = tmp_path / f"bad_pathway_{label}.yaml"
    bad_path.write_text(yaml.safe_dump(bad, sort_keys=False), encoding="utf-8")

    with pytest.raises(ConfigContractError) as exc_info:
        load_pathway_scope(bad_path)
    assert exc_info.value.exit_code == ExitCode.CONTRACT_ERROR


def test_source_manifest_schema_enforces_status_and_release_rules() -> None:
    valid_manifest: dict[str, Any] = {
        "schema_version": "1.1",
        "protocol_version": "RA-TS-1.1",
        "run_id": "run_20261211_a2",
        "created_at_utc": "2026-12-11T08:00:00Z",
        "run_completeness_status": "SOURCE_COMPLETE",
        "missing_or_failed_required_sources": [],
        "failed_enabled_optional_sources": [],
        "sources": [
            {
                "source_id": "open_targets",
                "required": True,
                "enabled": True,
                "access_mode": "HTTP_GRAPHQL",
                "base_url_or_local_path": "https://api.platform.opentargets.org/graphql",
                "release_id": "2026.09",
                "retrieved_at_utc": "2026-12-11T08:00:01Z",
                "query_text_or_request_body": "query { disease(efoId:\"MONDO_0008383\") { id } }",
                "query_hash": "a" * 64,
                "schema_hash": "b" * 64,
                "requested_scope": {"disease_id": "MONDO_0008383"},
                "page_count": 2,
                "reported_total": 3,
                "received_rows": 3,
                "unique_source_records": 3,
                "raw_or_normalized_snapshot_hash": "c" * 64,
                "status": "SUCCESS_COMPLETE",
                "failure_code": None,
                "resume_cursor": None,
                "completion_proof": {
                    "cursor_exhausted": True,
                    "duplicate_page_detected": False,
                    "last_page_short": False,
                    "http_status": 200,
                    "attempts": 2,
                    "retry_after_honored": False,
                    "error_detail": None,
                },
            }
        ],
    }

    validate_source_manifest(valid_manifest)
    validate_json_schema(valid_manifest, SOURCE_MANIFEST_SCHEMA_PATH)

    # Reject "latest" release_id
    bad_latest = copy.deepcopy(valid_manifest)
    bad_latest["sources"][0]["release_id"] = "latest"
    with pytest.raises(ContractError) as latest_exc:
        validate_source_manifest(bad_latest)
    assert latest_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # Reject FAILED status without failure_code
    bad_failed = copy.deepcopy(valid_manifest)
    bad_failed["run_completeness_status"] = "SOURCE_INCOMPLETE"
    bad_failed["missing_or_failed_required_sources"] = ["open_targets"]
    bad_failed["sources"][0]["status"] = "FAILED"
    bad_failed["sources"][0]["failure_code"] = None
    with pytest.raises(ContractError) as failed_exc:
        validate_source_manifest(bad_failed)
    assert failed_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # Reject claiming SOURCE_COMPLETE when a required source FAILED
    bad_complete = copy.deepcopy(valid_manifest)
    bad_complete["sources"][0]["status"] = "FAILED"
    bad_complete["sources"][0]["failure_code"] = "SOURCE_UNAVAILABLE"
    with pytest.raises(ContractError) as complete_exc:
        validate_source_manifest(bad_complete)
    assert complete_exc.value.exit_code == ExitCode.CONTRACT_ERROR


# ---------------------------------------------------------------------------
# Slice 2: Paginated Source Guard, Retry-After, Schema Drift & Cache Safety (T24)
# ---------------------------------------------------------------------------


def test_fetch_paginated_source_completes_multipage_and_handles_zero_results_and_disabled(
    tmp_path: Path,
) -> None:
    cache_dir = tmp_path / "source_cache"
    pages = {
        None: SourcePage(
            records=({"id": "rec_1", "gene": "JAK1"}, {"id": "rec_2", "gene": "TYK2"}),
            next_cursor="p2",
            reported_total=3,
            page_size=2,
            schema_signature=("gene", "id"),
            release_id="2026.09",
        ),
        "p2": SourcePage(
            records=({"id": "rec_3", "gene": "SYK"},),
            next_cursor=None,
            reported_total=3,
            page_size=2,
            schema_signature=("gene", "id"),
            release_id="2026.09",
        ),
    }

    expected_schema_hash = compute_schema_hash(("gene", "id"))
    res = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query { disease(efoId:\"MONDO_0008383\") { id } }",
        fetch_page=lambda cursor: pages[cursor],
        expected_schema_hash=expected_schema_hash,
        cache_dir=cache_dir,
        now_utc_fn=lambda: "2026-12-11T08:00:00Z",
    )

    assert res.manifest_entry["status"] == SourceStatus.SUCCESS_COMPLETE.value
    assert res.manifest_entry["page_count"] == 2
    assert res.manifest_entry["reported_total"] == 3
    assert res.manifest_entry["received_rows"] == 3
    assert res.manifest_entry["unique_source_records"] == 3
    assert res.manifest_entry["failure_code"] is None
    assert res.stage_status == StageStatus.PASS
    assert res.exit_code == ExitCode.OK
    assert res.cache_written is True
    assert res.cache_path is not None and res.cache_path.is_file()

    # Unknown reported_total=None proves completion via cursor_exhausted + last_page_short
    no_total_res = fetch_paginated_source(
        source_id="gwas_catalog",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://www.ebi.ac.uk/gwas/rest/v2/associations",
        requested_scope={"efo_trait": "EFO_0000685"},
        query_text_or_request_body="efo_trait=EFO_0000685",
        fetch_page=lambda cursor: SourcePage(
            records=({"id": "gwas_1"},) if cursor is None else (),
            next_cursor=None,
            reported_total=None,
            page_size=20,
            release_id=None,
        ),
        now_utc_fn=lambda: "2026-12-11T08:01:00Z",
    )
    assert no_total_res.manifest_entry["status"] == SourceStatus.SUCCESS_COMPLETE.value
    assert no_total_res.manifest_entry["reported_total"] is None
    assert no_total_res.manifest_entry["completion_proof"]["cursor_exhausted"] is True
    assert no_total_res.manifest_entry["completion_proof"]["last_page_short"] is True

    # Genuine zero-results is strictly distinct from FAILED
    zero_cache = tmp_path / "zero_cache"
    zero_res = fetch_paginated_source(
        source_id="disgenet",
        required=False,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://api.disgenet.example/v1",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="disease=MONDO_0008383",
        fetch_page=lambda _cursor: SourcePage(records=(), next_cursor=None, reported_total=0),
        cache_dir=zero_cache,
        now_utc_fn=lambda: "2026-12-11T08:02:00Z",
    )
    assert zero_res.manifest_entry["status"] == SourceStatus.SUCCESS_ZERO_RESULTS.value
    assert zero_res.manifest_entry["received_rows"] == 0
    assert zero_res.stage_status == StageStatus.PASS
    assert zero_res.cache_written is True

    # Disabled source never calls fetch_page and writes no cache
    called = False

    def _should_not_run(_cursor: str | None) -> SourcePage:
        nonlocal called
        called = True
        return SourcePage(records=())

    disabled_res = fetch_paginated_source(
        source_id="bindingdb",
        required=False,
        enabled=False,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://bindingdb.example/api",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body=None,
        fetch_page=_should_not_run,
        cache_dir=tmp_path / "disabled_cache",
    )
    assert called is False
    assert disabled_res.manifest_entry["status"] == SourceStatus.DISABLED.value
    assert disabled_res.stage_status == StageStatus.NOT_EVALUATED
    assert disabled_res.cache_written is False


def test_t24_http_429_and_503_honor_retry_after_and_never_cache_empty_on_exhaustion(
    tmp_path: Path,
) -> None:
    # 1. Transient 429 (with Retry-After) + 503 recovering within source_retries=3
    transient_attempts = 0
    sleeps: list[float] = []

    def _flaky_then_ok(_cursor: str | None) -> SourcePage:
        nonlocal transient_attempts
        transient_attempts += 1
        if transient_attempts == 1:
            raise SourceHttpError("Rate limited", http_status=429, retry_after_seconds=2.5)
        if transient_attempts == 2:
            raise SourceHttpError("Service unavailable", http_status=503)
        return SourcePage(records=({"id": "ok_1"},), next_cursor=None, reported_total=1)

    recovered = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=_flaky_then_ok,
        source_retries=3,
        respect_retry_after=True,
        sleep_fn=sleeps.append,
        cache_dir=tmp_path / "cache_recovered",
        now_utc_fn=lambda: "2026-12-11T08:05:00Z",
    )
    assert recovered.manifest_entry["status"] == SourceStatus.SUCCESS_COMPLETE.value
    assert recovered.manifest_entry["completion_proof"]["retry_after_honored"] is True
    assert sleeps[0] == 2.5
    assert recovered.cache_written is True

    # 2. Persistent HTTP 503 exhausting retries -> FAILED + SOURCE_UNAVAILABLE + NO empty cache
    fail_cache = tmp_path / "cache_503"
    fail_attempts = 0

    def _always_503(_cursor: str | None) -> SourcePage:
        nonlocal fail_attempts
        fail_attempts += 1
        raise SourceHttpError("Upstream 503", http_status=503)

    failed = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=_always_503,
        source_retries=2,
        respect_retry_after=True,
        sleep_fn=lambda _s: None,
        cache_dir=fail_cache,
        now_utc_fn=lambda: "2026-12-11T08:06:00Z",
    )
    assert fail_attempts == 3  # 1 initial + 2 retries
    assert failed.manifest_entry["status"] == SourceStatus.FAILED.value
    assert failed.manifest_entry["failure_code"] == ReasonCode.SOURCE_UNAVAILABLE.value
    assert failed.stage_status == StageStatus.BLOCKED_TECHNICAL
    assert failed.exit_code == ExitCode.TECHNICAL_BLOCKED
    assert failed.cache_written is False
    assert not fail_cache.exists() or list(fail_cache.iterdir()) == []

    with pytest.raises(TechnicalBlockedError) as exc_info:
        raise_for_source_failure(failed)
    assert exc_info.value.exit_code == ExitCode.TECHNICAL_BLOCKED

    # 3. Mid-pagination HTTP 429 exhaustion -> PARTIAL + resume_cursor preserved + NO cache
    partial_cache = tmp_path / "cache_429_partial"
    partial_sleeps: list[float] = []

    def _page2_429(cursor: str | None) -> SourcePage:
        if cursor is None:
            return SourcePage(records=({"id": "r1"},), next_cursor="cursor_p2", reported_total=2)
        raise SourceHttpError("Too many requests", http_status=429, retry_after_seconds=4.0)

    partial = fetch_paginated_source(
        source_id="gwas_catalog",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://www.ebi.ac.uk/gwas/rest/v2/associations",
        requested_scope={"efo_trait": "EFO_0000685"},
        query_text_or_request_body="efo_trait=EFO_0000685",
        fetch_page=_page2_429,
        source_retries=1,
        respect_retry_after=True,
        sleep_fn=partial_sleeps.append,
        cache_dir=partial_cache,
        now_utc_fn=lambda: "2026-12-11T08:07:00Z",
    )
    assert partial.manifest_entry["status"] == SourceStatus.PARTIAL.value
    assert partial.manifest_entry["failure_code"] == ReasonCode.SOURCE_UNAVAILABLE.value
    assert partial.manifest_entry["resume_cursor"] == "cursor_p2"
    assert partial.manifest_entry["received_rows"] == 1
    assert partial_sleeps == [4.0]
    assert partial.stage_status == StageStatus.BLOCKED_TECHNICAL
    assert partial.cache_written is False
    assert not partial_cache.exists() or list(partial_cache.iterdir()) == []


def test_t24_pagination_incomplete_duplicate_page_schema_drift_and_release_drift_block_caching(
    tmp_path: Path,
) -> None:
    # 1. received_rows < reported_total when cursor ends prematurely -> PAGINATION_INCOMPLETE
    trunc_cache = tmp_path / "cache_trunc"
    trunc = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=lambda _cursor: SourcePage(
            records=({"id": "r1"},),
            next_cursor=None,
            reported_total=10,
        ),
        cache_dir=trunc_cache,
        now_utc_fn=lambda: "2026-12-11T08:10:00Z",
    )
    assert trunc.manifest_entry["status"] == SourceStatus.PARTIAL.value
    assert trunc.manifest_entry["failure_code"] == ReasonCode.PAGINATION_INCOMPLETE.value
    assert trunc.stage_status == StageStatus.BLOCKED_TECHNICAL
    assert trunc.cache_written is False
    assert not trunc_cache.exists() or list(trunc_cache.iterdir()) == []

    # 2. Duplicate page content (cursor loop / repeated page) -> PAGINATION_INCOMPLETE
    dup_cache = tmp_path / "cache_dup"
    dup_calls = 0

    def _duplicate_page(cursor: str | None) -> SourcePage:
        nonlocal dup_calls
        dup_calls += 1
        return SourcePage(
            records=({"id": "same_row"},),
            next_cursor=f"c{dup_calls}",
            reported_total=None,
        )

    dup = fetch_paginated_source(
        source_id="gwas_catalog",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://www.ebi.ac.uk/gwas/rest/v2/associations",
        requested_scope={"efo_trait": "EFO_0000685"},
        query_text_or_request_body="efo_trait=EFO_0000685",
        fetch_page=_duplicate_page,
        cache_dir=dup_cache,
        now_utc_fn=lambda: "2026-12-11T08:11:00Z",
    )
    assert dup.manifest_entry["status"] == SourceStatus.PARTIAL.value
    assert dup.manifest_entry["failure_code"] == ReasonCode.PAGINATION_INCOMPLETE.value
    assert dup.manifest_entry["completion_proof"]["duplicate_page_detected"] is True
    assert dup.manifest_entry["resume_cursor"] == "c1"
    assert dup.cache_written is False
    assert not dup_cache.exists() or list(dup_cache.iterdir()) == []

    # 3. Cursor explicitly broken mid-pagination via PaginationIncompleteError
    broken_cache = tmp_path / "cache_broken"

    def _broken_cursor(cursor: str | None) -> SourcePage:
        if cursor is None:
            return SourcePage(records=({"id": "r1"},), next_cursor="bad_tok", reported_total=5)
        raise PaginationIncompleteError(
            "Cursor expired mid-pagination",
            resume_cursor="bad_tok",
            received_rows=1,
            reported_total=5,
        )

    broken = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=_broken_cursor,
        cache_dir=broken_cache,
        now_utc_fn=lambda: "2026-12-11T08:11:30Z",
    )
    assert broken.manifest_entry["status"] == SourceStatus.PARTIAL.value
    assert broken.manifest_entry["failure_code"] == ReasonCode.PAGINATION_INCOMPLETE.value
    assert broken.manifest_entry["resume_cursor"] == "bad_tok"
    assert broken.cache_written is False

    # 4. Schema drift detected via expected_schema_hash / required keys -> SCHEMA_CHANGED
    schema_cache = tmp_path / "cache_schema"
    expected_hash = compute_schema_hash(("disease_id", "ensembl_id", "score"))
    drift = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=lambda _cursor: SourcePage(
            records=({"disease_id": "MONDO_0008383", "renamed_target_field": "ENSG00000162434"},),
            next_cursor=None,
            reported_total=1,
            schema_signature=("disease_id", "renamed_target_field"),
        ),
        expected_schema_hash=expected_hash,
        cache_dir=schema_cache,
        now_utc_fn=lambda: "2026-12-11T08:12:00Z",
    )
    assert drift.manifest_entry["status"] == SourceStatus.FAILED.value
    assert drift.manifest_entry["failure_code"] == ReasonCode.SCHEMA_CHANGED.value
    assert drift.stage_status == StageStatus.BLOCKED_TECHNICAL
    assert drift.cache_written is False
    assert not schema_cache.exists() or list(schema_cache.iterdir()) == []

    # 5. Mid-run release change -> PARTIAL + CHECKPOINT_MISMATCH + NO cache
    rel_cache = tmp_path / "cache_rel"

    def _release_drift(cursor: str | None) -> SourcePage:
        if cursor is None:
            return SourcePage(
                records=({"id": "r1"},), next_cursor="p2", reported_total=2, release_id="2026.09"
            )
        return SourcePage(
            records=({"id": "r2"},), next_cursor=None, reported_total=2, release_id="2026.10"
        )

    rel_res = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=_release_drift,
        cache_dir=rel_cache,
        now_utc_fn=lambda: "2026-12-11T08:13:00Z",
    )
    assert rel_res.manifest_entry["status"] == SourceStatus.PARTIAL.value
    assert rel_res.manifest_entry["failure_code"] == ReasonCode.CHECKPOINT_MISMATCH.value
    assert rel_res.cache_written is False
    assert not rel_cache.exists() or list(rel_cache.iterdir()) == []


def test_source_manifest_roundtrip_handles_mapping_proxy_and_marks_source_incomplete(
    tmp_path: Path,
) -> None:
    # Passing deeply immutable MappingProxyType from load_selection_config must serialize cleanly
    selection_cfg = load_selection_config(REPO_ROOT / "configs" / "selection_config.yaml")

    ok_result = fetch_paginated_source(
        source_id="gwas_catalog",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://www.ebi.ac.uk/gwas/rest/v2/associations",
        requested_scope=selection_cfg["disease"],
        query_text_or_request_body="efo_trait=EFO_0000685",
        fetch_page=lambda _c: SourcePage(records=({"id": "g1"},), next_cursor=None, reported_total=1),
        now_utc_fn=lambda: "2026-12-11T08:20:00Z",
    )
    failed_required = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope=selection_cfg["disease"],
        query_text_or_request_body="query {}",
        fetch_page=lambda _c: (_ for _ in ()).throw(
            SourceSchemaChangedError("Field removed", expected_schema_hash="a" * 64, actual_schema_hash="b" * 64)
        ),
        now_utc_fn=lambda: "2026-12-11T08:20:01Z",
    )
    disabled_optional = fetch_paginated_source(
        source_id="bindingdb",
        required=False,
        enabled=False,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://bindingdb.example",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body=None,
        fetch_page=lambda _c: SourcePage(records=()),
    )

    manifest = build_source_manifest(
        run_id="run_incomplete_test",
        source_entries=[
            ok_result.manifest_entry,
            failed_required.manifest_entry,
            disabled_optional.manifest_entry,
        ],
        created_at_utc="2026-12-11T08:20:05Z",
    )
    assert manifest["run_completeness_status"] == "SOURCE_INCOMPLETE"
    assert manifest["missing_or_failed_required_sources"] == ["open_targets"]
    assert manifest["failed_enabled_optional_sources"] == []

    manifest_path = tmp_path / "run_out" / "source_manifest.json"
    write_source_manifest(manifest, manifest_path)
    raw_bytes = manifest_path.read_bytes()
    assert b"\r\n" not in raw_bytes  # strict LF
    loaded = read_source_manifest(manifest_path)
    assert loaded == manifest

    # Guard against writing inside git repository
    with pytest.raises(ReadOnlyBoundaryError) as ro_exc:
        write_source_manifest(manifest, REPO_ROOT / "should_not_write.json")
    assert ro_exc.value.exit_code == ExitCode.CONTRACT_ERROR


# ---------------------------------------------------------------------------
# Slice 3: Read-Only Historical 64-Target Seeds (targets_64.txt)
# ---------------------------------------------------------------------------

EXPECTED_TARGETS_64_SHA256 = "d07265a6aeeaff6ae914054167643e8ef7df917978644c9b4d4fd399dff1715c"


def test_load_historical_seeds_parses_real_readonly_targets_64_and_validates_manifest() -> None:
    selection_cfg = load_selection_config(REPO_ROOT / "configs" / "selection_config.yaml")
    bundle = load_historical_seeds(
        selection_cfg,
        repo_root=REPO_ROOT,
        retrieved_at_utc="2026-12-11T08:30:00Z",
    )

    assert isinstance(bundle, HistoricalSeedsBundle)
    assert bundle.input_sha256 == EXPECTED_TARGETS_64_SHA256
    assert len(bundle.records) == 64
    assert all(isinstance(rec, HistoricalSeedRecord) for rec in bundle.records)
    assert all(rec.historical_seed is True for rec in bundle.records)
    assert all(rec.auto_include_in_core is False for rec in bundle.records)

    # Spot-check first and last known records from read-only targets_64.txt
    assert bundle.records[0].seed_label == "A1AG1"
    assert bundle.records[0].raw_uniprot_id == "P02763"
    assert bundle.records[0].raw_line == "A1AG1: P02763"
    assert bundle.records[-1].seed_label == "XCT"
    assert bundle.records[-1].raw_uniprot_id == "Q9UPY5"
    assert bundle.records[-1].raw_line == "XCT: Q9UPY5"

    # Historical file remains completely untouched on disk
    assert sha256_file(bundle.input_path) == EXPECTED_TARGETS_64_SHA256

    # Manifest entry conforms strictly to schemas/source_manifest.schema.json
    manifest = build_source_manifest(
        run_id="run_seeds_check",
        source_entries=[bundle.manifest_entry],
        created_at_utc="2026-12-11T08:30:01Z",
    )
    assert manifest["run_completeness_status"] == "SOURCE_COMPLETE"
    assert bundle.manifest_entry["source_id"] == "historical_targets_64"
    assert bundle.manifest_entry["received_rows"] == 64
    assert bundle.manifest_entry["unique_source_records"] == 64
    assert bundle.manifest_entry["raw_or_normalized_snapshot_hash"] == EXPECTED_TARGETS_64_SHA256


def test_load_historical_seeds_rejects_missing_hash_mismatch_and_malformed_lines(
    tmp_path: Path,
) -> None:
    # 1. Missing file -> FileHashMismatchError (exit code 2)
    missing_cfg = {
        "historical_seeds": {
            "targets_64_path": str(tmp_path / "does_not_exist.txt"),
            "targets_64_sha256": EXPECTED_TARGETS_64_SHA256,
            "auto_include_in_core": False,
        }
    }
    with pytest.raises(FileHashMismatchError) as missing_exc:
        load_historical_seeds(missing_cfg, repo_root=tmp_path)
    assert missing_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # 2. Hash mismatch -> FileHashMismatchError (exit code 2)
    sample = tmp_path / "targets_sample.txt"
    sample.write_text("JAK1: P23458\n", encoding="utf-8")
    mismatch_cfg = {
        "historical_seeds": {
            "targets_64_path": str(sample),
            "targets_64_sha256": "0" * 64,
            "auto_include_in_core": False,
        }
    }
    with pytest.raises(FileHashMismatchError) as mismatch_exc:
        load_historical_seeds(mismatch_cfg, repo_root=tmp_path)
    assert mismatch_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # 3. Malformed line (missing colon) -> ConfigContractError (exit code 2)
    malformed = tmp_path / "targets_bad.txt"
    malformed.write_text("JAK1 P23458\n", encoding="utf-8")
    malformed_cfg = {
        "historical_seeds": {
            "targets_64_path": str(malformed),
            "targets_64_sha256": sha256_file(malformed),
            "auto_include_in_core": False,
        }
    }
    with pytest.raises(ConfigContractError) as bad_exc:
        load_historical_seeds(malformed_cfg, repo_root=tmp_path, expected_count=1)
    assert bad_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # 4. Forbidden auto_include_in_core=True -> ConfigContractError (exit code 2)
    valid_one = tmp_path / "targets_one.txt"
    valid_one.write_text("JAK1: P23458\n", encoding="utf-8")
    bad_auto_cfg = {
        "historical_seeds": {
            "targets_64_path": str(valid_one),
            "targets_64_sha256": sha256_file(valid_one),
            "auto_include_in_core": True,
        }
    }
    with pytest.raises(ConfigContractError) as auto_exc:
        load_historical_seeds(bad_auto_cfg, repo_root=tmp_path, expected_count=1)
    assert auto_exc.value.exit_code == ExitCode.CONTRACT_ERROR


# ---------------------------------------------------------------------------
# Slice 4: Disease Scope Guard & S1 Human Identity Normalization (T01, T02, Boundaries)
# ---------------------------------------------------------------------------


def _build_reference_snapshot() -> IdentityReferenceSnapshot:
    hgnc_entries = (
        HgncEntry(
            hgnc_id="HGNC:6190",
            approved_symbol="JAK1",
            previous_symbols=("JAK1A",),
            alias_symbols=("JTK3",),
            ensembl_gene_id="ENSG00000162434",
            ncbi_gene_id="3716",
            uniprot_ids=("P23458",),
            locus_group="protein-coding gene",
        ),
        HgncEntry(
            hgnc_id="HGNC:4948",
            approved_symbol="HLA-DRB1",
            previous_symbols=("DRB1",),
            alias_symbols=("SS1",),
            ensembl_gene_id="ENSG00000196126",
            ncbi_gene_id="3123",
            uniprot_ids=("P01911",),
            locus_group="protein-coding gene",
        ),
        # Two distinct human genes sharing the same ambiguous alias "AIF" (T02)
        HgncEntry(
            hgnc_id="HGNC:8768",
            approved_symbol="AIFM1",
            previous_symbols=("PDCD8",),
            alias_symbols=("AIF",),
            ensembl_gene_id="ENSG00000156709",
            ncbi_gene_id="9131",
            uniprot_ids=("O95831",),
            locus_group="protein-coding gene",
        ),
        HgncEntry(
            hgnc_id="HGNC:352",
            approved_symbol="AIF1",
            previous_symbols=(),
            alias_symbols=("AIF", "IBA1"),
            ensembl_gene_id="ENSG00000204472",
            ncbi_gene_id="199",
            uniprot_ids=("P55008",),
            locus_group="protein-coding gene",
        ),
        # Non-coding RNA (lncRNA) -> NON_PROTEIN_ENTITY
        HgncEntry(
            hgnc_id="HGNC:14510",
            approved_symbol="HOTAIR",
            ensembl_gene_id="ENSG00000228630",
            ncbi_gene_id="100124700",
            uniprot_ids=(),
            locus_group="non-coding RNA",
        ),
        # Short human protein (not excluded by length, Spec §5.3.6)
        HgncEntry(
            hgnc_id="HGNC:10490",
            approved_symbol="S100A12",
            ensembl_gene_id="ENSG00000163221",
            ncbi_gene_id="6283",
            uniprot_ids=("P80511",),
            locus_group="protein-coding gene",
        ),
        # Gene with only an unreviewed TrEMBL UniProt entry
        HgncEntry(
            hgnc_id="HGNC:99999",
            approved_symbol="UNREV1",
            ensembl_gene_id="ENSG00000999991",
            ncbi_gene_id="999991",
            uniprot_ids=("A0A000UNR1",),
            locus_group="protein-coding gene",
        ),
    )
    uniprot_entries = (
        UniProtEntry(
            canonical_accession="P23458",
            secondary_accessions=("Q96PZ1",),
            taxon_id=9606,
            reviewed=True,
            gene_symbol="JAK1",
            hgnc_id="HGNC:6190",
            ensembl_gene_ids=("ENSG00000162434",),
            ncbi_gene_ids=("3716",),
            protein_name="Tyrosine-protein kinase JAK1",
            sequence_length=1154,
        ),
        UniProtEntry(
            canonical_accession="P01911",
            taxon_id=9606,
            reviewed=True,
            gene_symbol="HLA-DRB1",
            hgnc_id="HGNC:4948",
            ensembl_gene_ids=("ENSG00000196126",),
            ncbi_gene_ids=("3123",),
            protein_name="HLA class II histocompatibility antigen, DRB1 beta chain",
            sequence_length=266,
        ),
        UniProtEntry(
            canonical_accession="O95831",
            taxon_id=9606,
            reviewed=True,
            gene_symbol="AIFM1",
            hgnc_id="HGNC:8768",
            ensembl_gene_ids=("ENSG00000156709",),
            ncbi_gene_ids=("9131",),
        ),
        UniProtEntry(
            canonical_accession="P55008",
            taxon_id=9606,
            reviewed=True,
            gene_symbol="AIF1",
            hgnc_id="HGNC:352",
            ensembl_gene_ids=("ENSG00000204472",),
            ncbi_gene_ids=("199",),
        ),
        UniProtEntry(
            canonical_accession="P80511",
            taxon_id=9606,
            reviewed=True,
            gene_symbol="S100A12",
            hgnc_id="HGNC:10490",
            ensembl_gene_ids=("ENSG00000163221",),
            ncbi_gene_ids=("6283",),
            sequence_length=92,
        ),
        # Unreviewed human TrEMBL entry -> PENDING_REVIEW
        UniProtEntry(
            canonical_accession="A0A000UNR1",
            taxon_id=9606,
            reviewed=False,
            gene_symbol="UNREV1",
            hgnc_id="HGNC:99999",
        ),
        # Mouse ortholog (taxon 10090) -> NON_HUMAN
        UniProtEntry(
            canonical_accession="P52332",
            taxon_id=10090,
            reviewed=True,
            gene_symbol="Jak1",
        ),
        # Obsolete UniProt accession without deterministic successor -> UNRESOLVED_ID + PENDING_REVIEW
        UniProtEntry(
            canonical_accession="Q9OBS0",
            taxon_id=9606,
            reviewed=True,
            entry_status="OBSOLETE",
            merged_into=None,
        ),
    )
    return IdentityReferenceSnapshot.from_entries(
        hgnc_entries=hgnc_entries,
        uniprot_entries=uniprot_entries,
    )


def test_t01_merges_approved_previous_and_secondary_uniprot_into_single_target_and_writes_four_tables(
    tmp_path: Path,
) -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    selection_cfg = load_selection_config(REPO_ROOT / "configs" / "selection_config.yaml")
    snapshot = _build_reference_snapshot()

    records = (
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:MONDO_0008383:JAK1",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            direct_vs_propagated="DIRECT",
            mapping_method="approved_symbol_query",
        ),
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:GCST001:JAK1A",
            raw_identifier="JAK1A",
            raw_symbol="JAK1A",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            gwas_p_value=1.2e-11,
            mapping_method="reported_gene",
        ),
        RawCandidateRecord(
            source_id="historical_targets_64",
            source_record_id="targets_64:line_26",
            raw_identifier="Q96PZ1",
            raw_identifier_type="uniprot",
            raw_uniprot_id="Q96PZ1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            historical_seed=True,
            auto_include_in_core=False,
            mapping_method="historical_seed_uniprot",
        ),
    )

    result = normalize_candidates(
        records,
        snapshot=snapshot,
        disease_scope=disease_scope,
        selection_config=selection_cfg,
    )

    assert result.recommended_exit_code == ExitCode.OK
    assert len(result.candidates) == 1
    assert len(result.identity_map) == 3
    assert len(result.identity_issues) == 0

    cand = result.candidates[0]
    assert cand["target_id"] == "UP:P23458"
    assert cand["uniprot_id"] == "P23458"
    assert cand["hgnc_id"] == "HGNC:6190"
    assert cand["gene_symbol"] == "JAK1"
    assert cand["ensembl_gene_id"] == "ENSG00000162434"
    assert cand["ncbi_gene_id"] == "3716"
    assert cand["taxon_id"] == 9606
    assert cand["source_ids"] == ["gwas_catalog", "historical_targets_64", "open_targets"]
    assert cand["historical_seed"] is True
    assert cand["auto_include_in_core"] is False

    # Mapping methods recorded across all 3 trajectories
    methods_by_raw = {row["raw_identifier"]: row["identity_mapping_method"] for row in result.identity_map}
    assert methods_by_raw == {
        "JAK1": "hgnc_approved_symbol",
        "JAK1A": "hgnc_previous_symbol",
        "Q96PZ1": "uniprot_secondary_to_canonical",
    }

    # Stratified counts separate raw records / unique inputs from unique human targets
    assert result.summary.raw_source_records == 3
    assert result.summary.unique_input_identifiers == 3
    assert result.summary.mapped_source_records == 3
    assert result.summary.mapped_input_identifiers == 3
    assert result.summary.unique_human_targets == 1
    assert result.summary.issue_records_total == 0

    # Four-table UTF-8 / LF serialization
    out_dir = tmp_path / "s1_normalized"
    paths = write_s1_outputs(result, out_dir)
    assert set(paths.keys()) == {
        "candidate_sources.jsonl",
        "identity_map.tsv",
        "candidates.tsv",
        "identity_issues.tsv",
        "s1_summary.json",
    }
    summary_json = json.loads(paths["s1_summary.json"].read_text(encoding="utf-8"))
    assert summary_json["raw_source_records"] == 3
    assert summary_json["unique_input_identifiers"] == 3
    assert summary_json["mapped_input_identifiers"] == 3
    assert summary_json["unique_human_targets"] == 1
    for file_path in paths.values():
        raw_bytes = file_path.read_bytes()
        assert b"\r\n" not in raw_bytes

    with paths["candidates.tsv"].open("r", encoding="utf-8", newline="") as fh:
        cand_rows = list(csv.DictReader(fh, delimiter="\t"))
    assert len(cand_rows) == 1
    assert cand_rows[0]["target_id"] == "UP:P23458"
    assert json.loads(cand_rows[0]["source_ids"]) == [
        "gwas_catalog",
        "historical_targets_64",
        "open_targets",
    ]
    assert cand_rows[0]["historical_seed"] == "true"
    assert cand_rows[0]["auto_include_in_core"] == "false"

    with paths["identity_map.tsv"].open("r", encoding="utf-8", newline="") as fh:
        map_rows = list(csv.DictReader(fh, delimiter="\t"))
    assert len(map_rows) == 3

    jsonl_lines = [
        json.loads(line)
        for line in paths["candidate_sources.jsonl"].read_text(encoding="utf-8").splitlines()
    ]
    assert len(jsonl_lines) == 3
    gwas_line = next(item for item in jsonl_lines if item["source_id"] == "gwas_catalog")
    assert gwas_line["mapping_method"] == "reported_gene"
    assert gwas_line["gwas_p_value"] == pytest.approx(1.2e-11)


def test_t02_ambiguous_alias_mapping_flags_pending_review_and_never_picks_first() -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    records = (
        RawCandidateRecord(
            source_id="europe_pmc",
            source_record_id="epmc:PMID123456:AIF",
            raw_identifier="AIF",
            raw_symbol="AIF",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
    )

    result = normalize_candidates(records, snapshot=snapshot, disease_scope=disease_scope)

    assert len(result.candidates) == 0
    assert len(result.identity_issues) == 1
    issue = result.identity_issues[0]
    assert issue["stage_status"] == StageStatus.PENDING_REVIEW.value
    assert issue["reason_code"] == ReasonCode.AMBIGUOUS_MAPPING.value
    assert sorted(issue["candidate_matches"]) == ["HGNC:352(AIF1)", "HGNC:8768(AIFM1)"]
    assert result.recommended_exit_code == ExitCode.REVIEW_OR_SCOPE_PENDING


def test_identity_boundaries_non_human_non_protein_unreviewed_obsolete_ensembl_and_isoform_allele() -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    records = (
        # 1. Mouse UniProt (taxon 10090) -> NON_HUMAN
        RawCandidateRecord(
            source_id="europe_pmc",
            source_record_id="epmc:mouse_jak1",
            raw_identifier="P52332",
            raw_uniprot_id="P52332",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 2. lncRNA in HGNC -> NON_PROTEIN_ENTITY
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:hotair",
            raw_identifier="ENSG00000228630",
            raw_ensembl_id="ENSG00000228630",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 3. Protein complex name -> NON_PROTEIN_ENTITY
        RawCandidateRecord(
            source_id="europe_pmc",
            source_record_id="epmc:nfkb_complex",
            raw_identifier="NF-kB complex",
            raw_symbol="NF-kB complex",
            entity_type_hint="protein_complex",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 4. Unreviewed TrEMBL UniProt -> PENDING_REVIEW
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:unrev1",
            raw_identifier="A0A000UNR1",
            raw_uniprot_id="A0A000UNR1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 5. Obsolete UniProt without deterministic successor -> UNRESOLVED_ID + PENDING_REVIEW
        RawCandidateRecord(
            source_id="disgenet",
            source_record_id="dgn:obs0",
            raw_identifier="Q9OBS0",
            raw_uniprot_id="Q9OBS0",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 6. Unknown explicit Ensembl ID must NOT fuzzy-fallback to raw_symbol="JAK1" (Spec §5.3.2)
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:unknown_ensg",
            raw_identifier="ENSG00009999999",
            raw_ensembl_id="ENSG00009999999",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 7. Valid Ensembl ID (with version suffix) -> resolves cleanly via frozen table
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:ensg_s100a12",
            raw_identifier="ENSG00000163221.5",
            raw_ensembl_id="ENSG00000163221.5",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 8. Isoform P01911-2 preserved on canonical UP:P01911
        RawCandidateRecord(
            source_id="europe_pmc",
            source_record_id="epmc:drb1_isoform",
            raw_identifier="P01911-2",
            raw_uniprot_id="P01911-2",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # 9. HLA allele HLA-DRB1*04:01 preserved on same canonical UP:P01911
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:drb1_allele",
            raw_identifier="HLA-DRB1*04:01",
            raw_symbol="HLA-DRB1*04:01",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            gwas_p_value=1e-50,
            mapping_method="reported_gene",
        ),
    )

    result = normalize_candidates(records, snapshot=snapshot, disease_scope=disease_scope)

    # Conservation invariant: zero silent drops
    assert result.summary.raw_source_records == 9
    assert (
        result.summary.mapped_source_records + result.summary.issue_records_total
        == result.summary.raw_source_records
    )

    issues_by_rec = {row["source_record_id"]: row for row in result.identity_issues}
    assert issues_by_rec["epmc:mouse_jak1"]["stage_status"] == StageStatus.FAIL.value
    assert issues_by_rec["epmc:mouse_jak1"]["reason_code"] == ReasonCode.NON_HUMAN.value

    assert issues_by_rec["ot:hotair"]["stage_status"] == StageStatus.FAIL.value
    assert issues_by_rec["ot:hotair"]["reason_code"] == ReasonCode.NON_PROTEIN_ENTITY.value

    assert issues_by_rec["epmc:nfkb_complex"]["stage_status"] == StageStatus.FAIL.value
    assert issues_by_rec["epmc:nfkb_complex"]["reason_code"] == ReasonCode.NON_PROTEIN_ENTITY.value

    assert issues_by_rec["ot:unrev1"]["stage_status"] == StageStatus.PENDING_REVIEW.value
    assert issues_by_rec["ot:unrev1"]["issue_subtype"] == "UNREVIEWED_UNIPROT"

    assert issues_by_rec["dgn:obs0"]["stage_status"] == StageStatus.PENDING_REVIEW.value
    assert issues_by_rec["dgn:obs0"]["reason_code"] == ReasonCode.UNRESOLVED_ID.value

    assert issues_by_rec["ot:unknown_ensg"]["stage_status"] == StageStatus.PENDING_REVIEW.value
    assert issues_by_rec["ot:unknown_ensg"]["reason_code"] == ReasonCode.UNRESOLVED_ID.value

    # Short protein S100A12 and canonical HLA-DRB1 with preserved isoform + allele pass
    cands_by_id = {row["target_id"]: row for row in result.candidates}
    assert set(cands_by_id.keys()) == {"UP:P01911", "UP:P80511"}
    drb1 = cands_by_id["UP:P01911"]
    assert drb1["isoform_ids"] == ["P01911-2"]
    assert drb1["allele_ids"] == ["HLA-DRB1*04:01"]
    assert result.recommended_exit_code == ExitCode.REVIEW_OR_SCOPE_PENDING


def test_disease_scope_guard_rejects_out_of_scope_phenotypes_and_tags_open_targets_propagated() -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    out_of_scope_records = (
        # Rheumatoid factor titer
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:rf_titer",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="EFO_0004995",
            disease_name="rheumatoid factor measurement",
            gwas_p_value=1e-12,
            mapping_method="nearest_gene",
        ),
        # RA complication (RA-ILD)
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:ra_ild",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis-associated interstitial lung disease",
        ),
        # Mixed phenotype ("rheumatoid arthritis or systemic lupus erythematosus")
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:mixed_ra_sle",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="EFO_9999999",
            disease_name="rheumatoid arthritis or systemic lupus erythematosus",
            gwas_p_value=1e-10,
        ),
        # Drug response masquerading as GWAS risk discovery
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:mtx_resp",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="response to methotrexate in rheumatoid arthritis",
            discovery_channel="GWAS_RISK",
            gwas_p_value=1e-9,
        ),
        # Unapproved ontology descendant while include_all_descendants=false
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:descendant",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0011429",
            disease_name="juvenile idiopathic arthritis",
        ),
        # GWAS P > 5e-8
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:weak_p",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            gwas_p_value=1e-4,
            mapping_method="nearest_gene",
        ),
    )

    for rec in out_of_scope_records:
        decision = evaluate_disease_scope(rec, disease_scope)
        assert decision.in_scope is False
        assert decision.reason_code == ReasonCode.OUT_OF_RA_SCOPE

    # Treatment response explicitly routed to CLINICAL_MECHANISM channel is distinguished from GWAS risk
    clin_resp = RawCandidateRecord(
        source_id="europe_pmc",
        source_record_id="epmc:mtx_clin",
        raw_identifier="JAK1",
        raw_symbol="JAK1",
        disease_id="MONDO_0008383",
        disease_name="response to methotrexate in rheumatoid arthritis",
        discovery_channel="CLINICAL_MECHANISM",
    )
    clin_decision = evaluate_disease_scope(clin_resp, disease_scope)
    assert clin_decision.in_scope is True
    assert clin_decision.matched_scope_type == "CLINICAL_MECHANISM_ONLY"

    # Open Targets propagated association is tagged propagated=True and never conflated with direct
    ot_propagated = RawCandidateRecord(
        source_id="open_targets",
        source_record_id="ot:propagated_jak1",
        raw_identifier="ENSG00000162434",
        raw_ensembl_id="ENSG00000162434",
        disease_id="MONDO_0008383",
        disease_name="rheumatoid arthritis",
        direct_vs_propagated="PROPAGATED",
        propagated=True,
    )
    prop_decision = evaluate_disease_scope(ot_propagated, disease_scope)
    assert prop_decision.in_scope is True
    assert prop_decision.propagated is True
    assert prop_decision.direct_vs_propagated == "PROPAGATED"
    assert prop_decision.requires_direct_evidence_trace is True

    result = normalize_candidates(
        (*out_of_scope_records, ot_propagated),
        snapshot=snapshot,
        disease_scope=disease_scope,
    )
    assert result.summary.out_of_scope_records == len(out_of_scope_records)
    assert result.summary.in_scope_records == 1
    assert len(result.candidates) == 1
    cand = result.candidates[0]
    assert cand["target_id"] == "UP:P23458"
    assert cand["has_propagated_association"] is True
    assert cand["has_direct_association"] is False
    assert cand["propagated_only"] is True

    # Verify candidate_sources preserves propagated=True and OUT_OF_RA_SCOPE rows without silent drop
    sources_by_id = {row["source_record_id"]: row for row in result.candidate_sources}
    assert sources_by_id["ot:propagated_jak1"]["propagated"] is True
    assert sources_by_id["ot:propagated_jak1"]["direct_vs_propagated"] == "PROPAGATED"
    assert sources_by_id["gwas:rf_titer"]["disease_scope_status"] == "OUT_OF_RA_SCOPE"
    assert sources_by_id["gwas:rf_titer"]["reason_code"] == ReasonCode.OUT_OF_RA_SCOPE.value



def test_normalize_candidates_reports_missing_required_source_as_technical_block() -> None:
    snapshot = _build_reference_snapshot()
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    result = normalize_candidates(
        (),
        snapshot=snapshot,
        disease_scope=disease_scope,
        source_manifest={
            "run_completeness_status": "SOURCE_INCOMPLETE",
            "missing_or_failed_required_sources": ["open_targets"],
            "failed_enabled_optional_sources": [],
            "sources": [],
        },
    )
    assert result.recommended_exit_code == ExitCode.TECHNICAL_BLOCKED


def test_normalize_candidates_reports_failed_optional_source_without_source_row() -> None:
    snapshot = _build_reference_snapshot()
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    result = normalize_candidates(
        (),
        snapshot=snapshot,
        disease_scope=disease_scope,
        source_manifest={
            "run_completeness_status": "SOURCE_COMPLETE",
            "missing_or_failed_required_sources": [],
            "failed_enabled_optional_sources": ["europe_pmc"],
            "sources": [],
        },
    )
    assert result.recommended_exit_code == ExitCode.TECHNICAL_BLOCKED



def _drug_response_scope(*allowed_ids: str) -> dict[str, Any]:
    scope = to_plain_data(load_disease_scope(DISEASE_SCOPE_PATH))
    rule = next(
        item for item in scope["excluded_phenotypes"]
        if item["category"] == "DRUG_RESPONSE_OR_PHARMACOGENOMICS"
    )
    rule["allowed_ra_context_disease_ids"] = list(allowed_ids)
    return scope


def _drug_response_record(
    *, disease_id: str, disease_name: str,
    source_id: str = "europe_pmc", channel: str = "CLINICAL_MECHANISM",
) -> RawCandidateRecord:
    return RawCandidateRecord(
        source_id=source_id,
        source_record_id="drug-response:test",
        raw_identifier="JAK1",
        raw_symbol="JAK1",
        disease_id=disease_id,
        disease_name=disease_name,
        discovery_channel=channel,
    )


def test_drug_response_default_empty_allowlist_rejects_name_only_confirmation() -> None:
    scope = to_plain_data(load_disease_scope(DISEASE_SCOPE_PATH))
    rule = next(
        item for item in scope["excluded_phenotypes"]
        if item["category"] == "DRUG_RESPONSE_OR_PHARMACOGENOMICS"
    )
    assert rule["allowed_ra_context_disease_ids"] == []
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="EFO_0001234",
            disease_name="response to methotrexate in rheumatoid arthritis",
        ),
        scope,
    )
    assert decision.in_scope is False
    assert decision.disease_context_match is None


def test_drug_response_rejects_non_allowlisted_id_even_when_name_matches_ra() -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="EFO_0009999",
            disease_name="response to methotrexate in rheumatoid arthritis",
        ),
        _drug_response_scope("EFO_0001234"),
    )
    assert decision.in_scope is False
    assert decision.disease_context_match is None


@pytest.mark.parametrize(
    "disease_name",
    [
        "without rheumatoid arthritis response to methotrexate",
        "juvenile rheumatoid arthritis response to methotrexate",
        "non-RA response to methotrexate",
        "rheumatoid arthritis or systemic lupus erythematosus response to methotrexate",
        "response to methotrexate without rheumatoid arthritis",
    ],
)
def test_drug_response_rejects_negated_juvenile_or_mixed_ra_context(disease_name: str) -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(disease_id="EFO_0001234", disease_name=disease_name),
        _drug_response_scope("EFO_0001234"),
    )
    assert decision.in_scope is False
    assert decision.disease_context_match is None


def test_drug_response_rejects_allowlisted_id_without_whole_phrase_ra_name() -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="EFO_0001234",
            disease_name="response to methotrexate in pseudorheumatoid arthritis cohort",
        ),
        _drug_response_scope("EFO_0001234"),
    )
    assert decision.in_scope is False
    assert decision.disease_context_match is None


def test_drug_response_allowlisted_id_and_valid_ra_name_is_name_confirmed() -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="EFO_0001234",
            disease_name="response to methotrexate in rheumatoid arthritis",
        ),
        _drug_response_scope("EFO_0001234"),
    )
    assert decision.in_scope is True
    assert decision.matched_scope_type == "CLINICAL_MECHANISM_ONLY"
    assert decision.disease_context_match == "NAME_CONFIRMED"


def test_drug_response_exact_primary_mondo_is_mondo_exact() -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="MONDO_0008383",
            disease_name="response to methotrexate in rheumatoid arthritis",
        ),
        _drug_response_scope(),
    )
    assert decision.in_scope is True
    assert decision.disease_context_match == "MONDO_EXACT"


@pytest.mark.parametrize(
    ("source_id", "channel"),
    [
        ("gwas_catalog", "CLINICAL_MECHANISM"),
        ("europe_pmc", "GWAS_RISK_DISCOVERY"),
    ],
)
def test_drug_response_is_never_admitted_to_gwas_risk_discovery(
    source_id: str, channel: str,
) -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="EFO_0001234",
            disease_name="response to methotrexate in rheumatoid arthritis",
            source_id=source_id,
            channel=channel,
        ),
        _drug_response_scope("EFO_0001234"),
    )
    assert decision.in_scope is False
    assert decision.disease_context_match is None


def test_nonclinical_juvenile_exclusion_has_priority_over_allowlisted_drug_response() -> None:
    decision = evaluate_disease_scope(
        _drug_response_record(
            disease_id="EFO_0001234",
            disease_name="juvenile rheumatoid arthritis response to methotrexate",
        ),
        _drug_response_scope("EFO_0001234"),
    )
    assert decision.in_scope is False
    assert decision.excluded_category == "NON_ADULT_OR_JUVENILE_ARTHRITIS"


def test_normalized_candidate_sources_persist_disease_context_match() -> None:
    record = _drug_response_record(
        disease_id="EFO_0001234",
        disease_name="response to methotrexate in rheumatoid arthritis",
    )
    result = normalize_candidates(
        (record,),
        snapshot=_build_reference_snapshot(),
        disease_scope=_drug_response_scope("EFO_0001234"),
    )
    assert result.candidate_sources[0]["disease_context_match"] == "NAME_CONFIRMED"


def test_disease_scope_schema_rejects_non_efo_or_malformed_drug_response_ids(tmp_path: Path) -> None:
    raw = yaml.safe_load(DISEASE_SCOPE_PATH.read_text(encoding="utf-8"))
    drug_rule = next(
        item for item in raw["excluded_phenotypes"]
        if item["category"] == "DRUG_RESPONSE_OR_PHARMACOGENOMICS"
    )
    drug_rule["allowed_ra_context_disease_ids"] = ["MONDO_0008383"]
    bad_path = tmp_path / "bad_drug_response_id.yaml"
    bad_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigContractError):
        load_disease_scope(bad_path)


def test_disease_scope_schema_rejects_unapproved_extra_drug_response_properties(tmp_path: Path) -> None:
    raw = yaml.safe_load(DISEASE_SCOPE_PATH.read_text(encoding="utf-8"))
    drug_rule = next(
        item for item in raw["excluded_phenotypes"]
        if item["category"] == "DRUG_RESPONSE_OR_PHARMACOGENOMICS"
    )
    drug_rule["unexpected_override"] = True
    bad_path = tmp_path / "bad_drug_response_scope.yaml"
    bad_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigContractError):
        load_disease_scope(bad_path)


def test_historical_seeds_bridge_and_tsv_snapshot_loader(tmp_path: Path) -> None:
    selection_cfg = load_selection_config(REPO_ROOT / "configs" / "selection_config.yaml")
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    bundle = load_historical_seeds(selection_cfg, repo_root=REPO_ROOT)

    raw_seed_records = historical_seeds_to_raw_candidates(bundle)
    assert len(raw_seed_records) == 64
    assert all(rec.historical_seed is True for rec in raw_seed_records)
    assert all(rec.auto_include_in_core is False for rec in raw_seed_records)

    # Verify TSV snapshot loader parses HGNC and UniProt TSV files cleanly
    hgnc_tsv = tmp_path / "hgnc_complete_set.tsv"
    hgnc_tsv.write_text(
        "hgnc_id\tsymbol\tprev_symbol\talias_symbol\tensembl_gene_id\tentrez_id\tuniprot_ids\tlocus_group\tstatus\n"
        "HGNC:6190\tJAK1\tJAK1A\tJTK3\tENSG00000162434\t3716\tP23458\tprotein-coding gene\tApproved\n",
        encoding="utf-8",
    )
    uniprot_tsv = tmp_path / "uniprot_human.tsv"
    uniprot_tsv.write_text(
        "accession\tsecondary_accessions\ttaxon_id\treviewed\tentry_status\tmerged_into\tgene_symbol\thgnc_id\tensembl_gene_ids\tncbi_gene_ids\tprotein_name\tsequence_length\n"
        "P23458\tQ96PZ1\t9606\ttrue\tACTIVE\t\tJAK1\tHGNC:6190\tENSG00000162434\t3716\tTyrosine-protein kinase JAK1\t1154\n",
        encoding="utf-8",
    )
    tsv_snapshot = IdentityReferenceSnapshot.from_tsv_files(hgnc_tsv, uniprot_tsv)
    jak1_seed = next(rec for rec in raw_seed_records if rec.raw_uniprot_id == "P23458")
    norm = normalize_candidates((jak1_seed,), snapshot=tsv_snapshot, disease_scope=disease_scope)
    assert len(norm.candidates) == 1
    assert norm.candidates[0]["target_id"] == "UP:P23458"
    assert norm.candidates[0]["historical_seed"] is True
    assert norm.candidates[0]["auto_include_in_core"] is False


def test_edge_cases_ncbi_resolution_cross_id_conflict_exit_precedence_and_populated_schemas(
    tmp_path: Path,
) -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    # 1. Explicit NCBI Gene ID resolves cleanly; UniProt+NCBI conflict flags AMBIGUOUS_MAPPING
    ncbi_ok = RawCandidateRecord(
        source_id="europe_pmc",
        source_record_id="epmc:ncbi_3716",
        raw_identifier="3716",
        raw_identifier_type="ncbi_gene",
        raw_ncbi_gene_id="3716",
        disease_id="MONDO_0008383",
        disease_name="rheumatoid arthritis",
    )
    uniprot_ncbi_conflict = RawCandidateRecord(
        source_id="disgenet",
        source_record_id="dgn:conflict_jak1_drb1",
        raw_identifier="P23458",
        raw_uniprot_id="P23458",
        raw_ncbi_gene_id="3123",  # belongs to HLA-DRB1, not JAK1
        disease_id="MONDO_0008383",
        disease_name="rheumatoid arthritis",
    )

    # Enabled optional source failing marks run SOURCE_INCOMPLETE and yields exit code 3 over 4
    failed_opt = fetch_paginated_source(
        source_id="disgenet",
        required=False,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://api.disgenet.example/v1",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="disease=MONDO_0008383",
        fetch_page=lambda _c: (_ for _ in ()).throw(SourceHttpError("Down", http_status=503)),
        source_retries=0,
        now_utc_fn=lambda: "2026-12-11T08:40:00Z",
    )
    incomplete_manifest = build_source_manifest(
        run_id="run_opt_fail",
        source_entries=[failed_opt.manifest_entry],
        created_at_utc="2026-12-11T08:40:01Z",
    )
    assert incomplete_manifest["run_completeness_status"] == "SOURCE_INCOMPLETE"
    assert incomplete_manifest["failed_enabled_optional_sources"] == ["disgenet"]

    norm = normalize_candidates(
        (ncbi_ok, uniprot_ncbi_conflict),
        snapshot=snapshot,
        disease_scope=disease_scope,
        source_manifest=incomplete_manifest,
    )
    assert len(norm.candidates) == 1
    assert norm.candidates[0]["target_id"] == "UP:P23458"
    assert len(norm.identity_issues) == 1
    assert norm.identity_issues[0]["reason_code"] == ReasonCode.AMBIGUOUS_MAPPING.value
    assert norm.identity_issues[0]["issue_subtype"] == "UNIPROT_NCBI_GENE_CONFLICT"
    assert norm.recommended_exit_code == ExitCode.TECHNICAL_BLOCKED

    # 2. Illegal auto_include_in_core=True on RawCandidateRecord raises ContractError (exit code 2)
    illegal_rec = RawCandidateRecord(
        source_id="historical_targets_64",
        source_record_id="bad_seed",
        raw_identifier="P23458",
        raw_uniprot_id="P23458",
        historical_seed=True,
        auto_include_in_core=True,
    )
    with pytest.raises(ContractError) as auto_exc:
        normalize_candidates((illegal_rec,), snapshot=snapshot, disease_scope=disease_scope)
    assert auto_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # 3. write_s1_outputs blocks writing inside git repo
    with pytest.raises(ReadOnlyBoundaryError) as ro_exc:
        write_s1_outputs(norm, REPO_ROOT / "forbidden_s1_out")
    assert ro_exc.value.exit_code == ExitCode.CONTRACT_ERROR

    # 4. Populated allowed_subtypes passes disease_scope schema and admits whitelisted subtype
    raw_ds = yaml.safe_load(DISEASE_SCOPE_PATH.read_text(encoding="utf-8"))
    raw_ds["allowed_subtypes"] = [
        {
            "subtype_id": "MONDO_0018082",
            "label": "seropositive rheumatoid arthritis",
            "ontology": "MONDO",
            "exact_synonyms": ["seropositive rheumatoid arthritis"],
            "source_mappings": {"open_targets": ["MONDO_0018082"]},
            "approved_by": "PI_human",
            "approved_at_utc": "2026-12-11T09:00:00Z",
            "notes": "Explicit pre-acquisition PI approval",
        }
    ]
    ds_sub_path = tmp_path / "disease_scope_subtype.yaml"
    ds_sub_path.write_text(yaml.safe_dump(raw_ds, sort_keys=False), encoding="utf-8")
    loaded_ds_sub = load_disease_scope(ds_sub_path)
    sub_rec = RawCandidateRecord(
        source_id="open_targets",
        source_record_id="ot:seropos",
        raw_identifier="JAK1",
        raw_symbol="JAK1",
        disease_id="MONDO_0018082",
        disease_name="seropositive rheumatoid arthritis",
    )
    sub_dec = evaluate_disease_scope(sub_rec, loaded_ds_sub)
    assert sub_dec.in_scope is True
    assert sub_dec.matched_scope_type == "ALLOWED_SUBTYPE"

    # 5. Manual literature mapping schema requires PMID or DOI
    raw_ps = yaml.safe_load(PATHWAY_SCOPE_PATH.read_text(encoding="utf-8"))
    raw_ps["axes"][5]["manual_literature_mappings"] = [
        {
            "target_id": "UP:Q9UM07",
            "axis_id": "A06",
            "relation": "DIRECT_PARTICIPANT",
            "pmid": "12345678",
            "doi": None,
            "excerpt_locator": "Results p.4 para 2",
            "reviewer": "PI_human",
            "reviewed_at_utc": "2026-12-11T09:00:00Z",
            "review_status": "APPROVED",
        }
    ]
    ps_ok_path = tmp_path / "pathway_scope_manual_ok.yaml"
    ps_ok_path.write_text(yaml.safe_dump(raw_ps, sort_keys=False), encoding="utf-8")
    assert load_pathway_scope(ps_ok_path)["axes"][5]["manual_literature_mappings"][0]["target_id"] == "UP:Q9UM07"

    raw_ps_bad = copy.deepcopy(raw_ps)
    raw_ps_bad["axes"][5]["manual_literature_mappings"][0]["pmid"] = None
    ps_bad_path = tmp_path / "pathway_scope_manual_bad.yaml"
    ps_bad_path.write_text(yaml.safe_dump(raw_ps_bad, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigContractError) as ps_exc:
        load_pathway_scope(ps_bad_path)
    assert ps_exc.value.exit_code == ExitCode.CONTRACT_ERROR






# ---------------------------------------------------------------------------
# Slice 5: Regression tests for dual-axis /code-review findings
# ---------------------------------------------------------------------------


def test_review_missing_required_source_marks_run_source_incomplete() -> None:
    selection_cfg = load_selection_config(REPO_ROOT / "configs" / "selection_config.yaml")
    bundle = load_historical_seeds(selection_cfg, repo_root=REPO_ROOT)

    manifest = build_source_manifest(
        run_id="run_missing_required",
        source_entries=[bundle.manifest_entry],
        created_at_utc="2026-12-11T09:10:00Z",
        expected_required_source_ids=S1_REQUIRED_SOURCE_IDS,
    )
    assert manifest["run_completeness_status"] == "SOURCE_INCOMPLETE"
    assert "historical_targets_64" not in manifest["missing_or_failed_required_sources"]
    assert {"open_targets", "gwas_catalog", "europe_pmc", "hgnc", "uniprot"}.issubset(
        set(manifest["missing_or_failed_required_sources"])
    )
    # Persisted manifest re-validates without needing the expected list again
    validate_source_manifest(manifest)

    # Tampering: claiming SOURCE_COMPLETE while required sources are absent is rejected
    tampered = copy.deepcopy(manifest)
    tampered["run_completeness_status"] = "SOURCE_COMPLETE"
    tampered["missing_or_failed_required_sources"] = []
    with pytest.raises(ContractError):
        validate_source_manifest(tampered, expected_required_source_ids=S1_REQUIRED_SOURCE_IDS)


def test_review_pagination_zero_row_failure_is_failed_and_last_page_short_resets() -> None:
    # 0-row first page with reported_total>0 -> FAILED (not PARTIAL)
    empty_trunc = fetch_paginated_source(
        source_id="open_targets",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_GRAPHQL,
        base_url_or_local_path="https://api.platform.opentargets.org/graphql",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="query {}",
        fetch_page=lambda _c: SourcePage(records=(), next_cursor=None, reported_total=5),
        now_utc_fn=lambda: "2026-12-11T09:11:00Z",
    )
    assert empty_trunc.manifest_entry["status"] == SourceStatus.FAILED.value
    assert empty_trunc.manifest_entry["failure_code"] == ReasonCode.PAGINATION_INCOMPLETE.value

    # Short middle page followed by a full final page -> last_page_short reflects final page only
    pages = {
        None: SourcePage(records=({"id": "a"},), next_cursor="p2", page_size=2),
        "p2": SourcePage(records=({"id": "b"}, {"id": "c"}), next_cursor=None, page_size=2),
    }
    res = fetch_paginated_source(
        source_id="gwas_catalog",
        required=True,
        enabled=True,
        access_mode=AccessMode.HTTP_REST,
        base_url_or_local_path="https://www.ebi.ac.uk/gwas/rest/v2/associations",
        requested_scope={"disease_id": "MONDO_0008383"},
        query_text_or_request_body="q",
        fetch_page=lambda c: pages[c],
        now_utc_fn=lambda: "2026-12-11T09:11:30Z",
    )
    assert res.manifest_entry["status"] == SourceStatus.SUCCESS_COMPLETE.value
    assert res.manifest_entry["completion_proof"]["last_page_short"] is False


def test_review_identity_reason_precedes_disease_scope_and_scope_guards() -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    records = (
        # Non-human AND out-of-scope -> primary reason NON_HUMAN (identity before disease, §12.1)
        RawCandidateRecord(
            source_id="europe_pmc",
            source_record_id="epmc:mouse_rf",
            raw_identifier="P52332",
            raw_uniprot_id="P52332",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid factor measurement",
        ),
        # GWAS record missing p-value must not bypass P <= 5e-8 filter
        RawCandidateRecord(
            source_id="gwas_catalog",
            source_record_id="gwas:no_p",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
        ),
        # Clinical-channel treatment response for a NON-RA disease is rejected
        RawCandidateRecord(
            source_id="europe_pmc",
            source_record_id="epmc:psoriasis_resp",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="EFO_0000676",
            disease_name="response to methotrexate in psoriasis",
            discovery_channel="CLINICAL_MECHANISM",
        ),
        # Open Targets non-positive association score rejected
        RawCandidateRecord(
            source_id="open_targets",
            source_record_id="ot:zero_score",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            association_score=0.0,
        ),
        # Optional database drug-target expansion rejected
        RawCandidateRecord(
            source_id="drugbank",
            source_record_id="db:mtx_targets",
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id="MONDO_0008383",
            disease_name="rheumatoid arthritis",
            relation_type="DRUG_TARGET_ONLY",
        ),
    )
    result = normalize_candidates(records, snapshot=snapshot, disease_scope=disease_scope)
    issues = {row["source_record_id"]: row for row in result.identity_issues}

    assert issues["epmc:mouse_rf"]["reason_code"] == ReasonCode.NON_HUMAN.value
    assert "secondary_reason=OUT_OF_RA_SCOPE" in issues["epmc:mouse_rf"]["evidence_note"]
    assert issues["epmc:mouse_rf"]["resolved_taxon_id"] == 10090
    assert issues["gwas:no_p"]["issue_subtype"] == "MISSING_GWAS_P_VALUE"
    assert issues["epmc:psoriasis_resp"]["reason_code"] == ReasonCode.OUT_OF_RA_SCOPE.value
    assert issues["ot:zero_score"]["issue_subtype"] == "NON_POSITIVE_OT_SCORE"
    assert issues["db:mtx_targets"]["issue_subtype"] == "DRUG_TARGET_EXPANSION_FORBIDDEN"
    assert result.candidates == ()


def test_review_optional_database_requires_explicit_ra_relation_and_clinical_channel_cannot_bypass() -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    def optional_db(record_id: str, relation_type: str | None, **kwargs) -> RawCandidateRecord:
        return RawCandidateRecord(
            source_id=kwargs.pop("source_id", "drugbank"),
            source_record_id=record_id,
            raw_identifier="JAK1",
            raw_symbol="JAK1",
            disease_id=kwargs.pop("disease_id", "MONDO_0008383"),
            disease_name=kwargs.pop("disease_name", "rheumatoid arthritis"),
            relation_type=relation_type,
            **kwargs,
        )

    # Optional DB: missing / blank / whitespace relation types are all rejected, never auto-admitted.
    missing = optional_db("db:missing_relation", None)
    blank = optional_db("db:blank_relation", "")
    whitespace = optional_db("db:whitespace_relation", "   ")
    for rec in (missing, blank, whitespace):
        decision = evaluate_disease_scope(rec, disease_scope)
        assert decision.in_scope is False
        assert decision.excluded_category == "MISSING_RA_RELATION_TYPE"

    # Optional DB: a valid explicit RA relation is still admitted.
    valid = optional_db("db:valid_relation", "ASSOCIATED_WITH")
    assert evaluate_disease_scope(valid, disease_scope).in_scope is True

    # Optional DB: forbidden drug-target expansion (by relation or by explicit flag) is still rejected.
    forbidden_relation = optional_db("db:forbidden_relation", "DRUG_TARGET_ONLY")
    assert (
        evaluate_disease_scope(forbidden_relation, disease_scope).excluded_category
        == "DRUG_TARGET_EXPANSION_FORBIDDEN"
    )
    forbidden_flag = optional_db(
        "db:forbidden_flag", "ASSOCIATED_WITH", is_drug_target_expansion_only=True
    )
    assert (
        evaluate_disease_scope(forbidden_flag, disease_scope).excluded_category
        == "DRUG_TARGET_EXPANSION_FORBIDDEN"
    )

    # A non-optional source without a relation_type is NOT forced into MISSING_RA_RELATION_TYPE.
    non_optional = RawCandidateRecord(
        source_id="open_targets",
        source_record_id="ot:no_relation",
        raw_identifier="JAK1",
        raw_symbol="JAK1",
        disease_id="MONDO_0008383",
        disease_name="rheumatoid arthritis",
    )
    assert evaluate_disease_scope(non_optional, disease_scope).in_scope is True

    # The CLINICAL_MECHANISM early return must NOT bypass the optional-DB relation guard.
    clinical_missing = optional_db(
        "db:clinical_missing",
        None,
        disease_name="response to methotrexate in rheumatoid arthritis",
        discovery_channel="CLINICAL_MECHANISM",
    )
    clinical_decision = evaluate_disease_scope(clinical_missing, disease_scope)
    assert clinical_decision.in_scope is False
    assert clinical_decision.excluded_category == "MISSING_RA_RELATION_TYPE"

    # A clinical/mechanism record WITH a valid relation still routes to the clinical channel.
    clinical_valid = optional_db(
        "db:clinical_valid",
        "ASSOCIATED_WITH",
        disease_name="response to methotrexate in rheumatoid arthritis",
        discovery_channel="CLINICAL_MECHANISM",
    )
    clinical_valid_decision = evaluate_disease_scope(clinical_valid, disease_scope)
    assert clinical_valid_decision.in_scope is True
    assert clinical_valid_decision.matched_scope_type == "CLINICAL_MECHANISM_ONLY"

    # Rejected optional-DB records must remain in the exclusion trajectory (not silently dropped).
    result = normalize_candidates(
        (missing, blank, whitespace, clinical_missing, valid, non_optional),
        snapshot=snapshot,
        disease_scope=disease_scope,
    )
    issues = {row["source_record_id"]: row for row in result.identity_issues}
    for record_id in (
        "db:missing_relation",
        "db:blank_relation",
        "db:whitespace_relation",
        "db:clinical_missing",
    ):
        assert issues[record_id]["issue_subtype"] == "MISSING_RA_RELATION_TYPE"
        assert issues[record_id]["reason_code"] == ReasonCode.OUT_OF_RA_SCOPE.value
    assert "db:valid_relation" not in issues
    assert "ot:no_relation" not in issues


def test_review_conflicting_co_supplied_explicit_gene_ids_never_pick_first() -> None:
    disease_scope = load_disease_scope(DISEASE_SCOPE_PATH)
    snapshot = _build_reference_snapshot()

    conflict = RawCandidateRecord(
        source_id="open_targets",
        source_record_id="ot:ens_ncbi_conflict",
        raw_identifier="ENSG00000162434",
        raw_ensembl_id="ENSG00000162434",  # JAK1
        raw_ncbi_gene_id="3123",  # HLA-DRB1
        disease_id="MONDO_0008383",
        disease_name="rheumatoid arthritis",
    )
    agree = RawCandidateRecord(
        source_id="open_targets",
        source_record_id="ot:ens_ncbi_agree",
        raw_identifier="ENSG00000162434",
        raw_ensembl_id="ENSG00000162434",
        raw_ncbi_gene_id="3716",
        disease_id="MONDO_0008383",
        disease_name="rheumatoid arthritis",
    )
    result = normalize_candidates((conflict, agree), snapshot=snapshot, disease_scope=disease_scope)
    assert [c["target_id"] for c in result.candidates] == ["UP:P23458"]
    assert len(result.identity_issues) == 1
    issue = result.identity_issues[0]
    assert issue["source_record_id"] == "ot:ens_ncbi_conflict"
    assert issue["reason_code"] == ReasonCode.AMBIGUOUS_MAPPING.value
    assert issue["issue_subtype"] == "MULTI_EXPLICIT_ID_CONFLICT"
    assert issue["stage_status"] == StageStatus.PENDING_REVIEW.value


def test_review_schemas_allow_pending_codex_mapping_and_known_total_without_proof(
    tmp_path: Path,
) -> None:
    # Pending (unreviewed) Codex candidate mapping may omit reviewer; APPROVED requires reviewer
    raw_ps = yaml.safe_load(PATHWAY_SCOPE_PATH.read_text(encoding="utf-8"))
    mapping = {
        "target_id": "UP:Q9UM07",
        "axis_id": "A06",
        "relation": "DIRECT_PARTICIPANT",
        "pmid": "12345678",
        "doi": None,
        "excerpt_locator": "Results p.4",
        "reviewer": None,
        "reviewed_at_utc": None,
        "review_status": "PENDING_REVIEW",
    }
    raw_ps["axes"][5]["manual_literature_mappings"] = [mapping]
    ok_path = tmp_path / "ps_pending.yaml"
    ok_path.write_text(yaml.safe_dump(raw_ps, sort_keys=False), encoding="utf-8")
    load_pathway_scope(ok_path)

    raw_ps["axes"][5]["manual_literature_mappings"] = [{**mapping, "review_status": "APPROVED"}]
    bad_path = tmp_path / "ps_approved_no_reviewer.yaml"
    bad_path.write_text(yaml.safe_dump(raw_ps, sort_keys=False), encoding="utf-8")
    with pytest.raises(ConfigContractError):
        load_pathway_scope(bad_path)

    # Known reported_total may omit completion_proof; null total on success requires it
    entry: dict[str, Any] = {
        "source_id": "europe_pmc",
        "required": True,
        "enabled": True,
        "access_mode": "HTTP_REST",
        "base_url_or_local_path": "https://www.ebi.ac.uk/europepmc/webservices/rest",
        "release_id": None,
        "retrieved_at_utc": "2026-12-11T09:12:00Z",
        "query_text_or_request_body": "q",
        "query_hash": None,
        "schema_hash": None,
        "requested_scope": {},
        "page_count": 1,
        "reported_total": 1,
        "received_rows": 1,
        "unique_source_records": 1,
        "raw_or_normalized_snapshot_hash": "d" * 64,
        "status": "SUCCESS_COMPLETE",
        "failure_code": None,
        "resume_cursor": None,
    }
    manifest = {
        "schema_version": "1.1",
        "protocol_version": "RA-TS-1.1",
        "run_id": "r",
        "created_at_utc": "2026-12-11T09:12:01Z",
        "run_completeness_status": "SOURCE_COMPLETE",
        "missing_or_failed_required_sources": [],
        "failed_enabled_optional_sources": [],
        "sources": [entry],
    }
    validate_source_manifest(manifest)
    no_total = copy.deepcopy(manifest)
    no_total["sources"][0]["reported_total"] = None
    with pytest.raises(ContractError):
        validate_source_manifest(no_total)
