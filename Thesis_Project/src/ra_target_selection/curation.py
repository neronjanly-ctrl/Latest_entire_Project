"""Generic human-curation attestation and evidence-hash binding (A3; reused by A5/A6)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from common.hashing import ContractError, canonical_json_bytes, sha256_bytes


class CurationSignatureError(ContractError):
    """Raised when a curation decision is unsigned, stale, duplicated, or not human-authorized."""

    exit_code = 2


_ALLOWED_DECISIONS = frozenset({"APPROVE", "REJECT", "REQUEST_MORE_EVIDENCE"})
_REQUIRED_FIELDS = frozenset(
    {
        "decision_id",
        "target_id",
        "evidence_id",
        "evidence_hash",
        "decision",
        "reviewer_id",
        "reviewer_profile",
        "reviewed_at",
        "review_reason",
        "signature_hash",
    }
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_AI_REVIEWER_MARKERS = re.compile(
    r"(?:^|[^a-z0-9])(ai|codex|antigravity|gemini|gpt(?:[-_ ]?\d|$)|chatgpt|openai|llm|claude|cursor|agent|assistant|bot|model)(?:$|[^a-z0-9])",
    re.IGNORECASE,
)


def is_ai_reviewer_id(reviewer_id: str) -> bool:
    """Return whether a reviewer identifier names an AI, agent, or assistant."""
    return bool(_AI_REVIEWER_MARKERS.search(reviewer_id))


def _signature_payload(decision: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in decision.items() if key != "signature_hash"}


def compute_curation_signature_hash(decision: Mapping[str, Any]) -> str:
    """Return a tamper-evident SHA-256 seal over a curation decision payload.

    This checksum protects record integrity; it is not a cryptographic identity signature.
    Human authorization is separately enforced against the caller-supplied reviewer registry.
    """
    try:
        return sha256_bytes(canonical_json_bytes(_signature_payload(decision)))
    except (TypeError, ValueError) as exc:
        raise CurationSignatureError(f"Curation decision cannot be canonically serialized: {exc}") from exc


def seal_curation_decision(decision: Mapping[str, Any]) -> dict[str, Any]:
    """Attach the deterministic integrity checksum after a human decision has been recorded."""
    sealed = dict(decision)
    sealed.pop("signature_hash", None)
    sealed["signature_hash"] = compute_curation_signature_hash(sealed)
    return sealed


def normalize_utc_timestamp(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CurationSignatureError("reviewed_at must be an ISO-8601 UTC timestamp")
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CurationSignatureError(f"Invalid reviewed_at timestamp {raw!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise CurationSignatureError("reviewed_at must include an explicit UTC offset")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def validate_curation_decision(
    decision: Mapping[str, Any],
    *,
    expected_evidence_hash: str,
    approved_human_reviewer_ids: Iterable[str],
) -> dict[str, Any]:
    """Validate identity, reviewer allowlist, decision enum, evidence binding, and checksum."""
    if not isinstance(decision, Mapping):
        raise CurationSignatureError("Each curation decision must be an object")
    missing = sorted(_REQUIRED_FIELDS.difference(decision.keys()))
    if missing:
        raise CurationSignatureError(f"Curation decision is missing fields: {', '.join(missing)}")

    normalized = dict(decision)
    for field in ("decision_id", "target_id", "reviewer_id", "reviewer_profile", "review_reason"):
        value = normalized.get(field)
        if not isinstance(value, str) or not value.strip():
            raise CurationSignatureError(f"Curation decision field {field!r} must be non-empty")
        normalized[field] = value.strip()

    evidence_id = normalized.get("evidence_id")
    if evidence_id is not None and (not isinstance(evidence_id, str) or not evidence_id.strip()):
        raise CurationSignatureError("evidence_id must be null for a target-level review or a non-empty string")
    if isinstance(evidence_id, str):
        normalized["evidence_id"] = evidence_id.strip()

    if not isinstance(normalized["decision"], str) or normalized["decision"] not in _ALLOWED_DECISIONS:
        raise CurationSignatureError(f"Unsupported curation decision {normalized['decision']!r}")
    if normalized["reviewer_profile"].casefold() != "human":
        raise CurationSignatureError("reviewer_profile must be exactly 'human'; AI profiles cannot sign")
    if is_ai_reviewer_id(normalized["reviewer_id"]):
        raise CurationSignatureError("AI/agent reviewer identifiers are forbidden from human curation")

    if isinstance(approved_human_reviewer_ids, (str, bytes)):
        raise CurationSignatureError("approved_human_reviewer_ids must be an iterable of reviewer IDs, not a string")
    allowlist = {
        reviewer.strip().casefold()
        for reviewer in approved_human_reviewer_ids
        if isinstance(reviewer, str) and reviewer.strip()
    }
    if not allowlist:
        raise CurationSignatureError("An approved_human_reviewer_ids registry is required")
    if normalized["reviewer_id"].casefold() not in allowlist:
        raise CurationSignatureError(
            f"Reviewer {normalized['reviewer_id']!r} is not in the approved human reviewer registry"
        )

    evidence_hash = normalized.get("evidence_hash")
    if not isinstance(evidence_hash, str) or not _SHA256_RE.fullmatch(evidence_hash):
        raise CurationSignatureError("evidence_hash must be a lowercase SHA-256 digest")
    if evidence_hash != expected_evidence_hash:
        raise CurationSignatureError(
            f"Stale evidence_hash for {normalized['target_id']!r}: expected {expected_evidence_hash}, got {evidence_hash}"
        )

    raw_reviewed_at = normalized["reviewed_at"]
    normalize_utc_timestamp(raw_reviewed_at)
    if "supporting_evidence_ids" in normalized:
        values = normalized["supporting_evidence_ids"]
        if not isinstance(values, list) or any(not isinstance(item, str) or not item.strip() for item in values):
            raise CurationSignatureError("supporting_evidence_ids must be an array of non-empty strings")
        if len(values) != len(set(values)):
            raise CurationSignatureError("supporting_evidence_ids must be unique")
        normalized["supporting_evidence_ids"] = sorted(item.strip() for item in values)
    if normalized["evidence_id"] is None and normalized["decision"] == "APPROVE":
        if not normalized.get("supporting_evidence_ids"):
            raise CurationSignatureError("A target-level APPROVE requires supporting_evidence_ids")

    signature_hash = normalized.get("signature_hash")
    if not isinstance(signature_hash, str) or not _SHA256_RE.fullmatch(signature_hash):
        raise CurationSignatureError("signature_hash must be a lowercase SHA-256 digest")
    expected_signature = compute_curation_signature_hash(decision)
    if signature_hash != expected_signature:
        raise CurationSignatureError(
            f"Curation signature checksum mismatch for decision_id {normalized['decision_id']!r}"
        )
    normalized["reviewed_at"] = normalize_utc_timestamp(raw_reviewed_at)
    return normalized


def validate_curation_decisions(
    decisions: Iterable[Mapping[str, Any]],
    *,
    expected_evidence_hashes: Mapping[tuple[str, str | None], str],
    approved_human_reviewer_ids: Iterable[str],
) -> list[dict[str, Any]]:
    """Validate a collection of target- or evidence-level curation decisions."""
    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    if isinstance(approved_human_reviewer_ids, (str, bytes)):
        raise CurationSignatureError(
            "approved_human_reviewer_ids must be an iterable of reviewer IDs, not a string"
        )
    reviewer_registry = tuple(approved_human_reviewer_ids)
    for row in decisions:
        if not isinstance(row, Mapping):
            raise CurationSignatureError("Every curation decision must be an object")
        key = (str(row.get("target_id", "")), row.get("evidence_id"))
        expected = expected_evidence_hashes.get(key)
        if expected is None:
            raise CurationSignatureError(f"No current evidence hash is available for curation subject {key!r}")
        item = validate_curation_decision(
            row,
            expected_evidence_hash=expected,
            approved_human_reviewer_ids=reviewer_registry,
        )
        if item["decision_id"] in seen_ids:
            raise CurationSignatureError(f"Duplicate decision_id {item['decision_id']!r}")
        seen_ids.add(item["decision_id"])
        validated.append(item)
    return sorted(validated, key=lambda item: item["decision_id"])


__all__ = [
    "CurationSignatureError",
    "compute_curation_signature_hash",
    "is_ai_reviewer_id",
    "normalize_utc_timestamp",
    "seal_curation_decision",
    "validate_curation_decision",
    "validate_curation_decisions",
]
