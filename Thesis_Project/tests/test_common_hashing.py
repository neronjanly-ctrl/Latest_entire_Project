"""Contract tests for src/common/hashing.py (CheckPoint-0.1 canonical hashing & plan validation)."""

from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
from typing import Any

import pytest

from common import (
    ContractError,
    FileHashMismatchError,
    PlanContractError,
    canonical_json_bytes,
    compute_plan_sha256,
    sha256_bytes,
    sha256_file,
    validate_json_schema,
    validate_structure_plan,
    verify_file_sha256,
    verify_plan_sha256,
)


def test_canonical_json_bytes_sorts_keys_compacts_separators_and_preserves_utf8() -> None:
    payload = {"b": 1, "a": "µM", "中文": [True, None]}
    expected_bytes = (
        b'{"a":"\xc2\xb5M","b":1,"\xe4\xb8\xad\xe6\x96\x87":[true,null]}'
    )

    assert canonical_json_bytes(payload) == expected_bytes
    assert canonical_json_bytes({"中文": [True, None], "a": "µM", "b": 1}) == expected_bytes


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf])
def test_canonical_json_bytes_rejects_nan_and_infinity(bad_value: float) -> None:
    with pytest.raises(ValueError):
        canonical_json_bytes({"score": bad_value})


def test_compute_and_verify_plan_sha256_strips_self_key_without_mutating_input() -> None:
    plan: dict[str, Any] = {
        "schema_version": "1.1",
        "protocol_version": "RA-TS-1.1",
        "plan_sha256": "0" * 64,
        "label": "µM/变构",
    }
    snapshot_before = copy.deepcopy(plan)

    expected_canonical = (
        b'{"label":"\xc2\xb5M/\xe5\x8f\x98\xe6\x9e\x84",'
        b'"protocol_version":"RA-TS-1.1","schema_version":"1.1"}'
    )
    expected_digest = hashlib.sha256(expected_canonical).hexdigest()

    digest = compute_plan_sha256(plan)

    assert digest == expected_digest
    assert sha256_bytes(expected_canonical) == expected_digest
    assert plan == snapshot_before
    assert not verify_plan_sha256(plan)

    signed_plan = {**plan, "plan_sha256": digest}
    assert verify_plan_sha256(signed_plan)

    tampered = {**signed_plan, "protocol_version": "RA-TS-1.2"}
    assert not verify_plan_sha256(tampered)


def _make_candidate(
    queue_rank: int,
    pdb_id: str,
    *,
    site_type: str = "ORTHOSTERIC",
    diversity_status: str = "PRIMARY_MODEL",
) -> dict[str, Any]:
    return {
        "queue_rank": queue_rank,
        "pdb_id": pdb_id,
        "input_hash": "a" * 64,
        "target_chain_ids": ["A"],
        "ligand_instance_locator": {
            "entity_id": "2",
            "label_asym_id": "B",
            "auth_asym_id": "A",
            "residue_number": 501,
            "insertion_code": None,
            "altloc": None,
            "ccd_id": "ATP",
        },
        "site_type": site_type,
        "covalent_status": "NON_COVALENT",
        "structure_grade": "Q1",
        "m4_decision_hash": "b" * 64,
        "diversity_status": diversity_status,
    }


def _make_signed_plan(targets: list[dict[str, Any]]) -> dict[str, Any]:
    plan: dict[str, Any] = {
        "schema_version": "1.1",
        "protocol_version": "RA-TS-1.1",
        "run_id": "run_20261211_test",
        "created_at_utc": "2026-12-11T08:00:00Z",
        "config_sha256": "c" * 64,
        "targets": targets,
    }
    plan["plan_sha256"] = compute_plan_sha256(plan)
    return plan


def test_sha256_file_and_verify_file_sha256_detect_tampering_and_missing(tmp_path: Path) -> None:
    sample = tmp_path / "1abc.cif"
    content = b"data_1ABC\n_entry.id 1ABC\n"
    sample.write_bytes(content)
    expected = hashlib.sha256(content).hexdigest()

    assert sha256_file(sample) == expected
    assert verify_file_sha256(sample, expected) == expected

    # Tamper one byte -> must raise FileHashMismatchError with exit code 2
    sample.write_bytes(content + b"#")
    with pytest.raises(FileHashMismatchError) as exc_info:
        verify_file_sha256(sample, expected)
    assert exc_info.value.exit_code == 2
    assert exc_info.value.expected_sha256 == expected
    assert exc_info.value.actual_sha256 != expected
    assert exc_info.value.path == sample

    # Missing file -> must raise FileHashMismatchError with exit code 2
    missing = tmp_path / "missing.cif"
    with pytest.raises(FileHashMismatchError) as missing_exc:
        verify_file_sha256(missing, expected)
    assert missing_exc.value.exit_code == 2
    assert missing_exc.value.actual_sha256 is None


def test_validate_structure_plan_accepts_orthosteric_allosteric_and_shared_pdb_across_targets() -> None:
    plan = _make_signed_plan(
        [
            {
                "target_id": "UP:P23458",
                "uniprot_id": "P23458",
                "target_label": "JAK1: P23458",
                "selection_rank": 1,
                "axis_ids": ["A01"],
                "max_models": 3,
                "ordered_candidates": [
                    _make_candidate(1, "4E5W", site_type="ORTHOSTERIC", diversity_status="PRIMARY_MODEL"),
                    _make_candidate(2, "6DBK", site_type="ALLOSTERIC", diversity_status="DIVERSE_INCREMENT"),
                ],
            },
            {
                "target_id": "UP:O60674",
                "uniprot_id": "O60674",
                "target_label": "JAK2: O60674",
                "selection_rank": 2,
                "axis_ids": ["A01"],
                "max_models": 3,
                "ordered_candidates": [
                    # Same PDB shared by a different human target is valid
                    _make_candidate(1, "4E5W", site_type="ORTHOSTERIC", diversity_status="PRIMARY_MODEL"),
                ],
            },
        ]
    )

    validate_structure_plan(plan)


