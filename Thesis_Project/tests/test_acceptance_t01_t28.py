from __future__ import annotations

import xml.etree.ElementTree as ET

from ra_target_selection.acceptance import (
    build_acceptance_manifest,
    build_acceptance_test_index,
    write_acceptance_manifest,
)


def test_acceptance_index_covers_every_frozen_t01_t28_scenario():
    from pathlib import Path

    test_root = Path(__file__).parent
    index = build_acceptance_test_index(test_root)
    assert set(index) == {f"T{i:02d}" for i in range(1, 29)}
    assert all(index[key] for key in index)


def test_acceptance_manifest_uses_junit_evidence_and_keeps_history_blocked(tmp_path):
    from pathlib import Path

    test_root = Path(__file__).parent
    index = build_acceptance_test_index(test_root)
    suite = ET.Element("testsuite")
    for node_ids in index.values():
        for node_id in node_ids:
            _, test_name = node_id.split("::", 1)
            ET.SubElement(suite, "testcase", classname="acceptance", name=test_name)
    junit = tmp_path / "junit.xml"
    ET.ElementTree(suite).write(junit, encoding="utf-8", xml_declaration=True)

    manifest = build_acceptance_manifest(
        test_root,
        junit,
        historical_asset_status="BLOCKED_ENV",
        run_id="web-acceptance-test",
    )
    assert manifest["t01_t28_all_pass"] is True
    assert manifest["overall_status"] == "BLOCKED"
    history = next(row for row in manifest["checks"] if row["check_id"] == "HISTORICAL_ASSET_SHA256")
    assert history["status"] == "BLOCKED"


def test_acceptance_manifest_does_not_promote_missing_junit_cases_to_pass(tmp_path):
    from pathlib import Path

    test_root = Path(__file__).parent
    junit = tmp_path / "empty.xml"
    junit.write_text('<testsuite tests="0"></testsuite>', encoding="utf-8")
    manifest = build_acceptance_manifest(
        test_root,
        junit,
        historical_asset_status="BLOCKED_ENV",
    )
    assert manifest["t01_t28_all_pass"] is False
    assert manifest["overall_status"] == "BLOCKED"
    assert all(
        row["status"] == "NOT_RUN"
        for row in manifest["checks"]
        if row["check_id"].startswith("T")
    )


def test_acceptance_manifest_writer_uses_external_runtime_directory(tmp_path):
    from pathlib import Path

    test_root = Path(__file__).parent
    index = build_acceptance_test_index(test_root)
    suite = ET.Element("testsuite")
    for node_ids in index.values():
        for node_id in node_ids:
            _, test_name = node_id.split("::", 1)
            ET.SubElement(suite, "testcase", classname="acceptance", name=test_name)
    junit = tmp_path / "pass.xml"
    ET.ElementTree(suite).write(junit, encoding="utf-8", xml_declaration=True)
    manifest = build_acceptance_manifest(test_root, junit, historical_asset_status="PASS")
    path = write_acceptance_manifest(manifest, tmp_path / "runtime" / "acceptance")
    assert path.is_file()
