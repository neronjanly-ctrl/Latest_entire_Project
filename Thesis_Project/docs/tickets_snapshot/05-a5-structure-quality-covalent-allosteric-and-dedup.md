# 05: A5 — 结构质量、共价/变构分类、构象去重与递补引擎（S3A 结构分支）

**What to build:** 实现 S3A 实验结构候选排序（Top-10 → 零模型扩展 Top-30）、严格 M4 Holo 门控叠加 W1 结构/口袋质量分级（`Q1`/`Q2`/`QX`）、CheckPoint-0.1 冻结的共价默认排除（`COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING`，禁止静默切键）与显式位点标签（`site_type: ORTHOSTERIC | ALLOSTERIC`）、基于口袋残基 Jaccard / 对齐 Cα RMSD / RDKit Bemis–Murcko 骨架的构象非重复去重与队列递补引擎，并产出通过 `plan_sha256` 签名的 `selected_structure_plan.json` 候选计划结构。

**Blocked by:** 01 (A1 — RDKit + `src/common/hashing.py`), 02 (A2 — 身份标准化 `target_id` 契约)

**Status:** ready-for-agent

---

## 对应规范章节

- `RA_KDP_硕士论文总体项目说明书_v1.1.md`：§3.3（结构与口袋、共价性、变构 `site_type`、1–3 代表模型）、§5.1（`NOT_ATTEMPTED_POLICY` 与冻结顺序递补）
- `specs/01_RA_Target_Selection_Implementation_v1.1.md`：§7.4–7.7（结构发现范围、覆盖与质量、M4 审核、构象非重复与生产递补）、§9.1（`selected_structure_plan.json` 契约与无重复 `pdb_id`）、§10.2、§12.1、§14.2（T12, T13, T14, T19, T20）
- `schemas/selected_structure_plan.schema.json`
- `GLOSSARY.md`：`PDB Structure`、`Receptor-Pocket Model`、`Strict ACCEPT`、`Eligible Set (Eligible(t) / Prequalified)`

## 修改文件

- **新建代码**：
  - `src/ra_target_selection/structure_candidates.py`（实验 PDB 去重并集发现、不透明 `pdb_id` 处理、覆盖分层与候选排序、Top-10 → 零模型扩展 Top-30 策略、精确配体实例定位 `ligand_instance_locator` 与替代构象占有率规则）
  - `src/ra_target_selection/structure_quality.py`（严格 M4 Holo 验收门控、组分角色区分、5 Å 口袋与 ±2 残基缺口/突变核查、共价默认排除与人工例外、显式 `site_type: ORTHOSTERIC|ALLOSTERIC`、`Q1/Q2/QX` 质量分级、构象去重引擎 Jaccard/Cα RMSD/Bemis–Murcko 骨架、队列递补与 `NOT_ATTEMPTED_POLICY` 尾部标记、单靶点去重 `pdb_id` 计划构造器）
- **新建测试**：`tests/test_structure_quality_and_dedup.py`（覆盖 T12, T13, T14, T19, T20 及共价/变构/重复 `pdb_id`/`DIVERSITY_UNRESOLVED` 边界）

## 输入输出契约

### 1. 输入
- 目标 `target_id` 及来自 UniProt 交叉引用 ∪ RCSB 目标实体查询的实验结构元数据（排除 AlphaFold 等计算结构；按目标 polymer entity + SIFTS 映射验证人源，不要求复合物所有实体均人源）
- M4 决策结果与元数据（`status`, `effective_decision_status`, `ligand_status`, `curation_mode`, `needs_human_review`, 受体/配体文件路径及哈希, 决策/证据/Mode-B 校验文件）
- 口袋与几何特征输入（5 Å 接触残基集合与 Cα 坐标、映射序列缺口位置、口袋突变集合、`struct_conn` 共价连接记录、配体 CCD 与 SMILES、实验方法与分辨率、`site_type` 证据）
- 已签署人工复核裁决（`curation_decisions.jsonl`，用于 `Q2` 质量例外、Cryo-EM 局部质量、共价例外 `COVALENT_HUMAN_EXCEPTION` 或 `DIVERSITY_UNRESOLVED` 裁决）