@pytest.mark.parametrize("dup_pdb", ["4E5W", "4e5w"])
def test_validate_structure_plan_rejects_duplicate_pdb_within_same_target(dup_pdb: str) -> None:
    plan = _make_signed_plan(
        [
            {
                "target_id": "UP:P23458",
                "uniprot_id": "P23458",
                "target_label": "JAK1: P23458",
                "selection_rank": 1,
                "axis_ids": ["A01"],
                "max_models": 3,
                "ordered_candidates": [
                    _make_candidate(1, "4E5W", diversity_status="PRIMARY_MODEL"),
                    _make_candidate(2, dup_pdb, diversity_status="DIVERSE_INCREMENT"),
                ],
            }
        ]
    )

    with pytest.raises(PlanContractError, match="Duplicate pdb_id") as exc_info:
        validate_structure_plan(plan)
    assert exc_info.value.exit_code == 2


def test_validate_structure_plan_rejects_bad_hash_and_schema_violations() -> None:
    valid_plan = _make_signed_plan(
        [
            {
                "target_id": "UP:P23458",
                "uniprot_id": "P23458",
                "target_label": "JAK1: P23458",
                "selection_rank": 1,
                "axis_ids": ["A01"],
                "max_models": 3,
                "ordered_candidates": [_make_candidate(1, "4E5W")],
            }
        ]
    )

    # Hash mismatch
    bad_hash_plan = copy.deepcopy(valid_plan)
    bad_hash_plan["run_id"] = "run_tampered"
    with pytest.raises(PlanContractError, match="plan_sha256") as hash_exc:
        validate_structure_plan(bad_hash_plan)
    assert hash_exc.value.exit_code == 2

    # Missing site_type (schema violation even if re-signed)
    bad_schema_plan = copy.deepcopy(valid_plan)
    del bad_schema_plan["targets"][0]["ordered_candidates"][0]["site_type"]
    bad_schema_plan["plan_sha256"] = compute_plan_sha256(bad_schema_plan)
    with pytest.raises(PlanContractError, match="Schema validation failed") as schema_exc:
        validate_structure_plan(bad_schema_plan)
    assert schema_exc.value.exit_code == 2


def test_verify_file_sha256_rejects_uppercase_or_malformed_expected_digest(tmp_path: Path) -> None:
    sample = tmp_path / "entry.pdb"
    content = b"ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C\n"
    sample.write_bytes(content)
    digest_lower = hashlib.sha256(content).hexdigest()

    with pytest.raises(FileHashMismatchError) as upper_exc:
        verify_file_sha256(sample, digest_lower.upper())
    assert upper_exc.value.exit_code == 2

    with pytest.raises(FileHashMismatchError) as short_exc:
        verify_file_sha256(sample, "abc123")
    assert short_exc.value.exit_code == 2


def test_verify_plan_sha256_rejects_missing_or_uppercase_digest() -> None:
    plan = {"schema_version": "1.1", "targets": []}
    assert not verify_plan_sha256(plan)

    digest = compute_plan_sha256(plan)
    assert not verify_plan_sha256({**plan, "plan_sha256": digest.upper()})


def test_validate_json_schema_sorts_mixed_path_types_numeric_indices_and_same_path_messages(
    tmp_path: Path,
) -> None:
    # 1. Mixed int/str path segments (e.g. YAML numeric key alongside string key) must not raise TypeError
    mixed_schema = tmp_path / "mixed.schema.json"
    mixed_schema.write_text(
        '{"type":"object","additionalProperties":{"type":"integer"}}',
        encoding="utf-8",
    )
    with pytest.raises(ContractError) as mixed_exc:
        validate_json_schema({"z": "not-int", 2: "not-int", 10: "not-int"}, mixed_schema)
    assert mixed_exc.value.exit_code == 2
    assert "at 2:" in str(mixed_exc.value)

    # 2. Numeric array indices sort numerically (2 before 10, not lexicographically "10" < "2")
    array_schema = tmp_path / "array.schema.json"
    array_schema.write_text(
        '{"type":"array","items":{"type":"integer"}}',
        encoding="utf-8",
    )
    payload = [0] * 11
    payload[10] = "bad10"  # type: ignore[call-overload]
    payload[2] = "bad2"  # type: ignore[call-overload]
    with pytest.raises(ContractError) as arr_exc:
        validate_json_schema(payload, array_schema)
    assert "at 2:" in str(arr_exc.value)

    # 3. Multiple errors on the same path sort deterministically by err.message regardless of schema key order
    schema_a = tmp_path / "same_path_a.schema.json"
    schema_b = tmp_path / "same_path_b.schema.json"
    schema_a.write_text(
        '{"type":"object","properties":{"code":{"type":"string","minLength":5,"pattern":"^[a-z]+$"}}}',
        encoding="utf-8",
    )
    schema_b.write_text(
        '{"type":"object","properties":{"code":{"type":"string","pattern":"^[a-z]+$","minLength":5}}}',
        encoding="utf-8",
    )
    with pytest.raises(ContractError) as exc_a:
        validate_json_schema({"code": "1"}, schema_a)
    with pytest.raises(ContractError) as exc_b:
        validate_json_schema({"code": "1"}, schema_b)
    assert str(exc_a.value) == str(exc_b.value)
    assert "does not match" in str(exc_a.value)
