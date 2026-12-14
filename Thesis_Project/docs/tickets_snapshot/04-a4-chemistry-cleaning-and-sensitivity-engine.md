# 04: A4 — 化学清洗 / 15 分子门槛 / 10-15-20 及仅 Ki/Kd 敏感性引擎（C01–C10）

**What to build:** 实现完全独立于旧 `.NET WF1–WF3` 的 W1 合规化学清洗与计数引擎（`chemistry.py`），严格执行 CheckPoint-0.1 冻结的 C01–C10 规则（`assay_type=B`、`F` 类仅诊断、纯摩尔单位换算、有机小分子 `MW <= 1500 Da` + `1000 Da` 标记、RDKit 母体标准化与完整 Standard InChIKey 去重、同终点 `pActivity` 中位数、同终点跨 10 µM 判 `ACTIVITY_CONFLICT`、跨终点 `Kd/Ki > IC50` 与 `CROSS_ENDPOINT_SHIFT` 裁决、`> 30000 nM` 非活性副表留存），输出 `10/15/20` 与“仅 `Ki/Kd`”敏感性报表，并导出面向 `.NET WF4/WF5` 的合规 `_ProvisionedCompounds.csv`。

**Blocked by:** 01 (A1 — RDKit 锁定环境与公共契约), 02 (A2 — 身份标准化 `target_id` 契约)

**Status:** ready-for-agent

---

## 对应规范章节

- `RA_KDP_硕士论文总体项目说明书_v1.1.md`：§3.4（参考活性化合物完整规则与 CheckPoint-0.1 冻结细则）、§5.4（M7 过滤核查）、§7.4（明确非活性记录作阴性对照）
- `specs/01_RA_Target_Selection_Implementation_v1.1.md`：§2.1、§7.1–7.4（C01–C10、母体标准化、重复值与冲突、结构-活性交叉检查）、§8.5（10/15/20 敏感性）、§9.1（合规 `_ProvisionedCompounds.csv` 接缝）、§10.2、§12.1、§14.2（T06–T11）
- `docs/audits/M0_implementation_audit.md`：§4（旧 WF2/WF3 7 项冲突与 WF4/WF5 黄金接缝）
- `docs/adr/0002-modular-ckb-v2-adapter-and-wf4-wf5-seam.md`
- `GLOSSARY.md`：`Reference Active Compound`

## 修改文件

- **新建代码**：
  - `src/ra_target_selection/chemistry.py`（C01–C10 过滤器、摩尔单位换算、RDKit 母体去盐标准化与完整 Standard InChIKey / Bemis–Murcko 骨架提取、同终点 `pActivity` 中位数归并、跨终点 `Kd/Ki > IC50` 冲突裁决、五层口径统计、10/15/20 + 仅 `Ki/Kd` 敏感性引擎、非活性副表及 `_ProvisionedCompounds.csv` 导出器）
- **新建测试**：`tests/test_chemistry.py`（覆盖 T06–T11 及全部 CheckPoint-0.1 冻结规则）

## 输入输出契约

### 1. 输入
- 冻结 ChEMBL 关联记录流（已按 `UniProt → target_components → target → assays → activities → molecules/parents → documents` 关联的标准化记录），以及 `configs/selection_config.yaml` 中 `chemistry` 配置节
- 可选 FP2 生成检查回调 `fp2_validator(smiles) -> (ok: bool, fp_hash: str | None)`（默认可注入纯测试桩或接 OpenBabel/WF4-WF5 校验结果）
- 可选靶点结构域/异构体范围元数据（用于 C10 `binding_scope` 标注）

