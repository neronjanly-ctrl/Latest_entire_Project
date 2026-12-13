"""Atomic, idempotent Codex/Antigravity file queue and unified M4 task envelope (B6a)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Protocol

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_ATTEMPT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_ALLOWED_GATEWAY_TOOLS = frozenset(
    {
        "get_pdb_entry",
        "get_pdb_assembly",
        "get_ligand_instance",
        "get_chain_mapping",
        "get_uniprot_record",
        "search_literature",
    }
)
_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "reasoning_tokens", "total_tokens")
_USAGE_UNAVAILABLE = frozenset({"not_exposed", "not_available"})
_LOGICAL_STATES = frozenset({"PENDING", "RUNNING", "IMPORTED", "VALIDATED", "FAILED", "NEEDS_REVIEW"})


class QueueContractError(ValueError):
    """Raised when task envelopes, queue state, provenance, or imports violate B6a contracts."""


class DecisionProvider(Protocol):
    """Common interface implemented by local-agent and domestic API decision providers."""

    def export_task(self, task_envelope: Mapping[str, Any]) -> dict[str, Any]: ...

    def resume_state(self, run_id: str) -> dict[str, Any]: ...


def _repository_root() -> Path:
    return _REPOSITORY_ROOT


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise QueueContractError(f"Envelope is not canonical JSON: {exc}") from exc


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_id(value: Any, label: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise QueueContractError(f"{label} must be a safe path-segment identifier")
    return value


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _write_json(path: Path, value: Mapping[str, Any]) -> bytes:
    payload = _canonical_bytes(value) + b"\n"
    _atomic_write(path, payload)
    return payload


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QueueContractError(f"Cannot read queue JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise QueueContractError(f"Queue JSON must be an object: {path}")
    return value


def _validate_task(task: Mapping[str, Any]) -> dict[str, Any]:
    required = (
        "task_id", "case_id", "run_id", "attempt_id", "target_uniprot", "pdb_id",
        "input_variant_id", "input_hash", "group_id", "provider_profile", "replicate_id",
        "prompt_version", "schema_version", "evidence_hash", "allowed_gateway_tools",
        "logical_request_budget", "execution_mode", "agent_environment", "created_at",
    )
    missing = [field for field in required if field not in task]
    if missing:
        raise QueueContractError(f"task.json missing required fields: {', '.join(missing)}")
    normalized = dict(task)
    for field in (
        "task_id", "case_id", "target_uniprot", "pdb_id", "input_variant_id",
        "provider_profile", "replicate_id", "prompt_version", "schema_version", "created_at",
    ):
        if not isinstance(normalized[field], str) or not normalized[field].strip():
            raise QueueContractError(f"task.{field} must be a non-empty string")
        normalized[field] = normalized[field].strip()
    _safe_id(normalized["run_id"], "task.run_id", _RUN_ID_RE)
    _safe_id(normalized["attempt_id"], "task.attempt_id", _ATTEMPT_ID_RE)
    for field in ("input_hash", "evidence_hash"):
        value = normalized[field]
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise QueueContractError(f"task.{field} must be a lowercase SHA-256 digest")
    if normalized["group_id"] not in {"G2", "G3", "G4"}:
        raise QueueContractError("task.group_id must be G2, G3, or G4")
    if normalized["execution_mode"] != "local_agent":
        raise QueueContractError("LocalAgentDecisionProvider requires execution_mode='local_agent'")
    if normalized["agent_environment"] not in {"codex", "antigravity"}:
        raise QueueContractError("agent_environment must be codex or antigravity")
    tools = normalized["allowed_gateway_tools"]
    if not isinstance(tools, list) or any(not isinstance(item, str) for item in tools):
        raise QueueContractError("allowed_gateway_tools must be an array of tool names")
    if len(tools) != len(set(tools)) or not set(tools).issubset(_ALLOWED_GATEWAY_TOOLS):
        raise QueueContractError("task contains an unknown or duplicate gateway tool")
    budget = normalized["logical_request_budget"]
    if isinstance(budget, bool) or not isinstance(budget, int) or not 0 <= budget <= 8:
        raise QueueContractError("logical_request_budget must be an integer from 0 to 8")
    if normalized["group_id"] == "G4" and (tools or budget != 0):
        raise QueueContractError("G4 tasks must forbid retrieval and set logical_request_budget=0")
    if normalized["group_id"] in {"G2", "G3"} and budget < 1:
        raise QueueContractError("G2/G3 tasks require a positive bounded retrieval budget")
    return normalized


def _validate_provenance(
    provenance: Mapping[str, Any], *, run_id: str, attempt_id: str
) -> dict[str, Any]:
    required = (
        "run_id", "attempt_id", "actual_execution_mode", "agent_environment",
        "session_id", "batch_id", "started_at", "finished_at", "handling_time_seconds",
        "usage", "gateway_log_pointer", "failure_type",
    )
    missing = [field for field in required if field not in provenance]
    if missing:
        raise QueueContractError(f"provenance.json missing required fields: {', '.join(missing)}")
    normalized = dict(provenance)
    if normalized["run_id"] != run_id or normalized["attempt_id"] != attempt_id:
        raise QueueContractError("provenance run_id/attempt_id does not match queue location")
    if normalized["actual_execution_mode"] != "local_agent":
        raise QueueContractError("actual_execution_mode must be local_agent for B6a")
    if normalized["agent_environment"] not in {"codex", "antigravity"}:
        raise QueueContractError("provenance agent_environment must be codex or antigravity")
    handling = normalized["handling_time_seconds"]
    if handling is not None and (
        isinstance(handling, bool) or not isinstance(handling, (int, float)) or handling < 0
    ):
        raise QueueContractError("handling_time_seconds must be non-negative or null")
    usage = normalized["usage"]
    if not isinstance(usage, Mapping):
        raise QueueContractError("usage must be an object")
    for field in _USAGE_FIELDS:
        value = usage.get(field)
        if isinstance(value, bool) or not (
            (isinstance(value, (int, float)) and value >= 0)
            or (isinstance(value, str) and value in _USAGE_UNAVAILABLE)
        ):
            raise QueueContractError(
                f"usage.{field} must be a non-negative number or not_exposed/not_available"
            )
    for field in ("started_at", "finished_at"):
        if not isinstance(normalized[field], str) or not normalized[field].strip():
            raise QueueContractError(f"provenance.{field} must be a non-empty timestamp")
    return normalized


class LocalAgentDecisionProvider:
    """File-based DecisionProvider for Codex/Antigravity with atomic writes and immutable imports."""

    def __init__(
        self,
        *,
        queue_root: Path | str,
        g0_ref_root: Path | str,
        repo_root: Path | None = None,
    ) -> None:
        root = Path(queue_root).resolve()
        reference_root = Path(g0_ref_root).resolve()
        if root == reference_root or root.is_relative_to(reference_root) or reference_root.is_relative_to(root):
            raise QueueContractError("Queue root overlaps the physically isolated G0-Ref reference directory")
        try:
            self.queue_root = ensure_writable_runtime_dir(
                root, repo_root=repo_root or _REPOSITORY_ROOT
            )
        except ReadOnlyBoundaryError as exc:
            raise QueueContractError(f"Queue root must be outside protected repository roots: {exc}") from exc
        self.g0_ref_root = reference_root
        self.inbox = self.queue_root / "inbox"
        self.outbox = self.queue_root / "outbox"
        self.quarantine = self.queue_root / "quarantine"
        for directory in (self.inbox, self.outbox, self.quarantine):
            directory.mkdir(parents=True, exist_ok=True)

    def _task_path(self, run_id: str) -> Path:
        return self.inbox / _safe_id(run_id, "run_id", _RUN_ID_RE) / "task.json"

    def _state_path(self, run_id: str) -> Path:
        return self.inbox / _safe_id(run_id, "run_id", _RUN_ID_RE) / "state.json"

    def _attempt_dir(self, run_id: str, attempt_id: str) -> Path:
        return (
            self.outbox
            / _safe_id(run_id, "run_id", _RUN_ID_RE)
            / _safe_id(attempt_id, "attempt_id", _ATTEMPT_ID_RE)
        )

    def _quarantine_payload(
        self, run_id: str, attempt_id: str, payload: Mapping[str, Any], reason: str
    ) -> Path:
        digest = _sha256(_canonical_bytes(payload))
        destination = (
            self.quarantine
            / _safe_id(run_id, "run_id", _RUN_ID_RE)
            / f"{_safe_id(attempt_id, 'attempt_id', _ATTEMPT_ID_RE)}-{digest[:16]}.json"
        )
        if not destination.exists():
            _write_json(destination, {"reason": reason, "payload": dict(payload), "payload_sha256": digest})
        return destination

    def _write_state(
        self,
        run_id: str,
        *,
        logical_status: str,
        attempt_record: Mapping[str, Any] | None = None,
        runtime_validation_status: str = "NOT_RUN",
    ) -> dict[str, Any]:
        path = self._state_path(run_id)
        if path.is_file():
            state = _read_json(path)
        else:
            state = {
                "run_id": run_id,
                "logical_status": "PENDING",
                "status_history": [{"status": "PENDING", "recorded_at": _utc_now()}],
                "attempts": [],
                "scientific_correctness": "NOT_EVALUATED",
                "runtime_validation_status": "NOT_RUN",
                "human_override": "NONE",
            }
        if logical_status not in _LOGICAL_STATES:
            raise QueueContractError(f"Unsupported logical status {logical_status!r}")
        if attempt_record is not None:
            attempts = list(state.get("attempts", []))
            current = next(
                (item for item in attempts if item.get("attempt_id") == attempt_record.get("attempt_id")),
                None,
            )
            if current is None:
                attempts.append(dict(attempt_record))
            else:
                current.update(dict(attempt_record))
            state["attempts"] = sorted(attempts, key=lambda item: item["attempt_id"])
        history = list(state.get("status_history", []))
        if not history or history[-1].get("status") != logical_status:
            history.append({"status": logical_status, "recorded_at": _utc_now()})
        state["status_history"] = history
        state["logical_status"] = logical_status
        state["runtime_validation_status"] = runtime_validation_status
        state["scientific_correctness"] = "NOT_EVALUATED"
        state.setdefault("human_override", "NONE")
        _write_json(path, state)
        return state

    def export_task(self, task_envelope: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(task_envelope, Mapping):
            raise QueueContractError("task envelope must be an object")
        task = _validate_task(task_envelope)
        path = self._task_path(task["run_id"])
        payload = _canonical_bytes(task) + b"\n"
        if path.exists():
            existing = path.read_bytes()
            if existing == payload:
                return self.resume_state(task["run_id"])
            raise QueueContractError("A different task envelope already owns this run_id")
        _atomic_write(path, payload)
        state = {
            "run_id": task["run_id"],
            "logical_status": "PENDING",
            "status_history": [{"status": "PENDING", "recorded_at": _utc_now()}],
            "attempts": [],
            "scientific_correctness": "NOT_EVALUATED",
            "runtime_validation_status": "NOT_RUN",
            "human_override": "NONE",
        }
        _write_json(self._state_path(task["run_id"]), state)
        return state

    def export_tasks(self, task_envelopes: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        results = []
        seen: set[str] = set()
        for envelope in task_envelopes:
            task = _validate_task(envelope)
            if task["run_id"] in seen:
                raise QueueContractError(f"Duplicate run_id in export batch: {task['run_id']}")
            seen.add(task["run_id"])
            results.append(self.export_task(task))
        return results

    def resume_state(self, run_id: str) -> dict[str, Any]:
        if not self._task_path(run_id).is_file():
            raise QueueContractError(f"No exported task exists for run_id {run_id!r}")
        return _read_json(self._state_path(run_id))

    def mark_running(
        self, run_id: str, attempt_id: str, provenance: Mapping[str, Any]
    ) -> dict[str, Any]:
        _safe_id(run_id, "run_id", _RUN_ID_RE)
        _safe_id(attempt_id, "attempt_id", _ATTEMPT_ID_RE)
        if not self._task_path(run_id).is_file():
            raise QueueContractError(f"Cannot run unknown task {run_id!r}")
        trace = _validate_provenance(provenance, run_id=run_id, attempt_id=attempt_id)
        attempt_dir = self._attempt_dir(run_id, attempt_id)
        attempt_dir.mkdir(parents=True, exist_ok=True)
        provenance_path = attempt_dir / "provenance.json"
        payload = _canonical_bytes(trace) + b"\n"
        if provenance_path.exists() and provenance_path.read_bytes() != payload:
            raise QueueContractError("Attempt provenance is immutable once written")
        if not provenance_path.exists():
            _atomic_write(provenance_path, payload)
        return self._write_state(
            run_id,
            logical_status="RUNNING",
            attempt_record={"attempt_id": attempt_id, "status": "RUNNING", "error_code": None},
            runtime_validation_status="NOT_RUN",
        )

    def import_response(
        self,
        run_id: str,
        attempt_id: str,
        response: Mapping[str, Any],
        provenance: Mapping[str, Any],
    ) -> dict[str, Any]:
        _safe_id(run_id, "run_id", _RUN_ID_RE)
        _safe_id(attempt_id, "attempt_id", _ATTEMPT_ID_RE)
        if not isinstance(response, Mapping):
            raise QueueContractError("response envelope must be an object")
        task_path = self._task_path(run_id)
        if not task_path.is_file():
            quarantine_path = self._quarantine_payload(run_id, attempt_id, response, "UNKNOWN_RUN_ID")
            raise QueueContractError(f"Unknown run_id; response quarantined at {quarantine_path}")
        task = _read_json(task_path)
        trace = _validate_provenance(provenance, run_id=run_id, attempt_id=attempt_id)
        response_payload = dict(response)
        response_path = self._attempt_dir(run_id, attempt_id) / "response.json"
        encoded = _canonical_bytes(response_payload) + b"\n"
        if response_path.exists():
            original = response_path.read_bytes()
            if original == encoded:
                return {
                    **self.resume_state(run_id),
                    "import_status": "DUPLICATE_IDENTICAL",
                }
            quarantine_path = self._quarantine_payload(
                run_id, attempt_id, response_payload, "DUPLICATE_ATTEMPT_DIFFERENT_PAYLOAD"
            )
            raise QueueContractError(f"Duplicate response differs from immutable original; quarantined at {quarantine_path}")

        identity_fields = (
            "task_id", "case_id", "run_id", "attempt_id", "input_hash",
            "group_id", "provider_profile", "replicate_id", "schema_version",
        )
        mismatches = [
            field for field in identity_fields
            if response_payload.get(field) != (attempt_id if field == "attempt_id" else task.get(field))
        ]
        if mismatches:
            quarantine_path = self._quarantine_payload(
                run_id, attempt_id, response_payload, "IDENTITY_MISMATCH:" + ",".join(mismatches)
            )
            raise QueueContractError(
                f"Response identity mismatch ({', '.join(mismatches)}); quarantined at {quarantine_path}"
            )

        attempt_dir = self._attempt_dir(run_id, attempt_id)
        attempt_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write(attempt_dir / "provenance.json", _canonical_bytes(trace) + b"\n")
        _atomic_write(response_path, encoded)
        self._write_state(
            run_id,
            logical_status="IMPORTED",
            attempt_record={
                "attempt_id": attempt_id,
                "status": "IMPORTED",
                "raw_response_sha256": _sha256(encoded),
            },
            runtime_validation_status="PENDING",
        )

        missing = [
            field for field in ("visible_response",)
            if field not in response_payload
        ]
        if missing or not isinstance(response_payload.get("visible_response"), (Mapping, str)):
            state = self._write_state(
                run_id,
                logical_status="FAILED",
                attempt_record={
                    "attempt_id": attempt_id,
                    "status": "FAILED",
                    "error_code": "RESPONSE_SCHEMA_INVALID",
                    "raw_response_sha256": _sha256(encoded),
                },
                runtime_validation_status="FAIL",
            )
            return {**state, "import_status": "RAW_RESPONSE_ARCHIVED_SCHEMA_INVALID"}

        state = self._write_state(
            run_id,
            logical_status="VALIDATED",
            attempt_record={
                "attempt_id": attempt_id,
                "status": "VALIDATED",
                "error_code": None,
                "raw_response_sha256": _sha256(encoded),
            },
            runtime_validation_status="PASS",
        )
        return {**state, "import_status": "IMPORTED_AND_SCHEMA_VALIDATED"}

    def import_batch(
        self, records: Iterable[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        results = []
        for record in records:
            if not isinstance(record, Mapping):
                raise QueueContractError("Each batch import item must be an object")
            results.append(
                self.import_response(
                    str(record.get("run_id", "")),
                    str(record.get("attempt_id", "")),
                    record.get("response", {}),
                    record.get("provenance", {}),
                )
            )
        return results

    def record_attempt_failure(
        self,
        run_id: str,
        attempt_id: str,
        provenance: Mapping[str, Any],
        *,
        error_code: str,
    ) -> dict[str, Any]:
        if not isinstance(error_code, str) or not error_code.strip():
            raise QueueContractError("error_code must be non-empty")
        trace = _validate_provenance(provenance, run_id=run_id, attempt_id=attempt_id)
        attempt_dir = self._attempt_dir(run_id, attempt_id)
        attempt_dir.mkdir(parents=True, exist_ok=True)
        provenance_path = attempt_dir / "provenance.json"
        if not provenance_path.exists():
            _atomic_write(provenance_path, _canonical_bytes(trace) + b"\n")
        if not self._task_path(run_id).is_file():
            raise QueueContractError(f"Cannot record failure for unknown task {run_id!r}")
        return self._write_state(
            run_id,
            logical_status="FAILED",
            attempt_record={
                "attempt_id": attempt_id,
                "status": "FAILED",
                "error_code": error_code,
                "provenance_sha256": _sha256(_canonical_bytes(trace)),
            },
            runtime_validation_status="NOT_RUN",
        )

    def mark_needs_review(self, run_id: str, attempt_id: str, reason_code: str) -> dict[str, Any]:
        if not isinstance(reason_code, str) or not reason_code.strip():
            raise QueueContractError("reason_code must be non-empty")
        if not self._task_path(run_id).is_file():
            raise QueueContractError(f"Cannot mark unknown task {run_id!r} for review")
        return self._write_state(
            run_id,
            logical_status="NEEDS_REVIEW",
            attempt_record={
                "attempt_id": _safe_id(attempt_id, "attempt_id", _ATTEMPT_ID_RE),
                "status": "NEEDS_REVIEW",
                "error_code": reason_code,
            },
            runtime_validation_status="PASS",
        )


__all__ = ["DecisionProvider", "LocalAgentDecisionProvider", "QueueContractError"]
