# RA-KDP 靶点筛选详细项目说明书 v1.0

编制日期：2026年12月11日  
协议标识：`RA-TS-1.0`  
执行对象：本地Codex、Antigravity，以及课题数据复核人员  
上位规范：[RA-KDP硕士论文总体项目说明书](../RA_KDP_硕士论文总体项目说明书_v1.0.md)  
任务范围：总体方案中的W1靶点科学规范，以及W3靶点筛选与核心资源生产。多模型M4对照实验和小分子应用研究另行实施。

本项目交付一条可重复执行、可解释每个靶点入选原因的筛选流程：**RA疾病全景候选集合 → RA证据支持的蛋白集合 → RA专用化学基因组学核心集合。** 最终只维护一个正式核心库，最多200个靶点；前两步是流程状态，不建设独立资源产品。

本文给出的模块、命令、配置与输出文件是后续开发要求，不表示它们已经实现。现有代码的可复用接口另有明确标注。所有新增阈值均为本项目工程规则；除明确引用外，不宣称为外部数据库或Pittsburgh CKB的通用标准。

## 1 实现目标与固定决策

### 1.1 完成后应能回答的问题

1. 这个蛋白从哪里发现，是否确实对应一个人源蛋白？
2. 哪些独立原始研究支持它与RA有关，证据属于哪一类？
3. 哪个实验结构、目标链和小分子口袋能够用于当前对接流程？
4. 经清洗和指纹生成后，有多少个唯一活性分子可以作为参考？
5. 它覆盖哪个RA病理功能轴，相对于已入选蛋白增加了什么？
6. 它是否实际通过结构对接与相似性查询检查？
7. 未入选时，是科学条件不足、容量限制、技术故障，还是尚待判断？

### 1.2 v1.0决策表

| 项目 | 固定规则 |
| --- | --- |
| 正式目标物种 | Homo sapiens，NCBI Taxonomy 9606 |
| 正式靶点计数 | 规范UniProt主条目；不同结构、链、别名和数据库命中不增加靶点数 |
| 疾病证据 | D1直接支持或满足独立来源条件的D2机制支持 |
| 结构要求 | 实验结构、确认小分子Holo、可靠口袋、目标身份与必要组分正确 |
| X-ray分辨率 | ≤3.0 Å优先自动审核；超出或缺失时进入例外复核，不直接按数值判定不可用 |
| Cryo-EM | 核查局部口袋及配体质量，必须有审核记录；不套用X-ray自动放行线 |
| 正式构象 | 每靶点1至3个有信息增量且生产成功的受体—口袋模型 |
| 活性主口径 | Ki、Kd或IC50，关系`=`，0 < 数值 ≤10000 nM；人源直接单蛋白Binding测定 |
| 化学覆盖 | 每靶点至少15个合格、标准化去重且FP2可用的唯一分子 |
| 敏感性分析 | 保持其他规则不变，比较10、15、20分子门槛 |
| 资源规模 | ≤200，无最低数量要求；候选1000至1800仅为工作量估计 |
| 原64靶点 | 作为历史种子、回归与流程检查输入，按相同规则重新审核，无自动入库资格 |
| 未入选项 | 不进入产品库、不保留完整生产载荷；保留必要决策证据与原因流水账 |

默认不接收仅靠Apo空腔、预测结构、肽段探针或辅因子冒充药理配体的结构。默认不把复合物整体活性分配给单个亚基，不因某蛋白属于知名炎症通路就自动认定与RA有直接关系。

### 1.3 “筛选合格”和“正式可用”分开

`Prequalified(t) = IdentityPass AND DiseasePass AND StructureCandidatePass AND LigandPass`。

`Released(t) = Prequalified AND PanelSelected AND StructureProductionPass AND DockingSmokePass AND SimilaritySmokePass AND FinalReviewPass`。

前一个状态用于生成待生产名单；只有后一个状态进入`core_targets.tsv`。下载到PDB、M4返回ACCEPT、生成了指纹文件，都不能单独等同于正式可用。

## 2 既有项目衔接与新增代码位置

### 2.1 必须先阅读和登记的资产

| 资产 | 作用 | 本次处理 |
| --- | --- | --- |
| [64靶点输入](../../ExpA_v2/inputs/targets_64.txt) | 固定历史种子；格式为`标签: UniProt` | 只读，登记SHA-256和64条输入核对结果 |
| [第二轮完整报告](../../ExpA_v2/reports/ExpA_v2_第二轮自动化与对照实验完整报告.md) | 了解结构候选、Holo递补和失败原因 | 只读，不改写历史结论 |
| [M1解析器](../../CKB_process_v2/M1/parser.py) | 支持标签与UniProt输入 | 复用输入契约 |
| [M3结构候选](../../CKB_process_v2/M3/selector.py) | 元数据获取、SIFTS覆盖、候选排序及CCD预筛 | 复用适配层和特征提取，新增规则在外围实现 |
| [M4 Holo选择器](../../CKB_process_v2/M4/holo_selector.py) | 检查ACCEPT、CONFIRMED、文件和决策证据 | 复用检查函数；补上本文的口袋质量和构象增量检查 |
| [M7工作流封装](../../CKB_process_v2/M7/wf_runner.py) | 调用既有ChEMBL与指纹工作流 | 必须核查实际化学过滤，不直接信任历史计数 |
| [v2配置](../../CKB_process_v2/configs/default.toml) | Top-10、最多3个Holo等既有参数 | 登记原值；新增配置与旧实验配置分开 |
| [v2流水线](../../CKB_process_v2/pipeline.py) | M1至M8生产入口 | 通过适配器调用，输出到独立运行目录 |

当前M1不能把裸UniProt列表直接视为有效输入。新导出文件应采用`HGNC_SYMBOL: UNIPROT_ACCESSION`格式；若符号冲突，用含UniProt的唯一标签，显示名称另存，不改动标准身份。

当前M3的Top-10、M4达到3个ACCEPT即停止，只能作为已有机制复用。本文要求“最多3个非重复且能生产的模型”，因此新增编排不能在前三个ACCEPT高度重复或后续M5失败时直接结束。

### 2.2 新项目建议布局

```text
CKB_MAS/
  Thesis_Project/
    specs/01_RA_Target_Selection_Implementation_v1.0.md
    target_selection/
      pyproject.toml
      src/ra_target_selection/
        cli.py
        sources/                 # 数据源适配
        identity.py
        disease_evidence.py
        chemistry.py
        structure_candidates.py
        structure_quality.py
        pathways.py
        redundancy.py
        panel_selection.py
        production_adapter.py
        audit.py
        release.py
      configs/
      schemas/
      tests/
  Thesis_Runtime/target_selection/<run_id>/
    inputs/
    source_snapshots/
    normalized/
    decisions/
    structures/
    production/
    reports/
    release/
```

运行目录外置。旧`CKB_DataProcess`、`CKB_process_v2`、`ExpA`、`ExpA_v2`及原20案例不被覆盖。新增代码优先调用既有功能；确需修改时在新版本中实现并记录差异，不直接修补历史实验源码。

## 3 数据来源和来源冻结

### 3.1 必需来源与可选补充

| 来源 | 默认角色 | 获取内容与最低字段 | 获取方式及完整性检查 |
| --- | --- | --- | --- |
| Open Targets | 必需，疾病候选 | disease ID、target Ensembl ID、关联类型、分数、底层来源/证据定位、直接或传播关联 | 指定版本下载数据优先；单病种GraphQL分页可用，逐页核对总数 |
| GWAS Catalog | 必需，遗传候选 | study/association ID、RA trait、rsID、P值、报告/映射基因、PMID、祖源及研究信息 | 指定快照或REST v2；逐页跟随next，保留映射方法 |
| Europe PMC或PubMed | 必需，原始证据 | PMID/DOI、题名、摘要或可获取原文、年份、研究对象、证据片段位置 | 保存查询和返回ID；正文无法获得时显式标记 |
| HGNC与UniProt | 必需，身份 | HGNC ID、approved/previous/alias symbol、Gene/Ensembl、UniProt、物种、序列及条目状态 | 冻结HGNC完整集；UniProt条目或批量ID映射 |
| RCSB PDB、PDBe SIFTS、CCD | 必需，结构 | 实验方法、分辨率、实体/链/组装体、残基映射、非聚合物、连接和结构验证信息 | PDB元数据、mmCIF与映射快照；用目标实体核实物种 |
| ChEMBL | 必需，活性 | target/component、assay、activity、molecule、document、parent映射 | 单一release本地查询优先；API须冻结完整响应与访问批次 |
| Reactome | 必需，病理轴映射 | 人类UniProt—pathway映射、稳定ID、版本、父子层级与证据类型 | 版本化下载文件，优先直接注释；不启用任意PPI扩展 |
| GO、InterPro | 辅助 | GO功能证据、蛋白家族/结构域位置 | 用于功能说明、结构域与家族审查，不单独证明RA疾病相关 |
| DisGeNET、DrugBank、TTD、OMIM | 可选，补充发现 | 原始记录ID、目标身份、RA关系类型、文献、版本 | 使用实际可访问、允许使用的导出/API；缺失不能伪称已整合 |
| 公开RA GWAS/MR原始论文 | 可选，补充证据 | 基因映射、统计分析、工具变量/共定位或功能验证、原始研究ID | 独立文献证据记录；重复数据库收录不增加来源数 |
| BindingDB | 默认关闭的化学补充 | 可定位的人源单蛋白活性及结构、终点、测定和原文 | 只有预先启用并能满足同等过滤时使用；跨源去重 |
| 原64靶点 | 必需，历史种子 | label、UniProt、原始行及哈希 | 与其他来源取并集，后续同规则审核 |

