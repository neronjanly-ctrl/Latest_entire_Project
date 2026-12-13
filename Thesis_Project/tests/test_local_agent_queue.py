from __future__ import annotations

import json
from pathlib import Path

import pytest

from m4_benchmark.local_agent_queue import (
    QueueContractError,
    LocalAgentDecisionProvider,
)


def task(run_id="RUN-001", group_id="G2"):
    return {
        "task_id": "TASK-001",
        "case_id": "M4-P11111-1ABC",
        "run_id": run_id,
        "attempt_id": "ATT-001",
        "target_uniprot": "P11111",
        "pdb_id": "1ABC",
        "input_variant_id": "IV-001",
        "input_hash": "a" * 64,
        "group_id": group_id,
        "provider_profile": "gpt-codex",
        "replicate_id": "1",
        "prompt_version": "m4-g3-v1",
        "schema_version": "m4-decision-v1",
        "evidence_hash": "b" * 64,
        "allowed_gateway_tools": [] if group_id == "G4" else ["get_pdb_entry", "search_literature"],
        "logical_request_budget": 0 if group_id == "G4" else 8,
        "execution_mode": "local_agent",
        "agent_environment": "codex",
        "created_at": "2026-12-13T12:00:00Z",
    }


def response(task_envelope, **overrides):
    value = {
        "task_id": task_envelope["task_id"],
        "case_id": task_envelope["case_id"],
        "run_id": task_envelope["run_id"],
        "attempt_id": task_envelope["attempt_id"],
        "input_hash": task_envelope["input_hash"],
        "group_id": task_envelope["group_id"],
        "provider_profile": task_envelope["provider_profile"],
        "replicate_id": task_envelope["replicate_id"],
        "schema_version": task_envelope["schema_version"],
        "visible_response": {"decision": "ACCEPT", "evidence": ["RCSB entry"]},
    }
    value.update(overrides)
    return value


def provenance(task_envelope, **overrides):
    value = {
        "run_id": task_envelope["run_id"],
        "attempt_id": task_envelope["attempt_id"],
        "actual_execution_mode": "local_agent",
        "agent_environment": "codex",
        "session_id": "session-1",
        "batch_id": "batch-1",
        "started_at": "2026-12-13T12:00:00Z",
        "finished_at": "2026-12-13T12:01:00Z",
        "handling_time_seconds": 60,
        "usage": {
            "prompt_tokens": "not_exposed",
            "completion_tokens": "not_exposed",
            "reasoning_tokens": "not_available",
            "total_tokens": "not_available",
        },
        "gateway_log_pointer": "../Thesis_Runtime/m4_benchmark/gateway/run-1.jsonl",
        "failure_type": None,
    }
    value.update(overrides)
    return value


def provider(tmp_path):
    return LocalAgentDecisionProvider(
        queue_root=tmp_path / "queue",
        g0_ref_root=tmp_path / "g0_ref",
    )


