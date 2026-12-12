# 给网页端 GPT / Gemini 的决策问卷（Round 1 + Round 2 预备）

**用途：** 本地已按 mattpocock/skills 的 `code-review`（Standards/Spec/Verification）、`implement`/`tdd`、`to-tickets`、`handoff` 纪律完成真实审查。本问卷不是让网页重新分析项目，而是把**只有网页/模型才能决定的设计与契约选择**收集回来，再由本地作为执行工具落地并回传真实结果。
**From：** 本地执行端（opencode）
**To：** 网页端 GPT / Gemini
**答复方式：** 逐题回答。每题给“推荐答案”，回“同意 / 改为 …”即可；不确定请标注，不要跳过。Round 1 未答完前不要进入 Round 2 的落地。

---

## 0. 本地已确定的事实（网页无需再决定，仅供判断依据）

| 事实 | 真实证据 |
|---|---|
| Wave1A 全绿 | 本地 WSL Python 3.12.3 实测 **71 collected / 71 passed / 0 failed / 0 skipped**；`migration-recheck/evidence.json` exit 0 |
| A2 迁移修复已生效但未提交 | `wave1a` 未提交 3 文件（`configs/selection_config.yaml`、`src/ra_target_selection/config.py`、`tests/test_config_and_env.py`）；7 个历史根全部 `BLOCKED_AS_REQUIRED` |
| A2 验收文档滞后 | `acceptance/A2/2026-12-11/acceptance.md` 仍写 `BLOCKED_MIGRATION / 57-4 / 修复未执行`，与实测 71/0 矛盾 |
| A2 存在真实 Spec 缺口 | `identity.py:674-683`：`relation_type is None` 时绕过 `MISSING_RA_RELATION_TYPE`（配置 `require_explicit_ra_relation: true`） |
| Wave1B 现状 | 本地 WSL 实测 **56 collected / 53 passed / 1 failed / 2 skipped**；失败=种子路径指向不存在的 `Latest_entire_Project/ExpA_v2/...`；B1/B2 live 各 skip |
| 补丁未应用 | 本地无 `_historical_paths.py`、无两个 relocated 测试 |
| **正确补丁路线（已判定）** | 本地 6 个待改文件 SHA 全部等于 `CHANGE_MANIFEST.json.original_upload_sha256`（`_asset_catalog` `a4a50865…`、`_pdb_sources` `917660b9…`、`asset_reconciliation` `b0ba5523…`、`pdb_inventory` `b11bc0e2…`、`test_b1_acceptance_live` `d462c52b…`、`test_b2_acceptance_live` `2e58f903…`）→ 应使用 **`B1_B2_cumulative.patch`**，**不要**用 `B1_only_after_B2.patch` |
| 布局 | `Latest_entire_Project/{ExpA,ExpA_v2,CKB_*}` 全部缺失；`CKB_MAS/{EXP1_/ExpA,EXP1_/ExpA_v2,CKB_*}` 全部存在；真实种子 64 行、SHA `d07265…715c` 正确 |
| B1/B2 产物真实但为迁移前 | `pdb_inventory_64.tsv` SHA 与 summary 自洽（423 对/419 PDB/64 靶点/239 官方·240 含陈旧）；`b1` 36/36 PASS；但 `evidence_paths` 指向旧 `/mnt/c/.../CKB_MAS/Thesis_Runtime` |
| 补丁位置 | `C:\Users\14602\Downloads\Wave1B_B1_B2_migration_cumulative.zip`（含 patch、files、manifest、logs、README） |
| 分支 | `Thesis_Project`(main) / `_wave1a`(feat/wave1a) / `_wave1b`(feat/wave1b)；wave1b 的 B2 文件全为 untracked |

---

# Round 1（现在必须回答的前沿问题）

## A. 基线与合并策略

### ❓ Q1 — 是否授权本地直接应用累计补丁？
本地已判定正确路线为 `B1_B2_cumulative.patch`。请选择：
- **A（推荐）**：授权本地先 `git apply --check`，通过后应用，再跑离线 35 项；失败即停并回报。
- B：要求网页先逐文件审阅 patch 全文，再批准应用。
- C：不应用现成补丁；由网页基于真实基线重新给出 `_historical_paths.py` + relocated 测试（走 TDD）。

➡️ **推荐 A**：补丁来源可追溯、manifest 有哈希；先 `--check` 成本低、可快速验证。若 apply/测试失败，再退回 B/C。

