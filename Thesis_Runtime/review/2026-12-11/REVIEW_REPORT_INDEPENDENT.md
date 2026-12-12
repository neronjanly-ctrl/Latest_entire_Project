# RA-KDP / CKB_MAS 项目独立全面审查报告

- 审查对象：`C:\Users\14602\Desktop\RA_Study\CKB_MAS\Latest_entire_Project`
- 审查日期：2026-12-11
- 审查方法：使用本地已安装的 mattpocock/skills（`code-review` 的 Standards + Spec 双轴、并加 Verification 轴；参考 `implement`/`tdd`/`to-tickets`/`handoff` 的纪律），只读审查 + WSL 真实运行。
- 证据原则：不采信 README / Ticket Status / 历史对话结论，全部以当前磁盘源码、Git 状态、真实测试输出、重新计算的哈希为准。
- 本报告不构成人工科研签字、GATE 验收或数据冻结。

---

## 0. 本次实际执行了什么（证据边界）

真实执行（非引用）：

| 项目 | 命令/对象 | 真实结果 |
|---|---|---|
| 解释器 | wave1a / wave1b 的 `.venv` | Python **3.12.3**、pytest **9.2.0**（均为 Linux/WSL venv，非 Windows 3.6.8） |
| Wave1A 全量回归 | `pytest -o addopts='' -q` | **71 collected / 71 passed / 0 failed / 0 skipped** |
| Wave1B 全量回归 | `pytest -o addopts='' -q` | **56 collected / 53 passed / 1 failed / 2 skipped** |
| Wave1B live 验收 | `pytest tests/test_b1_acceptance_live.py tests/test_b2_acceptance_live.py` | **2 skipped**（`test_b1_acceptance_live.py:27`、`test_b2_acceptance_live.py:34`） |
| 冻结种子 | `EXP1_/ExpA_v2/inputs/targets_64.txt` | SHA-256 `D07265A6…F1715C`（小写 `d07265…715c`），64 行 —— 与冻结值一致 |
| 目录布局 | 逐目录探测 | `Latest_entire_Project/{ExpA,ExpA_v2,CKB_*}` 全部 **MISSING**；`CKB_MAS/{EXP1_/ExpA,EXP1_/ExpA_v2,CKB_*}` 全部 **PRESENT** |
| B2 库存产物 | `pdb_inventory_64.tsv` 重算 SHA | `2708705A…0C342E`，与 `pdb_inventory_64_summary.json.inventory_tsv_sha256` 一致；424 行（表头+423 对） |
| B1 对账产物 | `b1_t01_part1_check.json` | 36 资产、`status=PASS`、种子哈希一致、0 discrepancy |

未执行 / 不可验证：真实历史资产的重新抽取与实机 live 验收（wave1b 当前布局使 live test 直接 skip）、Net 端科学 API、SYBYL/Docker、正式模型实验、人工科研签字。Windows 默认 Python 3.6.8 未用于任何结论。

---

## 1. 最重要的总判断（先看这里）

1. **GPT 对话中“已交付”的 `B1+B2 migration` 累计补丁，并未合并进本地 `Thesis_Project_wave1b`。**
   - 本地 `wave1b` 的 `src/history_audit/` 下**没有** `_historical_paths.py`；`tests/` 下**没有** `test_b1_relocated_workspace.py` / `test_b2_relocated_workspace.py`。
   - 于是本地只有 **56** 个用例（而非对话声称的 73），结果为 **53 passed / 1 failed / 2 skipped**。
   - 该补丁包确实存在，但停留在下载目录：`C:\Users\14602\Downloads\Wave1B_B1_B2_migration_cumulative.zip`（含 `_historical_paths.py`、两个 relocated 测试、两个 patch、manifest）。**未应用。**

