# A2 验收记录：迁移已修复 + 可选库关系门禁已修（技术回归通过，待独立审查与人工签字）

> 本文件为 2026-12-11 复验后的更新版，**覆盖**此前 `BLOCKED_MIGRATION / 57 passed / 4 failed` 的结论。旧结论及其 `pytest.log`/`pytest.xml` 仍保留于本目录作为历史证据，不予删除。

- 日期：2026-12-11（Asia/Shanghai）。
- 范围：Wave 1A / Ticket 02（A2），不涉及 Wave 1B（另由 B12-MIG-APPLY 处理）。
- 当前目录：`C:/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project/Thesis_Project_wave1a`。
- 分支：`feat/wave1a`。
- 基线 `909b03e` → 实现 `615a118` → 既有修复 `82b86cb` → 本轮迁移修复 `e7c5ebf` → 本轮身份规则修复 `6d5d882`。
- 技术执行：本地 opencode（Round 1 授权）。独立 code-review：**待另一窗口**。人工科研签字：**PENDING（未执行）**。
- 结论：**技术回归通过 72 passed / 0 failed**；迁移阻塞（种子路径、历史目录保护、venv 指针）已解决；可选库 `relation_type` 缺失/空白及 CLINICAL_MECHANISM 提前返回绕过均已修复并有回归测试。**尚未**代表独立审查或科研签字通过。

## 验收矩阵（真实结果）

| 验收项 | 当前结果 | 证据与限制 |
| --- | --- | --- |
| 全量回归 | **通过：72 passed / 0 failed（3.09–5.15s）** | WSL Ubuntu Python **3.12.3**、pytest 9.2.0；`identity-relation-fix-recheck/pytest.log` + `pytest.xml` |
| 真实 64 种子 | 通过 | 真实路径 `CKB_MAS/EXP1_/ExpA_v2/inputs/targets_64.txt`；64 行；SHA-256 `d07265a6aeeaff6ae914054167643e8ef7df917978644c9b4d4fd399dff1715c`（不变） |
| 迁移后历史目录保护 | 通过 | `migration-recheck/evidence.json`：`EXP1_/ExpA`、`EXP1_/ExpA_v2`、`CKB_process_v2`、`CKB_DataProcess`、`CKB_RuntimeData`、`Thesis_Project_wave1b`、`C:/RA-KDP` 均 `BLOCKED_AS_REQUIRED`，`filesystem_write_attempted=false` |
| 虚拟环境入口 | 通过 | `migration-recheck/venv-repair.json`：local env 修复、依赖锁定版本未变（Python 3.12.3） |
| 可选库显式 RA 关系（None/空白/空格） | 通过（本轮修复） | `identity.py::_optional_database_reject` 将 `None`、`""`、`"   "` 统一视为缺失 → `MISSING_RA_RELATION_TYPE`；新增回归测试 |
| 临床/机制通道不得绕过关系守卫 | 通过（本轮修复） | CLINICAL_MECHANISM 提前返回前复用同一守卫；`db:clinical_missing` 现被拒，`db:clinical_valid` 仍入临床通道 |
| 有效关系 / 禁止药物扩展 / 非可选来源 | 通过 | 有效关系入组；`DRUG_TARGET_ONLY`/`is_drug_target_expansion_only` 仍拒；非可选来源（open_targets）`relation_type=None` 不被误拒 |
| 排除轨迹保留 | 通过 | 被拒可选库记录保留在 `identity_issues.tsv`（`issue_subtype=MISSING_RA_RELATION_TYPE`，`reason_code=OUT_OF_RA_SCOPE`），未静默丢弃 |
| Standards / Spec 双轴独立审查 | **未完成** | 本轮为本地实现与自测；须由另一网页窗口独立复核后方可视为双轴签字 |
| 人工验收 / 科研冻结 | 待确认 / 未执行 | 用户授权工程开发与技术验收 ≠ PI 科研签字；`human_scientific_signoff` 仍为 null |

## 本轮变更

1. **迁移修复（commit `e7c5ebf`）**：`configs/selection_config.yaml`（种子路径 `../../EXP1_/ExpA_v2/...`）、`src/ra_target_selection/config.py`（补全 `EXP1_/`、`CKB_RuntimeData`、wave1b、`C:/RA-KDP` 只读保护，`latest_entire_project` 布局识别）、`tests/test_config_and_env.py`（迁移只读边界回归）。
2. **身份规则缺陷修复（commit `6d5d882`）**：`src/ra_target_selection/identity.py` 抽取并复用 `_optional_database_reject()`，`relation_type is None` 不再放行；CLINICAL_MECHANISM 提前返回前先执行该守卫；`tests/test_identity_and_scopes.py` 新增 1 个综合回归测试（None/空白/空格/有效关系/禁止扩展/非可选来源/临床绕过/排除轨迹）。

## 变更哈希（before = `82b86cb` HEAD 内容，after = 提交后工作树）

| 文件 | before_head_sha256 | after_sha256 |
| --- | --- | --- |
| configs/selection_config.yaml | `40709aaf2cb8c8875467b49f8c0ae39c57310aecbe5754d674fd4ed88b3a869d` | `9db704cfd3107c5da87620d178a3a8751f00b388cf0a027a0a8aea4221f2a7b3` |
| src/ra_target_selection/config.py | `acc1f94f19051ae9dda3e534a59c262471627bbfc66df0d3af16364ba20f8a2c` | `2b4efa87736ea4cf7c332a65c1eff6d68827692d8d0fd526efb834155ba7da97` |
| tests/test_config_and_env.py | `5a5523b8672b9efbc286136998e843669a722e48709954017d3cd654a267f71f` | `327e7c056126397506f3ddfe6646ba9aea8d9672a075fa7f57b93890e45e6c69` |
| src/ra_target_selection/identity.py | `7e4e24d6d8a2cb7763a66984d2dae0bdd81395c29578099da19bfbb85b12a727` | `a549fe68aa0bb4c10268f8485b75b5947e8cb71e23644f6e7252e4a8207cc29a` |
| tests/test_identity_and_scopes.py | `e9105efa89a58d2c8f7d92e2eb6b052c5d490d572ea25559c0eb2d0acf0521c6` | `f9de17c726897b98ec5e9a206dfbbd0674fc192aa2a5c8ea02623c56fa7c5bcd` |

## 复核命令（本机 WSL）

```bash
cd /mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project/Thesis_Project_wave1a
./.venv/bin/python --version     # 3.12.3
./.venv/bin/python -m pytest -o addopts= -q -rs
# 期望：72 passed
```

## 遗留 / 限制（诚实记录）

- **WSL `git` 与 Windows `git` 对 worktree `.git` 指针解析不同**：本 worktree 的 `.git` 写的是 Windows 绝对 `gitdir`，WSL 中的 `git` 报 `not a git repository`，而 Windows `git` 正常。本轮未重建/重置仓库；提交均用 Windows `git` 完成，测试不受影响。若需 WSL 内 git 操作，需另立迁移修复（未授权本次执行）。
- 独立双轴 code-review 与 PI 科研签字仍未完成；A3 离线开发须在二者之后放行。
- 本记录不涉及 Wave 1B；不涉及正式模型实验或 GATE-A/B/C。

## 归档动作

- Ticket 02：技术状态更新为 `technical-pass`（72/0），验收框 3、4 勾选；双轴审查框与人工签字仍未勾选。
- 证据：`identity-relation-fix-recheck/pytest.log`、`identity-relation-fix-recheck/pytest.xml`；历史 `migration-recheck/`（71/0）与旧 `pytest.log` 保留。