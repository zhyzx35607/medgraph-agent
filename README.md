# MedGraph-Agent

**Explainable Clinical Phenotype Knowledge-Graph Reasoning, Information-Gain Differential Questioning, and EMR Quality-Control Multi-Agent Framework**

[![CI](https://github.com/zhyzx35607/medgraph-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/zhyzx35607/medgraph-agent/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **医疗免责声明 / Medical Disclaimer**  
> 本框架（`MedGraph-Agent`）为**医疗人工智能工程架构与可解释推理算法研究演示系统**，内置基于公开临床医学教科书与国际实践指南摘要构建的**合成表型-疾病知识图谱样例**。所有推理得分、追问建议、红旗提示与病历质控规则仅供科研教学与软件工程验证，**不构成真实临床诊断、处方或医疗决策依据**。
>
> MedGraph-Agent uses synthetic clinical knowledge and cases for research, teaching, and software validation only. Do not use its rankings, alerts, follow-up questions, or medication checks for diagnosis, prescribing, or patient care.

v2.0 覆盖眼科、神经内科、心血管、呼吸、消化、内分泌和急诊。工作台支持按专科浏览疾病–表型图谱、观察多轮追问后的后验与熵、检查药物相互作用以及查看 300 例合成评测结果。

---

## 1. 核心设计动机 (Motivation)

在传统“纯提示词（Prompt-only）大模型医疗问诊”中，系统常面临四类结构性缺陷：
1. **黑盒伪概率幻觉**：LLM 直接输出“青光眼 80%、葡萄膜炎 15%、结膜炎 5%”等缺乏数学锚点的固定递减假概率；
2. **阴性排除信息丢失**：患者明确表述“否认眼痛”“眼压 14 mmHg 正常”时，普通向量检索仍因关键词共现给出高分；
3. **盲目/重复追问**：缺乏对候选疾病后验分布不确定度的量化，反复询问无法拉开鉴别差距的冗余症状；
4. **结构化病历与用药安全盲区**：缺少对左右眼侧别矛盾、磺胺交叉过敏、疾病禁忌用药（如急性闭角型青光眼误用散瞳剂）及红旗急症漏报的确定性拦截。

**MedGraph-Agent** 通过 **“确定性表型图谱引擎为骨 + 可选 OpenAI 兼容 LLM 为翼”** 的五阶段透明推理流水线，提供**零外部 API 依赖即可离线运行、每一步评分与追问均数学可溯源**的开源框架。

---

## 2. 五阶段透明推理架构 (Five-Stage Architecture)

```mermaid
flowchart LR
    Input["临床主诉/体征 + 患者档案 + 拟定医嘱"] --> S1
    S1["Stage 1 · 临床表型标准化器<br/>阳性 Present / 阴性 Excluded / 侧别与起病修饰"] --> S2
    S2["Stage 2 · 图谱特异性与贝叶斯排序引擎<br/>IC 加权 + 核心协同 + 阴性惩罚 + 红旗预警"] --> S3
    S3["Stage 3 · 最大信息增益鉴别追问器<br/>Shannon 熵减 ΔH(D; p) 优化"] --> S4
    S4["Stage 4 · 循证指南检索与证据分级器<br/>BM25 + 实体图谱加权 + Level I-IV 分级"] --> S5
    S5["Stage 5 · 反思核验与结构化病历质控器<br/>侧别 / 交叉过敏 / 禁忌药 / 红旗漏报拦截"]
    S3 -.->|"交互选项反馈 (present/excluded/unknown)"| S1
```

### 各阶段核心算法与数学原理

#### Stage 1 · 临床表型标准化器 (`phenotype_extractor.py`)
- 使用 Aho–Corasick 自动机扫描中英同义词，结合重叠匹配处理与分句级否定作用域，将自然语言映射为 450+ 个双语 HPO 风格表型节点（如 `HP:0200026` 眼痛、`HP:0007906` 高眼压、`HP:0012795` 黄斑樱桃红斑）。
- 支持**正向特例保护**（如“突发无痛性视力丧失”识别为阳性 `HP:0025586`，同时显式排除 `HP:0200026` 眼痛）及**定量检查阈值语义化**（眼压 `>21 mmHg` 判定阳性高眼压，`8–21 mmHg` 自动记为阴性排除；视力 `<0.6` 映射视力下降；屈光度 `≤-6.0D` 映射高度近视）。

#### Stage 2 · 知识图谱特异性评分与贝叶斯排序 (`kg_reasoner.py`)
内置七专科开放合成知识图谱，包含 120+ 种疾病、450+ 双语表型及 80+ 指南摘要卡，并以 JSON Schema 和形式化引用/禁忌校验器验证。
- **信息量权重 (Information Content, IC)**：依据表型在疾病谱中的文档频率 $df(p)$ 计算平滑信息量：
  $$\mathrm{IC}(p) = -\ln\left(\frac{df(p) + 0.5}{|D| + 1.0}\right) + 0.65$$
  高频泛化症状（如视力下降）获得较低 IC，高特异性体征（如樱桃红斑、前房积脓）获得高 IC，保证特异性加分单调性。
- **可拆解对数似然比得分**：
  $$S(d) = S_{\text{prior}}(d) + \sum_{p \in P^+} \mathrm{IC}(p)\cdot w_{d,p}\cdot \gamma_{\text{core}} + B_{\text{synergy}}(d) - \sum_{p \in P^-} \mathrm{Penalty}(d, p)$$
- **校准后验分布**：引入显式“未建模假说锚点（Unmodeled Other Anchor）”进行温度缩放 Softmax，杜绝无根据的 100% 过度自信：
  $$P(d_i \mid P^+, P^-) = \frac{\exp(\tau \cdot S(d_i))}{\exp(\tau \cdot S_{\text{other}}) + \sum_{j} \exp(\tau \cdot S(d_j))}$$

#### Stage 3 · 最大信息增益鉴别追问器 (`question_planner.py`)
针对 Top-K 竞争候选疾病分布 $P(D)$，计算当前竞争香农熵 $H(D) = -\sum_i P(d_i)\log_2 P(d_i)$，对尚未确认且未标记为 `unknown` 的表型 $p$ 计算期望条件熵与**信息增益（Information Gain）**：
$$\mathrm{IG}(D; p) = H(D) - \Big[P(p=1)\,H(D \mid p=1) + P(p=0)\,H(D \mid p=0)\Big]$$
自动选出最能拉开当前 Top-K 候选差距的 1～3 个靶向追问，并支持点击选项实时回流 Stage 1 重算后验分布。

#### Stage 4 · 循证指南检索与证据分级 (`evidence_retriever.py`)
结合中英文双语分词（English tokens + Chinese unigram/bigram）**BM25** 与**表型/疾病实体图谱重合度加权**，检索内置 80+ 份国际/国内合成教学指南摘要知识卡，并按 `Level I` – `Level IV` 与 GRADE 推荐等级输出循证依据与鉴别要点。

#### Stage 5 · 反思核验与结构化病历冲突质控 (`emr_guard.py`)
生成标准化门诊病历摘要（`StructuredEMR`），并执行 6 类确定性安全拦截规则：
- `QC-LAT-001/002`：患眼侧别与手术/用药侧别矛盾拦截（如右眼发作却拟行左眼手术）
- `QC-ALG-001/002`：磺胺过敏与碳酸酐酶抑制剂（乙酰唑胺/布林佐胺）交叉过敏、青霉素过敏拦截
- `QC-DRUG-001/002/003`：疾病-药物绝对禁忌（如急性闭角型青光眼禁用阿托品散瞳、急性前葡萄膜炎禁用缩瞳剂、感染性角膜溃疡未明病原禁用激素）
- `QC-COMORB-001`：合并症禁忌（如支气管哮喘禁用噻吗洛尔等 β 受体阻滞剂滴眼液）
- `QC-DEMO-001/002`：妊娠期与低龄儿童高危用药核验
- `QC-RF-001/002`：红旗急危重症预警未体现急诊处置措施漏报拦截

---

## 3. 快速开始 (Quickstart)

### 安装
```bash
git clone https://github.com/zhyzx35607/medgraph-agent.git
cd medgraph-agent
python -m pip install -e ".[dev]"
```

### 运行 CLI 离线演示（零密钥）
```bash
# 运行经典急性闭角型青光眼急症案例
medgraph demo --case acute_glaucoma

# 运行模糊主诉信息增益追问案例
medgraph demo --case ambiguous_red_eye

# 运行病历冲突质控拦截案例（输出 JSON）
medgraph demo --case qc_conflict_demo --json
```

### 比较本地论文
导入 TXT 或 Markdown 论文，按论文列出研究人群、干预和结局，并为支持语句保留文件名、章节与原文引文。未检出的字段留空；报告发现与作者解释分开显示。示例仅用于比较文本，不提供治疗建议。

```bash
python -m medgraph_agent.evidence_table compare examples/evidence-papers --output /tmp/evidence-table.md
```

也可启动下方工作台，点击 **Evidence Table** 导入并编辑比较表，再导出 Markdown 或 CSV。

### 比较临床指南
为每个本地 TXT、Markdown 或从 PDF 提取的文本文件指定一个或多个主题，生成可编辑的推荐比较表。每行保留人群、干预、推荐措辞、证据措辞、发布日期、原文引文和章节/行号。相互冲突的推荐会在 Markdown 与 CSV 中标示。

```bash
medgraph guideline-compare \
  examples/guideline-compare/guideline-alpha.md \
  examples/guideline-compare/guideline-beta.txt \
  --topic "early mobilization" \
  --format markdown --output examples/guideline-compare/comparison-board.md
```

使用 `--filter-topic` 或 `--filter-guideline` 可缩小导出范围。Markdown 表格和 CSV 都适合在评审会议前继续编辑。

### 启动 FastAPI + 交互式 Web 推理透视工作台
```bash
medgraph serve --host 127.0.0.1 --port 8000
```
浏览器打开本机服务即可使用实时 SSE 五阶段推理透视工作台，包含交互图谱、追问熵曲线、DDI 检查和基准摘要。
- 阳性 / 阴性表型标准化标签云
- 候选疾病 IC 分数构成条形图
- 信息增益（$\Delta H$）可交互追问卡片（点击选项实时重算）
- 红旗危重症告警横幅与循证指南证据卡
- 结构化病历摘要与 Blocker 级用药冲突拦截报告

### Plain-Language Report Glossary

Open the **Report Glossary** panel to paste report text or load a UTF-8 `.txt` or `.md` file. Recognized terms are highlighted in the unchanged report text. Select a term to see a concise explanation, its source link, and retrieval date. Abbreviations without a single supported meaning are marked ambiguous or unresolved rather than expanded by guesswork.

Select terms to save a glossary, reopen it after restarting the workbench, or download an HTML document containing source-attributed definitions and quoted excerpts from the original report. The glossary explains terminology only. It does not provide patient-specific interpretation or a diagnosis. The bundled example report is wholly synthetic.

The bundled explanations are concise paraphrases of the cited MedlinePlus health-topic summaries; they do not reproduce MedlinePlus text verbatim. MedlinePlus identifies health-topic summaries as public domain, while noting that other content on its site may be copyrighted or separately licensed. See its [content-use policy](https://medlineplus.gov/about/using/usingcontent/). The example report explicitly identifies itself as wholly synthetic and represents no real person or clinical event.

### Python SDK 调用示例
```python
from medgraph_agent import ConsultationRequest, MedGraphPipeline, PatientProfile

pipeline = MedGraphPipeline()
request = ConsultationRequest(
    clinical_text="右眼突发剧烈眼痛3小时，伴虹视及恶心呕吐，眼压52mmHg，瞳孔散大固定。",
    patient_profile=PatientProfile(age=66, sex="female", allergies=["磺胺类过敏"]),
    proposed_plan=["口服乙酰唑胺片250mg", "甘露醇静脉滴注降眼压"],
)
response = pipeline.run_sync(request)
print(response.stage2_reasoning.candidates[0].name_zh)
print("质控通过:", response.stage5_emr_guard.passed)
```

---

## FHIR Bulk Export Ingestion

Ingest bounded NDJSON exports with `medgraph ingest-fhir export.ndjson --store normalized.json`. The command emits a deterministic JSON summary and retains source and field provenance. The supported resource subset, limits, normalization rules, and conflict behavior are documented in [the FHIR bulk ingestion guide](docs/fhir-bulk-ingestion.md).

## Source-Linked Treatment Timeline

The offline extractor looks for date, intervention and outcome phrases in UTF-8 clinical notes or paper excerpts. Each row quotes the original text and names the source file, line and any section heading. Try the synthetic note from the repository root.

```bash
medgraph timeline docs/sample-treatment-note.txt
medgraph timeline docs/sample-treatment-note.txt --format csv --output timeline.csv
```

The CLI prints Markdown to stdout by default. Use `--output timeline.md` to save it. Dates retain the precision given in the note (year, month or day), and `Unknown` dates appear last. The sample starts with aspirin in December 2023 and ends with undated physical therapy.

In the workbench, run `medgraph serve` and open the **治疗时间线** panel. Enter a source filename or section, paste the text, then select **提取治疗时间线** to review the quotations and download either format.

## Prepare Questions for a Clinical Visit

Create a local, editable checklist from selected UTF-8 notes. Each nonblank source line becomes a question prompt with the exact excerpt and `file:line` reference attached. Add your own uncited questions with `--suggestion`, or use `add` after creating the draft.

```bash
medgraph visit-questions create visit-notes.txt --output visit-questions.json \
  --title "Questions for my visit" \
  --suggestion "Could you explain which symptoms should prompt a call?"
medgraph visit-questions edit visit-questions.json --id Q001 --text "What does this finding mean for me?" --priority high
medgraph visit-questions add visit-questions.json --text "What should I bring to the next visit?"
medgraph visit-questions export visit-questions.json --format markdown --output visit-checklist.md
medgraph visit-questions export visit-questions.json --format html --output visit-checklist.html
```

The JSON draft can also be edited directly. Exports sort high-priority questions first and keep cited context separate from user-authored or uncited questions. The HTML export includes print styling.

### Patient-Friendly Treatment Brief

In the workbench, choose **载入捆绑示例记录** or paste a note and extract its timeline. For the bundled example, the same note is also loaded into the clinical input; run the five-stage workflow to retrieve guideline cards from that record. Select the timeline entries and relevant Stage 4 guideline cards, edit the clinician notes and discussion questions, then choose **生成患者摘要**. Open the HTML export to review inline citations and print or save as PDF, or download the concise text version. Guideline cards are contextual evidence, not patient-specific facts; review that each selected card applies to the timeline. Unverified questions and clinician-entered notes are labeled separately from cited source facts.

## Family Health History

Use **Family history** in the workbench or `medgraph family-history` to record relatives and patient-reported conditions, including approximate or unknown diagnosis ages and optional source-note links. The family-side filter and relationship-grouped view keep entries readable, and Markdown or print-friendly HTML exports make a concise visit handout. See the [family history walkthrough](docs/family-history.md) for a fictional example and CLI workflow.

## Source-Linked Visit Summary

Use **Visit summary** in the workbench to load the fictional fixture patient or upload JSON source records, select notes, lab results, and medication records, and choose a date range. Sourced facts keep their file and date citations. Add section notes separately, then export Markdown or print-friendly HTML. The [`visit-summary` walkthrough](docs/visit-summary.md) documents the record format and complete CLI flow.

```bash
medgraph visit-summary list --workspace medgraph_agent/visit_summary/fixtures/riley
medgraph visit-summary create --workspace medgraph_agent/visit_summary/fixtures/riley \
  --start-date 2024-10-10 --end-date 2024-10-13 \
  --select emergency-note-2024-10-11 \
  --select follow-up-note-2024-10-12 \
  --select eye-pressure-lab-2024-10-12 \
  --select timolol-active-2024-10-11 \
  --output visit-summary.json
medgraph visit-summary edit visit-summary.json \
  --section reason_for_visit --text "Review persistent blurred vision."
medgraph visit-summary export visit-summary.json --format html --output visit-summary.html
python3 scripts/smoke-visit-summary.py
```

## Lab Result Trends

Import dated CSV, JSON, or JSONL results and export an interactive, printable discussion sheet. The bundled CSV is synthetic and includes source URLs, row IDs, reference ranges, and a missing result to demonstrate a chart gap.

```bash
python -m medgraph_agent.lab_trends \
  --input examples/lab_trends/sample-labs.csv \
  --export lab-trends.html \
  --analyte Ferritin \
  --question "What could explain this change?"
```

Use the analyte selector to inspect trends, then choose which ones and which questions to print. Every plotted point links to its source row. Each record accepts `date`, `analyte`, `value`, `unit`, `reference_low`, `reference_high`, `source`, and `source_row`. JSON also accepts `reference_range` as an object with `low` and `high` values. The sheet supports discussion of results and does not provide a diagnosis.

## 4. 可选 OpenAI 兼容 LLM 增强模式

在保持确定性图谱核心可解释性的前提下，可通过 `LLMConfig` 接入任意兼容 OpenAI `/chat/completions` 协议的本地或云端模型（如 vLLM、Ollama、OpenAI 等）：
- **补充表型映射**：识别口语化隐喻表达并严格校验映射 ID 属于标准词典（自动过滤模型幻觉编码）；
- **循证综述生成**：仅基于 Stage 2/4/5 结构化输出生成简明临床摘要；
- **异常自动回退**：上游模型超时或不可用时自动无缝回退至离线确定性引擎。

---

## 5. 测试与工程验证 (Verification)

仓库包含 **55 项** 覆盖各推理阶段数学性质、安全拦截规则、FastAPI REST/SSE 流式端点、`httpx.MockTransport` LLM 协议适配及 CLI 的自动化测试：

```bash
ruff check medgraph_agent tests
pytest -v
```

| 验证模块 | 覆盖要点 | 状态 |
| :--- | :--- | :--- |
| Stage 1 (`test_stage1_phenotypes.py`) | 同义词、否定作用域、正向特例、定量阈值、随访覆盖 | 11 passed |
| Stage 2 (`test_stage2_kg_reasoner.py`) | 120+ 病种覆盖、IC 单调性、阴性惩罚、红旗预警、后验校准 | 11 passed |
| Stage 3 (`test_stage3_question_planner.py`) | 香农熵公式、高 IG 追问、防重复/跳过未知项、多轮收敛 | 8 passed |
| Stage 4 (`test_stage4_evidence.py`) | 双语 BM25 分词、实体加权、GRADE 分级与排序单调性 | 7 passed |
| Stage 5 (`test_stage5_emr_guard.py`) | 侧别矛盾、磺胺交叉过敏、禁忌用药、哮喘/妊娠/红旗漏报 | 10 passed |
| API / LLM / CLI (`test_api_llm_and_cli.py`) | FastAPI REST & SSE 流、MockTransport 校验、错误回退、CLI | 8 passed |

---

## 6. 开源协议 (License)

本项目采用 [MIT License](LICENSE) 开源。


## API 与离线评测

API schema、SSE 事件、数据目录端点和基准 CLI 说明见 [开发 API 文档](docs/developer-api.md)。离线 300 例评测报告见 [benchmark-300.md](docs/benchmark-300.md)。