2. **`Wave 1A` 的迁移修复已落到工作树（但未提交、验收文档未更新）。**
   - `wave1a` 有 3 个未提交文件：`configs/selection_config.yaml`、`src/ra_target_selection/config.py`、`tests/test_config_and_env.py`。
   - 修复后真实结果 **71/0**，且 `migration-recheck/evidence.json` 证明 7 个历史根（含 `EXP1_/ExpA_v2`、`CKB_process_v2`、`CKB_DataProcess`、`CKB_RuntimeData`、`wave1b`、`C:/RA-KDP`）全部 `BLOCKED_AS_REQUIRED`。
   - 但 `acceptance/A2/2026-12-11/acceptance.md` 仍写着 `BLOCKED_MIGRATION`、`57 passed / 4 failed`、修复“待批准未执行”。**文档滞后于代码，状态自相矛盾。**

3. **B1/B2 的真实产物是真的，但都是“迁移前”生成。**
   - `pdb_inventory_64.tsv` 的 SHA 与 summary 自洽，解析得 423 对 / 419 PDB / 64 靶点、239 官方可恢复（含陈旧 240）；`b1_t01_part1_check.json` 36/36 PASS。这些是可复核的真数据。
   - 但 `b1_t01_part1_check.json.evidence_paths` 指向旧路径 `/mnt/c/.../CKB_MAS/Thesis_Runtime/...`，即产物生成于目录迁移之前。它们**不能作为当前统一布局下的验收证据**。

4. **`Wave1B` 当前布局的核心缺陷仍未修：** 代码把历史输入根与运行输出根都从同一个 `workspace_root`（= `Latest_entire_Project`）派生，指向了不存在的 `Latest_entire_Project/ExpA*`；种子解析也因此失败（即那 1 个 failed）。守卫也未覆盖迁移后的真实历史根。修复应来自上面的累计补丁（`_historical_paths.py`），而不是重新设计。

---

## 2. 逐任务状态矩阵（基于源码 + 真实运行）

状态取值：`已实现且已验证` / `已实现未验证` / `部分实现` / `尚未实现` / `与原说明书不一致` / `证据不足`。

