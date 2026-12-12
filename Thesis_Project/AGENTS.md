# RA-KDP Master Thesis Project — Agent Steering Guide

Single source of truth for Codex and Antigravity working inside `CKB_MAS/Thesis_Project`.

## North Star & Hard Boundaries

- **Master spec (only authority)**: `RA_KDP_硕士论文总体项目说明书_v1.1.md`. All configs, code, and sub-specs obey v1.1 scientific gates, denominators, and claim boundaries.
- **Six thesis pillars (never drift)**:
  1. **Core target panel (≤200, no floor)**: pathway representativeness across 7 RA axes + justified non-redundancy + evidence-driven scale, giving reviewers a traceable reason for every target supporting RA-KDP dual-branch computing.
  2. **Four independent evidence chains**: Biomedical Evidence (A), Chemogenomics Resource (B), Automation Processing (C), Intelligent Decision-Making (D) — never collapse into one metric.
  3. **Three-step reproducible selection, single formal library**: Disease Panorama → Evidence-Supported → Chemogenomics Core. Unusable candidates are **not** stored as a Layer 2 resource; keep only lightweight audit rows.
  4. **Expanded M4 benchmark (64 targets + 20 cases)**: full read-only inventory + G1 coverage; pre-frozen stratified sample (default N=80, max 120, or Plan B fallback) for `G0-Ref` and `G1–G4` across 5 models/environments (Qwen/DeepSeek/GLM via read-only `~/.ckb_runtime/secrets.env` + GPT/Codex & Gemini/Antigravity file-queue adapters; `scnet_max` excluded via `include_in_formal_benchmark=false`). Native web search is disabled on all G2/G3 models (all route via B5 Structured Retrieval Gateway). Never call `G0-Ref` pure double-blind human annotation; pair `G0-Ref` with reference-free physical metrics (M5/M6, proto/resproto, redocking `RMSD <= 2.0 Å`). Thesis prose stays concise ("unified task adapter interface"), while `provenance.json` and supplementary tables record true execution paths without fabricating API calls.
  5. **Application study**: FDA-approved small molecules (primary) + natural products (secondary), seeking wet-lab-worthy novel hypotheses rather than repeating known discoveries.
  6. **Eight-chapter thesis mapping**: keep all outputs directly traceable to Chapters 1–8 tables, figures, and asset hashes.
- **Read-only historical roots & secrets**: never modify `../CKB_DataProcess`, `../CKB_process_v2`, `../ExpA`, `../ExpA_v2`, or historical data in `../CKB_RuntimeData`. Read `~/.ckb_runtime/secrets.env` strictly read-only — never copy keys into git or print plaintext secrets. Write all new run artifacts and ledgers outside this repo under `../Thesis_Runtime/` (or designated `CKB_RuntimeData` run subdirs).
- **CheckPoint-0.1 frozen rules**: `C03` mandatory `assay_type=B` (`F` diagnostic only), `C09` organic small-molecule cap `MW <= 1500 Da` (`1000 Da` flag), `Kd/Ki > IC50` (`CROSS_ENDPOINT_SHIFT` vs `ACTIVITY_CONFLICT`) + Ki/Kd-only sensitivity + `> 30000 nM` inactive audit subtable, S2 two-stage review funnel (seed `20261211`), covalent default `COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING`, `site_type: ORTHOSTERIC | ALLOSTERIC`, and canonical `plan_sha256` (`src/common/hashing.py`).
- **Python runtime**: Windows `PATH` defaults to Python 3.6.8 — **do not use bare `python`**. Target environment for Wave 1A/1B is **WSL Ubuntu Python 3.12 + independent `Thesis_Project/.venv` with pinned RDKit** (fallback Windows `RA_env` Python 3.11 only if WSL network proxy blocks installs; verify in Ticket A1).

## Navigation Pointers

- Master baseline & GATE-A/B/C rules: `RA_KDP_硕士论文总体项目说明书_v1.1.md`
- Joint W1+W3 implementation spec: `specs/01_RA_Target_Selection_Implementation_v1.1.md`
- `CKB_process_v2` & `.NET WF0–WF5` interface audit: `docs/audits/M0_implementation_audit.md`
- Shared machine-readable configs & schemas: `configs/`, `schemas/`
- Code packages: `src/ra_target_selection/` (W1+W3), `src/history_audit/` (W2), `src/m4_benchmark/` (W4), `src/common/` (shared schemas/I/O)

## Execution Discipline & Human Gates

- Drive implementation with TDD (`/tdd`) against pre-agreed seams and close every ticket with dual-axis review (`/code-review`: Standards + Spec).
- Pause for human approval at every gate (**CheckPoint-0**, **GATE-A** 2026-12-16, **GATE-B** 2026-12-23, **GATE-C** 2027-01-10) and whenever a scientific threshold, Plan A/B choice, or human curation sign-off is required.
- Keep sessions inside the ~150k token smart zone: start each `/implement` ticket in a fresh session, and use `/handoff` when switching between Antigravity and Codex.

## Agent skills

### Issue tracker

Local markdown files under `.scratch/<feature-slug>/` (one file per ticket under `issues/<NN>-<slug>.md`). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five canonical triage roles (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout (`GLOSSARY.md` and `docs/adr/` at the `Thesis_Project` repo root). See `docs/agents/domain.md`.


## Web-first implementation sprint (2026-12-12)

For the current owner-authorized sprint, follow [web-first-development.md](docs/agents/web-first-development.md) and [mattpocock-skills.md](docs/agents/mattpocock-skills.md). The canonical web source is this `Thesis_Project/` tree; the sibling `Thesis_Project_wave1a/` and `Thesis_Project_wave1b/` folders are frozen historical snapshots. Do not request local Git operations as a prerequisite. Work on the GitHub branch `web/ra-kdp-complete`, keep A3–A7 and B3–B7 ticket boundaries, and report web-sandbox tests separately from local environment acceptance and human scientific sign-off. The v1.1 scientific rules and GATE-B/GATE-C dates remain unchanged.
