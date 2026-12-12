# Round 1 执行报告 — A2-CLOSE + B12-MIG-APPLY

**日期：** 2026-12-11
**授权：** WEB_DECISION_RESPONSE Round 1（Q1–Q8 全部同意）
**执行者：** 本地 opencode（执行工具；不代替网页/模型决策，不代替 PI 签字）
**范围：** 仅工程实现、合并、真实运行与技术验收；不含正式实验、GATE、科学签字。

---

## 一、结论摘要

| 任务 | 结果 | 关键证据 |
| --- | --- | --- |
| **A2-CLOSE** | 完成技术层；**72 passed / 0 failed** | commits `e7c5ebf`、`6d5d882`；`Thesis_Runtime/acceptance/A2/2026-12-11/identity-relation-fix-recheck/` |
| **B12-MIG-APPLY** | 完成；迁移已合并，live 真实通过 | commits `5192cd6`、`900347e`；`Thesis_Runtime/acceptance/B12/2026-12-11/` |
| 独立双轴审查 | **未做（须另一窗口）** | — |
| PI 科研签字 | **PENDING** | — |

---

## 二、A2-CLOSE（Wave 1A）

### 变更（两个提交，边界分离）
- `e7c5ebf` 迁移修复：`configs/selection_config.yaml`（`../../EXP1_/ExpA_v2/inputs/targets_64.txt`）、`src/ra_target_selection/config.py`（补全 7 个历史/工作树/平台只读根）、`tests/test_config_and_env.py`（迁移边界回归）。
- `6d5d882` 身份规则修复：`src/ra_target_selection/identity.py` + `tests/test_identity_and_scopes.py`。

### 修复内容
1. `relation_type is None` 不再绕过 `MISSING_RA_RELATION_TYPE`；`None`/空串/纯空格统一视为缺失。
2. 新增 `_optional_database_reject()`，**在 CLINICAL_MECHANISM 提前返回前复用**，关闭临床通道绕过（真实缺陷，RED→GREEN 验证）。
3. 保留排除轨迹：被拒可选库记录进入 `identity_issues.tsv`（`issue_subtype=MISSING_RA_RELATION_TYPE`）。
4. 回归覆盖：None/空白/空格/有效关系/禁止药物扩展（relation 与 flag）/非可选来源/临床绕过/轨迹保留。
5. 有效关系 `ASSOCIATED_WITH` 仍入组；`DRUG_TARGET_ONLY` 与 `is_drug_target_expansion_only=True` 仍拒。

### 真实测试
- WSL Ubuntu Python **3.12.3**，`pytest -o addopts= -q -rs` → **72 passed, 0 failed, 0 skipped**。
- 真实种子：64 行、SHA-256 `d07265…715c` 不变。
- 7 个保护根全部 `BLOCKED_AS_REQUIRED`（`migration-recheck/evidence.json`）。
- 变更 before/after SHA 见 `CHANGE_MANIFEST_ROUND1.json`。

---

## 三、B12-MIG-APPLY（Wave 1B）

### 提交
- `5192cd6` B2 Base：原始 B2 实现（`_pdb_sources.py`、`_schemas/`、`pdb_inventory.py`、两个 B2 测试、`_io_guard.py`/`asset_reconciliation.py` 既有修改）。
- `900347e` B1/B2 迁移：应用 `B1_B2_cumulative.patch`（新增 `_historical_paths.py` + 两个 relocated 测试，改 6 文件）。

### 补丁路线判定（事实，非猜测）
本地 6 个既有文件 SHA 全等于 `CHANGE_MANIFEST.original_upload_sha256`，3 个新增文件原本不存在 → 正确路线 **`B1_B2_cumulative.patch`**；`git apply --check`/apply 均退出 0。**未使用** `B1_only_after_B2.patch`。

### 交付字节（EOL 诚实说明）
`core.autocrlf=true` 使 Windows 工作树为 CRLF，直接 SHA 与交付不符；但：
- **LF 归一后 9/9 等于 `delivery_sha256`**；
- **提交后 git blob（LF）9/9 等于 `delivery_sha256`**。
即仓库内容与交付完全一致，差异仅为 Windows 工作树换行。

### 真实测试
| 项 | 结果 |
| --- | --- |
| 35 项离线联合 | **35 passed** |
| B1/B2 live（非 skip） | **2 passed, 0 skipped（56.09s）** |
| Wave1B 全量 | **72 passed / 1 failed / 0 skipped（62.47s）** |

### 重生成产物
- **B1** `b1_migration_recheck/`：`PASS`、36 资产、0 缺失、64 种子、SHA 一致、`manifest_sha256=16da8ab4…`、`evidence_paths` 指向新目录。
- **B2** `b2_migration_recheck/`：**419 PDB / 423 对 / 64 靶点**；M4 官方 **239**、含陈旧 **240**；M2 **345**；TSV SHA `c3d1f95c…` 与 summary 一致；424 行。

### 跨分支遗留
`CROSS_BRANCH_A2_CONFIG`：`wave1b/configs/selection_config.yaml` 所有权属 Wave1A，**未修改**，仍为旧 `../ExpA_v2/...`，导致全量唯一失败 `test_verify_historical_targets_64_*`。需维护者审核后集成 Wave1A `e7c5ebf` 的已验收配置。

---

## 四、Status 轴 / Spec 轴 / Verification 轴

- **Standards：** 迁移逻辑抽入 `_historical_paths.py`，消除“输入根/输出根同源”与路径字面量重复；未做无收益重构。
- **Spec：** 未改科学阈值/冻结规则/七轴/样本/G0-Ref；仅修关系门禁与迁移路径；A2 可选库语义收紧到“缺失即拒”。
- **Verification：** 上述全部为本地真实运行；未采信历史对话数字；live 非 skip 已核实。

---

## 五、未完成 / 需下一窗口

1. **独立双轴 code-review**（另一网页窗口）：A2 与 B12 的 Standards/Spec；不要与本执行窗口交换结论后再声称独立。
2. **PI 科研签字**：A2 亚型白名单、Reactome/A06 映射等仍 PENDING。
3. **A3**：需 A2 独立审查 + 技术签收后放行。
4. **B3**：需 B1/B2 技术验收（本报告已达成技术层，待独立复核）。
5. **B5 / Round 2**：待运行根路径、Gateway seam、模型安全信封、权限契约确定。

---

## 六、证据索引

- `Thesis_Runtime/acceptance/A2/2026-12-11/acceptance.md`、`identity-relation-fix-recheck/`、`migration-recheck/`
- `Thesis_Runtime/acceptance/B12/2026-12-11/`：`acceptance.md`、`CHANGE_MANIFEST_ROUND1.json`、`live-pytest.log`、`full-pytest.log`、`b1-regen.log`、`b2-regen.log`
- `Thesis_Runtime/m4_benchmark/b1_migration_recheck/`、`b2_migration_recheck/`
- Git：wave1a `e7c5ebf`→`6d5d882`；wave1b `5192cd6`→`900347e`