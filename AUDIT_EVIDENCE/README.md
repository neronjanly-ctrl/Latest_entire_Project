# Audit evidence package — first batch

All materials audit the immutable source commit `05337b302636986172815dfd79b7844b51243b26`.

## First-batch files

- [00_BASELINE_OVERVIEW.md](00_BASELINE_OVERVIEW.md) — complete commit list, 62-file diff-stat equivalent, protected-boundary checks, CI runs, dependency evidence and Wave 1B correction.
- [01_A3_DISEASE_EVIDENCE.diff](01_A3_DISEASE_EVIDENCE.diff) — combined A3 source, tests and workflow (retained as an earlier consolidated view).
- [02_diff_a3_src.txt](02_diff_a3_src.txt) — A3 production source Diff, separately exported.
- [03_diff_a3_tests.txt](03_diff_a3_tests.txt) — A3 test Diff, separately exported.
- [01A_A3_A5_SHARED_CURATION.diff](01A_A3_A5_SHARED_CURATION.diff) — shared curation-signature dependency imported by both A3 and A5.
- [02_A4_CHEMISTRY.diff](02_A4_CHEMISTRY.diff) — combined A4 source, tests and workflow (retained as an earlier consolidated view).
- [04_diff_a4_src.txt](04_diff_a4_src.txt) — A4 production source Diff, separately exported.
- [05_diff_a4_tests.txt](05_diff_a4_tests.txt) — A4 test Diff, separately exported.
- [03_A5_STRUCTURE_QUALITY.diff](03_A5_STRUCTURE_QUALITY.diff) — A5 source, tests and workflow.
- [04_A3_A4_A5_CI_RAW_OUTPUT.txt](04_A3_A4_A5_CI_RAW_OUTPUT.txt) — original GitHub Actions job logs for A3/A4/A5.

## Integrity boundary

This evidence branch was created from the exact audited HEAD and contains review materials only. It does not modify `web/ra-kdp-complete`, `main`, or PR #1.

- Audited source SHA: `05337b302636986172815dfd79b7844b51243b26`
- Evidence branch: `audit/evidence-a3-a5-05337b302636`
- Source branch HEAD and PR #1 head must be rechecked before audit; at last verification both still matched the audited SHA.
- The four separately exported A3/A4 Diff files are each below 120,000 bytes and 2,200 lines. Their GitHub Compare API patch additions/deletions were checked against the API per-file counts.

Review the immutable source SHA in the overview before interpreting any evidence.
