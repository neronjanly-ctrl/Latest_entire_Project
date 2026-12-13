# RA-KDP Web-first fast-track implementation plan

**Prepared:** 2026-12-12  
**Target:** 2026-12-16  
**Canonical source:** `Thesis_Project/`  
**Working branch:** `web/ra-kdp-complete`

## 1. Objective

Complete and integrate the planned software implementation for both engineering waves—not merely prepare a Gate-A checklist—while preserving the frozen v1.1 scientific protocol and keeping local Windows/WSL worktrees untouched during web development.

The target includes A3–A7 and B3–B7 (B6a/B6b separately), integrated with A1/A2/B1/B2. The deliverable is a single canonical source tree with deterministic offline tests, adapter contracts, CLI/preflight and capacity dry-run. Real local toolchain checks, owner-signed curation, live quota pilot, and formal benchmark execution remain explicitly separate acceptance states.

## 2. Canonicalization

The uploaded archive contains:
- main baseline: A1;
- Wave 1A snapshot: A1/A2;
- Wave 1B snapshot: B1/B2;
- runtime evidence and the original `.scratch` ticket set.

GitHub previously held the three source copies but omitted `.scratch`. The web branch now consolidates A2 and B1/B2 source/config/schema/tests into `Thesis_Project/`. The two `Thesis_Project_wave1*` directories remain unchanged as historical snapshots. Do not copy `.git`, `.venv`, caches, compiled artifacts, credentials, or external historical assets into the canonical tree.

Frozen future Tickets are mirrored under `docs/tickets_snapshot/`; their content is not edited during implementation.

## 3. Work packages and dependency graph

### Wave 1A — W1 + W3

`A1 → A2 → {A3, A4, A5} → A6 → A7`

| Ticket | Deliverable | Main constraints |
|---|---|---|
| A3 | Disease evidence engine, study-cluster dedup, D1/D2/D3, two-stage human review queues, seed 20261211 | AI cannot sign human review; incomplete search is PENDING, not D3 |
| A4 | C01–C10 chemistry cleaning, RDKit parent normalization, endpoint conflict rules, 10/15/20 and Ki/Kd-only sensitivity | Keep Ki/Kd/IC50 separate; assay_type B only; F diagnostic only; full InChIKey |
| A5 | Experimental structure candidates, strict M4 Holo gate, Q1/Q2/QX, covalent/allosteric rules, pocket/conformation dedup and backfill | No silent covalent cleavage; no implicit ORTHOSTERIC; no Apo backfill |
| A6 | Seven-axis mapping, two-level non-redundancy, deterministic ≤200 panel, audit funnel, target cards, offline replay | No broad pathway ancestors/PPI expansion; cross-protein removal requires human signature; no transitive deletion |
| A7 | Production adapter, release validation/freeze, preflight, ten CLI commands, T01–T28 offline acceptance | Never call run_pipeline/WF1–WF3; use WF4/WF5 seam; raw input SHA check; mocks do not prove live tools |

### Wave 1B — W2 + W4

`B1/B2 → B3 → B4`  
`B5 → B6a → B6b`  
`B4 + B5 + B6b → B7`

| Ticket | Deliverable | Main constraints |
|---|---|---|
| B3 | P64/P20 union, four-level task/input/run identity, connected components, leak-free metadata tags, T01 | Never merge distinct targets sharing PDB; audit-only history hidden from model fields |
| B4 | Frozen stratified sampler, candidate manifest, isolated dev-pilot list, T03 | seed 20261211; cluster isolation; 16 holdouts never in dev; no formal N=80 before GATE-B |
| B5 | Structured Retrieval Gateway, allowlist, budgets, timeout/retry, cache and provenance, T04 | G2/G3 native search disabled; G4 hard-deny; no crawler; 8 logical requests, 10 records, 15s, one retry |
| B6a | DecisionProvider envelope and atomic Codex/Antigravity file queue | Atomic rename; idempotent import; quarantine mismatches; G0 physical isolation |
| B6b | Thin domestic API provider adapter and T05 | Read secrets only at runtime; never log credentials; ledger-first; scnet_max excluded |
| B7 | Capacity calculator, dev-pilot dry-run, 8–10 task pilot orchestration, week1_capacity_report | Must exclude 16 holdouts; require explicit owner approval before live quota; calculate both gross 800k soft cap and actual remaining quota |

## 4. Fast-track sequence (Dec 12–16)

| Date | Wave 1A | Wave 1B | Integration/review |
|---|---|---|---|
| Dec 12 | A3 core + A4 chemistry core + A5 structure core | B3 task union core + B5 gateway core | Canonical source consolidation; frozen Ticket snapshots; Gemini architecture challenge |
| Dec 13 | Complete A3/A4/A5 tests and A6 selection/replay | B4 sampler + B6a file queue | Cross-contract review; schema/hash/denominator checks |
| Dec 14 | A7 adapter/release/CLI/preflight | B6b provider adapter/T05 | CLI and end-to-end mocked contract tests; Gemini review of A-line and B-line |
| Dec 15 | A7 T01–T28 matrix, offline replay | B7 dry-run, capacity calculator/report generator | Full offline suite, fix review findings, prepare pilot authorization request |
| Dec 16 | Freeze code-complete A3–A7 package | Freeze code-complete B3–B7 package | Final Standards + Spec review, PR and GATE-A evidence package |