缺少必需来源时允许继续开发、处理其他已获得来源和生成候选报告，但该run为`SOURCE_INCOMPLETE`，不能标记“全来源正式筛选完成”。可选来源是否启用必须在正式检索前写入配置；已经启用且拉取失败时同样记录不完整，不能静默跳过。

### 3.2 已核对的官方入口

截至编制日，Open Targets官方GraphQL入口为`https://api.platform.opentargets.org/graphql`，官方建议系统性批量分析优先使用下载数据。实现时保存所用Schema，不直接复制旧版接口字段。[Open Targets API说明](https://platform-docs.opentargets.org/data-access/graphql-api)

GWAS Catalog当前官方文档要求REST v2，v1已于2026年8月退役；提供trait后代范围与分页控制。实现时按当前API参考生成请求，不沿用旧`findBy...`示例。[GWAS REST API说明](https://www.ebi.ac.uk/gwas/docs/programmatic-access/rest-api/)

HGNC完整集包含规范与历史符号，适合做本地稳定映射；使用下载页当前提供的文件入口并冻结哈希，避免依赖失效的旧下载路径。[HGNC下载](https://www.genenames.org/download/)

RCSB提供结构元数据API，SIFTS提供PDB与UniProt的残基级映射。二者分别解决条目发现和目标链/残基身份核实。[RCSB API概览](https://www1.rcsb.org/docs/programmatic-access/web-apis-overview)、[SIFTS说明](https://www.ebi.ac.uk/pdbe/docs/sifts/)

Reactome提供UniProt到不同层级通路的映射；使用指定release文件，不能把会变化的`current`目录名当作版本号。[Reactome数据下载](https://reactome.org/download-data)

本说明书不把数据源HTTP请求视为已经实测成功。实现的`preflight`必须用最小请求核验可访问性、字段、分页和版本，再开始正式采集。

### 3.3 统一来源清单

`source_manifest.json`中每个来源至少记录：

```text
source_id, required, enabled, access_mode, base_url_or_local_path,
release_id, retrieved_at_utc, query_text_or_request_body, query_hash,
schema_hash, requested_scope, page_count, reported_total,
received_rows, unique_source_records, raw_or_normalized_snapshot_hash,
status, failure_code, resume_cursor
```

允许`reported_total=null`表示服务未提供总数；此时以游标耗尽、重复页检测及末页证据证明完成。必须区分`SUCCESS_ZERO_RESULTS`、`SUCCESS_COMPLETE`、`FAILED`、`PARTIAL`和`DISABLED`。HTTP 429/5xx、解析错误或缺失页不能转成零记录。

冻结期间若来源release变化，停止混合写入该来源，改用单一快照重采或拆为新run。通过在线API获得的无正式release数据，使用访问时间、响应快照与哈希作为版本，不写“latest”。

## 4 三步流程总览与阶段状态

```mermaid
flowchart TD
    I[来源配置与历史64输入] --> S1[第一步 候选发现与身份标准化]
    S1 --> S2[第二步 RA原始证据审核]
    S2 --> C[第三步A 活性参考与实验结构联合筛选]
    C --> R[第三步B 通路覆盖与非冗余选择]
    R --> P[第三步C 制备验证与正式放行]
    P --> O[唯一正式核心库]
    S1 --> A[轻量审计与待办记录]
    S2 --> A
    C --> A
    R --> A
    P --> A
```

| 步骤 | 输入 | 主要输出 | 通过条件 |
| --- | --- | --- | --- |
| S1 候选发现 | 来源快照、疾病范围、64种子 | 标准化候选及身份映射表 | 至少一个来源记录，确定的人源蛋白身份 |
| S2 疾病证据 | S1候选、原文与证据记录 | `disease_decisions.jsonl` | D1或D2，关键主张与身份均可追溯 |
| S3 核心筛选 | S2通过集合、结构/活性/通路数据 | 待生产清单、正式核心与排除审计 | 联合门槛、代表性选择、生产检查、最终复核全部通过 |

统一状态：`PASS`、`FAIL`、`PENDING_REVIEW`、`BLOCKED_TECHNICAL`、`NOT_EVALUATED`。阶段开始和进度另用运行字段记录，不挤入科学结论。

`FAIL`表示按已冻结范围和完整数据确认不满足；`PENDING_REVIEW`表示证据含糊；`BLOCKED_TECHNICAL`表示接口/软件等故障；`NOT_EVALUATED`表示前置失败或容量原因尚未运行。后四者均不进入正式库，但必须分别计数。

## 5 第一步 候选发现与人源身份标准化

### 5.1 疾病范围冻结

默认主疾病为成人RA。Open Targets目前存在`MONDO_0008383`的RA页面；它作为初始化检索标识，正式执行仍需解析名称及同义映射并记录来源返回值。[RA疾病条目](https://platform.opentargets.org/disease/MONDO_0008383)

`disease_scope.yaml`必须包含主疾病标识、各来源映射、精确同义名称和显式允许的RA亚型。默认不自动收取所有ontology子项，不把类风湿因子测量、抗体滴度、药物应答、RA并发症或“RA或另一疾病”的混合表型视为RA易感性证据。

有关RA患者的治疗反应研究可进入临床/机制证据通道，但不得伪装成RA发病风险GWAS。需要纳入血清阳性/阴性等明确RA亚型时，在首批正式采集前补入固定白名单，并标记亚型；不能在看到结果后挑选子项扩大数量。

### 5.2 各来源发现策略

**Open Targets：** 获取主疾病精确关联和预先允许的亚型关联，完整分页，不使用网站默认前20条。关联分数只作描述和检索排序；默认收取有记录的正分关联，不设置会隐性裁掉低分候选的任意Top-N。直接关联与从ontology传播的关联分开；传播关联须回溯到具体疾病证据才能进入S2。

**GWAS Catalog：** 主发现集合默认保留RA/允许亚型且P≤5×10⁻⁸的研究关联，保留原始P值和研究定义。此值是本项目发现规则。报告基因、重叠基因、最近邻映射基因均可作为待核查候选，但分别标记`mapping_method`；不能把最近邻自动升级为因果靶点。只取风险位点不等于已获得蛋白靶点。

**原始文献：** 纳入可定位到人源蛋白的RA研究及公开GWAS/MR目标列表。抽取的基因提及仅产生候选，不直接获得D1/D2。综述用于找到原始来源。

**可选数据库：** 只取RA关系记录，保留关系类型。药物的全部已知靶点不因该药用于RA而全部自动成为RA疾病靶点。

**原64：** 全部加入S1来源并集；记录`historical_seed=true`，后续疾病、结构和活性判断照常执行。

### 5.3 身份解析顺序

1. 输入已有UniProt时，先获取条目、物种和当前主条目映射，再交叉核对HGNC/Gene ID。
2. 输入Ensembl或Gene ID时，使用冻结映射表映射到HGNC和UniProt，不用名称模糊匹配替代明确ID。
3. 输入符号时，依次使用HGNC approved symbol、previous symbol、alias symbol；仅唯一且与人源上下文一致的匹配自动接受。
4. 处理UniProt secondary accession和合并条目，保留原标识及映射轨迹。已撤销且无确定继承者的记录待复核。
5. 多义别名、一对多映射、蛋白家族名、复合物名和非编码基因分别标记，不任意选择第一个结果。
6. 默认以reviewed人源主条目作为主身份；只有unreviewed条目时须完成身份复核后才继续。短蛋白或小结构域不因长度自动排除。
7. 同一主条目的异构体、HLA等位型保留`isoform_id/allele_id`。不能把只支持特定异构体/等位型的结构与另一种活性数据直接合并。

`target_id = "UP:" + canonical_uniprot_accession`。`gene_symbol`是显示和检索字段，不作为唯一主键。

### 5.4 S1输出与计数

- `candidate_sources.jsonl`：一行一个来源记录或标准化来源—靶点关联，保留原ID与疾病范围。
- `identity_map.tsv`：原标识、映射方法、Gene/HGNC/Ensembl/UniProt、物种、状态及证据。
- `candidates.tsv`：一行一个已解析人源蛋白候选，汇总来源数组、历史种子标记。
- `identity_issues.tsv`：未解析或非目标类型的记录，不静默丢弃。

分别统计原始来源记录数、唯一输入标识数、映射成功标识数和合并后唯一人源蛋白数。多条记录可合并到一个蛋白，因此不能用原始行数减去蛋白数直接解释成“排除靶点数”。

## 6 第二步 RA疾病证据审核

### 6.1 可执行的证据分类

| 证据码 | 内容 | 对D级别的贡献 |
| --- | --- | --- |
| `CLINICAL_TARGET` | RA人群中的干预研究，药物直接作用靶点身份明确，并有可归因的RA相关阳性机制或临床结果 | 可支持D1；仅开展过试验或只有阴性结果不单独满足；保留多靶点归因限制 |
| `HUMAN_GENETIC_FUNCTIONAL` | RA人类遗传关联有明确基因/蛋白定位，并有编码变异功能、调控定位或共定位等支持 | 可支持D1；定位方式和局限必须写出，最近邻不满足 |
| `RA_HUMAN_PERTURBATION` | RA患者材料或明确RA来源细胞中的靶点特异性扰动，观测到疾病相关功能变化 | 可支持D1；仅差异表达不满足 |
| `RA_MODEL_PERTURBATION` | RA相关模型中的基因/蛋白特异性干预，有与人源蛋白的明确映射 | D2的功能证据来源；物种和模型单独记录 |
| `RA_MECHANISM` | 原始研究支持蛋白在RA特定机制中的作用，关系可定位 | D2的另一独立支持来源 |
| `EXPRESSION_ONLY` | 组织或单细胞差异表达、相关性，没有靶点特异性功能证据 | 单独只能D3 |
| `LOCUS_NEAREST_ONLY` | RA风险位点附近或算法分配的基因，没有进一步定位支持 | 单独只能D3 |
| `PATHWAY_ONLY` | 属于通用炎症/免疫通路，缺少该蛋白的RA原始支持 | 单独只能D3 |
| `TEXT_OR_PREDICTION_ONLY` | 文献共现、网络预测或LLM推断 | 单独只能D3 |

`D1`：至少一条已审核的前三类证据，目标、RA对象和具体结果均可核验。遗传共定位、MR或临床研究各有局限，D1表示直接支持等级，不宣称绝对因果。

`D2`：至少两个独立原始研究簇支持同一RA机制联系，至少一簇属于`RA_MODEL_PERTURBATION`或其他满足靶点特异性功能/干预要求的RA机制实验。两个数据库引用同一论文、同一数据队列的重复分析、同一试验的多篇随访，不自动算两个独立簇。

`D3`：完整检索范围内只有间接证据，判为`FAIL/RA_EVIDENCE_INSUFFICIENT`。原文尚未取得、身份存在歧义或检索未完成，判为待审/技术阻断，不记为D3已确认。

### 6.2 文献获取与检索边界

为每个候选生成逻辑查询：`("rheumatoid arthritis" OR 已批准RA亚型同义词) AND (approved symbol OR 已核实蛋白全名 OR 明确别名)`。按服务语法生成实际请求并保存。`RA`本身、极短多义符号不得单独用于实体匹配。

优先读取已有数据库指向的原始论文，再执行目标补充检索。正式检索取截至`as_of_date`的结果ID全表；为限制全文处理量，默认先审按发表日期降序、PMID字典序稳定排序的前30篇相关原始研究，并保证数据库锚定的原始文献也被审查。

若已获得足够合格证据，可停止进一步逐篇审核，并记录`evidence_sufficient_stop=true`，不宣称文献穷尽。若尚不足且仍有未审记录，必须继续处理下一批或标为`SEARCH_SCOPE_INCOMPLETE`；不能用“前30篇没找到”直接判定无疾病证据。

检索按发表日截断；数据库访问日另记。新发现的撤稿、勘误或关键反证记录到证据表。反证影响结论强度和干预方向；只要疾病关联本身仍成立，不因某一干预失败机械删除靶点。

### 6.3 每条证据的最小结构

```text
evidence_id, target_id, disease_id, source_record_ids[],
pmid, doi, study_cluster_id, publication_date,
evidence_code, species, model_or_patient_material,
target_identity_supported, ra_context_supported,
intervention_or_variant, observed_outcome, direction,
gene_mapping_method, causal_claim_scope,
document_level, evidence_locator, evidence_excerpt,
limitations[], contradictory_evidence_ids[],
extractor_profile, extractor_prompt_hash,
review_status, reviewer_id, reviewed_at, review_reason
```

证据片段用于定位结论，保持最短必要文本，不保存无关整篇内容。`document_level`明确为全文、摘要或数据库原始记录。只有摘要且不能确认关键条件时不自动放行。

LLM可以抽取字段、提出证据码和总结，但D1/D2由规则读取已确认字段计算。最终入选靶点的疾病证据须由具备相应判断能力的复核人员确认；Codex或Antigravity不得把自身生成的判断伪装成人工签署。

### 6.4 S2输出与放行

输出`disease_evidence.jsonl`和`disease_decisions.jsonl`。后一文件每靶点一行，包含`disease_grade`、独立研究簇数、满足的规则、支持证据ID、反证说明及阶段状态。

开发阶段允许`provisional_pass=true`继续做低成本结构/化学调查；正式待生产名单必须使用确认后的D1/D2。这样可以继续推进不依赖人工裁决的工作，同时不把自动抽取直接当成终审。

## 7 第三步A 活性参考与结构的联合筛选

### 7.1 执行顺序与联合口径

对S2通过的蛋白，先获取ChEMBL测定元数据和PDB结构元数据，两个只读分支可并行。优先完成低成本的化学覆盖检查，再对有希望达到15分子门槛的对象下载结构并运行M4。

如果化学分支已经确定失败，结构分支未运行标为`NOT_EVALUATED/EARLY_STOP_AFTER_LIGAND_FAIL`，不能编造一个“无结构”的原因。反向情况同理。敏感性分析需要的10至14分子对象仅做规定范围的附加调查，不进入15门槛正式库。

两个分支必须汇合到同一`target_id`，并检查异构体、物种、蛋白结构域和已知结合位点范围是否冲突。

### 7.2 ChEMBL连接和过滤

按以下顺序连接数据，不能只下载`activity`表就声称完成全部质量过滤：

`UniProt → target_components/component_sequences → target → assays → activities → molecules/parents → documents`。

ChEMBL的confidence score描述测定到目标的分配可信度，9对应直接单蛋白分配；assay type区分Binding和Functional等类别。这两个字段不能互相替代。[ChEMBL官方数据说明](https://chembl.gitbook.io/chembl-interface-documentation/frequently-asked-questions/chembl-data-questions)

正式计数采用以下全部条件：

| 规则 | 条件 | 未满足时 |
| --- | --- | --- |
| C01 靶点身份 | `target_type=SINGLE PROTEIN`，唯一目标组分映射当前人源UniProt | 复合物/家族/不明映射不计入 |
| C02 测定映射 | `confidence_score=9`；若接口提供关系类型，应与直接映射一致 | 低置信或冲突记录排除/复核 |
| C03 测定类别 | `assay_type=B` | F/A/T等不计入主参考 |
| C04 终点 | `standard_type`为Ki、Kd、IC50 | EC50、百分比抑制等单列，不计入主门槛 |
| C05 数值 | 关系`=`，有限正数；以白名单单位确定性换算到nM | 未知单位、非数值、删失关系不计入主门槛 |
| C06 数据有效性 | validity comment为空或明确manually validated；无确认错误/无效结论 | 冲突或异常记录复核，不默认为有效 |
| C07 活性 | 标准值≤10000 nM | 作为已测低活性/冲突判断依据，不计入活性数 |
| C08 分子身份 | 标准化母体明确、结构可解析、不是仅盐/无机混合物 | 失败记录保留原因 |
| C09 兼容性 | 满足当前M7/FP2计算工具的化学支持范围且指纹有效 | 不计入最终可用唯一分子数 |
| C10 适用范围 | 已知异构体/结构域信息与拟建目标资源无明确冲突 | 不把其他异构体或不同目标实体数据移入 |

单位转换只接受明确浓度单位，例如M、mM、µM/uM、nM、pM。保留原值原单位与转换版本，不因字符串含“M”就猜测数量级。不把Ki、Kd、IC50合并成一个平均亲和力。

### 7.3 分子标准化、重复值与冲突

1. 优先使用该ChEMBL release提供的parent层级；核对结构后去除明确对离子和溶剂。多个独立有机活性组分的混合物标记待审，不默认取最大碎片掩盖混合物。
2. 使用固定版本的结构工具执行sanitization和母体规范化，保留立体化学。以标准化母体的完整Standard InChIKey作为主要去重键，保存canonical isomeric SMILES和原molecule ID集合。
3. 同一母体的盐型和重复来源不增加计数。明确的不同立体异构体分别计数；混合物、立体身份矛盾或重要立体信息无法确认时标记`IDENTITY_AMBIGUOUS`。立体未指定不自动等同于任一确定异构体。
4. 先去除完全重复记录及重复引用，再按`target + parent + assay_id + endpoint + comparable_condition`归并。条件可比且均在阈值同一侧时，以p值空间中位数形成描述值，保留全部原值。
5. 同一分子存在合格测定跨越10000 nM活性界限，或数值与明确inactive注释冲突时，标记`ACTIVITY_CONFLICT`。即使来自不同终点，也先从门槛计数移除，再由有依据的测定范围裁决处理；不挑最小值放大活性数。
6. 裁决必须明确哪些记录不适用于当前靶点/测定范围及原因。保留相反记录，不以“保证满15”作为裁决依据。
7. 一个`target + parent`在任一合格终点下具有活性且无未决冲突，FP2生成成功后计为一个参考分子。

不得仅以第一个InChIKey区段合并所有立体异构体。指纹相同也不等同于化学结构相同，不能按FP2位串去重分子。

分别输出原activity行数、过滤后测定数、母体分子数、无未决冲突活性母体数、有效FP2活性母体数。`n_active_unique_fp_ready`是15分子门槛唯一计数字段。

### 7.4 结构与活性的交叉检查

参考分子对人源目标的直接活性不要求都在PDB中有共晶，但应记录结合范围：`SAME_SITE_SUPPORTED`、`TARGET_ONLY_SITE_UNKNOWN`、`KNOWN_DIFFERENT_SITE`或`INCOMPATIBLE_ENTITY`。

明确测定于不同异构体或不相容构建体的记录不计入该资源；已知作用于另一结构域且该结构域未被任何拟保留模型覆盖的参考，单列并从本期兼容参考计数中移除。未知位点的直接单蛋白活性可用于靶点级相似性参考，但不得声称支持某个具体口袋。

最终同时报告位点有明确支持和位点未知的参考数量。至少有一个合格Holo口袋与目标蛋白功能范围一致；不能只因为结构和活性都挂在同一基因名下就认为两者已经匹配。

### 7.5 结构发现范围

发现集合取UniProt PDB交叉引用与RCSB目标实体查询的去重并集，记录差异。只接收实验PDB条目，不把AlphaFold等计算结构混入。以目标polymer entity及SIFTS映射判断人源身份，不要求一个含多物种组分的条目“所有实体均为人源”。

PDB主键在新代码中使用不透明字符串，不新增“四位ID永远不变”的假设。若既有解析器或工具无法处理某种条目标识、mmCIF或原子规模，记录兼容阻断，不能改写成不存在该结构。

先扫描候选元数据并按固定规则排序，再决定重计算范围：

- 首轮默认Top-10元数据合格结构，沿用v2覆盖分层思想。
- 若首轮没有任何最终可生产模型，且仍有未检查候选，按同一排序扩展到Top-30；此递补条件在运行前冻结。
- 已有1个合格非重复模型时，不为凑到3个触发Top-30扩展。
- Top-30仍不满足且存在更多候选，标记`NO_QUALIFIED_STRUCTURE_IN_REVIEW_SCOPE`，声明检查范围；不能写“PDB不存在任何可用结构”。超出范围只在新协议版本中处理。

Top-10→Top-30是本详细协议规定的补充范围，不回改原64实验的Top-10结果。元数据完整性未核实、分页缺失或排序上界不能证明时，不得声称已经得到完整Top-10。

### 7.6 结构覆盖、质量与M4审核

覆盖排序可复用v2默认值：HIGH为覆盖比例≥0.5或映射残基≥200；MEDIUM为≥0.2或≥80；LOW为映射残基≥20或比例≥0.15；其余进入短片段核查。它们用于候选优先级，不等同于口袋质量。完整功能结构域可位于低全长覆盖结构中；短蛋白的完整结构不得被固定氨基酸数误删。

先按功能结构域适用性、覆盖层级、CCD配体预筛置信、分辨率（缺失置末）、PDB ID稳定排序。非同实验方法的分辨率数字仅用于候选顺序，不解释为绝对质量优劣；最终质量由下表决定。

| 检查 | 机器检查 | 需要复核的情况 |
| --- | --- | --- |
| 目标链 | SIFTS残基映射、canonical/isoform、融合区定位 | 映射缺失、混合构建体、歧义人源来源 |
| 必需组装体 | assembly与链关系、功能伙伴、晶体重复拷贝 | 必需伙伴不明、界面口袋或对称拷贝不可自动判定 |
| 药理配体 | CCD、原文、共价连接、所在链与位点 | 仅大小/有机性提示、底物/辅因子/添加剂混淆 |
| 口袋 | 配体重原子5 Å内接触残基、已知关键残基及缺失原子 | 活性位点残基缺失、影响口袋的缺口/替代构象/修饰 |
| 突变 | 结构差异与口袋残基交集，位点注释 | 催化突变或构建体变化可能改变对接意义 |
| 共价性 | 结构连接与原文 | 需要专用共价对接而当前协议不支持 |
| 结构质量 | 实验方法、分辨率、可获取的配体/局部验证指标 | X-ray>3 Å或缺失；所有Cryo-EM局部质量；明显验证异常 |
| 文件兼容 | 坐标非空、元素/原子类型、链/残基映射、文件哈希 | 转换丢链、丢辅因子、超工具容量 |

5 Å接触范围是本项目检查参数，不是生物学结合判定。只分析已观测残基无法证明未观测片段不影响口袋；必须结合结构序列缺口和已知关键位点。接触残基在映射序列前后2个位置内出现未解析缺口时触发复核，不能用完整全链覆盖替代口袋核查。

配体实例用`entity_id + label_asym_id/auth_asym_id映射 + residue_number + insertion_code + altloc + CCD_ID`定位。不能只写CCD代码或链字母，在多个相同配体实例中随意提取。替代构象选择规则固定为占有率优先、并列时稳定排序，并保留选择记录；占有率/原子完整性异常需复核。

正式结构质量分为：`Q1`机器规则全通过且无待决项，`Q2`有触发项但经有证据的人工复核接受，`QX`未通过或待审。Q2记录具体触发因素、依据和签署者；它可以合格，但排序在Q1之后。任何例外都不能绕过目标身份、必需口袋完整性和实际工具兼容性。

M4首先必须通过既有严格Holo检查：`COMPLETED`、`effective_decision_status=ACCEPT`、`ligand_status=CONFIRMED`、无未决人工复核、无确定性异常降级、受体与配体非空且哈希一致、决策/证据包和必要Validator报告齐全。随后再执行本文新增质量检查。模型的ACCEPT不能自动覆盖确定性失败。

### 7.7 构象非重复与生产递补

S3A先完成M2/M4和结构质量检查，得到候选模型计划，尚不声称M5/M6生产成功；至少一个Q1或Q2的确认Holo候选即可满足`StructureCandidatePass`。如果此时Top-10中没有合格候选，就执行第7.5节的Top-30扩展。以下最终模型保留规则在S3C生产时执行。

第一模型取固定候选队列中首个通过质量和生产检查的结构。后续结构只有存在以下至少一项经核查的信息增量才保留：不同功能结合位点、不同可解释构象状态、不同共晶配体骨架，或目标口袋局部构象差异。

默认量化参数：对映射一致的口袋残基集合比较，Jaccard≥0.8、至少10个共同口袋残基且各侧覆盖≥80%、口袋对齐Cα RMSD≤1.0 Å、配体Bemis–Murcko骨架相同且位点/状态相同，标记为模型重复候选。关键侧链构象、口袋突变或接触网络存在已知差异时，不能仅凭Cα接近自动删除，转入增量复核。确认为重复后，优先保留质量等级高、关键原子完整、分辨率优先、PDB ID较小者。不同方法分辨率不可比时跳过该项，使用稳定ID决胜。阈值是工程去重规则，不是“构象完全相同”的物理声明。

不同骨架、位点或状态可构成保留理由；仅不同结晶拷贝、编号、相同结构中的多个相同配体不构成增量。无足够对应残基，不能计算可靠RMSD时标为`DIVERSITY_UNRESOLVED`并复核，不能默认重复或默认不同。

扫描直到获得最多3个有增量且实际生产成功的模型，或冻结候选队列耗尽。M5/M6失败的候选不占成功模型名额，按固定顺序递补并保留失败记录。若最终仅1个模型成功，它仍可支持入库；无模型成功才使靶点结构分支失败/阻断。

## 8 第三步B 通路代表性与靶点非冗余

### 8.1 七个病理功能轴

| 轴ID | 功能范围 | 映射时的限制 |
| --- | --- | --- |
| A01 | JAK-STAT | 明确节点或已核实上下游，不把所有激酶算入 |
| A02 | TNF/NF-κB | 记录TNF信号、受体或NF-κB调控的具体关系 |
| A03 | BTK/SYK及相关免疫受体信号 | 需要BCR/Fc等具体分支支持，不泛化为全部免疫信号 |
| A04 | IL-6/IL-17相关信号 | 保留IL-6、IL-17分支标签；与A01可重叠 |
| A05 | 花生四烯酸代谢与COX | 直接代谢/调控关系，不以“抗炎”描述替代 |
| A06 | 瓜氨酸化与自身抗体相关过程 | 原始机制和明确反应支持，不能把所有自身免疫基因纳入 |
| A07 | 骨重塑与滑膜侵袭 | 骨吸收/形成、基质破坏和滑膜侵袭分别记录 |

至少映射一个轴是本项目核心资源的功能范围要求。已证实RA相关但暂不能映射者，先复核本项目轴定义是否能覆盖其已知机制；没有证据时不强行归类，记录`OUTSIDE_FROZEN_FUNCTIONAL_SCOPE`。不得事后新建含糊的“其他”轴来改善覆盖率。

### 8.2 通路白名单的生成与冻结

`pathway_scope.yaml`为每个轴记录允许的Reactome稳定ID及版本、名称、是否包含后代、允许的具体后代ID、辅助GO条目和经文献核实的手工映射。稳定ID应从冻结版本按名称检索并验证，禁止凭记忆编造。

允许使用`UniProt2Reactome_All_Levels`作为候选映射，但必须以具体通路/反应核实：只命中“Immune System”“Signal Transduction”等宽泛祖先不算覆盖。Reactome推断或跨物种推断证据标记出来；不因数据库映射自动产生RA证据。

对A06等不能直接对应单一通路的复合功能轴，可使用原始文献支持的手工映射，要求`target_id + axis_id + relation + PMID/DOI + excerpt_locator + reviewer`。Codex可生成候选映射，未审候选不能参与正式覆盖计数。

每条映射的`relation`为`DIRECT_PARTICIPANT`、`SUPPORTED_UPSTREAM`或`SUPPORTED_DOWNSTREAM`。仅PPI邻居、富集分析显著或模型推断的关联不计为已证实覆盖。

### 8.3 两级非冗余处理

**一级身份去重自动执行。** 相同规范UniProt主条目的多个来源、别名、PDB或同义身份合并；异构体和等位型属性不丢失。结构模型去重按第7.7节执行。

**二级不同蛋白的冗余审查不以同源性一刀切。** 默认同家族，或在可比功能结构域上序列一致性≥90%且双向比对覆盖≥80%，产生`HOMOLOGY_REVIEW_CANDIDATE`，不直接删除。结构域范围来自冻结UniProt/InterPro注释；匹配多个结构域时逐对登记，不能把不对应的结构域相互比较。序列一致性定义为相同残基对数/非gap对齐残基对数，双向覆盖分别为参与对齐的该侧残基数/该侧结构域长度；使用冻结的比对工具、评分矩阵及gap参数。无法确定可比结构域时仅保留家族标记，不伪造数值。

对候选蛋白对计算/登记：疾病证据的目标特异性、轴及关系集合、结构域/口袋差异、活性分子和骨架分布、选择性/脱靶辨别需求。参考分子重叠采用Jaccard：`|L_A ∩ L_B| / |L_A ∪ L_B|`，不能因为小集合被大集合包含就宣称两者化学空间完全重复。

只有以下条件全部满足且签署复核记录，才允许删除不同蛋白：

1. 疾病功能与轴映射被保留代表覆盖，无需保留的目标特异性机制。
2. 无经证实的独立位点、功能状态、关键口袋差异或实验用途。
3. 合格参考分子Jaccard≥0.8，且不存在需要保留的独有参考骨架/选择性信息。
4. 没有预先登记的选择性、脱靶或临床差异研究需要。
5. 复核者给出明确`representative_target_id`与逐项证据，且代表自身符合联合门槛。

任何一项未知默认保留并标记不确定性，不把“没有查到差异”当作“证明没有差异”。JAK家族、SYK/ZAP70、COX家族等均适用相同规则，不列自动删除白名单。

不得使用A≈B、B≈C就自动认定A≈C的传递聚类删除C。每个拟删除对象必须与实际保留代表逐对满足条件，形成可检查的替代边。若代表生产失败，重新启用被其覆盖的候选并执行同一选择规则。

### 8.4 不超过200个靶点的确定性选择

在完成疾病、化学、结构候选及功能轴检查后构建`E_pre`。先应用已经签署的冗余裁决，得到`E_nr`。其大小≤200时全部进入待生产名单，不设额外最低分。

若大于200，采用两段确定性选择，不使用难以解释的加权总分：

**覆盖段：** 对尚未覆盖的轴，优先处理合格候选最少的轴；数量相同时按A01至A07。对该轴候选按下列排序键择优，选入后更新所有轴覆盖，直到所有可覆盖轴至少有一个代表。

**补充段：** 对剩余候选使用相同排序键填充，优先新功能位点/状态、尚未代表的家族或经确认的选择性任务，达到200或集合耗尽即止。不能为了排名而声称未经核实的功能增量。

固定排序键为：

```text
1 disease_grade: D1优先于D2
2 structure_grade: 至少一Q1优先于仅Q2
3 verified_increment: 有明确功能/选择性增量优先
4 distinct_supported_axes: 多者优先（仅已审核的具体映射）
5 active_scaffold_count: 多者优先
6 n_active_unique_fp_ready: 多者优先
7 target_id: 字典序升序
```

配体数量较多仅在前述条件相当时作为决胜项，不可绕过弱疾病证据或差结构质量。科研使用目的及其保护标记必须在看最终排名前登记。

每次选入写入`panel_selection_trace.jsonl`：候选集合哈希、当前覆盖、排序键、选中对象及原因。未入选但合格者记`CAPACITY_LIMIT`，不是疾病或结构不合格。

### 8.5 覆盖率与敏感性分析

报告以下指标，而非只画一个“全覆盖”图：

- `core_axis_coverage = 正式核心覆盖轴数 / 7`。
- `selection_axis_coverage = 正式核心覆盖轴数 / E_pre可覆盖轴数`；分母为0时为NA，不写100%。
- 每轴候选、疾病通过、联合门槛通过、待生产及正式核心数量。
- 每轴直接参与、上游支持、下游支持数量；一个靶点可多轴归属，但全库总数按主键去重。
- 家族分布、同源候选对、实际冗余删除数及逐项理由。

10/15/20阈值实验必须使用同一化学快照、疾病规则和结构检查范围，分别重新执行代表性选择，避免200上限下“20门槛结果必然是15门槛结果子集”的错误假设。联合门槛集合应满足单调嵌套；最终受容量和代表性排序影响的panel不必嵌套。

正式生产以15门槛为主。10至14分子对象若未完成结构调查，不得报告完整双门槛敏感性结果；必须完成所需候选范围的结构调查，或把该项标为`STRUCTURE_NOT_EVALUATED`并明确这是化学门槛敏感性结果，不伪称完整核心比较。

## 9 第三步C 载荷生产与正式发布

### 9.1 生产输入

输出`selected_targets.txt`供既有M1读取，同时输出`selected_structure_plan.json`，明确候选PDB、目标链/实体、选中口袋、模型增量和决策哈希。单独的靶点TXT不足以约束结构计划；生产适配器必须消费两者。

M3/M4不得在生产时重新联网选出另一批结构而不更新计划。可以复用冻结缓存；缓存键至少包含target、PDB输入哈希、规则、证据包、Prompt/Schema/Validator版本和生产参数。旧结果仅在相关契约和哈希一致时复用。

M7只能消费本项目清洗后允许的化合物集合，或在既有M7结果后执行可验证的过滤和全局索引重建。若旧工作流会重新下载未过滤分子、无法对齐parent ID或不暴露筛选规则，应增加适配层，不能仅检查已有`IsReadyForHunting`标志。

### 9.2 每模型和每靶点运行检查

| 对象 | 检查内容 | 通过标准 |
| --- | --- | --- |
| 受体文件 | 正确链、必需组分、坐标、元素与哈希 | 无未解释的丢链/丢辅因子，格式可解析 |
| 口袋 | 指向选定配体实例和位点；关键原子不缺失 | 参考配体重原子位于对接盒内；默认盒边界留2 Å余量，异常需修正或复核 |
| 对接冒烟 | 用该结构自身参考配体调用冻结引擎 | 退出成功，至少一个有限打分的有效姿势；超时/空输出不通过 |
| 参考指纹 | 允许母体集合、位长、索引映射、解析有效性 | 逐条可读，实际可查询母体数≥15 |
| 相似性冒烟 | 使用一个库内参考分子验证索引，再用一个非同母体输入验证一般查询 | 自查询回溯身份正确、相似度为实现容差内的1；一般查询无异常且能追溯参考 |
| 全局索引 | 核心名单与Proteins、模型目录、FP库双向一致 | 无孤儿模型、残留未入选靶点或重复主键 |

自查询仅验证软件索引，不作为科学预测准确性证据。对接冒烟只验证可执行性，不规定RMSD≤2 Å才准入；重对接性能另行统计，不能边看RMSD边改核心门槛。若姿势或文件暴露结构错误，则按结构质量缺陷处理并记录修正版本。

### 9.3 生产失败与重新选择

每靶点先按冻结队列递补模型；至少一个模型成功且其他门槛不变即可保留。全部候选生产失败时，将该靶点移出可发布集合，记录失败类型，不能自动降为Apo补位。

从剩余合格候选中执行确定性递补：锁定已经生产成功且没有新质量问题的对象，剔除本轮确认不可用者，重新启用失效冗余代表所覆盖的候选；先按第8.4节覆盖段填补尚未覆盖的轴，再用同一排序键填剩余名额。新候选的轴或冗余关系必须与锁定集合重新核对。这是保留成功对象的递补算法，不宣称重新求出了全局最优panel。固定处理顺序、候选队列与并列规则，不能人工挑一个容易跑的对象绕开正式排序。每轮变更写入`panel_revision_trace.jsonl`。

当达到≤200且所有入选项均通过，剩余项为已解释的FAIL、CAPACITY_LIMIT或正式声明的未决项时，可形成版本化发布。存在必需来源不完整、合格性未完成却被计为正式核心、或核心对象本身仍待审核时不得正式放行。未决候选可不入本期库，但必须保留其数量和原因，研究结论限于本期完成范围。

## 10 输入输出数据契约

### 10.1 必需输入

| 文件 | 作用 | 必需字段/规则 |
| --- | --- | --- |
| `selection_config.yaml` | 默认阈值与执行规则 | 第11章配置；版本必填 |
| `disease_scope.yaml` | 病种范围 | 主疾病、来源映射、允许亚型、排除表型 |
| `pathway_scope.yaml` | 七轴映射规则 | 稳定ID与版本、允许后代、证据来源 |
| `targets_64.txt` | 历史种子 | 原文件只读引用与哈希；正确解析64条 |
| `source_manifest.json`及快照 | 查询与冻结输入 | 完整性、版本、哈希、重放位置 |
| `curation_decisions.jsonl` | 人工裁决 | 对象ID、输入/证据哈希、规则、裁决、原因、签署者、时间 |
| `production_profile.json` | 工具能力 | M4生产方式、软件/容器版本、JDock及M5/M6/M7配置、支持范围 |

未完成的运行期值不能在配置中随便填默认假值。`preflight`应解析并生成`resolved_config.json`；正式`freeze`拒绝未解析的release、空的七轴映射或未知生产工具版本。

### 10.2 中间文件与正式交付

| 文件 | 粒度及主键 | 核心内容 |
| --- | --- | --- |
| `candidates.tsv` | target_id | 身份、来源、历史种子 |
| `disease_evidence.jsonl` | evidence_id | 原始主张、出处、独立研究簇、复核 |
| `disease_decisions.jsonl` | target_id | D级别、规则命中、PASS/FAIL等 |
| `activity_records.jsonl` | source + activity_id | 原值、测定、标准化与过滤原因 |
| `reference_compounds.tsv` | target_id + parent_key | 终点摘要、来源、冲突、位点范围、FP哈希 |
| `structure_candidates.jsonl` | target_id + pdb_id + input_hash | 排名、范围、链、配体、口袋质量和处理状态 |
| `axis_membership.tsv` | target_id + axis_id + relation + evidence_id | 已审核通路关系 |
| `redundancy_decisions.jsonl` | target_id + representative_id | 同源/口袋/化学比较、逐项裁决 |
| `candidate_audit.tsv` | target_id | S1/S2/S3状态、首要与其他原因、判定范围 |
| `core_targets.tsv` | target_id | 正式资源一览，字段见下 |
| `structure_manifest.tsv` | model_id | PDB、assembly、链映射、配体实例、口袋、文件与哈希 |
| `release_manifest.json` | release_id | 来源/代码/规则版本、产物哈希和验收状态 |
| `target_cards/<target_id>.md` | 每正式靶点一份 | 可用于论文和答辩的入选证据卡 |
| `reports/selection_report.md` | 每run一份 | 漏斗、覆盖、敏感性、异常、实际计算范围 |

`core_targets.tsv`必含：`target_id, gene_id, hgnc_id, gene_symbol, uniprot_id, taxon_id, disease_grade, evidence_ids, independent_study_count, axis_ids, best_structure_grade, accepted_model_count, n_activity_records, n_active_unique, n_active_unique_fp_ready, active_scaffold_count, n_site_supported, n_site_unknown, redundancy_disposition, inclusion_reason, docking_smoke_status, similarity_smoke_status, final_review_id, release_id`。

TSV采用UTF-8、固定列顺序、LF换行；单元格多值使用JSON数组字符串，缺失值用空值并在Schema中定义，不混用`0`、`NA`和空字符串表达同一种含义。JSONL每行一个完整对象，时间统一存UTC、展示用Asia/Shanghai。所有文件键稳定排序以支持哈希比对。

### 10.3 最终纳入证据卡

每张卡按照以下顺序自动生成：

1. 规范身份与历史64成员标记。
2. D1/D2及支持该等级的独立原始证据。
3. 具体病理轴和直接/上下游角色。
4. 1至3个正式模型的PDB、结构质量、链、配体、口袋与增量理由。
5. 原始活性、唯一母体、无冲突且FP可用参考数量及骨架多样性。
6. 结构域/位点兼容性，明确哪些参考只有靶点级支持。
7. 同家族对象比较、保留理由或被替代关系。
8. 生产与双分支检查结果、限制和可追溯文件。

卡片的“入选原因”必须由结构化数据生成，不允许只输出“与RA密切相关、具有成药潜力”等空泛结论。

## 11 默认配置与执行接口

### 11.1 配置模板

以下YAML作为实现模板；`null`项由preflight根据真实来源自动解析并冻结，不能带入正式发布。

```yaml
protocol_version: RA-TS-1.0
as_of_date: '2026-12-11'
species_taxon_id: 9606
max_core_targets: 200
min_core_targets: 0

disease:
  primary_id: MONDO_0008383
  include_all_descendants: false
  allowed_subtype_ids: []
  accepted_grades: [D1, D2]
  min_independent_studies_d2: 2
  literature_review_batch_size: 30
  gwas_candidate_p_max: 5.0e-8

chemistry:
  source: ChEMBL
  source_release: null
  target_type: SINGLE PROTEIN
  assay_type: B
  confidence_score: 9
  endpoints: [Ki, Kd, IC50]
  relation: '='
  active_max_nM: 10000
  min_active_unique_fp_ready: 15
  sensitivity_min_counts: [10, 15, 20]
  unresolved_activity_conflict: exclude_from_count
  parent_identity_key: standard_inchikey_full
  fingerprint: FP2
  bindingdb_enabled: false

structure:
  experimental_only: true
  require_confirmed_small_molecule_holo: true
  allow_apo_backfill: false
  initial_review_top_k: 10
  zero_ready_model_extension_top_k: 30
  min_released_models: 1
  max_released_models: 3
  xray_preferred_resolution_A: 3.0
  cryoem_requires_local_quality_review: true
  pocket_contact_distance_A: 5.0
  gap_review_sequence_flank: 2
  docking_box_margin_A: 2.0
  duplicate_pocket_jaccard_min: 0.8
  duplicate_pocket_common_residues_min: 10
  duplicate_pocket_bidirectional_coverage_min: 0.8
  duplicate_pocket_ca_rmsd_max_A: 1.0

redundancy:
  same_identity_action: merge
  homology_flag_identity_min: 0.9
  homology_flag_bidirectional_coverage_min: 0.8
  ligand_jaccard_for_removal_min: 0.8
  cross_protein_removal_requires_review: true
  unknown_increment_action: retain

runtime:
  source_retries: 3
  respect_retry_after: true
  per_host_concurrency: 2
  independent_result_cache: false
  require_source_complete_for_release: true
  resolved_tool_versions: null
  resolved_source_versions: null
```

上面不设置跨数据库统一关联分数，也不把归一化后的多种证据加成一个未经验证的“成药性总分”。HTTP限速按具体服务当前要求收紧；重试仅处理可重试技术故障，不对科学拒绝自动重复问模型直到得到ACCEPT。

### 11.2 应实现的命令

以下是拟定CLI契约，开发完成后才可执行。所有命令显式接收配置和独立run目录。

```text
python -m ra_target_selection preflight --config CONFIG --run-dir RUN
python -m ra_target_selection discover --config CONFIG --run-dir RUN
python -m ra_target_selection normalize --config CONFIG --run-dir RUN
python -m ra_target_selection evidence --config CONFIG --run-dir RUN
python -m ra_target_selection qualify --config CONFIG --run-dir RUN
python -m ra_target_selection select --config CONFIG --run-dir RUN
python -m ra_target_selection prepare --config CONFIG --run-dir RUN
python -m ra_target_selection validate --config CONFIG --run-dir RUN
python -m ra_target_selection freeze --config CONFIG --run-dir RUN
python -m ra_target_selection replay --run-dir RUN --offline --out-dir REPLAY
```

`evidence`可生成待审任务并导入签署裁决；`qualify`实施化学/结构与轴映射；`prepare`只处理选定候选且使用冻结生产计划；`validate`生成机器可读失败列表；`freeze`只能封装验证通过产物，不能自行修补数据。

各命令支持`--resume`，根据输入和规则哈希判断复用；`--refresh-sources`必须创建新run，不覆写已冻结快照。标准退出码：0阶段完成，2配置/数据契约错误，3技术阻断，4需要复核或未完成范围，5发布验收失败。某阶段存在局部待审但其他任务已完成时，仍写完整状态报告。

### 11.3 Codex与Antigravity的共同执行方式

两种智能体均读取相同说明书、配置和任务包。疾病证据抽取或M4若由本地智能体完成，导出`task.json`并导入`response.json`，记录实际产品环境和模型标识；国内API可使用另一适配器。统一的是任务与校验契约，不伪造调用来源。

抽取响应包含可核验的证据摘要与引用，不要求输出内部思维链。最终纳入判定由确定性规则读取已确认数据执行。正式运行不因更换智能体而更换阈值、补充未记录证据或改写历史结果。

## 12 排除原因与流程计数

### 12.1 原因码

| 类别 | 主要原因码 | 解释 |
| --- | --- | --- |
| 身份 | `NON_HUMAN`, `NON_PROTEIN_ENTITY`, `UNRESOLVED_ID`, `AMBIGUOUS_MAPPING` | 不能映射为本项目确定人源蛋白 |
| 疾病 | `OUT_OF_RA_SCOPE`, `RA_EVIDENCE_INSUFFICIENT`, `EVIDENCE_REVIEW_PENDING`, `SEARCH_SCOPE_INCOMPLETE` | 疾病范围、证据不足或尚未判定 |
| 化学 | `NO_DIRECT_TARGET_MAPPING`, `LIGAND_COUNT_BELOW_THRESHOLD`, `ACTIVITY_CONFLICT`, `FP_GENERATION_FAILED`, `ENTITY_SITE_INCOMPATIBLE` | 单蛋白活性或可用参考不达标 |
| 结构 | `NO_EXPERIMENTAL_STRUCTURE`, `NO_CONFIRMED_HOLO`, `NO_RELIABLE_POCKET`, `STRUCTURE_QUALITY_UNRESOLVED`, `NO_QUALIFIED_STRUCTURE_IN_REVIEW_SCOPE` | 缺少/未确认合格结构，明确范围 |
| 功能 | `OUTSIDE_FROZEN_FUNCTIONAL_SCOPE`, `PATHWAY_MAPPING_PENDING` | 未映射到已冻结功能轴 |
| 选择 | `REDUNDANT_NO_INCREMENT`, `CAPACITY_LIMIT` | 有记录的冗余删除或超过资源上限 |
| 生产 | `M5_FAILED`, `M6_FAILED`, `DOCKING_SMOKE_FAILED`, `SIMILARITY_SMOKE_FAILED`, `INDEX_MISMATCH` | 实际计算或载荷不合格 |
| 技术 | `SOURCE_UNAVAILABLE`, `PAGINATION_INCOMPLETE`, `SCHEMA_CHANGED`, `CHECKPOINT_MISMATCH` | 未完成技术条件，不冒充科学失败 |
| 提前停止 | `EARLY_STOP_AFTER_LIGAND_FAIL`, `EARLY_STOP_AFTER_STRUCTURE_FAIL` | 另一个分支没有评估，不作否定结论 |

一条靶点最终记录包含一个首要处置码和多个附加原因。首要原因按身份→疾病→化学→结构→功能→冗余/容量→生产的顺序选择已确认阻断项；同级按固定码排序。技术阻断与待审使用各自状态，不被低优先级科学推断覆盖。

### 12.2 漏斗平衡

第一步身份合并后，以唯一`target_id`建立靶点漏斗。每阶段输入必须满足：

`N_in = N_pass + N_fail + N_pending_review + N_blocked_technical + N_not_evaluated`。

上述状态互斥，输入与输出均使用同一阶段的靶点集合。原始记录去重损失在单独的来源/身份表中计数，不混入靶点漏斗。每个FAIL仅按首要原因进入一次排除柱状图，附加原因可多标签统计但必须注明不能求和。

报告候选数、证据通过数、化学通过数、结构通过数、联合通过数、冗余裁决后数、待生产数和正式发布数。两个并行分支尚未全部评估时，联合数量只统计已完成的交集，未知项单列。

## 13 复现、缓存和数据保留

### 13.1 两种复现能力

**决策重放**为全部候选的必需能力：使用冻结标准化特征、最少必要证据、人工裁决及规则，离线重建各阶段状态、最终成员、排序、原因与报告数字。哈希只能验证内容，不能替代内容本身。

**从原始结构重新制备**为正式核心及正式实验样本的必需能力：保留原mmCIF/PDB、必要结构验证资料、参考分子、生产配置和软件版本。未入选且未承担正式实验用途的大文件可在验收后清理，但应明确其不再具备脱机重算全部几何特征的能力；其筛选决策仍可从保留特征与审计证据重放。

### 13.2 缓存与恢复

来源缓存键包括source/release、请求规范化内容和Schema；科学处理缓存键包括原始输入、工具版本、规则和相关证据/裁决哈希。网络失败不写成成功空缓存，模型超时不写成科学拒绝，人工裁决变化只使依赖它的结果失效。

统计输出固定排序；把运行时间等非决定性元数据与用于成员/数值比较的数据分开。重复离线重放应获得相同核心成员、模型计划、活性计数、排除原因和统计值。LLM响应冻结后重放不重新调用模型；独立再生成不承诺逐字节一致。

### 13.3 保留策略

正式产品仅包含核心资源。流程归档保留最小候选身份、证据与特征快照、规则、决定、原因、来源位置和哈希。不创建另一个可浏览的Layer 2数据库，不长期保留未入选者完整生产载荷。

清理只针对本run拥有且已明确分类的临时文件。`source_snapshots`中承担复现、正式M4样本或其他实验职责的文件不能一并删除；先生成清理清单，校验所有路径在本run允许目录内，再执行。历史实验与其他run均不触碰。

## 14 验收标准与测试用例

### 14.1 阶段验收

| 阶段 | 必须满足的验收条件 |
| --- | --- |
| E0 来源与环境 | 必需来源有真实版本、最小请求成功和分页/Schema检查；本地工具能力与路径可验证 |
| E1 候选发现 | 原64输入正确解析；多个来源完整采集；身份歧义显式记录；规范主键无重复 |
| E2 疾病证据 | D1/D2均能列出命中规则与原始证据；独立研究簇不重复计算；最终核心证据全量复核 |
| E3 联合门槛 | 每正式目标≥15个合格FP参考；至少一个合格结构；物种/异构体/位点范围一致 |
| E4 代表性 | 七轴映射冻结；无宽泛祖先/PPI假覆盖；冗余删除有代表和证据；200上限可稳定重放 |
| E5 生产 | 所有正式模型和目标通过规定的文件、索引及运行检查；失败递补有记录 |
| E6 发布 | 只含正式核心；成员、索引、数量、哈希相互一致；待审对象无误放行 |
| E7 复现 | 禁网离线重放所得核心成员、规则判断、计数与主报告一致；原64与历史目录哈希未改变 |

不把“最终必须超过某个靶点数”“全部七轴必须都有可用靶点”设为验收门槛。所有候选都不满足时，筛选程序仍可完成并报告零核心，但不能宣称建成了可用的RA-KDP资源。资源可用性结论以实际非空且通过验收的发布版本为依据。

### 14.2 必须覆盖的自动化测试

下面的靶点和计数场景为合成测试条件，不是实际实验结果。

| 编号 | 输入场景 | 预期结果 |
| --- | --- | --- |
| T01 | approved symbol、旧符号、UniProt旧ID映射同一蛋白 | 仅一个target_id，来源和映射轨迹完整 |
| T02 | 同别名对应两个人源基因 | 待复核，不取第一条 |
| T03 | GWAS最近邻基因只有风险位点关联 | 可进入候选，不能自动D1 |
| T04 | 两个数据库引用同一论文 | 独立研究簇数为1，不能凑D2 |
| T05 | 两篇论文重复使用同一队列 | 记录相关性；不能无条件算两份独立支持 |
| T06 | 16条活性记录只有12个母体 | 计12，15门槛失败 |
| T07 | 15个母体中1个有未决活性冲突 | 主计数14，不通过 |
| T08 | 活性为10 µM、10000 nM、10000 pM | 前两者阈值边界一致；最后换算为10 nM |
| T09 | `<10 nM`或EC50或Functional测定 | 不进入主活性门槛；保留单列原因 |
| T10 | 复合物活性关联3个亚基 | 不复制成3个单蛋白活性集合 |
| T11 | 15个活性母体中1个FP生成失败 | 实际可用14，不通过 |
| T12 | PDB包含药理配体和HEM/金属/添加剂 | 正确区分角色、保留必需组分，不用HEM凑Holo |
| T13 | M4 ACCEPT但Ligand为空、哈希不匹配或有NEEDS_REVIEW | 严格放行失败 |
| T14 | X-ray>3 Å或Cryo-EM全局分辨率很好 | 进入规定质量复核，不凭单个数字自动放行 |
| T15 | 高度同源蛋白存在独立选择性用途 | 同源标记保留，不自动删除 |
| T16 | A与B近似，B与C近似，但A与C不满足 | 不通过传递关系删除C |
| T17 | 只命中Immune System祖先通路 | 不计任一具体轴覆盖 |
| T18 | 同一蛋白映射3个轴 | 轴计数可3，全库靶点总数仍为1 |
| T19 | 首批3个ACCEPT模型中2个重复、1个M5失败 | 继续冻结队列，成功模型≤3，失败不占额 |
| T20 | Top-10无成功模型但尚有候选 | 按协议检查至Top-30；不能立即宣称全球无结构 |
| T21 | 超过200且某轴只有一个合格候选 | 覆盖段保留该轴代表，随后按固定排序补足 |
| T22 | 冗余代表最终生产失败 | 重新启用其被替代候选并重跑选择 |
| T23 | 某轴无合格节点 | 报告缺口，不降低门槛 |
| T24 | 请求503、429、分页中断或Schema变化 | 技术阻断/重试，不缓存为无数据 |
| T25 | 未入选或仅结构就绪对象残留在全局索引 | 验收失败，清洁重建索引 |
| T26 | 输入不变禁网重放 | 成员、计数、状态与选择轨迹一致 |
| T27 | 10/15/20门槛且存在200上限 | 联合合格集合嵌套；最终panel独立选择并解释变化 |
| T28 | 全部候选均不满足条件 | 程序报告完整失败原因；不创建虚假可用核心 |

除单元测试外，以真实历史64输入做分阶段回归。先选覆盖普通激酶、同源家族、多链/辅因子、Apo/肽段、无化学参考等类型的5至10个案例做端到端试点，再扩大。历史人工PDB列表不能偷偷作为新候选选择答案输入。

### 14.3 科学审核与排除样本检查

最终核心全部审核疾病证据、结构身份、活性计数和入选理由。对未入选项按身份、疾病、化学、结构/功能、冗余五类各抽样最多10个、不足取全部，固定种子`20261211`；另全查所有跨蛋白冗余删除和结构质量例外。

抽样用于发现错误，不证明全体未入选项完全正确。发现系统性映射、单位或身份错误时修正规则、重算受影响全批次并升版本；不得只修抽中样本。报告各层样本数、错误类型和修正前后影响，不将便利样本准确率泛化成整个候选池的Recall。

## 15 开发顺序与交付清单

| 里程碑 | 实现内容 | 必交付 |
| --- | --- | --- |
| M0 接口和历史审计 | 读取第2章资产；验证来源；确定运行目录与依赖 | `implementation_audit.md`、来源/工具能力清单 |
| M1 数据契约和离线规则 | Schema、配置、身份、证据分级、化学计数及合成测试 | 可运行离线测试与示例输入输出 |
| M2 三步采集与判定 | 接通来源、候选、疾病证据、化学与结构调查 | 来源快照、候选审计、可恢复阶段输出 |
| M3 代表性与生产适配 | 七轴、冗余裁决、稳定选择、M1至M8计划执行 | 试点目标入选卡、生产包与验收 |
| M4 扩展筛选 | 完整候选处理、未决项归因、10/15/20比较 | 核心清单、漏斗、覆盖及敏感性报告 |
| M5 复现与发布 | 离线重放、最终人工复核、索引一致性、版本冻结 | `release_manifest.json`、正式核心包、最终实施报告 |

正式交付必须包括：源代码与锁定依赖、配置/Schema、测试结果、数据来源清单、完整轻量审计、核心/结构/参考分子清单、逐靶点入选卡、生产与重放命令、验收报告。说明书本身、几张展示图或一份未验证的靶点名单不能替代这些实现交付。

论文可直接使用的图表限定为：三步漏斗图、病理轴覆盖矩阵、靶点/结构/化学覆盖统计、家族冗余处置表、10/15/20敏感性比较、最终核心靶点表及若干代表性入选卡。图表全部由逐例数据生成。

## 16 可直接交给本地智能体的执行指令

> 请按照`RA-TS-1.0`实现RA-KDP靶点筛选子项目。先读取本说明书第2章所列现有文件，在新的`Thesis_Project/target_selection`中新增编排、数据适配和规则代码，所有运行数据写到独立`Thesis_Runtime/target_selection/<run_id>`，不修改两轮历史实验。
>
> 按“候选发现与身份标准化 → RA证据审核 → 结构/活性联合筛选、代表性选择和生产放行”三步执行。最终只发布≤200个双分支可计算靶点，不要求达到任何最低数量。原64是固定历史种子，必须接受同样审核。
>
> 先实现配置、Schema、来源preflight和离线测试，再接通数据源。区分科学失败、待复核、接口失败与未评估；所有分页和版本必须可核对。活性门槛按实际FP2可用的唯一母体计数，不按activity行数。
>
> 同一蛋白自动去重；不同同源蛋白只在满足本文全部条件且有裁决记录时删减。七轴映射使用冻结的具体通路/机制证据，不能靠宽泛祖先或PPI邻居凑覆盖。结构选择遵守Holo、口袋、组分和实际生产条件，失败按冻结队列递补。
>
> 把需要科学复核的内容集中输出到待审任务清单，同时继续不依赖它的开发和低成本调查。你可以抽取和整理证据，但不能代签人工终审。每阶段交付可重放输入输出与状态报告；全部核心对象通过验收后才生成正式release。最后提供完整执行命令、版本、数据规模、未决范围和论文图表索引。

