from __future__ import annotations

import json

import pytest

from m4_benchmark.api_decision_provider import (
    ApiDecisionProvider,
    ApiProviderError,
    ApiHttpResponse,
)


def config():
    return {
        "profiles": {
            "qwen": {
                "model_id_env": "QWEN_MODEL_ID",
                "base_url_env": "QWEN_BASE_URL",
                "secret_key_name": "QWEN_API_KEY",
                "max_tokens": 16384,
                "include_in_formal_benchmark": True,
                "native_web_search_enabled": False,
                "tool_calling_enabled": True,
            },
            "scnet_max": {
                "model_id_env": "SCNET_MODEL_ID",
                "base_url_env": "SCNET_BASE_URL",
                "secret_key_name": "SCNET_API_KEY",
                "max_tokens": 16384,
                "include_in_formal_benchmark": False,
                "native_web_search_enabled": False,
                "tool_calling_enabled": True,
            },
        }
    }


def task(group="G2", profile="qwen"):
    return {
        "task_id": "TASK-1",
        "case_id": "M4-P11111-1ABC",
        "run_id": "RUN-1",
        "attempt_id": "ATT-1",
        "target_uniprot": "P11111",
        "pdb_id": "1ABC",
        "input_variant_id": "IV-1",
        "input_hash": "a" * 64,
        "group_id": group,
        "provider_profile": profile,
        "replicate_id": "1",
        "prompt_version": "prompt-v1",
        "schema_version": "m4-decision-v1",
        "evidence_hash": "b" * 64,
        "allowed_gateway_tools": ["get_pdb_entry"] if group != "G4" else [],
        "logical_request_budget": 8 if group != "G4" else 0,
        "execution_mode": "api",
        "prompt": "Inspect the supplied structure and decide the M4 structure preparation outcome.",
    }


def success_payload(content=None):
    return json.dumps({
        "choices": [{"message": {"role": "assistant", "content": content or '{"decision":"ACCEPT"}'}}],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "completion_tokens_details": {"reasoning_tokens": 20},
            "total_tokens": 150,
        },
    }).encode()


def secrets_file(path, secret="super-secret-token"):
    path.write_text(f"QWEN_API_KEY={secret}\nSCNET_API_KEY=another-secret\n", encoding="utf-8")
    return path


def transport_factory(responses):
    calls = []

    def send(url, headers, payload, timeout):
        calls.append({"url": url, "headers": dict(headers), "payload": dict(payload), "timeout": timeout})
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return send, calls


def response(body, status=200):
    return ApiHttpResponse(status_code=status, body=body, headers={})


def test_reads_secret_file_read_only_and_never_persists_secret(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    before = secret_path.read_bytes()
    send, calls = transport_factory([response(success_payload())])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )

    result = provider.run_task(task(), formal_matrix=False)
    assert result.response["visible_response"] == '{"decision":"ACCEPT"}'
    assert secret_path.read_bytes() == before
    assert calls[0]["headers"]["Authorization"] == "Bearer super-secret-token"
    persisted = b"".join(
        path.read_bytes() for path in (tmp_path / "runtime").rglob("*") if path.is_file()
    )
    assert b"super-secret-token" not in persisted
    assert b"another-secret" not in persisted


def test_native_web_search_is_absent_and_max_tokens_are_relaxed(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, calls = transport_factory([response(success_payload())])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )

    provider.run_task(task(), formal_matrix=False)
    payload = calls[0]["payload"]
    assert payload["max_tokens"] == 16384
    assert "enable_search" not in payload
    assert payload["tools"]