The schedule is aggressive and must be managed by dependency readiness, not by optimistic status labels. If a prerequisite is missing, implement the deterministic contract and report the real integration blocker; do not fabricate a PASS.

## 5. Test strategy

1. **Unit tests:** deterministic synthetic evidence, chemistry, structures, tasks, queues, budgets.
2. **Contract tests:** JSON Schemas, input hashes, output fields, exit codes, file path safety.
3. **Integration tests:** injected public API transport, mocked provider transport, end-to-end synthetic run, queue export/import, offline replay.
4. **Environment acceptance:** real historical 64-seed, historical roots, SYBYL-X, Docker/MCCS, OpenBabel, .NET WF4/WF5 and licensed tools. This cannot be claimed from the web sandbox.
5. **Live capacity pilot:** B7 dry-run first; live 8–10 tasks only after explicit owner confirmation and authorized credentials/runtime.

Current web sandbox lacks the owner's external historical roots and local toolchain. Existing A2/B1/B2 tests that require these assets must remain visibly BLOCKED/SKIPPED in the web environment, not weakened to manufacture green results. Historical WSL evidence remains historical evidence.

## 6. Release gates and interpretation

- **2026-12-16 GATE-A:** engineering implementation, inventory and capacity evidence are reviewed. The fast-track implementation target is broader than the minimal original startup checklist.
- **2026-12-23 GATE-B:** freeze scientific scope, G0-Ref, benchmark sample, prompts, permissions and formal model configuration before formal N=80/Plan B execution.
- **2027-01-10 GATE-C:** freeze implemented results, completed experiment data, offline replay and thesis evidence mapping.

No code-complete label implies PI sign-off, a successful local preflight, a live provider call, or completion of the formal benchmark.


## 7. File ownership matrix (frozen for the sprint)

| Area | Wave 1A owner | Wave 1B owner | Shared-change rule |
|---|---|---|---|
| `src/ra_target_selection/**` | A3–A7 | Read-only consumer | A-line owns implementation; B-line may request interface changes but must not patch independently. |
| `src/history_audit/**`, `src/m4_benchmark/**` | Read-only consumer | B3–B7 | B-line owns implementation; A-line may request interface changes but must not patch independently. |
| `src/common/**` | Shared | Shared | Any change requires a single cross-wave contract commit, tests for both consumers, and review before either wave proceeds. |
| `schemas/**`, `configs/**` | Shared contract | Shared contract | Ticket must name exact owned schema/config; no parallel edits. Scientific scope/threshold changes require owner sign-off. |
| `tests/**` | Own tests | Own tests | Tests follow the module owner; cross-wave contract tests require both owners' review. |
| `docs/adr/**`, `GLOSSARY.md`, master specs | Governance | Governance | Models may propose changes; only explicit owner-approved decisions may alter frozen science. |

Known duplication debt (do not opportunistically refactor during the sprint): atomic writers, targets_64 parsers/UniProt validators, and write-boundary guards exist in both waves. Record parity tests and converge the public contract before GATE-A; do not merge implementations without behavior-equivalence tests.

## 8. Gemini stage review gate

Each stage is reviewed against a pinned commit. The submission contains the exact base/head SHA, incremental diff (split by file when needed), full raw pytest output, and explicit failed/skipped node IDs. Only spec/contract violations, silent data loss, safety-boundary failures, failing tests, or missing required edge tests are Blockers. Style/readability observations are Non-blockers and enter a TODO register. Maximum two review/fix rounds per stage.

## 9. Stage 0 closeout prerequisites (2026-12-13)

Before A3/B3 business implementation begins, the canonical branch must contain the 11 original A3–A7/B3–B7 Ticket snapshots (including B6a/B6b) with a SHA-256 manifest. Drug-response name confirmation is disabled by default: the configured EFO allowlist remains empty until verified IDs are explicitly approved; `MONDO_EXACT` and `NAME_CONFIRMED` provenance are emitted separately, and GWAS risk discovery remains excluded.

The current web sandbox reports Python 3.13.5, pytest 9.0.2, PyYAML 6.0.3, jsonschema 4.26.0, and RDKit 2025.09.4. The project lock requires RDKit 2026.9.3. A4 deterministic tests may be labeled `PASS_WEB` only when they actually pass in this sandbox and every evidence record states the observed version mismatch; version-sensitive acceptance that requires the pinned 2026.9.3 build remains `BLOCKED_ENV` until that build is available. This is not a local WSL preflight and must never be reported as `PASS_LOCAL`.

A3/A4/A5 remain unopened until the project owner receives Gemini's Stage 0 `PASS` against the pinned closeout commit. Each later phase retains the four-stage pinned-SHA review gate and the two-round maximum.
