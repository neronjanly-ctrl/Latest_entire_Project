# RA-KDP Stage 0 → A3/A4/A5 Audit Evidence

## 0. Immutable audit coordinates

- Repository: https://github.com/neronjanly-ctrl/Latest_entire_Project
- Frozen Stage 0 baseline: `ec6501b50d2c94eff4706651e9ec617903ee38c3`
- Audited branch: `web/ra-kdp-complete`
- Audited HEAD: `05337b302636986172815dfd79b7844b51243b26`
- Pull Request #1: https://github.com/neronjanly-ctrl/Latest_entire_Project/pull/1
- PR state at evidence generation: `open`; draft: `true`; PR head SHA matches audited HEAD: `true`
- Evidence package branch: `audit/evidence-a3-a5-05337b302636` (created from the exact audited HEAD; does not change the audited branch or PR).
- Compare API: `ec6501b50d2c94eff4706651e9ec617903ee38c3...05337b302636986172815dfd79b7844b51243b26`

## 1. Baseline increment summary

- Commits ahead: **165**
- Files changed: **62**
- Additions: **16659**
- Deletions: **0**
- Compare status: `ahead`
- Merge base: `ec6501b50d2c94eff4706651e9ec617903ee38c3`

### 1.1 Protected-boundary self-check

| Boundary | Changed in compare range? |
|---|---|
| `src/history_audit/**` | **NO** |
| `Thesis_Project_wave1a/**` | **NO** |
| `Thesis_Project_wave1b/**` | **NO** |
| `dependency lock files` | **NO** |
| `tests/test_config_and_env.py` | **NO** |
| `tests/test_identity_and_scopes.py` | **NO** |

The four external historical-asset tests are not modified in this compare range. The frozen lock file `Thesis_Project/configs/requirements_wave1a.lock` is also unchanged. `Thesis_Project/pyproject.toml` is modified (+4/0); it is not a lock file and must be reviewed separately as a shared packaging change.

### 1.2 Exact CI dependency evidence

Frozen lock contents and the completed A4/A5/full-regression job install logs show:

| Package | CI evidence |
|---|---|
| RDKit | `2026.9.3` (pinned in requirements_wave1a.lock; seen installed in A4/A5/full regression) |
| NumPy | `2.5.5` (pinned; seen installed in A4/A5/full regression) |
| Gemmi | **Not present in the frozen lock and not present in the captured successful-install package list** |
| Biopython | **Not present in the frozen lock and not present in the captured successful-install package list** |

Do not infer Gemmi or Biopython versions: the available CI evidence does not establish that either is installed. A3, A6's three dedicated workflows, and B3–B7's six dedicated workflows use `pip install -e ".[dev]"` and do not install the Wave 1A lock. A4, A5, A7 and the full offline regression install `configs/requirements_wave1a.lock`. Thus the pinned RDKit/NumPy versions are installed only in those four lock-based workflows; Gemmi and Biopython are not specified by the lock or project dependencies.

### 1.3 Four BLOCKED_ENV tests isolated by the full-regression workflow

The workflow explicitly deselects the following four tests (not PASS):
- `tests/test_config_and_env.py::test_verify_historical_targets_64_matches_m0_sha256_and_rejects_mismatch `
- `tests/test_identity_and_scopes.py::test_load_historical_seeds_parses_real_readonly_targets_64_and_validates_manifest `
- `tests/test_identity_and_scopes.py::test_historical_seeds_bridge_and_tsv_snapshot_loader `
- `tests/test_identity_and_scopes.py::test_review_missing_required_source_marks_run_source_incomplete `

Reason stated in the workflow: they require the owner's external read-only `EXP1_/ExpA_v2/inputs/targets_64.txt`; the asset is not copied into GitHub Actions. The two source test files `tests/test_config_and_env.py` and `tests/test_identity_and_scopes.py` are unchanged in this compare range.

### 1.4 GitHub Actions runs attached to the exact HEAD

The commit-specific GitHub Actions query returned 14 pull_request-event workflow runs; all completed successfully:

| Workflow | Run ID | Conclusion |
|---|---:|---|
| A3 disease evidence tests | 49203357085 | success |
| A4 chemistry cleaning tests | 49203357025 | success |
| B4 deterministic stratified sampler tests | 49203357023 | success |
| B7 capacity pilot dry-run tests | 49203357028 | success |
| A7 production adapter and release tests | 49203357089 | success |
| A6 full selection and replay contract tests | 49203357058 | success |
| A6 redundancy tests | 49203357088 | success |
| A6 axis mapping tests | 49203357052 | success |
| B6b domestic API adapter tests | 49203357075 | success |
| Wave 1A + Wave 1B full offline regression | 49203357070 | success |
| A5 structure quality and dedup tests | 49203357133 | success |
| B5 structured retrieval gateway tests | 49203357232 | success |
| B6a local agent queue tests | 49203357130 | success |
| B3 M4 task union tests | 49203357048 | success |

### 1.5 Ticket commit counts (commit subject classification)

- A3: 4 commits
- A4: 5 commits
- A5: 10 commits
- A6: 57 commits
- A7: 35 commits
- B3: 4 commits
- B4: 7 commits
- B5: 11 commits
- B6a: 7 commits
- B6b: 10 commits
- B7: 11 commits
- CI: 2 commits

