"""Read-only, budgeted Structured Retrieval Gateway for M4 benchmark environments (B5)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_CONFIG = _REPOSITORY_ROOT / "configs" / "retrieval_gateway_config.yaml"
_REQUIRED_TOOLS = frozenset(
    {
        "get_pdb_entry",
        "get_pdb_assembly",
        "get_ligand_instance",
        "get_chain_mapping",
        "get_uniprot_record",
        "search_literature",
    }
)
_REQUIRED_ENVIRONMENTS = frozenset({"qwen", "deepseek", "glm", "gpt", "gemini"})


class GatewayContractError(RuntimeError):
    """Invalid gateway configuration, request, upstream response, or retrieval failure."""


class GatewayForbiddenError(GatewayContractError):
    """Retrieval was requested by a group whose protocol forbids it."""


class GatewayBudgetExceeded(GatewayContractError):
    """The logical request budget for this task has been exhausted."""


@dataclass(frozen=True)
class GatewayHttpResponse:
    status_code: int
    body: bytes
    headers: Mapping[str, str]


Transport = Callable[[str, str, Mapping[str, str], float], GatewayHttpResponse]


def _repository_root() -> Path:
    return _REPOSITORY_ROOT


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _default_transport(method: str, url: str, params: Mapping[str, str], timeout: float) -> GatewayHttpResponse:
    query = urllib.parse.urlencode(sorted(params.items()))
    request_url = f"{url}?{query}" if query else url
    request = urllib.request.Request(
        request_url,
        method=method,
        headers={"Accept": "application/json", "User-Agent": "RA-KDP-StructuredRetrievalGateway/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return GatewayHttpResponse(
                status_code=response.status,
                body=response.read(),
                headers=dict(response.headers.items()),
            )
    except urllib.error.HTTPError as exc:
        return GatewayHttpResponse(
            status_code=exc.code,
            body=exc.read(),
            headers=dict(exc.headers.items()) if exc.headers else {},
        )
    except (TimeoutError, urllib.error.URLError, OSError) as exc:
        raise TimeoutError(str(exc)) from exc


def load_gateway_config(path: Path | str | None = None) -> dict[str, Any]:
    config_path = Path(path) if path is not None else _DEFAULT_CONFIG
    try:
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise GatewayContractError(f"Cannot load retrieval gateway config {config_path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise GatewayContractError("Retrieval gateway config must be a YAML mapping")
    return loaded


def _validate_config(config: Mapping[str, Any]) -> None:
    if not isinstance(config, Mapping):
        raise GatewayContractError("Gateway config must be a mapping")
    runtime = config.get("runtime")
    storage = config.get("storage")
    endpoints = config.get("endpoints")
    tools = config.get("tools")
    environments = config.get("environments")
    if not all(isinstance(item, Mapping) for item in (runtime, storage, endpoints, tools, environments)):
        raise GatewayContractError("runtime, storage, endpoints, tools and environments must be mappings")
    if config.get("protocol_version") != "B5-1.0":
        raise GatewayContractError("Unsupported retrieval gateway protocol_version")
    for key, minimum in (
        ("max_logical_requests_per_task", 1),
        ("max_items_per_query", 1),
        ("timeout_seconds", 1),
        ("max_network_retries", 0),
    ):
        value = runtime.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise GatewayContractError(f"runtime.{key} must be an integer >= {minimum}")
    if runtime["max_items_per_query"] > 10:
        raise GatewayContractError("runtime.max_items_per_query must not exceed 10")
    if runtime["timeout_seconds"] > 15:
        raise GatewayContractError("runtime.timeout_seconds must not exceed 15")
    if runtime["max_network_retries"] > 1:
        raise GatewayContractError("runtime.max_network_retries must not exceed 1")
    if not _REQUIRED_TOOLS.issubset(tools):
        raise GatewayContractError(f"Missing required gateway tools: {sorted(_REQUIRED_TOOLS - set(tools))}")
    if set(environments) != _REQUIRED_ENVIRONMENTS:
        raise GatewayContractError("Exactly five environments (qwen, deepseek, glm, gpt, gemini) are required")
    for name, profile in environments.items():
        if not isinstance(profile, Mapping) or profile.get("native_web_search_enabled") is not False:
            raise GatewayContractError(
                f"environments.{name}.native_web_search_enabled must be false"
            )
        if set(profile.get("group_ids", [])) != {"G2", "G3"}:
            raise GatewayContractError(f"environments.{name}.group_ids must be exactly [G2, G3]")
    if "G4" not in config.get("forbidden_groups", []):
        raise GatewayContractError("G4 must be explicitly listed in forbidden_groups")
    approved_origins = {
        "rcsb": "https://data.rcsb.org",
        "pdbe": "https://www.ebi.ac.uk",
        "uniprot": "https://rest.uniprot.org",
        "europe_pmc": "https://www.ebi.ac.uk",
    }
    for endpoint_name, endpoint in endpoints.items():
        if endpoint_name not in approved_origins or endpoint.get("base_url") != approved_origins[endpoint_name]:
            raise GatewayContractError(f"Endpoint {endpoint_name!r} is not an approved public read-only origin")
    for tool_name, tool in tools.items():
        if not isinstance(tool, Mapping):
            raise GatewayContractError(f"tools.{tool_name} must be a mapping")
        endpoint_name = tool.get("endpoint")
        endpoint = endpoints.get(endpoint_name)
        if not isinstance(endpoint, Mapping):
            raise GatewayContractError(f"tools.{tool_name} references an unknown endpoint")
        base = endpoint.get("base_url")
        parsed = urllib.parse.urlsplit(str(base))
        if parsed.scheme != "https" or not parsed.netloc or parsed.path not in ("", "/"):
            raise GatewayContractError(f"endpoints.{endpoint_name}.base_url must be an HTTPS origin")
        if not isinstance(endpoint.get("allowed_paths"), list) or not endpoint["allowed_paths"]:
            raise GatewayContractError(f"endpoints.{endpoint_name}.allowed_paths must be non-empty")
        path = tool.get("path")
        if not isinstance(path, str) or not path.startswith("/") or "://" in path:
            raise GatewayContractError(f"tools.{tool_name}.path violates endpoint allowlist: expected a relative absolute-path template")
        if not any(path.startswith(prefix) for prefix in endpoint["allowed_paths"]):
            raise GatewayContractError(f"tools.{tool_name} path is outside endpoint allowlist")
        if not isinstance(tool.get("params"), list):
            raise GatewayContractError(f"tools.{tool_name}.params must be a list")


def build_capability_matrix(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    _validate_config(config)
    return [
        {
            "environment": name,
            "groups": sorted(profile["group_ids"]),
            "native_web_search_enabled": profile["native_web_search_enabled"],
            "gateway_tools": sorted(_REQUIRED_TOOLS),
        }
        for name, profile in sorted(config["environments"].items())
    ]


def build_endpoint_capability_matrix(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Report configured public endpoint capabilities without claiming live reachability."""
    _validate_config(config)
    return [
        {
            "endpoint": name,
            "base_url": endpoint["base_url"],
            "allowed_paths": sorted(endpoint["allowed_paths"]),
            "status": "CONFIGURED_NOT_LIVE_VERIFIED",
            "live_probe": "NOT_RUN",
        }
        for name, endpoint in sorted(config["endpoints"].items())
    ]


