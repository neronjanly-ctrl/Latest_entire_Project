from __future__ import annotations

import json
from pathlib import Path

import pytest

from m4_benchmark.retrieval_gateway import (
    GatewayBudgetExceeded,
    GatewayContractError,
    GatewayForbiddenError,
    GatewayHttpResponse,
    StructuredRetrievalGateway,
    build_capability_matrix,
    build_endpoint_capability_matrix,
    load_gateway_config,
)


def gateway_config() -> dict:
    return {
        "protocol_version": "B5-1.0",
        "runtime": {"max_logical_requests_per_task": 2, "max_items_per_query": 10,
                    "timeout_seconds": 15, "max_network_retries": 1},
        "storage": {"request_log_filename": "retrieval_requests.jsonl",
                    "cache_directory": "raw_cache"},
        "endpoints": {
            "rcsb": {"base_url": "https://data.rcsb.org", "allowed_paths": ["/rest/v1/core/"]},
            "pdbe": {"base_url": "https://www.ebi.ac.uk", "allowed_paths": ["/pdbe/api/"]},
            "uniprot": {"base_url": "https://rest.uniprot.org", "allowed_paths": ["/uniprotkb/"]},
            "europe_pmc": {"base_url": "https://www.ebi.ac.uk", "allowed_paths": ["/europepmc/webservices/rest/"]},
        },
        "tools": {
            "get_pdb_entry": {"endpoint": "rcsb", "path": "/rest/v1/core/entry/{pdb_id}", "params": ["pdb_id"], "sort_key": None, "items_path": None},
            "get_pdb_assembly": {"endpoint": "rcsb", "path": "/rest/v1/core/assembly/{pdb_id}/{assembly_id}", "params": ["pdb_id", "assembly_id"], "sort_key": None, "items_path": None},
            "get_ligand_instance": {"endpoint": "rcsb", "path": "/rest/v1/core/nonpolymer_entity_instance/{pdb_id}/{asym_id}", "params": ["pdb_id", "asym_id"], "sort_key": None, "items_path": None},
            "get_chain_mapping": {"endpoint": "pdbe", "path": "/pdbe/api/mappings/uniprot/{pdb_id}", "params": ["pdb_id"], "sort_key": None, "items_path": None},
            "get_uniprot_record": {"endpoint": "uniprot", "path": "/uniprotkb/{accession}.json", "params": ["accession"], "sort_key": None, "items_path": None},
            "search_literature": {"endpoint": "europe_pmc", "path": "/europepmc/webservices/rest/search", "params": ["query"], "sort_key": "publication_date_pmid", "items_path": "resultList.result"},
        },
        "environments": {
            "qwen": {"group_ids": ["G2", "G3"], "native_web_search_enabled": False},
            "deepseek": {"group_ids": ["G2", "G3"], "native_web_search_enabled": False},
            "glm": {"group_ids": ["G2", "G3"], "native_web_search_enabled": False},
            "gpt": {"group_ids": ["G2", "G3"], "native_web_search_enabled": False},
            "gemini": {"group_ids": ["G2", "G3"], "native_web_search_enabled": False},
        },
        "forbidden_groups": ["G4"],
    }


def fake_transport(responses):
    calls = []

    def send(method, url, params, timeout):
        calls.append((method, url, dict(params), timeout))
        value = responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    return send, calls


def response(payload, status=200):
    return GatewayHttpResponse(status_code=status, body=json.dumps(payload).encode(), headers={})


def test_gateway_rejects_g4_before_transport_or_budget(tmp_path):
    transport, calls = fake_transport([response({"ok": True})])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    with pytest.raises(GatewayForbiddenError, match="RETRIEVAL_FORBIDDEN_IN_G4"):
        gateway.call("G4", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="r1")

    assert calls == []
    assert gateway.logical_request_count("r1") == 0


def test_allowlist_blocks_unknown_endpoint_host_and_path(tmp_path):
    transport, calls = fake_transport([response({"ok": True})])
    config = gateway_config()
    config["tools"]["get_pdb_entry"]["path"] = "https://evil.example/steal/{pdb_id}"
    with pytest.raises(GatewayContractError, match="allowlist|relative absolute-path"):
        StructuredRetrievalGateway(config, runtime_dir=tmp_path, transport=transport)
    assert calls == []


def test_budget_counts_cache_hits_as_logical_requests(tmp_path):
    transport, calls = fake_transport([response({"rcsb_id": "1ABC"})])
    config = gateway_config()
    config["runtime"]["max_logical_requests_per_task"] = 1
    gateway = StructuredRetrievalGateway(config, runtime_dir=tmp_path, transport=transport)

    first = gateway.call("G2", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="r1")
    assert first["cache_hit"] is False
    with pytest.raises(GatewayBudgetExceeded, match="budget"):
        gateway.call("G2", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="r1")
    assert gateway.logical_request_count("r1") == 1
    assert len(calls) == 1


def test_successful_raw_response_is_cached_and_reused(tmp_path):
    transport, calls = fake_transport([response({"rcsb_id": "1ABC"})])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    one = gateway.call("G2", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="r1")
    two = gateway.call("G3", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="r2")

    assert one["data"] == two["data"] == {"rcsb_id": "1ABC"}
    assert two["cache_hit"] is True
    assert len(calls) == 1
    assert list((tmp_path / "raw_cache").glob("*.json"))


