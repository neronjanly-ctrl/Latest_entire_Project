# 03: A3 — 疾病证据确定性引擎（S2 D1/D2/D3 + 两阶段人工终审漏斗）

**What to build:** 实现 S2 RA 疾病证据确定性分级引擎，基于结构化证据记录完成独立研究簇去重（PMID/DOI/队列簇）、D1/D2/D3 判定、文献查询生成与批次边界控制，并落地 CheckPoint-0.1 冻结的**两阶段人工终审漏斗**（先产出 `provisional D1/D2` 供 S3A 低成本收窄，再对待选池执行 100% 人工终审导入，并按固定种子 `20261211` 对排除层抽样复核），严格禁止 AI 自签人工终审。

**Blocked by:** 02 (A2 — 身份标准化与 Scope Schema)

**Status:** ready-for-agent

---

## 对应规范章节

- `RA_KDP_硕士论文总体项目说明书_v1.1.md`：§3.1–3.2（`E(t)` 与 D1/D2/D3 规则）、§4.2（两阶段人工终审漏斗与种子 `20261211` 排除抽检）
- `specs/01_RA_Target_Selection_Implementation_v1.1.md`：§4、§6.1–6.4（9 类证据码、文献边界、最小证据结构、两阶段漏斗与输出）、§10.1–10.2（`curation_decisions.jsonl`、`disease_evidence.jsonl`、`disease_decisions.jsonl`）、§12.1、§14.2（T03, T04, T05）、§14.3（排除层抽样规则）
- `GLOSSARY.md`：`Target`、`Evidence-Supported Set (E(t))`

## 修改文件

- **新建代码**：
  - `src/ra_target_selection/disease_evidence.py`（证据结构校验、独立研究簇去重、D1/D2/D3 确定性分级、文献查询构造与稳定排序、两阶段人工终审导出/导入、种子 `20261211` 排除层分层抽样器）
  - `src/ra_target_selection/curation.py`（`curation_decisions.jsonl` 通用签名校验与哈希绑定模块，禁止 AI profile 冒充人工签署，后续供 A5/A6 共用）
- **新建测试**：`tests/test_disease_evidence.py`（覆盖 T03, T04, T05 及两阶段漏斗、自签拦截、撤稿/反证边界）

## 输入输出契约

### 1. 输入
- S1 `candidates.tsv`（仅 `PASS` 的规范人源 **Target**）
- 结构化 `disease_evidence.jsonl`（必含 §6.3 全部最小字段：`evidence_id, target_id, disease_id, source_record_ids[], pmid, doi, study_cluster_id, publication_date, evidence_code, species, model_or_patient_material, target_identity_supported, ra_context_supported, intervention_or_variant, observed_outcome, direction, gene_mapping_method, causal_claim_scope, document_level, evidence_locator, evidence_excerpt, limitations[], contradictory_evidence_ids[], extractor_profile, extractor_prompt_hash, review_status, reviewer_id, reviewed_at, review_reason`）
- 可选 `curation_decisions.jsonl`（人工签署裁决，绑定 `target_id` / `evidence_id` 与 `evidence_hash`）
- 可选 S3A 收窄后的 `shortlist_target_ids`（用于两阶段漏斗第二阶段生成 100% 人工终审任务队列）

### 2. 确定性分级与两阶段漏斗规则
- **研究簇去重键**：按配置 `literature_dedup_key_priority: [pmid, doi, study_cluster_id]` 归并；多库引用同 PMID/DOI → 1 簇；多篇论文共享同一队列/试验 `study_cluster_id` → 1 簇（显式记录 `linked_cohort=true`，不可计为 2 个独立簇）；撤稿记录不计入支持簇。
- **D1 规则**：≥1 条经核验的支持性记录属于 `{CLINICAL_TARGET, HUMAN_GENETIC_FUNCTIONAL, RA_HUMAN_PERTURBATION}`，满足 `target_identity_supported=true`、`ra_context_supported=true`、有阳性/可归因结果（`CLINICAL_TARGET` 仅注册或阴性结果不满足；`HUMAN_GENETIC_FUNCTIONAL` 最近邻映射不满足；仅摘要且关键条件未确认者转 `PENDING_REVIEW` 不自动放行）。
- **D2 规则**：不满足 D1 时，≥2 个独立原始研究簇支持同一 RA 机制联系，其中 ≥1 簇属于 `RA_MODEL_PERTURBATION`（或满足靶点特异性功能/干预要求的 RA 机制实验），另一独立簇可为 `RA_MECHANISM` 或 `RA_MODEL_PERTURBATION`。
- **D3 / 待审 / 阻断**：完整检索范围内仅存在 `{EXPRESSION_ONLY, LOCUS_NEAREST_ONLY, PATHWAY_ONLY, TEXT_OR_PREDICTION_ONLY}` 或零支持记录 → `D3` + `FAIL / RA_EVIDENCE_INSUFFICIENT`；检索未完成（如前 30 篇未见足够证据但仍有未审命中）→ `PENDING_REVIEW / SEARCH_SCOPE_INCOMPLETE`（绝不判 D3）；缺少全文或身份未确认 → `PENDING_REVIEW / EVIDENCE_REVIEW_PENDING`。
- **两阶段人工终审漏斗（CheckPoint-0.1）**：
  - 阶段 1：`evaluate_provisional_disease_evidence(...)` 产出 `provisional D1/D2`（`provisional_pass=true`，`final_review_status="PENDING_HUMAN_FINAL_REVIEW"`），允许进入 S3A 低成本收窄，**禁止直接作为正式 `Released` 依据**。
  - 阶段 2：`export_human_review_queues(...)` 对 S3A 收窄后的待选池输出 **100% 人工终审任务包**，同时从未入选/排除层按失败阶段以固定随机种子 `20261211`（每层最多 10 条、不足取全部）生成抽检队列；`apply_human_final_reviews(...)` 导入人工签署的 `curation_decisions.jsonl`（校验哈希一致与非 AI 签署者）产出终审版 `disease_decisions.jsonl`。
