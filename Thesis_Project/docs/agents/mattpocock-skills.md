# Matt Pocock Skills — web execution adaptation

Upstream: https://github.com/mattpocock/skills

This document adapts the upstream workflows to the current GitHub-first environment. The original `SKILL.md` files are the process reference. This chat does not expose a native Matt Pocock Skill runtime or local sub-agent launcher; following a skill means applying its documented procedure, not claiming that a native slash command or local plugin was executed.

## Required workflows

### `implement`

For each original Ticket:
1. Identify the exact ticket ID/title and read its frozen snapshot plus cited v1.1 sections, GLOSSARY, AGENTS, and relevant ADR.
2. Confirm the ticket's dependency gates and allowed file ownership.
3. State the public seams and acceptance tests before coding.
4. Implement one vertical slice at a time using `tdd`.
5. Run focused tests during development, then the applicable offline suite.
6. Commit the ticket-sized change to `web/ra-kdp-complete`.
7. Perform separate Standards and Spec review; fix findings before advancing the dependency frontier.

### `tdd`

- Test observable behavior through public interfaces.
- Agree the seam before adding tests.
- Use RED → GREEN → REFACTOR in small vertical slices.
- Keep mocks at system boundaries (external APIs, clock/randomness, filesystem where necessary); do not mock internal project modules.
- Avoid tautological assertions, implementation-coupled tests, and mock drift.
- Use independent literals, frozen examples, schema contracts, and recorded public response fixtures as test oracles.
- Do not write a large batch of speculative tests before implementing the first slice.

### `code-review`

Run two distinct review axes against a pinned commit:
- **Standards:** AGENTS, GLOSSARY, ADRs, package conventions, safety boundaries, maintainability, duplication, and code smells.
- **Spec:** every originating Ticket requirement, v1.1 section, acceptance case, failure mode, and explicit out-of-scope item.

Report findings separately; do not let a pass on one axis conceal a failure on the other. GPT performs a documented self-review. Gemini is the independent external reviewer when the owner relays its findings. Do not call GPT's self-review an independent review.

### `grill-with-docs`

Use only for a genuine unresolved design/scientific decision. Ask focused questions, preserve the frozen spec, and write an ADR only when the decision changes a durable interface or trade-off. Do not reopen already frozen architecture or generate new meta-documentation by default.

### `diagnosing-bugs`

Build a deterministic failing reproduction first; minimise it; list falsifiable hypotheses; change one variable per probe; add a regression test at the correct public seam; rerun the original reproduction; remove debug instrumentation.

### `research`

Use when an implementation depends on changing external API contracts or model/provider behavior. Prefer official provider/API docs, record checked date and source version, and distinguish confirmed behavior from assumptions. Never invent endpoint support or quota.

### `handoff`

At each ticket boundary record: branch, base/head commit, ticket ID, files changed, exact test commands/results, blocked environment prerequisites, unresolved Gemini findings, and next unblocked ticket. Do not duplicate full specs or secrets in the handoff.

## Ticket routing for this project

| Work | Primary workflow | Additional workflow |
|---|---|---|
| A3–A7 | `implement` + `tdd` | `code-review`; `grill-with-docs` only for unresolved science decisions |
| B3–B7 | `implement` + `tdd` | `code-review`; `diagnosing-bugs` for adapter/ledger failures |
| Cross-wave integration | `code-review` | `handoff` |
| External API/provider contract | `research` | `tdd` contract tests |

## Evidence labels

Use only these distinctions:
- `PASS_WEB`: test actually passed in the web sandbox.
- `PASS_LOCAL`: test actually ran in the owner's local WSL/Windows environment and evidence was supplied.
- `BLOCKED_ENV`: required historical root, licensed tool, provider credential, or local runtime is unavailable.
- `NOT_RUN`: not executed.
- `PENDING_HUMAN`: requires owner scientific review or explicit authorization.

A mocked adapter test is not a live integration test. A completed code module is not a scientific sign-off.
