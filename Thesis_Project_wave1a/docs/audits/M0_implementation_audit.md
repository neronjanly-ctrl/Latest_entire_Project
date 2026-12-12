# M0 接口与历史资产基线审计报告

审计日期：2026-12-11 (Asia/Shanghai)  
审计范围：`CKB_process_v2` M1–M8 源码、`C:/RA-KDP/GenericComputationPlatform` WF2–WF5 源码、`ExpA_v2/inputs/targets_64.txt` 与本地运行环境  
审计原则：严格只读，未修改任何历史代码或实验目录；未联网探测外部 API（网络探测归属 `preflight`）。

---

## 1. 历史资产与关键文件 SHA-256 登记

| 资产路径 | 核验状态 | 关键属性 | SHA-256 |
| --- | --- | --- | --- |
| `../ExpA_v2/inputs/targets_64.txt` | 可读（只读） | 64 条非空记录，格式 `标签: UniProt` | `d07265a6aeeaff6ae914054167643e8ef7df917978644c9b4d4fd399dff1715c` |
| `../CKB_process_v2/pipeline.py` | 可读（只读） | M1→M7→M3→M2/M4→M5→M6→M8 编排 | `d2871bbcf836213bcebedb96da33f12dcca862a82260f37cb62af3e476061191` |
| `../CKB_process_v2/configs/default.toml` | 可读（只读） | Top-10、max 3 Holo、no Apo backfill | `8a2471e5950ea24aee329cdfc4745712a898dc5100f139afe91f4f50d1710183` |
| `../CKB_process_v2/M1/parser.py` | 可读（只读） | 冒号分隔解析，硬编码 4 位 PDB 正则 | `a4f673e18c3341a13e4aa4435caab647a6a5922b01f71a06544be40f90e7383f` |
| `../CKB_process_v2/M3/selector.py` | 可读（只读） | 覆盖分层、CCD 预筛、Top-10 排序 | `53378a1b5a476a5ba657ff3441c3cf898fc9ed175e04eabd7edd742773d95c9f` |
| `../CKB_process_v2/M4/holo_selector.py` | 可读（只读） | 严格 ACCEPT 门控、M2 重试、M4 串行递补 | `938660e12c5adf7b59a4e289c19f261711497dcade259849ad0aac4639444600` |
| `../CKB_process_v2/M5/protomol.py` | 可读（只读） | 无头 SYBYL-X 2.1.1 Protomol + MOL2 校验 | `8784d4cb55e50e3e01b10faad77472255a509d57710059ecc1ef371bb68be682` |
| `../CKB_process_v2/M6/payload_prep.py` | 可读（只读） | Docker `stcmz/mccs` 侧链修复与载荷生成 | `434eb36f6a4a8555b5368e3569472c460f4c687c7b9146fd3f8545e2738797ae` |
| `../CKB_process_v2/M7/wf_runner.py` | 可读（只读） | `.NET 7 CkbWfHost` 调 WF0–WF5 | `756b2de12c4b9e0569d2a95305e1a9df5d5c26a90f7250b6ae9ba9c6d02eeff` |
| `../CKB_process_v2/M8/workload_assembler.py` | 可读（只读） | 组装 `gcp_workloads` 与完整性校验 | `0f3df68eef351b438fc9634142404ba6e846b448c654f404b4b26c3de6e497a3` |
| `RA_KDP_硕士论文总体项目说明书_v1.1.md`（原下载版） | 已迁入并修正 2 处 v1.0 笔误 | 本轮唯一主规范 | `a93e5d1a2201165cfc5ec0d731603a6fa4eec173acdbde6d6b4b38ebd882c76c` |
| `docs/archive/RA_KDP_硕士论文总体项目说明书_v1.0.md` | 已归档 | 历史版本对照 | `dc0e349d3e60845bf1278cbf6654eda3cec5da5cba02376cda042624af83038e` |

---

## 2. 本地工具与运行环境核查

| 组件 | 实测路径 / 版本 | 状态与注意事项 |
| --- | --- | --- |
| Windows 默认 `python` | `Python 3.6.8` (`AppData\Local\Programs\Python\Python36\python.exe`) | **禁止用于本课题新代码**（缺少 3.11+ 类型语法与现代依赖） |
| Conda `RA_env` Python | `Python 3.11.14` (`C:\Users\14602\miniconda3\envs\RA_env\python.exe`) | 已装 `PyYAML 6.0.2`、`jsonschema 4.25.0`；**缺 `pytest`、`rdkit`** |
| Miniconda base | `Python 3.13.9` (`C:\Users\14602\miniconda3\python.exe`) | 备用解释器 |
| WSL Ubuntu + `CKB_process_v2/.venv` | `Python 3.12.3` (`/mnt/c/.../CKB_process_v2/.venv/bin/python`) | 已装 `pytest`、`yaml`、`jsonschema`；WSL 启动时出现 localhost 代理告警（NAT 模式），需在 `preflight` 验证联网 |
| Git | `git version 2.53.0.windows.2` | 已在 `Thesis_Project` 初始化 `main` 分支 |
| .NET SDK | `7.0.309` | 可编译运行 `CkbWfHost` |
| GenericComputationPlatform | `C:/RA-KDP/GenericComputationPlatform` | 目录与 WF0–WF5 C# 源码均存在 |
| SYBYL-X 2.1.1 | `C:/Users/14602/SYBYL-X2/sybylx2.1.1` | 目录存在（无头运行能力留待 `preflight` 小样本实测） |
| OpenBabel 2.4.1 | `C:/Program Files/OpenBabel-2.4.1` | 目录存在 |
| Docker | `C:\Program Files\Docker\Docker\resources\bin\docker.exe` | 二进制存在（daemon 与 `stcmz/mccs` 镜像留待 `preflight` 核验） |