- **文献查询生成**：严格执行 `("rheumatoid arthritis" OR 允许亚型同义词) AND (approved_symbol OR 已核实蛋白全名 OR 明确别名)`，拦截裸 `"RA"` 或极短多义符号；命中结果按 `(publication_date DESC, pmid ASC)` 稳定排序，默认批次 30 篇并记录 `evidence_sufficient_stop`。

### 3. 输出
- `disease_evidence.jsonl`（规范化与簇归并后的证据账本）
- `disease_decisions.jsonl`（每 `target_id` 一行：`disease_grade`, `provisional_pass`, `final_review_status`, `independent_study_count`, `matched_rules[]`, `supporting_evidence_ids[]`, `contradictory_notes[]`, `stage_status`, `primary_reason_code`, `evidence_hash`）
- `review_queues/s2_shortlist_100pct_review.jsonl` 与 `review_queues/s2_exclusion_audit_seed20261211.jsonl`

## 测试用例

- **T03**：GWAS 最近邻基因仅具 `LOCUS_NEAREST_ONLY` → 可在 S1 候选池中，S2 不可自动获得 D1，完整范围下判 `D3` / `FAIL` / `RA_EVIDENCE_INSUFFICIENT`。
- **T04**：Open Targets 与 DisGeNET 两个数据库引用同一 `pmid` 的 `RA_MODEL_PERTURBATION` / `RA_MECHANISM` → 独立研究簇数 = 1，不能凑够 D2。
- **T05**：两篇不同 `pmid` 论文复用同一临床/队列 `study_cluster_id` → 记录相关性且独立研究簇数 = 1，不可无条件算两份独立支持。
- **D1/D2 细粒度边界**：
  - `CLINICAL_TARGET` 仅阴性试验结果不满足 D1；阳性靶点明确试验满足 D1；存在反证论文时保留反证记录但只要疾病关联成立不机械删除靶点。
  - 仅摘要且关键条件未确认 → `PENDING_REVIEW / EVIDENCE_REVIEW_PENDING`，不自动升级 D1。
  - 前 30 篇未获足够证据但 `total_hits > 30` 且未续审 → `PENDING_REVIEW / SEARCH_SCOPE_INCOMPLETE`，绝不误标 D3。
  - 文献查询构造器拒绝裸 `"RA"` 与极短多义符号；排序严格 `(publication_date DESC, pmid ASC)`。
  - **两阶段漏斗与防自签**：provisional D1/D2 不得在无人工终审签署下标记为 `FINAL_APPROVED`；`reviewer_id` 为 Codex/Antigravity/LLM 标识或 `evidence_hash` 不匹配时 `curation.py` 强制拒绝（退出码 `2`）；种子 `20261211` 排除层抽样两次运行输出逐行一致。

## 验收标准

- [ ] 9 类证据码、PMID/DOI/队列簇去重与 D1/D2/D3 判定全部由确定性规则驱动，与 `configs/selection_config.yaml` 参数一致。
- [ ] 两阶段人工终审漏斗（provisional 产出 → 待选池 100% 导出 → 种子 `20261211` 排除抽检 → 人工签署导入与哈希防篡改校验）端到端闭环可测。
- [ ] 单元测试 **T03、T04、T05** 及全部边界测试在独立 `.venv` 下全部通过。
- [ ] 通过双轴 `/code-review`（Standards + Spec）。

## 失败处理

- `disease_evidence.jsonl` 缺少必填字段或 `evidence_code` 非法 → 退出码 `2`。
- 人工裁决文件 `evidence_hash` 过期（底层证据变更）或检测到非人类/AI 伪造签署 → 拒绝导入并抛出 `CurationSignatureError`（退出码 `2`）。
- 文献检索未覆盖全部命中且未达足够证据 → 保留中间结果并标 `PENDING_REVIEW / SEARCH_SCOPE_INCOMPLETE`（退出码 `4`）。

## 是否需人工科研审核

- **需要（正式执行 S2 终审阶段）**：S3A 低成本收窄后的拟入库待选池必须由课题负责人 100% 逐条核验原始证据出处并签署 `curation_decisions.jsonl`，同时抽检种子 `20261211` 排除层样本；AI 仅生成 provisional 分级与待审任务包，严禁代签。