def test_scnet_max_is_rejected_from_formal_matrix(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, calls = transport_factory([response(success_payload())])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"SCNET_MODEL_ID": "scnet-model", "SCNET_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )

    with pytest.raises(ApiProviderError, match="scnet_max"):
        provider.run_task(task(profile="scnet_max"), formal_matrix=True)
    assert calls == []


def test_g4_never_receives_gateway_tools_or_calls_gateway(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, calls = transport_factory([response(success_payload())])

    class ForbiddenGateway:
        def call(self, *args, **kwargs):
            raise AssertionError("G4 must never call retrieval gateway")

    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send, gateway=ForbiddenGateway(),
    )
    provider.run_task(task(group="G4"), formal_matrix=False)
    assert "tools" not in calls[0]["payload"]


def test_g2_tool_call_is_routed_only_through_b5_gateway(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    tool_call = {
        "id": "call-1",
        "type": "function",
        "function": {"name": "get_pdb_entry", "arguments": '{"pdb_id":"1ABC"}'},
    }
    first = response(json.dumps({"choices": [{"message": {"role": "assistant", "tool_calls": [tool_call]}}]}).encode())
    second = response(success_payload('{"decision":"ACCEPT"}'))
    send, calls = transport_factory([first, second])

    class Gateway:
        def __init__(self):
            self.calls = []

        def call(self, group_id, tool_name, params, *, run_id):
            self.calls.append((group_id, tool_name, params, run_id))
            return {"data": {"rcsb_id": "1ABC"}, "cache_hit": False}

    gateway = Gateway()
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send, gateway=gateway,
    )
    provider.run_task(task(), formal_matrix=False)

    assert gateway.calls == [("G2", "get_pdb_entry", {"pdb_id": "1ABC"}, "RUN-1")]
    assert len(calls) == 2
    assert calls[1]["payload"]["messages"][-1]["role"] == "tool"


def test_raw_response_and_ledger_are_persisted_before_json_parse_failure(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, _ = transport_factory([response(b"{not-json")])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )

    with pytest.raises(ApiProviderError, match="invalid JSON"):
        provider.run_task(task(), formal_matrix=False)
    assert list((tmp_path / "runtime" / "raw_responses").rglob("*.json"))
    ledger = (tmp_path / "runtime" / "run_ledger.jsonl").read_text()
    assert "RESPONSE_RECEIVED" in ledger
    assert "super-secret-token" not in ledger


def test_timeout_is_logged_as_ambiguous_billing_without_fabricated_usage(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, _ = transport_factory([TimeoutError("connection timed out")])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )

    with pytest.raises(ApiProviderError, match="AMBIGUOUS_BILLING"):
        provider.run_task(task(), formal_matrix=False)
    ledger = (tmp_path / "runtime" / "run_ledger.jsonl").read_text()
    assert "AMBIGUOUS_BILLING" in ledger
    assert "not_available" in ledger


def test_usage_fields_are_recorded_separately(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, _ = transport_factory([response(success_payload())])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )
    result = provider.run_task(task(), formal_matrix=False)
    assert result.provenance["usage"] == {
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "reasoning_tokens": 20,
        "total_tokens": 150,
    }


def test_credentials_must_not_be_inside_source_repository(tmp_path):
    from m4_benchmark.api_decision_provider import _repository_root

    secret_path = _repository_root() / ".secrets-test.env"
    secret_path.write_text("QWEN_API_KEY=secret\n")
    try:
        send, _ = transport_factory([response(success_payload())])
        with pytest.raises(ApiProviderError, match="outside"):
            ApiDecisionProvider(
                config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
                environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
                transport=send,
            )
    finally:
        secret_path.unlink(missing_ok=True)


def test_unsupported_native_search_profile_is_rejected(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    invalid = config()
    invalid["profiles"]["qwen"]["native_web_search_enabled"] = True
    send, _ = transport_factory([response(success_payload())])
    with pytest.raises(ApiProviderError, match="native_web_search_enabled"):
        ApiDecisionProvider(
            invalid, secrets_path=secret_path, runtime_root=tmp_path / "runtime",
            environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
            transport=send,
        )



def test_external_secrets_path_environment_override_is_read_only(tmp_path):
    secret_path = secrets_file(tmp_path / "alternate-secrets.env", secret="env-secret")
    before = secret_path.read_bytes()
    send, calls = transport_factory([response(success_payload())])
    provider = ApiDecisionProvider(
        config(), runtime_root=tmp_path / "runtime",
        environment={
            "CKB_SECRETS_FILE": str(secret_path),
            "QWEN_MODEL_ID": "qwen-model-test",
            "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions",
        },
        transport=send,
    )

    provider.run_task(task(), formal_matrix=False)
    assert secret_path.read_bytes() == before
    assert calls[0]["headers"]["Authorization"] == "Bearer env-secret"



def test_gateway_tool_schema_matches_b5_parameter_contract(tmp_path):
    secret_path = secrets_file(tmp_path / "secrets.env")
    send, calls = transport_factory([response(success_payload())])
    provider = ApiDecisionProvider(
        config(), secrets_path=secret_path, runtime_root=tmp_path / "runtime",
        environment={"QWEN_MODEL_ID": "qwen-model-test", "QWEN_BASE_URL": "https://api.example.test/v1/chat/completions"},
        transport=send,
    )

    provider.run_task(task(), formal_matrix=False)
    definition = calls[0]["payload"]["tools"][0]["function"]
    assert definition["name"] == "get_pdb_entry"
    assert definition["parameters"]["required"] == ["pdb_id"]
    assert definition["parameters"]["additionalProperties"] is False
