# B12-MIG-APPLY 验收记录（Wave 1B：B2 Base + B1/B2 统一布局迁移）

- 日期：2026-12-11（Asia/Shanghai）。
- 范围：Wave 1B / Ticket 02（B2）与 Ticket 01（B1）统一工作区迁移；不涉及 Wave 1A、不涉及正式实验。
- 工作树：`Thesis_Project_wave1b`，分支 `feat/wave1b`，基线 `421f690`。
- 技术执行：本地 opencode（Round 1 授权）。独立 code-review：**待另一窗口**。PI 科研签字：**PENDING**。
- 结论：**迁移已应用并真实 live 验收通过**；B1/B2 产物在新统一布局下重生成且内部自洽。唯一剩余失败为跨分支共享配置（`CROSS_BRANCH_A2_CONFIG`），按约定不由本分支修改。

## 提交

| 提交 | 内容 |
| --- | --- |
| `5192cd6` | `feat(wave1b/b2)`：原始 B2 实现（B2 Base 边界）——`_pdb_sources.py`、`_schemas/`、`pdb_inventory.py`、两个 B2 测试、`_io_guard.py`/`asset_reconciliation.py` 既有修改 |
| `900347e` | `feat(wave1b/b12)`：应用 `B1_B2_cumulative.patch`（新增 `_historical_paths.py` + 两个 relocated 测试；改 6 文件） |

补丁路线判定：本地 6 个既有文件 SHA 全部等于 `CHANGE_MANIFEST.original_upload_sha256`，3 个新增文件原本不存在 → 使用 **`B1_B2_cumulative.patch`**（非 `B1_only_after_B2.patch`）。`git apply --check` 退出码 0，应用退出码 0。

## 交付字节核验（重要：EOL 说明）

`core.autocrlf=true` 使 Windows 工作树为 CRLF；`git apply` 后工作树直接 SHA 与交付不一致，但 **LF 归一后 9/9 全等于 `delivery_sha256`**，且**提交后的 git blob（LF）9/9 全等于 `delivery_sha256`**。即仓库内容与交付完全一致，差异仅为 Windows 工作树换行。详见 `CHANGE_MANIFEST_ROUND1.json`。

## 测试（真实运行）

| 项 | 结果 | 证据 |
| --- | --- | --- |
| 35 项离线联合 | **35 passed** | 本记录对应提交后运行 |
| B1/B2 live（必须非 skip） | **2 passed，0 skipped（56.09s）** | `live-pytest.log` / `live-pytest.xml` |
| Wave1B 全量 | **72 passed / 1 failed / 0 skipped（62.47s）** | `full-pytest.log` / `full-pytest.xml`；失败=`test_verify_historical_targets_64_matches_m0_sha256_and_rejects_mismatch`（共享配置，见下） |

Python：WSL Ubuntu **3.12.3**，pytest 9.2.0。真实历史根：`CKB_MAS/EXP1_/ExpA`、`EXP1_/ExpA_v2`、`CKB_DataProcess`、`CKB_process_v2`、`CKB_RuntimeData`（只读）。

## 重生成的独立产物

### B1 — `Thesis_Runtime/m4_benchmark/b1_migration_recheck/`

- `status=PASS`、`asset_count=36`、`missing_assets=0`、`discrepancies=[]`。
- `targets_64_entry_count=64`，`targets_64_sha256_matches=true`（`d07265…715c`）。
- `manifest_sha256=16da8ab4…9815b`，`reconciliation_content_sha256=c1e784e4…57e5`。
- `evidence_paths` 已指向**新的** `b1_migration_recheck`（不再是旧的 `/mnt/c/.../CKB_MAS/Thesis_Runtime`）。

### B2 — `Thesis_Runtime/m4_benchmark/b2_migration_recheck/`

- `p64_unique_pdb_count=419`，`c64_target_pdb_pair_count=423`，`fixed_target_denominator=64`。
- `m4_recoverable_official_trace_pairs=239`，`m4_recoverable_including_stale_disk_pairs=240`，`m2_raw_pdb_recoverable_pairs=345`。
- `targets_64_sha256_matches=true`。
- `inventory_tsv_sha256=c3d1f95c…d6d56`，实测 TSV SHA 相同；TSV 424 行（表头 + 423 对）。
- `summary_sha256=e23c2570…8b935`。
- 说明：与迁移前旧产物的 TSV 字节哈希不同属预期（路径字符串变化），库存计数语义一致。

## 跨分支共享配置（CROSS_BRANCH_A2_CONFIG）

- `wave1b/configs/selection_config.yaml` **未修改**（所有权属 Wave1A），仍为 `../ExpA_v2/inputs/targets_64.txt`。
- 该路径在新布局不存在，导致全量中 1 项 `test_verify_historical_targets_64_*` 失败；B1/B2 live 与离线不受影响。
- 解决方式：由维护者在审核后集成 Wave1A `e7c5ebf` 的已验收配置（`../../EXP1_/ExpA_v2/...`），本分支不私自 override。

## 限制与诚实声明

- 独立双轴 code-review 与 PI 科研签字未完成。
- 未修改任何科学阈值、冻结规则、历史资产或主说明书。
- `python -m history_audit.*` 需 `PYTHONPATH=src`（该 venv 未做 editable 安装）；重生成时已使用。
- 未强制覆盖、未重置仓库、未删除旧归档产物（旧 `m4_benchmark/*.tsv|json` 保留）。

## 复核命令

```bash
cd /mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project/Thesis_Project_wave1b
./.venv/bin/python -m pytest -o addopts= -q -rs \
  tests/test_b1_history_asset_audit.py tests/test_b1_relocated_workspace.py \
  tests/test_b2_pdb_inventory_64.py tests/test_b2_relocated_workspace.py    # 35 passed
./.venv/bin/python -m pytest -o addopts= -q -rs \
  tests/test_b1_acceptance_live.py tests/test_b2_acceptance_live.py          # 2 passed, no skip
```

```bash
PYTHONPATH=src ./.venv/bin/python -m history_audit.asset_reconciliation \
  --workspace-root /mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project \
  --repo-root "$PWD" \
  --output-dir /mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project/Thesis_Runtime/m4_benchmark/b1_migration_recheck
PYTHONPATH=src ./.venv/bin/python -m history_audit.pdb_inventory \
  --workspace-root /mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project \
  --repo-root "$PWD" \
  --output-dir /mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Latest_entire_Project/Thesis_Runtime/m4_benchmark/b2_migration_recheck
```