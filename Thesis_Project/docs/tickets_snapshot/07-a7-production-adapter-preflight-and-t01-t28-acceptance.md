# 07: A7 — `production_adapter` 接口契约、CLI/`preflight` 与 T01–T28 离线全量验收（CheckPoint-1 / GATE-A）

**What to build:** 在 GATE-A 前交付严格遵循 ADR-0002 的 `production_adapter.py` **离线接口契约与 mock 适配器测试**（消费冻结 `selected_structure_plan.json`，生产前强校验原始 `mmCIF`/`PDB` 磁盘 SHA-256，按真实 `site_type` 落盘 M6/M8 目录禁止硬编码 `orthosteric`，经合规 `_ProvisionedCompounds.csv` 声明直通 `.NET WF4/WF5` 接缝，执行模型级与靶点级递补）、`validate`/`freeze` 放行闸门、完整 `ra_target_selection` CLI（含**真实只读 `preflight` 探测**）以及覆盖 **T01–T28** 与历史目录只读哈希守卫的**全量离线验收套件**；**本单不触发真实 SYBYL/Docker 批量生产**（实机 1–2 靶点联调留待 GATE-A 后单列 A8），完成后在 CheckPoint-1（GATE-A）暂停待审。

**Blocked by:** 06 (A6 — 七轴、非冗余、≤200 选择与离线重放)

**Status:** ready-for-agent

---

## 对应规范章节

- `RA_KDP_硕士论文总体项目说明书_v1.1.md`：§5.3–5.4（最小契约与 M1–M8 复用）、§10（GATE-A 门禁）、§11.1–11.4（资源验收、工程验收 T02/T08、`acceptance_manifest.json`、计算冻结）
- `specs/01_RA_Target_Selection_Implementation_v1.1.md`：§2.1、§3.2–3.3（`preflight` 最小请求验证）、§9.1–9.3（生产衔接契约、`plan_sha256`、输入文件 SHA-256 强校验、真实位点标签、WF4/WF5 接缝、每模型/每靶点运行检查、失败递补）、§10.1–10.2（`resolved_config.json`、`production_profile.json`、`core_targets.tsv` 24 必含列、`structure_manifest.tsv`、`release_manifest.json`）、§11.2（完整 CLI 命令与退出码 0/2/3/4/5）、§14.1–14.2（E0–E7、T01–T28）
- `docs/audits/M0_implementation_audit.md`：§1–5（历史哈希、工具路径、`CKB_process_v2` 真实接缝与 `M8` `binding_cavity` 限制）
- `docs/adr/0002-modular-ckb-v2-adapter-and-wf4-wf5-seam.md`

## 修改文件

- **新建代码**：
  - `src/ra_target_selection/production_adapter.py`（消费 `selected_structure_plan.json` 与 `selected_targets.txt`；前置 `plan_sha256` + 无重复 `pdb_id` + 磁盘 `mmCIF`/`PDB` 文件 `input_hash` 强校验；可注入的 `CKB_process_v2` M2/M4/M5/M6/M8 与 `.NET WF4/WF5` 模块化适配器；按 `site_type.lower()` 分目录落盘 `orthosteric/` 与 `allosteric/` 禁止硬编码 `orthosteric`；模型级失败递补 + `NOT_ATTEMPTED_POLICY`；实际可查询 FP2 ≥ 15 校验不信任 `IsReadyForHunting`；对接冒烟、相似性冒烟与全局双向索引一致性检查）
  - `src/ra_target_selection/release.py`（`validate` 放行核验与脏索引清洁重建、`freeze` 封装 `core_targets.tsv`/`structure_manifest.tsv`/`release_manifest.json`、`acceptance_manifest.json` 生成器）
  - `src/ra_target_selection/preflight.py`（本地运行环境与工具能力检测、只读历史目录 SHA-256 守卫、最小在线/离线来源端点探测、生成 `resolved_config.json` 与 `production_profile.json`）
  - `src/ra_target_selection/cli.py` 与 `src/ra_target_selection/__main__.py`（实现 `preflight / discover / normalize / evidence / qualify / select / prepare / validate / freeze / replay` 全部子命令、`--resume`、`--refresh-sources`、`--offline` 与标准退出码 `0/2/3/4/5`）
- **新建测试**：
  - `tests/test_production_adapter_and_release.py`（覆盖 T25、磁盘 SHA-256 失配退出码 2、变构目录路由、禁调 `run_pipeline()`/`WF1–WF3`、WF4/WF5 ≥15 核验、双分支冒烟、CLI 退出码与 `freeze` 拒绝未解析配置）
  - `tests/test_acceptance_t01_t28.py`（汇总并验证 **T01–T28** 全量离线验收矩阵 + 历史只读资产 SHA-256 未变校验，生成 `.scratch/w1-w3-wave1/acceptance_manifest_wave1a.json` 或外部运行目录验收报告）