**网页需回传：** A/B/C 的选择；若选 C，给出设计约束（但不要在本轮写代码，先定 seam 与验收）。
**本地将执行并回传：** `git apply --check` 结果、应用后 `pytest -o addopts='' -q tests/test_b1_history_asset_audit.py tests/test_b1_relocated_workspace.py tests/test_b2_pdb_inventory_64.py tests/test_b2_relocated_workspace.py` 的真实计数。

---

### ❓ Q2 — 应用补丁后的提交治理
B2 现存大量 untracked 文件 + 未提交修改。请选择提交策略：
- **A（推荐）**：先“应用补丁 + 离线 35 通过”→ 拆成两个 commit（`B2 base` 与 `B1/B2 migration` 分开）→ live 验收通过后再签收。
- B：全部保持未提交，直到 live 验收通过一次性提交。
- C：不提交，仅工作树交付。

➡️ **推荐 A**：便于回溯，且符合“工程验收记录与人工签字分开”。

**网页需回传：** 两个 commit 的目标信息/拆分边界（本地执行 commit，或明确“本地不得 commit、仅保留工作树”）。
**本地将回传：** `git status --short`、rename/add 清单、两个 commit 的 diff --stat。

---

### ❓ Q3 — wave1b 共享配置失败的处置
`wave1b` 全量回归有 1 个失败：`test_verify_historical_targets_64`（种子路径旧）。README 明确 `configs/selection_config.yaml` 迁移由 Wave1A 负责。请选择：
- **A（推荐）**：wave1b **不**私改共享配置；等待 A2-CLOSE 合并后再复核；签收时把该 1 失败记为“跨分支已知阻塞”。
- B：在 wave1b 临时 override 该路径（需网页确认不违反共享配置所有权）。
- C：把该测试从 wave1b 验收范围移除。

➡️ **推荐 A**：避免分支所有权冲突与二次分叉。

**网页需回传：** 选择；若 B，给出 override 的具体边界。

---

## B. A2 定稿

### ❓ Q4 — `relation_type=None` 的语义（真实 Spec 缺口）
对 optional DB，当 `require_explicit_ra_relation: true` 时，`relation_type is None` 应如何处理？
- **A（推荐）**：视为“缺失”→ 拒绝并记 `MISSING_RA_RELATION_TYPE`（与“空白字符串”一致）；补一个 `None` 回归测试。
- B：视为“非关系记录”→ 转 `PENDING_REVIEW` 并记录原因码（保留召回）。
- C：维持现状（仅空白拒绝），但需说明为何 `None` 可放行。

➡️ **推荐 A**：与 Spec §5.2“只取 RA 关系记录”一致，且与现有空白拒绝逻辑对称。若担心误杀，选 B 但必须写清“何时进入人工复核”。

**网页需回传：** A/B/C；若 B，给出原因码与漏斗位置。
**本地将执行：** 先写 RED（`None` 用例失败）→ 最小修复 → GREEN；回传 diff 与测试计数。

---

### ❓ Q5 — A2 验收文档与状态定稿
实测 71/0 已达成，但 `acceptance.md` 仍是 57/4 blocked。请定稿：
- **A（推荐）**：重写验收记录为“71/0 + 7 根阻断 + 种子 hash 不变”，技术项勾选；**人工科研签字仍留 pending**；Ticket 状态设为网页指定的目标字符串。
- B：保持 `needs-info`，仅追加一段“复验已通过”。
- C：完全按网页给出的新模板重写。

➡️ **推荐 A**：技术事实与人工签字分离，既不夸大也不保留过时结论。

**网页需回传：** 目标 Ticket 状态字符串（如 `resolved` / `ready-for-human` / 其它）与验收表格要勾选的条目。
**本地将回传：** 改写后的 `acceptance.md` 与最终 `pytest` 日志路径（不代替人工签字）。

---

## C. 优先级与分工

### ❓ Q6 — 下一轮并行安排与先后
- **A（推荐）**：先并行 **A2-CLOSE**（Q4+Q5+提交）与 **B12-MIG-APPLY**（Q1+Q2+live）；两者完成后再开 **B5**（独立、可立即出可验证新功能）与 **A3**（需 PI 先定疾病范围/Reactome/A06 人工映射）；**B3 等 B1/B2 live 通过**。
- B：先只做 A2-CLOSE，其余全部等待。
- C：先做 B5，把 A/B 两线都延后。

➡️ **推荐 A**：A2 和 B1/B2 是当前唯一“阻断基线”的两件事；B5 不依赖真实历史数据，最适合零额度风险地立即推进。

**网页需回传：** 顺序与并行集；哪些必须等 PI 签字。

---

### ❓ Q7 — GPT / Gemini 职责切分（防冲突）
请指定：
- 补丁 review 由谁（GPT-A / Gemini-A）？
- A3 设计由谁、B5 实现由谁？
- 是否确立硬规则“**同一 ticket 只有一个实现者，另一个只做独立 review，双方不先交换结论**”？

