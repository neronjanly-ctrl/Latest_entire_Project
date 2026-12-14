"""Read-only local tool, historical-root and public-endpoint preflight."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml

from ra_target_selection.config import ensure_writable_runtime_dir, load_selection_config, verify_historical_targets_64
from ra_target_selection.errors import ReadOnlyBoundaryError

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_ENDPOINTS = {
    "opentargets": "https://api.platform.opentargets.org/graphql",
    "gwas_catalog": "https://www.ebi.ac.uk/gwas/rest/api",
    "europe_pmc": "https://www.ebi.ac.uk/europepmc/webservices/rest",
    "hgnc": "https://www.genenames.org",
    "uniprot": "https://rest.uniprot.org",
    "rcsb": "https://data.rcsb.org/rest/v1",
    "sifts": "https://www.ebi.ac.uk/pdbe/api",
    "chembl": "https://www.ebi.ac.uk/chembl/api/data/status",
    "reactome": "https://reactome.org/ContentService/data/database/version",
}


class PreflightContractError(ValueError):
    """Raised when preflight configuration or output contracts are invalid."""


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(child) for child in value]
    return value


def _atomic_json(path: Path, value: Any) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(temp_name, path)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _run_version(command: list[str], timeout: float = 8.0) -> dict[str, Any]:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "BLOCKED_ENV", "reason": str(exc)}
    if result.returncode != 0:
        return {
            "status": "BLOCKED_ENV",
            "reason": (result.stderr or result.stdout or f"exit={result.returncode}").strip()[:500],
        }
    return {"status": "PASS", "version": (result.stdout or result.stderr).strip()[:500]}


def probe_tool(name: str, config: Mapping[str, Any]) -> dict[str, Any]:
    """Inspect local tool availability without installing, changing or launching production jobs."""
    if name == "python":
        version = sys.version.split()[0]
        return {
            "status": "PASS" if sys.version_info >= (3, 12) else "BLOCKED_ENV",
            "version": version,
            "reason": "" if sys.version_info >= (3, 12) else "Python 3.12 or newer is required",
        }
    if name in {"rdkit", "numpy"}:
        try:
            module = __import__(name)
            return {"status": "PASS", "version": str(getattr(module, "__version__", "available"))}
        except ImportError as exc:
            return {"status": "BLOCKED_ENV", "reason": str(exc)}
    if name == "dotnet":
        result = _run_version(["dotnet", "--version"])
        if result["status"] == "PASS" and not result["version"].startswith("7."):
            result.update(status="BLOCKED_ENV", reason="The frozen production toolchain requires .NET 7")
        return result
    if name == "openbabel":
        executable = shutil.which("obabel")
        return _run_version([executable, "-V"]) if executable else {
            "status": "BLOCKED_ENV", "reason": "obabel executable not found on PATH"
        }
    if name == "docker":
        executable = shutil.which("docker")
        return _run_version([executable, "version", "--format", "{{.Server.Version}}"]) if executable else {
            "status": "BLOCKED_ENV", "reason": "docker executable not found on PATH"
        }
    if name == "mccs_image":
        executable = shutil.which("docker")
        if not executable:
            return {"status": "BLOCKED_ENV", "reason": "Docker unavailable; MCCS image cannot be inspected"}
        return _run_version([executable, "image", "inspect", "stcmz/mccs", "--format", "{{.Id}}"])
    if name == "sybyl_x":
        configured = os.environ.get("SYBYL_HOME")
        tools = config.get("tools", {})
        configured = configured or (tools.get("sybyl_home") if isinstance(tools, Mapping) else None)
        if not configured:
            return {"status": "BLOCKED_ENV", "reason": "SYBYL_HOME is not configured"}
        path = Path(str(configured)).expanduser()
        return {"status": "PASS", "path": str(path)} if path.exists() else {
            "status": "BLOCKED_ENV", "reason": f"Configured SYBYL path does not exist: {path}"
        }
    raise PreflightContractError(f"Unknown preflight tool {name!r}")


def probe_endpoint(name: str, url: str, *, timeout: float = 8.0) -> dict[str, Any]:
    """Perform a small read-only HEAD probe; no bulk download or data mutation occurs."""
    request = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "RA-KDP-preflight/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(response.status)
            return {
                "status": "PASS" if 200 <= status < 400 else "BLOCKED",
                "http_status": status,
                "final_url": response.geturl(),
            }
    except urllib.error.HTTPError as exc:
        # A method-not-allowed response still proves the host is reachable, but not that
        # the API contract is valid; the result is deliberately not elevated to PASS.
        return {
            "status": "BLOCKED",
            "http_status": exc.code,
            "reason": f"Endpoint responded to HEAD but did not pass the minimal probe: HTTP {exc.code}",
        }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"status": "BLOCKED", "reason": str(exc)[:500]}


def _probe_historical_seed(config: Mapping[str, Any]) -> dict[str, Any]:
    try:
        path = verify_historical_targets_64(config, repo_root=_REPOSITORY_ROOT)
        return {"status": "PASS", "path": str(path)}
    except Exception as exc:
        return {"status": "BLOCKED_ENV", "reason": str(exc)[:500]}


def run_preflight(
    config_path: Path | str,
    run_dir: Path | str,
    *,
    offline: bool = False,
    tool_probe: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] = probe_tool,
    endpoint_probe: Callable[[str, str], Mapping[str, Any]] = probe_endpoint,
    historical_seed_probe: Callable[[Mapping[str, Any]], Mapping[str, Any]] = _probe_historical_seed,
    endpoints: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Write truthful preflight evidence and unresolved config; offline mode performs zero network calls."""
    config_file = Path(config_path)
    try:
        config = load_selection_config(config_file)
    except Exception as exc:
        raise PreflightContractError(f"Cannot load selection config: {exc}") from exc
    resolved_config = _thaw(config)
    tool_names = ("python", "rdkit", "numpy", "dotnet", "openbabel", "sybyl_x", "docker", "mccs_image")
    tools: dict[str, dict[str, Any]] = {}
    for name in tool_names:
        try:
            tools[name] = dict(tool_probe(name, config))
        except Exception as exc:
            tools[name] = {"status": "BLOCKED_ENV", "reason": str(exc)[:500]}

    historical = dict(historical_seed_probe(config))
    endpoint_urls = dict(DEFAULT_ENDPOINTS if endpoints is None else endpoints)
    endpoint_results: dict[str, dict[str, Any]] = {}
    network_calls = 0
    for name, url in sorted(endpoint_urls.items()):
        if offline:
            endpoint_results[name] = {
                "status": "NOT_RUN",
                "url": url,
                "reason": "Offline preflight explicitly disabled all network probes.",
            }
            continue
        network_calls += 1
        try:
            endpoint_results[name] = {"url": url, **dict(endpoint_probe(name, url))}
        except Exception as exc:
            endpoint_results[name] = {"url": url, "status": "BLOCKED", "reason": str(exc)[:500]}

    unresolved = []
    for key, section in (
        ("chemistry.source_release", config.get("chemistry", {})),
        ("pathways.source_release", config.get("pathways", {})),
    ):
        if isinstance(section, Mapping) and section.get("source_release") is None:
            unresolved.append(key)
    tool_blockers = sorted(name for name, row in tools.items() if row.get("status") != "PASS")
    endpoint_blockers = sorted(name for name, row in endpoint_results.items() if row.get("status") != "PASS")
    blockers = []
    if tool_blockers:
        blockers.append({"reason_code": "LOCAL_TOOLCHAIN_INCOMPLETE", "items": tool_blockers})
    if historical.get("status") != "PASS":
        blockers.append({"reason_code": "HISTORICAL_ASSET_BLOCKED", "detail": historical})
    if endpoint_blockers:
        blockers.append({"reason_code": "SOURCE_ENDPOINTS_NOT_VERIFIED", "items": endpoint_blockers})
    if unresolved:
        blockers.append({"reason_code": "SOURCE_RELEASES_UNRESOLVED", "items": unresolved})

    profile = {
        "schema_version": "1.0",
        "preflight_mode": "OFFLINE" if offline else "ONLINE_READ_ONLY",
        "status": "PASS" if not blockers else "BLOCKED",
        "tools": tools,
        "historical_seed": historical,
        "endpoints": endpoint_results,
        "network_calls": network_calls,
        "blocking_items": blockers,
        "production_started": False,
        "secrets_read": False,
    }
    resolved_config["preflight"] = {
        "status": profile["status"],
        "mode": profile["preflight_mode"],
        "tool_versions": {name: row.get("version") for name, row in tools.items() if row.get("version")},
        "endpoint_status": {name: row.get("status") for name, row in endpoint_results.items()},
        "historical_seed_status": historical.get("status"),
    }

    try:
        output_root = ensure_writable_runtime_dir(run_dir, repo_root=repo_root or _REPOSITORY_ROOT)
    except ReadOnlyBoundaryError as exc:
        raise PreflightContractError(f"Preflight output must be outside protected roots: {exc}") from exc
    output_root.mkdir(parents=True, exist_ok=True)
    resolved_path = output_root / "resolved_config.json"
    profile_path = output_root / "production_profile.json"
    _atomic_json(resolved_path, resolved_config)
    _atomic_json(profile_path, profile)
    return {
        "status": profile["status"],
        "exit_code": 0 if profile["status"] == "PASS" else 3,
        "network_calls": network_calls,
        "endpoints": endpoint_results,
        "tools": tools,
        "historical_seed": historical,
        "resolved_config": resolved_config,
        "production_profile": profile,
        "outputs": {
            "resolved_config.json": str(resolved_path),
            "production_profile.json": str(profile_path),
        },
    }


__all__ = [
    "DEFAULT_ENDPOINTS",
    "PreflightContractError",
    "probe_endpoint",
    "probe_tool",
    "run_preflight",
]