## 输入输出契约

### 1. `production_adapter.py` 核心接口契约
- **输入**：`selected_structure_plan.json`、`selected_targets.txt`、W1 合规 `<ProteinSymbol>_<OrganismSymbol>_ProvisionedCompounds.csv`、外部运行目录 `../Thesis_Runtime/target_selection/<run_id>/production/`、以及可插拔后端协议对象 `ProductionBackend`（真实实现模块化封装 `CKB_process_v2` 的 `M4.holo_selector.run_single_pdb_m2_with_retry`、`is_valid_accepted_holo_decision`、`M5.protomol.generate_pocket_mol2`、`M6.payload_prep.prepare_structure_payload`、`M7.wf_runner.ensure_host_built` + `WF4/WF5`、`M8.workload_assembler.evaluate_workload_integrity`；离线测试注入确定性双替身）。
- **硬性前置校验（执行 M4/M5/M6 前）**：
  1. 调用 `src/common/hashing.py:validate_structure_plan` 验证 Schema、`plan_sha256` 与同 `target_id` 无重复 `pdb_id`；
  2. 对每个待执行候选的磁盘 `mmCIF`/`PDB` 文件调用 `verify_file_sha256(raw_path, candidate["input_hash"])`，不匹配**立即中断并返回退出码 `2`**；
  3. 严禁调用 `CKB_process_v2/pipeline.py:run_pipeline()` 或 `.NET WF1–WF3`。
- **位点目录真实落盘**：调用 M6 时强制传入 `binding_cavity=candidate["site_type"].lower()`（`"orthosteric"` 或 `"allosteric"`），组装载荷时按 `<target_folder>/<site_type.lower()>/model_<k>` 分别写入（绕开旧 `M8.assemble_gcp_workloads` 单一默认 `orthosteric` 限制，同时保证 `M8.evaluate_workload_integrity` 原生兼容），核验 `Properties.txt` 中 `BindingCavity` 与 `site_type` 一致。
- **双分支运行检查与递补**：
  - 模型级：按 `ordered_candidates[]` 严格顺序跑 `M2 → M4/Q1-Q2 → 构象去重 → M5 → M6(含 2 Å 盒余量检查) → 对接冒烟`；失败/重复不占额自动推进；满 3 个成功模型后尾部标 `NOT_ATTEMPTED_POLICY`；零 Apo 补位。
  - 靶点级：全部候选失败时调用 A6 `reselect_after_production_failure` 写入 `panel_revision_trace.jsonl`。
  - 化学分支：由合规 CSV 经 `WF4/WF5` 生成 `.fp2` 与全局 `CompoundFPDB_fp2.{data,idx}`，逐条核验实际可查询唯一母体数 `>= 15`，并执行相似性冒烟（库内自查询容差 1 + 非同母体一般查询）。

### 2. `validate` / `freeze` / `preflight` / CLI 契约
- **`validate`**：验证全部待发布 Core 靶点满足 `1–3` 模型、`>=15` 可查询 FP2、双分支冒烟 PASS、无 `NEEDS_REVIEW`/未决项、`core_targets.tsv ↔ Proteins.csv ↔ 模型目录 ↔ FP2 库` 双向一致（发现残留未入选对象或孤儿记录报 `INDEX_MISMATCH` 并支持清洁重建索引）、必需来源完整。
- **`freeze`**：拒绝 `resolved_config.json` 中存在未解析 `null`、空七轴映射或未通过 `validate` 的产物；封装 `core_targets.tsv`（严格含 §10.2 全部 24 列）、`structure_manifest.tsv`、`release_manifest.json` 与 `acceptance_manifest.json`（状态严格使用 `PASS | FAIL | BLOCKED | NOT_RUN`）。
- **`preflight`**：核查本地工具（Python 3.12 `.venv`、RDKit、`.NET 7`、OpenBabel、SYBYL-X 2.1.1、Docker/`stcmz/mccs`）、只读历史资产 SHA-256（对齐 `M0_implementation_audit.md`）及公共端点可达性/版本/分页，输出 `resolved_config.json` 与 `production_profile.json`（支持 `--offline` 离线模式供无网验证，离线模式不得宣称在线端点已验证，未测端点标 `NOT_RUN` / `BLOCKED`）。
- **CLI 退出码**：`0` 完成、`2` 配置/数据契约或哈希错误、`3` 技术阻断、`4` 需要人工复核或范围未完、`5` 发布验收失败。

## 测试用例