Important: these are commit-subject counts, not independent audit approvals. The repository compare contains implementation and tests for **B3, B4, B5, B6a, B6b and B7**. Therefore Wave 1B cannot be described as “not started”; the existence of code/tests/workflows does not itself prove scientific or production acceptance.

## 2. Full commit list (165)

001. 7cf82e5a7bf0f7df7ac51c08043dbe4680dbb8f5  2026-12-13T10:24:04Z  feat(a3): add disease evidence engine and human review funnel
002. f5e8f854ffd048bf48cad0ff65da9f3cdea0abef  2026-12-13T10:25:54Z  ci(a3): print explicit pytest summary
003. d30f036674ad1eccf46cf6b36097143d1ad4a9a4  2026-12-13T10:29:15Z  fix(a3): require independent studies to support the same RA mechanism
004. 94ef17a7a322e7b34a8c2a648c0a3f4af1aa9da6  2026-12-13T10:40:05Z  fix(a3): preserve exclusion-audit decisions in final ledger
005. 7c5b8fb003b49132c2df93190c6843592add4322  2026-12-13T12:19:13Z  test(a4): define frozen chemistry curation contract
006. e22a6263c8968f35274686d2454183f1ee2a4650  2026-12-13T12:37:45Z  feat(a4): implement deterministic ChEMBL chemistry curation
007. eb3d6abc7071d2945ffbd60a5e170b47ec3afd89  2026-12-13T12:48:04Z  fix(a4): tighten chemistry edge cases and review exports
008. 01872cfe3545bdf385e9addf8b5f701b3fe64dad  2026-12-13T12:51:46Z  fix(a4): preserve pre-structure assay counts and review artifacts
009. 5aca4afb40b736764318e23c421acc1c05cb6f43  2026-12-13T12:56:55Z  test(a5): define frozen structure quality and dedup contracts
010. 8581f7c595f8e586cc977e1319a23b46e8e9a7e6  2026-12-13T12:57:19Z  ci(a5): add structure quality contract workflow
011. 0c74828a13bceec03517fc39a305346ab6cbd3b6  2026-12-13T12:59:19Z  feat(a5): add deterministic structure candidate ranking
012. 69402f43c64118c0b50f2948eb21679eeb95fb88  2026-12-13T13:01:39Z  feat(a5): implement strict structure quality and diversity gates
013. 4435e03052dc30a67aa016f6fd2cc19ac449cf5a  2026-12-13T13:03:16Z  test(a5): require signed human review and explicit diverse site
014. 5a61d649b2d4618c525d53bd1b77365c2bdb0701  2026-12-13T13:04:02Z  fix(test): correct A5 review helper import
015. ddff1afff8e856406ec2b70eb9fa22f93fead055  2026-12-13T13:05:57Z  feat(a5): distinguish pharmacological ligands from supporting components
016. 66afea8c49cb272228bc93311c74bc25f68e2f41  2026-12-13T13:06:33Z  fix(a5): normalize module separator
017. 2acd6cd041a1ae0174b3fd29449ef6170e5c8652  2026-12-13T13:07:02Z  test(a5): cover pharmacological ligand and heme-only holo rules
018. 610be57aea1867156d8ad6787d320d52a7516319  2026-12-13T13:09:51Z  fix(a4): harden citation and input contracts
019. 96c9fa9db769d3cfa18557cf6bf696cedfda8356  2026-12-13T13:47:08Z  fix(a5): repair test source and use signed human-review fixtures
020. ccb89c22db6bfe65b0ecb3ae574b34e86b2ea707  2026-12-13T13:47:10Z  fix(a5): repair escaped newline in structure quality module
021. da170f6a433ce4d2351bd9dcd9ed9a7e4a36f33a  2026-12-13T13:49:47Z  test(b5): define structured retrieval gateway contract
022. d8c04b7f3a6f4ff8d29f4b504e48c54c66283829  2026-12-13T13:49:49Z  ci(b5): add retrieval gateway contract workflow
023. 0aa9ce6bd72989b1ecd628acaf5228ae7794d0b1  2026-12-13T13:50:16Z  feat(b5): add frozen structured retrieval gateway config
024. 1ab721b55a6610dc761e4463cb60660506d78a28  2026-12-13T13:51:53Z  feat(b5): implement budgeted structured retrieval gateway
025. 6c24a2980c20b7db191d3297d35824e0162a5163  2026-12-13T13:52:36Z  test(b5): assert allowlist rejection and bounded HTTP retry
026. 245327400a134a37bc2650c8739a6fa4a6c5cce2  2026-12-13T13:52:39Z  fix(b5): make path-template rejection explicit
027. cda6f45f3717d424605bd06f12ac521fdf26c57d  2026-12-13T13:53:26Z  test(b5): assert unsafe endpoint rejection during config validation
028. 3cc9aaa441f705100f656701f90e9ec297948f25  2026-12-13T13:54:14Z  fix(b5): pin public origins and stabilize literature ordering
029. c2719c3e3a4fc499e38bcfd0bc24b8eef2cb8fe6  2026-12-13T13:55:01Z  feat(b5): report five-environment and endpoint capabilities
030. 553b713da19bbb9f5192d599bda562bcaac3d787  2026-12-13T13:55:13Z  test(b5): cover deterministic tie-breaks and endpoint capability reporting
031. 98741c6f54d529cd9465ff0d665f27434013fd22  2026-12-13T13:56:18Z  test(b5): align literature sorting fixture with configured contract
032. 249d903848c738c3416d9659fb1352f155d85230  2026-12-13T13:58:25Z  test(b3): define four-layer M4 task union contract
033. f69947c87347f80de4c25b44f6c42a53965ea678  2026-12-13T13:58:27Z  ci(b3): add M4 task union contract workflow
034. e86501be9f0144f2bd11904275031b155964aa17  2026-12-13T13:59:59Z  feat(b3): implement deterministic M4 task and input variant union
035. 8c9a14ab542203c3095f6a05f881520b3a31b59a  2026-12-13T14:00:40Z  fix(b3): separate source tags and historical audit metadata
036. 0b1b69ff4b7a9b281102275455b89a7aae7b51d7  2026-12-13T14:02:50Z  test(b6a): define atomic local agent queue contract
037. 78457cc1a7c8565cb4b9374e2611d7eaf94091af  2026-12-13T14:02:53Z  ci(b6a): add local agent queue contract workflow
038. 5c0a91b2dca59f2e0a1719773bffa84acdfc1bfc  2026-12-13T14:04:19Z  feat(b6a): implement atomic local agent task queue
039. baef768503efecb7a06d7c59bdc392b4ec9be299  2026-12-13T14:05:03Z  fix(b6a): expose queue root helper and persist import lifecycle
040. 39ea2d231c197553b07741547bae44d28b41a833  2026-12-13T14:05:10Z  test(b6a): assert explicit logical lifecycle state
041. 9fe9bc8759e55cc9f88b6866e76cf2b689be4e00  2026-12-13T14:06:03Z  feat(b6a): retain explicit queue lifecycle transition history
042. 8ae300a22aa191dfe22b9506682d4ce586c89495  2026-12-13T14:06:11Z  test(b6a): assert persisted lifecycle transition history
043. 42b2599fb7e851bacd53527e830aa09588927e8d  2026-12-13T14:07:58Z  test(b6b): define domestic API provider contract
044. 30420cf90fe0b87e2c6fdd9bbe0ce61e3fc41394  2026-12-13T14:08:00Z  ci(b6b): add domestic API provider contract workflow
045. 374c9f718637dc1696941be69444abb55a207d4a  2026-12-13T14:09:40Z  feat(b6b): implement secret-safe domestic API decision provider
046. b679a2d4cd8446fee2e718f5b54d765d28b2f657  2026-12-13T14:09:43Z  feat(b6b): add explicit domestic API profile configuration
047. ce2e6b89200c79083bfe69f22e179e81040e91bf  2026-12-13T14:10:34Z  fix(b6b): enforce safe run IDs and per-tool gateway budgets
048. e3939f9089888bc45dd4839a295f028d5b28b5e6  2026-12-13T14:10:43Z  test(b6b): assert credential path isolation at provider construction
049. 8b9b22184bf92af72608bedf1648f46babf4a52f  2026-12-13T14:11:33Z  fix(b6b): honor external secrets path env and actual gateway usage
050. 0ad7ae540753ae2d6f09a37074dfb4beffaf7bb5  2026-12-13T14:11:44Z  test(b6b): verify explicit external secrets path environment override
051. 3ef3e2e90a27fe29a915a61a1a0f27c526789639  2026-12-13T14:13:03Z  fix(b6b): harden secret symlink checks and gateway tool schemas
052. 40d8d138809e5692dba4ff91e4e8f7111ac6048a  2026-12-13T14:13:15Z  test(b6b): verify B5 tool parameter schemas in API requests
053. 82c06fecac897301499b5716c3bfb898a9d492fb  2026-12-13T14:15:31Z  test(b4): define deterministic stratified sampler contract
054. ec554518e5bb6918c42e51cbc523cdd6cb28d354  2026-12-13T14:15:33Z  ci(b4): add deterministic sampler workflow
055. 60c98942e65e92d1dda4e7863e8b81ee5137005d  2026-12-13T14:15:49Z  feat(b4): add frozen deterministic sampling plan
056. 6c7b580401a9430fa2f5362b18a6ab721d620abc  2026-12-13T14:17:38Z  feat(b4): implement deterministic cluster-isolated benchmark sampler
057. 47bd2cc6db8f9404865505cc5967a52c944bd39a  2026-12-13T14:18:58Z  feat(b4): add Plan B budget formulas and stratum shortfall accounting
058. 1f777d9e4922e38ae0d0af2fce0b1e2a4630990d  2026-12-13T14:19:09Z  config(b4): freeze Plan B joint subset and call budget formulas
059. da2f4fbeff8bf8cb343a9883aef284ff9ad015b0  2026-12-13T14:19:19Z  test(b4): verify Plan B budgets and explicit stratum shortfalls
060. 609a00f6b8a7bc20b5ebede186c66ab19ceaba95  2026-12-13T14:22:52Z  test(b7): define dry-run capacity pilot and quota guards
061. 0826ee9485d50e505a4673d9e0318d0f11fc14a0  2026-12-13T14:22:54Z  ci(b7): add capacity pilot dry-run workflow
062. 31ef997ca4db692e33f6f9ab7c2a340628876a06  2026-12-13T14:23:22Z  feat(b7): add capacity pilot model and quota assumptions
063. 7e468b667c0254c821f79e6debbbdca0433a350d  2026-12-13T14:26:46Z  feat(b7): implement dry-run capacity planner and dual quota report
064. 23d5128a6cfb2dd80ab2e416c83c65f5b7bb5729  2026-12-13T14:27:35Z  test(b7): match formatted Plan A logical task count
065. 51a2a30d47e5f61972c06effd6787a3ac38e00b6  2026-12-13T14:30:08Z  fix(b7): require readable historical ledger for actual quota estimates
066. 45fd68cf1a13e5aae4801089fcc64e89aafcfb9c  2026-12-13T14:31:07Z  test(b7): require readable historical ledger for actual quota calculation
067. f6eaf4ad5dc12cb005654cdda7c88dc8bb3eb920  2026-12-13T14:31:56Z  fix(b7): make unavailable quota baselines explicit and report ledger state
068. aa434dfde9a61024d63bf024194ae4e81b0452d5  2026-12-13T14:32:54Z  test(b7): align ambiguous quota fixture with baseline contract
069. a2da20d35bdabb085427486addb24e3272d8f2fb  2026-12-13T14:33:57Z  fix(b7): enforce minimum twenty-percent quota safety buffer
070. 73ed1ce8ee889b80d643dc5804466fda5d41d97a  2026-12-13T14:34:15Z  test(b7): enforce the minimum twenty-percent quota buffer
071. 23d9745063f92f3752035261c1c62a28aabc43fd  2026-12-13T14:37:22Z  test(a6): define seven-axis Reactome mapping contract
072. 385f38f1f9456fbfa941a63174b635d3e02d6753  2026-12-13T14:37:24Z  ci(a6): add seven-axis mapping workflow
073. 85e800dfd5eb05e2f1ce65b766a1669f14daae89  2026-12-13T14:38:55Z  feat(a6): implement frozen seven-axis evidence mapping
074. ac9a86b3954f527eeb71456c55be5006a5f3a0d8  2026-12-13T14:40:05Z  fix(a6): retain rejected evidence targets in coverage audit
075. 50f46f7bdc6684244544a147bc1cf9e8674df6ea  2026-12-13T14:41:30Z  test(a6): assert canonical UP-prefixed target identifiers
076. d32e9038c2059b75aefb9409bedf8706fd03ad0b  2026-12-13T14:43:15Z  test(a6): define pairwise non-transitive redundancy contract
077. d88c874ec0515a4de53142ba148b9851562b0375  2026-12-13T14:43:17Z  ci(a6): add pairwise redundancy workflow
078. e39b076f9545476d4542b905d54540fc1a4ace93  2026-12-13T14:44:47Z  feat(a6): implement signed pairwise redundancy decisions
079. 934af4398cdc41245e7d79ff7826531a654afc1f  2026-12-13T14:46:02Z  fix(a6): prefer explicit direct edges to retained representatives
080. 416f9e78d9b1ab76e0c12bcd43ee821c627d0362  2026-12-13T14:46:21Z  test(a6): include auditable pair identity for same-target merge
081. 966b28481a2f39834a417a24fe9f689eacbc58d6  2026-12-13T14:50:12Z  fix(a6): require citable human-reviewed manual pathway mappings
082. 09bb336cde2bc38269a591f1dcc6d6b6ee2e3964  2026-12-13T14:50:34Z  test(a6): include source locators and relation in manual mappings
083. ed12db6bd85485b782455cb74b4af8f6999b3444  2026-12-13T14:51:13Z  feat(a6): add RA-TS seven-axis adapter and dual coverage metrics
084. 03457380234fa06257083d91bff76b8133396274  2026-12-13T14:51:31Z  feat(a6): expose frozen redundancy engine in selection package
085. 3cf9e75ff0bcb18a9bf4675b308fc9809d32fd09  2026-12-14T02:08:48Z  fix(a6): enforce all five redundancy conditions and human signoff
086. e56042685b3a240bf6e0591f8aa6914bdc32bdf6  2026-12-14T02:09:41Z  test(a6): cover five-condition homology review and signed pair decisions
087. 397f0095aec4893b8e1f3e3cd4fa63d0cb853880  2026-12-14T02:10:08Z  fix(a6): separate final core coverage from E_pre coverable axes
088. 21c1592e5262d526afe1ee88513516b21ba671c3  2026-12-14T02:13:19Z  feat(a6): implement deterministic <=200 panel and fallback selection
089. 4a1466d480a672d81e33e091a10bd5e345cc4b67  2026-12-14T02:14:26Z  fix(a6): enforce nested sensitivity sets and complete production statuses
090. 01fb364b89223b0cd83893d9d47185ebf3743a0d  2026-12-14T02:16:34Z  feat(a6): implement conserved funnel audit and eight-section target cards
091. 77ea34fce71d3d9efdcbe45abe892a91e8b21129  2026-12-14T02:16:53Z  fix(a6): retain eligible targets with zero pathway evidence
092. 2999732311ad1bf5064a01ccf44b620561373bde  2026-12-14T02:17:48Z  feat(a6): implement zero-network frozen decision replay
093. c63be5dad670f853725f44626e35d900803ce3f2  2026-12-14T02:18:31Z  build(a6): expose the zero-network replay CLI
094. eb324a5a034a597ca5f74efc3748073146c51682  2026-12-14T02:19:54Z  test(a6): cover T15-T18 and T21-T23 T26-T28 end-to-end contracts
095. 5f6d36af5d3046e121e2bdd1893fba91c7fb9e1b  2026-12-14T02:20:09Z  ci(a6): add full selection audit and offline replay gate
096. 77ab6d6d1da4ad108ce85bae474b5137ff9f47eb  2026-12-14T02:22:17Z  test(a6): retain same-family candidates when domain increment evidence is unresolved
097. 644176e7683d0f505a75689d579b29cb25bbe11e  2026-12-14T02:23:40Z  fix(a6): require signed pathway scope freeze before counting axes
098. da5e2808e31468b86127f7373b8c9fda90509a9d  2026-12-14T02:24:02Z  test(a6): require signed frozen pathway scope in mapping fixtures
099. 335512d25c03c7d202b670c578062c050fe90a93  2026-12-14T02:24:04Z  test(a6): use signed pathway scope for mapping and replay tests
100. 4ac06f06e4ec36877beec32d0cb60ff62c9c5b74  2026-12-14T02:24:34Z  fix(a6): preserve earliest blocked or pending funnel reason
101. 01863f9384d9e26678aeeb381e2e1b1f851a3633  2026-12-14T02:24:54Z  fix(a6): validate UTC plan metadata and ordered structure queue
102. c5d96126a307950b87902ff58d8b7881c71f4ba1  2026-12-14T02:25:41Z  fix(a6): replay pathway, audit, revision and sensitivity hashes offline
103. 11001dc60fdd1eeb184344c74aa6b81b7738f8e5  2026-12-14T02:25:54Z  fix(a6): correct replay comparison block syntax
104. 94b4546d1b9fe44215390fdc661eca5468d7e2f1  2026-12-14T02:26:18Z  test(a6): block axis coverage until human scope freeze is signed
105. a82a29ea175d9d0e2fe309baf3ffd9484c524eb5  2026-12-14T02:28:02Z  feat(a6): join S1 S2 A4 A5 and axis evidence into E_pre
106. ed080a3537ba3b2f45c4c533d32f5a32590abf6a  2026-12-14T02:28:34Z  test(a6): verify E_pre adapter requires human-final D1 D2 review
107. cc710b54c1aebe78f3dd7c2e7dd53733723ddc37  2026-12-14T02:28:48Z  test(a6): preserve pending human disease review as pending
108. a29b41d8f390d2314eaa1ad329d8f2379a996db3  2026-12-14T02:29:52Z  fix(a6): verify structure queue and quality hashes before E_pre
109. 928b2d48ca48b1827f975fd6fa0c208e7b089298  2026-12-14T02:30:35Z  schema(a6): define deterministic panel selection result contract
110. d96f7b9fe834b7d2b18ec7cc948f342897ba522d  2026-12-14T02:30:50Z  fix(a6): validate deterministic panel output against JSON Schema
111. 7ef3489ed38a83485505001f0998f88cf12380d6  2026-12-14T02:31:15Z  schema(a6): define frozen zero-network replay snapshot
112. f8c8f269d8c0d2337f0a273312677c086cde098e  2026-12-14T02:31:31Z  fix(a6): validate frozen replay snapshots against JSON Schema
113. 76a0c7a600e67d4103063356fe1f7afe5b6e76c9  2026-12-14T02:32:28Z  schema(a6): define candidate audit and funnel conservation output
114. 8df9a5ecf4a12f1f3793b7eb3eb87a9e5d6e5762  2026-12-14T02:32:43Z  fix(a6): validate candidate audit against JSON Schema
115. 2924f1d16ef05b45c2737553d03445290e77e4bc  2026-12-14T02:33:04Z  schema(a6): define pairwise five-condition redundancy output
116. 357b32b7c5b2bd7849614b5359b767d8fce593df  2026-12-14T02:33:25Z  fix(a6): validate pairwise redundancy output against JSON Schema
117. 3036751630582e617fa4d141df522375454710c7  2026-12-14T02:33:50Z  test(a6): compare all frozen replay hashes and membership outputs
118. 62d6b8c119f424bed0f3a8e56fd5560263beec6a  2026-12-14T02:33:59Z  ci(a6): include new selection audit replay schema dependencies
119. cbc49c5940dc91397190056746f02a480aeebe77  2026-12-14T02:34:37Z  fix(a6): fail closed on unknown inference and ortholog flags
120. 9094d483fddae5d4fce1179cc0df29cdb8b5de30  2026-12-14T02:34:45Z  test(a6): require explicit inference and ortholog provenance flags
121. c554613ce626e0741aad6d47bc86c3e6a9672baa  2026-12-14T02:35:02Z  test(a6): preserve earlier pending and technical blocking reasons
122. c196d9b404e03f9c67f1d892bb6327be09132048  2026-12-14T02:36:22Z  feat(a6): export Ki Kd-only active scaffold counts for sensitivity ranking
123. 93ddda4283ff2af60371dde03b3caee944f3f4a1  2026-12-14T02:36:33Z  fix(a6): rank Ki Kd-only sensitivity panels by Ki Kd scaffolds
124. 9e0bd927454515f49110f5a32f7549a3a73aa709  2026-12-14T02:36:50Z  test(a6): verify Ki Kd-only scaffold-aware sensitivity ranking
125. 174c5c2266ff0187b2277b284f91b2eba025b339  2026-12-14T02:37:24Z  fix(a6): require human-signed evidence for verified increment ranking
126. 4fdfe6b5b8aef0212fd454bb6d6b2f9d96ab7617  2026-12-14T02:37:35Z  refactor(a6): remove redundant pre-index increment check
127. e206222dd7efbb0947fd45edf8f47546e6c05e5f  2026-12-14T02:37:44Z  test(a6): keep Ki Kd scaffold counts consistent with active count
128. 9e1168a607ba4924b5271b1a89f05ce31dc13111  2026-12-14T02:46:14Z  ci: add full Wave 1A and Wave 1B offline regression gate
129. ac576cc62c6af052847cf8c65d8cd71a8a8255f9  2026-12-14T02:47:31Z  ci: install frozen RDKit and NumPy lock and isolate external historical checks
130. 326f4dd93752a66613f8e98369f9b88c0f6447af  2026-12-14T02:49:12Z  test(a7): define production adapter and direct WF4/WF5 seam contracts
131. ff2a56eb663e5993dc442ad6098b48eef01ac3a4  2026-12-14T02:49:14Z  ci(a7): add production adapter contract workflow
132. a458b53ace26d4505ac3da5fde8fcecdd01ef18e  2026-12-14T02:50:25Z  feat(a7): add hash-verified site-aware production adapter and WF4/WF5 seam
133. 16cc7acd43f11efa9f4c3fa44c7022550266bca6  2026-12-14T02:52:06Z  test(a7): add release gate, T25 index mismatch and freeze artifact tests
134. c6a9ef14a970206fbbe8eeb7346af3fdb39dd7b7  2026-12-14T02:53:14Z  feat(a7): add release validation, bidirectional index gate and freeze manifests
135. 124c669fc3ad2e7e7dfa00420bd01700b1acdcb7  2026-12-14T02:53:23Z  ci(a7): include release validation and freeze module in contract gate
136. 919478317d06a98f2d31b538330248f48ffc52a1  2026-12-14T02:54:04Z  test(a7): verify offline and blocked online preflight evidence
137. af3ffa6885d7c13d3a6442bd20e02324f608b0c9  2026-12-14T02:55:03Z  feat(a7): implement read-only local and endpoint preflight with offline mode
138. ea470375fad984515c8e52eeffb9993060d8676a  2026-12-14T02:55:12Z  ci(a7): include preflight contract in A7 acceptance workflow
139. 8d6def93ea08dc9370dafb3fdb0a5645bffb4f1c  2026-12-14T02:56:32Z  feat(a7): add RA-TS CLI with explicit stage and release gate semantics
140. e9b1310049fa860b4a08d16f7ac406c0c2ed1fdd  2026-12-14T02:56:34Z  feat(a7): add python -m ra_target_selection entry point
141. 8fc7c0ab1d764d297303e851a489d4de69ff31a5  2026-12-14T02:56:43Z  build(a7): register ra-target-select CLI entry point
142. 1a8e2af81f9bdef4cb53575ff11876d8df83453e  2026-12-14T02:56:57Z  test(a7): verify ten CLI commands and explicit blocked-stage semantics
143. 6580b9934e22c7e03555c7c23d87cc00c6294bca  2026-12-14T02:57:04Z  test(a7): import JSON reader for CLI status assertions
144. 90e98bbcff6923694b766352eda6a3c428098602  2026-12-14T02:57:12Z  ci(a7): include CLI and package entry point in A7 contract gate
145. 2fe5567a7e19af1870701ed8593a5515678e349e  2026-12-14T02:58:00Z  fix(a7): thaw immutable config mappings before writing preflight snapshot
146. 5f90e118ce3be66f8fe66c3fcfb3da0ee33e472a  2026-12-14T02:58:47Z  fix(a7): enforce core schema, model counts, FP2 threshold and structure manifest parity
147. a5497c375880ee399d154941765c24f1680f6a14  2026-12-14T02:58:59Z  fix(a7): fail closed on malformed FP2 counts and duplicate source records
148. fa36225bf453ae5b3131d1d3ee1ed665777b35b2  2026-12-14T03:00:05Z  fix(a7): validate source manifest schema and accept literature/structure source aliases
149. 572276c7e00075bedcba26f0be47ea7b83aa217a  2026-12-14T03:00:25Z  fix(a7): consume unified source_manifest wrapper and enforce required source groups
150. e2889b76a9412295982d3de1140502ac636f4ba8  2026-12-14T03:00:34Z  test(a7): include CCD as a required structure source in release fixture
151. e54e54761763cc0ba4f416bf77239344b8c2ac4d  2026-12-14T03:01:19Z  fix(a7): expose preflight endpoint and tool evidence in return contract
152. 7bc99b8e319f2110047f4998802a00af66cef70a  2026-12-14T03:02:13Z  docs(a7): record web implementation status and remaining gate work
153. c7c4798e60e6931106c75c52523ad7b4664c84b1  2026-12-14T03:03:26Z  docs(a7): update current branch CI acceptance evidence
154. 011f91a1970fe84682659897167b9cbfb4d1061e  2026-12-14T03:04:47Z  test(a7): tag test_structure_quality_and_dedup.py cases to T01-T28 acceptance matrix
155. 113c6a4ec42436cb2c412d73ba7af5fe593049a0  2026-12-14T03:04:51Z  test(a7): tag test_axis_mapping.py cases to T01-T28 acceptance matrix
156. 16d2e1aee9cf73738ee4dd254a645f2620a87c23  2026-12-14T03:04:53Z  test(a7): tag test_production_adapter_and_release.py cases to T01-T28 acceptance matrix
157. fd48a7df7a4076a0a4117fd4b58e83709f4eb9d0  2026-12-14T03:04:56Z  test(a7): tag test_pathways_redundancy_panel_replay.py cases to T01-T28 acceptance matrix
158. 4ba224bbcb00daf50b4004e75acf556ad9f0473d  2026-12-14T03:05:59Z  feat(a7): add evidence-driven T01-T28 acceptance manifest builder
159. 5023902ae709e4562de0cdaa756b031613bed8e5  2026-12-14T03:06:12Z  fix(a7): include pairwise redundancy tests in T01-T28 index
160. 8c85d2d315236286e618ee49086f8bee0a4429db  2026-12-14T03:06:28Z  test(a7): add T01-T28 coverage and evidence-based acceptance manifest tests
161. 4d7f1554f2a65f04db79d82beb7d5c1572ca2e1d  2026-12-14T03:06:56Z  ci(a7): generate and publish T01-T28 acceptance manifest from JUnit evidence
162. 62e866f61c6623810cbda5a49c1bf5594871bc67  2026-12-14T03:07:07Z  ci(a7): include T01-T28 coverage tests in A7 acceptance gate
163. d3228ce40af26bc349596540e19f51f642979ece  2026-12-14T03:07:25Z  fix(ci): correct A7 workflow path filters and run T01-T28 acceptance tests
164. 88cab36dd969d6f775766a2555cc48f505e93a1e  2026-12-14T03:08:24Z  fix(a7): make acceptance manifest module executable with python -m
165. 05337b302636986172815dfd79b7844b51243b26  2026-12-14T03:09:35Z  docs(a7): record T01-T28 acceptance artifact and latest full regression results

