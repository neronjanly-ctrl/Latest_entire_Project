# 06a: B6a — Codex/Antigravity 原子幂等文件队列与统一任务信封

**What to build:** Deliver the unified `DecisionProvider` task/response/provenance envelope and the offline-verifiable `LocalAgentDecisionProvider` atomic file queue (`inbox/<run_id>/task.json` and `outbox/<run_id>/<attempt_id>/response.json` + `provenance.json` + gateway log pointer) in `src/m4_benchmark/` for Codex and Antigravity execution, enforcing idempotent import, mismatch/duplicate quarantine, checkpoint-resume state transitions, and physical `G0-Ref` isolation.

**Blocked by:** 05: B5 — 统一 Structured Retrieval Gateway 配置、日志缓存及 T04 验收

**Status:** ready-for-agent

- [ ] Implements the full v1.1 `task.json`, `response.json`, and `provenance.json` envelopes (including `task_id`, `case_id`, `run_id`, `attempt_id`, `target_uniprot`, `pdb_id`, `input_variant_id`, `input_hash`, `group_id`, `provider_profile`, `replicate_id`, `prompt_version`, `schema_version`, `evidence_hash`, allowed gateway tool/budget protocol for G2/G3 vs forbidden retrieval for G4, actual execution mode, handling time, session/batch ID, and explicit `not_exposed`/`not_available` usage reporting without ever fabricating API calls).
- [ ] Writes all queue files via write-to-temp + atomic rename (`os.replace`) into external `../Thesis_Runtime/m4_benchmark/` queue roots and rejects any queue/workspace path that overlaps or exposes `G0-Ref` reference directories.
- [ ] Enforces pre-import identity & schema verification (`task_id`, `run_id`, `input_hash`, `group_id`, `provider_profile`, `replicate_id`, schema contract): idempotently handles duplicate submissions and quarantines mismatched/duplicate payloads without ever overwriting the original first-round visible response, archiving even schema-failing raw outputs.
- [ ] Tracks explicit logical lifecycle states (`PENDING`, `RUNNING`, `IMPORTED`, `VALIDATED`, `FAILED`, `NEEDS_REVIEW`) strictly separated from scientific correctness and runtime validation/human-override fields, supporting batch export/import, checkpoint resume, and per-attempt failure tracing.
- [ ] Passes comprehensive pure-offline TDD tests covering atomic write/resume, duplicate-import idempotency, mismatched identity/hash quarantine, raw-response immutability, G0-Ref physical isolation, and failed-attempt audit trails.
