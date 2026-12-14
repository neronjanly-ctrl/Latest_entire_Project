"""Lightweight candidate audit, funnel conservation, evidence cards and reports (RA-TS-1.1 §10, §12)."""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from common.hashing import ContractError, validate_json_schema
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_AUDIT_SCHEMA = _REPOSITORY_ROOT / "schemas" / "candidate_audit.schema.json"
_STAGE_ORDER = (
    "S1_IDENTITY", "S2_DISEASE", "S3A_CHEMISTRY", "S3A_STRUCTURE",
    "S3B_FUNCTION", "S3B_REDUNDANCY", "S3B_PANEL", "S3C_PRODUCTION",
)
_STAGE_STATUSES = {"PASS", "FAIL", "PENDING_REVIEW", "BLOCKED_TECHNICAL", "NOT_EVALUATED"}
_STATUS_FIELDS = {
    "S1_IDENTITY": "identity_status",
    "S2_DISEASE": "disease_status",
    "S3A_CHEMISTRY": "chemistry_status",
    "S3A_STRUCTURE": "structure_status",
    "S3B_FUNCTION": "function_status",
    "S3B_REDUNDANCY": "redundancy_status",
    "S3B_PANEL": "panel_status",
    "S3C_PRODUCTION": "production_status",
}
_REASON_PRIORITY = {
    "NON_HUMAN": 0, "NON_PROTEIN_ENTITY": 0, "UNRESOLVED_ID": 0, "AMBIGUOUS_MAPPING": 0,
    "OUT_OF_RA_SCOPE": 1, "RA_EVIDENCE_INSUFFICIENT": 1, "EVIDENCE_REVIEW_PENDING": 1,
    "SEARCH_SCOPE_INCOMPLETE": 1,
    "NO_DIRECT_TARGET_MAPPING": 2, "ACTIVITY_MAPPING_AMBIGUOUS": 2,
    "LIGAND_COUNT_BELOW_THRESHOLD": 2, "ACTIVITY_CONFLICT": 2, "FP_GENERATION_FAILED": 2,
    "ENTITY_SITE_INCOMPATIBLE": 2, "EARLY_STOP_AFTER_LIGAND_FAIL": 2,
    "NO_QUALIFIED_STRUCTURE": 3, "NO_EXPERIMENTAL_STRUCTURE": 3, "NO_CONFIRMED_HOLO": 3,
    "NO_RELIABLE_POCKET": 3, "COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING": 3,
    "STRUCTURE_QUALITY_UNRESOLVED": 3, "NO_QUALIFIED_STRUCTURE_IN_REVIEW_SCOPE": 3,
    "EARLY_STOP_AFTER_STRUCTURE_FAIL": 3,
    "OUTSIDE_FROZEN_FUNCTIONAL_SCOPE": 4, "PATHWAY_MAPPING_PENDING": 4,
    "REDUNDANT_NO_INCREMENT": 5, "CAPACITY_LIMIT": 5,
    "M5_FAILED": 6, "M6_FAILED": 6, "DOCKING_SMOKE_FAILED": 6,
    "SIMILARITY_SMOKE_FAILED": 6, "INDEX_MISMATCH": 6, "PREPARATION_FAILED": 6,
    "REVIEW_UNRESOLVED": 6,
    "SOURCE_UNAVAILABLE": 7, "PAGINATION_INCOMPLETE": 7, "SCHEMA_CHANGED": 7,
    "CHECKPOINT_MISMATCH": 7,
}


class AuditContractError(ContractError):
    """Raised when candidate audit or funnel accounting violates the frozen contract."""


class FunnelInvariantError(AuditContractError):
    """Raised when stage input does not equal the sum of its mutually exclusive outcomes."""

    exit_code = 2


def _target_id(value: Any) -> str:
    if not isinstance(value, str) or not value.startswith("UP:") or len(value) <= 3:
        raise AuditContractError("Every audit target must use canonical UP:<UniProt accession> identity")
    return value