## 3. Full `git diff --stat` equivalent

GitHub Compare API per-file statistics (same base and head):

```text
added    +  42 -   0  .github/workflows/a3-disease-evidence.yml
added    +  49 -   0  .github/workflows/a4-chemistry.yml
added    +  43 -   0  .github/workflows/a5-structure-quality.yml
added    +  40 -   0  .github/workflows/a6-axis-mapping.yml
added    +  69 -   0  .github/workflows/a6-full-selection-replay.yml
added    +  40 -   0  .github/workflows/a6-redundancy.yml
added    +  58 -   0  .github/workflows/a7-production-adapter.yml
added    +  40 -   0  .github/workflows/b3-task-union.yml
added    +  42 -   0  .github/workflows/b4-stratified-sampler.yml
added    +  42 -   0  .github/workflows/b5-retrieval-gateway.yml
added    +  40 -   0  .github/workflows/b6a-local-agent-queue.yml
added    +  42 -   0  .github/workflows/b6b-api-provider.yml
added    +  42 -   0  .github/workflows/b7-capacity-pilot.yml
added    +  91 -   0  .github/workflows/wave1-full-regression.yml
added    +  60 -   0  Thesis_Project/configs/benchmark_sampling_plan.yaml
added    +  49 -   0  Thesis_Project/configs/capacity_pilot_models.yaml
added    +  33 -   0  Thesis_Project/configs/domestic_api_profiles.yaml
added    +  77 -   0  Thesis_Project/configs/retrieval_gateway_config.yaml
added    +  49 -   0  Thesis_Project/docs/implementation/A7_WEB_IMPLEMENTATION_STATUS_2026-12-14.md
modified +   4 -   0  Thesis_Project/pyproject.toml
added    +  74 -   0  Thesis_Project/schemas/candidate_audit.schema.json
added    +  72 -   0  Thesis_Project/schemas/offline_replay_snapshot.schema.json
added    +  70 -   0  Thesis_Project/schemas/panel_selection_result.schema.json
added    +  75 -   0  Thesis_Project/schemas/redundancy_decisions.schema.json
added    + 522 -   0  Thesis_Project/src/m4_benchmark/api_decision_provider.py
added    + 313 -   0  Thesis_Project/src/m4_benchmark/axis_mapping.py
added    + 665 -   0  Thesis_Project/src/m4_benchmark/capacity_pilot.py
added    + 509 -   0  Thesis_Project/src/m4_benchmark/local_agent_queue.py
added    + 363 -   0  Thesis_Project/src/m4_benchmark/redundancy.py
added    + 466 -   0  Thesis_Project/src/m4_benchmark/retrieval_gateway.py
added    + 560 -   0  Thesis_Project/src/m4_benchmark/stratified_sampler.py
added    + 459 -   0  Thesis_Project/src/m4_benchmark/task_union.py
added    +   3 -   0  Thesis_Project/src/ra_target_selection/__main__.py
added    + 187 -   0  Thesis_Project/src/ra_target_selection/acceptance.py
added    + 437 -   0  Thesis_Project/src/ra_target_selection/audit.py
added    +1456 -   0  Thesis_Project/src/ra_target_selection/chemistry.py
added    + 286 -   0  Thesis_Project/src/ra_target_selection/cli.py
added    + 204 -   0  Thesis_Project/src/ra_target_selection/curation.py
added    +1486 -   0  Thesis_Project/src/ra_target_selection/disease_evidence.py
added    + 918 -   0  Thesis_Project/src/ra_target_selection/panel_selection.py
added    + 188 -   0  Thesis_Project/src/ra_target_selection/pathways.py
added    + 272 -   0  Thesis_Project/src/ra_target_selection/preflight.py
added    + 333 -   0  Thesis_Project/src/ra_target_selection/production_adapter.py
added    +  15 -   0  Thesis_Project/src/ra_target_selection/redundancy.py
added    + 413 -   0  Thesis_Project/src/ra_target_selection/release.py
added    + 373 -   0  Thesis_Project/src/ra_target_selection/replay.py
added    + 175 -   0  Thesis_Project/src/ra_target_selection/structure_candidates.py
added    + 464 -   0  Thesis_Project/src/ra_target_selection/structure_quality.py
added    +  80 -   0  Thesis_Project/tests/test_acceptance_t01_t28.py
added    + 310 -   0  Thesis_Project/tests/test_api_decision_provider.py
added    + 173 -   0  Thesis_Project/tests/test_axis_mapping.py
added    + 203 -   0  Thesis_Project/tests/test_capacity_pilot.py
added    + 503 -   0  Thesis_Project/tests/test_chemistry.py
added    + 838 -   0  Thesis_Project/tests/test_disease_evidence.py
added    + 232 -   0  Thesis_Project/tests/test_local_agent_queue.py
added    + 460 -   0  Thesis_Project/tests/test_pathways_redundancy_panel_replay.py
added    + 398 -   0  Thesis_Project/tests/test_production_adapter_and_release.py
added    + 195 -   0  Thesis_Project/tests/test_redundancy.py
added    + 231 -   0  Thesis_Project/tests/test_retrieval_gateway.py
added    + 199 -   0  Thesis_Project/tests/test_stratified_sampler.py
added    + 278 -   0  Thesis_Project/tests/test_structure_quality_and_dedup.py
added    + 249 -   0  Thesis_Project/tests/test_task_union.py
62 files changed, 16659 insertions(+), 0 deletions(-)
```