➡️ **推荐：** 遵循硬规则；例如 GPT-A 审 `B1_B2_cumulative.patch`（Standards/Spec），Gemini-A 独立复算 423/419/64+live；A3 设计给一个窗口、B5 实现给另一个，互不越界。

**网页需回传：** 角色表（谁做哪个 ticket、谁 review）。

---

## D. 交付与验证契约（先定，避免返工）

### ❓ Q8 — 本轮及后续的交付格式与“验收门槛”
- **A（推荐）**：统一交付 = `patch` + `CHANGE_MANIFEST.json`（含 before/after SHA-256）+ RED/GREEN 真实日志 + 本地执行命令 + “未验证项”清单；**live 测试必须实际执行，skip 视为未验证、不得签收**；禁止虚构测试/API 记录。
- B：允许“完整文件覆盖”为主。
- C：允许 skip 作为通过。

➡️ **推荐 A**：与既有 manifest 机制一致，且能杜绝“报告通过但未真跑”的重复问题。

**网页需回传：** A/B/C。

---

# Round 2（预备，待 Round 1 决定后再答/启用）

> 这些问题依赖 Round 1 的选择（尤其 Q6/Q7）。现在列出以便提前准备，不要求本轮回答。

### ❓ Q9 — B5 运行根路径冲突裁决（必须先解决）
Ticket 05 要求缓存/日志写 `../CKB_RuntimeData/thesis_wave1b/`；顶层 `AGENTS.md` 要求新产物进 `../Thesis_Runtime/`、旧 `CKB_RuntimeData` 只读。
➡️ **推荐：** 新产物统一 `Thesis_Runtime/m4_benchmark/...`；更新 Ticket 05 的路径解释并记录（可加 ADR）。请给出具体子目录结构。

### ❓ Q10 — B5 的 seam 与离线验收
➡️ **推荐：** 唯一测试 seam = 可注入 `transport`（mock）；T04 全离线 mock；真实 endpoint 只在本地授权后做一次 smoke。请网页给出 six-tool 的返回 schema、预算/截断/重试的数据形状。

### ❓ Q11 — 正式“模型安全信封”最小字段白名单（跨 B3/B5/B6）
现有 B2 `extract_model_readable_view()` 仅按 `audit_only_` 前缀过滤，仍含历史路径/可恢复性元数据。
➡️ **推荐白名单：** 仅 `target_uniprot`、`pdb_id`、结构客观元数据（method/resolution/primary file hash）、`input_hash`、`input_variant_id`；**禁止**历史决策/redock/路径/可恢复性/GT。请网页据此给出 schema 级 allow/deny 列表，供 B3 直接实现。

### ❓ Q12 — “网页可推进 vs 必须停等 PI 签字”的边界清单
➡️ **推荐：** 网页可推进=纯工程实现/测试/文档/审查；必须停等 PI=RA subtype 白名单、Reactome 稳定 ID 与 A06 人工映射、A5 Q2/共价例外、A6 跨蛋白冗余删除、B4 正式 N、B7 Plan A/B、任何 GATE。请确认或补充。

---

## 附：本地可立即执行的验证命令（供网页指定取舍）

```bash
# 补丁应用前检查（wave1b 根目录）
git apply --check /path/to/B1_B2_cumulative.patch

# 应用后离线（预期 35 passed）
.venv/bin/python -m pytest -o addopts='' -q \
  tests/test_b1_history_asset_audit.py tests/test_b1_relocated_workspace.py \
  tests/test_b2_pdb_inventory_64.py tests/test_b2_relocated_workspace.py

# live（必须真执行、非 skip）
.venv/bin/python -m pytest -o addopts='' -q -rs \
  tests/test_b1_acceptance_live.py tests/test_b2_acceptance_live.py

# 重生成到新目录（不覆盖历史）
WS="$(realpath ..)"
.venv/bin/python -m history_audit.asset_reconciliation --workspace-root "$WS" --repo-root "$PWD" \
  --output-dir "$WS/Thesis_Runtime/m4_benchmark/b1_migration_recheck"
.venv/bin/python -m history_audit.pdb_inventory --workspace-root "$WS" --repo-root "$PWD" \
  --output-dir "$WS/Thesis_Runtime/m4_benchmark/b2_migration_recheck"
```

> 注：`B1_B2_cumulative.patch` 尚未在 `Downloads` 解压；本地在执行前会先解压并核对 `CHANGE_MANIFEST.json` 的 before/after 哈希，任何不符即停并回报网页，不盲目覆盖。