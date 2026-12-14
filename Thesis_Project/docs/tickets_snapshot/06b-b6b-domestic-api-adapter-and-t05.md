# 06b: B6b — 国内 API 薄适配层与完整 T05 验收

**What to build:** Deliver the thin domestic `ApiDecisionProvider` adapter in `src/m4_benchmark/` conforming to the unified `DecisionProvider` envelope from B6a—reading WSL-isolated `~/.ckb_runtime/secrets.env` strictly read-only, disabling native `enable_search` on all G2/G3 models, relaxing `max_tokens` for default thinking models to prevent JSON truncation, excluding `scnet_max` from the formal matrix, writing call ledgers and raw HTTP responses exclusively to external `../Thesis_Runtime/thesis_wave1b/`—and complete full v1.1 **T05** verification across API + Codex + Antigravity adapters.

**Blocked by:** 06a: B6a — Codex/Antigravity 原子幂等文件队列与统一任务信封

**Status:** ready-for-agent

- [ ] Loads credentials strictly read-only from WSL-isolated `~/.ckb_runtime/secrets.env` (or explicit external path via env var), with automated assertions proving secrets are never copied into the repo, written to ledgers/logs, or printed in plaintext.
- [ ] Enforces CheckPoint-0.1 API rules: native `enable_search` hard-disabled for all G2/G3 models (routing retrieval exclusively through B5 Structured Retrieval Gateway), `scnet_max` rejected from formal matrix runs (`include_in_formal_benchmark = false`), relaxed `max_tokens` (preventing thinking-model JSON truncation), ledger-first persistence before JSON parsing, and separate recording of `prompt_tokens`, `completion_tokens`, `reasoning_tokens`, `total_tokens`, and `AMBIGUOUS_BILLING` timeouts.
- [ ] Persists `run_ledger.jsonl` and raw responses exclusively under `../Thesis_Runtime/thesis_wave1b/`, never modifying read-only historical `../../CKB_RuntimeData/llm_benchmark/llm_usage_ledger.jsonl` (or any path under `../../CKB_RuntimeData/`).
- [ ] Integrates G2/G3 bounded gateway tool-calling loop and G4 retrieval-free execution under the same `task.json` / `response.json` / `provenance.json` contract used by Codex and Antigravity.
- [ ] Passes full v1.1 **T05** acceptance test suite demonstrating checkpoint resume, idempotent duplicate import, wrong `run_id`/hash quarantine, immutable raw responses, failed-attempt tracing, and unified dev-task end-to-end records across API, Codex, and Antigravity adapters (mocked transport + optional dry-run validation without spending formal quota).