def _stage_outcome(raw: Any, stage: str, target_id: str) -> dict[str, Any]:
    row = {"status": raw} if isinstance(raw, str) else dict(raw) if isinstance(raw, Mapping) else None
    if row is None or row.get("status") not in _STAGE_STATUSES:
        raise AuditContractError(f"{stage}/{target_id} requires one valid mutually exclusive stage status")
    reasons = row.get("reason_codes", [])
    if not isinstance(reasons, (list, tuple)) or any(
        not isinstance(reason, str) or not reason.strip() for reason in reasons
    ):
        raise AuditContractError(f"{stage}/{target_id}.reason_codes must be non-empty strings")
    row["reason_codes"] = sorted(set(reason.strip() for reason in reasons))
    primary = row.get("primary_reason_code")
    if primary:
        if not isinstance(primary, str):
            raise AuditContractError(f"{stage}/{target_id}.primary_reason_code must be a string")
        row["reason_codes"] = sorted(set(row["reason_codes"]) | {primary})
    return row


def build_funnel_metrics(
    stage_inputs: Mapping[str, Iterable[str]],
    stage_outcomes: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Validate exact target identity matching and N_in conservation at every stage."""
    unknown_stages = (set(stage_inputs) | set(stage_outcomes)).difference(_STAGE_ORDER)
    if unknown_stages:
        raise FunnelInvariantError("Unknown funnel stages: " + ", ".join(sorted(unknown_stages)))
    outcome_stages_without_inputs = set(stage_outcomes).difference(stage_inputs)
    if outcome_stages_without_inputs:
        raise FunnelInvariantError(
            "Stage outcomes have no corresponding stage input: " + ", ".join(sorted(outcome_stages_without_inputs))
        )
    metrics = []
    for stage in _STAGE_ORDER:
        if stage not in stage_inputs:
            continue
        input_ids = [_target_id(value) for value in stage_inputs[stage]]
        if len(input_ids) != len(set(input_ids)):
            raise FunnelInvariantError(f"{stage}: duplicate target_id in stage input")
        raw_outcomes = stage_outcomes.get(stage, {})
        if not isinstance(raw_outcomes, Mapping):
            raise FunnelInvariantError(f"{stage}: outcomes must be a target_id mapping")
        outcomes = {
            _target_id(target_id): _stage_outcome(value, stage, _target_id(target_id))
            for target_id, value in raw_outcomes.items()
        }
        missing = sorted(set(input_ids).difference(outcomes))
        extra = sorted(set(outcomes).difference(input_ids))
        if missing or extra:
            raise FunnelInvariantError(
                f"{stage}: outcome/input identity mismatch; missing={missing}, extra={extra}"
            )
        counts = Counter(row["status"] for row in outcomes.values())
        n_in = len(input_ids)
        n_accounted = sum(counts[status] for status in _STAGE_STATUSES)
        if n_in != n_accounted:
            raise FunnelInvariantError(
                f"{stage}: N_in={n_in} != N_pass+N_fail+N_pending_review+"
                f"N_blocked_technical+N_not_evaluated={n_accounted}"
            )
        metrics.append({
            "stage": stage, "n_in": n_in, "n_pass": counts["PASS"],
            "n_fail": counts["FAIL"], "n_pending_review": counts["PENDING_REVIEW"],
            "n_blocked_technical": counts["BLOCKED_TECHNICAL"],
            "n_not_evaluated": counts["NOT_EVALUATED"],
            "n_accounted": n_accounted, "conservation_pass": n_in == n_accounted,
        })
    return metrics


def _primary_reason(
    reason_codes: Iterable[str],
    outcomes: Mapping[str, Mapping[str, Any]],
) -> str:
    reasons = set(reason_codes)
    for stage in _STAGE_ORDER:
        outcome = outcomes.get(stage, {})
        status = outcome.get("status")
        stage_reasons = set(outcome.get("reason_codes", []))
        early_stop = sorted(
            reason for reason in stage_reasons
            if reason in {"EARLY_STOP_AFTER_LIGAND_FAIL", "EARLY_STOP_AFTER_STRUCTURE_FAIL"}
        )
        if early_stop:
            return early_stop[0]
        if status == "FAIL":
            if stage_reasons:
                return min(
                    stage_reasons,
                    key=lambda item: (_REASON_PRIORITY.get(item, 99), item),
                )
            return ""
        if status in {"BLOCKED_TECHNICAL", "PENDING_REVIEW"}:
            if stage_reasons:
                return min(
                    stage_reasons,
                    key=lambda item: (_REASON_PRIORITY.get(item, 99), item),
                )
            return ""
    if reasons:
        return min(reasons, key=lambda item: (_REASON_PRIORITY.get(item, 99), item))
    return ""


def build_candidate_audit(
    candidates: Iterable[Mapping[str, Any]],
    *,
    stage_inputs: Mapping[str, Iterable[str]],
    stage_outcomes: Mapping[str, Mapping[str, Any]],
    extra_reason_codes_by_target: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, Any]:
    """Build one lightweight row per target and preserve early-stop/not-evaluated distinctions."""
    candidate_rows = [dict(row) for row in candidates]
    ids = [_target_id(row.get("target_id")) for row in candidate_rows]
    if len(ids) != len(set(ids)):
        raise AuditContractError("candidate audit input must contain one row per canonical target_id")
    funnel = build_funnel_metrics(stage_inputs, stage_outcomes)
    normalized = {
        stage: {
            target_id: _stage_outcome(value, stage, target_id)
            for target_id, value in outcome_map.items()
        }
        for stage, outcome_map in stage_outcomes.items()
    }
    extras = extra_reason_codes_by_target or {}
    normalized_extras: dict[str, set[str]] = {}
    for target_id, values in extras.items():
        _target_id(target_id)
        if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
            raise AuditContractError(f"extra reasons for {target_id} must be an iterable of reason codes")
        reasons = list(values)
        if any(not isinstance(reason, str) or not reason.strip() for reason in reasons):
            raise AuditContractError(f"extra reasons for {target_id} must be non-empty strings")
        normalized_extras[target_id] = set(reasons)
    audit_rows = []
    for candidate in sorted(candidate_rows, key=lambda row: str(row["target_id"])):
        target_id = str(candidate["target_id"])
        outcomes_for_target = {}
        reasons = set(normalized_extras.get(target_id, ()))
        statuses = {}
        for stage in _STAGE_ORDER:
            outcome = normalized.get(stage, {}).get(target_id)
            if outcome is None:
                statuses[_STATUS_FIELDS[stage]] = "NOT_EVALUATED"
                continue
            outcomes_for_target[stage] = outcome
            statuses[_STATUS_FIELDS[stage]] = outcome["status"]
            reasons.update(outcome["reason_codes"])
        primary = _primary_reason(reasons, outcomes_for_target)
        audit_rows.append({
            "target_id": target_id,
            **statuses,
            "primary_reason_code": primary,
            "other_reason_codes": sorted(reasons.difference({primary}) if primary else reasons),
            "decision_scope": candidate.get("decision_scope", "RECORDED_STAGE_SCOPE_ONLY"),
            "source_record_locator": candidate.get("source_record_locator", ""),
            "evidence_hash": candidate.get("evidence_hash", ""),
        })
    result = {
        "schema_version": "1.1",
        "funnel_metrics": funnel,
        "candidate_audit_rows": audit_rows,
        "candidate_count": len(audit_rows),
        "all_funnel_invariants_pass": all(row["conservation_pass"] for row in funnel),
    }
    validate_json_schema(
        result,
        _DEFAULT_AUDIT_SCHEMA,
        error_cls=AuditContractError,
        label="Candidate audit schema",
    )
    if result["candidate_count"] != len(result["candidate_audit_rows"]):
        raise AuditContractError("candidate_count must equal candidate_audit_rows length")
    return result


def _render_value(value: Any) -> str:
    if value is None or value == "":
        return "NOT_RECORDED_IN_FROZEN_INPUT"
    if isinstance(value, (Mapping, list, tuple, set)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return str(value)


def render_target_card(target: Mapping[str, Any]) -> str:
    """Render the eight mandatory evidence-card sections using only structured input."""
    target_id = _target_id(target.get("target_id"))
    sections = (
        ("1. Canonical identity and historical-64 membership", "identity_history"),
        ("2. D1/D2 grade and independent primary evidence", "disease_grade_evidence"),
        ("3. Specific pathological axes and relation roles", "functional_axes"),
        ("4. Released structure models and incremental value", "selected_structure_models"),
        ("5. Activity records, unique parents, FP readiness and scaffolds", "chemistry_coverage"),
        ("6. Domain/site compatibility and target-only reference scope", "domain_site_compatibility"),
        ("7. Family comparison, redundancy disposition and retained increment", "family_redundancy"),
        ("8. Production, dual-branch smoke tests and release traceability", "production_smoke_release"),
    )
    lines = [
        f"# Target evidence card: {target_id}",
        "",
        f"- target_id: {target_id}",
        f"- gene_symbol: {_render_value(target.get('gene_symbol'))}",
        f"- uniprot_id: {_render_value(target.get('uniprot_id'))}",
        "",
    ]
    for heading, key in sections:
        lines.extend([f"## {heading}", "", _render_value(target.get(key)), ""])
    lines.extend([
        "## Traceability", "",
        f"- source_record_locator: {_render_value(target.get('source_record_locator'))}",
        f"- evidence_hash: {_render_value(target.get('evidence_hash'))}",
        f"- release_id: {_render_value(target.get('release_id'))}",
        "",
    ])
    return "\n".join(lines)


def render_selection_report(
    audit_result: Mapping[str, Any],
    *,
    pathway_result: Mapping[str, Any] | None = None,
    redundancy_result: Mapping[str, Any] | None = None,
    panel_result: Mapping[str, Any] | None = None,
    sensitivity_result: Mapping[str, Any] | None = None,
    production_summary: Mapping[str, Any] | None = None,
    run_id: str = "",
) -> str:
    """Render funnel, axis coverage, selection, sensitivity and production without inventing values."""
    lines = [
        "# RA-KDP Target Selection Report", "",
        f"- run_id: {run_id or 'NOT_RECORDED'}",
        f"- audited candidates: {audit_result.get('candidate_count', 0)}",
        f"- funnel conservation: {'PASS' if audit_result.get('all_funnel_invariants_pass') else 'NOT_VERIFIED'}",
        "", "## Candidate funnel", "",
        "| Stage | N in | PASS | FAIL | Pending review | Technical blocked | Not evaluated |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in audit_result.get("funnel_metrics", []):
        lines.append(
            f"| {row['stage']} | {row['n_in']} | {row['n_pass']} | {row['n_fail']} | "
            f"{row['n_pending_review']} | {row['n_blocked_technical']} | {row['n_not_evaluated']} |"
        )
    coverage = (pathway_result or {}).get("coverage_metrics", {})
    lines.extend([
        "", "## Functional-axis coverage", "",
        f"- core_axis_coverage: {_render_value(coverage.get('core_axis_coverage'))}",
        f"- selection_axis_coverage: {_render_value(coverage.get('selection_axis_coverage'))}",
        f"- core covered axes: {_render_value(coverage.get('covered_axis_ids'))}",
        f"- E_pre coverable axes: {_render_value(coverage.get('coverable_axis_ids_in_e_pre'))}",
        "", "| Axis | E_pre candidates | Core targets | Direct | Upstream | Downstream |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for axis_id, row in sorted((pathway_result or {}).get("per_axis_counts", {}).items()):
        lines.append(
            f"| {axis_id} | {row['eligible_target_count']} | {row['core_target_count']} | "
            f"{row['direct_participant_target_count']} | {row['supported_upstream_target_count']} | "
            f"{row['supported_downstream_target_count']} |"
        )
    redundancy = redundancy_result or {}
    panel = panel_result or {}
    lines.extend([
        "", "## Redundancy decisions", "",
        f"- pair decisions: {len(redundancy.get('pair_decisions', []))}",
        f"- cross-protein removals: {len(redundancy.get('removed_target_ids', []))}",
        f"- transitive clustering removal allowed: {redundancy.get('transitive_clustering_removal_allowed', False)}",
        "", "## Deterministic panel", "",
        f"- E_nr: {_render_value(panel.get('e_nr_count'))}",
        f"- selected: {_render_value(panel.get('selected_count'))}",
        f"- capacity-limited: {len(panel.get('capacity_limited_target_ids', []))}",
        f"- selected target IDs: {_render_value(panel.get('selected_target_ids'))}",
        "", "## Sensitivity analysis", "",
    ])
    for mode, thresholds in sorted((sensitivity_result or {}).get("modes", {}).items()):
        lines.extend([
            f"### {mode}", "",
            "| Threshold | Chemistry eligible | Joint eligible | Structure not evaluated | Panel |",
            "|---:|---:|---:|---:|---:|",
        ])
        for threshold, row in sorted(thresholds.items(), key=lambda item: int(item[0])):
            lines.append(
                f"| {threshold} | {len(row['chemistry_eligible_target_ids'])} | "
                f"{len(row['joint_eligible_target_ids'])} | {len(row['structure_not_evaluated_target_ids'])} | "
                f"{row['panel_count']} |"
            )
        lines.append("")
    production = production_summary or {}
    lines.extend([
        "## Production and release", "",
        f"- production pass: {_render_value(production.get('pass_target_ids'))}",
        f"- production fail: {_render_value(production.get('fail_target_ids'))}",
        f"- pending review: {_render_value(production.get('pending_target_ids'))}",
        f"- released target IDs: {_render_value(production.get('released_target_ids'))}",
        "", "## Scope and limitations", "",
        "Only fields present in the frozen input are reported. NOT_RECORDED_IN_FROZEN_INPUT and NOT_RECORDED "
        "are not interpreted as zero, negative evidence, or scientific failure.", "",
    ])
    return "\n".join(lines)


def write_audit_outputs(
    audit_result: Mapping[str, Any],
    output_dir: Path | str,
    *,
    card_records: Iterable[Mapping[str, Any]] = (),
    report_text: str | None = None,
    repo_root: Path | None = None,
) -> dict[str, Path]:
    """Write audit, target cards and report outside protected source/history roots."""
    try:
        root = ensure_writable_runtime_dir(output_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise AuditContractError(f"Audit outputs must be outside protected roots: {exc}") from exc
    root.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Path] = {}
    audit_path = root / "candidate_audit.tsv"
    fields = (
        "target_id", "identity_status", "disease_status", "chemistry_status",
        "structure_status", "function_status", "redundancy_status", "panel_status",
        "production_status", "primary_reason_code", "other_reason_codes",
        "decision_scope", "source_record_locator", "evidence_hash",
    )
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for row in audit_result["candidate_audit_rows"]:
        writer.writerow({
            **row,
            "other_reason_codes": json.dumps(row["other_reason_codes"], ensure_ascii=False, separators=(",", ":")),
        })
    _atomic_write(audit_path, stream.getvalue().encode("utf-8"))
    outputs[audit_path.name] = audit_path

    cards_root = root / "target_cards"
    cards_root.mkdir(parents=True, exist_ok=True)
    for target in sorted(card_records, key=lambda row: str(row.get("target_id", ""))):
        target_id = _target_id(target.get("target_id"))
        safe_name = target_id.replace(":", "_") + ".md"
        card_path = cards_root / safe_name
        _atomic_write(card_path, render_target_card(target).encode("utf-8"))
        outputs[f"target_cards/{safe_name}"] = card_path

    if report_text is not None:
        reports_root = root / "reports"
        reports_root.mkdir(parents=True, exist_ok=True)
        report_path = reports_root / "selection_report.md"
        _atomic_write(report_path, report_text.encode("utf-8"))
        outputs["reports/selection_report.md"] = report_path
    return outputs


def _atomic_write(path: Path, content: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


__all__ = [
    "AuditContractError", "FunnelInvariantError", "build_candidate_audit",
    "build_funnel_metrics", "render_selection_report", "render_target_card",
    "write_audit_outputs",
]