### 2. 核心规则（CheckPoint-0.1 冻结口径）
- **C01–C02**：`target_type == "SINGLE PROTEIN"` 且唯一组分映射目标人源 `target_id`（复合物/家族绝不复制给各亚基，标 `NO_DIRECT_TARGET_MAPPING`）；`confidence_score == 9` 且直接关系。
- **C03**：强制 `assay_type == "B"`；`assay_type == "F"` 仅计入诊断计数 `n_f_assay_diagnostic`（标 `DIAGNOSTIC_ONLY_F_ASSAY`），严禁计入 15 分子主门槛；其他类别排除。
- **C04–C06**：`standard_type in {"Ki", "Kd", "IC50"}`（`EC50`/百分比抑制等排除并记录原因）；`standard_relation == "="`（`<`/`>`/`<=`/`>=`/`~` 单列，不混入主计数）；仅纯摩尔浓度白名单 `[M, mM, uM, µM, nM, pM]` 线性换算至 `nM`（`allow_mass_concentration_conversion=false`，拒绝 `ug/mL`、`µg/mL`、`%`）；`data_validity_comment` 为空或明确 `manually validated`。
- **C07**：活性门槛 `0 < value_nM <= 10000`（`pActivity >= 5.0`）；明确非活性测定（`value_nM > 30000`，含 `=` 或 `>`/`>=` 明确高阈值非活性）留存至副表并标 `INACTIVE_AUDIT_ONLY`，绝不计入主计数或 FP2 活性库。
- **C08–C09（RDKit 锁定实现）**：
  - 核对 ChEMBL parent 层级并执行 RDKit 去盐与母体规范化（保留立体化学）；多个独立有机活性组分混合物标 `IDENTITY_AMBIGUOUS` 排除/待审，绝不静默取最大碎片。
  - 剔除无碳纯无机物、剔除 OpenBabel/JDock 不支持的重金属络合物、排除聚合物与大分子肽类；强制 `MW <= 1500.0 Da`，并记录 `mw_over_1000_flag = (MW > 1000.0)` 供敏感性披露。
  - 主去重键固定为**完整 Standard InChIKey**（禁止使用前 14 位连通块，禁止用 FP2 位串去重）；保存 canonical isomeric SMILES 与 Bemis–Murcko 骨架。
- **C10**：标注 `binding_scope`（`SAME_SITE_SUPPORTED | TARGET_ONLY_SITE_UNKNOWN | KNOWN_DIFFERENT_SITE | INCOMPATIBLE_ENTITY`）；后两者移出本期兼容参考计数。
- **归并与冲突裁决**：
  - 严禁跨终点（`Ki`/`Kd`/`IC50`）混合求均值。
  - 先去完全重复记录与同引用重复，再按 `target_id + parent_inchikey + assay_id + endpoint + comparable_condition` 在**同终点内**按 `pActivity = -log10(value_M)` 取中位数归并。
  - **同终点内**跨 `10 µM (10000 nM)` 或与明确 inactive 注释矛盾 → 必判 `ACTIVITY_CONFLICT` 并移出主计数。
  - **跨终点间**遵循物理优先级 **`Kd / Ki > IC50`**：
    - `Ki/Kd <= 10000 nM` 且仅 `IC50 > 10000 nM` → 标 `CROSS_ENDPOINT_SHIFT`，**保留主计数并显式披露**；
    - `Ki/Kd > 10000 nM` 且仅 `IC50 <= 10000 nM` → 标 `ACTIVITY_CONFLICT`，**移出主计数**。
- **唯一门槛计数**：`n_active_unique_fp_ready >= 15`（FP2 生成失败标 `FP_GENERATION_FAILED` 并移出该计数）。

### 3. 输出
- `activity_records.jsonl`（逐原始记录保留原值/原单位、换算值、过滤/冲突/诊断码）
- `reference_compounds.tsv`（主键 `target_id + parent_inchikey`，含各终点中位数摘要、冲突/偏移标签、位点范围、骨架、`mw_over_1000_flag`、FP 哈希与原 molecule ID 列表）
- `inactive_audit_records.tsv`（`INACTIVE_AUDIT_ONLY` 副表，保留 `> 30000 nM` 明确非活性记录供 Ch.7.4 阴性对照）
- `chemistry_summary.tsv` 与 `chemistry_sensitivity.tsv`（分别统计 `n_activity_records`、`n_filtered_assays`、`n_parent_molecules`、`n_active_unique`、`n_active_unique_fp_ready`、`active_scaffold_count`、`max_scaffold_fraction`、`n_f_assay_diagnostic`、`n_cross_endpoint_shift`、`n_mw_1000_to_1500`，以及 **`10 / 15 / 20` 阈值列 + “仅 `Ki/Kd` 严格结合常数子集”覆盖统计列**）
- 合规 `<ProteinSymbol>_<OrganismSymbol>_ProvisionedCompounds.csv`（列 `ID,Smiles,IsActive`：仅输出通过 C01–C10 且无未决冲突的唯一活性母体，`ID` 为母体 `CHEMBL...`，`Smiles` 为规范异构 SMILES，`IsActive=1`，直通 `.NET WF4/WF5`）

## 测试用例

