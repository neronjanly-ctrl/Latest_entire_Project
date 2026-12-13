# 06: A6 — 七轴映射、两级非冗余、≤200 确定性选择、审计漏斗与离线重放（S3B + Replay）

**What to build:** 实现 S3B 七个冻结病理功能轴（`A01`–`A07`）映射与双覆盖率统计、两级非冗余审查（自动身份合并 + 禁传递聚类的跨蛋白人工裁决）、`≤200` 两段确定性代表性选择及靶点级生产失败递补、`10/15/20` + 仅 `Ki/Kd` 敏感性独立重选、满足漏斗守恒的轻量审计表（`candidate_audit.tsv`）、结构化入选证据卡（`target_cards/*.md`）以及零网络离线重放引擎（`replay --offline`）。

**Blocked by:** 03 (A3 — 疾病证据引擎), 04 (A4 — 化学清洗与敏感性引擎), 05 (A5 — 结构质量与去重引擎)

**Status:** ready-for-agent

---

## 对应规范章节

- `RA_KDP_硕士论文总体项目说明书_v1.1.md`：§3.1（`Eligible(t)` / `Core(t)`）、§3.5（七轴与非冗余选择、双覆盖率）、§5.2–5.3（轻量审计与数据契约）、§11.4（离线决策重放）
- `specs/01_RA_Target_Selection_Implementation_v1.1.md`：§1.3、§7.1（早停不编造原因）、§8.1–8.5（七轴、通路上游/下游/直接、两级非冗余、两段确定性选择、覆盖率与 10/15/20 敏感性）、§9.1（`selected_targets.txt` 与 `selected_structure_plan.json` 签发）、§9.3（靶点级生产失败递补与 `panel_revision_trace.jsonl`）、§10.2–10.3（中间/正式表与 8 段纳入卡）、§12.1–12.2（排除码优先级与漏斗守恒）、§13.1–13.3（离线重放）、§14.2（T15–T18, T21–T23, T26–T28）
- `GLOSSARY.md`：`Pathological Axis`、`Eligible Set (Eligible(t) / Prequalified)`、`Core Target (Core(t) / Released)`、`Lightweight Audit Trail`

## 修改文件

- **新建代码**：
  - `src/ra_target_selection/pathways.py`（冻结七轴 Reactome + 文献手工映射校验、宽泛祖先与 PPI 邻域拦截、双覆盖率计算与 `axis_membership.tsv` 产出）
  - `src/ra_target_selection/redundancy.py`（同家族/可比结构域 `identity >= 0.9 & bidir_cov >= 0.8` 审查触发标记、参考分子 Jaccard 计算、5 条件签署裁决校验、禁止传递聚类删减与 `redundancy_decisions.jsonl` 产出）
  - `src/ra_target_selection/panel_selection.py`（`E_pre` → `E_nr` → 两段确定性 `≤200` 选择、7 键固定排序、`panel_selection_trace.jsonl`、`selected_targets.txt` 与 `plan_sha256` 签名版 `selected_structure_plan.json` 签发、靶点级生产失败递补 `panel_revision_trace.jsonl`、`10/15/20` + 仅 `Ki/Kd` 独立重选敏感性引擎）
  - `src/ra_target_selection/audit.py`（`candidate_audit.tsv` 漏斗守恒汇总与首要原因优先级裁决、8 段结构化 `target_cards/<target_id>.md` 生成器、`reports/selection_report.md` 渲染器）
  - `src/ra_target_selection/replay.py`（零网络离线决策重放与成员/排序/计数/`plan_sha256` 逐项一致性比对）
- **新建测试**：`tests/test_pathways_redundancy_panel_replay.py`（覆盖 T15–T18, T21–T23, T26–T28）

## 输入输出契约

### 1. 输入
- S1 `candidates.tsv`、S2 `disease_decisions.jsonl`、S3A 化学结果（`chemistry_summary.tsv`、`reference_compounds.tsv`、`chemistry_sensitivity.tsv`）与结构结果（`structure_candidates.jsonl`）
- `configs/selection_config.yaml`、`configs/pathway_scope.yaml`、版本化 Reactome 映射快照、已签署 `curation_decisions.jsonl`（手工通路映射与跨蛋白冗余裁决）
- （递补接口输入）本轮 S3C 生产成功/失败靶点状态集合

