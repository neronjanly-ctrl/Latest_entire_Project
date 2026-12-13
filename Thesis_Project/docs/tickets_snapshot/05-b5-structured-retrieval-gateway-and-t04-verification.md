# 05: B5 — 统一 Structured Retrieval Gateway 配置、日志缓存及 T04 验收

**What to build:** Author machine-readable `configs/retrieval_gateway_config.yaml` and implement the local read-only `StructuredRetrievalGateway` facade and CLI in `src/m4_benchmark/` enforcing uniform scientific-API retrieval across all five environments for G2/G3, disabling native web search on all models, hard-blocking retrieval in G4, persisting structured request logs and shared raw public response caches under `../Thesis_Runtime/thesis_wave1b/`, and passing v1.1 **T04** acceptance.

**Blocked by:** None (can start immediately; parallel with B1–B4)

**Status:** ready-for-agent

- [ ] `configs/retrieval_gateway_config.yaml` whitelists only public read-only endpoints (RCSB PDB/CCD, PDBe/SIFTS, UniProt REST, Europe PMC, optional documented PubMed E-utilities), disables open web crawlers/free browser search, and explicitly enforces `native_web_search_enabled: false` across ALL G2/G3 models (`glm-5.4` fairness rule).
- [ ] Exposes the uniform six-tool read-only interface (`get_pdb_entry`, `get_pdb_assembly`, `get_ligand_instance`, `get_chain_mapping`, `get_uniprot_record`, `search_literature`) with per-task logical request budget (default ≤8 including cache hits), max 10 items per query, 15 s timeout, max 1 network retry logged separately without expanding logical budget, and deterministic sorting/truncation bounds.
- [ ] Hard-blocks any retrieval attempt under `group_id == G4` with an auditable structured error (`RETRIEVAL_FORBIDDEN_IN_G4`), and returns auditable structured errors on endpoint allowlist violations or budget exhaustion.
- [ ] Logs every tool call (`run_id`, `attempt_id`, `request_id`, endpoint/URL, canonical params, query, timestamp, HTTP/error status, snippet, response SHA-256, cache hit, latency, retry count) and caches only raw public upstream responses under `../Thesis_Runtime/thesis_wave1b/` (never sharing model query histories, decisions, or G0-Ref labels, and never touching read-only `../../CKB_RuntimeData/`).
- [ ] Passes full T04 acceptance suite covering allowlist enforcement, budget accounting (with cache hits), timeout/retry separation, G4 hard-deny, deterministic truncation, external-path enforcement, and produces the five-environment gateway capability/endpoint verification table.