- **T06**：16 条活性记录（含盐型/重复记录）归并后仅 12 个唯一母体 → `n_active_unique_fp_ready = 12`，15 门槛 `FAIL / LIGAND_COUNT_BELOW_THRESHOLD`。
- **T07**：15 个活性母体中 1 个存在同终点跨 10 µM 未决 `ACTIVITY_CONFLICT` → 主计数 14，不通过。
- **T08**：`10 µM`、`10000 nM`（两者精准卡在 10000 nM 活性边界）、`10000 pM`（线性换算为 `10 nM`）均正确归为活性；同时验证 `10000.01 nM` 不活性、`1 ug/mL` / `1 µg/mL` 质量浓度被明确拒绝。
- **T09**：`<10 nM`（删失关系）、`EC50`（非白名单终点）、`assay_type=F`（Functional 测定）均不进入主门槛，并各自保留准确诊断/排除原因与 `n_f_assay_diagnostic` 计数。
- **T10**：ChEMBL 复合物活性关联 3 个亚基（`target_type != SINGLE PROTEIN` 或多组分）→ 不复制为 3 个单蛋白活性集合，标 `NO_DIRECT_TARGET_MAPPING`。
- **T11**：15 个无冲突活性母体中 1 个 FP2 生成失败 → `n_active_unique = 15`，`n_active_unique_fp_ready = 14`，标 `FP_GENERATION_FAILED`，15 门槛不通过。
- **CheckPoint-0.1 强制显式专项测试**：
  - 立体异构体保留：一对对映异构体拥有不同完整 Standard InChIKey → 分别计 2 个分子（验证未误用前 14 位区块）。
  - `CROSS_ENDPOINT_SHIFT` 正反例：`Ki <= 10000 nM` 且 `IC50 > 10000 nM`（如 `Ki = 50 nM`, `IC50 = 25000 nM`）→ 标 `CROSS_ENDPOINT_SHIFT` **保留主计数并显式披露**；反例 `Ki > 10000 nM` 且 `IC50 <= 10000 nM`（如 `Ki/Kd = 25000 nM`, `IC50 = 50 nM`）→ 必判 `ACTIVITY_CONFLICT` **排除主计数**；验证绝不把 `Ki`/`Kd`/`IC50` 混求均值。
  - `assay_type=F` 仅诊断：Functional 测定不计入主门槛，准确累加至 `n_f_assay_diagnostic` 且记录诊断原因，绝不进入 `_ProvisionedCompounds.csv`。
  - C09 理化边界与 MW 双阈值：无碳无机物（如 `NaCl`/`[PtCl4]`）、不支持重金属络合物、大分子肽/聚合物、`MW > 1500 Da`（如 `1501 Da`）全部拦截排除；`1000 Da < MW <= 1500 Da`（如 `1200 Da`）有机小分子保留并置 `mw_over_1000_flag=true`；`MW <= 1000 Da` 置 `mw_over_1000_flag=false`。
  - `> 30000 nM` 非活性副表隔离：明确非活性测定（`> 30000 nM`，如 `50000 nM`）写入 `inactive_audit_records.tsv`（标 `INACTIVE_AUDIT_ONLY`），**严禁进入主计数、严禁写入 `_ProvisionedCompounds.csv`**。
  - 敏感性矩阵：同一靶点在 `10/15/20` 及 **仅 `Ki/Kd` 子集**下统计精准可对账；合规 `_ProvisionedCompounds.csv` 满足 `WF4/WF5` 列契约且所有 `ID` 以 `CHEMBL` 开头。

## 验收标准

- [ ] `chemistry.py` 完整实现 C01–C10 及 CheckPoint-0.1 全部冻结细则，零调用旧 `.NET WF1–WF3`。
- [ ] 输出 5 个独立统计口径、10/15/20 + 仅 `Ki/Kd` 敏感性表、`INACTIVE_AUDIT_ONLY` 副表及合规 `_ProvisionedCompounds.csv`。
- [ ] 单元测试 **T06–T11** 及全部 CheckPoint-0.1 专项测试在独立 `.venv` 下全部通过。
- [ ] 通过双轴 `/code-review`（Standards + Spec）。

## 失败处理

- 输入快照缺必要关联列（如缺 `assay_type` 或 `confidence_score`）→ 拒绝静默放行，抛出 `ContractError`（退出码 `2`）。
- 无法解析 SMILES / 多有机组分混合物 / 异常 `data_validity_comment` → 单记录隔离标记具体原因码（`IDENTITY_AMBIGUOUS` 等），不中断同靶点其他合规记录处理，并在审计表中全量保留。
- 目标满足早停条件（化学确定不足 15）→ 返回清晰 `FAIL / LIGAND_COUNT_BELOW_THRESHOLD`，供上游协调器对未运行结构分支标记 `NOT_EVALUATED / EARLY_STOP_AFTER_LIGAND_FAIL`。

## 是否需人工科研审核

- **局部按需**：C01–C10 规则与 `Kd/Ki > IC50` 裁决已在 CheckPoint-0.1 冻结，全自动确定性执行；仅在正式批次中出现需特例确认的 `IDENTITY_AMBIGUOUS` 混合物或 `C06` 异常有效性标注时输出至人工复核队列。