### 2. 核心算法与不变量
- **七轴映射 (`pathways.py`)**：
  - 仅接受 `pathway_scope.yaml` 白名单内具体 Reactome 稳定 ID 或经人工签署的文献手工映射（含 `target_id + axis_id + relation + PMID/DOI + excerpt_locator + reviewer`），未审候选不计入正式覆盖。
  - 拒绝宽泛祖先（如 `Immune System`、`Signal Transduction`）与 PPI 邻域扩展。
  - `relation ∈ {DIRECT_PARTICIPANT, SUPPORTED_UPSTREAM, SUPPORTED_DOWNSTREAM}`；无法映射标 `OUTSIDE_FROZEN_FUNCTIONAL_SCOPE`（严禁自造“其他”轴）。
  - 双覆盖率：`core_axis_coverage = covered_axes / 7`；`selection_axis_coverage = covered_axes / coverable_axes_in_E_pre`（分母为 0 时输出 `NA`，绝不写 `100%`）。
- **两级非冗余 (`redundancy.py`)**：
  - 同源/同家族条件仅产出 `HOMOLOGY_REVIEW_CANDIDATE`，绝不自动删除。
  - 跨蛋白删除（`REDUNDANT_NO_INCREMENT`）必须同时满足规范 §8.3 全部 5 项条件（含 `ligand_jaccard >= 0.8`、无独立机制/口袋/选择性需求、明确合格 `representative_target_id` 与人类签署）；任何未知项默认 `retain`。
  - **禁止传递聚类删除**：`A≈B` 且 `B≈C` 时，若无 `C` 直接指向已保留代表 `A` 的独立 5 条件签署边，严禁删除 `C`。
- **两段确定性 `≤200` 选择 (`panel_selection.py`)**：
  - `|E_nr| <= 200` 时全部入选（支持 0 靶点，无下限）；`|E_nr| > 200` 时先跑**覆盖段**（未覆盖轴按合格候选最少优先、平局 `A01..A07`），再跑**补充段**，均采用 7 键固定排序：
    `(disease_grade D1>D2, has_Q1>Q2_only, verified_increment, distinct_supported_axes DESC, active_scaffold_count DESC, n_active_unique_fp_ready DESC, target_id ASC)`。
  - 未入选合格靶点标 `CAPACITY_LIMIT`。
  - **靶点级生产失败递补**：锁定本轮已生产成功靶点，移除失败靶点，**重新启用被失败冗余代表所替代的候选**，按覆盖段 + 补充段确定性重选并写入 `panel_revision_trace.jsonl`。
  - **敏感性重选**：保持疾病与结构范围不变，对 `10/15/20` 及 **仅 `Ki/Kd`** 分别校验 `Eligible` 单调嵌套并独立重跑 `≤200` 选择；若 `10–14` 分子靶点未跑结构，显式标 `STRUCTURE_NOT_EVALUATED`。
- **漏斗守恒与离线重放 (`audit.py`, `replay.py`)**：
  - 每阶段强制验证 `N_in == N_pass + N_fail + N_pending_review + N_blocked_technical + N_not_evaluated`；首要原因按 `身份 → 疾病 → 化学 → 结构 → 功能 → 冗余/容量 → 生产` 优先级确定，保留 `EARLY_STOP_AFTER_*` 且不编造未运行分支的失败码。
  - `replay --offline` 在阻断一切网络调用的上下文中，仅从冻结快照、配置与裁决重算全部状态、`panel_selection_trace.jsonl`、`selected_structure_plan.json`（含完全一致的 `plan_sha256`）与 `candidate_audit.tsv`。

### 3. 输出
- `axis_membership.tsv`、`redundancy_decisions.jsonl`
- `panel_selection_trace.jsonl`、`panel_revision_trace.jsonl`、`panel_sensitivity_report.tsv`
- `selected_targets.txt`（`HGNC_SYMBOL: UNIPROT_ACCESSION`，符号冲突自动附 UniProt 唯一化）
- `selected_structure_plan.json`（通过 `schemas/selected_structure_plan.schema.json` + `plan_sha256` 校验）
- `candidate_audit.tsv`、`target_cards/<target_id>.md`、`reports/selection_report.md`

