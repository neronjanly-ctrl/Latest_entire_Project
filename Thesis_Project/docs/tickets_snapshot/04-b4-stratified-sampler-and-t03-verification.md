# 04: B4 — 分层抽样配置、确定性分层抽样器及 T03 验收

**What to build:** Author machine-readable `configs/benchmark_sampling_plan.yaml` and implement the deterministic stratified sampler in `src/m4_benchmark/` that consumes `m4_task_inventory.tsv` + `input_variant_manifest.tsv`, generates a pre-GATE-B candidate `benchmark_manifest.tsv` and an isolated 8–10 task dev-pilot list under `../Thesis_Runtime/m4_benchmark/`, and passes the full v1.1 **T03** acceptance check.

**Blocked by:** 03: B3 — 64 靶点与原 20 案例四层主键去重并集及 T01 验收

**Status:** ready-for-agent

- [ ] `configs/benchmark_sampling_plan.yaml` freezes seed `20261211`, default `N=80` (optional `100`/`120`, hard max `120`; `N` includes historical regression and excludes dev tasks), Plan B joint subset range (`24–40`), mechanism ablations (`n_a=10`, `n_r=8`, zero-call offline Validator replay), `scnet_max` formal exclusion (`include_in_formal_benchmark: false`), and formal Plan A/B call formulas.
- [ ] Encodes CheckPoint-0.1 **G0-Ref (证据锚定的人机协同参考标准 / Evidence-Anchored Adjudicated Reference)** three-layer protocol metadata (`adjudication_source` enum, `evidence_refs`, paired reference-free physical metrics M5/M6 / `proto`/`resproto` / redocking `RMSD <= 2.0 Å`, pre-freeze substitution log, and `GT_UNRESOLVED` handling) with zero references to pure double-blind human annotation.
- [ ] Performs cluster-level split isolation (`cluster_id` never split between dev and formal evaluation), strictly forbids any of the 16 historical Holdout cases from entering the dev/pilot pool, keeps historical regression clearly separated from post-freeze evaluation, and guarantees at most one primary `input_variant_id` per sampled task.
- [ ] Samples deterministically by complexity priority (rare complex strata first, standard Holo last; ≥5 per non-empty stratum when feasible, recording gaps honestly without fabricating samples), records selection probability or `NON_PROBABILITY_REPRESENTATIVE`, unselected reasons, target/cluster coverage, canonical manifest hash, and marks the Week-1 output `CANDIDATE_PRE_GATE_B` (hard-blocking formal N=80 launch before GATE-B).
- [ ] Passes full T03 acceptance tests verifying identical replay across repeated runs under the same inventory/config/seed, zero cluster leakage, zero holdout-in-dev leakage, single primary input variant per task, and exact denominator accounting (`N_planned`, `N_available`, `N_selected`, `N_evaluable`, `N_executed`).
