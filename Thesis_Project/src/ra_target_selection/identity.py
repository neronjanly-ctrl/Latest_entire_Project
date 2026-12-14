"""S1 disease-scope guard, deterministic human protein identity normalization, and S1 output writer (RA-TS-1.1 §5)."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from common.hashing import ContractError, canonical_json_bytes
from ra_target_selection.errors import ExitCode
from ra_target_selection.models import ReasonCode, StageStatus
from ra_target_selection.sources.base import (
    SourceStatus,
    atomic_write_bytes,
    to_plain_data,
)
from ra_target_selection.sources.historical_seeds import (
    UNIPROT_ACCESSION_RE,
    HistoricalSeedsBundle,
)

HUMAN_TAXON_ID = 9606

_ENSEMBL_GENE_RE = re.compile(r"^ENSG\d+(?:\.\d+)?$", re.IGNORECASE)
_HGNC_ID_RE = re.compile(r"^HGNC:\d+$", re.IGNORECASE)
_ISOFORM_RE = re.compile(r"^([A-Z0-9]+)-(\d+)$")
_HLA_ALLELE_RE = re.compile(r"^(HLA-[A-Z0-9]+)\*([0-9A-Za-z:]+)$", re.IGNORECASE)

_OPTIONAL_DB_SOURCE_IDS = frozenset({"disgenet", "drugbank", "ttd", "omim"})
_FORBIDDEN_DRUG_EXPANSION_RELATIONS = frozenset(
    {"DRUG_TARGET_ONLY", "ALL_DRUG_TARGETS_EXPANSION", "NON_RA", "NO_RA_RELATION"}
)
_NON_PROTEIN_HINTS = frozenset(
    {
        "protein_family",
        "family",
        "protein_complex",
        "complex",
        "non_coding",
        "non-coding",
        "non-coding rna",
        "lncrna",
        "mirna",
        "ncrna",
        "pseudogene",
        "rna",
        "metabolite",
        "other",
    }
)
_FAMILY_OR_COMPLEX_MARKERS: tuple[str, ...] = (
    " family",
    " superfamily",
    " subfamily",
    " complex",
    " heterodimer",
    " homodimer",
    " receptor complex",
)

IDENTITY_MAP_COLUMNS: tuple[str, ...] = (
    "source_id",
    "source_record_id",
    "raw_identifier",
    "raw_identifier_type",
    "identity_mapping_method",
    "source_mapping_method",
    "target_id",
    "uniprot_id",
    "uniprot_reviewed",
    "hgnc_id",
    "gene_symbol",
    "ensembl_gene_id",
    "ncbi_gene_id",
    "taxon_id",
    "isoform_id",
    "allele_id",
    "stage_status",
    "reason_code",
    "evidence_note",
)

CANDIDATES_COLUMNS: tuple[str, ...] = (
    "target_id",
    "uniprot_id",
    "hgnc_id",
    "gene_symbol",
    "ensembl_gene_id",
    "ncbi_gene_id",
    "taxon_id",
    "uniprot_reviewed",
    "source_ids",
    "source_record_ids",
    "raw_identifiers",
    "identity_mapping_methods",
    "source_mapping_methods",
    "isoform_ids",
    "allele_ids",
    "has_direct_association",
    "has_propagated_association",
    "propagated_only",
    "historical_seed",
    "auto_include_in_core",
    "stage_status",
)

IDENTITY_ISSUES_COLUMNS: tuple[str, ...] = (
    "source_id",
    "source_record_id",
    "raw_identifier",
    "raw_symbol",
    "raw_uniprot_id",
    "raw_taxon_id",
    "resolved_taxon_id",
    "disease_id",
    "disease_name",
    "stage_status",
    "reason_code",
    "issue_subtype",
    "candidate_matches",
    "evidence_note",
)


@dataclass(frozen=True)
class HgncEntry:
    """Frozen HGNC complete-set reference record."""

    hgnc_id: str
    approved_symbol: str
    previous_symbols: tuple[str, ...] = ()
    alias_symbols: tuple[str, ...] = ()
    ensembl_gene_id: str | None = None
    ncbi_gene_id: str | None = None
    uniprot_ids: tuple[str, ...] = ()
    locus_group: str = "protein-coding gene"
    status: str = "Approved"
    taxon_id: int = HUMAN_TAXON_ID


@dataclass(frozen=True)
class UniProtEntry:
    """Frozen UniProt reference record covering canonical, secondary/merged, reviewed, and taxon."""

    canonical_accession: str
    secondary_accessions: tuple[str, ...] = ()
    taxon_id: int = HUMAN_TAXON_ID
    reviewed: bool = True
    entry_status: str = "ACTIVE"
    merged_into: str | None = None
    gene_symbol: str | None = None
    hgnc_id: str | None = None
    ensembl_gene_ids: tuple[str, ...] = ()
    ncbi_gene_ids: tuple[str, ...] = ()
    protein_name: str | None = None
    sequence_length: int | None = None


@dataclass(frozen=True)
class RawCandidateRecord:
    """Pre-normalization S1 candidate record emitted by any RA discovery source."""

    source_id: str
    source_record_id: str
    raw_identifier: str
    raw_identifier_type: str | None = None
    raw_uniprot_id: str | None = None
    raw_ensembl_id: str | None = None
    raw_ncbi_gene_id: str | None = None
    raw_hgnc_id: str | None = None
    raw_symbol: str | None = None
    entity_type_hint: str | None = None
    raw_taxon_id: int | None = None
    isoform_id: str | None = None
    allele_id: str | None = None
    disease_id: str | None = None
    disease_name: str | None = None
    direct_vs_propagated: str | None = None
    propagated: bool = False
    mapping_method: str | None = None
    gwas_p_value: float | None = None
    association_score: float | None = None
    relation_type: str | None = None
    is_drug_target_expansion_only: bool = False
    discovery_channel: str = "DISEASE_DISCOVERY"
    historical_seed: bool = False
    auto_include_in_core: bool = False
    evidence_pointer: str | None = None


@dataclass(frozen=True)
class DiseaseScopeDecision:
    """Deterministic disease-scope evaluation outcome for one S1 candidate record."""

    in_scope: bool
    disease_scope_status: str
    matched_scope_type: str | None
    excluded_category: str | None
    reason_code: ReasonCode | None
    direct_vs_propagated: str
    propagated: bool
    requires_direct_evidence_trace: bool
    note: str
    disease_context_match: str | None = None


@dataclass(frozen=True)
class S1SummaryCounts:
    """Stratified S1 counts separating raw discovery records from unique canonical human Targets."""

    raw_source_records: int
    in_scope_records: int
    out_of_scope_records: int
    unique_input_identifiers: int
    mapped_source_records: int
    mapped_input_identifiers: int
    unique_human_targets: int
    issue_records_total: int
    pending_review_issues: int
    fail_issues: int
    historical_seed_records: int
    historical_seed_resolved_targets: int


@dataclass(frozen=True)
class S1NormalizationResult:
    """Complete S1 output tables, stratified counts, and recommended CLI exit code."""

    candidate_sources: tuple[dict[str, Any], ...]
    identity_map: tuple[dict[str, Any], ...]
    candidates: tuple[dict[str, Any], ...]
    identity_issues: tuple[dict[str, Any], ...]
    summary: S1SummaryCounts
    recommended_exit_code: ExitCode


@dataclass(frozen=True)
class _ExtractedIdentifiers:
    uniprot_base: str | None = None
    ensembl_id: str | None = None
    ncbi_gene_id: str | None = None
    hgnc_id: str | None = None
    symbol_base: str | None = None
    isoform_id: str | None = None
    allele_id: str | None = None


@dataclass(frozen=True)
class _UniProtLookupResult:
    canonical: UniProtEntry | None
    mapping_method: str
    issue_subtype: str | None
    candidate_matches: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class _IdentityResolution:
    stage_status: StageStatus
    identity_mapping_method: str
    evidence_note: str
    reason_code: ReasonCode | None = None
    issue_subtype: str | None = None
    target_id: str | None = None
    uniprot_id: str | None = None
    uniprot_reviewed: bool | None = None
    hgnc_id: str | None = None
    gene_symbol: str | None = None
    ensembl_gene_id: str | None = None
    ncbi_gene_id: str | None = None
    taxon_id: int | None = None
    isoform_id: str | None = None
    allele_id: str | None = None
    candidate_matches: tuple[str, ...] = ()


def _split_multi_field(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(part.strip() for part in re.split(r"[|;,]+", raw.strip().strip('"')) if part.strip())


def _strip_ensembl_version(ensembl_id: str) -> str:
    return ensembl_id.strip().upper().split(".", 1)[0]


def _parse_bool_cell(raw: str) -> bool:
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "reviewed"}:
        return True
    if value in {"0", "false", "no", "unreviewed"}:
        return False
    raise ContractError(f"Invalid reviewed status in reference snapshot: {raw!r}")


def _required_snapshot_cell(row: Mapping[str, Any], *names: str, location: str) -> str:
    for name in names:
        value = row.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise ContractError(f"{location}: missing required identity field {'/'.join(names)}")


def _snapshot_taxon(raw: str, *, location: str) -> int:
    try:
        taxon = int(raw)
    except ValueError as exc:
        raise ContractError(f"{location}: invalid taxon_id {raw!r}") from exc
    if taxon <= 0:
        raise ContractError(f"{location}: taxon_id must be positive")
    return taxon


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    return int(raw.strip())


def _is_protein_coding_hgnc(entry: HgncEntry) -> bool:
    return entry.locus_group.strip().lower() in {"protein-coding gene", "protein_coding"}


def _format_hgnc_match(entry: HgncEntry) -> str:
    return f"{entry.hgnc_id}({entry.approved_symbol})"


class IdentityReferenceSnapshot:
    """Indexed frozen HGNC + UniProt reference snapshot for deterministic offline/formal S1 resolution."""

    def __init__(
        self,
        *,
        hgnc_entries: Sequence[HgncEntry],
        uniprot_entries: Sequence[UniProtEntry],
    ) -> None:
        self.hgnc_entries = tuple(hgnc_entries)
        self.uniprot_entries = tuple(uniprot_entries)

        self._uniprot_by_accession: dict[str, UniProtEntry] = {}
        secondary_map: dict[str, list[UniProtEntry]] = {}
        uniprot_by_ensembl: dict[str, list[UniProtEntry]] = {}
        uniprot_by_ncbi: dict[str, list[UniProtEntry]] = {}

        for up in self.uniprot_entries:
            acc = up.canonical_accession.strip().upper()
            self._uniprot_by_accession[acc] = up
            for sec in up.secondary_accessions:
                secondary_map.setdefault(sec.strip().upper(), []).append(up)
            for ens in up.ensembl_gene_ids:
                uniprot_by_ensembl.setdefault(_strip_ensembl_version(ens), []).append(up)
            for ncbi in up.ncbi_gene_ids:
                uniprot_by_ncbi.setdefault(ncbi.strip(), []).append(up)

        self._uniprot_by_secondary = {
            k: tuple(sorted(v, key=lambda e: e.canonical_accession)) for k, v in secondary_map.items()
        }
        self._uniprot_by_ensembl = {
            k: tuple(sorted(v, key=lambda e: e.canonical_accession))
            for k, v in uniprot_by_ensembl.items()
        }
        self._uniprot_by_ncbi_gene = {
            k: tuple(sorted(v, key=lambda e: e.canonical_accession))
            for k, v in uniprot_by_ncbi.items()
        }

        self._hgnc_by_id: dict[str, HgncEntry] = {}
        hgnc_by_ensembl: dict[str, list[HgncEntry]] = {}
        hgnc_by_ncbi: dict[str, list[HgncEntry]] = {}
        hgnc_by_uniprot: dict[str, list[HgncEntry]] = {}
        hgnc_by_approved: dict[str, list[HgncEntry]] = {}
        hgnc_by_prev: dict[str, list[HgncEntry]] = {}
        hgnc_by_alias: dict[str, list[HgncEntry]] = {}

        for hgnc in self.hgnc_entries:
            if hgnc.status.strip().lower() != "approved":
                continue
            self._hgnc_by_id[hgnc.hgnc_id.strip().upper()] = hgnc
            if hgnc.ensembl_gene_id:
                hgnc_by_ensembl.setdefault(_strip_ensembl_version(hgnc.ensembl_gene_id), []).append(
                    hgnc
                )
            if hgnc.ncbi_gene_id:
                hgnc_by_ncbi.setdefault(hgnc.ncbi_gene_id.strip(), []).append(hgnc)
            for up_id in hgnc.uniprot_ids:
                hgnc_by_uniprot.setdefault(up_id.strip().upper(), []).append(hgnc)
            hgnc_by_approved.setdefault(hgnc.approved_symbol.strip().upper(), []).append(hgnc)
            for prev in hgnc.previous_symbols:
                hgnc_by_prev.setdefault(prev.strip().upper(), []).append(hgnc)
            for alias in hgnc.alias_symbols:
                hgnc_by_alias.setdefault(alias.strip().upper(), []).append(hgnc)

        def _freeze_hgnc(raw_map: dict[str, list[HgncEntry]]) -> dict[str, tuple[HgncEntry, ...]]:
            return {k: tuple(sorted(v, key=lambda item: item.hgnc_id)) for k, v in raw_map.items()}

        self._hgnc_by_ensembl = _freeze_hgnc(hgnc_by_ensembl)
        self._hgnc_by_ncbi_gene = _freeze_hgnc(hgnc_by_ncbi)
        self._hgnc_by_uniprot = _freeze_hgnc(hgnc_by_uniprot)
        self._hgnc_by_approved_symbol = _freeze_hgnc(hgnc_by_approved)
        self._hgnc_by_previous_symbol = _freeze_hgnc(hgnc_by_prev)
        self._hgnc_by_alias_symbol = _freeze_hgnc(hgnc_by_alias)

    @classmethod
    def from_entries(
        cls,
        *,
        hgnc_entries: Sequence[HgncEntry],
        uniprot_entries: Sequence[UniProtEntry],
    ) -> IdentityReferenceSnapshot:
        """Construct an indexed reference snapshot from in-memory entries."""
        return cls(hgnc_entries=hgnc_entries, uniprot_entries=uniprot_entries)

    @classmethod
    def from_tsv_files(
        cls,
        hgnc_tsv_path: Path | str,
        uniprot_tsv_path: Path | str,
    ) -> IdentityReferenceSnapshot:
        """Load frozen TSVs, rejecting missing evidence instead of assuming eligibility.

        HGNC is a human-specific source, so its optional taxon column defaults to 9606.
        UniProt taxon/review/status and HGNC locus/status must be explicitly supplied.
        """
        hgnc_entries: list[HgncEntry] = []
        with Path(hgnc_tsv_path).open("r", encoding="utf-8", newline="") as fh:
            for line_number, row in enumerate(csv.DictReader(fh, delimiter="\t"), start=2):
                location = f"{hgnc_tsv_path}:{line_number}"
                hgnc_id = _required_snapshot_cell(row, "hgnc_id", location=location)
                symbol = _required_snapshot_cell(row, "symbol", "approved_symbol", location=location)
                hgnc_entries.append(
                    HgncEntry(
                        hgnc_id=hgnc_id,
                        approved_symbol=symbol,
                        previous_symbols=_split_multi_field(
                            row.get("prev_symbol") or row.get("previous_symbols")
                        ),
                        alias_symbols=_split_multi_field(
                            row.get("alias_symbol") or row.get("alias_symbols")
                        ),
                        ensembl_gene_id=(row.get("ensembl_gene_id") or "").strip() or None,
                        ncbi_gene_id=(row.get("entrez_id") or row.get("ncbi_gene_id") or "").strip()
                        or None,
                        uniprot_ids=_split_multi_field(row.get("uniprot_ids")),
                        locus_group=_required_snapshot_cell(row, "locus_group", location=location),
                        status=_required_snapshot_cell(row, "status", location=location),
                        taxon_id=_snapshot_taxon(row["taxon_id"], location=location)
                        if (row.get("taxon_id") or "").strip() else HUMAN_TAXON_ID,
                    )
                )

        uniprot_entries: list[UniProtEntry] = []
        with Path(uniprot_tsv_path).open("r", encoding="utf-8", newline="") as fh:
            for line_number, row in enumerate(csv.DictReader(fh, delimiter="\t"), start=2):
                location = f"{uniprot_tsv_path}:{line_number}"
                acc = _required_snapshot_cell(row, "accession", "canonical_accession", location=location)
                uniprot_entries.append(
                    UniProtEntry(
                        canonical_accession=acc,
                        secondary_accessions=_split_multi_field(row.get("secondary_accessions")),
                        taxon_id=_snapshot_taxon(
                            _required_snapshot_cell(row, "taxon_id", location=location), location=location,
                        ),
                        reviewed=_parse_bool_cell(_required_snapshot_cell(row, "reviewed", location=location)),
                        entry_status=_required_snapshot_cell(row, "entry_status", location=location).upper(),
                        merged_into=(row.get("merged_into") or "").strip() or None,
                        gene_symbol=(row.get("gene_symbol") or "").strip() or None,
                        hgnc_id=(row.get("hgnc_id") or "").strip() or None,
                        ensembl_gene_ids=_split_multi_field(row.get("ensembl_gene_ids")),
                        ncbi_gene_ids=_split_multi_field(row.get("ncbi_gene_ids")),
                        protein_name=(row.get("protein_name") or "").strip() or None,
                        sequence_length=_parse_optional_int(row.get("sequence_length")),
                    )
                )

        return cls(hgnc_entries=hgnc_entries, uniprot_entries=uniprot_entries)

    def has_uniprot_accession(self, accession: str) -> bool:
        key = accession.strip().upper()
        return key in self._uniprot_by_accession or key in self._uniprot_by_secondary

    def get_uniprot(self, accession: str) -> UniProtEntry | None:
        return self._uniprot_by_accession.get(accession.strip().upper())

    def get_uniprot_by_secondary(self, accession: str) -> tuple[UniProtEntry, ...]:
        return self._uniprot_by_secondary.get(accession.strip().upper(), ())

    def get_hgnc_by_id(self, hgnc_id: str) -> HgncEntry | None:
        return self._hgnc_by_id.get(hgnc_id.strip().upper())

    def get_hgnc_for_uniprot(self, canonical: UniProtEntry) -> HgncEntry | None:
        if canonical.hgnc_id:
            by_id = self.get_hgnc_by_id(canonical.hgnc_id)
            if by_id is not None:
                return by_id
        by_up = self._hgnc_by_uniprot.get(canonical.canonical_accession.strip().upper(), ())
        return by_up[0] if len(by_up) == 1 else None

    def get_hgnc_by_ensembl(self, ensembl_id: str) -> tuple[HgncEntry, ...]:
        return self._hgnc_by_ensembl.get(_strip_ensembl_version(ensembl_id), ())

    def get_uniprot_by_ensembl(self, ensembl_id: str) -> tuple[UniProtEntry, ...]:
        return self._uniprot_by_ensembl.get(_strip_ensembl_version(ensembl_id), ())

    def get_hgnc_by_ncbi_gene(self, ncbi_gene_id: str) -> tuple[HgncEntry, ...]:
        return self._hgnc_by_ncbi_gene.get(ncbi_gene_id.strip(), ())

    def get_uniprot_by_ncbi_gene(self, ncbi_gene_id: str) -> tuple[UniProtEntry, ...]:
        return self._uniprot_by_ncbi_gene.get(ncbi_gene_id.strip(), ())

    def match_hgnc_by_symbol(
        self, symbol: str
    ) -> tuple[str, tuple[HgncEntry, ...], str] | None:
        """Match symbol strictly in approved -> previous -> alias priority order."""
        key = symbol.strip().upper()
        for method, index, multi_subtype in (
            ("hgnc_approved_symbol", self._hgnc_by_approved_symbol, "MULTI_GENE_APPROVED_SYMBOL"),
            ("hgnc_previous_symbol", self._hgnc_by_previous_symbol, "MULTI_GENE_PREVIOUS_SYMBOL"),
            ("hgnc_alias_symbol", self._hgnc_by_alias_symbol, "MULTI_GENE_ALIAS"),
        ):
            matches = index.get(key, ())
            if matches:
                return method, matches, multi_subtype
        return None


def historical_seeds_to_raw_candidates(
    bundle: HistoricalSeedsBundle,
    *,
    primary_disease_id: str = "MONDO_0008383",
) -> tuple[RawCandidateRecord, ...]:
    """Convert verified read-only 64-target historical seeds into S1 ``RawCandidateRecord`` inputs."""
    return tuple(
        RawCandidateRecord(
            source_id=rec.source_id,
            source_record_id=rec.source_record_id,
            raw_identifier=rec.raw_uniprot_id,
            raw_identifier_type="uniprot",
            raw_uniprot_id=rec.raw_uniprot_id,
            raw_symbol=rec.seed_label,
            disease_id=primary_disease_id,
            disease_name="rheumatoid arthritis",
            direct_vs_propagated="NOT_APPLICABLE",
            propagated=False,
            mapping_method="historical_seed_uniprot",
            discovery_channel="HISTORICAL_SEED",
            historical_seed=True,
            auto_include_in_core=False,
            evidence_pointer=f"{rec.raw_line} (sha256:{rec.input_sha256[:12]})",
        )
        for rec in bundle.records
    )


def _has_valid_ra_name_context(name: str | None, approved_synonyms: set[str]) -> bool:
    """Require a whole-phrase RA match and reject negated, juvenile, or mixed contexts."""
    if not name:
        return False
    normalized = name.strip().casefold()
    if not normalized:
        return False

    excluded_context_patterns = (
        r"\b(?:juvenile|pediatric|paediatric|childhood)\b",
        r"\bnon[-\s]?ra\b",
        r"\bnon[-\s]+(?:adult\s+)?rheumatoid\s+arthritis\b",
        r"\b(?:without|no|not|absence\s+of|lack\s+of|free\s+of)\s+(?:a\s+diagnosis\s+of\s+)?(?:adult\s+)?rheumatoid\s+arthritis\b",
        r"\b(?:without|no|not|absence\s+of|lack\s+of|free\s+of)\s+ra\b",
        r"\b(?:rheumatoid\s+arthritis|ra)\s+(?:is\s+)?(?:excluded|absent|ruled\s+out|negative)\b",
        r"\b(?:rheumatoid\s+arthritis|ra)\s+(?:or|and)\s+(?:another|other|mixed|composite|systemic\s+lupus|lupus|psoriatic\s+arthritis|osteoarthritis|spondyloarthritis|multiple\s+sclerosis|crohn(?:'s)?\s+disease|ulcerative\s+colitis)\b",
        r"\b(?:another|other|mixed|composite|systemic\s+lupus|lupus|psoriatic\s+arthritis|osteoarthritis|spondyloarthritis|multiple\s+sclerosis|crohn(?:'s)?\s+disease|ulcerative\s+colitis)\s+(?:or|and|with)\s+(?:rheumatoid\s+arthritis|ra)\b",
    )
    if any(re.search(pattern, normalized, flags=re.IGNORECASE) for pattern in excluded_context_patterns):
        return False

    return any(
        re.search(rf"\b{re.escape(synonym.casefold())}\b", normalized, flags=re.IGNORECASE)
        for synonym in approved_synonyms
        if synonym.strip()
    )


def evaluate_disease_scope(
    record: RawCandidateRecord,
    disease_scope: Mapping[str, Any],
    *,
    gwas_p_max: float | None = None,
) -> DiseaseScopeDecision:
    """Evaluate whether a candidate record falls within frozen RA scope and tag propagated status."""
    scope = to_plain_data(disease_scope)
    primary = scope["primary_disease"]
    effective_p_max = (
        gwas_p_max
        if gwas_p_max is not None
        else float(primary["source_mappings"]["gwas_catalog"]["candidate_p_max"])
    )

    raw_dvp = (record.direct_vs_propagated or "").strip().upper()
    is_propagated = bool(record.propagated or raw_dvp == "PROPAGATED")
    if is_propagated:
        dvp_label, requires_trace = "PROPAGATED", True
    elif raw_dvp in {"DIRECT", "NOT_APPLICABLE"}:
        dvp_label, requires_trace = raw_dvp, False
    elif record.historical_seed:
        dvp_label, requires_trace = "NOT_APPLICABLE", False
    else:
        dvp_label, requires_trace = "DIRECT", False

    def _reject(category: str, note: str) -> DiseaseScopeDecision:
        return DiseaseScopeDecision(
            in_scope=False,
            disease_scope_status="OUT_OF_RA_SCOPE",
            matched_scope_type=None,
            excluded_category=category,
            reason_code=ReasonCode.OUT_OF_RA_SCOPE,
            direct_vs_propagated=dvp_label,
            propagated=is_propagated,
            requires_direct_evidence_trace=requires_trace,
            note=note,
        )

    if record.historical_seed:
        return DiseaseScopeDecision(
            in_scope=True,
            disease_scope_status="IN_SCOPE",
            matched_scope_type="HISTORICAL_SEED",
            excluded_category=None,
            reason_code=None,
            direct_vs_propagated=dvp_label,
            propagated=is_propagated,
            requires_direct_evidence_trace=requires_trace,
            note="Historical 64-target seed admitted to S1 union with auto_include_in_core=false",
        )

    source_lower = record.source_id.strip().lower()
    norm_disease_id = record.disease_id.strip().upper() if record.disease_id else None
    norm_disease_name = record.disease_name.strip().lower() if record.disease_name else None
    channel = record.discovery_channel.strip().upper()

    opt_rules = primary["source_mappings"]["optional_databases"]

    def _optional_database_reject() -> DiseaseScopeDecision | None:
        """Reject optional-database records that lack an explicit RA relation (Spec §5.2).

        Shared by the general guard and the CLINICAL_MECHANISM early return so no channel can
        bypass the explicit-relation requirement. ``None`` and blank/whitespace relations are
        both treated as missing; missing source evidence is never read as "no RA relation".
        """
        norm_relation = (record.relation_type or "").strip().upper()
        if opt_rules["forbid_all_drug_targets_auto_inclusion"] and (
            record.is_drug_target_expansion_only
            or norm_relation in _FORBIDDEN_DRUG_EXPANSION_RELATIONS
        ):
            return _reject(
                "DRUG_TARGET_EXPANSION_FORBIDDEN",
                "Optional database record represents non-RA drug-target expansion rather than RA disease relation",
            )
        if (
            source_lower in _OPTIONAL_DB_SOURCE_IDS
            and opt_rules["require_explicit_ra_relation"]
            and not (record.relation_type or "").strip()
        ):
            return _reject(
                "MISSING_RA_RELATION_TYPE",
                "Optional database record has missing or blank relation_type",
            )
        return None

    primary_ids = {
        primary["id"].strip().upper(),
        primary["source_mappings"]["open_targets"]["disease_id"].strip().upper(),
        *(
            eid.strip().upper()
            for eid in primary["source_mappings"]["gwas_catalog"]["efo_trait_ids"]
        ),
    }
    primary_synonyms = {
        primary["canonical_name"].strip().lower(),
        *(syn.strip().lower() for syn in primary["exact_synonyms"]),
    }

    subtype_ids: set[str] = set()
    subtype_synonyms: set[str] = set()
    for subtype in scope["allowed_subtypes"]:
        subtype_ids.add(subtype["subtype_id"].strip().upper())
        for mapped_list in subtype.get("source_mappings", {}).values():
            for mapped_id in mapped_list:
                subtype_ids.add(mapped_id.strip().upper())
        subtype_synonyms.add(subtype["label"].strip().lower())
        for syn in subtype["exact_synonyms"]:
            subtype_synonyms.add(syn.strip().lower())

    all_approved_ids = primary_ids | subtype_ids
    all_approved_synonyms = primary_synonyms | subtype_synonyms

    # 1. Evaluate ALL exclusion rules so non-clinical exclusions cannot be bypassed
    matched_rules: list[dict[str, Any]] = []
    for rule in scope["excluded_phenotypes"]:
        excluded_ids = {eid.strip().upper() for eid in rule["excluded_ids"]}
        keywords = [kw.strip().lower() for kw in rule["match_keywords"]]
        matched_id = norm_disease_id is not None and norm_disease_id in excluded_ids
        matched_kw = norm_disease_name is not None and any(kw in norm_disease_name for kw in keywords)
        if matched_id or matched_kw:
            matched_rules.append(rule)

    if matched_rules:
        non_clinical_rules = [
            rule for rule in matched_rules if not rule["allow_in_clinical_mechanism_channel"]
        ]
        if non_clinical_rules:
            category = non_clinical_rules[0]["category"]
            return _reject(category, f"Excluded phenotype category={category}")

        # Only the drug-response exception may enter CLINICAL_MECHANISM. All non-clinical
        # exclusions have already returned above and therefore retain precedence.
        category = matched_rules[0]["category"]
        drug_response_rule = next(
            (rule for rule in matched_rules
             if rule["category"] == "DRUG_RESPONSE_OR_PHARMACOGENOMICS"),
            None,
        )
        if drug_response_rule is None:
            return _reject(category, f"Excluded phenotype category={category}")
        allowed_drug_response_ids = {
            disease_id.strip().upper()
            for disease_id in drug_response_rule.get("allowed_ra_context_disease_ids", ())
        }
        has_valid_ra_name = _has_valid_ra_name_context(norm_disease_name, all_approved_synonyms)
        is_mondo_exact = norm_disease_id == primary["id"].strip().upper()
        is_allowlisted_drug_response_id = norm_disease_id in allowed_drug_response_ids
        disease_context_match = (
            "MONDO_EXACT" if is_mondo_exact and has_valid_ra_name
            else "NAME_CONFIRMED" if is_allowlisted_drug_response_id and has_valid_ra_name
            else None
        )
        has_ra_context = disease_context_match is not None
        if (
            channel == "CLINICAL_MECHANISM"
            and source_lower != "gwas_catalog"
            and has_ra_context
        ):
            optional_database_reject = _optional_database_reject()
            if optional_database_reject is not None:
                return optional_database_reject
            return DiseaseScopeDecision(
                in_scope=True,
                disease_scope_status="IN_SCOPE",
                matched_scope_type="CLINICAL_MECHANISM_ONLY",
                excluded_category=category,
                reason_code=None,
                direct_vs_propagated=dvp_label,
                propagated=is_propagated,
                requires_direct_evidence_trace=requires_trace,
                note=f"RA treatment-response record routed strictly to clinical/mechanism channel ({category})",
                disease_context_match=disease_context_match,
            )
        return _reject(
            category,
            f"Excluded phenotype category={category}"
            + ("" if has_ra_context else " without verified RA disease context or approved drug-response ontology ID"),
        )

    # 2. Optional database RA-relation & drug-target-expansion guard (Spec §5.2)
    optional_database_reject = _optional_database_reject()
    if optional_database_reject is not None:
        return optional_database_reject

    # 3. Match frozen primary disease IDs or explicitly whitelisted RA subtypes
    matched_scope_type: str | None = None
    if norm_disease_id is not None:
        if norm_disease_id in primary_ids:
            matched_scope_type = "PRIMARY_DISEASE"
        elif norm_disease_id in subtype_ids:
            matched_scope_type = "ALLOWED_SUBTYPE"
    elif norm_disease_name is not None:
        if norm_disease_name in primary_synonyms:
            matched_scope_type = "PRIMARY_DISEASE"
        elif norm_disease_name in subtype_synonyms:
            matched_scope_type = "ALLOWED_SUBTYPE"

    if matched_scope_type is None:
        return _reject(
            "UNAPPROVED_DISEASE_OR_DESCENDANT",
            f"Disease ({record.disease_id!r}, {record.disease_name!r}) is outside primary RA "
            f"and allowed_subtypes with include_all_descendants=false",
        )

    # 4. Source-specific discovery thresholds (Spec §5.2)
    if source_lower == "open_targets" and record.association_score is not None:
        if not math.isfinite(record.association_score) or record.association_score <= 0:
            return _reject(
                "NON_POSITIVE_OT_SCORE",
                f"Open Targets association_score={record.association_score} must be finite and > 0",
            )

    if source_lower == "gwas_catalog" and record.gwas_p_value is None:
        return _reject(
            "MISSING_GWAS_P_VALUE",
            "GWAS Catalog record missing required gwas_p_value for P <= 5e-8 discovery filter",
        )

    if record.gwas_p_value is not None:
        if (
            not math.isfinite(record.gwas_p_value)
            or record.gwas_p_value <= 0
            or record.gwas_p_value > effective_p_max
        ):
            return _reject(
                "GWAS_P_ABOVE_THRESHOLD",
                f"GWAS p-value {record.gwas_p_value} exceeds frozen discovery threshold {effective_p_max}",
            )

    return DiseaseScopeDecision(
        in_scope=True,
        disease_scope_status="IN_SCOPE",
        matched_scope_type=matched_scope_type,
        excluded_category=None,
        reason_code=None,
        direct_vs_propagated=dvp_label,
        propagated=is_propagated,
        requires_direct_evidence_trace=requires_trace,
        note=f"Matched {matched_scope_type}" + (" (propagated)" if is_propagated else ""),
    )


def _extract_isoform_and_base_uniprot(
    raw_uniprot: str | None,
    explicit_isoform: str | None,
) -> tuple[str | None, str | None]:
    isoform = explicit_isoform.strip() if explicit_isoform else None
    if not raw_uniprot:
        return None, isoform
    cleaned = raw_uniprot.strip().upper()
    match = _ISOFORM_RE.match(cleaned)
    if match:
        return match.group(1), isoform or cleaned
    return cleaned, isoform


def _extract_allele_and_base_symbol(
    raw_symbol: str | None,
    explicit_allele: str | None,
) -> tuple[str | None, str | None]:
    allele = explicit_allele.strip() if explicit_allele else None
    if not raw_symbol:
        return None, allele
    cleaned = raw_symbol.strip()
    match = _HLA_ALLELE_RE.match(cleaned)
    if match:
        return match.group(1).upper(), allele or cleaned
    return cleaned, allele


def _follow_uniprot_canonical(
    base_acc: str,
    snapshot: IdentityReferenceSnapshot,
) -> _UniProtLookupResult:
    """Resolve primary/secondary/merged UniProt accession with cycle & demerge detection."""
    primary = snapshot.get_uniprot(base_acc)
    if primary is not None:
        if primary.entry_status == "ACTIVE":
            return _UniProtLookupResult(
                canonical=primary,
                mapping_method="uniprot_canonical",
                issue_subtype=None,
                candidate_matches=(),
                note=f"canonical={primary.canonical_accession}",
            )
        if primary.entry_status == "MERGED" and primary.merged_into:
            visited = {base_acc}
            curr_acc = primary.merged_into.strip().upper()
            while curr_acc not in visited:
                visited.add(curr_acc)
                target = snapshot.get_uniprot(curr_acc)
                if target is None:
                    return _UniProtLookupResult(
                        canonical=None,
                        mapping_method="uniprot_lookup",
                        issue_subtype="OBSOLETE_NO_SUCCESSOR",
                        candidate_matches=(),
                        note=f"Merged target {curr_acc} missing from UniProt snapshot",
                    )
                if target.entry_status == "ACTIVE":
                    return _UniProtLookupResult(
                        canonical=target,
                        mapping_method="uniprot_secondary_to_canonical",
                        issue_subtype=None,
                        candidate_matches=(),
                        note=f"merged={base_acc}->canonical={target.canonical_accession}",
                    )
                if target.entry_status == "MERGED" and target.merged_into:
                    curr_acc = target.merged_into.strip().upper()
                else:
                    return _UniProtLookupResult(
                        canonical=None,
                        mapping_method="uniprot_lookup",
                        issue_subtype="OBSOLETE_NO_SUCCESSOR",
                        candidate_matches=(),
                        note=f"UniProt entry {base_acc} ended in non-active status {target.entry_status}",
                    )
            return _UniProtLookupResult(
                canonical=None,
                mapping_method="uniprot_lookup",
                issue_subtype="OBSOLETE_NO_SUCCESSOR",
                candidate_matches=(),
                note=f"Cycle detected resolving merged {base_acc}",
            )
        return _UniProtLookupResult(
            canonical=None,
            mapping_method="uniprot_lookup",
            issue_subtype="OBSOLETE_NO_SUCCESSOR",
            candidate_matches=(),
            note=f"UniProt entry {base_acc} has status={primary.entry_status} without deterministic successor",
        )

    sec_targets = snapshot.get_uniprot_by_secondary(base_acc)
    active_targets = tuple(e for e in sec_targets if e.entry_status == "ACTIVE")
    if len(active_targets) == 1:
        canonical = active_targets[0]
        return _UniProtLookupResult(
            canonical=canonical,
            mapping_method="uniprot_secondary_to_canonical",
            issue_subtype=None,
            candidate_matches=(),
            note=f"secondary={base_acc}->canonical={canonical.canonical_accession}",
        )
    if len(active_targets) > 1:
        matches = tuple(f"UP:{e.canonical_accession}" for e in active_targets)
        return _UniProtLookupResult(
            canonical=None,
            mapping_method="uniprot_lookup",
            issue_subtype="DEMERGED_MULTIPLE_SUCCESSORS",
            candidate_matches=matches,
            note=f"Secondary accession {base_acc} maps to multiple active canonical entries",
        )
    return _UniProtLookupResult(
        canonical=None,
        mapping_method="uniprot_lookup",
        issue_subtype="UNIPROT_NOT_FOUND",
        candidate_matches=(),
        note=f"UniProt accession {base_acc} not found in frozen snapshot",
    )


def _finalize_passed_uniprot(
    *,
    canonical: UniProtEntry,
    hgnc_entry: HgncEntry | None,
    snapshot: IdentityReferenceSnapshot,
    mapping_method: str,
    isoform_id: str | None,
    allele_id: str | None,
    evidence_note: str,
) -> _IdentityResolution:
    resolved_hgnc = hgnc_entry if hgnc_entry is not None else snapshot.get_hgnc_for_uniprot(canonical)
    hgnc_id = resolved_hgnc.hgnc_id if resolved_hgnc else canonical.hgnc_id
    gene_symbol = resolved_hgnc.approved_symbol if resolved_hgnc else canonical.gene_symbol
    ensembl_gene_id = (
        resolved_hgnc.ensembl_gene_id
        if resolved_hgnc and resolved_hgnc.ensembl_gene_id
        else (canonical.ensembl_gene_ids[0] if canonical.ensembl_gene_ids else None)
    )
    ncbi_gene_id = (
        resolved_hgnc.ncbi_gene_id
        if resolved_hgnc and resolved_hgnc.ncbi_gene_id
        else (canonical.ncbi_gene_ids[0] if canonical.ncbi_gene_ids else None)
    )
    return _IdentityResolution(
        stage_status=StageStatus.PASS,
        identity_mapping_method=mapping_method,
        evidence_note=evidence_note,
        target_id=f"UP:{canonical.canonical_accession}",
        uniprot_id=canonical.canonical_accession,
        uniprot_reviewed=True,
        hgnc_id=hgnc_id,
        gene_symbol=gene_symbol,
        ensembl_gene_id=ensembl_gene_id,
        ncbi_gene_id=ncbi_gene_id,
        taxon_id=HUMAN_TAXON_ID,
        isoform_id=isoform_id,
        allele_id=allele_id,
    )


def _resolve_uniprot_set_for_gene(
    *,
    hgnc_entry: HgncEntry | None,
    candidate_uniprot_ids: Sequence[str],
    snapshot: IdentityReferenceSnapshot,
    mapping_method: str,
    isoform_id: str | None,
    allele_id: str | None,
    trace_prefix: str,
) -> _IdentityResolution:
    base_kwargs: dict[str, Any] = {
        "hgnc_id": hgnc_entry.hgnc_id if hgnc_entry else None,
        "gene_symbol": hgnc_entry.approved_symbol if hgnc_entry else None,
        "ensembl_gene_id": hgnc_entry.ensembl_gene_id if hgnc_entry else None,
        "ncbi_gene_id": hgnc_entry.ncbi_gene_id if hgnc_entry else None,
        "isoform_id": isoform_id,
        "allele_id": allele_id,
    }
    if hgnc_entry is not None:
        if not _is_protein_coding_hgnc(hgnc_entry):
            return _IdentityResolution(
                stage_status=StageStatus.FAIL,
                reason_code=ReasonCode.NON_PROTEIN_ENTITY,
                issue_subtype="NON_CODING_GENE",
                identity_mapping_method=mapping_method,
                taxon_id=hgnc_entry.taxon_id,
                evidence_note=f"{trace_prefix};locus_group={hgnc_entry.locus_group}",
                **base_kwargs,
            )
        if hgnc_entry.taxon_id != HUMAN_TAXON_ID:
            return _IdentityResolution(
                stage_status=StageStatus.FAIL,
                reason_code=ReasonCode.NON_HUMAN,
                issue_subtype="NON_HUMAN_TAXON",
                identity_mapping_method=mapping_method,
                taxon_id=hgnc_entry.taxon_id,
                evidence_note=f"{trace_prefix};taxon_id={hgnc_entry.taxon_id}",
                **base_kwargs,
            )

    resolved_by_acc: dict[str, UniProtEntry] = {}
    for raw_up in candidate_uniprot_ids:
        base_up, _ = _extract_isoform_and_base_uniprot(raw_up, None)
        if not base_up:
            continue
        lookup = _follow_uniprot_canonical(base_up, snapshot)
        if lookup.canonical is not None:
            resolved_by_acc[lookup.canonical.canonical_accession] = lookup.canonical

    entries = sorted(resolved_by_acc.values(), key=lambda e: e.canonical_accession)
    if not entries:
        return _IdentityResolution(
            stage_status=StageStatus.PENDING_REVIEW,
            reason_code=ReasonCode.UNRESOLVED_ID,
            issue_subtype="NO_UNIPROT_MAPPING",
            identity_mapping_method=mapping_method,
            taxon_id=hgnc_entry.taxon_id if hgnc_entry else None,
            evidence_note=f"{trace_prefix};no active UniProt entry in frozen snapshot",
            **base_kwargs,
        )

    human_entries = [e for e in entries if e.taxon_id == HUMAN_TAXON_ID]
    if not human_entries:
        first_nh = entries[0]
        return _IdentityResolution(
            stage_status=StageStatus.FAIL,
            reason_code=ReasonCode.NON_HUMAN,
            issue_subtype="NON_HUMAN_TAXON",
            identity_mapping_method=mapping_method,
            uniprot_id=first_nh.canonical_accession,
            uniprot_reviewed=first_nh.reviewed,
            taxon_id=first_nh.taxon_id,
            evidence_note=f"{trace_prefix};taxon_id={first_nh.taxon_id}",
            **{
                **base_kwargs,
                "hgnc_id": base_kwargs["hgnc_id"] or first_nh.hgnc_id,
                "gene_symbol": base_kwargs["gene_symbol"] or first_nh.gene_symbol,
            },
        )

    reviewed_human = [e for e in human_entries if e.reviewed]
    if len(reviewed_human) == 1:
        chosen = reviewed_human[0]
        return _finalize_passed_uniprot(
            canonical=chosen,
            hgnc_entry=hgnc_entry,
            snapshot=snapshot,
            mapping_method=mapping_method,
            isoform_id=isoform_id,
            allele_id=allele_id,
            evidence_note=f"{trace_prefix}->UP:{chosen.canonical_accession}",
        )
    if len(reviewed_human) > 1:
        matches = tuple(f"UP:{e.canonical_accession}" for e in reviewed_human)
        return _IdentityResolution(
            stage_status=StageStatus.PENDING_REVIEW,
            reason_code=ReasonCode.AMBIGUOUS_MAPPING,
            issue_subtype="ONE_TO_MANY_UNIPROT",
            identity_mapping_method=mapping_method,
            taxon_id=HUMAN_TAXON_ID,
            candidate_matches=matches,
            evidence_note=f"{trace_prefix};multiple reviewed human UniProt entries={list(matches)}",
            **base_kwargs,
        )

    unrev = human_entries[0]
    return _IdentityResolution(
        stage_status=StageStatus.PENDING_REVIEW,
        reason_code=ReasonCode.UNRESOLVED_ID,
        issue_subtype="UNREVIEWED_UNIPROT",
        identity_mapping_method=mapping_method,
        uniprot_id=unrev.canonical_accession,
        uniprot_reviewed=False,
        taxon_id=HUMAN_TAXON_ID,
        candidate_matches=tuple(f"UP:{e.canonical_accession}" for e in human_entries),
        evidence_note=f"{trace_prefix};unreviewed human UniProt entry requires identity review",
        **{
            **base_kwargs,
            "hgnc_id": base_kwargs["hgnc_id"] or unrev.hgnc_id,
            "gene_symbol": base_kwargs["gene_symbol"] or unrev.gene_symbol,
        },
    )


def _is_explicit_non_protein(record: RawCandidateRecord) -> bool:
    return any(
        hint and hint.strip().lower() in _NON_PROTEIN_HINTS
        for hint in (record.entity_type_hint, record.raw_identifier_type)
    )


def _looks_like_family_or_complex(text: str | None) -> bool:
    if not text:
        return False
    lowered = text.strip().lower()
    return any(marker in lowered for marker in _FAMILY_OR_COMPLEX_MARKERS)


def _extract_effective_ids(
    record: RawCandidateRecord,
    snapshot: IdentityReferenceSnapshot,
) -> _ExtractedIdentifiers:
    raw_id_type = (record.raw_identifier_type or "").strip().lower()
    raw_id = record.raw_identifier.strip()

    raw_uniprot = record.raw_uniprot_id
    raw_ensembl = record.raw_ensembl_id
    raw_ncbi = record.raw_ncbi_gene_id
    raw_hgnc = record.raw_hgnc_id
    raw_symbol = record.raw_symbol

    if raw_id_type == "uniprot" and not raw_uniprot:
        raw_uniprot = raw_id
    elif raw_id_type == "ensembl" and not raw_ensembl:
        raw_ensembl = raw_id
    elif raw_id_type == "ncbi_gene" and not raw_ncbi:
        raw_ncbi = raw_id
    elif raw_id_type == "hgnc_id" and not raw_hgnc:
        raw_hgnc = raw_id
    elif raw_id_type == "symbol" and not raw_symbol:
        raw_symbol = raw_id
    elif not any((raw_uniprot, raw_ensembl, raw_ncbi, raw_hgnc, raw_symbol)):
        if _ENSEMBL_GENE_RE.match(raw_id):
            raw_ensembl = raw_id
        elif _HGNC_ID_RE.match(raw_id):
            raw_hgnc = raw_id
        elif UNIPROT_ACCESSION_RE.match(raw_id.upper()):
            base_probe, _ = _extract_isoform_and_base_uniprot(raw_id, None)
            if base_probe and snapshot.has_uniprot_accession(base_probe):
                raw_uniprot = raw_id
            else:
                raw_symbol = raw_id
        else:
            raw_symbol = raw_id

    uniprot_base, isoform_id = _extract_isoform_and_base_uniprot(raw_uniprot, record.isoform_id)
    symbol_base, allele_id = _extract_allele_and_base_symbol(raw_symbol, record.allele_id)
    if allele_id is None:
        _, allele_id = _extract_allele_and_base_symbol(raw_id, None)

    return _ExtractedIdentifiers(
        uniprot_base=uniprot_base,
        ensembl_id=raw_ensembl,
        ncbi_gene_id=raw_ncbi,
        hgnc_id=raw_hgnc,
        symbol_base=symbol_base,
        isoform_id=isoform_id,
        allele_id=allele_id,
    )


def _cross_check_uniprot_gene_ids(
    *,
    canonical: UniProtEntry,
    resolved_hgnc: HgncEntry | None,
    extracted: _ExtractedIdentifiers,
    mapping_method: str,
    trace_note: str,
) -> _IdentityResolution | None:
    expected_hgnc_id = (
        canonical.hgnc_id.strip().upper()
        if canonical.hgnc_id
        else (resolved_hgnc.hgnc_id.strip().upper() if resolved_hgnc else None)
    )
    gene_symbol = resolved_hgnc.approved_symbol if resolved_hgnc else canonical.gene_symbol

    expected_ensembls = {_strip_ensembl_version(e) for e in canonical.ensembl_gene_ids}
    if resolved_hgnc and resolved_hgnc.ensembl_gene_id:
        expected_ensembls.add(_strip_ensembl_version(resolved_hgnc.ensembl_gene_id))

    expected_ncbis = {n.strip() for n in canonical.ncbi_gene_ids}
    if resolved_hgnc and resolved_hgnc.ncbi_gene_id:
        expected_ncbis.add(resolved_hgnc.ncbi_gene_id.strip())

    def _conflict(subtype: str, matches: tuple[str, ...], detail: str) -> _IdentityResolution:
        return _IdentityResolution(
            stage_status=StageStatus.PENDING_REVIEW,
            reason_code=ReasonCode.AMBIGUOUS_MAPPING,
            issue_subtype=subtype,
            identity_mapping_method=mapping_method,
            uniprot_id=canonical.canonical_accession,
            uniprot_reviewed=canonical.reviewed,
            hgnc_id=expected_hgnc_id,
            gene_symbol=gene_symbol,
            ensembl_gene_id=sorted(expected_ensembls)[0] if expected_ensembls else None,
            ncbi_gene_id=sorted(expected_ncbis)[0] if expected_ncbis else None,
            taxon_id=HUMAN_TAXON_ID,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            candidate_matches=matches,
            evidence_note=f"{trace_note};{detail}",
        )

    if extracted.hgnc_id and expected_hgnc_id and extracted.hgnc_id.strip().upper() != expected_hgnc_id:
        supplied = extracted.hgnc_id.strip().upper()
        return _conflict(
            "UNIPROT_HGNC_CONFLICT",
            (supplied, expected_hgnc_id),
            f"supplied hgnc_id={supplied} conflicts with UniProt hgnc_id={expected_hgnc_id}",
        )
    if extracted.ensembl_id and expected_ensembls:
        supplied_ens = _strip_ensembl_version(extracted.ensembl_id)
        if supplied_ens not in expected_ensembls:
            return _conflict(
                "UNIPROT_ENSEMBL_CONFLICT",
                (supplied_ens, *sorted(expected_ensembls)),
                f"supplied ensembl={supplied_ens} conflicts with UniProt ensembl={sorted(expected_ensembls)}",
            )
    if extracted.ncbi_gene_id and expected_ncbis:
        supplied_ncbi = extracted.ncbi_gene_id.strip()
        if supplied_ncbi not in expected_ncbis:
            return _conflict(
                "UNIPROT_NCBI_GENE_CONFLICT",
                (supplied_ncbi, *sorted(expected_ncbis)),
                f"supplied ncbi_gene_id={supplied_ncbi} conflicts with UniProt ncbi_gene_ids={sorted(expected_ncbis)}",
            )
    return None


def _resolve_one_gene_id_namespace(
    *,
    namespace: str,
    raw_value: str,
    snapshot: IdentityReferenceSnapshot,
    extracted: _ExtractedIdentifiers,
) -> _IdentityResolution:
    if namespace == "hgnc_id":
        hgnc_key = raw_value.strip().upper()
        entry = snapshot.get_hgnc_by_id(hgnc_key)
        if entry is not None:
            return _resolve_uniprot_set_for_gene(
                hgnc_entry=entry,
                candidate_uniprot_ids=entry.uniprot_ids,
                snapshot=snapshot,
                mapping_method="hgnc_id_to_uniprot",
                isoform_id=extracted.isoform_id,
                allele_id=extracted.allele_id,
                trace_prefix=f"hgnc_id={hgnc_key}",
            )
        return _IdentityResolution(
            stage_status=StageStatus.PENDING_REVIEW,
            reason_code=ReasonCode.UNRESOLVED_ID,
            issue_subtype="HGNC_ID_NOT_FOUND",
            identity_mapping_method="hgnc_id_to_uniprot",
            hgnc_id=hgnc_key,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            evidence_note=f"Explicit HGNC ID {hgnc_key} not found in frozen snapshot",
        )

    if namespace == "ensembl":
        key = _strip_ensembl_version(raw_value)
        hgnc_matches = snapshot.get_hgnc_by_ensembl(key)
        up_matches = snapshot.get_uniprot_by_ensembl(key)
        method_hgnc, method_up = "ensembl_to_hgnc_uniprot", "ensembl_to_uniprot"
        multi_subtype, not_found_subtype = "MULTI_GENE_ENSEMBL", "ENSEMBL_ID_NOT_FOUND"
        id_kwarg: dict[str, Any] = {"ensembl_gene_id": key}
    else:
        key = raw_value.strip()
        hgnc_matches = snapshot.get_hgnc_by_ncbi_gene(key)
        up_matches = snapshot.get_uniprot_by_ncbi_gene(key)
        method_hgnc, method_up = "ncbi_gene_to_hgnc_uniprot", "ncbi_gene_to_uniprot"
        multi_subtype, not_found_subtype = "MULTI_GENE_NCBI", "NCBI_GENE_ID_NOT_FOUND"
        id_kwarg = {"ncbi_gene_id": key}

    if len(hgnc_matches) == 1:
        entry = hgnc_matches[0]
        return _resolve_uniprot_set_for_gene(
            hgnc_entry=entry,
            candidate_uniprot_ids=entry.uniprot_ids,
            snapshot=snapshot,
            mapping_method=method_hgnc,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            trace_prefix=f"{namespace}={key}->{entry.hgnc_id}",
        )
    if len(hgnc_matches) > 1:
        candidates = tuple(_format_hgnc_match(item) for item in hgnc_matches)
        return _IdentityResolution(
            stage_status=StageStatus.PENDING_REVIEW,
            reason_code=ReasonCode.AMBIGUOUS_MAPPING,
            issue_subtype=multi_subtype,
            identity_mapping_method=method_hgnc,
            taxon_id=HUMAN_TAXON_ID,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            candidate_matches=candidates,
            evidence_note=f"Explicit {namespace}={key} maps to multiple HGNC entries {list(candidates)}",
            **id_kwarg,
        )
    if up_matches:
        return _resolve_uniprot_set_for_gene(
            hgnc_entry=None,
            candidate_uniprot_ids=tuple(e.canonical_accession for e in up_matches),
            snapshot=snapshot,
            mapping_method=method_up,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            trace_prefix=f"{namespace}={key}",
        )
    return _IdentityResolution(
        stage_status=StageStatus.PENDING_REVIEW,
        reason_code=ReasonCode.UNRESOLVED_ID,
        issue_subtype=not_found_subtype,
        identity_mapping_method=method_hgnc,
        isoform_id=extracted.isoform_id,
        allele_id=extracted.allele_id,
        evidence_note=f"Explicit {namespace}={key} not found in frozen table (fuzzy symbol fallback forbidden)",
        **id_kwarg,
    )


def _resolve_by_explicit_gene_ids(
    *,
    extracted: _ExtractedIdentifiers,
    snapshot: IdentityReferenceSnapshot,
) -> _IdentityResolution:
    """Resolve all co-supplied explicit gene IDs (HGNC/Ensembl/NCBI) and reject conflicts."""
    supplied: list[tuple[str, str]] = []
    if extracted.hgnc_id:
        supplied.append(("hgnc_id", extracted.hgnc_id))
    if extracted.ensembl_id:
        supplied.append(("ensembl", extracted.ensembl_id))
    if extracted.ncbi_gene_id:
        supplied.append(("ncbi_gene", extracted.ncbi_gene_id))

    resolutions = [
        (
            ns,
            val,
            _resolve_one_gene_id_namespace(
                namespace=ns, raw_value=val, snapshot=snapshot, extracted=extracted
            ),
        )
        for ns, val in supplied
    ]

    if len(resolutions) == 1:
        return resolutions[0][2]

    # Check if co-supplied explicit IDs disagree on their resolved human Target or HGNC identity
    distinct_targets = {res.target_id for _, _, res in resolutions if res.target_id is not None}
    distinct_hgnc = {res.hgnc_id for _, _, res in resolutions if res.hgnc_id is not None}
    if len(distinct_targets) > 1 or len(distinct_hgnc) > 1:
        matches = tuple(
            sorted(
                f"{ns}:{val}->{res.target_id or res.hgnc_id or res.stage_status.value}"
                for ns, val, res in resolutions
            )
        )
        return _IdentityResolution(
            stage_status=StageStatus.PENDING_REVIEW,
            reason_code=ReasonCode.AMBIGUOUS_MAPPING,
            issue_subtype="MULTI_EXPLICIT_ID_CONFLICT",
            identity_mapping_method="explicit_gene_id_cross_check",
            taxon_id=HUMAN_TAXON_ID,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            candidate_matches=matches,
            evidence_note=f"Co-supplied explicit gene IDs disagree: {list(matches)}",
        )

    # Surface any FAIL or PENDING_REVIEW from any supplied explicit ID (never silently ignore)
    for _, _, res in resolutions:
        if res.stage_status == StageStatus.FAIL:
            return res
    for _, _, res in resolutions:
        if res.stage_status != StageStatus.PASS:
            return res

    # All co-supplied explicit IDs agreed on the same PASS target
    primary_res = resolutions[0][2]
    combined_trace = ";".join(res.evidence_note for _, _, res in resolutions)
    return _IdentityResolution(
        stage_status=StageStatus.PASS,
        identity_mapping_method=primary_res.identity_mapping_method,
        evidence_note=combined_trace,
        target_id=primary_res.target_id,
        uniprot_id=primary_res.uniprot_id,
        uniprot_reviewed=primary_res.uniprot_reviewed,
        hgnc_id=primary_res.hgnc_id,
        gene_symbol=primary_res.gene_symbol,
        ensembl_gene_id=primary_res.ensembl_gene_id,
        ncbi_gene_id=primary_res.ncbi_gene_id,
        taxon_id=primary_res.taxon_id,
        isoform_id=primary_res.isoform_id,
        allele_id=primary_res.allele_id,
    )


def _resolve_single_identity(
    record: RawCandidateRecord,
    snapshot: IdentityReferenceSnapshot,
) -> _IdentityResolution:
    extracted = _extract_effective_ids(record, snapshot)

    if _is_explicit_non_protein(record):
        return _IdentityResolution(
            stage_status=StageStatus.FAIL,
            reason_code=ReasonCode.NON_PROTEIN_ENTITY,
            issue_subtype="PROTEIN_FAMILY_OR_COMPLEX",
            identity_mapping_method="entity_type_guard",
            taxon_id=record.raw_taxon_id,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            evidence_note=f"Explicit non-protein entity_type_hint={record.entity_type_hint or record.raw_identifier_type}",
        )

    if record.raw_taxon_id is not None and record.raw_taxon_id != HUMAN_TAXON_ID:
        return _IdentityResolution(
            stage_status=StageStatus.FAIL,
            reason_code=ReasonCode.NON_HUMAN,
            issue_subtype="NON_HUMAN_TAXON",
            identity_mapping_method="taxon_guard",
            uniprot_id=extracted.uniprot_base,
            hgnc_id=extracted.hgnc_id,
            gene_symbol=extracted.symbol_base,
            ensembl_gene_id=extracted.ensembl_id,
            ncbi_gene_id=extracted.ncbi_gene_id,
            taxon_id=record.raw_taxon_id,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            evidence_note=f"Input raw_taxon_id={record.raw_taxon_id} != 9606",
        )

    # Step 1: Explicit UniProt accession (Spec §5.3.1, §5.3.4, §5.3.6)
    if extracted.uniprot_base is not None:
        lookup = _follow_uniprot_canonical(extracted.uniprot_base, snapshot)
        if lookup.canonical is None:
            reason = (
                ReasonCode.AMBIGUOUS_MAPPING
                if lookup.issue_subtype == "DEMERGED_MULTIPLE_SUCCESSORS"
                else ReasonCode.UNRESOLVED_ID
            )
            return _IdentityResolution(
                stage_status=StageStatus.PENDING_REVIEW,
                reason_code=reason,
                issue_subtype=lookup.issue_subtype,
                identity_mapping_method=lookup.mapping_method,
                uniprot_id=extracted.uniprot_base,
                hgnc_id=extracted.hgnc_id,
                ensembl_gene_id=extracted.ensembl_id,
                ncbi_gene_id=extracted.ncbi_gene_id,
                taxon_id=record.raw_taxon_id,
                isoform_id=extracted.isoform_id,
                allele_id=extracted.allele_id,
                candidate_matches=lookup.candidate_matches,
                evidence_note=lookup.note,
            )

        canonical = lookup.canonical
        if canonical.taxon_id != HUMAN_TAXON_ID:
            return _IdentityResolution(
                stage_status=StageStatus.FAIL,
                reason_code=ReasonCode.NON_HUMAN,
                issue_subtype="NON_HUMAN_TAXON",
                identity_mapping_method=lookup.mapping_method,
                uniprot_id=canonical.canonical_accession,
                uniprot_reviewed=canonical.reviewed,
                hgnc_id=canonical.hgnc_id,
                gene_symbol=canonical.gene_symbol,
                taxon_id=canonical.taxon_id,
                isoform_id=extracted.isoform_id,
                allele_id=extracted.allele_id,
                evidence_note=f"{lookup.note};taxon_id={canonical.taxon_id}",
            )

        resolved_hgnc = snapshot.get_hgnc_for_uniprot(canonical)
        conflict = _cross_check_uniprot_gene_ids(
            canonical=canonical,
            resolved_hgnc=resolved_hgnc,
            extracted=extracted,
            mapping_method=lookup.mapping_method,
            trace_note=lookup.note,
        )
        if conflict is not None:
            return conflict

        if not canonical.reviewed:
            return _IdentityResolution(
                stage_status=StageStatus.PENDING_REVIEW,
                reason_code=ReasonCode.UNRESOLVED_ID,
                issue_subtype="UNREVIEWED_UNIPROT",
                identity_mapping_method=lookup.mapping_method,
                uniprot_id=canonical.canonical_accession,
                uniprot_reviewed=False,
                hgnc_id=resolved_hgnc.hgnc_id if resolved_hgnc else canonical.hgnc_id,
                gene_symbol=resolved_hgnc.approved_symbol if resolved_hgnc else canonical.gene_symbol,
                ensembl_gene_id=canonical.ensembl_gene_ids[0] if canonical.ensembl_gene_ids else None,
                ncbi_gene_id=canonical.ncbi_gene_ids[0] if canonical.ncbi_gene_ids else None,
                taxon_id=HUMAN_TAXON_ID,
                isoform_id=extracted.isoform_id,
                allele_id=extracted.allele_id,
                candidate_matches=(f"UP:{canonical.canonical_accession}",),
                evidence_note=f"{lookup.note};unreviewed human UniProt entry requires identity review",
            )

        return _finalize_passed_uniprot(
            canonical=canonical,
            hgnc_entry=resolved_hgnc,
            snapshot=snapshot,
            mapping_method=lookup.mapping_method,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            evidence_note=lookup.note,
        )

    # Step 2: Explicit Ensembl / NCBI Gene / HGNC ID (Spec §5.3.2 — NO fuzzy name fallback)
    if extracted.ensembl_id or extracted.ncbi_gene_id or extracted.hgnc_id:
        return _resolve_by_explicit_gene_ids(extracted=extracted, snapshot=snapshot)

    # Step 3: Symbol-only resolution: approved -> previous -> alias (Spec §5.3.3, §5.3.5)
    if extracted.symbol_base:
        sym_match = snapshot.match_hgnc_by_symbol(extracted.symbol_base)
        if sym_match is not None:
            tier_method, matched_hgnc, multi_subtype = sym_match
            if len(matched_hgnc) == 1:
                entry = matched_hgnc[0]
                return _resolve_uniprot_set_for_gene(
                    hgnc_entry=entry,
                    candidate_uniprot_ids=entry.uniprot_ids,
                    snapshot=snapshot,
                    mapping_method=tier_method,
                    isoform_id=extracted.isoform_id,
                    allele_id=extracted.allele_id,
                    trace_prefix=f"{tier_method}={extracted.symbol_base}->{_format_hgnc_match(entry)}",
                )
            candidates = tuple(_format_hgnc_match(item) for item in matched_hgnc)
            return _IdentityResolution(
                stage_status=StageStatus.PENDING_REVIEW,
                reason_code=ReasonCode.AMBIGUOUS_MAPPING,
                issue_subtype=multi_subtype,
                identity_mapping_method=tier_method,
                taxon_id=HUMAN_TAXON_ID,
                isoform_id=extracted.isoform_id,
                allele_id=extracted.allele_id,
                candidate_matches=candidates,
                evidence_note=f"Ambiguous {tier_method} {extracted.symbol_base!r} matches {list(candidates)}",
            )

    if _looks_like_family_or_complex(extracted.symbol_base or record.raw_identifier):
        return _IdentityResolution(
            stage_status=StageStatus.FAIL,
            reason_code=ReasonCode.NON_PROTEIN_ENTITY,
            issue_subtype="PROTEIN_FAMILY_OR_COMPLEX",
            identity_mapping_method="entity_type_guard",
            taxon_id=record.raw_taxon_id,
            isoform_id=extracted.isoform_id,
            allele_id=extracted.allele_id,
            evidence_note=f"Identifier {record.raw_identifier!r} denotes a protein family/complex",
        )

    return _IdentityResolution(
        stage_status=StageStatus.PENDING_REVIEW,
        reason_code=ReasonCode.UNRESOLVED_ID,
        issue_subtype="UNRESOLVED_SYMBOL",
        identity_mapping_method="unresolved",
        taxon_id=record.raw_taxon_id,
        isoform_id=extracted.isoform_id,
        allele_id=extracted.allele_id,
        evidence_note=f"Symbol {record.raw_identifier!r} not resolved in frozen HGNC/UniProt snapshot",
    )


def _input_identifier_key(
    record: RawCandidateRecord,
    snapshot: IdentityReferenceSnapshot,
) -> tuple[str, str]:
    extracted = _extract_effective_ids(record, snapshot)
    if extracted.uniprot_base is not None:
        return ("uniprot", extracted.uniprot_base)
    if extracted.hgnc_id is not None:
        return ("hgnc_id", extracted.hgnc_id.strip().upper())
    if extracted.ensembl_id is not None:
        return ("ensembl", _strip_ensembl_version(extracted.ensembl_id))
    if extracted.ncbi_gene_id is not None:
        return ("ncbi_gene", extracted.ncbi_gene_id.strip())
    if extracted.symbol_base is not None:
        return ("symbol", extracted.symbol_base.strip().upper())
    return ("raw", record.raw_identifier.strip().upper())


def normalize_candidates(
    records: Sequence[RawCandidateRecord],
    *,
    snapshot: IdentityReferenceSnapshot,
    disease_scope: Mapping[str, Any],
    selection_config: Mapping[str, Any] | None = None,
    source_manifest: Mapping[str, Any] | None = None,
) -> S1NormalizationResult:
    """Run S1 human protein identity normalization and disease-scope guard (Identity -> Disease precedence)."""
    gwas_p_max: float | None = None
    if selection_config is not None and "disease" in selection_config:
        gwas_p_max = float(selection_config["disease"]["gwas_candidate_p_max"])

    sorted_records = sorted(
        records,
        key=lambda rec: (rec.source_id, rec.source_record_id, rec.raw_identifier),
    )

    candidate_sources_rows: list[dict[str, Any]] = []
    identity_map_rows: list[dict[str, Any]] = []
    identity_issue_rows: list[dict[str, Any]] = []
    target_buckets: dict[str, dict[str, Any]] = {}

    unique_input_keys: set[tuple[str, str]] = set()
    mapped_input_keys: set[tuple[str, str]] = set()
    in_scope_count = 0
    out_of_scope_count = 0
    mapped_record_count = 0
    pending_review_count = 0
    fail_issue_count = 0
    historical_seed_records = 0

    for rec in sorted_records:
        if rec.auto_include_in_core is not False:
            raise ContractError(
                f"Record {rec.source_record_id!r} illegally sets auto_include_in_core=True"
            )

        id_key = _input_identifier_key(rec, snapshot)
        unique_input_keys.add(id_key)
        if rec.historical_seed:
            historical_seed_records += 1

        # Evaluate both axes so Spec §12.1 precedence (Identity -> Disease) is always respected
        resolution = _resolve_single_identity(rec, snapshot)
        scope_decision = evaluate_disease_scope(rec, disease_scope, gwas_p_max=gwas_p_max)

        if scope_decision.in_scope:
            in_scope_count += 1
        else:
            out_of_scope_count += 1

        if resolution.stage_status != StageStatus.PASS:
            final_status = resolution.stage_status
            final_reason = resolution.reason_code
            final_subtype = resolution.issue_subtype or "IDENTITY_ISSUE"
            final_note = resolution.evidence_note
            if not scope_decision.in_scope:
                final_note = f"{final_note};secondary_reason=OUT_OF_RA_SCOPE({scope_decision.excluded_category})"
            final_method = resolution.identity_mapping_method
        elif not scope_decision.in_scope:
            final_status = StageStatus.FAIL
            final_reason = ReasonCode.OUT_OF_RA_SCOPE
            final_subtype = scope_decision.excluded_category or "OUT_OF_RA_SCOPE"
            final_note = scope_decision.note
            final_method = resolution.identity_mapping_method
        else:
            final_status = StageStatus.PASS
            final_reason = None
            final_subtype = None
            final_note = resolution.evidence_note
            final_method = resolution.identity_mapping_method

        candidate_sources_rows.append(
            {
                "source_id": rec.source_id,
                "source_record_id": rec.source_record_id,
                "raw_identifier": rec.raw_identifier,
                "raw_identifier_type": rec.raw_identifier_type,
                "raw_uniprot_id": rec.raw_uniprot_id,
                "raw_ensembl_id": rec.raw_ensembl_id,
                "raw_ncbi_gene_id": rec.raw_ncbi_gene_id,
                "raw_hgnc_id": rec.raw_hgnc_id,
                "raw_symbol": rec.raw_symbol,
                "raw_taxon_id": rec.raw_taxon_id,
                "isoform_id": resolution.isoform_id,
                "allele_id": resolution.allele_id,
                "disease_id": rec.disease_id,
                "disease_name": rec.disease_name,
                "disease_scope_status": scope_decision.disease_scope_status,
                "disease_context_match": scope_decision.disease_context_match,
                "matched_scope_type": scope_decision.matched_scope_type,
                "excluded_phenotype_category": scope_decision.excluded_category,
                "direct_vs_propagated": scope_decision.direct_vs_propagated,
                "propagated": scope_decision.propagated,
                "requires_direct_evidence_trace": scope_decision.requires_direct_evidence_trace,
                "mapping_method": rec.mapping_method,
                "gwas_p_value": rec.gwas_p_value,
                "association_score": rec.association_score,
                "relation_type": rec.relation_type,
                "discovery_channel": rec.discovery_channel,
                "historical_seed": rec.historical_seed,
                "auto_include_in_core": False,
                "resolved_target_id": resolution.target_id,
                "identity_status": final_status.value,
                "reason_code": final_reason.value if final_reason else None,
                "evidence_pointer": rec.evidence_pointer,
            }
        )
        identity_map_rows.append(
            {
                "source_id": rec.source_id,
                "source_record_id": rec.source_record_id,
                "raw_identifier": rec.raw_identifier,
                "raw_identifier_type": rec.raw_identifier_type,
                "identity_mapping_method": final_method,
                "source_mapping_method": rec.mapping_method,
                "target_id": resolution.target_id,
                "uniprot_id": resolution.uniprot_id,
                "uniprot_reviewed": resolution.uniprot_reviewed,
                "hgnc_id": resolution.hgnc_id,
                "gene_symbol": resolution.gene_symbol,
                "ensembl_gene_id": resolution.ensembl_gene_id,
                "ncbi_gene_id": resolution.ncbi_gene_id,
                "taxon_id": resolution.taxon_id,
                "isoform_id": resolution.isoform_id,
                "allele_id": resolution.allele_id,
                "stage_status": final_status.value,
                "reason_code": final_reason.value if final_reason else None,
                "evidence_note": final_note,
            }
        )

        if final_status != StageStatus.PASS:
            if final_status == StageStatus.PENDING_REVIEW:
                pending_review_count += 1
            else:
                fail_issue_count += 1
            identity_issue_rows.append(
                {
                    "source_id": rec.source_id,
                    "source_record_id": rec.source_record_id,
                    "raw_identifier": rec.raw_identifier,
                    "raw_symbol": rec.raw_symbol,
                    "raw_uniprot_id": rec.raw_uniprot_id,
                    "raw_taxon_id": rec.raw_taxon_id,
                    "resolved_taxon_id": resolution.taxon_id,
                    "disease_id": rec.disease_id,
                    "disease_name": rec.disease_name,
                    "stage_status": final_status.value,
                    "reason_code": final_reason.value if final_reason else None,
                    "issue_subtype": final_subtype,
                    "candidate_matches": list(resolution.candidate_matches),
                    "evidence_note": final_note,
                }
            )
            continue

        assert resolution.target_id is not None
        assert resolution.uniprot_id is not None
        mapped_record_count += 1
        mapped_input_keys.add(id_key)

        bucket = target_buckets.get(resolution.target_id)
        if bucket is None:
            bucket = {
                "target_id": resolution.target_id,
                "uniprot_id": resolution.uniprot_id,
                "hgnc_id": resolution.hgnc_id,
                "gene_symbol": resolution.gene_symbol,
                "ensembl_gene_id": resolution.ensembl_gene_id,
                "ncbi_gene_id": resolution.ncbi_gene_id,
                "taxon_id": HUMAN_TAXON_ID,
                "uniprot_reviewed": True,
                "source_ids": set(),
                "source_record_ids": set(),
                "raw_identifiers": set(),
                "identity_mapping_methods": set(),
                "source_mapping_methods": set(),
                "isoform_ids": set(),
                "allele_ids": set(),
                "has_direct_association": False,
                "has_propagated_association": False,
                "historical_seed": False,
                "auto_include_in_core": False,
                "stage_status": StageStatus.PASS.value,
            }
            target_buckets[resolution.target_id] = bucket
        else:
            for field in ("hgnc_id", "gene_symbol", "ensembl_gene_id", "ncbi_gene_id"):
                if bucket[field] is None and getattr(resolution, field) is not None:
                    bucket[field] = getattr(resolution, field)

        bucket["source_ids"].add(rec.source_id)
        bucket["source_record_ids"].add(rec.source_record_id)
        bucket["raw_identifiers"].add(rec.raw_identifier)
        bucket["identity_mapping_methods"].add(resolution.identity_mapping_method)
        if rec.mapping_method:
            bucket["source_mapping_methods"].add(rec.mapping_method)
        if resolution.isoform_id:
            bucket["isoform_ids"].add(resolution.isoform_id)
        if resolution.allele_id:
            bucket["allele_ids"].add(resolution.allele_id)
        if scope_decision.propagated:
            bucket["has_propagated_association"] = True
        elif scope_decision.direct_vs_propagated == "DIRECT":
            bucket["has_direct_association"] = True
        if rec.historical_seed:
            bucket["historical_seed"] = True

    candidates_rows: list[dict[str, Any]] = []
    historical_seed_resolved_targets = 0
    for target_id in sorted(target_buckets.keys()):
        b = target_buckets[target_id]
        if b["historical_seed"]:
            historical_seed_resolved_targets += 1
        propagated_only = b["has_propagated_association"] and (not b["has_direct_association"])
        candidates_rows.append(
            {
                "target_id": b["target_id"],
                "uniprot_id": b["uniprot_id"],
                "hgnc_id": b["hgnc_id"],
                "gene_symbol": b["gene_symbol"],
                "ensembl_gene_id": b["ensembl_gene_id"],
                "ncbi_gene_id": b["ncbi_gene_id"],
                "taxon_id": b["taxon_id"],
                "uniprot_reviewed": b["uniprot_reviewed"],
                "source_ids": sorted(b["source_ids"]),
                "source_record_ids": sorted(b["source_record_ids"]),
                "raw_identifiers": sorted(b["raw_identifiers"]),
                "identity_mapping_methods": sorted(b["identity_mapping_methods"]),
                "source_mapping_methods": sorted(b["source_mapping_methods"]),
                "isoform_ids": sorted(b["isoform_ids"]),
                "allele_ids": sorted(b["allele_ids"]),
                "has_direct_association": b["has_direct_association"],
                "has_propagated_association": b["has_propagated_association"],
                "propagated_only": propagated_only,
                "historical_seed": b["historical_seed"],
                "auto_include_in_core": False,
                "stage_status": b["stage_status"],
            }
        )

    summary = S1SummaryCounts(
        raw_source_records=len(sorted_records),
        in_scope_records=in_scope_count,
        out_of_scope_records=out_of_scope_count,
        unique_input_identifiers=len(unique_input_keys),
        mapped_source_records=mapped_record_count,
        mapped_input_identifiers=len(mapped_input_keys),
        unique_human_targets=len(candidates_rows),
        issue_records_total=len(identity_issue_rows),
        pending_review_issues=pending_review_count,
        fail_issues=fail_issue_count,
        historical_seed_records=historical_seed_records,
        historical_seed_resolved_targets=historical_seed_resolved_targets,
    )
    if summary.raw_source_records != summary.mapped_source_records + summary.issue_records_total:
        raise ContractError("S1 record conservation invariant violated")

    failed_source_statuses = {SourceStatus.FAILED.value, SourceStatus.PARTIAL.value}
    has_technical_block = False
    if source_manifest is not None:
        plain_manifest = to_plain_data(source_manifest)
        sources = plain_manifest.get("sources", ())
        has_technical_block = (
            plain_manifest.get("run_completeness_status") == "SOURCE_INCOMPLETE"
            or bool(plain_manifest.get("missing_or_failed_required_sources"))
            or bool(plain_manifest.get("failed_enabled_optional_sources"))
            or any(
                isinstance(src, Mapping) and src.get("status") in failed_source_statuses
                for src in sources
            )
        )

    if has_technical_block:
        recommended_exit = ExitCode.TECHNICAL_BLOCKED
    elif pending_review_count > 0:
        recommended_exit = ExitCode.REVIEW_OR_SCOPE_PENDING
    else:
        recommended_exit = ExitCode.OK

    return S1NormalizationResult(
        candidate_sources=tuple(candidate_sources_rows),
        identity_map=tuple(identity_map_rows),
        candidates=tuple(candidates_rows),
        identity_issues=tuple(identity_issue_rows),
        summary=summary,
        recommended_exit_code=recommended_exit,
    )


def _format_tsv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    text = str(value)
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")


def _render_tsv_bytes(columns: tuple[str, ...], rows: Sequence[Mapping[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=list(columns),
        delimiter="\t",
        lineterminator="\n",
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({col: _format_tsv_cell(row.get(col)) for col in columns})
    return buf.getvalue().encode("utf-8")


def _render_jsonl_bytes(rows: Sequence[Mapping[str, Any]]) -> bytes:
    if not rows:
        return b""
    return b"".join(canonical_json_bytes(to_plain_data(row)) + b"\n" for row in rows)


def write_s1_outputs(
    result: S1NormalizationResult,
    output_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    """Write all four S1 tables plus ``s1_summary.json`` atomically in UTF-8 / LF / sorted-key format."""
    base_dir = Path(output_dir)
    summary_payload = {
        **asdict(result.summary),
        "recommended_exit_code": int(result.recommended_exit_code),
    }
    summary_bytes = (
        json.dumps(summary_payload, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
        + "\n"
    ).encode("utf-8")

    return {
        "candidate_sources.jsonl": atomic_write_bytes(
            base_dir / "candidate_sources.jsonl",
            _render_jsonl_bytes(result.candidate_sources),
            repo_root=repo_root,
        ),
        "identity_map.tsv": atomic_write_bytes(
            base_dir / "identity_map.tsv",
            _render_tsv_bytes(IDENTITY_MAP_COLUMNS, result.identity_map),
            repo_root=repo_root,
        ),
        "candidates.tsv": atomic_write_bytes(
            base_dir / "candidates.tsv",
            _render_tsv_bytes(CANDIDATES_COLUMNS, result.candidates),
            repo_root=repo_root,
        ),
        "identity_issues.tsv": atomic_write_bytes(
            base_dir / "identity_issues.tsv",
            _render_tsv_bytes(IDENTITY_ISSUES_COLUMNS, result.identity_issues),
            repo_root=repo_root,
        ),
        "s1_summary.json": atomic_write_bytes(
            base_dir / "s1_summary.json",
            summary_bytes,
            repo_root=repo_root,
        ),
    }
