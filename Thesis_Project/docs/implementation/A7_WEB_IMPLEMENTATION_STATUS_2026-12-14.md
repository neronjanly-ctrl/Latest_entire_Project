# A7 Web Implementation Status — 2026-12-14

Branch: `web/ra-kdp-complete`

## Implemented in the canonical web tree

- `src/ra_target_selection/production_adapter.py`
  - validates the frozen structure-plan schema and canonical `plan_sha256`;
  - pre-verifies every queued raw structure file SHA-256 before any backend call or production output;
  - exposes an injected `ProductionBackend` seam for M4 → M5 → site-aware M6 → docking smoke;
  - routes `ORTHOSTERIC` and `ALLOSTERIC` to distinct output directories;
  - backfills failed candidates in frozen queue order and marks the unattempted tail `NOT_ATTEMPTED_POLICY`;
  - exposes the compliant CSV → native WF4/WF5 → actual queryable-parent count → similarity smoke seam.
- `src/ra_target_selection/release.py`
  - checks required source groups and unresolved configuration;
  - enforces seven-axis mapping readiness, D1/D2 and final-review status, 1–3 production models, ≥15 queryable FP2 parents and dual-branch smoke;
  - checks bidirectional equality among core target records, Proteins.csv target IDs, model target IDs and FP2 target IDs;
  - emits the 24-column `core_targets.tsv`, `structure_manifest.tsv`, `release_manifest.json` and `acceptance_manifest.json` only after validation PASS.
- `src/ra_target_selection/preflight.py`
  - provides read-only tool checks, historical seed SHA verification and endpoint probes;
  - `--offline` performs zero network calls and records endpoints as `NOT_RUN`;
  - unresolved releases and unavailable local tools remain blockers; no source release is fabricated.
- `src/ra_target_selection/cli.py` and `__main__.py`
  - exposes all ten frozen command names and the `ra-target-select` console entry point;
  - implements `preflight`, `select`, `validate`, `freeze` and `replay`;
  - `discover`, `normalize`, `evidence`, `qualify` and local `prepare` currently return explicit `BLOCKED_TECHNICAL` status where their live/source or local CKB runtime seam is not available. They do not report false success.

## Web-sandbox evidence

- A7 production/release/preflight/CLI plus T01–T28 coverage suite: **19 passed** on current branch HEAD.
- T01–T28 acceptance manifest is generated from actual pytest JUnit XML and uploaded as the `ra-kdp-t01-t28-acceptance` workflow artifact. The manifest reports the historical-root SHA check as `BLOCKED` in GitHub Actions; it does not promote that check to PASS.
- A6 full contract suite: **41 passed** on the A6 acceptance run; the full regression reruns these tests.
- Wave 1A + Wave 1B full offline regression: **371 passed, 2 skipped, 4 deselected** (373 selected), with the frozen RDKit/NumPy dependency lock installed.
- All **14 GitHub Actions workflows** attached to current branch HEAD completed successfully, including A3–A7, B3–B7 and full offline regression.
- Current branch HEAD at this status update: `88cab36dd969`.
- The full regression deliberately deselects four tests that require the owner's external read-only `EXP1_/ExpA_v2/inputs/targets_64.txt`. They remain `BLOCKED_ENV`, not PASS.
- No real SYBYL-X, Docker/MCCS, .NET WF4/WF5, historical data collection, live source freeze or bulk production was run in the web sandbox.

## Remaining A7 acceptance work

1. Wire `discover / normalize / evidence / qualify` to the existing source, identity and disease-evidence modules with resumable frozen-run semantics.
2. Wire `prepare` to a local injected CKB_process_v2 backend, including target-level panel revision after production failures.
3. Complete the T01–T28 acceptance aggregator and historical-root SHA guard using actual local runtime evidence; do not substitute mock data.
4. Run real read-only `preflight` in the owner's WSL environment and review `resolved_config.json` / `production_profile.json`.
5. Complete the dual Standards + Spec review and pause at CheckPoint-1 / GATE-A for owner approval.

## Gate boundary

A7 web code is not equivalent to local environment acceptance or scientific release. No live quota-spending pilot, scientific sign-off, GATE-A approval, or GATE-B/GATE-C transition is implied by these commits.