def test_export_writes_atomic_task_and_pending_state(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    result = queue.export_task(envelope)

    assert result["logical_status"] == "PENDING"
    assert (tmp_path / "queue" / "inbox" / "RUN-001" / "task.json").is_file()
    state = json.loads((tmp_path / "queue" / "inbox" / "RUN-001" / "state.json").read_text())
    assert state["logical_status"] == "PENDING"
    assert state["scientific_correctness"] == "NOT_EVALUATED"


def test_g4_task_must_not_allow_gateway_retrieval(tmp_path):
    queue = provider(tmp_path)
    invalid = task(group_id="G4")
    invalid["allowed_gateway_tools"] = ["get_pdb_entry"]
    invalid["logical_request_budget"] = 1

    with pytest.raises(QueueContractError, match="G4"):
        queue.export_task(invalid)


def test_g2_g3_task_rejects_unknown_or_excessive_gateway_tools(tmp_path):
    queue = provider(tmp_path)
    invalid = task()
    invalid["allowed_gateway_tools"] = ["open_web_search"]
    with pytest.raises(QueueContractError, match="gateway tool"):
        queue.export_task(invalid)


def test_checkpoint_resume_transitions_pending_running_imported_validated(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    queue.mark_running("RUN-001", "ATT-001", provenance(envelope))
    assert queue.resume_state("RUN-001")["logical_status"] == "RUNNING"

    imported = queue.import_response(
        "RUN-001", "ATT-001", response(envelope), provenance(envelope)
    )
    assert imported["logical_status"] == "VALIDATED"
    final_state = queue.resume_state("RUN-001")
    assert final_state["logical_status"] == "VALIDATED"
    assert [item["status"] for item in final_state["status_history"]] == [
        "PENDING", "RUNNING", "IMPORTED", "VALIDATED"
    ]


def test_duplicate_identical_import_is_idempotent_and_does_not_overwrite(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    payload = response(envelope)
    trace = provenance(envelope)

    first = queue.import_response("RUN-001", "ATT-001", payload, trace)
    original = (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "response.json").read_bytes()
    second = queue.import_response("RUN-001", "ATT-001", payload, trace)

    assert first["logical_status"] == "VALIDATED"
    assert second["import_status"] == "DUPLICATE_IDENTICAL"
    assert (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "response.json").read_bytes() == original


def test_different_duplicate_payload_is_quarantined_without_overwriting_first(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    trace = provenance(envelope)
    queue.import_response("RUN-001", "ATT-001", response(envelope), trace)
    original = (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "response.json").read_bytes()

    changed = response(envelope, visible_response={"decision": "REJECT"})
    with pytest.raises(QueueContractError, match="duplicate"):
        queue.import_response("RUN-001", "ATT-001", changed, trace)

    assert (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "response.json").read_bytes() == original
    assert list((tmp_path / "queue" / "quarantine").rglob("*.json"))


def test_wrong_input_hash_is_quarantined(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    invalid = response(envelope, input_hash="c" * 64)

    with pytest.raises(QueueContractError, match="input_hash"):
        queue.import_response("RUN-001", "ATT-001", invalid, provenance(envelope))

    assert list((tmp_path / "queue" / "quarantine").rglob("*.json"))
    assert not (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "response.json").exists()


def test_schema_invalid_raw_response_is_archived_and_attempt_marked_failed(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    invalid = response(envelope)
    del invalid["visible_response"]

    result = queue.import_response("RUN-001", "ATT-001", invalid, provenance(envelope))
    assert result["logical_status"] == "FAILED"
    assert (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "response.json").is_file()
    assert queue.resume_state("RUN-001")["logical_status"] == "FAILED"


def test_attempt_failure_is_audited_and_can_be_resumed(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    queue.record_attempt_failure(
        "RUN-001", "ATT-001", provenance(envelope, failure_type="TIMEOUT"),
        error_code="AGENT_TIMEOUT",
    )

    state = queue.resume_state("RUN-001")
    assert state["logical_status"] == "FAILED"
    assert state["attempts"][0]["error_code"] == "AGENT_TIMEOUT"
    assert (tmp_path / "queue" / "outbox" / "RUN-001" / "ATT-001" / "provenance.json").is_file()


def test_g0_ref_directory_cannot_overlap_queue_root(tmp_path):
    g0 = tmp_path / "reference"
    queue_root = g0 / "queue"
    with pytest.raises(QueueContractError, match="G0-Ref"):
        LocalAgentDecisionProvider(queue_root=queue_root, g0_ref_root=g0)


def test_queue_cannot_be_created_inside_source_repository(tmp_path):
    from m4_benchmark.local_agent_queue import _repository_root

    with pytest.raises(QueueContractError, match="outside"):
        LocalAgentDecisionProvider(
            queue_root=_repository_root() / ".queue-test",
            g0_ref_root=tmp_path / "g0_ref",
        )


def test_provenance_requires_explicit_unavailable_usage_not_fabricated_numbers(tmp_path):
    queue = provider(tmp_path)
    envelope = task()
    queue.export_task(envelope)
    trace = provenance(envelope)
    trace["usage"]["total_tokens"] = -1

    with pytest.raises(QueueContractError, match="usage"):
        queue.mark_running("RUN-001", "ATT-001", trace)
