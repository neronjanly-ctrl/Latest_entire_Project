# RA-KDP 统一项目工作区

用户于 2026-12-11 确认：未来一个月使用本目录 `Latest_entire_Project` 统一管理项目。

- 唯一主规范：`Thesis_Project/RA_KDP_硕士论文总体项目说明书_v1.1.md`。子规范、代码和配置不得更改其中的科学准入、统计口径和结论边界。
- 主库：`Thesis_Project`；Wave 1A 工作树：`Thesis_Project_wave1a`；Wave 1B 工作树：`Thesis_Project_wave1b`。在对应分支执行各自任务，保留文件所有权边界，不自动合并或启动下一 Ticket。
- 新运行数据、缓存、验收日志与发布产物：`Thesis_Runtime/`，位于源码库外。所有新工作默认使用此统一布局。
- 历史资产原地只读引用：`../CKB_DataProcess`、`../CKB_process_v2`、`../EXP1_/ExpA`、`../EXP1_/ExpA_v2`、`../CKB_RuntimeData`。不得为了兼容旧路径移动、复制覆盖或改写历史结果。`C:/RA-KDP` 继续只读。
- 历史 64 种子实际路径：`../EXP1_/ExpA_v2/inputs/targets_64.txt`（相对本文件）；仓库内配置使用 `../../EXP1_/ExpA_v2/inputs/targets_64.txt`。冻结 SHA-256 保持 `d07265a6aeeaff6ae914054167643e8ef7df917978644c9b4d4fd399dff1715c`。
- 主说明书和既有文档中的旧 `CKB_MAS/Thesis_Project*` 绝对路径、旧历史相对链接需按本布局解释并逐项修正；不据旧链接推断文件已丢失，不修改科学内容。
- 使用每个工作树自己的 WSL Ubuntu Python 3.12 `.venv`，禁止 Windows 默认 Python。迁移后先核对解释器、导入路径及依赖版本。
- 工程验收记录与人工科研签字分开；未批准的疾病范围、通路映射及 GATE 签字保持待审。

各仓库内的 `AGENTS.md` 继续规定科学边界、测试、审查和任务记录纪律。本文件记录当前统一目录定位。
