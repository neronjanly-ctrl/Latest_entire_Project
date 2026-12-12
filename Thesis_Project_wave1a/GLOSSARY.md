# RA-KDP Master Thesis Domain

Shared domain vocabulary for rheumatoid arthritis (RA) target selection, automated structure/chemistry curation, M4 expanded benchmarking, and chemogenomics application studies.

## Language

### Biological & Resource Entities

**Target**:
A single canonical human protein identified by `target_id = "UP:" + canonical_uniprot_accession` (NCBI Taxonomy 9606).
_Avoid_: Gene, protein family, complex, raw database hit

**Candidate Gene**:
An unresolved or pre-screening gene/symbol record discovered from a disease source before human protein identity resolution and evidence filtering.
_Avoid_: Target, Core Target

**PDB Structure**:
A single experimental structural entry from RCSB PDB identified by an opaque PDB ID string and file hash (excluding predicted models such as AlphaFold).
_Avoid_: Target, Model

**Receptor-Pocket Model**:
A docking-ready computational payload bound to a specific **Target**, **PDB Structure**, biological assembly, ligand-defined pocket with explicit `site_type` (`ORTHOSTERIC | ALLOSTERIC`), non-covalent default (`COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING`), and model version (`1–3` non-redundant models per **Core Target**).
_Avoid_: PDB Structure, raw ACCEPT hit, silent covalent cleavage

**Reference Active Compound**:
A standardized, desalted, stereochemistry-preserving organic parent small molecule (`MW <= 1500 Da`, key = full Standard InChIKey) with direct human single-protein Binding activity (`assay_type=B`, `confidence_score=9`, `Ki`/`Kd`/`IC50`, `=`, pure molar units converted to `0 < value <= 10000 nM`, `pActivity >= 5.0`, same-endpoint conflict-free with `Kd/Ki > IC50` priority) and a valid generated FP2 fingerprint.
_Avoid_: Activity row, raw ChEMBL record, Functional/F-class assay record, provisioned compound

**Pathological Axis**:
One of the seven frozen RA functional domains (`A01`–`A07`: JAK-STAT, TNF/NF-κB, BTK/SYK, IL-6/IL-17, Arachidonic acid/COX, Citrullination/autoantibody, Bone remodeling/synovial invasion) mapped via versioned specific Reactome/GO/curated literature evidence.
_Avoid_: Generic immune pathway, PPI neighborhood

### Selection States (Single Formal Library)

**Candidate Set (`C(t)`)**:
The Stage-1 set of **Targets** discovered from frozen RA sources (including the 64 historical seeds) that pass canonical human protein identity normalization.
_Avoid_: Layer 1 database

**Evidence-Supported Set (`E(t)`)**:
The Stage-2 subset of **Candidate Set (`C(t)`)** **Targets** graded `D1` (direct RA evidence) or `D2` (≥2 independent mechanistic/perturbation study clusters).
_Avoid_: Layer 2 resource, browseable database

**Eligible Set (`Eligible(t)` / `Prequalified`)**:
The Stage-3A subset of **Evidence-Supported Set (`E(t)`)** **Targets** passing both the `≥15` **Reference Active Compound** threshold and the confirmed small-molecule Holo structure/pocket quality gate (`Q1` or `Q2`).
_Avoid_: Core Target, Released Target

**Core Target (`Core(t)` / `Released`)**:
A **Target** from the **Eligible Set (`Eligible(t)`)** selected into the ≤200 panel after non-redundancy and **Pathological Axis** selection, with `1–3` produced **Receptor-Pocket Models**, successful docking and similarity smoke tests, index consistency, and final human review sign-off.
_Avoid_: Prequalified target, M4 ACCEPT target, 64 baseline target

**Lightweight Audit Trail**:
The minimal reproducible ledger (`candidate_audit.tsv`) recording stage statuses, primary/secondary exclusion codes, evidence pointers, and hashes for non-core candidates without building a secondary resource layer.
_Avoid_: Layer 2 product, exploration database

### Evaluation & M4 Benchmark Units

**M4 Task (`case_id`)**:
A single structure-curation judgment unit defined by `target_uniprot + pdb_id`, independent of how many input snapshots or model runs touch it.
_Avoid_: PDB Structure, Model Call, Target

**Input Variant (`input_variant_id`)**:
A specific frozen input snapshot (identified by `input_hash`) for an **M4 Task (`case_id`)**; each task contributes at most one primary variant to the formal benchmark matrix.
_Avoid_: Independent sample, new M4 Task

**Logical Execution Unit (`run_id`)**:
One planned or executed evaluation cell uniquely keyed by `case_id + input_variant_id + group_id + provider_profile + replicate_id`; transport retries are tracked separately by `attempt_id`.
_Avoid_: Biological sample, API HTTP request

**Historical Manual**:
The legacy human-curated outputs from prior ExpA workflows, evaluated as a historical method and kept read-only without retroactive edits.
_Avoid_: G0 Reference, Ground Truth

**G0-Ref (`Evidence-Anchored Adjudicated Reference`)**:
The three-layer human-AI collaborative reference standard for sampled **M4 Tasks (`case_id`)** built from deterministic `gemmi`/RCSB pre-parsing, isolated offline dual-LLM evidence gathering, and principal-investigator verification/conflict adjudication (`adjudication_source` + `evidence_refs`), paired with reference-free physical metrics (M5/M6 execution, valid proto/resproto, redocking `RMSD <= 2.0 Å`).
_Avoid_: 纯人工专家盲标, 双盲双人标注, Historical Manual, LLM self-judge

**Structured Retrieval Gateway**:
The unified read-only local facade over public scientific APIs (RCSB PDB, PDBe/SIFTS, UniProt, Europe PMC) enforcing per-task query budgets, timeouts, caching, and provenance logging for G2/G3 across all five environments.
_Avoid_: Open web crawler, free browser search

**Strict ACCEPT**:
The verified Holo gate requiring `COMPLETED`, `effective_decision_status=ACCEPT`, `ligand_status=CONFIRMED`, no unresolved `NEEDS_REVIEW`, no deterministic fallback downgrade, non-empty hash-verified receptor/ligand PDBs, complete decision/evidence files, and valid Mode-B validation report.
_Avoid_: Ligand-file existence check, provisional pass
