"""Thin domestic API DecisionProvider adapter with secret-safe ledger-first persistence (B6b)."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError


_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_SECRETS_PATH = Path.home() / ".ckb_runtime" / "secrets.env"
_DEFAULT_PROFILES_PATH = _REPOSITORY_ROOT / "configs" / "domestic_api_profiles.yaml"


class ApiProviderError(RuntimeError):
    """API adapter configuration, credential, transport, or response contract failure."""


@dataclass(frozen=True)
class ApiHttpResponse:
    status_code: int
    body: bytes
    headers: Mapping[str, str]


@dataclass(frozen=True)
class ApiExecutionResult:
    response: dict[str, Any]
    provenance: dict[str, Any]
    raw_response_paths: tuple[Path, ...]


Transport = Callable[[str, Mapping[str, str], Mapping[str, Any], float], ApiHttpResponse]


def _repository_root() -> Path:
    return _REPOSITORY_ROOT


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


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


def _default_transport(
    url: str, headers: Mapping[str, str], payload: Mapping[str, Any], timeout: float
) -> ApiHttpResponse:
    request = urllib.request.Request(
        url,
        data=_canonical_json(payload),
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return ApiHttpResponse(response.status, response.read(), dict(response.headers.items()))
    except urllib.error.HTTPError as exc:
        return ApiHttpResponse(
            exc.code, exc.read(), dict(exc.headers.items()) if exc.headers else {}
        )
    except (TimeoutError, urllib.error.URLError, OSError) as exc:
        raise TimeoutError(str(exc)) from exc


def load_api_profiles(path: Path | str | None = None) -> dict[str, Any]:
    profile_path = Path(path) if path is not None else _DEFAULT_PROFILES_PATH
    try:
        data = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ApiProviderError(f"Cannot load API profile config: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        raise ApiProviderError("API profile config must contain a profiles mapping")
    return data


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read key/value secrets into process memory only; never echo or persist their values."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ApiProviderError(f"Cannot read configured secrets file: {exc}") from exc
    values: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value and value[0:1] in {"'", '"'} and value[-1:] == value[0:1]:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _extract_usage(data: Mapping[str, Any]) -> dict[str, Any]:
    usage = data.get("usage")
    if not isinstance(usage, Mapping):
        return {
            "prompt_tokens": "not_available",
            "completion_tokens": "not_available",
            "reasoning_tokens": "not_available",
            "total_tokens": "not_available",
        }
    details = usage.get("completion_tokens_details")
    reasoning = details.get("reasoning_tokens") if isinstance(details, Mapping) else None
    result: dict[str, Any] = {
        "prompt_tokens": usage.get("prompt_tokens", "not_available"),
        "completion_tokens": usage.get("completion_tokens", "not_available"),
        "reasoning_tokens": reasoning if reasoning is not None else "not_available",
        "total_tokens": usage.get("total_tokens", "not_available"),
    }
    for key, value in result.items():
        if isinstance(value, bool) or not (
            (isinstance(value, int) and value >= 0)
            or (isinstance(value, str) and value in {"not_available", "not_exposed"})
        ):
            result[key] = "not_available"
    return result


class ApiDecisionProvider:
    """OpenAI-compatible transport adapter; model IDs, URLs and secret names are runtime-configured."""

    def __init__(
        self,
        profiles: Mapping[str, Any] | None = None,
        *,
        secrets_path: Path | str | None = None,
        runtime_root: Path | str,
        environment: Mapping[str, str] | None = None,
        transport: Transport | None = None,
        gateway: Any | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        loaded = dict(profiles) if profiles is not None else load_api_profiles()
        if not isinstance(loaded.get("profiles"), Mapping):
            raise ApiProviderError("profiles must be a mapping")
        for name, profile in loaded["profiles"].items():
            if not isinstance(profile, Mapping):
                raise ApiProviderError(f"profiles.{name} must be a mapping")
            if profile.get("native_web_search_enabled") is not False:
                raise ApiProviderError(f"profiles.{name}.native_web_search_enabled must be false")
            max_tokens = profile.get("max_tokens")
            if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 8192:
                raise ApiProviderError(f"profiles.{name}.max_tokens must be >= 8192")
        self.profiles = loaded["profiles"]
        self.environment = dict(os.environ if environment is None else environment)
        configured_secret_path = secrets_path or self.environment.get("CKB_SECRETS_FILE")
        self.secrets_path = (
            Path(configured_secret_path).expanduser().resolve()
            if configured_secret_path else _DEFAULT_SECRETS_PATH.resolve()
        )
        self.transport = transport or _default_transport
        self.gateway = gateway
        self.timeout_seconds = timeout_seconds
        try:
            self.runtime_root = ensure_writable_runtime_dir(
                runtime_root, repo_root=_REPOSITORY_ROOT
            )
            ensure_writable_runtime_dir(self.secrets_path.parent, repo_root=_REPOSITORY_ROOT)
        except ReadOnlyBoundaryError as exc:
            raise ApiProviderError(f"Runtime and credentials must be outside protected roots: {exc}") from exc
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.runtime_root / "run_ledger.jsonl"
        self.raw_root = self.runtime_root / "raw_responses"
        self.outbox_root = self.runtime_root / "outbox"

    def _append_ledger(self, row: Mapping[str, Any]) -> None:
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")

    def _write_envelope(self, run_id: str, attempt_id: str, filename: str, value: Mapping[str, Any]) -> Path:
        path = self.outbox_root / run_id / attempt_id / filename
        _atomic_write(path, _canonical_json(value) + b"\n")
        return path

    def _tool_definitions(self, allowed_tools: list[str]) -> list[dict[str, Any]]:
        parameter_names = {
            "get_pdb_entry": ["pdb_id"],
            "get_pdb_assembly": ["pdb_id", "assembly_id"],
            "get_ligand_instance": ["pdb_id", "asym_id"],
            "get_chain_mapping": ["pdb_id"],
            "get_uniprot_record": ["accession"],
            "search_literature": ["query"],
        }
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": f"Read-only RA-KDP Structured Retrieval Gateway tool: {name}",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            key: {"type": "string"} for key in parameter_names[name]
                        },
                        "required": parameter_names[name],
                        "additionalProperties": False,
                    },
                },
            }
            for name in allowed_tools
        ]

    def run_task(self, task: Mapping[str, Any], *, formal_matrix: bool) -> ApiExecutionResult:
        if not isinstance(task, Mapping):
            raise ApiProviderError("task envelope must be an object")
        required = (
            "task_id", "case_id", "run_id", "attempt_id", "input_hash", "group_id",
            "provider_profile", "replicate_id", "schema_version", "prompt", "allowed_gateway_tools",
            "logical_request_budget",
        )
        missing = [field for field in required if field not in task]
        if missing:
            raise ApiProviderError(f"task envelope missing fields: {', '.join(missing)}")
        run_id, attempt_id = str(task["run_id"]), str(task["attempt_id"])
        import re

        safe_id = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
        if not safe_id.fullmatch(run_id):
            raise ApiProviderError("run_id is not a safe path segment")
        if not safe_id.fullmatch(attempt_id):
            raise ApiProviderError("attempt_id is not a safe path segment")
        group_id = task["group_id"]
        if group_id not in {"G2", "G3", "G4"}:
            raise ApiProviderError("group_id must be G2, G3 or G4")
        profile_name = str(task["provider_profile"])
        profile = self.profiles.get(profile_name)
        if not isinstance(profile, Mapping):
            raise ApiProviderError(f"Unknown provider_profile {profile_name!r}")
        if profile.get("native_web_search_enabled") is not False:
            raise ApiProviderError("native_web_search_enabled must be false")
        if formal_matrix and profile.get("include_in_formal_benchmark") is not True:
            raise ApiProviderError(f"{profile_name} is excluded from formal matrix runs")
        if profile_name == "scnet_max" and profile.get("include_in_formal_benchmark") is not False:
            raise ApiProviderError("scnet_max must remain include_in_formal_benchmark=false")
        allowed_tools = task["allowed_gateway_tools"]
        budget = task["logical_request_budget"]
        if group_id == "G4" and (allowed_tools or budget != 0):
            raise ApiProviderError("G4 must be retrieval-free with zero gateway budget")
        if group_id in {"G2", "G3"}:
            if not isinstance(allowed_tools, list) or not allowed_tools:
                raise ApiProviderError("G2/G3 require the frozen B5 gateway tool allowlist")
            if not set(allowed_tools).issubset({
                "get_pdb_entry", "get_pdb_assembly", "get_ligand_instance",
                "get_chain_mapping", "get_uniprot_record", "search_literature",
            }):
                raise ApiProviderError("G2/G3 task contains an unknown B5 gateway tool")
            if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 8:
                raise ApiProviderError("G2/G3 logical_request_budget must be 1..8")
        model_id_env = profile.get("model_id_env")
        base_url_env = profile.get("base_url_env")
        secret_key_name = profile.get("secret_key_name")
        model_id = self.environment.get(str(model_id_env), "") if model_id_env else ""
        base_url = self.environment.get(str(base_url_env), "") if base_url_env else ""
        if not model_id or not base_url.startswith("https://"):
            raise ApiProviderError(f"{profile_name} model ID/base URL runtime configuration is incomplete")
        try:
            secrets = _parse_env_file(self.secrets_path)
        except ApiProviderError:
            raise
        api_key = secrets.get(str(secret_key_name), "") if secret_key_name else ""
        if not api_key:
            raise ApiProviderError(f"Configured credential key {secret_key_name!r} is missing")
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        messages: list[dict[str, Any]] = [{"role": "user", "content": str(task["prompt"])}]
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": int(profile["max_tokens"]),
        }
        if group_id in {"G2", "G3"}:
            if profile.get("tool_calling_enabled") is not True:
                raise ApiProviderError(f"{profile_name} tool-calling capability is not configured")
            payload["tools"] = self._tool_definitions(list(allowed_tools))
            payload["tool_choice"] = "auto"
        # Deliberately do not send provider-native search flags; B5 is the only G2/G3 retrieval path.
        started = time.monotonic()
        started_at = _utc_now()
        raw_paths: list[Path] = []
        last_data: dict[str, Any] | None = None
        request_index = 0
        gateway_calls_count = 0
        request_id = ""
        while True:
            request_index += 1
            request_id = str(uuid.uuid4())
            self._append_ledger({
                "event": "REQUEST_STARTED",
                "run_id": run_id,
                "attempt_id": attempt_id,
                "request_id": request_id,
                "request_index": request_index,
                "provider_profile": profile_name,
                "model_id": model_id,
                "group_id": group_id,
                "timestamp": _utc_now(),
                "native_web_search_enabled": False,
                "max_tokens": payload["max_tokens"],
            })
            try:
                http_response = self.transport(base_url, headers, payload, self.timeout_seconds)
            except TimeoutError as exc:
                self._append_ledger({
                    "event": "AMBIGUOUS_BILLING",
                    "run_id": run_id,
                    "attempt_id": attempt_id,
                    "request_id": request_id,
                    "request_index": request_index,
                    "provider_profile": profile_name,
                    "model_id": model_id,
                    "group_id": group_id,
                    "timestamp": _utc_now(),
                    "error_type": "TIMEOUT",
                    "error_message": str(exc),
                    "usage": {
                        "prompt_tokens": "not_available",
                        "completion_tokens": "not_available",
                        "reasoning_tokens": "not_available",
                        "total_tokens": "not_available",
                    },
                })
                raise ApiProviderError("AMBIGUOUS_BILLING: provider timed out after request dispatch") from exc
            raw_dir = self.raw_root / run_id / attempt_id
            raw_path = raw_dir / f"response_{request_index:02d}.json"
            _atomic_write(raw_path, http_response.body)
            raw_paths.append(raw_path)
            response_hash = _sha256(http_response.body)
            self._append_ledger({
                "event": "RESPONSE_RECEIVED",
                "run_id": run_id,
                "attempt_id": attempt_id,
                "request_id": request_id,
                "request_index": request_index,
                "provider_profile": profile_name,
                "model_id": model_id,
                "group_id": group_id,
                "timestamp": _utc_now(),
                "http_status": http_response.status_code,
                "response_sha256": response_hash,
                "raw_response_path": str(raw_path.relative_to(self.runtime_root)),
                "usage": "PENDING_PARSE",
            })
            if http_response.status_code < 200 or http_response.status_code >= 300:
                self._append_ledger({
                    "event": "HTTP_ERROR",
                    "run_id": run_id,
                    "attempt_id": attempt_id,
                    "request_id": request_id,
                    "http_status": http_response.status_code,
                    "response_sha256": response_hash,
                    "timestamp": _utc_now(),
                })
                raise ApiProviderError(f"HTTP_{http_response.status_code}; raw response preserved")
            try:
                data = json.loads(http_response.body)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._append_ledger({
                    "event": "PARSE_ERROR",
                    "run_id": run_id,
                    "attempt_id": attempt_id,
                    "request_id": request_id,
                    "response_sha256": response_hash,
                    "timestamp": _utc_now(),
                    "error_type": "INVALID_JSON",
                })
                raise ApiProviderError("Provider returned invalid JSON; raw response preserved") from exc
            if not isinstance(data, dict):
                raise ApiProviderError("Provider response JSON must be an object")
            last_data = data
            usage = _extract_usage(data)
            self._append_ledger({
                "event": "USAGE_PARSED",
                "run_id": run_id,
                "attempt_id": attempt_id,
                "request_id": request_id,
                "request_index": request_index,
                "provider_profile": profile_name,
                "model_id": model_id,
                "timestamp": _utc_now(),
                "usage": usage,
            })
            choices = data.get("choices")
            message = choices[0].get("message") if isinstance(choices, list) and choices else None
            if not isinstance(message, Mapping):
                raise ApiProviderError("Provider response is missing choices[0].message")
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                content = message.get("content")
                if not isinstance(content, str):
                    raise ApiProviderError("Provider assistant message content must be text")
                visible_response = content
                break
            if group_id == "G4":
                raise ApiProviderError("G4 retrieval is forbidden")
            if self.gateway is None:
                raise ApiProviderError("G2/G3 tool call received but no B5 Structured Retrieval Gateway is connected")
            messages.append(dict(message))
            for call in tool_calls:
                gateway_calls_count += 1
                if gateway_calls_count > budget:
                    raise ApiProviderError("B5 logical retrieval request budget exhausted")
                function = call.get("function", {}) if isinstance(call, Mapping) else {}
                tool_name = function.get("name")
                if tool_name not in allowed_tools:
                    raise ApiProviderError(f"Model requested tool outside task allowlist: {tool_name!r}")
                try:
                    arguments = json.loads(function.get("arguments", "{}"))
                except json.JSONDecodeError as exc:
                    raise ApiProviderError(f"Invalid JSON arguments for gateway tool {tool_name!r}") from exc
                if not isinstance(arguments, dict):
                    raise ApiProviderError("Gateway tool arguments must be an object")
                try:
                    tool_result = self.gateway.call(
                        group_id, tool_name, arguments, run_id=run_id
                    )
                except Exception as exc:
                    self._append_ledger({
                        "event": "GATEWAY_TOOL_ERROR",
                        "run_id": run_id,
                        "attempt_id": attempt_id,
                        "request_id": request_id,
                        "provider_profile": profile_name,
                        "tool_name": tool_name,
                        "timestamp": _utc_now(),
                        "error_type": type(exc).__name__,
                        "error_message": str(exc),
                    })
                    raise ApiProviderError(f"B5 gateway tool {tool_name!r} failed") from exc
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": json.dumps(tool_result, ensure_ascii=False, sort_keys=True),
                })
            payload["messages"] = messages

        finished_at = _utc_now()
        usage = _extract_usage(last_data or {})
        response_envelope = {
            "task_id": task["task_id"],
            "case_id": task["case_id"],
            "run_id": run_id,
            "attempt_id": attempt_id,
            "input_hash": task["input_hash"],
            "group_id": group_id,
            "provider_profile": profile_name,
            "replicate_id": task["replicate_id"],
            "schema_version": task["schema_version"],
            "visible_response": visible_response,
            "raw_response_sha256": _sha256(raw_paths[-1].read_bytes()),
        }
        provenance = {
            "run_id": run_id,
            "attempt_id": attempt_id,
            "actual_execution_mode": "api",
            "provider_profile": profile_name,
            "model_id": model_id,
            "session_id": task.get("session_id"),
            "batch_id": task.get("batch_id"),
            "started_at": started_at,
            "finished_at": finished_at,
            "handling_time_seconds": round(time.monotonic() - started, 3),
            "usage": usage,
            "gateway_log_pointer": "B5:retrieval_requests.jsonl" if gateway_calls_count else None,
            "failure_type": None,
        }
        self._write_envelope(run_id, attempt_id, "response.json", response_envelope)
        self._write_envelope(run_id, attempt_id, "provenance.json", provenance)
        self._append_ledger({
            "event": "TASK_COMPLETED",
            "run_id": run_id,
            "attempt_id": attempt_id,
            "request_id": request_id,
            "provider_profile": profile_name,
            "model_id": model_id,
            "group_id": group_id,
            "timestamp": _utc_now(),
            "usage": usage,
            "response_sha256": response_envelope["raw_response_sha256"],
        })
        return ApiExecutionResult(response_envelope, provenance, tuple(raw_paths))


__all__ = ["ApiDecisionProvider", "ApiExecutionResult", "ApiHttpResponse", "ApiProviderError"]
