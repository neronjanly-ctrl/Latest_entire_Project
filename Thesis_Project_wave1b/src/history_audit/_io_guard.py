"""Atomic I/O, hashing facades (via `common.hashing`), and read-only path guards for `history_audit`.

Atomic write helpers remain package-local during Wave 1B until post-GATE-A consolidation.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from common.hashing import canonical_json_bytes, sha256_bytes, sha256_file


class ReadOnlyViolationError(ValueError):
    """Raised when an output destination targets a git repo, forbidden root, or read-only history."""


def file_sha256(path: Path) -> str:
    """Return lowercase hexadecimal SHA-256 digest of a file via `common.hashing.sha256_file`."""
    return sha256_file(path)


def canonical_json_sha256(
    payload: Mapping[str, Any],
    *,
    strip_keys: Iterable[str] = (),
) -> str:
    """Compute canonical UTF-8 compact JSON SHA-256 via `common.hashing.canonical_json_bytes`."""
    stripped = set(strip_keys)
    filtered = {k: v for k, v in payload.items() if k not in stripped}
    return sha256_bytes(canonical_json_bytes(filtered))


def platform_readonly_external_roots() -> tuple[Path, ...]:
    """Return OS-appropriate absolute RA-KDP root without mis-resolving foreign drive paths."""
    if sys.platform == "win32":
        return (Path("C:/RA-KDP").resolve(),)
    return (Path("/mnt/c/RA-KDP").resolve(),)


def _is_same_or_child(candidate: Path, forbidden: Path) -> bool:
    try:
        candidate.relative_to(forbidden)
        return True
    except ValueError:
        return False


def ensure_safe_output_dir(
    output_dir: Path,
    *,
    repo_root: Path,
    readonly_roots: Sequence[Path],
    exact_forbidden_dirs: Sequence[Path] = (),
) -> Path:
    """Resolve `output_dir` and reject any path inside repos, read-only roots, or forbidden roots."""
    resolved_out = output_dir.resolve()
    resolved_repo = repo_root.resolve()
    if _is_same_or_child(resolved_out, resolved_repo):
        raise ReadOnlyViolationError(
            f"Refusing to write runtime output inside git repository: {resolved_out}"
        )

    for exact_dir in exact_forbidden_dirs:
        resolved_exact = exact_dir.resolve()
        if resolved_out == resolved_exact:
            raise ReadOnlyViolationError(
                f"Refusing to write directly into forbidden root directory: {resolved_out}"
            )

    for root in (*readonly_roots, *platform_readonly_external_roots()):
        resolved_root = root.resolve()
        if _is_same_or_child(resolved_out, resolved_root):
            raise ReadOnlyViolationError(
                f"Refusing to write inside read-only historical/platform root ({resolved_root}): {resolved_out}"
            )

    return resolved_out


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text via a sibling temporary file and `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically serialize JSON with deterministic key ordering and strict finite numbers."""
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    atomic_write_text(path, text)


def atomic_write_tsv(
    path: Path,
    fieldnames: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
) -> None:
    """Atomically write a UTF-8 tab-separated file via `atomic_write_text`."""
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=list(fieldnames),
        delimiter="\t",
        lineterminator="\n",
        extrasaction="raise",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow({k: "" if row.get(k) is None else row[k] for k in fieldnames})
    atomic_write_text(path, buffer.getvalue())
