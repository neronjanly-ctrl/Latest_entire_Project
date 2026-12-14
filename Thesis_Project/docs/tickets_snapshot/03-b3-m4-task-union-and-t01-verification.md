# 03: B3 — 64 靶点与原 20 案例四层主键去重并集及 T01 验收

**What to build:** Deliver the union, four-layer primary-key deduplication, connected-component clustering, and leak-free metadata complexity pre-tagging pipeline across `src/history_audit/` and `src/m4_benchmark/` that merges `P64`/`C64` with the 20 historical M4 benchmark cases (`P20`/`C20`), writes `m4_task_inventory.tsv` and `input_variant_manifest.tsv` under `../Thesis_Runtime/m4_benchmark/`, and passes the full v1.1 **T01** acceptance check.

**Blocked by:** 02: B2 — 64 靶点两轮全量 PDB 库存盘点

**Status:** ready-for-agent

- [ ] Enforces four-layer primary-key separation: `PDB Structure` (`pdb_id`, `|P64 ∪ P20|`), `M4 Task` (`case_id` ↔ `target_uniprot + pdb_id`, `|C64 ∪ C20|`, never merging distinct target proteins sharing one PDB), `Input Variant` (`input_variant_id` + `input_hash` per task, merging identical hashes with multi-source tags so multiple versions never inflate task count), and `Logical Execution Unit` (`run_id` separated from transport `attempt_id`, with 344 legacy calls archived outside new budget).
- [ ] Selects at most one primary frozen input variant per M4 Task: prefers the original replayable input for historical 16 Holdout regression cases and the latest complete protocol-compliant input for all other tasks, writing all variants to `input_variant_manifest.tsv`.
- [ ] Computes deterministic connected-component `cluster_id` linking tasks that share `target_uniprot` or `pdb_id`, plus leak-free metadata-only multi-label complexity pre-tags across the six v1.1 categories without consulting current-round model outputs or GT answers.
- [ ] Separates audit-only historical status columns from model-readable task fields, explicitly reporting `N_planned` and `N_available`.
- [ ] Passes full T01 automated acceptance tests (synthetic duplicate/multi-variant/shared-PDB/missing-input/read-only tests plus live read-only reconciliation report).
