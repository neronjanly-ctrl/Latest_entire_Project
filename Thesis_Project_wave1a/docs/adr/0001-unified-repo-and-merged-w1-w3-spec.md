# Unified Thesis_Project Layout and Merged W1+W3 Implementation Spec

We consolidate all new code, configs, schemas, and tests under one git-tracked root (`Thesis_Project/{specs,configs,schemas,src,tests}`) and treat `specs/01_RA_Target_Selection_Implementation_v1.1.md` as the joint implementation spec covering both W1 (target inclusion protocol) and W3 (target selection & production), instead of writing six separate long prose specs before coding.

## Considered Options

- **Six separate sub-project specs and isolated package roots** (e.g., `Thesis_Project/target_selection/` separate from W2/W4): rejected because W1–W4 share core schemas (`target_id`, status codes, `selection_config.yaml`, `release_manifest.json`) and duplicating W1/W3 into `01` and `03` creates spec drift under a 30-day freeze deadline (2027-01-10).
- **Keeping `Thesis_Project` outside version control**: rejected because `/code-review`, `/implement-spec`, and Section 11.4 computational freeze require reproducible commit hashes and clean diffs (while keeping `../Thesis_Runtime/` strictly outside git).

## Consequences

- `src/` hosts clear top-level packages (`common`, `ra_target_selection`, `history_audit`, `m4_benchmark`) sharing one `configs/` and `schemas/` directory.
- W2 and W4 deliver the v1.1 Week-1 startup bundle (machine-readable configs, inventories, capacity report) plus concise protocol notes rather than multi-thousand-line prose specs ahead of code.
