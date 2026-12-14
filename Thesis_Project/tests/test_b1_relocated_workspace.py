"""Exercise B1 with the documented unified workspace and original synthetic audit data."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from history_audit.asset_reconciliation import (
    ReadOnlyViolationError,
    default_historical_asset_specs,
    run_b1_audit,
)
from history_audit._io_guard import file_sha256
from test_b1_history_asset_audit import _build_synthetic_reconciliation_workspace


def _relocated(tmp_path: Path) -> tuple[Path, Path, str, dict[Path, str]]:
    legacy = tmp_path / 'fixture'
    digest = _build_synthetic_reconciliation_workspace(legacy)
    # Complete the default catalogue using synthetic placeholders only for files
    # not parsed by reconciliation. No historical data is created or modified.
    for spec in default_historical_asset_specs():
        path = legacy / spec.relative_path
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('synthetic audit-only fixture\n', encoding='utf-8')
    workspace = tmp_path / 'Latest_entire_Project'
    repo = workspace / 'Thesis_Project'
    repo.mkdir(parents=True)
    exp = tmp_path / 'EXP1_'
    exp.mkdir()
    for name in ('ExpA', 'ExpA_v2'):
        (legacy / name).rename(exp / name)
    for name in ('CKB_DataProcess', 'CKB_process_v2', 'CKB_RuntimeData'):
        (legacy / name).rename(tmp_path / name)
    roots = [exp, *(tmp_path / n for n in ('CKB_DataProcess', 'CKB_process_v2', 'CKB_RuntimeData'))]
    hashes = {p: file_sha256(p) for root in roots for p in root.rglob('*') if p.is_file()}
    return workspace, repo, digest, hashes


def _run(workspace: Path, repo: Path, digest: str, name: str = 'b1'):
    return run_b1_audit(workspace_root=workspace, repo_root=repo,
                        output_dir=workspace/'Thesis_Runtime'/name,
                        expected_targets_sha256=digest)


def test_relocated_b1_default_catalogue_and_denominators(tmp_path: Path) -> None:
    workspace, repo, digest, before = _relocated(tmp_path)
    # Stale in-workspace data must not shadow the documented historical sources.
    stale = workspace / 'ExpA_v2/inputs/targets_64.txt'
    stale.parent.mkdir(parents=True)
    stale.write_text('stale copy\n', encoding='utf-8')
    result = _run(workspace, repo, digest)
    assert result.status == 'PASS'
    assert result.asset_count == 36
    assert result.missing_assets == 0
    with result.manifest_path.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    assert len(rows) == len(default_historical_asset_specs())
    assert all(row['readable_status'] == 'READABLE' for row in rows)
    assert all((workspace / row['historical_path']).resolve() in before for row in rows)
    assert all(before[(workspace / row['historical_path']).resolve()] == row['sha256'] for row in rows)
    report = json.loads(result.reconciliation_path.read_text(encoding='utf-8'))
    assert report['fixed_target_denominator'] == 64
    assert report['expa_v1']['strict_accept_models'] == 67
    assert report['expa_v2']['strict_accept_models'] == 113
    assert report['legacy_m4_benchmark']['formal_calls_total'] == 344
    verify = report['targets_64_verification']
    assert (workspace / verify['expa_v2_path']).resolve() == tmp_path/'EXP1_/ExpA_v2/inputs/targets_64.txt'
    assert (workspace / verify['expa_v1_path']).resolve() == tmp_path/'EXP1_/ExpA/inputs/RA_KnowledgeBase_64_targets.txt'
    again = _run(workspace, repo, digest, 'b1_repeat')
    assert result.manifest_path.read_bytes() == again.manifest_path.read_bytes()
    assert report['report_sha256'] == json.loads(again.reconciliation_path.read_text())['report_sha256']
    assert {p: file_sha256(p) for p in before} == before
    assert stale.read_text() == 'stale copy\n'


def test_missing_relocated_seed_does_not_fall_back_to_stale_copy(tmp_path: Path) -> None:
    workspace, repo, digest, _ = _relocated(tmp_path)
    real = tmp_path/'EXP1_/ExpA_v2/inputs/targets_64.txt'
    stale = workspace/'ExpA_v2/inputs/targets_64.txt'
    stale.parent.mkdir(parents=True)
    real.rename(stale)
    result = _run(workspace, repo, digest)
    assert result.status == 'FAIL'
    check = json.loads(result.check_path.read_text())
    assert check['targets_64_valid'] is False
    with result.manifest_path.open(encoding='utf-8', newline='') as stream:
        row = next(r for r in csv.DictReader(stream, delimiter='\t') if r['asset_id'] == 'expa_v2_targets_64_input')
    assert row['readable_status'] == 'MISSING'
    assert (workspace / row['historical_path']).resolve() == real


@pytest.mark.parametrize('relative', [
    'EXP1_/ExpA/out', 'EXP1_/ExpA_v2/out', 'CKB_process_v2/out',
    'CKB_DataProcess/out', 'CKB_RuntimeData/out',
    'Latest_entire_Project/Thesis_Project_wave1a/out',
    'Latest_entire_Project/Thesis_Project_wave1b/out',
    'Latest_entire_Project/Thesis_Project/out',
])
def test_b1_relocated_write_guards(tmp_path: Path, relative: str) -> None:
    workspace, repo, digest, before = _relocated(tmp_path)
    output = tmp_path / relative
    with pytest.raises(ReadOnlyViolationError):
        run_b1_audit(workspace_root=workspace, repo_root=repo,
                     output_dir=output, expected_targets_sha256=digest)
    assert not output.exists()
    assert {p: file_sha256(p) for p in before} == before
