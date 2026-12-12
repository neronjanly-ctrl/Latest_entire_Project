# Modular CKB_process_v2 Production Adapter and Direct WF4/WF5 Fingerprint Seam

W3 (`src/ra_target_selection/production_adapter.py`) will NOT invoke `CKB_process_v2/pipeline.py:run_pipeline()` or `M7/wf_runner.py:run_m7_for_target()` end-to-end. Instead, it will orchestrate `CKB_process_v2` at the module-function seam (`M2/M4/M5/M6/M8`) using a frozen `selected_structure_plan.json`, and will feed W1-compliant Python-cleaned compounds directly into `.NET WF4/WF5` (`BuildFingerprintDatabase` + `PrecomputeFingerprints`) via `<target>_ProvisionedCompounds.csv`.

## Considered Options

- **Calling `CKB_process_v2/pipeline.py:run_pipeline()` as a black box**: rejected after M0 source audit proved three incompatibilities: (1) `pipeline.py` runs `M3` live and ignores external structure plans; (2) `M4` stops at 3 ACCEPTs before `M5/M6`, so `M5/M6` failures cannot trigger backfill from the frozen candidate queue; (3) `M8.IsReadyForHunting` only checks `.fp2` file presence without verifying the 15-molecule threshold.
- **Reusing legacy `.NET WF1–WF3` (`ProcessChemblActivityData` + `ProvisionLigandsForDocking`)**: rejected after reading their C# source proved seven direct violations of W1/v1.1 chemistry rules (drops `Kd`, includes `EC50`/`Activity`/`Inhibition`, treats `1000–10000 nM` as moderate instead of active, accepts censored `<`/`<=`/`~` relations, skips `confidence_score=9` and `assay_type=B`, deduplicates by raw ChEMBL ID instead of parent Standard InChIKey, sums conflicting activities, and has a `ug.mL-1` column-index bug using `fields[2]`).
- **Rewriting RA-KDP binary `.fp2` serialization in Python**: rejected because `WF4` (`BuildFingerprintDatabase`) and `WF5` (`PrecomputeFingerprints`) only read `ID,Smiles,IsActive` from `<target>_ProvisionedCompounds.csv` (filtering `ID.StartsWith("CHEMBL")`), giving a clean, zero-drift native seam into the existing RA-KDP web platform without modifying any historical DLLs.

## Consequences

- `../CKB_process_v2` and `C:/RA-KDP/GenericComputationPlatform` stay strictly read-only.
- W3's Python `chemistry.py` owns all W1 filtering, parent InChIKey deduplication, conflict detection, and 10/15/20 sensitivity accounting, then writes compliant `<target>_ProvisionedCompounds.csv` for WF4/WF5 native `.fp2` generation and M8 workload assembly.