| 任务 | 判定 | 依据（真实证据） | 准入门槛 |
|---|---|---|---|
| **A1** 环境/哈希/契约 | **已实现且已验证** | `src/common/hashing.py`、`ra_target_selection/{config,errors,models}.py`；wave1a 71 项全过；已合入 `main`（`909b03e` 起）。Ticket 状态行 `ready-for-human` 已过时（验收框全勾、已入 main） | 仅需更新状态行 |
| **A2** 身份标准化 + 来源契约 | **部分实现 + 待签收** | 71/0 真实通过；`migration-recheck` 7 根全阻断；种子 64/SHA 不变。**但**：①3 文件未提交；②`acceptance.md` 仍写 blocked 57/4（滞后）；③存在 1 个真实 Spec 缺口（见 §4-1，`identity.py:674-683`） | 修 Spec 缺口 + 提交 + 更新验收 + 人工签收；**A3 起必须等此签收** |
| **A3** 疾病证据引擎 + 双阶段漏斗 | **尚未实现** | `src/ra_target_selection/` 无 `disease_evidence.py`/`curation.py`，无对应测试 | 阻塞于 A2 签收 |
| **A4** 化学清洗 C01–C10 | **尚未实现** | 无 `chemistry.py`、无测试；仅 config 阈值 | 阻塞于 A1/A2 |
| **A5** 结构质量/共价/去重 | **尚未实现** | 无 `structure_candidates.py`/`structure_quality.py` | 阻塞于 A1/A2 |
| **A6** 七轴/非冗余/≤200/重放 | **尚未实现** | 无 `pathways.py`/`redundancy.py`/`panel_selection.py`/`replay.py` | 阻塞于 A3/A4/A5 |
| **A7** 生产适配/CLI/preflight/T01–T28 | **尚未实现** | 无 `production_adapter.py`/`cli.py`/`__main__.py` | 阻塞于 A6；CheckPoint-1=GATE-A |
| **B1** 历史资产对账 | **与原说明书不一致（当前布局）** | 代码+合成测试存在，历史产物 36/36 PASS；但输入根仍为旧同级布局，live test skip；产物为迁移前 | 应用/验证累计补丁 + 真实 live 复验 |
| **B2** 64 靶点 PDB 库存 | **与原说明书不一致（当前布局）** | `pdb_inventory.py`/`_pdb_sources.py`/schemas/**全部 untracked**；真实产物 423/419/64 自洽但迁移前；live test skip；种子路径失败 | 同上 |
| **B3** 四层主键并集 + T01 | **尚未实现** | `src/m4_benchmark/` 仅 `__init__.py`；无 inventory/manifest 产物 | 阻塞于 B1/B2 验收 |
| **B4** 分层抽样 + T03 | **尚未实现** | 无 `benchmark_sampling_plan.yaml`、无 sampler | 阻塞于 B3；正式 N=80 需 GATE-B |
| **B5** 结构化检索网关 + T04 | **尚未实现** | 无 `retrieval_gateway_config.yaml`、无 `StructuredRetrievalGateway` | 无 B1–B4 依赖，可单独批准；（需先解决路径规范冲突 §4-5） |
| **B6a/B6b** 本地队列 / 国内 API | **尚未实现** | 无 `DecisionProvider`/queue/adapter、无 T05 | B6a←B5；B6b←B6a |
| **B7** 容量试点 + GATE-A 报告 | **尚未实现** | 无编排器、无 `week1_capacity_report.md` | 阻塞于 B4/B5/B6b；GATE-A 2026-12-16 |

---

## 3. Standards 轴（工程质量）

按代码影响排序（含 file:line）：

1. **单一路径抽象同时承担“输入根”和“输出根”（B 分支最严重）。** `asset_reconciliation.py:1031-1037`、`pdb_inventory.py:754-761` 用 `workspace_root = repo.parent` 同时派生历史输入与运行输出；迁移后输出“碰巧”正确、输入全错。这正是 `_historical_paths.py` 应替换的职责（本地缺失）。
2. **历史输入根散落重复字面量、无统一解析。** `asset_reconciliation.py:311-349`、`_asset_catalog.py:118-392`、`_pdb_sources.py:225-263,442`、`pdb_inventory.py:256` 各自拼 `workspace_root/"ExpA*"`，不一致易漂移。
3. **只读守卫覆盖不全。** `_io_guard.py:78-83` 只遍历传入的 `readonly_roots` + `C:/RA-KDP`；`default_readonly_historical_roots`（`asset_reconciliation.py:914-925`）未包含 `EXP1_/…`，`exact_forbidden_dirs` 指向不存在的 `Latest_entire_Project/CKB_RuntimeData`（`:928-933`）。当前 wave1b 的未提交 `_io_guard.py` diff 只是补了 `C:/RA-KDP`，未补迁移根。
4. **B2 静默吞缺失输入。** `_pdb_sources.py:42-56` 缺文件返回 `None`/`[]`，会把“数据缺失”变成“库存偏少”而不报 discrepancy（对比 B1 `asset_reconciliation.py:194-206` 会记录缺失）。
5. **B2 存在“自证式”检查。** `pdb_inventory.py:610-624` 的 `p64_distinct_from_109_176_113` 由计数派生，而非断言；无法在碰撞时失败。
6. **两处 `AGENTS.md` 布局规定互相冲突。** 顶层 `AGENTS.md` 规定历史资产在 `../EXP1_/…`、`../CKB_*`；wave1b 仓内 `AGENTS.md` 仍写旧相对布局，代码跟随了被取代的旧规定。
7. **重复工具逻辑 / 生产 `assert` / 硬编码路径（A 分支）。** `config.py:38-43` 与 `sources/base.py:188-193` 重复 `_freeze_value`；`config.py:31-35` 硬编码 `C:/RA-KDP`；`sources/base.py:751`、`identity.py:1681-1682` 用 `assert`（`-O` 下失效）；`identity.py:426,442` 对缺列做 `reviewed=True`/`Status=Approved` 的静默默认。
8. **测试用例对真实布局“自动降级”。** `test_b1_acceptance_live.py:26-27`、`test_b2_acceptance_live.py:33-34` 在哨兵缺失时 `pytest.skip`，导致 CI 绿但从未验证真实布局——这是第 3 次迁移问题未被及早发现的原因。
9. **正向项（保留）：** 不透明 PDB ID 归一（`_pdb_sources.py:16-23`）、audit-only 列隔离（`pdb_inventory.py:87-113,637-659`）、原子写（`_io_guard.py:88-127`）、G0 短语禁区（`asset_reconciliation.py:46,292-300`）。

---

## 4. Spec 轴（与说明书/工单一致性）

1. **A2 可选数据库“显式 RA 关系”门禁有缺口（真实缺陷）。** 配置 `configs/disease_scope.yaml` 设 `require_explicit_ra_relation: true`；实现却只在**有值但空白**时拒绝：`identity.py:674-679` 条件为 `record.relation_type is not None and not record.relation_type.strip()`。当 `relation_type is None`（缺字段）时**绕过** `MISSING_RA_RELATION_TYPE`，与 Spec §5.2“可选库只取 RA 关系记录”不一致。应有测试覆盖 `None` 情形，当前无。
2. **A2 迁移修复与验收文档矛盾。** `acceptance.md` 记 `BLOCKED_MIGRATION / 57-4 / 修复未执行`；但工作树已含修复且实测 71/0、7 根全阻断。需重写验收结论并签收，而非保留旧结论。
3. **B1/B2 以旧布局读取历史根，违反顶层 `AGENTS.md` 的 `../EXP1_/…` 规定。** 证据：`asset_reconciliation.py:914-925`、`_pdb_sources.py:262,442`、`pdb_inventory.py:256`；全仓 `src/`、`tests/` grep 无 `EXP1_`、无 `_historical_paths`。
4. **B2 当前“模型可读视图 ≠ 正式模型安全信封”。** `extract_model_readable_view()` 仅按字段名过滤 `audit_only_`，仍含历史路径与可恢复性过程元数据；B3/B5/B6 必须显式白名单 + 物理隔离 GT（与 GLOSSARY / MasterSpec §6 一致）。B2 自身不应被宣称可用于正式评测。
5. **B5 运行根路径规定冲突。** 原 Ticket 05 指向 `CKB_RuntimeData/thesis_wave1b`，而顶层 `AGENTS.md` 规定新运行数据默认进 `Thesis_Runtime`、旧 `CKB_RuntimeData` 只读。开工前需由负责人明确并更新 Ticket 解释，避免再次产生“产物写进只读历史”。
6. **科学冻结项未被本次改动触碰（正向）：** 64 种子 SHA、C03/Ki-Kd-IC50、共价默认排除、`plan_sha256`、七轴、N/Plan A-B、G0-Ref、seed 20261211 均未变。

---

## 5. Verification 轴（真实结果汇总）

| 断言 | 真实证据 | 结论 |
|---|---|---|
| Wave1A 全绿 | 我本地跑 71/71；`migration-recheck/evidence.json` exit 0、71 tests | 成立 |
| A2 迁移修复生效 | 上述 + 7 根 `BLOCKED_AS_REQUIRED` | 成立（但未提交/未签收） |
| Wave1B 有缺陷 | 56 收集、53 过、1 失败、2 skip；失败为种子路径指向不存在目录 | 成立 |
| B1/B2 live 验收 | 显式运行 = 2 skipped | **不成立（从未在当前布局真正执行）** |
| B2 库存计数 | TSV SHA 与 summary 一致；423 对/419 PDB/64 靶点/239 官方（240 含陈旧） | 数据真实，但为迁移前产物 |
| B1 对账 | 36/36 PASS、种子哈希一致 | 数据真实，但 `evidence_paths` 指向旧 `/mnt/c/.../CKB_MAS/Thesis_Runtime` |

对照 GPT 对话声称的 Wave1B “73 collected、70 passed / 1 failed / 2 skipped、35 offline passed”：**本地无法复现**，因为 `_historical_paths.py` 与两个 relocated 测试不在工作树中。这是本次审查最需要用户注意的差异。

---

## 6. 开发准入判断

| 后续工作 | 准入 | 必须满足 |
|---|---|---|
| A2 收尾签收 | **可继续** | 补 `relation_type=None` 测试并修复→提交 3 文件→重跑 71/0→重写 `acceptance.md`→人工签收 |
| A3 疾病证据 | **有条件准入** | 待 A2 签收；A1 已在 main |
| A4/A5 | **有条件准入** | 待 A1/A2 签收 |
| B1/B2 迁移修复 | **可立即执行** | 应用 `Downloads/Wave1B_B1_B2_migration_cumulative.zip`（先核对 manifest 哈希）→离线 35 过→WSL 真实 live 非 skip→重生成 `Thesis_Runtime` 产物→更新工单 |
| B3 四层主键 | **暂缓** | 待 B1/B2 当前布局验收 |
| B5 检索网关 | **可独立批准** | 先解决 §4-5 运行根路径规定；不得自动启动 |
| B4/B6/B7 | **暂缓** | 依赖链 B3→B4、B5→B6a→B6b→B7；正式 N=80 需 GATE-B；B7 为 GATE-A(12/16) |
| 正式 M4 五模型实验 | **禁止启动** | 容量/样本/G0/协议/GATE-B 未冻结 |

---

## 7. 下一批工单（沿用既有编号，仅补状态）

按依赖顺序的建议（`to-tickets` 形式）：

1. **A2-CLOSE**（无前置）：修复 `relation_type=None` 门禁并加测试；提交现有 3 个迁移修复文件；重写并归档 `acceptance/A2/.../acceptance.md` 为 71/0 + 7 根阻断；请求人工技术签收。产出：可签收的 A2 证据包。
2. **B12-MIG-APPLY**（无前置，与 A2-CLOSE 并行）：对 `Wave1B_B1_B2_migration_cumulative.zip` 校验 `CHANGE_MANIFEST.json` 哈希后用正确 patch 路线合并；离线 35 过；真实 WSL live（B1 36/36、B2 419/423/64、239/240）非 skip；产物写入新的 `Thesis_Runtime` 目录；更新 B1/B2 工单状态。产出：当前布局可复验的 B1/B2。
3. **A3**（阻塞：A2-CLOSE）：D1/D2/D3、研究簇去重、两阶段人工漏斗、seed 20261211，T03/T04/T05。
4. **A4 / A5**（阻塞：A1、A2-CLOSE，可与 A3 并行）：C01–C10 化学清洗；结构 Q1/Q2/QX + 共价/site_type + 去重。
5. **A6 → A7**（链式）：七轴/非冗余/≤200/重放 → 生产适配/CLI/preflight/T01–T28（GATE-A 人工暂停）。
6. **B3**（阻塞：B12-MIG-APPLY）：四层主键并集 + 输入哈希 + 模型安全白名单 + T01。
7. **B5**（独立，需负责人批准 + 解决运行根路径）：结构化检索网关 + T04，`native_web_search=false`、G4 禁检索、8 次/10 条/15s/1 重试。
8. **B4 → B6a → B6b → B7**（按既有依赖；B7 停在 GATE-A）。

---

## 8. 结论

- 项目**不需要重新设计整体架构**；A1 稳固，A2 实现基本达标但有一处真实 Spec 缺口且迁移修复未提交/验收文档滞后。
- 当前最紧要的两件事：**(1) 收尾并签收 A2**；**(2) 把已下载但未应用的 B1+B2 migration 累计补丁合并并做真实 live 复验**。在此之前不应启动 B3；B5 可独立评估。
- B1/B2 的既有库存/对账**数据本身可信但为迁移前产物**，不能当作统一布局验收证据。
- 本报告的所有“通过/失败”均来自本次真实运行，不采信历史对话中的汇总数字。

---

### 附：本次生成的相关文件
- 审查报告（本文件）
- `HANDOFF.md`（同目录，供 GPT/Gemini/Codex 跨模型接续）
- 既有参考：`Thesis_Runtime/acceptance/A2/2026-12-11/`、`Thesis_Runtime/m4_benchmark/`、`C:\Users\14602\Downloads\Wave1B_B1_B2_migration_cumulative.zip`