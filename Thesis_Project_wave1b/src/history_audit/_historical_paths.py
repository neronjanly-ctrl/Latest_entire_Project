"""Historical source locations for B1/B2, with no fallback to stale copies."""
from __future__ import annotations

import os
from pathlib import Path

_HISTORICAL_NAMES = frozenset({
    'ExpA', 'ExpA_v2', 'CKB_DataProcess', 'CKB_process_v2', 'CKB_RuntimeData',
})


def historical_root(workspace_root: Path, name: str) -> Path:
    """Resolve a named historical root according to the workspace AGENTS.md."""
    if name not in _HISTORICAL_NAMES:
        raise ValueError(f'Unknown historical source root: {name}')
    if workspace_root.name.casefold() == 'latest_entire_project':
        parent = workspace_root.parent
        return parent / 'EXP1_' / name if name in ('ExpA', 'ExpA_v2') else parent / name
    return workspace_root / name


def historical_path(workspace_root: Path, relative: str) -> Path:
    """Map a logical catalogue path to its actual historical location."""
    path = Path(relative.replace('\\', '/'))
    if path.is_absolute() or not path.parts or '..' in path.parts:
        raise ValueError(f'Expected a relative historical catalogue path: {relative!r}')
    return historical_root(workspace_root, path.parts[0]).joinpath(*path.parts[1:])


def workspace_relative_path(path: Path, workspace_root: Path) -> str:
    """Express actual paths relative to the workspace, including sibling roots."""
    return Path(os.path.relpath(path, workspace_root)).as_posix()