### 2. 核心规则（CheckPoint-0.1 冻结口径）
- **候选排序与范围**：
  - 覆盖层级复用 v2 规则（HIGH `>=0.5 or >=200`、MEDIUM `>=0.2 or >=80`、LOW `>=20 or >=0.15`，短蛋白功能域不被固定长度误删）。
  - 确定性排序：功能结构域适用性 → 非共价优先（`prefer_noncovalent_structures=true`）→ 覆盖层级 → CCD 预筛置信 → 分辨率（缺失置末）→ `pdb_id` 字典序升序。
  - 首轮审查 Top-10；**仅当 Top-10 零合格可生产模型且存在未检查候选时**按同一排序扩展至 Top-30（已有 ≥1 合格模型时绝不为凑 3 模型触发 Top-30 扩展）；Top-30 仍无合格且库中仍有更多 PDB → 标 `NO_QUALIFIED_STRUCTURE_IN_REVIEW_SCOPE`。
- **严格 M4 Holo + 组分角色**：必须同时满足 `COMPLETED`、`effective_decision_status=ACCEPT`、`ligand_status=CONFIRMED`、无 `NEEDS_REVIEW`、非 `hybrid_deterministic_fallback`、受体/配体非空且 SHA-256 一致、决策/证据/Mode-B `overall_valid=true` 齐全；严格区分药理小分子与 HEM/辅因子/金属/溶剂/添加剂/肽段，禁止用 HEM/辅因子凑 Holo。
- **共价与变构规则（CheckPoint-0.1）**：
  - 检测到共价键（`struct_conn` 或文献确认）→ 默认标 `COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING` 排除，**严禁静默切键当非共价对接**；仅当无非共价可用结构且存在已签署 `COVALENT_HUMAN_EXCEPTION` 时方可作为 `Q2` 进入计划。
  - 每个候选显式要求并校验 `site_type ∈ {"ORTHOSTERIC", "ALLOSTERIC"}`（缺失直接拒绝进入计划，禁止隐式默认 `ORTHOSTERIC`）；允许已验证变构口袋作为 1–3 代表模型之一。
- **质量分级**：
  - `Q1`：所有机器检查通过（X-ray ≤ 3.0 Å，非共价，无口袋 ±2 残基缺口/关键突变触发，无待决项）。
  - `Q2`：触发 X-ray > 3.0 Å 或缺失分辨率、**任意 Cryo-EM 结构**（无论全局分辨率多高均须局部质量复核）、口袋缺口/催化突变、或 `COVALENT_HUMAN_EXCEPTION`，且已获得带出处与签署者的人工复核接受；排序位于 `Q1` 之后。
  - `QX`：未通过或触发项未获人工复核 → 不计入 `StructureCandidatePass`。
- **构象非重复与递补**：
  - 同 `target_id` 候选队列**禁止出现重复 `pdb_id`**。
  - 比较映射一致的口袋残基集合：同时满足 `Jaccard >= 0.8`、`common_residues >= 10`、双侧覆盖 `>= 0.8`、Kabsch 对齐口袋 Cα `RMSD <= 1.0 Å`、RDKit Bemis–Murcko 骨架相同、且 `site_type`/状态相同（且无已知关键侧链/突变/接触网络差异）→ 标 `DUPLICATE_CANDIDATE`；重复择优按 `Q1 > Q2` → 关键原子完整 → 同实验方法更优分辨率（跨方法跳过分辨率比较）→ `pdb_id` 升序。
  - 无足够对应残基计算可靠 RMSD → 标 `DIVERSITY_UNRESOLVED`（绝不默认重复或不同）。
  - 队列递补：沿冻结顺序扫描至凑满最多 3 个有增量且实际通过（含上游 M5/M6 回调模拟）的模型；失败或重复候选不占成功名额；凑满 3 个后队列剩余候选一律标 `NOT_ATTEMPTED_POLICY`，绝不降级使用 Apo 补位。

### 3. 输出
- `structure_candidates.jsonl`（主键 `target_id + pdb_id + input_hash`，含覆盖层、排名、检查范围、`ligand_instance_locator`、`site_type`、`covalent_status`、`structure_grade`、`diversity_status`、处理状态与原因码）
- 靶点级候选结构计划片段（供 A6 组装完整 `selected_structure_plan.json` 并由 `src/common/hashing.py` 校验 `plan_sha256`）