## 测试用例

- **T15**：高度同源蛋白（如 JAK1/JAK2，domain identity ≥ 0.9）具备独立选择性研究用途 → 标 `HOMOLOGY_REVIEW_CANDIDATE` 并保留，不自动删除。
- **T16**：`A≈B`（签署 B→A 替代）、`B≈C`，但 `A` 与 `C` 不满足条件且无 `C→A` 签署边 → 严禁通过传递关系删除 `C`。
- **T17**：蛋白仅命中 Reactome 宽泛祖先 `Immune System` 或 PPI 邻居 → 不计入任何具体病理轴覆盖，标 `OUTSIDE_FROZEN_FUNCTIONAL_SCOPE`。
- **T18**：同一蛋白映射到 3 个具体病理轴（如 A01/A03/A04）→ 三个轴覆盖计数各 +1，但全库去重靶点总数仍为 1。
- **T21**：`E_nr` 超过 200 个候选，且某轴（如 A06）仅有 1 个合格候选（即使其配体数排在第 205 位）→ 覆盖段优先保留该轴代表，随后补充段按固定 7 键排序补足至 200，剩余标 `CAPACITY_LIMIT`。
- **T22**：已选中的冗余代表 `A` 在生产阶段全部模型失败 → 锁定其他成功靶点，自动重新启用曾被 `A` 覆盖的候选 `B` 并按固定规则重新选择，写入 `panel_revision_trace.jsonl`。
- **T23**：某轴（如 A06）零合格候选 → 如实报告缺口与阻断因素，不降门槛；`core_axis_coverage` 按 `/7` 计算；当全部 7 轴均零合格时 `selection_axis_coverage = "NA"`。
- **T26**：禁网环境下对冻结 run 执行离线重放 → 核心成员、排序、计数、排除原因、`panel_selection_trace.jsonl` 及 `selected_structure_plan.json` 的 `plan_sha256` 与原始 run 逐项一致。
- **T27**：`10/15/20` 阈值叠加 200 上限 → 验证联合合格集合满足单调嵌套 `Eligible(20) ⊆ Eligible(15) ⊆ Eligible(10)`，同时验证独立重跑的 `≤200` 最终 panel 允许非嵌套并准确记录成员差异；同时输出仅 `Ki/Kd` 覆盖列。
- **T28**：全部候选均不满足门槛 → 程序正常结束输出零核心与完整漏斗排除原因，绝不生成虚假可用核心。

## 验收标准

- [ ] 七轴映射、两级非冗余、两段 `≤200` 选择、靶点级失败递补、敏感性重选与漏斗守恒全部确定性实现且产出契约文件。
- [ ] 自动生成的 `target_cards/<target_id>.md` 严格包含 §10.3 规定的 8 段结构化内容，不含空泛硬编码套话。
- [ ] `selected_structure_plan.json` 通过 `src/common/hashing.py:validate_structure_plan` 校验。
- [ ] 单元测试 **T15–T18、T21–T23、T26–T28** 在独立 `.venv` 下全部通过。
- [ ] 通过双轴 `/code-review`（Standards + Spec）。

## 失败处理

- 漏斗不守恒（`N_in != sum(5 states)`）→ 立即抛出 `FunnelInvariantError`（退出码 `2`），拒绝生成残缺报告。
- 跨蛋白冗余删除缺少 5 条件证据、缺少有效签署或指向不合格代表 → 拒绝删除并回退保留（或在严格校验模式下返回退出码 `2`）。
- 离线重放尝试触发网络或读取冻结目录外文件 → 立即拦截抛出 `OfflineReplayViolationError`（退出码 `2`）。

## 是否需人工科研审核

- **需要（正式批次放行前）**：
  1. 所有跨蛋白冗余删除（`REDUNDANT_NO_INCREMENT`）必须由课题负责人逐对核验 5 项条件并签署 `curation_decisions.jsonl`；
  2. 所有 A06 等复合轴文献手工通路映射必须经人工签署后才可计入正式覆盖；
  3. 对高同源家族保留增量理由（`increment_reason_enum`）在看最终排名前完成科研登记。
