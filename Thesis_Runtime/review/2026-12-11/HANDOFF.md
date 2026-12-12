# HANDOFF — RA-KDP / CKB_MAS（2026-12-11 审查后）

> 写于 2026-12-11。以下每条在当时为真，接续前请先核对分支/工单/磁盘状态，不要假定未变。

## 状态快照
- 工作区：`C:\Users\14602\Desktop\RA_Study\CKB_MAS\Latest_entire_Project`（`Thesis_Project` 主库 / `_wave1a` feat/wave1a / `_wave1b` feat/wave1b / `Thesis_Runtime`）。
- 权威规范：`Thesis_Project/RA_KDP_硕士论文总体项目说明书_v1.1.md` + `specs/01_...v1.1.md` + 顶层 `AGENTS.md`。历史资产在 `CKB_MAS/{EXP1_/ExpA,EXP1_/ExpA_v2,CKB_DataProcess,CKB_process_v2,CKB_RuntimeData}`，只读。
- **A1**：已实现、已入 `main`，验证通过。
- **A2**：工作树已含 3 个未提交迁移修复（`configs/selection_config.yaml`、`src/ra_target_selection/config.py`、`tests/test_config_and_env.py`）；真实 `pytest` = **71 passed / 0 failed**；`migration-recheck` 证明 7 个历史根全阻断、种子 SHA 不变。**但** `acceptance/A2/2026-12-11/acceptance.md` 仍写 `BLOCKED_MIGRATION / 57-4 / 修复未执行`（滞后）；且 `identity.py:674-683` 对 `relation_type is None` 未拒绝（Spec 缺口）。未提交、未签收。
- **A3–A7**：未实现。
- **B1/B2**：代码与真实产物存在，但**仍按旧同级布局**读历史根；`_historical_paths.py` 与 relocated 测试**不在**本地工作树。`wave1b` 真实 `pytest` = **56 collected / 53 passed / 1 failed / 2 skipped**；B1/B2 live 各 skip。B2 库存 TSV SHA 与 summary 自洽（423 对/419 PDB/64 靶点/239 官方·240 含陈旧），但为**迁移前**产物（`evidence_paths` 指向旧 `/mnt/c/.../CKB_MAS/Thesis_Runtime`）。
- **已下载未应用**：`C:\Users\14602\Downloads\Wave1B_B1_B2_migration_cumulative.zip`（含 `_historical_paths.py`、`test_b1_relocated_workspace.py`、`test_b2_relocated_workspace.py`、`B1_B2_cumulative.patch`、`B1_only_after_B2.patch`、`CHANGE_MANIFEST.json`、logs）。GPT 对话声称的“73 collected / 35 offline passed”在本地**无法复现**，正因该补丁未合并。
- **B3–B7**：未实现。正式 M4 五模型实验未启动。

## 环境
- 用各工作树自己的 WSL Ubuntu Python 3.12 `.venv`（实测 3.12.3 / pytest 9.2.0）。**不要**用 Windows 默认 Python 3.6.8。
- 复跑：`cd <worktree> && ./.venv/bin/python -m pytest -o addopts='' -q -rs`（项目 `addopts=-q` 会隐藏汇总行，用 `-o addopts=''` 可看到计数）。

## 下一步（按依赖）
1. **A2-CLOSE**：修 `relation_type=None` 门禁并加回归测试；提交 3 文件；重写 `acceptance.md` 为 71/0 + 7 根阻断；人工技术签收。→ 之后才可启动 A3。
2. **B12-MIG-APPLY**（可与 1 并行）：先核对 `CHANGE_MANIFEST.json` 的基线哈希，选对 patch 路线合并；离线 35 过；WSL 真实 live（B1 36/36、B2 419/423/64、239/240）必须**实际执行不 skip**；产物写入新的 `Thesis_Runtime` 目录，保留旧归档；更新 B1/B2 工单。
3. 通过后：**A3/A4/A5**（A4/A5 可并行）、**B3**（依赖 B1/B2）。**B5** 无 B1–B4 依赖，可单独批准，但开工前须解决运行根路径规定冲突（Ticket 05 的 `CKB_RuntimeData/thesis_wave1b` vs 顶层 AGENTS 的 `Thesis_Runtime`）。
4. 再后：A6→A7（GATE-A 暂停）、B4→B6a→B6b→B7（B7 停 GATE-A）。正式 N=80 需 GATE-B。

## 建议 Skills
`code-review`（Standards/Spec 分离 + Verification）、`diagnosing-bugs`（真实 live 失败复现）、`implement` + `tdd`（只做已批准工单，先红后绿）、`to-tickets`（只更新既有编号）、`handoff`。

## 不得更改 / 冻结项
v1.1 唯一主规范与科学阈值；64 种子 SHA `d07265a6…715c` 只读；C03/Ki-Kd-IC50/共价默认排除；`plan_sha256`；七轴 A01–A07；N=80（100/120 上限 120）/Plan A-B；seed 20261211；G0-Ref 定义与物理隔离；GATE-A 2026-12-16、GATE-B 2026-12-23、GATE-C 2027-01-10。历史目录与 `C:/RA-KDP` 只读；不复制密钥；不让正式评测窗口接触 GT/历史答案；不虚构 API 或测试记录。

## 参考
- 本目录 `REVIEW_REPORT_INDEPENDENT.md`（完整审查）
- `Thesis_Runtime/acceptance/A2/2026-12-11/`、`Thesis_Runtime/m4_benchmark/`
- `C:\Users\14602\Downloads\Wave1B_B1_B2_migration_cumulative.zip`、`REVIEW_B1_B2.md`、`HANDOFF_B1_B2.md`
- 原始 skills：https://github.com/mattpocock/skills