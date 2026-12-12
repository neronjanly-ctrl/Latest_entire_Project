# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root (`Thesis_Project/GLOSSARY.md`).
- **`docs/adr/`**: read ADRs that touch the area you're about to work in.

## File structure

Single-context repo (`Thesis_Project/`):

```text
Thesis_Project/
├── AGENTS.md
├── GLOSSARY.md
├── docs/
│   ├── agents/
│   ├── adr/
│   └── audits/
├── specs/
├── configs/
├── schemas/
├── src/
└── tests/
```

## Use the glossary's vocabulary

When your output names a domain concept (in a ticket title, a schema field, a test name, or a thesis report), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, either reconsider whether you're inventing duplicate language or note it for `/domain-modeling`.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0002 (modular CKB_process_v2 adapter), but worth reopening because…_
