"""Deterministic S2 disease-evidence grading and human-review funnel (RA-TS-1.1 §6)."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from common.hashing import ContractError, canonical_json_bytes, sha256_bytes
from ra_target_selection.curation import (
    CurationSignatureError,
    is_ai_reviewer_id,
    normalize_utc_timestamp,
    validate_curation_decisions,
)
from ra_target_selection.config import ensure_writable_runtime_dir


class DiseaseEvidenceContractError(ContractError):
    """Raised when an S2 evidence or review-queue contract is invalid (exit code 2)."""

    exit_code = 2


EVIDENCE_CODES = frozenset(
    {
        "CLINICAL_TARGET",
        "HUMAN_GENETIC_FUNCTIONAL",
        "RA_HUMAN_PERTURBATION",
        "RA_MODEL_PERTURBATION",
        "RA_MECHANISM",
        "EXPRESSION_ONLY",
        "LOCUS_NEAREST_ONLY",
        "PATHWAY_ONLY",
        "TEXT_OR_PREDICTION_ONLY",
    }
)

D1_EVIDENCE_CODES = frozenset(
    {"CLINICAL_TARGET", "HUMAN_GENETIC_FUNCTIONAL", "RA_HUMAN_PERTURBATION"}
)
D2_EVIDENCE_CODES = frozenset({"RA_MODEL_PERTURBATION", "RA_MECHANISM"})
INDIRECT_EVIDENCE_CODES = frozenset(
    {"EXPRESSION_ONLY", "LOCUS_NEAREST_ONLY", "PATHWAY_ONLY", "TEXT_OR_PREDICTION_ONLY"}
)

REVIEW_STATUSES = frozenset(
    {"PENDING_HUMAN_REVIEW", "HUMAN_CONFIRMED", "HUMAN_REJECTED", "RETRACTED", "WITHDRAWN"}
)
DOCUMENT_LEVELS = frozenset({"FULL_TEXT", "ABSTRACT", "DATABASE_RECORD", "SUPPLEMENT", "UNKNOWN"})
DEDUPE_KEY_PRIORITY = ("pmid", "doi", "study_cluster_id")
_REQUIRED_EVIDENCE_FIELDS = frozenset(
    {
        "evidence_id",
        "target_id",
        "disease_id",
        "source_record_ids",
        "pmid",
        "doi",
        "study_cluster_id",
        "publication_date",
        "evidence_code",
        "species",
        "model_or_patient_material",
        "target_identity_supported",
        "ra_context_supported",
        "intervention_or_variant",
        "observed_outcome",
        "direction",
        "gene_mapping_method",
        "causal_claim_scope",
        "document_level",
        "evidence_locator",
        "evidence_excerpt",
        "limitations",
        "contradictory_evidence_ids",
        "extractor_profile",
        "extractor_prompt_hash",
        "review_status",
        "reviewer_id",
        "reviewed_at",
        "review_reason",
    }
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_TARGET_ID_RE = re.compile(r"^UP:[A-Z0-9]+$")
_FUNCTIONAL_MAPPING_MARKERS = (
    "coding",
    "coloc",
    "co-local",
    "eqtl",
    "e-qtl",
    "pqtl",
    "p-qtl",
    "regulatory",
    "functional mapping",
    "functional assay",
    "fine-map",
    "fine_map",
    "mendelian randomization",
)
_NEGATIVE_DIRECTIONS = frozenset(
    {"NEGATIVE", "NO_EFFECT", "NO_BENEFIT", "NULL", "FAILED", "NOT_SUPPORTED", "CONTRADICTORY"}
)
_POSITIVE_DIRECTIONS = frozenset(
    {
        "POSITIVE",
        "SUPPORTIVE",
        "SUPPORTS_RA_MECHANISM",
        "ASSOCIATED",
        "INCREASED",
        "DECREASED",
        "UP",
        "DOWN",
        "UPREGULATED",
        "DOWNREGULATED",
        "PROTECTIVE",
        "RISK",
        "ACTIVATING",
        "INHIBITORY",
    }
)


def _required_text(value: Any, field: str, evidence_id: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DiseaseEvidenceContractError(
            f"Evidence {evidence_id!r} requires non-empty string field {field!r}"
        )
    return value.strip()


def _optional_text(value: Any, field: str, evidence_id: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise DiseaseEvidenceContractError(
            f"Evidence {evidence_id!r} field {field!r} must be a string or null"
        )
    value = value.strip()
    return value or None


def _normalize_doi(value: str | None) -> str | None:
    if value is None:
        return None
    doi = value.strip()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    doi = re.sub(r"^doi:\s*", "", doi, flags=re.IGNORECASE).strip().casefold()
    return doi or None


def read_s1_candidates_tsv(path: str | Path) -> list[dict[str, Any]]:
    """Read the canonical S1 candidates TSV using its tab-delimited contract."""
    file_path = Path(path)
    try:
        with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            if not reader.fieldnames:
                raise DiseaseEvidenceContractError(f"S1 candidates TSV has no header: {file_path}")
            return validate_s1_candidates(list(reader))
    except OSError as exc:
        raise DiseaseEvidenceContractError(f"Unable to read S1 candidates TSV {file_path}: {exc}") from exc


def validate_s1_candidates(candidates: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Accept only canonical human Target rows that passed S1 identity normalization."""
    normalized: list[dict[str, Any]] = []
    seen_targets: set[str] = set()
    for row in candidates:
        if not isinstance(row, Mapping):
            raise DiseaseEvidenceContractError("Every S1 candidate row must be a mapping")
        missing = {"target_id", "taxon_id", "stage_status"}.difference(row.keys())
        if missing:
            raise DiseaseEvidenceContractError(
                f"S1 candidate row is missing fields: {', '.join(sorted(missing))}"
            )
        target_id = row.get("target_id")
        if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id.strip()):
            raise DiseaseEvidenceContractError(f"S1 candidate has invalid canonical target_id {target_id!r}")
        target_id = target_id.strip()
        if str(row.get("taxon_id")) != "9606":
            raise DiseaseEvidenceContractError(
                f"S1 candidate {target_id!r} is not Homo sapiens (taxon_id must be 9606)"
            )
        if str(row.get("stage_status")) != "PASS":
            raise DiseaseEvidenceContractError(
                f"S1 candidate {target_id!r} has stage_status={row.get('stage_status')!r}; only PASS is accepted"
            )
        if target_id in seen_targets:
            raise DiseaseEvidenceContractError(f"Duplicate S1 target_id {target_id!r}")
        seen_targets.add(target_id)
        normalized.append(dict(row))
    return sorted(normalized, key=lambda item: item["target_id"])


