# Audit evidence package — first batch

All materials audit the immutable source commit `05337b302636986172815dfd79b7844b51243b26`.

## First-batch files

- [00_BASELINE_OVERVIEW.md](00_BASELINE_OVERVIEW.md) — complete 165-commit list, 62-file diff-stat equivalent, protected-boundary checks, CI runs, dependency evidence and Wave 1B correction.
- [01_A3_DISEASE_EVIDENCE.diff](01_A3_DISEASE_EVIDENCE.diff) — A3 production source, tests and workflow.
- [01A_A3_A5_SHARED_CURATION.diff](01A_A3_A5_SHARED_CURATION.diff) — shared curation-signature dependency imported by both A3 and A5.
- [02_A4_CHEMISTRY.diff](02_A4_CHEMISTRY.diff) — A4 production source, tests and workflow.
- [03_A5_STRUCTURE_QUALITY.diff](03_A5_STRUCTURE_QUALITY.diff) — A5 candidate ranking, structure-quality engine, tests and workflow.
- [04_A3_A4_A5_CI_RAW_OUTPUT.txt](04_A3_A4_A5_CI_RAW_OUTPUT.txt) — original GitHub Actions job logs for A3/A4/A5.

## Integrity boundary

This evidence branch was created from the exact audited HEAD and contains only review materials. It does not modify `web/ra-kdp-complete`, `main`, or PR #1.

- Audited source SHA: `05337b302636986172815dfd79b7844b51243b26`
- Evidence branch: `audit/evidence-a3-a5-05337b302636`
- Evidence branch is separate from the audited source branch; use its current tip to access the complete evidence set.

Review the source SHA in the overview before interpreting any evidence.