## 测试用例

- **T12**：PDB 同时含药理小分子与 HEM/金属离子/缓冲添加剂 → 准确识别药理配体并保留必需金属/辅因子；仅含 HEM 而无药理小分子的结构被拒绝，不凑 Holo。
- **T13**：M4 返回 `ACCEPT` 但 `Ligand.pdb` 为空、文件 SHA-256 失配、缺 `validation_report.json` 或 `needs_human_review=true` → 严格放行门控失败。
- **T14**：X-ray 分辨率 `3.2 Å` 与 Cryo-EM 全局分辨率 `2.2 Å` → 均触发质量复核（未签收时为 `QX / STRUCTURE_QUALITY_UNRESOLVED`，签收后为 `Q2`），绝不凭单个分辨率数字自动 `Q1`。
- **T19**：冻结队列中前 3 个 M4 `ACCEPT` 结构包含 2 个构象重复与 1 个 M5 失败 → 引擎自动沿队列继续推进，失败与重复不占 3 模型名额，最终产出 ≤3 个有增量且通过的模型，凑满 3 个后尾部标 `NOT_ATTEMPTED_POLICY`。
- **T20**：Top-10 全部无合格可生产模型且候选池共 25 个结构 → 自动按原排序扩展至 Top-30 检查；若已有 1 个合格模型则不触发扩展；若 Top-30 仍无合格且总候选 > 30，明确标记 `NO_QUALIFIED_STRUCTURE_IN_REVIEW_SCOPE`。
- **CheckPoint-0.1 专项测试**：
  - 共价共晶默认标 `COVALENT_EXCLUDED_FROM_NONCOVALENT_DOCKING`，未签例外时禁止入计划，绝不静默切键；签收 `COVALENT_HUMAN_EXCEPTION` 后可作为 `Q2` 进入计划。
  - 验证正构（`ORTHOSTERIC`）+ 已验证变构（`ALLOSTERIC`）双模型可共存为同一靶点的有增量代表模型，且计划显式保留 `site_type` 字段（缺 `site_type` 报错拒绝）。
  - 共同口袋残基 `< 10` 导致 RMSD 不可算 → 标 `DIVERSITY_UNRESOLVED`，不静默判重复或不同。
  - 同一 `target_id` 出现重复 `pdb_id`（如两个历史输入版本未归并）→ 计划构建器立即报错拒绝（退出码 `2`）。
  - 精确 `ligand_instance_locator` 与 altloc 占有率优先规则（并列时稳定字典序）+ 接触残基 ±2 位置缺口触发复核。

## 验收标准

- [ ] `structure_candidates.py` 与 `structure_quality.py` 完整实现 S3A 结构筛选、共价/变构规则、Q1/Q2/QX 分级与构象去重/递补引擎，不透明字符串支持非 4 位 PDB ID。
- [ ] Kabsch Cα RMSD 对齐与 RDKit Bemis–Murcko 骨架去重在确定性合成结构上精确可复现。
- [ ] 单元测试 **T12、T13、T14、T19、T20** 及全部 CheckPoint-0.1 专项测试在独立 `.venv` 下全部通过。
- [ ] 通过双轴 `/code-review`（Standards + Spec）。

## 失败处理

- 同一 `target_id` 含重复 `pdb_id` 或缺 `site_type` / `input_hash` → 抛出 `PlanContractError`（退出码 `2`）。
- 存在未签收的 `Q2` 触发项或 `DIVERSITY_UNRESOLVED` → 标记 `STRUCTURE_QUALITY_UNRESOLVED` / `PENDING_REVIEW`（导出至复核清单），不降级为 `Q1` 也不擅自删例。
- 全部候选失败（含 Top-30 耗尽）→ 清晰记录范围与原因码，绝不启用 Apo 补位。

## 是否需人工科研审核

- **需要（触发例外时）**：所有 `Q2` 质量例外（X-ray > 3.0 Å 或缺失分辨率、全部 Cryo-EM 局部口袋质量、口袋 ±2 残基缺口或催化突变、`COVALENT_HUMAN_EXCEPTION`）以及 `DIVERSITY_UNRESOLVED` 均需人工科研复核并写入 `curation_decisions.jsonl` 签署；符合 `Q1` 且非共价的结构可自动推进。