> **Wave 1 环境行动项**：确定统一开发/测试虚拟环境（推荐在 `RA_env` 补装 `pytest` 或新建独立 `Thesis_Project` venv；分子标准化/InChIKey/Bemis-Murcko 骨架需在 M1 化学模块落地前安装 `rdkit`，或在 `preflight` 明确固定 RDKit 版本）。

---

## 3. `CKB_process_v2` 真实执行顺序与接口映射（关键发现）

### 3.1 真实顺序 vs 逻辑文档顺序
`CKB_process_v2/pipeline.py` 实际执行顺序为：

```text
M1 (parser)
  -> M7 (先跑 WF0-WF5，获取权威 ProteinSymbol/OrganismSymbol + live ChEMBL/FP2)
  -> M3 (discover_holo_candidates_for_target: 联网 Top-10 + CCD 预筛)
  -> M2 + M4 (select_accepted_holo_models_for_target: 逐 PDB 串行递补，凑够 3 ACCEPT 即停)
  -> M5 (run_m5_for_target: 对已 ACCEPT 模型生成 Pocket.mol2)
  -> M6 (run_m6_for_target: Docker MCCS 侧链修复 + pdbqt + Pocket.conf)
  -> M8 (assemble_gcp_workloads: 组装 gcp_workloads + 重建全局 FPDB + 完整性检查)
```

### 3.2 阻止直接调用 `run_pipeline()` 的 4 个硬性代码约束

1. **M3 忽略外部冻结计划**：`run_pipeline()` 内部固定调用 `discover_holo_candidates_for_target()` 重新拉取并排序 Top-10，无法直接消费 `selected_structure_plan.json`。
2. **M5/M6 失败不会触发向前递补**：`select_accepted_holo_models_for_target()` 在拿到 3 个 M4 `ACCEPT` 后即退出循环；后续 `M5` 或 `M6` 失败只会缩减成功模型数，不会回头拉取队列中第 4 个候选 PDB，也不支持构象信息增量去重（Jaccard / Cα RMSD / 骨架比较）。
3. **M1 仅支持 `Label: UniProt [4-char PDB]`**：`M1/parser.py` 第 15 行 `_PDB_RE = re.compile(r"^[0-9][A-Za-z0-9]{3}$")` 硬编码 4 位 PDB ID，裸 UniProt 行会因 `MISSING_SEPARATOR` 失败。新代码必须导出 `HGNC_SYMBOL: UNIPROT_ACCESSION` 并用不透明字符串保存 PDB 主键。
4. **M8 `IsReadyForHunting` 不校验活性门槛**：`M8/workload_assembler.py` 第 114 行仅检查 `<target>_ChemblCompounds.fp2` 文件是否存在，不校验 15 个合格唯一母体分子门槛。

---

## 4. 旧 `.NET WF2/WF3` 化学过滤核查与 `WF4/WF5` 黄金接缝（关键发现）

直接审计 `C:/RA-KDP/GenericComputationPlatform` 下四个 `Program.cs` 后证实：

### 4.1 严禁直接用旧 `WF1–WF3` 作为 W1 活性门槛统计口径
`ProcessChemblActivityData/Program.cs` (WF2) 与 `ProvisionLigandsForDocking/Program.cs` (WF3) 与 W1/v1.1 规范存在 **7 项直接冲突**：