## 4. Ticket file ownership from actual changed paths

### A3 — 3 ticket-owned files
- `.github/workflows/a3-disease-evidence.yml`
- `Thesis_Project/src/ra_target_selection/disease_evidence.py`
- `Thesis_Project/tests/test_disease_evidence.py`

A3 imports the shared curation-signature helper `ra_target_selection.curation`; its full patch is supplied separately as `01A_A3_A5_SHARED_CURATION.diff`.

### A4 — 3 files
- `.github/workflows/a4-chemistry.yml`
- `Thesis_Project/src/ra_target_selection/chemistry.py`
- `Thesis_Project/tests/test_chemistry.py`

### A5 — 4 ticket-owned files
- `.github/workflows/a5-structure-quality.yml`
- `Thesis_Project/src/ra_target_selection/structure_candidates.py`
- `Thesis_Project/src/ra_target_selection/structure_quality.py`
- `Thesis_Project/tests/test_structure_quality_and_dedup.py`

A5 also imports the same shared curation-signature helper; see `01A_A3_A5_SHARED_CURATION.diff`.

**Schema/Config finding:** no A3-, A4-, or A5-owned Schema/Config files appear in the actual changed-path set. This package does not invent Schema/Config changes for those tickets. Shared files and A6 schemas are listed separately in the compare inventory and must be assigned to their owning ticket during the second audit pass.

