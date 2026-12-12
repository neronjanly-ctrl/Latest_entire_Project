# Finite Stratified M4 Matrix, G0-Ref Reference Protocol, Structured Retrieval Gateway, and Free-API Reuse

The expanded M4 five-model comparison separates full read-only inventory auditing (all 64-target PDBs + 20 cases, plus G1 rule coverage) from a pre-frozen stratified LLM benchmark matrix (default `N=80`, max `120`, with pre-frozen Plan B joint subset `24–40` if Week-1 capacity gate fails), evaluated against an **Evidence-Anchored Adjudicated Reference (`G0-Ref`)** plus reference-free physical metrics, using one local Structured Retrieval Gateway (with native web search disabled across all G2/G3 models) and an atomic file-queue adapter (`inbox`/`outbox`) for Codex and Antigravity.

## G0-Ref Three-Layer Construction (CheckPoint-0.1)

`G0-Ref` MUST be named **证据锚定的人机协同参考标准（Evidence-Anchored Adjudicated Reference, G0-Ref）** and MUST NEVER be described as "纯人工专家盲标" or "双盲双人标注":

1. **Deterministic pre-parsing**: use `gemmi` / RCSB API to extract covalent bonds (`struct_conn`), resolution, missing residues, `altloc`, common crystallization artifacts, and biological assembly metadata.
2. **Offline dual-LLM evidence gathering + PI adjudication**: Gemini and GPT independently analyze raw RCSB/UniProt/primary-literature evidence (strictly isolated from formal M4 benchmark prompts and evaluated model outputs) with mandatory primary citations (`evidence_refs`); the principal investigator verifies citations and adjudicates every disagreement. Every record stores `adjudication_source` (`DETERMINISTIC_ONLY | DUAL_LLM_AGREE_VERIFIED | DUAL_LLM_CONFLICT_HUMAN_RESOLVED`) and `evidence_refs`.
3. **Reference-free physical metrics in parallel**: report M5/M6 execution success rate, valid `proto`/`resproto` generation rate, and cognate redocking `RMSD <= 2.0 Å` alongside `G0-Ref` accuracy, transparently disclosing and mitigating potential model-family bias toward Codex / Antigravity in the Methods and Limitations sections.

## Free API Reuse & Execution Constraints (CheckPoint-0.1)

- **Isolated credentials & external ledgers**: Wave 1B reads WSL-isolated `~/.ckb_runtime/secrets.env` (Bailian + SCNet free quotas) read-only; never copy secrets into the repo or print plaintext values. Write call ledgers and raw responses outside the repo under `CKB_RuntimeData` (or external runtime root).
- **Uniform search disabling**: because `glm-5.4` does not support native `enable_search`, disable native web search for ALL G2/G3 models and route all retrieval exclusively through the B5 Structured Retrieval Gateway to preserve cross-family fairness.
- **Thinking-model token budgeting**: relax `max_tokens` on default reasoning/thinking models to prevent JSON truncation; the Week-1 capacity pilot MUST measure true average token consumption including thinking tokens against the 800k soft token cap to verify whether Plan A is feasible.
- **Model exclusion**: `scnet_max` remains `include_in_formal_benchmark = false` and does not enter the formal five-environment main matrix.

## Considered Options

- **Running all 5 models × 3 LLM groups on every PDB across all 64 targets**: rejected because total calls (`15N + 35n_a`) and adjudication hours exceed the 30-day schedule and free/local quotas.
- **Claiming pure double-blind human annotation for G0 or letting some models use native web search**: rejected because single-PI staffing requires honest human-AI evidence-anchored adjudication (`G0-Ref`), and asymmetric native search breaks G2/G3 comparability (`glm-5.4` lacks `enable_search`).
- **Labeling local Codex/Antigravity runs as paid API calls in provenance logs**: rejected because provenance must never fabricate unexecuted API calls; main thesis prose stays concise ("five representative models integrated via a unified task adapter interface"), while `provenance.json` and supplementary tables truthfully record adapter modes, model IDs, and constraints.

## Consequences

- GATE-A (`week1_capacity_report.md`) is a mandatory prerequisite before locking Plan A vs Plan B at GATE-B, explicitly accounting for thinking-token consumption against the 800k soft cap.
- Every benchmark report distinguishes `N_planned`, `N_available`, `N_selected`, `N_evaluable`, and `N_executed`, keeps `G0-Ref` isolated from model-readable workspaces, and pairs `G0-Ref` accuracy with reference-free physical metrics.