| 维度 | W1 / v1.1 冻结规范 | 旧 WF2/WF3 源码实况 |
| --- | --- | --- |
| 终点白名单 | `Ki`、`Kd`、`IC50` | `ProvisionLigandsForDocking/Program.cs:112` **丢弃 `Kd`**，同时纳入 **`EC50`、`Activity`、`Inhibition`** |
| 活性阈值 | `0 < value <= 10000 nM` | 第 36、315–320 行设 `ActiveThreshold=1000`、`InactiveThreshold=10000`，将 `1000–10000 nM` 记为 `moderate(0)` 而非活性 |
| 关系符 | 仅精确 `=` | 第 319 行接受 `~`、`<`、`<=` 删失关系进入活性 |
| 靶点/测定过滤 | `SINGLE PROTEIN` + `confidence_score=9` + `assay_type=B` | WF2/WF3 完全未读或校验这三个字段 |
| 去重主键 | 标准化母体完整 Standard InChIKey | 按原始 `Molecule ChEMBL ID` 字符串去重，未做盐型/母体归一化 |
| 冲突处理 | 跨界冲突记 `ACTIVITY_CONFLICT` 并移出主计数 | 第 339–341 行对同 ID 分类值直接累加 `+= category.Value` |
| 单位换算缺陷 | 仅白名单浓度单位确定性换算 | 第 280–285 行换算 `ug.mL-1` 时误读 `fields[2]` (`Standard Type`) 作为分子量（历史代码 Bug） |

### 4.2 可直接复用的安全接缝：`WF4 + WF5`
审计 `BuildFingerprintDatabase/Program.cs` (WF4) 与 `PrecomputeFingerprints/Program.cs` (WF5) 发现：
- **WF4** 仅读取 `<proteinName>_ProvisionedCompounds.csv` 中的 `ID, Smiles` 列，调用 OpenBabel 生成全局 `CompoundFPDB_fp2.{data,idx}`；
- **WF5** 仅读取 `<proteinName>_ProvisionedCompounds.csv` 中的 `ID, Smiles, IsActive` 列（过滤 `ID.StartsWith("CHEMBL")`），写出每靶点 `<proteinName>_ChemblCompounds.fp2`。

**架构结论（已固化为 ADR-0002）**：
1. **化学清洗与计数完全由 W3 Python `chemistry.py` 执行**（冻结 ChEMBL 快照 → 规则 C01–C10 → 母体标准化与完整 Standard InChIKey 去重 → 冲突检测 → 10/15/20 敏感性统计）；
2. Python 端写出 W1 合规的 `<proteinName>_ProvisionedCompounds.csv`（每条代表唯一合格母体，`ID` 为对应母体 `CHEMBL...` 标识，`Smiles` 为规范异构 SMILES，`IsActive=1`）；
3. 通过 `M7/wf_runner.py` 的 `ensure_host_built` + `WF4/WF5` 接口生成 100% 兼容 RA-KDP 平台的 `.fp2` 与全局 `CompoundFPDB_fp2.{data,idx}`，再逐条校验实际可查询母体数 `>= 15`。

---

## 5. W3 `production_adapter.py` 衔接与失败递补闭环设计

为确保 Codex 与 Antigravity 按完全一致的口径交接“筛选名单 → 生产流水线 → 失败递补”，模块复用边界确定如下：

| 职责 | 执行方 | 复用的 `CKB_process_v2` 入口 |
| --- | --- | --- |
| 候选发现、证据、化学、结构元数据与七轴选择 | `src/ra_target_selection/*` | 仅复用 `M3.selector.classify_coverage_tier` / `classify_ccd_component` 等纯函数 |
| 靶点标准化元数据 (`Properties.txt` / `Proteins.csv`) | `production_adapter.py` | 可调用 `WF0` 或直接按 `PROTEINS_CSV_HEADERS` 生成并校验字段一致 |
| 单 PDB 下载与拆分（按冻结计划顺序） | `production_adapter.py` | `M4.holo_selector.run_single_pdb_m2_with_retry` |
| 单 PDB M4 决策 + 严格 ACCEPT 校验 | `production_adapter.py` | `M4.holo_selector.make_live_m4_runner` + `is_valid_accepted_holo_decision`（再叠 W1 口袋/质量 Q1/Q2 与构象增量检查） |
| 单模型 Protomol 生成与 MOL2 校验 | `production_adapter.py` | `M5.protomol.generate_pocket_mol2` + `_validate_tripos_mol2` |
| 单模型 Docker MCCS 载荷与 `Pocket.conf` 校验 | `production_adapter.py` | `M6.payload_prep.prepare_structure_payload` + `_validate_pocket_conf` |
| **模型级失败递补**（M4 拒/M5 败/M6 败/模型重复） | `production_adapter.py` 循环 | 沿 `selected_structure_plan.json` 冻结队列继续推进，直到凑齐 `<= 3` 个有增量且 M5+M6+对接冒烟全过模型或队列耗尽（零 Apo 补位） |
| **靶点级失败递补**（全部候选模型失败） | `panel_selection.py` + `production_adapter.py` | 锁定已成功靶点，重新启用失效冗余代表覆盖的候选，按第 8.4 节覆盖段 + 固定排序键确定性递补，写入 `panel_revision_trace.jsonl` |
| 合规指纹生成与全局载荷组装 | `production_adapter.py` | W3 写合规 `_ProvisionedCompounds.csv` → 调 `WF4`/`WF5` → `M8.workload_assembler.assemble_gcp_workloads(holo_only_mode=True)` + W3 双向一致性与双分支冒烟复核 |
