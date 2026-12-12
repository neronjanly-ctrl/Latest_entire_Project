# 2026-12-12 项目开发进度与工程复核

统一工作区：`CKB_MAS/Latest_entire_Project`。唯一主规范：`Thesis_Project/RA_KDP_硕士论文总体项目说明书_v1.1.md`。本记录依据当前源码、Git、真实测试及文件哈希，不以 Ticket 标签推断完成度。

## 当前可核实结论

| 范围 | 当前提交 | 本次核验 | 当前阶段 |
| --- | --- | --- | --- |
| main / A1 | `909b03e` | Git 干净，作为两分支共同 A1 基线；共享配置仍是旧种子路径 | 已有基础环境/公共契约；本次未跑主库测试，也未集成后续分支 |
| Wave 1A / A2 | `f8cb692` | **92 passed / 0 failed / 0 skipped，9.59s** | 工程实现和本轮修复已提交，待修复后的独立审查及用户技术签收 |
| Wave 1B / B1、B2 | `900347e` | **72 passed / 1 failed / 0 skipped，213.86s**；B1/B2 两个 live 均实际通过 | 历史盘点与库存技术功能可复验，整体分支尚未全绿 |
| A3–A7 | 无对应实现文件 | 检查 `src/ra_target_selection` 与工单依赖 | 尚未实现，`ready-for-agent` 是任务标签，不表示完成 |
| B3–B7（含 B6a/B6b） | 无对应实现文件 | `src/m4_benchmark` 仍仅包初始化；其余为后续工单 | 尚未实现；正式评测、抽样、检索网关与容量门禁未完成 |

不能把三个工作树各自的通过项合计为“主库已经集成全项目”。当前主要处于首周基础设施和 A2/B2 收尾阶段，不是正式核心资源生产或模型评测完成阶段。

## 本轮实际推进：A2 三类缺陷修复

基于 `6d5d882` 先复跑全量 **72 passed in 4.61s**，再从公开接口补 20 个回归用例。修复前 **20 failed / 26 deselected**，修复后全量 **92 passed**。提交：`f8cb6922322c8e659bbf5e14e5d4a65703f6e88d`。

| 发现 | 影响 | 已落地修复 |
| --- | --- | --- |
| HGNC/UniProt TSV 的关键身份字段缺失时默认 Approved/protein-coding/9606/reviewed/ACTIVE，或静默跳过缺 ID 的行 | 输入不完整可能被当成已验证的人源蛋白证据 | 缺少必需字段抛共享 `ContractError`，包括来源文件和行号；UniProt 必须提供 taxon、reviewed、entry_status；HGNC 必须提供 locus/status 和主标识。HGNC 作为人类专用来源保留其可选 taxon=9606 约定 |
| `SourcePage.http_status` 非 2xx 仍被视作正常页 | 429/503/404 空响应可写成成功零结果缓存 | 非 2xx 进入既有 HTTP 重试/耗尽技术阻断；失败不写缓存 |
| 仅对预置 Schema 哈希比较，未预置时不比较相邻页 | 实际跨页字段漂移可混入完整来源快照 | 首个观测到的 Schema 用于后续页比较；变化返回 `SCHEMA_CHANGED`、保留已获记录及 resume cursor，不写成功缓存 |

仅修改 A2 的 `identity.py`、`sources/base.py`、`test_identity_and_scopes.py`。未修改科学阈值、`src/common/`、历史输入、Wave 1B 源码或主库。Git diff whitespace 检查通过，提交后 A2 tracked 工作区干净。

Standards 复核：继续使用共享 `ContractError`；保持输入来源可追溯、失败不缓存、只读边界和输出目录分离；没有开展延期通用 I/O 重构。

Spec 复核：对应 §3.3 来源故障与 Schema 完整性、§5.3 身份证据，未扩大 disease/pathway scope；T01/T02/T24 及既有回归全绿。