- **T25**：模拟未入选靶点或仅结构就绪靶点残留在全局 `Proteins.csv` / 模型目录 / FP2 索引中 → `validate` 必报 `INDEX_MISMATCH`（退出码 `5`），触发清洁重建后再次 `validate` 返回 `PASS`。
- **生产适配器安全边界测试**：
  - 篡改磁盘上待执行 PDB/mmCIF 文件 1 字节导致与 `input_hash` 不匹配 → 立即中断返回退出码 `2`，下游 M4/M5/M6 调用次数为 0。
  - 计划中含 `site_type="ALLOSTERIC"` 候选（及同靶点 `ORTHOSTERIC + ALLOSTERIC` 混合候选）→ M6 与载荷目录按 `allosteric/model_*`、`orthosteric/model_*` 分别落盘且 `Properties.txt` 匹配，绝不硬编码 `orthosteric`。
  - 守护测试验证代码中不存在对 `CKB_process_v2/pipeline.py:run_pipeline` 或 `WF1/WF2/WF3` 的调用路径。
  - 仅存在 `.fp2` 文件但实际可查询唯一母体为 14（即使旧 `IsReadyForHunting=True`）→ `validate` 必判失败（`LIGAND_COUNT_BELOW_THRESHOLD`）。
  - 存在 `NEEDS_REVIEW`、`SOURCE_INCOMPLETE` 或 `resolved_config.json` 含 `null` → `freeze` 强制拒绝（退出码 `2` 或 `5`）。
  - `--refresh-sources` 拒绝覆写已有冻结 `run_dir`；`--resume` 在输入与规则哈希一致时复用缓存、输入哈希变化时自动失效重算。
- **T01–T28 全量离线验收矩阵 (`tests/test_acceptance_t01_t28.py`)**：
  - 逐项断言并登记 T01–T28 全部 28 个场景全部 `PASS`；
  - 校验 `M0_implementation_audit.md` 中登记的 `targets_64.txt` 及 `CKB_process_v2` 关键文件 SHA-256 零变动；
  - 输出结构化 `acceptance_manifest.json`（含检查 ID、执行命令、输入哈希、时间戳、结果与证据路径）。
- **`preflight` 实测（GATE-A 交付）**：在独立 `.venv` 中实际运行一次 `python -m ra_target_selection preflight`（记录真实工具可用性与外部端点可达状态，不伪造未验证项）。

## 验收标准

- [ ] `production_adapter.py` 离线接口契约与 mock 适配器测试完整覆盖 ADR-0002 与 CheckPoint-0.1 全部安全/哈希/变构/WF4-WF5/递补契约（**不触发真实 SYBYL/Docker 批量生产**，实机 1–2 靶点联调留待 GATE-A 后单列 A8）。
- [ ] `python -m ra_target_selection` 全部 10 个子命令可运行且退出码语义符合 §11.2 规范。
- [ ] 全套测试 `pytest`（覆盖 **T01–T28** 及全部 CheckPoint-0.1 冻结规则）在独立 `.venv` 下 100% 通过。
- [ ] 运行真实 `preflight` 并落盘外部目录的 `resolved_config.json`、`production_profile.json` 及 `acceptance_manifest.json`（未通端点/工具诚实标记 `BLOCKED` / `NOT_RUN`）。
- [ ] 只读历史目录 SHA-256 与 `M0_implementation_audit.md` 逐字节一致。
- [ ] 通过双轴 `/code-review`（Standards + Spec），并在 **CheckPoint-1 (GATE-A)** 暂停提交课题负责人审核。

## 失败处理

- `input_hash` / `plan_sha256` 失配或重复 `pdb_id` → 退出码 `2` 立即中断，零写入生产目录。
- `preflight` 遇到代理/外部 API 不可达、Docker 未启动或 SYBYL 许可不可用 → 诚实写入 `production_profile.json` 对应阻断项并返回退出码 `3`，绝不以 mock 或空数据冒充实测通过。
- `validate` 检出孤儿模型、缺失冒烟或索引冲突 → 返回退出码 `5` 与机器可读失败列表，阻止 `freeze` 放行。

## 是否需人工科研审核

- **需要 — CheckPoint-1 (GATE-A) 强制人工暂停审核**：
  1. 审阅 T01–T28 全量离线验收报表与 `acceptance_manifest.json`；
  2. 审阅 `preflight` 真实环境/数据源探测报告（确认 ChEMBL/Reactome/HGNC/Open Targets/GWAS/RCSB 实际快照版本与本地 SYBYL/Docker/OpenBabel/.NET 可用性）；
  3. 审阅 Wave 1A 代码与 `src/common/hashing.py`，批准合入 `main` 及下一阶段（实库采集 / 5–10 靶点端到端开发试点 / GATE-B 冻结）。