## 5. Original CI test output

The unmodified GitHub Actions job logs for A3, A4 and A5 are included in `04_A3_A4_A5_CI_RAW_OUTPUT.txt` (Run IDs 49203357085, 49203357025 and 49203357133 respectively).

## 6. Scope caveats

- This is an evidence inventory, not a PASS judgment on A3/A4/A5.
- “Workflow success” means the workflow job completed successfully; it does not establish that tests are sufficient or that the scientific method is correct.
- GitHub Compare API reports all changed files as additions except `Thesis_Project/pyproject.toml` (modified +4/-0); there are no deletion lines in this range.
- The actual raw unified diffs are supplied in the three adjacent `.diff` files. Patch completeness was checked against the Compare API per-file additions/deletions before packaging.


## 7. Follow-up split export (A3/A4)

The four separately requested source/test Diff files were added after the initial consolidated export:

| File | Source path | Lines | Characters | GitHub Compare additions/deletions |
|---|---|---:|---:|---:|
| `02_diff_a3_src.txt` | `src/ra_target_selection/disease_evidence.py` | 1,500 | 69,252 bytes | +1,486 / -0 |
| `03_diff_a3_tests.txt` | `tests/test_disease_evidence.py` | 852 | 35,053 bytes | +838 / -0 |
| `04_diff_a4_src.txt` | `src/ra_target_selection/chemistry.py` | 1,470 | 60,557 bytes | +1,456 / -0 |
| `05_diff_a4_tests.txt` | `tests/test_chemistry.py` | 517 | 22,672 bytes | +503 / -0 |

All four UTF-8 byte lengths were calculated from the fetched file contents and are below the requested 2,200-line / 120,000-byte per-file ceiling. The line counts above include the evidence header and patch framing. Each embedded GitHub Compare patch was checked so its added/deleted line counts exactly match the API file statistics.

### JUnit artifact check

GitHub Actions artifact listings for A3 Run `49203357085`, A4 Run `49203357025`, and A5 Run `49203357133` returned **zero artifacts**. Therefore no original JUnit XML is available from these runs. The raw pytest/job logs are retained; no synthetic JUnit XML has been generated or represented as original evidence.

### Native `git log --reverse --stat` limitation

The commit chain and per-file compare statistics are available from GitHub. The exact native command output `git log --reverse --stat ec6501b..05337b302636` has not been executed in a local Git clone in this evidence-generation environment. Do not label the API-derived summary as native Git output. To close this exact requirement, execute that command in a Git clone containing the audited refs, or retrieve per-commit GitHub commit metadata and label it as API-derived per-commit statistics.
