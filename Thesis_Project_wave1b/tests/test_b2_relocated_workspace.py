"""B2 relocation regression at the existing inventory and read-only seams."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from history_audit._io_guard import ReadOnlyViolationError
from history_audit.pdb_inventory import run_b2_pdb_inventory


def _layout(tmp_path: Path) -> tuple[Path, Path, str]:
    workspace = tmp_path / 'Latest_entire_Project'
    repo = workspace / 'Thesis_Project_wave1b'
    repo.mkdir(parents=True)
    seed = tmp_path / 'EXP1_' / 'ExpA_v2' / 'inputs' / 'targets_64.txt'
    seed.parent.mkdir(parents=True)
    content = ''.join(f'T{i:02d}: P{10000+i}\n' for i in range(1,65)).encode()
    seed.write_bytes(content)
    return workspace, repo, hashlib.sha256(content).hexdigest()


def test_relocated_b2_reads_real_history_and_emits_resolvable_paths(tmp_path: Path) -> None:
    workspace, repo, digest = _layout(tmp_path)
    legacy = tmp_path / 'EXP1_' / 'ExpA'
    m2 = legacy / 'pipeline_workspace/M2/T01'
    raw = m2 / 'downloaded_raw/T01/3KQ0/3KQ0.pdb'
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b'HEADER    3KQ0\nEND\n')
    (m2 / 'm2_manifest.json').write_text(json.dumps({
        'target_label':'T01', 'requested_identifiers':['3KQ0'],
        'completed_pdb_ids':['3KQ0'], 'failed_pdb_ids':[],
        'structures':[{'pdb_id':'3KQ0','status':'COMPLETED'}],
    }), encoding='utf-8')
    m4 = legacy / 'pipeline_workspace/M4/T01'
    evidence = m4 / 'structures/3KQ0/decisions/evidence_package.json'
    evidence.parent.mkdir(parents=True)
    evidence.write_text('{"pdb_id":"3KQ0","target_uniprot_id":"P10001"}',encoding='utf-8')
    (m4 / 'm4_manifest.json').write_text(json.dumps({'target_label':'T01','structures':[{'pdb_id':'3KQ0'}]}),encoding='utf-8')
    before = {p: p.read_bytes() for p in (tmp_path / 'EXP1_').rglob('*') if p.is_file()}
    result = run_b2_pdb_inventory(workspace_root=workspace, repo_root=repo,
        output_dir=workspace/'Thesis_Runtime'/'m4_benchmark', expected_targets_sha256=digest)
    assert result.c64_target_pdb_pair_count == 1
    with result.tsv_path.open(encoding='utf-8', newline='') as stream:
        row = next(csv.DictReader(stream,delimiter='\t'))
    assert (workspace / row['round1_m2_raw_pdb_relpath']).resolve() == raw.resolve()
    assert (workspace / row['round1_m4_evidence_relpath']).resolve() == evidence.resolve()
    assert {p:p.read_bytes() for p in before} == before


@pytest.mark.parametrize('relative', [
    'EXP1_/ExpA/out', 'EXP1_/ExpA_v2/out', 'CKB_process_v2/out',
    'CKB_DataProcess/out', 'CKB_RuntimeData/out',
    'Latest_entire_Project/Thesis_Project_wave1a/out',
    'Latest_entire_Project/Thesis_Project/out',
])
def test_relocated_b2_refuses_protected_output_before_reading_inputs(tmp_path: Path, relative: str) -> None:
    workspace, repo, digest = _layout(tmp_path)
    forbidden = tmp_path / relative
    with pytest.raises(ReadOnlyViolationError):
        run_b2_pdb_inventory(workspace_root=workspace, repo_root=repo,
            output_dir=forbidden, expected_targets_sha256=digest)
    assert not forbidden.exists()