def test_timeout_retries_once_without_expanding_logical_budget(tmp_path):
    transport, calls = fake_transport([TimeoutError("timed out"), response({"ok": True})])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    result = gateway.call("G2", "get_uniprot_record", {"accession": "P12345"}, run_id="r1")
    assert result["data"] == {"ok": True}
    assert len(calls) == 2
    assert gateway.logical_request_count("r1") == 1
    rows = [json.loads(line) for line in (tmp_path / "retrieval_requests.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    assert rows[0]["request_id"] == rows[1]["request_id"]
    assert rows[0]["attempt_id"] != rows[1]["attempt_id"]


def test_retry_exhaustion_is_logged_as_structured_error(tmp_path):
    transport, calls = fake_transport([TimeoutError("one"), TimeoutError("two")])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    with pytest.raises(GatewayContractError, match="UPSTREAM_TIMEOUT"):
        gateway.call("G2", "get_uniprot_record", {"accession": "P12345"}, run_id="r1")
    assert len(calls) == 2
    rows = [json.loads(line) for line in (tmp_path / "retrieval_requests.jsonl").read_text().splitlines()]
    assert [row["error_code"] for row in rows] == ["UPSTREAM_TIMEOUT", "UPSTREAM_TIMEOUT"]


def test_http_errors_are_not_cached_and_are_logged(tmp_path):
    transport, calls = fake_transport([response({"message": "unavailable"}, status=503), response({"message": "still unavailable"}, status=503)])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    with pytest.raises(GatewayContractError, match="HTTP_503"):
        gateway.call("G2", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="r1")
    assert not list((tmp_path / "raw_cache").glob("*.json"))
    rows = [json.loads(line) for line in (tmp_path / "retrieval_requests.jsonl").read_text().splitlines()]
    assert [row["http_status"] for row in rows] == [503, 503]
    assert all(row["response_sha256"] is not None for row in rows)
    assert rows[0]["request_id"] == rows[1]["request_id"]


def test_literature_results_are_sorted_and_capped_deterministically(tmp_path):
    rows = [
        {"id": str(i), "firstPublicationDate": f"2025-{(20-i):02d}-01", "pmid": str(100+i)}
        for i in range(12)
    ]
    transport, _ = fake_transport([response({"resultList": {"result": rows}})])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    result = gateway.call("G2", "search_literature", {"query": "rheumatoid arthritis"}, run_id="r1")
    assert len(result["data"]["resultList"]["result"]) == 10
    dates = [row["firstPublicationDate"] for row in result["data"]["resultList"]["result"]]
    assert dates == sorted(dates, reverse=True)


def test_config_disables_native_search_for_all_five_environments():
    matrix = build_capability_matrix(gateway_config())
    assert len(matrix) == 5
    assert all(row["native_web_search_enabled"] is False for row in matrix)


def test_config_rejects_native_search_enabled_for_any_environment():
    config = gateway_config()
    config["environments"]["glm"]["native_web_search_enabled"] = True
    with pytest.raises(GatewayContractError, match="native_web_search_enabled"):
        StructuredRetrievalGateway(config, runtime_dir=Path("/tmp/gateway-test"), transport=lambda *_: None)


def test_runtime_directory_must_be_outside_source_repository(tmp_path):
    from m4_benchmark.retrieval_gateway import _repository_root

    repo_runtime = _repository_root() / ".pytest-gateway-runtime"
    try:
        with pytest.raises(GatewayContractError, match="outside"):
            StructuredRetrievalGateway(gateway_config(), runtime_dir=repo_runtime, transport=lambda *_: None)
    finally:
        if repo_runtime.exists():
            repo_runtime.rmdir()


def test_logs_include_required_provenance_fields_and_cache_only_raw_public_data(tmp_path):
    transport, _ = fake_transport([response({"rcsb_id": "1ABC"})])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)
    gateway.call("G2", "get_pdb_entry", {"pdb_id": "1ABC"}, run_id="run-1", attempt_id="attempt-1")

    row = json.loads((tmp_path / "retrieval_requests.jsonl").read_text().splitlines()[0])
    for key in ("run_id", "attempt_id", "request_id", "endpoint", "url", "canonical_params",
                "timestamp", "http_status", "response_sha256", "cache_hit", "latency_ms", "retry_count"):
        assert key in row
    assert not (tmp_path / "raw_cache" / "run-1").exists()



def test_literature_sort_uses_pmid_ascending_for_equal_publication_dates(tmp_path):
    rows = [
        {"id": "late", "firstPublicationDate": "2025-01-01", "pmid": "300"},
        {"id": "early", "firstPublicationDate": "2025-01-01", "pmid": "100"},
    ]
    transport, _ = fake_transport([response({"resultList": {"result": rows}})])
    gateway = StructuredRetrievalGateway(gateway_config(), runtime_dir=tmp_path, transport=transport)

    result = gateway.call("G2", "search_literature", {"query": "rheumatoid arthritis"}, run_id="r1")
    assert [row["pmid"] for row in result["data"]["resultList"]["result"]] == ["100", "300"]


def test_endpoint_capability_report_is_explicitly_not_live_verified():
    report = build_endpoint_capability_matrix(gateway_config())
    assert len(report) == 4
    assert all(row["status"] == "CONFIGURED_NOT_LIVE_VERIFIED" for row in report)
    assert all(row["live_probe"] == "NOT_RUN" for row in report)


def test_checked_in_gateway_config_matches_frozen_protocol():
    config = load_gateway_config()
    matrix = build_capability_matrix(config)
    endpoints = build_endpoint_capability_matrix(config)
    assert len(matrix) == 5
    assert len(endpoints) == 4
    assert all(row["native_web_search_enabled"] is False for row in matrix)