def normalize_disease_evidence(
    records: Iterable[Mapping[str, Any]],
    *,
    target_id: str | None = None,
) -> list[dict[str, Any]]:
    """Validate and normalize the minimum S2 evidence ledger without mutating inputs."""
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for raw in records:
        if not isinstance(raw, Mapping):
            raise DiseaseEvidenceContractError("Every disease evidence row must be a mapping")
        missing = sorted(_REQUIRED_EVIDENCE_FIELDS.difference(raw.keys()))
        if missing:
            raise DiseaseEvidenceContractError(
                f"Evidence row is missing required fields: {', '.join(missing)}"
            )

        evidence_id = _required_text(raw.get("evidence_id"), "evidence_id", "<unknown>")
        if evidence_id in seen_ids:
            raise DiseaseEvidenceContractError(f"Duplicate evidence_id {evidence_id!r}")
        seen_ids.add(evidence_id)

        row = dict(raw)
        row["evidence_id"] = evidence_id
        row["target_id"] = _required_text(raw.get("target_id"), "target_id", evidence_id)
        if not _TARGET_ID_RE.fullmatch(row["target_id"]):
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} has invalid canonical target_id {row['target_id']!r}"
            )
        if target_id is not None and row["target_id"] != target_id:
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} belongs to {row['target_id']!r}, not {target_id!r}"
            )
        row["disease_id"] = _required_text(raw.get("disease_id"), "disease_id", evidence_id)

        source_ids = raw.get("source_record_ids")
        if not isinstance(source_ids, list) or not source_ids:
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} requires a non-empty source_record_ids array"
            )
        row["source_record_ids"] = sorted(
            {_required_text(item, "source_record_ids[]", evidence_id) for item in source_ids}
        )

        pmid = _optional_text(raw.get("pmid"), "pmid", evidence_id)
        if pmid is not None and not pmid.isdigit():
            raise DiseaseEvidenceContractError(f"Evidence {evidence_id!r} has non-numeric PMID {pmid!r}")
        doi = _normalize_doi(_optional_text(raw.get("doi"), "doi", evidence_id))
        study_cluster_id = _optional_text(raw.get("study_cluster_id"), "study_cluster_id", evidence_id)
        if not any((pmid, doi, study_cluster_id)):
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} requires at least one of pmid, doi, or study_cluster_id"
            )
        row["pmid"] = pmid
        row["doi"] = doi
        row["study_cluster_id"] = study_cluster_id

        publication_date = _optional_text(raw.get("publication_date"), "publication_date", evidence_id)
        if publication_date is not None:
            try:
                date.fromisoformat(publication_date)
            except ValueError as exc:
                raise DiseaseEvidenceContractError(
                    f"Evidence {evidence_id!r} publication_date must be ISO YYYY-MM-DD"
                ) from exc
        row["publication_date"] = publication_date

        evidence_code = _required_text(raw.get("evidence_code"), "evidence_code", evidence_id).upper()
        if evidence_code not in EVIDENCE_CODES:
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} has unsupported evidence_code {evidence_code!r}"
            )
        row["evidence_code"] = evidence_code

        for field in (
            "species",
            "model_or_patient_material",
            "evidence_locator",
            "evidence_excerpt",
            "extractor_profile",
        ):
            row[field] = _required_text(raw.get(field), field, evidence_id)
        for field in ("target_identity_supported", "ra_context_supported"):
            if not isinstance(raw.get(field), bool):
                raise DiseaseEvidenceContractError(
                    f"Evidence {evidence_id!r} field {field!r} must be boolean"
                )

        for field in (
            "intervention_or_variant",
            "observed_outcome",
            "direction",
            "gene_mapping_method",
            "causal_claim_scope",
        ):
            row[field] = _optional_text(raw.get(field), field, evidence_id)

        document_level = _required_text(raw.get("document_level"), "document_level", evidence_id).upper()
        if document_level not in DOCUMENT_LEVELS:
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} has unsupported document_level {document_level!r}"
            )
        row["document_level"] = document_level

        for field in ("limitations", "contradictory_evidence_ids"):
            values = raw.get(field)
            if not isinstance(values, list):
                raise DiseaseEvidenceContractError(
                    f"Evidence {evidence_id!r} field {field!r} must be an array"
                )
            row[field] = sorted(
                {_required_text(item, f"{field}[]", evidence_id) for item in values}
            )

        prompt_hash = _optional_text(raw.get("extractor_prompt_hash"), "extractor_prompt_hash", evidence_id)
        if prompt_hash is not None and not _SHA256_RE.fullmatch(prompt_hash):
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} extractor_prompt_hash must be lowercase SHA-256 or null"
            )
        row["extractor_prompt_hash"] = prompt_hash

        review_status = _required_text(raw.get("review_status"), "review_status", evidence_id).upper()
        if review_status not in REVIEW_STATUSES:
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} has unsupported review_status {review_status!r}"
            )
        row["review_status"] = review_status
        row["reviewer_id"] = _optional_text(raw.get("reviewer_id"), "reviewer_id", evidence_id)
        row["reviewed_at"] = _optional_text(raw.get("reviewed_at"), "reviewed_at", evidence_id)
        row["review_reason"] = _optional_text(raw.get("review_reason"), "review_reason", evidence_id)
        if review_status == "HUMAN_CONFIRMED":
            if not all(row[field] for field in ("reviewer_id", "reviewed_at", "review_reason")):
                raise DiseaseEvidenceContractError(
                    f"Human-confirmed evidence {evidence_id!r} requires reviewer_id, reviewed_at, and review_reason"
                )
            if is_ai_reviewer_id(row["reviewer_id"]):
                raise DiseaseEvidenceContractError(
                    f"AI/agent reviewer identifiers cannot confirm evidence {evidence_id!r}"
                )
            try:
                row["reviewed_at"] = normalize_utc_timestamp(row["reviewed_at"])
            except CurationSignatureError as exc:
                raise DiseaseEvidenceContractError(
                    f"Human-confirmed evidence {evidence_id!r} requires a valid UTC reviewed_at timestamp"
                ) from exc
        if "is_retracted" in raw and not isinstance(raw["is_retracted"], bool):
            raise DiseaseEvidenceContractError(f"Evidence {evidence_id!r} is_retracted must be boolean")
        if "target_specific_intervention" in raw and not isinstance(raw["target_specific_intervention"], bool):
            raise DiseaseEvidenceContractError(
                f"Evidence {evidence_id!r} target_specific_intervention must be boolean when supplied"
            )
        row["is_retracted"] = bool(raw.get("is_retracted", review_status == "RETRACTED"))
        normalized.append(row)

    return sorted(normalized, key=lambda item: item["evidence_id"])


def _record_is_retracted(record: Mapping[str, Any]) -> bool:
    return bool(record.get("is_retracted")) or record.get("review_status") in {"RETRACTED", "WITHDRAWN"}


def _record_is_unresolved(record: Mapping[str, Any]) -> bool:
    if _record_is_retracted(record) or record.get("review_status") == "HUMAN_REJECTED":
        return False
    if not record.get("target_identity_supported") or not record.get("ra_context_supported"):
        return True
    if record.get("document_level") in {"ABSTRACT", "UNKNOWN"} and record.get("review_status") != "HUMAN_CONFIRMED":
        return True
    if record.get("evidence_code") == "RA_MODEL_PERTURBATION" and not _has_known_model_material(record):
        return True
    if record.get("evidence_code") in D1_EVIDENCE_CODES | D2_EVIDENCE_CODES:
        if record.get("review_status") != "HUMAN_CONFIRMED":
            if not _is_positive_outcome(record):
                return True
            if record["evidence_code"] == "CLINICAL_TARGET" and not record.get("intervention_or_variant"):
                return True
            if record["evidence_code"] in {"RA_MODEL_PERTURBATION", "RA_HUMAN_PERTURBATION"} and not record.get(
                "intervention_or_variant"
            ):
                return True
            if record["evidence_code"] == "HUMAN_GENETIC_FUNCTIONAL" and not record.get(
                "gene_mapping_method"
            ):
                return True
            if record["evidence_code"] in {"CLINICAL_TARGET", "HUMAN_GENETIC_FUNCTIONAL", "RA_HUMAN_PERTURBATION"} and not _is_human_species(
                record["species"]
            ):
                return True
    return False