class StructuredRetrievalGateway:
    """One-task-at-a-time facade: fixed public endpoints, bounded requests, raw-response cache and audit log."""

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        *,
        runtime_dir: Path | str,
        transport: Transport | None = None,
    ) -> None:
        self.config = dict(config) if config is not None else load_gateway_config()
        _validate_config(self.config)
        try:
            self.runtime_dir = ensure_writable_runtime_dir(runtime_dir, repo_root=_REPOSITORY_ROOT)
        except ReadOnlyBoundaryError as exc:
            raise GatewayContractError(f"Runtime directory must be outside protected repository roots: {exc}") from exc
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir = self.runtime_dir / self.config["storage"]["cache_directory"]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.runtime_dir / self.config["storage"]["request_log_filename"]
        self.transport = transport or _default_transport
        self._logical_counts: dict[str, int] = defaultdict(int)

    def logical_request_count(self, run_id: str) -> int:
        return self._logical_counts[run_id]

    def _append_log(self, row: Mapping[str, Any]) -> None:
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")

    def _error_log(
        self, *, run_id: str, attempt_id: str, request_id: str, tool_name: str,
        endpoint_name: str, url: str, params: Mapping[str, str], error_code: str,
        started: float, http_status: int | None = None, response_body: bytes | None = None,
        retry_count: int = 0, cache_hit: bool = False,
    ) -> None:
        self._append_log({
            "run_id": run_id, "attempt_id": attempt_id, "request_id": request_id,
            "endpoint": endpoint_name, "url": url, "canonical_params": dict(sorted(params.items())),
            "query": params.get("query"), "timestamp": _utc_now(), "http_status": http_status,
            "error_code": error_code, "snippet": (response_body or b"")[:500].decode("utf-8", "replace"),
            "response_sha256": _sha256(response_body) if response_body is not None else None,
            "cache_hit": cache_hit, "latency_ms": round((time.monotonic() - started) * 1000, 3),
            "retry_count": retry_count,
        })

    def call(
        self,
        group_id: str,
        tool_name: str,
        params: Mapping[str, Any],
        *,
        run_id: str,
        attempt_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(run_id, str) or not run_id.strip():
            raise GatewayContractError("run_id must be a non-empty string")
        request_id = str(uuid.uuid4())
        base_attempt_id = attempt_id or str(uuid.uuid4())
        if group_id in self.config["forbidden_groups"]:
            self._error_log(
                run_id=run_id, attempt_id=base_attempt_id, request_id=request_id, tool_name=tool_name,
                endpoint_name="forbidden", url="", params={}, error_code="RETRIEVAL_FORBIDDEN_IN_G4",
                started=time.monotonic(),
            )
            raise GatewayForbiddenError("RETRIEVAL_FORBIDDEN_IN_G4")
        if group_id not in {"G2", "G3"}:
            raise GatewayContractError(f"Unsupported retrieval group {group_id!r}")
        if tool_name not in self.config["tools"]:
            raise GatewayContractError(f"Unknown retrieval tool {tool_name!r}")
        tool = self.config["tools"][tool_name]
        if not isinstance(params, Mapping):
            raise GatewayContractError("params must be a mapping")
        required = set(tool["params"])
        if set(params) != required:
            raise GatewayContractError(
                f"{tool_name} requires exactly parameters {sorted(required)}"
            )
        clean_params = {key: str(value).strip() for key, value in params.items()}
        for key in ("pdb_id",):
            if key in clean_params and not (
                len(clean_params[key]) == 4 and clean_params[key].isalnum()
            ):
                raise GatewayContractError(f"{key} must be a four-character PDB identifier")
        if "assembly_id" in clean_params and not clean_params["assembly_id"].isdigit():
            raise GatewayContractError("assembly_id must be numeric")
        if "asym_id" in clean_params and not clean_params["asym_id"].isalnum():
            raise GatewayContractError("asym_id must be alphanumeric")
        if "accession" in clean_params and not (
            clean_params["accession"].split("-")[0].isalnum()
            and 6 <= len(clean_params["accession"].split("-")[0]) <= 10
        ):
            raise GatewayContractError("accession must be a UniProt-like stable identifier")
        if any(not value for value in clean_params.values()):
            raise GatewayContractError("Retrieval parameters must be non-empty strings")
        if any(any(ch in value for ch in ("\r", "\n", "\x00")) for value in clean_params.values()):
            raise GatewayContractError("Retrieval parameters contain forbidden control characters")
        self._logical_counts[run_id] += 1
        if self._logical_counts[run_id] > self.config["runtime"]["max_logical_requests_per_task"]:
            self._logical_counts[run_id] -= 1
            self._error_log(
                run_id=run_id, attempt_id=base_attempt_id, request_id=request_id, tool_name=tool_name,
                endpoint_name=str(tool["endpoint"]), url="", params=clean_params,
                error_code="RETRIEVAL_BUDGET_EXCEEDED", started=time.monotonic(),
            )
            raise GatewayBudgetExceeded("Logical retrieval request budget exhausted")
        endpoint_name = str(tool["endpoint"])
        endpoint = self.config["endpoints"][endpoint_name]
        encoded = {key: urllib.parse.quote(value, safe="") for key, value in clean_params.items()}
        try:
            path = str(tool["path"]).format(**encoded)
        except (KeyError, ValueError) as exc:
            raise GatewayContractError(f"Invalid path template for {tool_name}") from exc
        if not any(path.startswith(prefix) for prefix in endpoint["allowed_paths"]):
            raise GatewayContractError(f"Endpoint path is outside allowlist: {path}")
        base_url = str(endpoint["base_url"]).rstrip("/")
        url = base_url + path
        parsed_url = urllib.parse.urlsplit(url)
        if parsed_url.scheme != "https" or parsed_url.netloc != urllib.parse.urlsplit(base_url).netloc:
            raise GatewayContractError("Constructed URL violates HTTPS endpoint allowlist")
        query_params: dict[str, str] = {}
        if tool_name == "search_literature":
            query_params = {
                "query": clean_params["query"],
                "format": "json",
                "pageSize": str(self.config["runtime"]["max_items_per_query"]),
                "resultType": "core",
            }
        cache_key = _sha256(_canonical_json({"tool": tool_name, "url": url, "params": query_params}))
        cache_path = self.cache_dir / f"{cache_key}.json"
        started = time.monotonic()
        if cache_path.is_file():
            raw_body = cache_path.read_bytes()
            data = self._decode_and_bound(tool, raw_body)
            response_hash = _sha256(raw_body)
            self._append_log({
                "run_id": run_id, "attempt_id": base_attempt_id, "request_id": request_id,
                "endpoint": endpoint_name, "url": url, "canonical_params": dict(sorted(query_params.items())),
                "query": clean_params.get("query"), "timestamp": _utc_now(), "http_status": 200,
                "error_code": None, "snippet": raw_body[:500].decode("utf-8", "replace"),
                "response_sha256": response_hash, "cache_hit": True,
                "latency_ms": round((time.monotonic() - started) * 1000, 3), "retry_count": 0,
            })
            return {"request_id": request_id, "data": data, "cache_hit": True,
                    "http_status": 200, "response_sha256": response_hash}
        max_retries = self.config["runtime"]["max_network_retries"]
        for retry_count in range(max_retries + 1):
            current_attempt = f"{base_attempt_id}-{retry_count}"
            try:
                response = self.transport(
                    "GET", url, query_params, float(self.config["runtime"]["timeout_seconds"])
                )
            except (TimeoutError, OSError) as exc:
                self._error_log(
                    run_id=run_id, attempt_id=current_attempt, request_id=request_id, tool_name=tool_name,
                    endpoint_name=endpoint_name, url=url, params=query_params,
                    error_code="UPSTREAM_TIMEOUT", started=started, retry_count=retry_count,
                )
                if retry_count < max_retries:
                    continue
                raise GatewayContractError(f"UPSTREAM_TIMEOUT: {exc}") from exc
            body = response.body
            if response.status_code in {429, 500, 502, 503, 504} and retry_count < max_retries:
                self._error_log(
                    run_id=run_id, attempt_id=current_attempt, request_id=request_id, tool_name=tool_name,
                    endpoint_name=endpoint_name, url=url, params=query_params,
                    error_code=f"HTTP_{response.status_code}", started=started,
                    http_status=response.status_code, response_body=body, retry_count=retry_count,
                )
                continue
            if response.status_code < 200 or response.status_code >= 300:
                self._error_log(
                    run_id=run_id, attempt_id=current_attempt, request_id=request_id, tool_name=tool_name,
                    endpoint_name=endpoint_name, url=url, params=query_params,
                    error_code=f"HTTP_{response.status_code}", started=started,
                    http_status=response.status_code, response_body=body, retry_count=retry_count,
                )
                raise GatewayContractError(f"HTTP_{response.status_code}")
            data = self._decode_and_bound(tool, body)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=self.cache_dir, prefix=".raw.", suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(body)
                os.replace(tmp_name, cache_path)
            except Exception:
                Path(tmp_name).unlink(missing_ok=True)
                raise
            self._append_log({
                "run_id": run_id, "attempt_id": current_attempt, "request_id": request_id,
                "endpoint": endpoint_name, "url": url, "canonical_params": dict(sorted(query_params.items())),
                "query": clean_params.get("query"), "timestamp": _utc_now(),
                "http_status": response.status_code, "error_code": None,
                "snippet": body[:500].decode("utf-8", "replace"), "response_sha256": _sha256(body),
                "cache_hit": False, "latency_ms": round((time.monotonic() - started) * 1000, 3),
                "retry_count": retry_count,
            })
            return {"request_id": request_id, "data": data, "cache_hit": False,
                    "http_status": response.status_code, "response_sha256": _sha256(body)}
        raise GatewayContractError("UPSTREAM_RETRY_EXHAUSTED")

    def _decode_and_bound(self, tool: Mapping[str, Any], raw_body: bytes) -> Any:
        try:
            data = json.loads(raw_body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GatewayContractError(f"UPSTREAM_INVALID_JSON: {exc}") from exc
        items_path = tool.get("items_path")
        if items_path:
            node = data
            for part in str(items_path).split("."):
                if not isinstance(node, Mapping) or part not in node:
                    raise GatewayContractError(f"UPSTREAM_SCHEMA_CHANGED: missing {items_path}")
                node = node[part]
            if not isinstance(node, list):
                raise GatewayContractError(f"UPSTREAM_SCHEMA_CHANGED: {items_path} must be a list")
            if tool.get("sort_key") == "publication_date_pmid":
                node = sorted(node, key=lambda row: str(row.get("pmid") or ""))
                node = sorted(
                    node,
                    key=lambda row: str(row.get("firstPublicationDate") or row.get("pubYear") or ""),
                    reverse=True,
                )
            bounded = node[: self.config["runtime"]["max_items_per_query"]]
            parent = data
            parts = str(items_path).split(".")
            for part in parts[:-1]:
                parent = parent[part]
            parent[parts[-1]] = bounded
        return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RA-KDP Structured Retrieval Gateway (B5)")
    parser.add_argument("--config", type=Path, default=_DEFAULT_CONFIG)
    parser.add_argument("command", choices=("capabilities", "validate-config"))
    args = parser.parse_args(argv)
    config = load_gateway_config(args.config)
    _validate_config(config)
    if args.command == "capabilities":
        print(json.dumps({
            "environments": build_capability_matrix(config),
            "endpoints": build_endpoint_capability_matrix(config),
        }, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"status": "VALID", "protocol_version": config["protocol_version"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
