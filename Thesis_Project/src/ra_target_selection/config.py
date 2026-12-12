"""Configuration schema loader, historical seed hash verification, and read-only boundary guards."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from common.hashing import validate_json_schema, verify_file_sha256
from ra_target_selection.errors import ConfigContractError, ReadOnlyBoundaryError

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_SELECTION_SCHEMA_PATH = _REPO_ROOT / "schemas" / "selection_config.schema.json"

READ_ONLY_HISTORICAL_DIR_NAMES: tuple[str, ...] = (
    "CKB_process_v2",
    "ExpA",
    "ExpA_v2",
    "CKB_DataProcess",
    "GenericComputationPlatform",
)

_MAIN_REPO_DIR_NAME = "Thesis_Project"
_WORKTREE_DIR_NAMES = ("Thesis_Project_wave1a", "Thesis_Project_wave1b")


def _platform_readonly_external_roots() -> tuple[Path, ...]:
    """Return OS-appropriate absolute RA-KDP platform root without mis-resolving foreign drive paths."""
    if sys.platform == "win32":
        return (Path("C:/RA-KDP").resolve(),)
    return (Path("/mnt/c/RA-KDP").resolve(),)


def _freeze_value(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze_value(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_value(item) for item in value)
    return value


def load_selection_config(
    config_path: Path | str,
    schema_path: Path | str | None = None,
) -> MappingProxyType[str, Any]:
    """Load and validate ``selection_config.yaml``, returning a deeply immutable mapping."""
    cfg_file = Path(config_path)
    resolved_schema = (
        Path(schema_path) if schema_path is not None else _DEFAULT_SELECTION_SCHEMA_PATH
    )

    try:
        raw_text = cfg_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigContractError(f"Failed to read selection config {cfg_file}: {exc}") from exc

    try:
        loaded = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigContractError(f"Invalid YAML in {cfg_file}: {exc}") from exc

    if not isinstance(loaded, dict):
        raise ConfigContractError(f"Selection config {cfg_file} must be a YAML mapping")

    validate_json_schema(
        loaded,
        resolved_schema,
        error_cls=ConfigContractError,
        label="Selection config schema validation",
    )

    return _freeze_value(loaded)


def verify_historical_targets_64(
    config: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
) -> Path:
    """Resolve read-only ``targets_64.txt`` and verify its frozen SHA-256."""
    base_root = (repo_root if repo_root is not None else _REPO_ROOT).resolve()
    seeds_cfg = config.get("historical_seeds")
    if not isinstance(seeds_cfg, Mapping):
        raise ConfigContractError("Missing 'historical_seeds' section in selection config")

    rel_or_abs = seeds_cfg.get("targets_64_path")
    expected_sha256 = seeds_cfg.get("targets_64_sha256")
    if not isinstance(rel_or_abs, str) or not rel_or_abs.strip():
        raise ConfigContractError("Invalid 'historical_seeds.targets_64_path'")

    raw_path = Path(rel_or_abs)
    resolved_path = raw_path.resolve() if raw_path.is_absolute() else (base_root / raw_path).resolve()
    verify_file_sha256(resolved_path, str(expected_sha256))
    return resolved_path


def ensure_writable_runtime_dir(
    run_dir: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    """Ensure ``run_dir`` stays strictly outside git repo roots and read-only historical/platform roots."""
    base_root = (repo_root if repo_root is not None else _REPO_ROOT).resolve()
    candidate = Path(run_dir).resolve()
    workspace_parent = base_root.parent

    repo_roots = (base_root,) + tuple(
        (workspace_parent / name).resolve()
        for name in (_MAIN_REPO_DIR_NAME, *_WORKTREE_DIR_NAMES)
    )
    for protected_repo in repo_roots:
        if candidate.is_relative_to(protected_repo):
            raise ReadOnlyBoundaryError(
                f"Runtime directory must stay outside git repository root {protected_repo}: {candidate}"
            )

    forbidden_roots = [
        (workspace_parent / name).resolve() for name in READ_ONLY_HISTORICAL_DIR_NAMES
    ] + list(_platform_readonly_external_roots())

    # The unified workspace holds new code/runs; legacy assets remain in CKB_MAS.
    # Keep the old sibling-layout protections as well as the relocated roots.
    if workspace_parent.name.casefold() == "latest_entire_project":
        legacy_parent = workspace_parent.parent
        forbidden_roots.extend(
            (legacy_parent / name).resolve() for name in READ_ONLY_HISTORICAL_DIR_NAMES
        )
        forbidden_roots.extend(
            (legacy_parent / name).resolve() for name in ("EXP1_", "CKB_RuntimeData")
        )

    for forbidden in forbidden_roots:
        if candidate.is_relative_to(forbidden):
            raise ReadOnlyBoundaryError(
                f"Runtime directory must not target read-only historical/platform root {forbidden}: {candidate}"
            )

    return candidate