def _is_human_species(species: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", species.casefold())
    return normalized in {"9606", "homosapiens", "human"} or "homosapiens" in normalized


def _has_known_model_material(record: Mapping[str, Any]) -> bool:
    material = (record.get("model_or_patient_material") or "").strip().casefold()
    return material not in {"", "unknown", "not reported", "not stated", "n/a", "na"}


def _is_positive_outcome(record: Mapping[str, Any]) -> bool:
    direction = (record.get("direction") or "").strip().upper().replace(" ", "_")
    if not direction or direction in _NEGATIVE_DIRECTIONS:
        return False
    if direction not in _POSITIVE_DIRECTIONS:
        return False
    return bool(record.get("observed_outcome") and record.get("causal_claim_scope"))


def _has_functional_genetic_mapping(value: str | None) -> bool:
    if not value:
        return False
    normalized = value.casefold().replace("_", " ")
    if any(
        marker in normalized
        for marker in ("nearest", "reported gene", "proximity", "prediction", "predicted", "ld proxy")
    ):
        return False
    return any(marker in normalized for marker in _FUNCTIONAL_MAPPING_MARKERS) or bool(
        re.search(r"\bmr\b", normalized)
    )


def _is_target_specific_intervention(record: Mapping[str, Any]) -> bool:
    if record.get("target_specific_intervention") is True:
        return True
    intervention = (record.get("intervention_or_variant") or "").casefold()
    explicit_markers = (
        "target-specific",
        "target specific",
        "gene-specific",
        "gene specific",
        "knockdown of",
        "knockout of",
        "silencing of",
        "depletion of",
        "crispr-mediated",
        "crispr mediated",
        "sirna against",
        "shrna against",
        "selective inhibition of",
        "selective inhibitor of",
    )
    return any(marker in intervention for marker in explicit_markers)


def _is_d2_functional_perturbation(record: Mapping[str, Any]) -> bool:
    if record["evidence_code"] == "RA_MODEL_PERTURBATION":
        return bool(record.get("intervention_or_variant")) and _has_known_model_material(record)
    return (
        record["evidence_code"] == "RA_MECHANISM"
        and _is_target_specific_intervention(record)
        and _has_known_model_material(record)
    )


def _mechanism_scope_key(record: Mapping[str, Any]) -> str | None:
    raw_scope = record.get("causal_claim_scope")
    if not isinstance(raw_scope, str) or not raw_scope.strip():
        return None
    normalized_scope = " ".join(re.findall(r"[a-z0-9]+", raw_scope.casefold()))
    if not normalized_scope:
        return None
    return f"{record['disease_id']}::{normalized_scope}"


def _record_is_support_eligible(record: Mapping[str, Any]) -> bool:
    if _record_is_retracted(record) or record.get("review_status") == "HUMAN_REJECTED":
        return False
    if _record_is_unresolved(record):
        return False
    if not record.get("target_identity_supported") or not record.get("ra_context_supported"):
        return False
    if not _is_positive_outcome(record):
        return False
    if record["evidence_code"] == "HUMAN_GENETIC_FUNCTIONAL":
        if not _has_functional_genetic_mapping(record.get("gene_mapping_method")):
            return False
    if record["evidence_code"] in D1_EVIDENCE_CODES and not _is_human_species(record["species"]):
        return False
    if record["evidence_code"] == "CLINICAL_TARGET" and not record.get("intervention_or_variant"):
        return False
    if record["evidence_code"] in {"RA_MODEL_PERTURBATION", "RA_HUMAN_PERTURBATION"} and not record.get(
        "intervention_or_variant"
    ):
        return False
    return True


def _record_cluster_keys(record: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (key, str(record[key]))
        for key in DEDUPE_KEY_PRIORITY
        if record.get(key)
    )


def build_study_clusters(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate cross-database citations and linked cohorts into independent study clusters."""
    rows = normalize_disease_evidence(records)
    parent = list(range(len(rows)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            low, high = sorted((left_root, right_root))
            parent[high] = low

    key_owner: dict[tuple[str, str], int] = {}
    for index, row in enumerate(rows):
        for key in _record_cluster_keys(row):
            previous = key_owner.setdefault(key, index)
            union(index, previous)

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for index, row in enumerate(rows):
        grouped[find(index)].append(row)

    clusters: list[dict[str, Any]] = []
    for group in grouped.values():
        pmids = sorted({row["pmid"] for row in group if row.get("pmid")})
        dois = sorted({row["doi"] for row in group if row.get("doi")})
        study_ids = sorted({row["study_cluster_id"] for row in group if row.get("study_cluster_id")})
        study_id_counts = Counter(
            row["study_cluster_id"] for row in group if row.get("study_cluster_id")
        )
        shared_study_ids = sorted(
            study_id for study_id, count in study_id_counts.items() if count > 1
        )
        linked_cohort = len(pmids) > 1 and bool(shared_study_ids)
        if linked_cohort:
            cluster_key = f"STUDY_CLUSTER:{shared_study_ids[0]}"
        elif pmids:
            cluster_key = f"PMID:{pmids[0]}"
        elif dois:
            cluster_key = f"DOI:{dois[0]}"
        else:
            cluster_key = f"STUDY_CLUSTER:{study_ids[0]}"
        support_rows = [row for row in group if _record_is_support_eligible(row)]
        clusters.append(
            {
                "cluster_key": cluster_key,
                "evidence_ids": sorted(row["evidence_id"] for row in group),
                "source_record_ids": sorted(
                    {source_id for row in group for source_id in row["source_record_ids"]}
                ),
                "pmids": pmids,
                "dois": dois,
                "study_cluster_ids": study_ids,
                "linked_cohort": linked_cohort,
                "supporting_evidence_ids": sorted(row["evidence_id"] for row in support_rows),
                "supporting_evidence_codes": sorted({row["evidence_code"] for row in support_rows}),
            }
        )

    return sorted(clusters, key=lambda item: item["cluster_key"])


def annotate_study_clusters(records: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Attach deterministic independent-study cluster identity to each normalized evidence row."""
    rows = normalize_disease_evidence(records)
    cluster_by_evidence: dict[str, dict[str, Any]] = {}
    for cluster in build_study_clusters(rows):
        for evidence_id in cluster["evidence_ids"]:
            cluster_by_evidence[evidence_id] = cluster
    annotated: list[dict[str, Any]] = []
    for row in rows:
        cluster = cluster_by_evidence[row["evidence_id"]]
        item = dict(row)
        item["study_cluster_key"] = cluster["cluster_key"]
        item["linked_cohort"] = cluster["linked_cohort"]
        item["cluster_source_record_ids"] = cluster["source_record_ids"]
        item["cluster_evidence_ids"] = cluster["evidence_ids"]
        annotated.append(item)
    return annotated


def _evidence_hash(records: Sequence[Mapping[str, Any]]) -> str:
    stable_rows = sorted(annotate_study_clusters(records), key=lambda item: item["evidence_id"])
    return sha256_bytes(canonical_json_bytes(stable_rows))


def compute_evidence_hash(records: Iterable[Mapping[str, Any]]) -> str:
    """Compute the canonical hash used by curation decisions after schema and cluster normalization."""
    return _evidence_hash(normalize_disease_evidence(records))


def evaluate_provisional_disease_evidence(
    target_id: str,
    evidence_records: Iterable[Mapping[str, Any]],
    *,
    search_complete: bool,
    total_hits: int,
    reviewed_hits: int,
    evidence_sufficient_stop: bool = False,
    anchored_source_record_ids: Iterable[str] = (),
    reviewed_source_record_ids: Iterable[str] = (),
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a deterministic provisional S2 decision; never creates a human final approval."""

    if not isinstance(target_id, str) or not _TARGET_ID_RE.fullmatch(target_id.strip()):
        raise DiseaseEvidenceContractError("target_id must be a canonical UP:<accession> identifier")
    target_id = target_id.strip()
    if not isinstance(search_complete, bool) or not isinstance(evidence_sufficient_stop, bool):
        raise DiseaseEvidenceContractError("search_complete and evidence_sufficient_stop must be booleans")
    if type(total_hits) is not int or total_hits < 0:
        raise DiseaseEvidenceContractError("total_hits must be a non-negative integer")
    if type(reviewed_hits) is not int or reviewed_hits < 0 or reviewed_hits > total_hits:
        raise DiseaseEvidenceContractError("reviewed_hits must be between zero and total_hits")

    disease_cfg: Mapping[str, Any] = {}
    if config is not None:
        if not isinstance(config, Mapping):
            raise DiseaseEvidenceContractError("config must be a mapping")
        candidate = config.get("disease", config)
        if not isinstance(candidate, Mapping):
            raise DiseaseEvidenceContractError("config.disease must be a mapping")
        disease_cfg = candidate

    primary_disease_id = disease_cfg.get("primary_id")
    allowed_subtype_ids = disease_cfg.get("allowed_subtype_ids", ())
    if primary_disease_id is not None:
        if not isinstance(primary_disease_id, str) or not primary_disease_id.strip():
            raise DiseaseEvidenceContractError("disease.primary_id must be a non-empty string")
        if isinstance(allowed_subtype_ids, (str, bytes)) or not isinstance(allowed_subtype_ids, (list, tuple, set)):
            raise DiseaseEvidenceContractError("disease.allowed_subtype_ids must be an array of disease IDs")
        if any(not isinstance(item, str) or not item.strip() for item in allowed_subtype_ids):
            raise DiseaseEvidenceContractError("disease.allowed_subtype_ids must contain non-empty strings")
        allowed_disease_ids = {primary_disease_id.strip(), *(item.strip() for item in allowed_subtype_ids)}
    else:
        allowed_disease_ids = set()

    min_d2 = disease_cfg.get("min_independent_studies_d2", 2)
    if not isinstance(min_d2, int) or min_d2 < 2:
        raise DiseaseEvidenceContractError("min_independent_studies_d2 must be an integer >= 2")
    key_priority = tuple(disease_cfg.get("literature_dedup_key_priority", DEDUPE_KEY_PRIORITY))
    if key_priority != DEDUPE_KEY_PRIORITY:
        raise DiseaseEvidenceContractError(
            f"literature_dedup_key_priority is frozen as {list(DEDUPE_KEY_PRIORITY)!r}"
        )

    def normalize_source_ids(values: Iterable[str], field: str) -> set[str]:
        if isinstance(values, (str, bytes)):
            raise DiseaseEvidenceContractError(f"{field} must be an iterable of source-record IDs, not a string")
        normalized_ids: set[str] = set()
        try:
            iterator = iter(values)
        except TypeError as exc:
            raise DiseaseEvidenceContractError(f"{field} must be iterable") from exc
        for value in iterator:
            if not isinstance(value, str) or not value.strip():
                raise DiseaseEvidenceContractError(f"{field} must contain non-empty strings")
            normalized_ids.add(value.strip())
        return normalized_ids

    anchored_ids = normalize_source_ids(anchored_source_record_ids, "anchored_source_record_ids")
    reviewed_source_ids = normalize_source_ids(reviewed_source_record_ids, "reviewed_source_record_ids")
    missing_anchored_ids = anchored_ids.difference(reviewed_source_ids)

    rows = normalize_disease_evidence(evidence_records, target_id=target_id)
    if allowed_disease_ids:
        out_of_scope = sorted(
            {row["disease_id"] for row in rows if row["disease_id"] not in allowed_disease_ids}
        )
        if out_of_scope:
            raise DiseaseEvidenceContractError(
                f"Evidence for {target_id!r} contains disease IDs outside the frozen RA scope: "
                f"{', '.join(out_of_scope)}"
            )
    clusters = build_study_clusters(rows)
    support_by_cluster = {
        cluster["cluster_key"]: [
            row for row in rows if row["evidence_id"] in cluster["supporting_evidence_ids"]
        ]
        for cluster in clusters
        if cluster["supporting_evidence_ids"]
    }

    d1_rows = [
        row
        for row in rows
        if row["evidence_code"] in D1_EVIDENCE_CODES and _record_is_support_eligible(row)
    ]
    d1_clusters = {
        cluster_key
        for cluster_key, group_rows in support_by_cluster.items()
        if any(row["evidence_code"] in D1_EVIDENCE_CODES for row in group_rows)
    }

    d2_clusters_by_scope: dict[str, set[str]] = defaultdict(set)
    d2_rows_by_scope: dict[str, list[dict[str, Any]]] = defaultdict(list)
    d2_functional_scopes: set[str] = set()
    for cluster_key, group_rows in support_by_cluster.items():
        for row in group_rows:
            if row["evidence_code"] not in D2_EVIDENCE_CODES:
                continue
            mechanism_scope = _mechanism_scope_key(row)
            if mechanism_scope is None:
                continue
            d2_clusters_by_scope[mechanism_scope].add(cluster_key)
            d2_rows_by_scope[mechanism_scope].append(row)
            if _is_d2_functional_perturbation(row):
                d2_functional_scopes.add(mechanism_scope)

    qualifying_d2_scopes = sorted(
        (
            scope
            for scope, cluster_keys in d2_clusters_by_scope.items()
            if len(cluster_keys) >= min_d2 and scope in d2_functional_scopes
        ),
        key=lambda scope: (-len(d2_clusters_by_scope[scope]), scope),
    )

    if d1_rows:
        disease_grade: str | None = "D1"
        independent_study_count = len(d1_clusters)
        supporting_rows = d1_rows
        matched_rules = sorted(
            {f"D1_{row['evidence_code']}" for row in d1_rows}
        )
    elif qualifying_d2_scopes:
        selected_scope = qualifying_d2_scopes[0]
        disease_grade = "D2"
        independent_study_count = len(d2_clusters_by_scope[selected_scope])
        supporting_rows = d2_rows_by_scope[selected_scope]
        matched_rules = [
            "D2_TWO_INDEPENDENT_STUDY_CLUSTERS",
            "D2_SAME_CAUSAL_CLAIM_SCOPE",
            "D2_REQUIRES_RA_MODEL_PERTURBATION",
        ]
    else:
        disease_grade = None
        independent_study_count = max(
            (len(cluster_keys) for cluster_keys in d2_clusters_by_scope.values()),
            default=len(d1_clusters),
        )
        supporting_rows = []
        matched_rules = []

    has_support = disease_grade in {"D1", "D2"}
    if evidence_sufficient_stop and not has_support:
        raise DiseaseEvidenceContractError(
            "evidence_sufficient_stop cannot be true without qualifying D1 or D2 evidence"
        )

    anchored_sources_reviewed = not missing_anchored_ids
    scope_review_complete = search_complete and anchored_sources_reviewed and (
        reviewed_hits >= total_hits or (evidence_sufficient_stop and has_support)
    )
    unresolved = any(_record_is_unresolved(row) for row in rows)
    contradictory_notes = [
        f"{row['evidence_id']} lists contradictory evidence: {', '.join(row['contradictory_evidence_ids'])}"
        for row in rows
        if row["contradictory_evidence_ids"]
    ]
    contradictory_notes.extend(
        f"{row['evidence_id']} reports a negative or non-supportive outcome ({row['direction']})"
        for row in rows
        if (row.get("direction") or "").strip().upper().replace(" ", "_") in _NEGATIVE_DIRECTIONS
    )

    if not scope_review_complete:
        stage_status = "PENDING_REVIEW"
        primary_reason_code = "SEARCH_SCOPE_INCOMPLETE"
        disease_grade = None
        provisional_pass = False
        final_review_status = "PENDING_HUMAN_FINAL_REVIEW"
        matched_rules = []
        supporting_rows = []
    elif unresolved:
        stage_status = "PENDING_REVIEW"
        primary_reason_code = "EVIDENCE_REVIEW_PENDING"
        disease_grade = None
        provisional_pass = False
        final_review_status = "PENDING_HUMAN_FINAL_REVIEW"
        matched_rules = []
        supporting_rows = []
    elif has_support:
        stage_status = "PASS"
        primary_reason_code = None
        provisional_pass = True
        final_review_status = "PENDING_HUMAN_FINAL_REVIEW"
    else:
        stage_status = "FAIL"
        primary_reason_code = "RA_EVIDENCE_INSUFFICIENT"
        disease_grade = "D3"
        provisional_pass = False
        final_review_status = "NOT_REQUIRED"
        matched_rules = ["D3_ONLY_INDIRECT_OR_NO_QUALIFYING_EVIDENCE"]

    return {
        "target_id": target_id,
        "disease_grade": disease_grade,
        "provisional_pass": provisional_pass,
        "final_review_status": final_review_status,
        "independent_study_count": independent_study_count,
        "matched_rules": matched_rules,
        "supporting_evidence_ids": sorted(row["evidence_id"] for row in supporting_rows),
        "contradictory_notes": sorted(contradictory_notes),
        "stage_status": stage_status,
        "primary_reason_code": primary_reason_code,
        "evidence_hash": _evidence_hash(rows),
        "search_complete": search_complete,
        "total_hits": total_hits,
        "reviewed_hits": reviewed_hits,
        "evidence_sufficient_stop": evidence_sufficient_stop,
        "anchored_source_record_ids": sorted(anchored_ids),
        "reviewed_source_record_ids": sorted(reviewed_source_ids),
        "missing_anchored_source_record_ids": sorted(missing_anchored_ids),
    }


def evaluate_s2_candidates(
    candidates: Iterable[Mapping[str, Any]],
    disease_evidence: Iterable[Mapping[str, Any]],
    *,
    search_status_by_target: Mapping[str, Mapping[str, Any]] | None = None,
    config: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate S2 for S1-PASS human targets only; absent search proof remains pending."""
    if not isinstance(config, Mapping):
        raise DiseaseEvidenceContractError("evaluate_s2_candidates requires the frozen selection config")
    disease_cfg = config.get("disease")
    if not isinstance(disease_cfg, Mapping) or not isinstance(disease_cfg.get("primary_id"), str):
        raise DiseaseEvidenceContractError("selection config must include disease.primary_id")
    candidate_rows = validate_s1_candidates(candidates)
    candidate_ids = {row["target_id"] for row in candidate_rows}
    evidence_rows = normalize_disease_evidence(disease_evidence)
    unknown_targets = sorted({row["target_id"] for row in evidence_rows}.difference(candidate_ids))
    if unknown_targets:
        raise DiseaseEvidenceContractError(
            f"Disease evidence references targets not present in S1 PASS candidates: {', '.join(unknown_targets)}"
        )
    evidence_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence_rows:
        evidence_by_target[row["target_id"]].append(row)

    statuses = search_status_by_target or {}
    unknown_status_targets = sorted(set(statuses).difference(candidate_ids))
    if unknown_status_targets:
        raise DiseaseEvidenceContractError(
            f"Search status references targets not present in S1 PASS candidates: {', '.join(unknown_status_targets)}"
        )
    decisions: list[dict[str, Any]] = []
    for target_id in sorted(candidate_ids):
        status = statuses.get(target_id, {})
        if not isinstance(status, Mapping):
            raise DiseaseEvidenceContractError(f"Search status for {target_id!r} must be a mapping")
        search_complete = status.get("search_complete", False)
        evidence_sufficient_stop = status.get("evidence_sufficient_stop", False)
        total_hits = status.get("total_hits", 0)
        reviewed_hits = status.get("reviewed_hits", 0)
        if not isinstance(search_complete, bool) or not isinstance(evidence_sufficient_stop, bool):
            raise DiseaseEvidenceContractError(
                f"Search status booleans for {target_id!r} must be actual booleans"
            )
        if type(total_hits) is not int or type(reviewed_hits) is not int:
            raise DiseaseEvidenceContractError(
                f"Search hit counts for {target_id!r} must be integers"
            )
        decisions.append(
            evaluate_provisional_disease_evidence(
                target_id,
                evidence_by_target.get(target_id, []),
                search_complete=search_complete,
                total_hits=total_hits,
                reviewed_hits=reviewed_hits,
                evidence_sufficient_stop=evidence_sufficient_stop,
                anchored_source_record_ids=status.get("anchored_source_record_ids", ()),
                reviewed_source_record_ids=status.get("reviewed_source_record_ids", ()),
                config=config,
            )
        )
    return decisions

def build_literature_query(
    approved_symbol: str,
    *,
    verified_protein_full_name: str | None = None,
    explicit_aliases: Iterable[str] = (),
    approved_ra_synonyms: Iterable[str] = ("rheumatoid arthritis",),
) -> str:
    """Build the frozen RA-plus-target query; reject bare RA and extremely short aliases."""
    if not isinstance(approved_symbol, str):
        raise DiseaseEvidenceContractError("approved_symbol must be a string")
    if isinstance(explicit_aliases, (str, bytes)):
        raise DiseaseEvidenceContractError("explicit_aliases must be an iterable of complete terms, not a string")
    if isinstance(approved_ra_synonyms, (str, bytes)):
        raise DiseaseEvidenceContractError("approved_ra_synonyms must be an iterable of complete terms, not a string")
    target_terms: list[str] = []
    for raw in (approved_symbol, verified_protein_full_name, *tuple(explicit_aliases)):
        if raw is None:
            continue
        if not isinstance(raw, str):
            raise DiseaseEvidenceContractError("Target query terms must be strings or null")
        term = raw.strip()
        if not term:
            continue
        if term.casefold() == "ra" or (len(term) <= 2 and not any(char.isspace() for char in term)):
            raise DiseaseEvidenceContractError(
                f"Refusing bare or extremely short ambiguous target term {term!r}"
            )
        if term.casefold() not in {item.casefold() for item in target_terms}:
            target_terms.append(term)
    if not target_terms:
        raise DiseaseEvidenceContractError("At least one approved target term is required")

    disease_terms: list[str] = []
    for raw in approved_ra_synonyms:
        if not isinstance(raw, str):
            raise DiseaseEvidenceContractError("Approved RA synonyms must be strings")
        term = raw.strip()
        if not term or term.casefold() == "ra" or len(term) < 4:
            raise DiseaseEvidenceContractError(f"Invalid or overly broad RA synonym {raw!r}")
        if term.casefold() not in {item.casefold() for item in disease_terms}:
            disease_terms.append(term)
    if not disease_terms:
        raise DiseaseEvidenceContractError("At least one approved RA disease synonym is required")

    def quote(term: str) -> str:
        return '"' + term.replace('"', '\\"') + '"'

    disease_expr = " OR ".join(quote(term) for term in disease_terms)
    target_expr = " OR ".join(quote(term) for term in target_terms)
    return f"({disease_expr}) AND ({target_expr})"


def sort_literature_hits(hits: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Sort by publication date descending, then PMID ascending, with stable final tie-breaks."""
    rows: list[dict[str, Any]] = []
    for hit in hits:
        if not isinstance(hit, Mapping):
            raise DiseaseEvidenceContractError("Every literature hit must be a mapping")
        rows.append(dict(hit))

    def sort_key(row: Mapping[str, Any]) -> tuple[int, int, str, str]:
        raw_date = row.get("publication_date")
        ordinal = 0
        has_date = 0
        if raw_date:
            try:
                ordinal = date.fromisoformat(str(raw_date)).toordinal()
                has_date = 1
            except ValueError as exc:
                raise DiseaseEvidenceContractError(
                    f"Invalid publication_date in literature hit: {raw_date!r}"
                ) from exc
        pmid = str(row.get("pmid") or "")
        evidence_id = str(row.get("evidence_id") or row.get("source_record_id") or "")
        return (-has_date, -ordinal, pmid, evidence_id)

    return sorted(rows, key=sort_key)


def build_literature_batches(
    hits: Iterable[Mapping[str, Any]],
    *,
    batch_size: int | None = None,
    evidence_sufficient_stop_at: int | None = None,
    anchored_source_record_ids: Iterable[str] = (),
    config: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Create stable, explicit literature batches and record the first sufficient-stop boundary."""
    if batch_size is None:
        disease_cfg = config.get("disease", config) if isinstance(config, Mapping) else {}
        batch_size = disease_cfg.get("literature_review_batch_size", 30) if isinstance(disease_cfg, Mapping) else 30
    if type(batch_size) is not int or batch_size <= 0:
        raise DiseaseEvidenceContractError("batch_size must be a positive integer")
    ordered = sort_literature_hits(hits)
    if evidence_sufficient_stop_at is not None and (
        type(evidence_sufficient_stop_at) is not int
        or not (1 <= evidence_sufficient_stop_at <= len(ordered))
    ):
        raise DiseaseEvidenceContractError(
            "evidence_sufficient_stop_at must identify a 1-based hit in the supplied result set"
        )

    anchored_values = anchored_source_record_ids
    if isinstance(anchored_values, (str, bytes)):
        raise DiseaseEvidenceContractError("anchored_source_record_ids must be an iterable, not a string")
    anchored_ids = set()
    for value in anchored_values:
        if not isinstance(value, str) or not value.strip():
            raise DiseaseEvidenceContractError("anchored_source_record_ids must contain non-empty strings")
        anchored_ids.add(value.strip())

    found_anchored_ids: set[str] = set()
    for hit in ordered:
        raw_ids = hit.get("source_record_ids", [])
        if isinstance(raw_ids, str):
            raw_ids = [raw_ids]
        if not isinstance(raw_ids, (list, tuple, set)):
            raise DiseaseEvidenceContractError("Literature hit source_record_ids must be an array")
        if any(not isinstance(value, str) or not value.strip() for value in raw_ids):
            raise DiseaseEvidenceContractError("Literature hit source_record_ids must contain non-empty strings")
        hit_ids = {value.strip() for value in raw_ids}
        source_record_id = hit.get("source_record_id")
        if isinstance(source_record_id, str) and source_record_id.strip():
            hit_ids.add(source_record_id.strip())
        hit["database_anchored"] = bool(hit_ids.intersection(anchored_ids))
        found_anchored_ids.update(hit_ids.intersection(anchored_ids))

    missing_anchored_ids = anchored_ids.difference(found_anchored_ids)
    if missing_anchored_ids:
        raise DiseaseEvidenceContractError(
            f"Anchored source records are absent from literature hits: {', '.join(sorted(missing_anchored_ids))}"
        )

    last_anchored_position = max(
        (index for index, hit in enumerate(ordered, start=1) if hit["database_anchored"]),
        default=0,
    )
    effective_stop_at = evidence_sufficient_stop_at
    if effective_stop_at is not None and last_anchored_position:
        effective_stop_at = max(effective_stop_at, last_anchored_position)

    batches: list[dict[str, Any]] = []
    for start in range(0, len(ordered), batch_size):
        batch_end = min(start + batch_size, len(ordered))
        stop = effective_stop_at is not None and effective_stop_at <= batch_end
        end = effective_stop_at if stop else batch_end
        batches.append(
            {
                "batch_number": len(batches) + 1,
                "start_hit_1based": start + 1,
                "end_hit_1based": end,
                "hits": ordered[start:end],
                "evidence_sufficient_stop": stop,
                "next_batch_required": not stop and end < len(ordered),
                "all_database_anchored_sources_reviewed": last_anchored_position <= end,
            }
        )
        if stop:
            break
    return batches


def _write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(canonical_json_bytes(dict(row)).decode("utf-8"))
            handle.write("\n")
    temporary.replace(path)


def write_disease_evidence_outputs(
    output_dir: str | Path,
    disease_evidence: Iterable[Mapping[str, Any]],
    disease_decisions: Iterable[Mapping[str, Any]],
) -> dict[str, Path]:
    """Write the normalized, cluster-annotated S2 ledger and one decision row per target."""
    root = ensure_writable_runtime_dir(output_dir)
    evidence_rows = annotate_study_clusters(disease_evidence)
    decision_rows = sorted(
        (dict(row) for row in disease_decisions), key=lambda item: str(item.get("target_id", ""))
    )
    if any(not isinstance(row.get("target_id"), str) or not row["target_id"] for row in decision_rows):
        raise DiseaseEvidenceContractError("Every disease decision requires a non-empty target_id")
    if len({row["target_id"] for row in decision_rows}) != len(decision_rows):
        raise DiseaseEvidenceContractError("disease_decisions must contain one row per target_id")

    evidence_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence_rows:
        evidence_by_target[row["target_id"]].append(row)
    orphan_evidence_targets = sorted(set(evidence_by_target).difference(row["target_id"] for row in decision_rows))
    if orphan_evidence_targets:
        raise DiseaseEvidenceContractError(
            f"Disease evidence has no target-level decision for: {', '.join(orphan_evidence_targets)}"
        )
    for decision in decision_rows:
        expected_hash = _evidence_hash(evidence_by_target.get(decision["target_id"], []))
        if decision.get("evidence_hash") != expected_hash:
            raise DiseaseEvidenceContractError(
                f"Decision evidence_hash mismatch for {decision['target_id']!r}"
            )

    evidence_path = root / "disease_evidence.jsonl"
    decisions_path = root / "disease_decisions.jsonl"
    _write_jsonl(evidence_path, evidence_rows)
    _write_jsonl(decisions_path, decision_rows)
    return {"disease_evidence": evidence_path, "disease_decisions": decisions_path}


def _read_jsonl(source: str | Path | Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(source, (str, Path)):
        rows: list[dict[str, Any]] = []
        with Path(source).open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise DiseaseEvidenceContractError(
                        f"Invalid JSONL at {source}:{line_number}: {exc}"
                    ) from exc
                if not isinstance(item, dict):
                    raise DiseaseEvidenceContractError(
                        f"JSONL row at {source}:{line_number} must be an object"
                    )
                rows.append(item)
        return rows
    return [dict(item) for item in source]


def export_human_review_queues(
    disease_decisions: Iterable[Mapping[str, Any]],
    disease_evidence: Iterable[Mapping[str, Any]],
    *,
    shortlist_target_ids: Iterable[str],
    output_dir: str | Path | None = None,
    seed: int = 20261211,
    max_per_exclusion_stratum: int = 10,
) -> dict[str, list[dict[str, Any]]]:
    """Export 100% shortlist review and seeded per-stratum exclusion audit queues."""
    if seed != 20261211:
        raise DiseaseEvidenceContractError("S2 exclusion-audit seed is frozen at 20261211")
    if max_per_exclusion_stratum != 10:
        raise DiseaseEvidenceContractError("S2 exclusion audit is frozen at a maximum of 10 per stratum")

    decisions = _read_jsonl(disease_decisions)
    evidence = normalize_disease_evidence(disease_evidence)
    if any(not isinstance(item.get("target_id"), str) or not item["target_id"].strip() for item in decisions):
        raise DiseaseEvidenceContractError("Every disease decision requires a non-empty target_id")
    decision_by_target = {str(item["target_id"]): item for item in decisions}
    if len(decision_by_target) != len(decisions):
        raise DiseaseEvidenceContractError("Duplicate target_id in disease_decisions")
    evidence_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence:
        evidence_by_target[row["target_id"]].append(row)

    for target_id, decision in decision_by_target.items():
        current_hash = _evidence_hash(evidence_by_target.get(target_id, []))
        if decision.get("evidence_hash") != current_hash:
            raise DiseaseEvidenceContractError(
                f"Disease decision evidence_hash does not match current evidence for {target_id!r}"
            )

    shortlist_values = list(shortlist_target_ids)
    if any(not isinstance(target_id, str) or not target_id.strip() for target_id in shortlist_values):
        raise DiseaseEvidenceContractError("shortlist_target_ids must contain non-empty strings")
    shortlist = sorted({target_id.strip() for target_id in shortlist_values})
    if len(shortlist) != len(shortlist_values):
        raise DiseaseEvidenceContractError("shortlist_target_ids must not contain duplicates")
    shortlist_rows: list[dict[str, Any]] = []
    for target_id in shortlist:
        decision = decision_by_target.get(target_id)
        if decision is None:
            raise DiseaseEvidenceContractError(f"Shortlist target {target_id!r} has no disease decision")
        if decision.get("provisional_pass") is not True or decision.get("disease_grade") not in {"D1", "D2"}:
            raise DiseaseEvidenceContractError(
                f"Shortlist target {target_id!r} is not a provisional D1/D2 pass"
            )
        rows = evidence_by_target.get(target_id, [])
        current_hash = _evidence_hash(rows)
        if decision.get("evidence_hash") != current_hash:
            raise DiseaseEvidenceContractError(
                f"Shortlist target {target_id!r} evidence_hash does not match current evidence"
            )
        shortlist_rows.append(
            {
                "target_id": target_id,
                "disease_grade": decision["disease_grade"],
                "evidence_ids": sorted(row["evidence_id"] for row in rows),
                "supporting_evidence_ids": sorted(decision.get("supporting_evidence_ids", [])),
                "evidence_hash": current_hash,
                "review_required": True,
                "review_scope": "100_PERCENT_SHORTLIST_FINAL_REVIEW",
                "review_status": "PENDING_HUMAN_FINAL_REVIEW",
            }
        )

    excluded_by_stratum: dict[str, list[dict[str, Any]]] = defaultdict(list)
    shortlist_set = set(shortlist)
    for target_id, decision in decision_by_target.items():
        if target_id in shortlist_set:
            continue
        default_stratum = (
            "S2_DISEASE_EVIDENCE"
            if decision.get("stage_status") in {"FAIL", "PENDING_REVIEW", "BLOCKED_TECHNICAL"}
            else "S3A_SHORTLIST_NOT_SELECTED"
        )
        stratum = str(decision.get("failure_stage") or default_stratum)
        excluded_by_stratum[stratum].append(decision)

    exclusion_rows: list[dict[str, Any]] = []
    for stratum in sorted(excluded_by_stratum):
        candidates = excluded_by_stratum[stratum]
        candidates.sort(
            key=lambda item: hashlib.sha256(
                f"{seed}\0{stratum}\0{item['target_id']}".encode("utf-8")
            ).hexdigest()
        )
        for item in candidates[:max_per_exclusion_stratum]:
            exclusion_rows.append(
                {
                    "target_id": item["target_id"],
                    "failure_stage": stratum,
                    "stage_status": item.get("stage_status"),
                    "primary_reason_code": item.get("primary_reason_code"),
                    "disease_grade": item.get("disease_grade"),
                    "evidence_ids": sorted(
                        row["evidence_id"] for row in evidence_by_target.get(item["target_id"], [])
                    ),
                    "evidence_hash": item.get("evidence_hash"),
                    "audit_sample_seed": seed,
                }
            )

    if output_dir is not None:
        root = ensure_writable_runtime_dir(output_dir)
        _write_jsonl(root / "review_queues" / "s2_shortlist_100pct_review.jsonl", shortlist_rows)
        _write_jsonl(root / "review_queues" / "s2_exclusion_audit_seed20261211.jsonl", exclusion_rows)

    return {
        "s2_shortlist_100pct_review": shortlist_rows,
        "s2_exclusion_audit_seed20261211": exclusion_rows,
    }

def apply_human_final_reviews(
    disease_evidence: Iterable[Mapping[str, Any]],
    provisional_decisions: Iterable[Mapping[str, Any]],
    curation_decisions: str | Path | Iterable[Mapping[str, Any]],
    *,
    shortlist_target_ids: Iterable[str],
    approved_human_reviewer_ids: Iterable[str],
    config: Mapping[str, Any],
    exclusion_audit_target_ids: Iterable[str] = (),
) -> dict[str, list[dict[str, Any]]]:
    """Apply signed human final decisions; every shortlisted target must have one target-level review."""
    if not isinstance(config, Mapping):
        raise DiseaseEvidenceContractError("apply_human_final_reviews requires the frozen selection config")
    disease_cfg = config.get("disease")
    if not isinstance(disease_cfg, Mapping) or not isinstance(disease_cfg.get("primary_id"), str):
        raise DiseaseEvidenceContractError("selection config must include disease.primary_id")
    evidence = normalize_disease_evidence(disease_evidence)
    decisions = _read_jsonl(provisional_decisions)
    curation_rows = _read_jsonl(curation_decisions)
    decision_by_target = {str(item.get("target_id", "")): item for item in decisions}
    if len(decision_by_target) != len(decisions):
        raise DiseaseEvidenceContractError("Duplicate target_id in provisional disease decisions")

    evidence_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    evidence_by_id: dict[str, dict[str, Any]] = {}
    for row in evidence:
        evidence_by_target[row["target_id"]].append(row)
        if row["evidence_id"] in evidence_by_id:
            raise DiseaseEvidenceContractError(f"Duplicate evidence_id {row['evidence_id']!r}")
        evidence_by_id[row["evidence_id"]] = row

    shortlist_values = list(shortlist_target_ids)
    if any(not isinstance(item, str) or not item.strip() for item in shortlist_values):
        raise DiseaseEvidenceContractError("shortlist_target_ids must contain non-empty strings")
    shortlist = sorted(set(item.strip() for item in shortlist_values))
    if len(shortlist) != len(shortlist_values):
        raise DiseaseEvidenceContractError("shortlist_target_ids must not contain duplicates")
    if isinstance(exclusion_audit_target_ids, (str, bytes)):
        raise DiseaseEvidenceContractError("exclusion_audit_target_ids must be an iterable, not a string")
    audit_values = list(exclusion_audit_target_ids)
    if any(not isinstance(item, str) or not item.strip() for item in audit_values):
        raise DiseaseEvidenceContractError("exclusion_audit_target_ids must contain non-empty strings")
    audit_targets = sorted(set(item.strip() for item in audit_values))
    if len(audit_targets) != len(audit_values):
        raise DiseaseEvidenceContractError("exclusion_audit_target_ids must not contain duplicates")
    if set(shortlist).intersection(audit_targets):
        raise DiseaseEvidenceContractError("shortlist and exclusion-audit target IDs must be disjoint")
    unknown_audit_targets = sorted(set(audit_targets).difference(decision_by_target))
    if unknown_audit_targets:
        raise DiseaseEvidenceContractError(
            f"Exclusion-audit targets have no disease decision: {', '.join(unknown_audit_targets)}"
        )

    expected_hashes: dict[tuple[str, str | None], str] = {}
    for target_id, provisional in decision_by_target.items():
        rows = evidence_by_target.get(target_id, [])
        expected_hash = _evidence_hash(rows)
        if provisional.get("evidence_hash") != expected_hash:
            raise DiseaseEvidenceContractError(
                f"Provisional decision evidence_hash is stale for {target_id!r}"
            )
        expected_hashes[(target_id, None)] = expected_hash
        for row in rows:
            expected_hashes[(target_id, row["evidence_id"])] = _evidence_hash([row])

    validated = validate_curation_decisions(
        curation_rows,
        expected_evidence_hashes=expected_hashes,
        approved_human_reviewer_ids=approved_human_reviewer_ids,
    )
    target_reviews: dict[str, dict[str, Any]] = {}
    evidence_reviews: dict[str, dict[str, Any]] = {}
    for review in validated:
        target_id = review["target_id"]
        if review["evidence_id"] is None:
            if target_id in target_reviews:
                raise CurationSignatureError(f"Duplicate target-level final review for {target_id!r}")
            target_reviews[target_id] = review
        else:
            evidence_id = review["evidence_id"]
            if evidence_id in evidence_reviews:
                raise CurationSignatureError(f"Duplicate evidence-level review for {evidence_id!r}")
            if evidence_by_id[evidence_id]["target_id"] != target_id:
                raise CurationSignatureError(
                    f"Evidence-level review {evidence_id!r} is bound to the wrong target"
                )
            evidence_reviews[evidence_id] = review

    missing_reviews = sorted(set(shortlist).difference(target_reviews))
    if missing_reviews:
        raise CurationSignatureError(
            f"100% shortlist review is incomplete; missing target-level decisions: {', '.join(missing_reviews)}"
        )
    missing_audit_reviews = sorted(set(audit_targets).difference(target_reviews))
    if missing_audit_reviews:
        raise CurationSignatureError(
            f"Exclusion-audit review is incomplete; missing target-level decisions: {', '.join(missing_audit_reviews)}"
        )
    allowed_review_targets = set(shortlist).union(audit_targets)
    unexpected_reviews = sorted(set(target_reviews).difference(allowed_review_targets))
    if unexpected_reviews:
        raise CurationSignatureError(
            f"Target-level reviews are outside the shortlist and exclusion-audit sample: {', '.join(unexpected_reviews)}"
        )
    unexpected_evidence_reviews = sorted(
        {row["target_id"] for row in evidence_reviews.values()}.difference(allowed_review_targets)
    )
    if unexpected_evidence_reviews:
        raise CurationSignatureError(
            f"Evidence-level reviews are outside the shortlist and exclusion-audit sample: {', '.join(unexpected_evidence_reviews)}"
        )

    for evidence_id, review in evidence_reviews.items():
        row = evidence_by_id[evidence_id]
        if review["decision"] == "APPROVE":
            row["review_status"] = "HUMAN_CONFIRMED"
        elif review["decision"] == "REJECT":
            row["review_status"] = "HUMAN_REJECTED"
        else:
            row["review_status"] = "PENDING_HUMAN_REVIEW"
        row["reviewer_id"] = review["reviewer_id"]
        row["reviewed_at"] = review["reviewed_at"]
        row["review_reason"] = review["review_reason"]

    final_by_target: dict[str, dict[str, Any]] = {
        target_id: dict(decision) for target_id, decision in decision_by_target.items()
    }
    for target_id in audit_targets:
        review = target_reviews[target_id]
        final = final_by_target[target_id]
        if review["decision"] == "APPROVE":
            audit_support_ids = review.get("supporting_evidence_ids", [])
            available_ids = {row["evidence_id"] for row in evidence_by_target.get(target_id, [])}
            if not audit_support_ids or not set(audit_support_ids).issubset(available_ids):
                raise CurationSignatureError(
                    f"Exclusion-audit approval for {target_id!r} must cite evidence IDs from its evidence ledger"
                )
            audit_status = "AUDIT_APPROVED_REQUIRES_REASSESSMENT"
        elif review["decision"] == "REJECT":
            audit_support_ids = []
            audit_status = "EXCLUSION_CONFIRMED"
        else:
            audit_support_ids = []
            audit_status = "AUDIT_PENDING_MORE_EVIDENCE"
        final["audit_review_id"] = review["decision_id"]
        final["audit_review_decision"] = review["decision"]
        final["audit_review_status"] = audit_status
        final["audit_review_reviewer_id"] = review["reviewer_id"]
        final["audit_reviewed_at"] = review["reviewed_at"]
        final["audit_review_reason"] = review["review_reason"]
        final["audit_reviewed_evidence_hash"] = review["evidence_hash"]
        final["audit_supporting_evidence_ids"] = sorted(audit_support_ids)

    for target_id in shortlist:
        provisional = decision_by_target.get(target_id)
        if provisional is None:
            raise DiseaseEvidenceContractError(
                f"Shortlist target {target_id!r} has no provisional disease decision"
            )
        if provisional.get("provisional_pass") is not True or provisional.get("disease_grade") not in {"D1", "D2"}:
            raise DiseaseEvidenceContractError(
                f"Target {target_id!r} was shortlisted without a provisional D1/D2 pass"
            )
        review = target_reviews[target_id]
        final = final_by_target[target_id]
        final["final_review_id"] = review["decision_id"]
        final["reviewer_id"] = review["reviewer_id"]
        final["reviewed_at"] = review["reviewed_at"]
        final["review_reason"] = review["review_reason"]
        final["reviewed_evidence_hash"] = review["evidence_hash"]

        if review["decision"] == "APPROVE":
            support_ids = review.get("supporting_evidence_ids", [])
            provisional_support = set(provisional.get("supporting_evidence_ids", []))
            if not support_ids or not set(support_ids).issubset(provisional_support):
                raise CurationSignatureError(
                    f"Human approval for {target_id!r} must select evidence from the provisional supporting set"
                )
            if any(
                evidence_reviews.get(evidence_id, {}).get("decision") in {"REJECT", "REQUEST_MORE_EVIDENCE"}
                for evidence_id in support_ids
            ):
                raise CurationSignatureError(
                    f"Target-level approval for {target_id!r} conflicts with an evidence-level non-approval"
                )
            selected_rows: list[dict[str, Any]] = []
            for evidence_id in support_ids:
                row = evidence_by_id[evidence_id]
                row["review_status"] = "HUMAN_CONFIRMED"
                row["reviewer_id"] = review["reviewer_id"]
                row["reviewed_at"] = review["reviewed_at"]
                row["review_reason"] = review["review_reason"]
                selected_rows.append(row)
            rechecked = evaluate_provisional_disease_evidence(
                target_id,
                selected_rows,
                search_complete=True,
                total_hits=len(selected_rows),
                reviewed_hits=len(selected_rows),
                config=config,
            )
            if rechecked["disease_grade"] not in {"D1", "D2"} or not rechecked["provisional_pass"]:
                raise CurationSignatureError(
                    f"Human-approved evidence for {target_id!r} no longer satisfies D1/D2 rules"
                )
            final["disease_grade"] = rechecked["disease_grade"]
            final["independent_study_count"] = rechecked["independent_study_count"]
            final["matched_rules"] = rechecked["matched_rules"]
            final["contradictory_notes"] = rechecked["contradictory_notes"]
            final["stage_status"] = "PASS"
            final["primary_reason_code"] = None
            final["provisional_pass"] = True
            final["final_review_status"] = "FINAL_APPROVED"
            final["supporting_evidence_ids"] = sorted(support_ids)
        elif review["decision"] == "REJECT":
            final["disease_grade"] = None
            final["stage_status"] = "FAIL"
            final["primary_reason_code"] = "RA_EVIDENCE_INSUFFICIENT"
            final["final_review_status"] = "FINAL_REJECTED"
        else:
            final["disease_grade"] = None
            final["stage_status"] = "PENDING_REVIEW"
            final["primary_reason_code"] = "EVIDENCE_REVIEW_PENDING"
            final["final_review_status"] = "PENDING_MORE_EVIDENCE"

        final["evidence_hash"] = _evidence_hash(evidence_by_target.get(target_id, []))

    return {
        "disease_evidence": annotate_study_clusters(evidence),
        "disease_decisions": sorted(final_by_target.values(), key=lambda row: row["target_id"]),
    }


__all__ = [
    "DEDUPE_KEY_PRIORITY",
    "D1_EVIDENCE_CODES",
    "D2_EVIDENCE_CODES",
    "DiseaseEvidenceContractError",
    "EVIDENCE_CODES",
    "annotate_study_clusters",
    "apply_human_final_reviews",
    "build_literature_batches",
    "build_literature_query",
    "build_study_clusters",
    "compute_evidence_hash",
    "evaluate_provisional_disease_evidence",
    "evaluate_s2_candidates",
    "export_human_review_queues",
    "normalize_disease_evidence",
    "read_s1_candidates_tsv",
    "sort_literature_hits",
    "write_disease_evidence_outputs",
    "validate_s1_candidates",
]