本轮执行者同时实施了修复，因此这是有 RED/GREEN 证据的审查与修复闭环，**不冒充修复后的另一位独立审查者签字**。新提交仍交独立审查/用户技术签收；科研签字保持 pending。

## B1/B2 进度与唯一全量失败

本次完整执行 Wave 1B 的 73 项测试，其中真实历史 B1 和 B2 用例均通过、未 skip。唯一失败仍为 `test_verify_historical_targets_64_matches_m0_sha256_and_rejects_mismatch`。

- A2 中已修正的共享路径：`../../EXP1_/ExpA_v2/inputs/targets_64.txt`。
- main 与 Wave 1B 中仍为：`../ExpA_v2/inputs/targets_64.txt`。
- 失败类别：`CROSS_BRANCH_A2_CONFIG`；不是 B1/B2 实际历史路径解析回退，也不是种子哈希变化。
- 本次未私自修改 Wave 1B 共享配置、未跳过失败测试、未用运行时覆盖来宣称全量通过。

现有迁移后产物重新计算并核对：

| 产物指标 | 结果 |
| --- | --- |
| B1 资产清单 | 36 项、0 缺失；清单 SHA 与验收摘要一致 |
| B2 独立 PDB | 419 |
| B2 靶点–PDB 对 | 423；TSV 表头外真实 423 行 |
| 固定靶点分母 | 64 |
| M4 官方轨迹可恢复对 | 239 |
| M4 含陈旧磁盘产物可恢复对 | 240，不能与官方轨迹口径混用 |
| M2 原始结构可恢复对 | 345 |
| B2 TSV SHA-256 | `c3d1f95c9097a01d4f22044d248f4f52e29fa86d4ae2ced263f6e9130e7d6d56`，与 summary 一致 |

B2 的“模型可读投影”尚不能替代 B3/B5/B6 的正式模型输入信封。正式输入仍需白名单、输入版本/哈希与 G0 隔离；本次没有启动正式评测。

## 状态归档与下一步

1. A2 迁移子任务从滞后的 `needs-info` 改为 `resolved`；同步 Wave 1A spec 导航与 A2 Ticket 到当前 **92/0**，不覆盖旧 RED/失败证据。
2. A2 的 `ready-for-human / technical-pass` 保留：先复核新提交 `f8cb692`，再作技术签收。
3. 共享迁移修复 `e7c5ebf` 已导出为补丁；对 main 和 Wave 1B 的 `git apply --check` 均通过，**尚未应用/合并**。审核后可将这三个配置/守卫/回归文件集成并重新验收，清除跨分支失败。顶层 AGENTS 要求“不自动合并”，故本轮只提供可审阅补丁及无写入预检。
4. A2 技术验收后可安排 A3 的离线实现；B1/B2 独立复核后可安排 B3。B5 可独立筹备，但需明确 transport seam、输入信封和运行目录；仍不自动开启下一 Ticket。
5. RA 亚型、Reactome 稳定 ID/A06 人工映射等仍需正式采集前科研冻结；本次不将其虚构为已签字，也不一概作为所有离线工程工作的阻塞条件。

工程限制：Windows Git 可正常管理当前三个工作树；WSL Git 对现有 Windows 绝对 `.git` 指针有兼容限制。WSL Python 测试不受影响，本次 Git 操作使用 Windows Git。

## 原始证据

- [A2 修复前全量](a2-before.log) / [JUnit](a2-before.xml)
- [20 项 RED 复现](a2-review-red.log)
- [A2 修复后全量](a2-after.log) / [JUnit](a2-after.xml)
- [B1/B2 当前全量与失败栈](b12-current.log) / [JUnit](b12-current.xml)
- [分支与产物哈希](progress-evidence.json)
- [待集成的共享迁移补丁](0001-fix-wave1a-a2-relocate-frozen-64-seed-path-and-harde.patch) / [只读应用预检](shared-migration-patch-check.json)

主规范及历史文件未改写，未启动 A3/B3/B5、未合并 main、未生成 PI 或 GATE 签字。
