# MedGraph-Agent 临床记录与文献证据工作台

MedGraph-Agent 是一个离线优先、可追溯的临床记录整理与知识图谱演示工具，包含本地工作台、命令行工具和文献证据整理流程。工作台帮助用户在就诊前整理问题、个人用药、症状及检查结果，并生成可打印的就诊资料；文献流程可导入 PubMed NBIB 文件、筛选本地书目并导出 BibTeX 或 RIS；证据图谱 CLI 可把带来源的关系记录导出为 HTML、JSON、Markdown、Mermaid 或 GraphML。仓库中的患者、病历与指南示例均为虚构或教学材料。本项目仅用于科研、教学和软件验证，不构成诊断、处方或医疗建议。

## 功能亮点

- **家庭血压日记**支持在患者详情的个人记录中录入、修改和删除收缩压、舒张压、脉搏与备注，明确显示实际测量时间及 `mmHg`、`次/分`。按日期查看每日测量次数和均值，点击图点可核对当天原始读数；选定范围后可打印或导出 CSV。缺测日期保留空白，图线颜色用于区分测量项目。
- **症状日记**：在患者详情中按日期记录症状、发生时间、持续分钟数、用户自述影响程度（0–10）和补充说明；同一天可记录多个症状和多次发作。可以新增、编辑或删除记录，按症状及日期范围查看趋势和原始记录，并选择日期范围打印或导出 CSV。趋势分数是用户自述，不是临床测量，也不会自动写入已核对的医疗结论或生成诊断、用药建议。
- **用药时间线**：在患者详情中选择患者和日期范围，按时间查看原始记录中的药名、剂量、频次、开始或停止记录；原文引用和来源链接可直接打开。原始记录没有停止日期时显示“未记录”，系统不会推断停药时间。
- **每日服药计划**：在患者详情新增、编辑、停用或恢复计划，记录药品名称、每天的一个或多个服用时间及计划起止日期；可按患者和日期查看当天清单，为各个时间点保存完成状态，并打印当天或最近七天的清单。“未记录”只表示没有填写状态，不代表漏服。
- **从个人用药整理服药时间表**：在“个人用药清单”选择当前用药，点击“加入每日时间表”，系统带入药名和剂量并保留原记录中的频次、备注；用户按医嘱填写每天的具体时间和计划日期，可编辑已保存计划，并按日期和时间打印最近七天的清单。系统不会从频次推算服药时间，也不会修改个人用药记录或处方。
- **个人用药清单**：在患者详情按患者整理当前和历史用药，记录药品名称、本人填写的用法、开始日期、停用日期和备注，可新增、编辑或停用记录。当前记录与历史记录分开展示；就诊打印页包含用户填写的用法、日期、备注、状态和生成日期，不生成医疗建议。
- **个人就诊时间线**：在患者详情新增、编辑或删除自己的就诊记录，填写日期、医疗机构、科室、主要问题和个人备注，并按日期回看。记录可关联已有的个人用药信息或就诊问题清单，也可打印只包含用户录入内容的就诊历史摘要。
- **个人健康指标趋势**：在工作台“个人指标趋势”中记录患者的指标名称、日期、数值、单位和备注，可编辑记录，按指标和日期范围筛选并查看趋势图与明细；打印页保留记录日期和单位，便于就诊时查看。
- **健康时间线**：在患者详情按记录日期回看已有的检查、症状和就诊资料，条目显示记录类型、来源与摘要；可按日期范围和记录类型筛选，直接打开来源记录核对，也可将所选内容带入个人记录就诊摘要。时间线只整理已有信息，不补写记录或推断诊断。
- **工作台就诊记录**：在工作台“就诊时间线”中按患者保存就诊、检查和治疗记录，支持新增、编辑、删除、按日期和类型筛选以及查看详情。记录保存在本机 SQLite 数据库中，重新打开工作台后仍可查看。
- **就诊记录汇总时间线**：按日期汇总已保存的提问单、检验、用药和症状日记记录，可按日期范围及来源类型筛选并打印所选内容。来源链接可打开对应原始记录。
- **就诊准备清单**：在患者详情的“就诊提问单”中按患者和就诊日期整理想咨询医生的问题，可关联已有化验、用药、家庭血压或健康指标记录，并分别标记每项是否已携带、是否已与医生沟通。打印或下载时按主题分组，保留组内顺序和两种状态。
- **就诊资料包**：从患者详情进入“准备就诊资料”，选择近期就诊记录的日期范围、要携带的个人用药和待问问题，预览后可逐条移除不需要的内容。资料包按近期记录、当前用药和问题清单分区，标注生成日期；就诊记录可直接打开对应原始详情，适合打印或另存为 PDF。
- **个人记录就诊摘要**：在患者详情选择日期范围和要带去就诊的个人就诊、检查、治疗、检验、用药及症状记录，生成按日期整理的摘要。症状日记标明“本人自述”；其他内容保留各自的日期、来源和原文，便于核对。可编辑单独标示的本人补充、预览 / 打印 HTML 或下载 Markdown。摘要只整理所选记录，不把本人自述改写为诊断，也不修改用药内容。
- **化验指标趋势**：在患者详情中手动录入检验结果，或先预览 CSV 再确认导入；可按需明确合并同义项目名称。搜索项目、筛选日期后查看历次结果，数值趋势按单位分开展示，定性结果与缺失值保留在记录表中。每次记录保留自己的单位、原报告参考范围和来源，可编辑记录、打开来源报告，并打印或导出当前项目的中文明细。
- **核对与导出**：按药名筛选，为并列记录保存人工核对备注。备注单独保存，不会修改病历原文；可导出包含来源链接的中文用药清单，并重新打开确认备注仍在。
- **可解释推理**：从表型抽取到知识图谱评分、信息增益追问、证据检索和 EMR 质控，每一步都保留来源与结构化结果。
- **循证摘要导出**支持按年份和研究类型筛选内置离线指南检索结果，并整理为带 `evidence_id`、`guideline_id`、来源、年份、研究类型、证据级别和 `grade` 的 Markdown 摘要；未命中或缺少来源时会明确标记状态，不补写引用或结论。
- **循证 RIS 导出**：可按年份和研究类型筛选内置证据卡，并将人工选定的证据 ID 导出为 RIS，保留卡片中提供的书目信息，不补造缺失字段。
- **PubMed 文献管理与书目导出**：可将多份本地 NBIB 文件连续导入同一 SQLite 清单，查看归并后的文献列表并按记录核对各导入来源；也可筛选、比较文献，并将筛选结果导出为 Markdown 参考文献列表、BibTeX 或 RIS，或按文献 ID 选定记录导出为 RIS 并导入 Zotero。导出仅包含本地已保存的书目信息，缺失字段不会补造。
- **研究初筛工作表**：将本地 PubMed 筛选结果导出为中文 CSV，按文献逐行核对题名、摘要和检索来源，手动填写“是否纳入”和“排除理由”。
- **引用完整度报告**：检查本地 PubMed 文献的作者、年份、期刊和 DOI 信息是否齐全，并可将全库报告导出为 CSV，便于后续整理。报告只读取已保存的书目信息，不会联网补全或修改文献。
- **PubMed 重复文献审计**：按 DOI 优先、规范化标题兜底，检查本地清单中的重复记录；终端显示匹配依据和文献标识，也可导出 CSV。审计只读取清单，不会修改或删除记录。
- **引文列表 CLI**：按概念查询本地 JSONL 关系记录，默认以终端格式显示，也可输出 Markdown；只呈现查询结果中已有的来源和出处字段，不联网检索、补加或推断引用。
- **医学证据图谱**支持查询内置医学实体或导入带来源的 JSONL 关系记录，从指定实体展开一层或两层关系，导出离线 HTML 交互图谱、JSON、Markdown 资料、Mermaid 源码和 GraphML 网络文件；还可对照同一关系的不同来源，或以单个实体为起点按最大跳数查询有向关系路径，并为每一跳保留来源与引用信息。
- **本地工作台**：FastAPI 服务提供患者详情、治疗记录、症状日记、家族史、证据表和报告术语解释等入口；无需外部模型或密钥即可运行。

## 快速开始：安装与启动

需要 Python 3.10 或更高版本。以下命令适用于 macOS/Linux，将虚拟环境放在临时目录，安装项目并启动本地工作台：

```bash
git clone https://github.com/zhyzx35607/medgraph-agent.git
cd medgraph-agent
python3 -m venv "${TMPDIR:-/tmp}/venvs/medgraph-agent"
source "${TMPDIR:-/tmp}/venvs/medgraph-agent/bin/activate"
python -m pip install -e .
medgraph serve
```

服务默认绑定 `127.0.0.1:8000`。启动后在浏览器打开 <http://127.0.0.1:8000/>，选择虚构患者（例如林岚）进入患者详情。开发和测试所需的 pytest、Ruff 可通过 `python -m pip install -e ".[dev]"` 安装。症状日记默认保存在本机 SQLite 文件 `~/.local/share/medgraph-agent/symptom-diary.sqlite3`；如需更改位置，可在启动前设置 `MEDGRAPH_SYMPTOM_DIARY_DB` 环境变量。

### 安装方式与正式命令入口

- `python -m pip install -e .` 是可编辑安装：适合修改源码后在当前仓库中启动工作台或使用 CLI，但它不等同于对 wheel 分发包的验证。
- `python -m pip install -e ".[dev]"` 在可编辑安装的基础上加入 pytest、Ruff 和 RIS 解析器，适合本地开发与测试。
- 要验证分发包安装，请在仓库根目录运行 `python3 scripts/smoke_installed_screening_export.py`。脚本会在临时目录构建 wheel、创建全新虚拟环境并从仓库目录之外调用安装后的 CLI；这与通过 `PYTHONPATH` 指向源码不同。

项目安装后的正式 CLI 入口是 `medgraph`。验证安装或重试文献流程时，应使用当前虚拟环境中的 `medgraph`，必要时直接使用其绝对路径（例如 `"$VENV/bin/medgraph"`）；不要用 `PYTHONPATH` 指向仓库源码，也不要用源码模块命令代替已安装入口。文献导入和研究初筛导出的最小正式流程如下，完整筛选、人工复核及 BibTeX/RIS 规则见[导出研究初筛 CSV 工作表](#导出研究初筛-csv-工作表)：

```bash
TMPDIR="${TMPDIR:-/tmp}"
medgraph pubmed --store "$TMPDIR/review.sqlite3" import-nbib "$HOME/Downloads/pubmed-results.nbib"
medgraph pubmed --store "$TMPDIR/review.sqlite3" list \
  --query "randomized" --year-from 2020 --year-to 2024 \
  --export-screening-csv "$TMPDIR/screening.csv"
```

### 一键体验文献初筛

以下完整示例适用于 Python 3.10 及以上版本的 macOS/Linux。在已克隆的仓库根目录复制运行；命令会在 `$TMPDIR` 创建全新虚拟环境，安装项目，以合成 NBIB 文献经由已安装的 `medgraph` 命令导出 CSV。无需患者资料、凭据、网络检索或自己的文献；生成的工作目录会保留，便于打开工作表：

```bash
set -eu
export TMPDIR="${TMPDIR:-/tmp}"
WORK_DIR="$(mktemp -d "$TMPDIR/medgraph-screening.XXXXXX")"
python3 -m venv "$WORK_DIR/venv"
"$WORK_DIR/venv/bin/python" -m pip install --no-cache-dir .
cat > "$WORK_DIR/sample.nbib" <<'NBIB'
PMID- 98000302
TI  - 合成文献：本地初筛示例
AU  - 示例, 作者
DP  - 2024
JT  - 合成研究期刊
AB  - 合成摘要第一行，介绍研究主题。
      合成摘要第二行，保留多行文本。
NBIB
"$WORK_DIR/venv/bin/medgraph" pubmed --store "$WORK_DIR/library.sqlite3" \
  import-nbib "$WORK_DIR/sample.nbib"
"$WORK_DIR/venv/bin/medgraph" pubmed --store "$WORK_DIR/library.sqlite3" list \
  --query "合成文献" --export-screening-csv "$WORK_DIR/screening.csv"
printf '筛选工作表：%s\n' "$WORK_DIR/screening.csv"
```

安装成功后，也可以在仓库根目录运行隔离安装冒烟脚本；脚本先在临时目录构建 wheel，再在全新虚拟环境中安装该分发包，并从仓库目录之外调用正式 CLI 验证 CSV 导出：

```bash
python3 scripts/smoke_installed_screening_export.py
```

这项检查与历史 PR #100（提交 `d118ca8`）不同：PR #100 只调整了文档并让旧的 `smoke_literature_screening_export.py` 通过 `PYTHONPATH` 指向仓库源码；旧脚本仍依赖仓库环境中已有的 `medgraph`，没有验证分发包安装或仓库外调用。当前脚本在临时目录构建 wheel，在全新虚拟环境中安装该 wheel，并通过正式 `medgraph` 命令导入两篇中文合成文献、合并重复 PMID、导出两行筛选表；随后核对文献 ID、书目字段、检索来源、UTF-8 编码和 CSV 转义，并确认全部输入 NBIB 字节未改变。正式导出的模板中“是否纳入”和“排除理由”仍按设计留空；脚本另写入独立的脱敏复核副本，模拟一篇“是”、一篇“否”及合成排除理由，并验证其他字段原样保留，不会把人工结论误说成 CLI 自动判定。

CI 的顺序执行先运行 `smoke_installed_screening_export.py`，之后再运行 `smoke_bibliography_export.py`；两者使用各自隔离的临时数据，不共享工作表或数据库。修复前的检查直接从源码目录安装，且只验证合并后的单行导出；修复后的检查构建并安装 wheel，验证两条不同文献、空筛选结果和人工复核副本。所有测试版本及现有测试断言保持不变。

2026-12-19 的本地脱敏复现记录：修复前在父提交 `0516bec` 上运行旧脚本，源码目录安装成功并通过重复 PMID 合并检查，但只输出一条记录，未验证不同文献的行数、正式 wheel 安装或不同筛选结论；修复后运行当前脚本，构建 wheel 并在新虚拟环境安装，正式 CLI 导出 2 行中文记录，核对题名、作者、年份、期刊、PMID、DOI、摘要及 2/1 个检索来源，模板结论和理由留空，另一个脱敏复核副本分别为“是”和“否”，并核对其余字段未变；三份合成 NBIB 输入字节保持不变。筛选 CSV 冒烟在工作流中先于参考文献 BibTeX 冒烟执行，后者只使用独立临时库和输出。

原始 GitHub Actions 失败运行日志无法从此环境取得，因此原失败运行中的首个业务异常仍未确认，也不以任何接口响应代替运行日志。2026-12-19 检查时 `gh auth status` 显示未登录，`gh run list` 退出码为 4；未认证 REST 请求返回 HTTP 403（API 速率限制），这只是日志查询失败响应，不是 CI 运行日志或业务异常。修复前后本地脱敏复现日志分别保存在 `/tmp/medgraph-screening-before.log` 和 `/tmp/medgraph-screening-after.log`，不能据此推断原始 CI 失败原因。

### 安装与导出故障恢复

遇到 `medgraph: command not found`、导入后导出失败或怀疑调用了错误的源码副本时，建议从全新虚拟环境开始，并清除会改变模块搜索路径的环境变量：

```bash
unset PYTHONPATH PYTHONHOME
VENV="${TMPDIR:-/tmp}/venvs/medgraph-agent-recovery"
rm -rf "$VENV"
python3 -m venv "$VENV"
"$VENV/bin/python" -m pip install --no-cache-dir .
"$VENV/bin/medgraph" --help
```

确认命令可用后，继续使用同一个 `--store` 和原来的 `--query`、年份范围等筛选条件重试；导入已经成功时不必重新导入 NBIB。若工作表已由人工填写，请把重试结果写到新的 CSV 路径，避免覆盖人工结论。若需要判断 CI 失败原因，应以实际工作流日志为依据；日志不可得时，HTTP 403 或 API 速率限制响应只能说明日志查询失败，不能当作业务失败原因。

要改用公开检索结果，请从 PubMed 等数据库下载 NBIB 文件，并参见[导出研究初筛 CSV 工作表](#导出研究初筛-csv-工作表)。文献命令复用安装好的 `medgraph`，无需启动 `medgraph serve`。有多份检索结果时，可连续导入并查看同一文献清单：

```bash
medgraph pubmed import-nbib ~/Downloads/pubmed-results-a.nbib
medgraph pubmed import-nbib ~/Downloads/pubmed-results-b.nbib
medgraph pubmed list
```

本地文献的 BibTeX 导出示例见[PubMed NBIB 导入与本地证据清单](#pubmed-nbib-导入与本地证据清单)。

### 症状日记记录与就诊准备

在患者详情展开“症状日记”，填写症状和观察时间后点击“记录症状”。影响程度为可选的 0–10 分自述（0 表示无影响，10 表示影响极大）；持续时间和备注也可留空。同一天可录入多条记录。已有记录可点击“编辑”修改，或点击“删除”移除。

设置开始、结束日期和可选的症状筛选后，点击“查看记录”浏览时间线和自述程度趋势。点击“打印原始记录”打开所选范围的打印页；新增的“打印就诊携带页”用于生成便于就诊时携带的症状摘要。两种打印页都可在浏览器打印对话框中打印或另存为 PDF。需要电子表格时可点击“下载 CSV”。

“就诊摘要”区域会按所选日期范围整理每种症状的记录次数、首次和最近记录，并可勾选要分享的备注；点击“下载就诊摘要”可预览并下载 Markdown 文件。症状和备注来自患者本人记录，页面只整理日期范围与统计信息，不生成诊断或用药建议。

### 首次整理就诊问题

1. 在患者详情打开“就诊提问单”，选择患者并新建本次就诊的日期和主题。
2. 逐条填写问题，为每条问题选择“症状”“检查结果”“用药”等主题。需要携带记录作为背景时，可在“关联已有记录（可选）”中选择个人用药、家庭血压或健康指标记录；化验结果可在趋势表格中点击“围绕此记录提问”快捷入口关联。保存后可随时编辑、删除或调整同一主题内的顺序。
3. 就诊前点击“打印提问单”打开预览。每项问题可独立标记“已携带”和“已与医生沟通”，关联记录的摘要和来源链接会显示在对应问题下；清单会保存这两项状态，并在打印时保留，方便现场逐项核对。
4. 在浏览器打印对话框中选择打印机或“另存为 PDF”。关闭并重新启动工作台后，问题清单仍可从同一患者详情打开。

需要单独整理问题摘要时，按以下步骤操作：

1. 在患者详情打开“就诊提问单”，选择当前患者和要整理的提问单。
2. 点击“生成摘要”，并选择是否包含已解决问题。勾选“包含已解决问题”会同时列入标记为“已解决”的问题；不勾选则只列入仍需跟进的问题。
3. 检查摘要预览，确认问题、本人记录的答复和跟进状态符合需要。
4. 点击“打印”，在浏览器打印对话框中选择打印机或“另存为 PDF”；也可点击“下载”保存摘要。

摘要仅整理用户填写的问题、本人记录的答复及跟进状态，不推断或提供诊断、治疗建议。

患者详情中的“服药清单”用于记录服药计划和每日完成情况。可按日期查看单日安排、标记完成情况、停用或恢复计划，并打印当天或最近七天的清单。具体步骤见下方[每日服药计划](#每日服药计划)。

患者详情中的“个人用药清单”用于集中整理本人正在使用和已经停用的药物。每条记录可填写药品名称、用法、开始日期、停用日期和个人备注；需要时可编辑记录或将其停用。停用时若未填写停用日期，系统会记录当天日期；当前和历史记录会分别显示。当前用药记录旁的“加入每日时间表”可将药名和剂量带入服药计划，再由用户按医嘱填写具体时间；操作步骤见下方[从个人用药清单整理服药时间表](#从个人用药清单整理服药时间表)。记录保存在本机 SQLite 文件 `~/.local/share/medgraph-agent/medication-list.sqlite3`；如需更改位置，可在启动前设置 `MEDGRAPH_MEDICATION_LIST_DB` 环境变量。就诊前可打开打印页，使用浏览器打印或另存为 PDF。打印页只呈现用户录入的信息、用药状态和生成日期。

工作台顶部的“个人指标趋势”用于记录和查看个人健康指标。选择患者后填写指标名称、日期、数值、单位和备注，点击“保存指标记录”；保存后可编辑明细中的记录，选择指标并设置开始、结束日期，点击“查看趋势”查看图表及记录明细。点击“打印当前指标”可生成保留记录日期与单位的打印页。

患者详情中的“化验指标趋势”可手动录入结果，或选择 CSV 文件预览并确认导入。导入文件至少需要 `date`（采样日期）和 `analyte`（检验项目）两列；可提供 `value`、`unit`、`institution`、`reference_low`、`reference_high`、`reference_range`、`reference_text` 和 `source_row`。结果可为数值、定性文字或空值。预览时先核对日期、项目、结果、单位及各次报告的参考范围，再保存记录。

导入后搜索项目并设置日期范围，趋势图按单位分开展示；定性结果和缺失值保留在记录表中。每条记录都保留自己的参考范围和来源，可打开原报告、编辑记录，并打印页面或导出带来源信息的中文 CSV。合并同义项目需要用户明确操作，且不会改写原始项目名。完整操作说明见[化验结果趋势文档](docs/lab-result-trends.md)。“用药时间线”可查看原始记录来源、填写人工核对备注并下载用药清单。工作台界面和主要按钮使用简体中文。

用药时间线等工作台页面也可从患者详情进入。服务默认只绑定本机地址；若要在其他设备访问，请按自己的网络环境配置绑定地址。

可选的 Docker Compose 启动方式：

```bash
MEDGRAPH_PORT=8000 docker compose up --build
```

## CLI 示例

查看中文帮助：

```bash
medgraph --help
medgraph serve --help
medgraph evidence-brief --help
medgraph evidence-ris --help
medgraph evidence-graph --help
medgraph compare-relation-sources --help
medgraph relation-paths --help
medgraph concept-path --help
medgraph pubmed completeness-report --help
medgraph pubmed duplicate-audit --help
```

运行内置演示、校验知识图谱，或整理本地治疗记录：

```bash
medgraph demo --case acute_glaucoma --json
medgraph validate-kg
medgraph timeline docs/sample-treatment-note.txt
medgraph timeline docs/sample-treatment-note.txt --format csv --output timeline.csv
```

### 引文列表

安装项目后，在仓库根目录按概念查询指定的本地 JSONL 关系记录；默认在终端显示引文列表，也可导出 Markdown 文件：

```bash
medgraph citation-list '偏头痛' --input examples/citation_list/records.jsonl
medgraph citation-list '偏头痛' --input examples/citation_list/records.jsonl --format markdown --output citation-list.md
```

不传 `--input` 时查询内置图谱；默认展开一层关系，使用 `--depth 2` 可扩展到两层。

命令只整理查询结果中已有的出处，不会检索外部来源或补写、推断引用信息。示例 JSONL 为纯合成演示数据，不代表真实研究或临床证据。

### 离线指南检索与来源引用

`medgraph demo --case acute_glaucoma --json` 运行完整的确定性五阶段演示；第四阶段从仓库内置指南目录 `medgraph_agent/data/guidelines.json` 及扩展专科目录检索证据卡，不会联网获取或更新指南。JSON 的 `stage4_evidence.evidence_cards` 保留 `guideline_id`、`title`、`source`、`year`、`study_type`、`evidence_level` 和 `grade` 等来源与证据标注；终端摘要仅显示部分字段。使用前请根据来源信息核对原始指南及其版本，证据卡不构成诊断或治疗建议。

本地指南文本可用 `guideline-compare` 按主题比较；提取结果保留来源文件、章节、行号和原文引用：

```bash
medgraph guideline-compare examples/guideline-compare/guideline-alpha.md examples/guideline-compare/guideline-beta.txt \
  --topic "early mobilization" --output /tmp/guideline-comparison.md
```

可运行本地恢复冒烟脚本，确认真实 CLI 的急性青光眼演示返回预期指南 ID 及来源字段：

```bash
python scripts/smoke_ci_recovery.py
```

脚本通过真实 CLI 检索仓库内置的脱敏教学样例，并将完整命令、标准输出和标准错误保存到 `$TMPDIR/medgraph-ci-recovery-cli-output.txt`（未设置 `TMPDIR` 时使用系统临时目录）。此脚本目前仅供本地运行，尚未配置为 GitHub Actions 步骤。指南比较只处理用户提供的本地 TXT 或 Markdown 文件，不执行网络检索；自动提取结果应与原文核对。

### 循证摘要导出

安装项目后，可用 `evidence-brief` 根据临床检索问题查询内置离线指南，并将结果导出为 Markdown 文件。以下脱敏示例限定证据卡年份为 2023–2024 年、研究类型为指南：

```bash
python3 -m pip install -e .
medgraph evidence-brief \
  --query "脱敏示例：右眼突发剧痛、虹视、角膜水肿与瞳孔散大固定。" \
  --year-from 2023 \
  --year-to 2024 \
  --study-type 指南 \
  --output /tmp/acute-glaucoma-evidence-brief.md
```

`--output` 可选，省略时 Markdown 直接输出到终端；`--title` 可选，用于修改摘要标题。`--year-from` 是年份下限，`--year-to` 是年份上限，两个边界都包含在筛选范围内；只提供一个边界时，另一侧不限制。不提供年份和研究类型筛选参数时，保持默认检索行为。年份筛选直接使用证据卡的 `year` 字段；内置教学材料中的合成年份仅用于演示，不代表所引用原始论文或指南的真实发表年份。

`--study-type` 按记录中明确提供的研究类型筛选，支持 `guideline` / `指南` / `临床指南`、`RCT` / `随机对照试验`、`systematic review` / `系统综述`、`meta-analysis` / `荟萃分析` 等别名；示例中的 `指南` 可匹配标注为 `临床指南` 的证据卡。可重复指定多个值，例如 `--study-type 指南 --study-type 专家共识`；多个研究类型之间是“或”，研究类型条件与年份条件之间是“且”。缺失研究类型的证据卡显示为“未提供”，不根据标题、来源或证据级别推断类型；设置研究类型条件后，这类无类型记录不会命中。摘要会在“筛选条件”中记录实际传入的年份和研究类型。若目录中没有满足条件的已标注证据，会输出无结果提示；去掉 `--study-type` 可在不限制研究类型的情况下查看年份范围内的相关证据。

摘要逐条保留 `evidence_id`、`guideline_id`、来源、年份、研究类型、证据级别和 `grade` 等字段，便于打开原始指南核对。没有匹配证据时，终端直接输出或导出的 Markdown 会包含“未检索到可核对的指南证据（Stage 4 返回 0 条证据卡）”；条目缺少来源时会标为“⚠ 来源信息缺失，无法独立核对原始指南”，没有提供 URL 时会提示根据来源、标题和年份人工核对。检索完全使用仓库内置指南目录及扩展专科目录，不联网获取、更新或替代实时数据库检索；来源、原始指南及其版本仍需人工独立核对。系统不会根据查询文本补造引用、年份、研究类型或证据结论。导出的摘要包含统一免责声明，说明内容仅供科研、教学与软件工程参考，不构成真实临床诊断、治疗或处方建议。

可运行证据摘要冒烟脚本检查真实 CLI 文件导出、无结果及缺失来源提示，再运行检索筛选冒烟脚本核对年份与研究类型筛选：

```bash
python scripts/smoke_evidence_brief.py
python scripts/smoke_medgraph_search_filters.py
```

### 选定证据导出为 RIS

`evidence-ris` 使用仓库内置的离线指南证据卡检索，并要求通过 `--select` 明确指定要导出的证据 ID。先用 `evidence-brief` 核对候选结果及其来源，再导出所选记录：

```bash
medgraph evidence-ris \
  --query "急性闭角型青光眼临床指南" \
  --year-from 2024 \
  --year-to 2024 \
  --study-type 指南 \
  --select GL-2024-AACG \
  --output /tmp/selected-evidence.ris
```

多选时可重复指定 `--select`。示例 ID 对应仓库内置教学材料。检索和导出在本机使用这些离线材料完成，不需要外部模型密钥或实时文献数据库。导入文献管理器前请核对原始来源；目录未提供 URL、DOI 等字段时，导出文件会省略这些字段。

可运行所选循证 RIS 冒烟脚本，实际调用 `evidence-brief` 和 `evidence-ris`，复现年份与研究类型筛选到所选记录导出的完整链路，并用独立读取器核对 RIS 记录数、字段、来源 URL/DOI 缺失时的省略及中文编码：

```bash
python scripts/smoke_selected_evidence_ris.py
```

### PubMed NBIB 导入与本地证据清单

在 PubMed 完成检索后，勾选需要的记录，点击 **Send to**，选择 **Citation Manager**，确认导出所选记录或检索结果，再点击 **Create file**。浏览器下载的 `.nbib` 文件可直接导入；PubMed 也支持从单篇文献的 **Cite** 窗口下载 NBIB。每次 `import-nbib` 命令接收一个文件；要汇总多次检索或多个来源，可将文件依次导入同一个本地数据库。Medgraph 只整理本地文件中的书目信息，不会联网检索或生成诊断、治疗建议。

有可导入记录时，命令会先显示书目预览，再立即写入清单，不会等待交互确认：

```bash
medgraph pubmed import-nbib ~/Downloads/pubmed-results.nbib
```

导入时优先依据规范化的 PMID、DOI 等稳定标识识别已存在的文献。若输入记录的稳定标识命中不同的本地记录，会报告标识冲突而不自动归并；含稳定标识的记录也不会仅因题名而自动匹配。只有输入记录和本地候选都没有稳定标识，且题名仅对应唯一候选时，才按题名查重。同一文献重复出现在文件中或被再次导入时，不会重复建档。

导入结果会报告新增数量和跳过的重复记录数量，并逐条列出重复项的源文件行号、匹配到的 PMID/DOI/本地标识及本地记录 ID。缺少标题的记录会跳过，并通过导入提示指出记录序号和源文件行号；这类记录不计入重复跳过数。无效 PMID 会单独提示；只要标题有效，该记录仍会导入，并按 DOI 或 `LOCAL:...` 标识。默认清单保存在 `~/.local/share/medgraph-agent/evidence.sqlite3`。如需使用其他数据库，可在 `pubmed` 后、操作名称前传入 `--store`，并在后续命令中继续使用同一路径：

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 import-nbib ~/Downloads/pubmed-results.nbib
medgraph pubmed --store /tmp/my-evidence.sqlite3 list
```

一次命令只导入一个 NBIB 文件。若有多个检索结果文件，重复运行导入命令并始终指定同一个 `--store`，即可将来源汇总到同一清单；`list` 展示的是本地文献记录，而不是每个来源各占一行。取得清单中的文献 ID 后，可用 `detail` 查看该记录及其来源快照：来源文件名、源文件行号、原始记录 ID，以及该来源记录的题名、作者、年份、期刊、PMID 和 DOI。快照不是 NBIB 原始文本全文，也不代表对外部书目的核验。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 import-nbib ~/Downloads/pubmed-search-a.nbib
medgraph pubmed --store /tmp/my-evidence.sqlite3 import-nbib ~/Downloads/pubmed-search-b.nbib
medgraph pubmed --store /tmp/my-evidence.sqlite3 list
medgraph pubmed --store /tmp/my-evidence.sqlite3 detail PMID:12345678
```

示例中的 `PMID:12345678` 仅为格式示例；请将其替换为 `list` 输出中的实际文献 ID。使用默认数据库时，也可省略每条命令中的 `--store`，前提是这些命令都使用同一默认路径。

也可通过环境变量 `MEDGRAPH_PUBMED_DB` 设置清单路径：

```bash
export MEDGRAPH_PUBMED_DB="$HOME/.local/share/medgraph-agent/review.sqlite3"
medgraph pubmed list
```

`list` 可按文本和年份筛选本地已保存的记录，也可将筛选结果导出为 Markdown 证据清单。文本和年份条件可按需组合；导出只读取本地清单中的记录，不会联网补全文献信息，也不会修改原记录。Markdown 清单展示文献 ID、标题、PMID、DOI、年份、期刊及缺失字段。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list --query "随机对照试验" --year-from 2020 --year-to 2024
medgraph pubmed --store /tmp/my-evidence.sqlite3 list --query "随机对照试验" --year-from 2020 --year-to 2024 --export-markdown /tmp/evidence-checklist.md
```

#### 导出研究初筛 CSV 工作表

使用 `list --export-screening-csv` 导出待人工初筛的文献。此命令只筛选已导入本地 SQLite 清单的记录，不会在线发起 PubMed 检索；请先在 PubMed 等数据库完成检索并下载 NBIB 文件。以下示例将 NBIB 文件导入本地清单，再导出包含关键词 `randomized`、发表年份为 2020–2024 年（含首尾两年）的记录；`--query` 可匹配题名、作者、年份、标识、期刊或摘要。请将示例路径替换为实际下载文件；已导入时可直接执行 `list` 命令。

```bash
TMPDIR="${TMPDIR:-/tmp}"
medgraph pubmed --store "$TMPDIR/review.sqlite3" import-nbib "$HOME/Downloads/pubmed-results.nbib"
medgraph pubmed --store "$TMPDIR/review.sqlite3" list \
  --query "randomized" --year-from 2020 --year-to 2024 \
  --export-screening-csv "$TMPDIR/screening.csv"
```

工作表沿用 `list` 的筛选和排序，按导入时的去重结果每条本地文献占一行。同一记录来自多次检索时，“检索来源”列保留各次导入的文件名、源行号和记录 ID。文件采用带 BOM 的 UTF-8 编码；没有匹配记录时只写入以下表头：

```csv
文献 ID,题名,作者,年份,期刊,PMID,DOI,摘要,检索来源,是否纳入,排除理由
```

用表格软件打开 `screening.csv`，对照题名和摘要，在留空的“是否纳入”列填写“是”或“否”，排除时再填写“排除理由”。系统不会自动判断是否纳入，填写结果也不会回写本地文献库。请将已填写的工作表另存到其他路径，以免再次导出时覆盖。

完成初筛后，可按工作表中标记为“是”的记录导出 BibTeX 或 RIS。导出通过“文献 ID”精确匹配当前本地清单，不使用题名、PMID、DOI 或检索来源列替代本地 ID：

```bash
medgraph pubmed --store "$TMPDIR/review.sqlite3" export-screening \
  "$TMPDIR/screening-reviewed.csv" --format bibtex --output "$TMPDIR/included.bib"
medgraph pubmed --store "$TMPDIR/review.sqlite3" export-screening \
  "$TMPDIR/screening-reviewed.csv" --format ris --output "$TMPDIR/included.ris"
```

“否”和空白决定不会导出；“是否纳入”中的其他值、同一文献 ID 的冲突决定、工作表中缺少的文献 ID 或与本地清单不匹配的纳入记录都会报错，且不会写入输出文件。重复的相同文献 ID 和相同决定只导出一次。若没有任何“是”记录，BibTeX 文件会包含空结果说明，RIS 文件则为空。旧命令 `export-screening-bibtex` 仍兼容，等同于使用 `export-screening --format bibtex`。请勿将输出路径设为工作表路径，以免覆盖人工筛选结果。

命令失败时，先确认 Python 版本、输入 NBIB 路径、文献库和输出目录的读写权限及磁盘空间，再重新执行失败的命令。若导入已成功而导出失败，请保留原命令中的 `--store`、`--query`、年份范围等筛选参数，只重试导出命令；例如沿用上面的示例：

```bash
medgraph pubmed --store "$TMPDIR/review.sqlite3" list \
  --query "randomized" --year-from 2020 --year-to 2024 \
  --export-screening-csv "$TMPDIR/screening.csv"
```

若要保留已填写的表格，请改用新的 CSV 输出文件名。网络安装中断时，可在虚拟环境中重试 `python -m pip install --no-cache-dir .`。导入和导出只处理本地文件，不需要 API 密钥；请勿把患者资料或凭据作为筛选样例。

#### 导出普通 CSV 与核对书目

若只需书目清单，仍可用 `list --export-csv` 导出普通 UTF-8 CSV，不含人工初筛列。CSV 按记录实际提供的信息包含文献 ID、题名、作者、年份、期刊、PMID、DOI、摘要和来源记录；来源记录保留可用的导入文件及行号，不会联网补全缺失字段。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-csv /tmp/filtered-literature.csv
```

筛选没有命中时仍会生成仅含列标题的 CSV。可运行冒烟脚本核对筛选、导出字段及空结果：

```bash
python scripts/smoke_reference_comparison_csv.py
```

可使用 `completeness-report` 汇总本地文献的引用字段完整情况。报告检查作者、发表年份、期刊和 DOI；终端列出缺失信息的文献 ID、题名与缺失字段，并显示不完整条数占全库的比例，也可将包含全部文献的报告导出为 CSV。完整度显示为“完整”或“缺少信息”；缺失字段按“作者、年份、期刊、DOI”的名称列出，并以中文顿号分隔。此报告只检查本地已保存的信息，不联网补全书目，也不修改文献记录。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 completeness-report
medgraph pubmed --store /tmp/my-evidence.sqlite3 completeness-report \
  --export-csv /tmp/citation-completeness.csv
```

CSV 包含 `文献 ID`、`题名`、`缺失字段` 和 `完整度` 四列。以下记录仅示意列格式；导出文件会包含清单中的全部文献。

```csv
文献 ID,题名,缺失字段,完整度
PMID:12345678,示例题名,"作者、年份、期刊、DOI",缺少信息
PMID:23456789,完整示例题名,,完整
```

全库没有缺失项时，终端显示“所有 N 条文献引用信息完整”；空库则显示“文献库为空”，导出的 CSV 仅包含表头，不会与“全部完整”混淆。

`duplicate-audit` 检查本地清单中的重复文献：优先按规范化 DOI 匹配；仅在没有有效 DOI 的记录之间按规范化标题匹配。标题匹配会进行 Unicode 兼容规范化（包括统一全半角）、统一大小写，将标点替换为空格并合并连续空白；有效 DOI 不同的同名文献不会归入同一重复组。终端报告每组的匹配依据和匹配值，并列出组内记录的文献 ID、题名、DOI 与 PMID。结果仅供人工核对，不会自动合并文献。

空库会提示“文献库为空”；清单有记录但没有重复组时会显示无重复提示。可将审计结果导出为 CSV。该操作以只读方式打开文献库，不联网、不修改或删除记录；读取旧库时不执行迁移，也不改变数据库结构。指定的文献库文件不存在时按空库处理，不创建数据库文件或其父目录。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 duplicate-audit
medgraph pubmed --store /tmp/my-evidence.sqlite3 duplicate-audit \
  --export-csv /tmp/duplicate-audit.csv
```

核对审计结果后，可将确认属于同一篇文献的记录合并到一条保留记录中。候选记录仍按上述 `duplicate-audit` 逻辑匹配；请先检查每组的匹配依据、题名、DOI、PMID 等证据，再决定是否合并。以下 ID 仅为格式示例，执行时请替换成审计结果中的实际 ID，并在两个命令中使用同一个数据库路径：

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 duplicate-audit
medgraph pubmed --store /tmp/my-evidence.sqlite3 duplicate-merge \
  --keep PMID:12345678 --remove PMID:23456789
```

合并命令会先显示待合并记录并要求确认；脚本等非交互场景可加 `--yes` 明确确认执行。可重复指定 `--remove`，将多条记录合并到同一条 `--keep` 记录。合并会补齐并整合所选记录已有的书目元数据，不会合并未指定的其他记录。可运行以下冒烟命令验证重复文献审计与合并流程：

```bash
python scripts/smoke_reference_duplicates.py
```

`--year-from` 和 `--year-to` 分别设置发表年份下限与上限，边界均包含在内；只传一个参数时，另一侧不设限。只要指定任一年份边界，缺失或无法解析发表年份的记录就会被筛除。若需按发表年份排序，可用 `--sort-by-publication-year` 指定 `desc`（从新到旧）或 `asc`（从旧到新）；排序只在本地进行，缺失或无法解析的年份始终排在最后。排序不会改动书目展示字段或引文元数据，筛选、排序和查看本地清单无需调用外部服务。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list --year-from 2020 --year-to 2024 --sort-by-publication-year desc
medgraph pubmed --store /tmp/my-evidence.sqlite3 list --year-from 2020 --sort-by-publication-year asc
```

可运行以下冒烟命令验证证据清单导出：

```bash
python scripts/smoke_evidence_checklist.py
```

也可将本地文献记录导出为 BibTeX，直接导入常见文献管理工具。省略筛选条件时导出整个本地文献库；添加 `list` 查询条件时，则只导出匹配记录。导出只使用 NBIB 导入并保存在本地的书目信息，不联网补全；引用键稳定生成，BibTeX 特殊字符会转义，缺失的 DOI、作者或年份不会伪造，并会在导出提示中指出。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --export-bibtex "${TMPDIR:-/tmp}/my-library.bib"

medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-bibtex "${TMPDIR:-/tmp}/evidence-checklist.bib"
```

BibTeX 导出会沿用 `list` 的全部筛选参数。`--query` 在文献 ID、题名、作者、年份、期刊、PMID、DOI 和摘要中查找关键词。`--year-from` 与 `--year-to` 是包含边界的发表年份下限和上限，只提供一侧时另一侧不设限。`--reading-status` 可选“待读”“阅读中”或“已读”。`--sort-by-publication-year` 可取 `asc`（从旧到新）或 `desc`（从新到旧）。这些条件可以组合，关键词、年份和阅读状态均同时满足时才会导出。排序只改变导出顺序，不修改本地记录。指定年份筛选时，缺失或无法解析年份的记录不会命中。

例如，下面命令只导出正在阅读、年份为 2020–2024 且包含关键词的记录，并按新到旧排列：

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --reading-status 阅读中 --sort-by-publication-year desc \
  --export-bibtex /tmp/reading-rct.bib
```

每个条目只写入本地已有字段。可用字段包括 `author`、`title`、`journal`、`year`、`doi`、`pmid` 和 `abstract`。缺失字段会省略，不会写入空占位值。导出提示只针对 DOI、作者和年份，例如：

```text
导出提示：文献 PMID:27182818 缺少DOI、作者、年份
```

该提示表示本地 NBIB 记录未提供这些信息，需根据原始来源人工核对。题名等其他字段缺失时同样不会伪造，只有实际存在的字段会进入 BibTeX。

筛选没有命中记录时，命令仍会创建目标文件，并显示“没有匹配记录；已生成 BibTeX 空结果文件”。文件只包含一行说明，不包含 `@article` 条目：

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "本地不存在的检索词" \
  --export-bibtex /tmp/no-match.bib
```

```text
% 没有匹配记录；当前筛选结果为空。
```

BibTeX 引用键由文献 ID 的可读部分和稳定的身份摘要组成。例如，`PMID:12345678` 会生成类似 `pmid-12345678-ca58fce7d7` 的键，同一条记录在全库导出和筛选导出中的键保持一致。若导出输入中出现相同键，系统按出现顺序追加 `-2`、`-3` 等后缀，确保每个 `@article` 的键唯一。后缀只解决 BibTeX 键冲突，不会合并或删除文献。冲突处理结果示意如下：

```text
@article{pmid-12345678-ca58fce7d7,
  title = {示例题名}
}
@article{pmid-12345678-ca58fce7d7-2,
  title = {另一条本地记录}
}
```

可运行精简冒烟命令，通过真实 CLI 检查检索筛选、BibTeX 字段、缺失元数据提示及空结果处理：

```bash
python scripts/smoke_bibtex_export.py
```

如需同时回归参考文献 Markdown 与 RIS 导出，可运行：

```bash
python scripts/smoke_bibliography_export.py
```

若要生成适合插入 Markdown 文档的紧凑参考文献条目，可使用 `--export-references-markdown`。它与 `--export-markdown` 共用 `--query`、`--year-from` 和 `--year-to` 筛选条件，但输出内容不同：核对清单以表格呈现书目字段及缺失字段，参考文献列表则按可用字段组成逐条引文，缺少的作者、年份、题名、期刊或标识会省略。引文保留本地已有的年份、DOI、PMID 和文献 ID；可识别的 DOI 会生成链接。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-references-markdown /tmp/references.md
```

#### 导出 RIS 并导入 Zotero

以下流程处理本地 PubMed 文献，与前文内置离线指南证据卡的 `evidence-ris` 命令不同。在 PubMed 选定文献后，先确认当前选择或搜索结果范围仅包含需要的文献，再点击 **Send to** → **Citation Manager** → **Create file**，并将下载的 NBIB 文件保存为 `~/Downloads/pubmed-results.nbib`。

先按前文安装项目并激活虚拟环境，确认 `medgraph` 命令可用，再导入 NBIB 并查看本地清单。以下命令始终使用同一个 `--store`；如只想处理这次下载的文献，请使用一个尚不存在或为空的 SQLite 文件路径。若另存到其他位置，请相应调整输入、数据库和输出路径。

```bash
medgraph pubmed --store "$HOME/Downloads/pubmed-zotero.sqlite3" import-nbib "$HOME/Downloads/pubmed-results.nbib"
medgraph pubmed --store "$HOME/Downloads/pubmed-zotero.sqlite3" list
```

`list` 每行开头显示的是稳定的本地文献 ID，常见格式为 `PMID:...`、`DOI:...`；无 PMID 或 DOI 时使用 `LOCAL:...`。选择文献时应复制这个 ID，而不是自行填写结果顺序号。可先用 `detail` 核对书目信息，再重复指定 `--select`，将多篇文献写入同一个 RIS 文件。下面的 `PMID:12345678` 和 `PMID:23456789` 仅是格式示例，运行前必须替换成刚才 `list` 或 `compare` 输出中的实际 ID：

```bash
medgraph pubmed --store "$HOME/Downloads/pubmed-zotero.sqlite3" detail PMID:12345678
medgraph pubmed --store "$HOME/Downloads/pubmed-zotero.sqlite3" export-ris \
  --select PMID:12345678 \
  --select PMID:23456789 \
  --output "$HOME/Downloads/pubmed-selected.ris"
```

`export-ris` 必须同时提供至少一个 `--select` 和输出路径 `--output`，不直接接受关键词或年份筛选。按 `--select` 的首次出现顺序处理，重复指定同一 ID 不会重复导出；不存在的 ID 会给出中文错误，不会写入输出文件。

如果需要导出整个本地库或当前筛选结果，可直接使用 `list --export-ris`。`--query`、`--year-from` 和 `--year-to` 可组合使用，RIS 与同次命令显示的清单采用相同筛选条件；年份上下限均包含当年。以下两条命令是不同的导出方式，按需选择其一：

```bash
medgraph pubmed --store "$HOME/Downloads/pubmed-zotero.sqlite3" list \
  --export-ris "$HOME/Downloads/pubmed-results.ris"

medgraph pubmed --store "$HOME/Downloads/pubmed-zotero.sqlite3" list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-ris "$HOME/Downloads/pubmed-filtered.ris"
```

不带筛选条件的 `list --export-ris` 会处理该数据库中的全部文献，包括以往导入的记录。两种 RIS 导出都会报告实际写入的条数和输出路径；条数以导出阶段去重后的 RIS 条目为准，不应直接按原 NBIB 的记录数、清单行数或 `--select` 出现次数推算。除重复选择同一本地 ID 外，RIS 导出仅按 DOI 或 PMID 识别重复项，不按题名去重；题名相同但 DOI/PMID 不同的文献仍会保留。导出始终保持输入首次出现的顺序：选定导出依 `--select` 顺序，筛选导出依清单顺序。同标识重复项仅保留首次记录的已有字段，不从后续重复记录合并或补齐字段。此处的导出去重不会修改或删除数据库记录，与前文 NBIB 导入时的合并规则及重复文献审计不是同一操作。

筛选结果为空或数据库没有文献时，`list --export-ris` 会给出中文空结果提示，创建空 RIS 文件并报告导出 0 条；这不代表生成了占位文献。输出父目录不存在时会自动创建。RIS 仅写入本地已有的文献 ID、PMID、作者、题名、期刊、年份、DOI 和摘要；缺失或占位字段会省略，不会联网补全或造值。本地记录未保存可靠的文献类型，因此统一使用通用 RIS 类型 `TY  - GEN`，不推测文章、报告等类型。来源链接优先由可用 PMID 生成 PubMed 链接，没有可用 PMID 时才由 DOI 生成 DOI 链接；两者均缺失时不写入来源链接。

在 Zotero 桌面应用中选择 **文件** → **导入…** → **文件**（英文界面为 **File** → **Import…** → **A file**），选取实际生成的 `.ris` 文件，例如 `~/Downloads/pubmed-selected.ris`，再按向导完成导入。此流程仅导入书目元数据，不会下载或附加全文 PDF；空结果文件没有可供导入的文献。

开发环境可运行离线合成冒烟脚本，使用临时 NBIB 数据与本地数据库检查真实 CLI 的导入、选择、筛选及 RIS 导出流程，不需要联网检索 PubMed 或启动 Zotero：

```bash
python3 -m pip install -e ".[dev]"
python3 scripts/smoke_literature_ris_export.py
```

还可运行已有的参考文献 RIS 回归脚本，使用已安装的 `medgraph` 命令重放中文 NBIB 导入、关键词与年份筛选、RIS 解析及只读检查。该脚本依赖开发额外项中的独立 RIS 解析器 `rispy`：

```bash
python3 scripts/smoke_reference_ris_export.py
```

`detail` 会逐项显示完整书目信息和多行摘要，保留结构化段落及段落间空行，并提供可用于核对原始出处的 PMID / DOI 链接。若记录缺少摘要、PMID 或 DOI，会如实标为未提供，不联网补全；请根据本地记录中的稳定文献 ID 查询详情。旧版证据库会自动补充摘要字段；若旧记录尚未保存摘要，可重新导入原 NBIB 文件补齐，已有摘要和人工备注不会被覆盖。阅读清单和详情不会修改文献内容、去重结果或人工备注。

NBIB 导入会在本地持久保存来源快照，包括来源文件名、源文件行号和原始书目信息快照。使用 `detail` 查看对应本地记录时，可一并核对这些导入来源信息；它们仅记录导入时的来源与书目内容，不代表外部核验。

#### 阅读状态

可为单篇文献设置个人阅读状态，并在清单中按状态筛选。状态仅支持“待读”“阅读中”和“已读”；当前状态会显示在 `detail` 详情中。阅读状态与个人备注分开保存：状态记录在本地 SQLite 文献清单中，使用同一数据库时，关闭命令后仍可查看。以下 `PMID:12345678` 是格式示例，请替换为清单中的实际文献 ID；使用自定义数据库时，状态设置、筛选和详情命令都应传入同一个 `--store` 路径：

```bash
medgraph pubmed reading-status PMID:12345678 --status 阅读中
medgraph pubmed --store /path/db.sqlite3 reading-status PMID:12345678 --status 阅读中
medgraph pubmed --store /path/db.sqlite3 list --reading-status 阅读中
medgraph pubmed --store /path/db.sqlite3 detail PMID:12345678
medgraph pubmed --store /path/db.sqlite3 note PMID:12345678 --text "待核对研究设计与结局数据"
```

最后一条命令仍用于维护文献的个人备注；`note ID --text ...` 与阅读状态互不替代。

#### 阅读清单

`reading-list add` 会将本地书目中符合关键词和年份条件的文献加入待读清单；重复添加不会生成重复条目。阅读清单与书目保存在同一 SQLite 数据库中，默认使用 `~/.local/share/medgraph-agent/evidence.sqlite3`。使用自定义数据库时，在 `pubmed` 后、`reading-list` 前传入 `--store`，并在添加、查看和标记完成时继续使用同一路径：

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 reading-list add \
  --query "随机对照试验" --year-from 2020 --year-to 2024
medgraph pubmed --store /tmp/my-evidence.sqlite3 reading-list list --status 待读
medgraph pubmed --store /tmp/my-evidence.sqlite3 reading-list list --status 已完成
medgraph pubmed --store /tmp/my-evidence.sqlite3 reading-list complete PMID:12345678
```

`--query`、`--year-from` 和 `--year-to` 可组合筛选本地文献；将示例文献 ID 替换为清单中的实际 ID。可运行冒烟脚本验证筛选、状态变更及跨命令持久化：

```bash
python scripts/smoke_reading_list.py
```

可运行 DOI 去重冒烟脚本，验证 DOI 合并、缺失 DOI 时的标识回退及来源快照持久化和查看：

```bash
python scripts/smoke_doi_dedup.py
```

### 从筛选结果导出研究证据表

`list` 可将筛选命中的本地文献摘要整理为 Markdown 研究证据表。`--query` 可按题名、作者、年份、标识、期刊或摘要筛选，年份范围可同时指定；导出的是所有命中记录，无需另传 `--select`。表格展示题名、来源 ID、摘要中可提取的研究设计、样本信息和主要结果。每项引文可点击定位到表尾保留的摘要原句，并以本地文献 ID（`PMID:...`、`DOI:...` 或 `LOCAL:...`）标示来源；有 PMID / DOI 时可用 `detail` 查看出处链接。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-evidence-table /tmp/study-evidence.md
```

提取仅依据已导入的摘要，不会联网补全文献或推断缺失内容；摘要缺项标为“未提供”。自动提取可能遗漏或误分信息，请对照摘要引文及 PMID / DOI 原始来源核实。证据表仅用于研究比较，不构成诊断或治疗建议。

### 从筛选结果导出文献证据矩阵

`list` 也可将筛选命中的本地文献整理为 Markdown 文献证据矩阵。省略研究问题时，矩阵按摘要中明确标记为 Objective(s)、Aim(s) 或 Purpose 的原句分组；未能从摘要提取到研究问题的记录归入“未提供研究问题”组。该分组依据摘要原文标签，不会替文献推断研究问题。矩阵保留摘要原句定位。出处列为记录已有的 PMID / DOI 提供链接，并保留可用的导入来源文件名和行号；同时标明来源摘要快照是否与当前摘要匹配。摘要原句定位只关联与当前摘要完全匹配的来源快照。可用 `detail` 查看本地记录中的 PMID / DOI 出处链接。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-evidence-matrix /tmp/study-evidence-matrix.md
```

也可通过 `--research-question` 提供人工指定的非空研究问题，筛选命中的记录将归入该问题。该参数至多指定一次，且只能与 `--export-evidence-matrix` 一起使用。这个分组反映用户给定的问题，不是根据摘要自动判断所得。

```bash
medgraph pubmed --store /tmp/my-evidence.sqlite3 list \
  --query "随机对照试验" --year-from 2020 --year-to 2024 \
  --export-evidence-matrix /tmp/study-evidence-matrix.md \
  --research-question "该干预对目标患者的主要结局有何影响？"
```

矩阵仅整理本地已导入记录，不联网补全文献。请结合矩阵中的摘要原句定位及出处信息核对摘要和书目信息；有 PMID / DOI 时，可用 `detail` 查看出处链接。矩阵仅用于研究比较，不构成诊断或治疗建议。

### 并排比较本地 PubMed 文献

先运行 `list` 查看本地清单，从输出复制要比较的 2–5 篇记录的完整文献 ID（`PMID:...`、`DOI:...` 或 `LOCAL:...`）。然后对每篇记录重复指定一次 `--select`；ID 按指定顺序排列，必须是 2–5 个不同的本地 ID。以下 `PMID:12345678` 和 `PMID:23456789` 是合成占位标识，仅演示命令格式，不代表真实文献；请替换成 `list` 实际输出的 ID。`--store` 路径需与导入和列出清单时使用的路径一致：

```bash
medgraph pubmed --store ./my-evidence.sqlite3 list
```

```bash
medgraph pubmed --store ./my-evidence.sqlite3 compare \
  --select PMID:12345678 \
  --select PMID:23456789
```

对照表默认输出到终端。添加 `--export-markdown` 会在终端显示同一张表的同时，将 Markdown 保存到指定文件；选择 3–5 篇时继续添加对应的 `--select` 参数：

```bash
medgraph pubmed --store ./my-evidence.sqlite3 compare \
  --select PMID:12345678 \
  --select PMID:23456789 \
  --export-markdown ./study-comparison.md
```

对照表以字段为行、每篇文献为列，按选择顺序保留题名、完整导入摘要、期刊、年份及标识，便于对照原始记录。本地 `Publication` 记录没有结构化研究字段，因此“研究类型”“研究对象”“样本量”和“主要结局”四行均明确显示“未提取（本地记录无结构化字段）”；不会自动从摘要提取或推断这些内容，也不代表论文未报告。请结合完整摘要和原始文献人工核对。

若只需快速核对不同项，可添加 `--differences-only`。它只省略所有所选文献均已提供且内容相同的字段；缺失字段仍保留并标注，文献标识、来源出处和原文链接也始终保留。终端表格与 `--export-markdown` 文件使用完全相同的筛选结果：

```bash
medgraph pubmed --store ./my-evidence.sqlite3 compare \
  --select PMID:12345678 \
  --select PMID:23456789 \
  --differences-only \
  --export-markdown ./study-differences.md
```

若没有可展示的字段差异，结果会提示“已有字段未发现差异，不代表研究结论相同”。该提示不表示不同研究得出了相同结论，也不构成疗效优劣判断。

表格保留本地记录已有的来源 NBIB 文件名及源文件行号，并提供 PubMed 或 DOI 原文链接（有 PMID 时优先使用 PubMed；否则使用 DOI）。打开 Markdown 文件可点击链接；也可用 `detail` 查看完整导入摘要、来源文件行号及终端中可复制的 PubMed / DOI 链接。下面的 `PMID:12345678` 仍是合成占位标识，执行前请换成 `list` 输出中的实际 ID：

```bash
medgraph pubmed --store ./my-evidence.sqlite3 detail PMID:12345678
```

缺失的书目字段、摘要、标识或来源信息会如实标记，不会联网补全或推测；记录缺少 PMID 和 DOI 时不会生成原文链接。该功能仅用于本地文献资料整理与比较，不构成诊断或治疗建议。可运行 `python scripts/smoke_study_comparison.py` 回放完整比较及 2–5 篇文献限制，并运行 `python scripts/smoke_study_comparison_differences.py` 验证仅看差异、缺失字段、来源定位及 Markdown 导出。`python scripts/smoke_ris_export.py` 使用临时清单和真实 CLI 检查多篇 RIS 记录、可用书目字段保留及缺失字段不生成空值或伪字段。其他导入与导出冒烟脚本包括 `python scripts/smoke_pubmed_nbib_import.py`、`python scripts/smoke_imported_abstract_reader.py` 和 `python scripts/smoke_literature_comparison.py`。

### PICO 证据对照表

在仓库根目录运行命令，可对 `examples/pico-evidence` 中的文献样例生成 PICO 对照表：

```bash
medgraph evidence-table compare examples/pico-evidence --output /tmp/pico-evidence-table.md
```

也可通过 Python 模块入口运行同一命令：

```bash
python -m medgraph_agent.cli evidence-table compare examples/pico-evidence --output /tmp/pico-evidence-table.md
```

表格按来源文献整理人群、干预、对照和结局等信息；提取内容保留对应来源和原文，便于回到样例核对。来源未报告的项目标记为“未报告”，不会根据上下文补猜。自动整理结果仅用于文献比较，使用前请核对原文，不构成诊断或治疗建议。样例目录 `examples/pico-evidence/` 包含完整字段、缺少对照和多个缺项的文献文本。可运行冒烟脚本验证该命令：

```bash
python scripts/smoke_pico_evidence.py
```

## 医学证据图谱

图谱用于整理医学实体、关系和证据来源。可以查询仓库内置的医学目录，也可以导入已整理为 JSONL 的论文或指南摘要关系记录。示例资料全部为脱敏、虚构的教学材料，仅用于知识整理和软件验证，不构成诊断、处方或医疗建议。

### 从本地 JSONL 导出一跳离线证据图

完成项目安装后，在仓库根目录用现有 CLI 读取已整理好的合成记录：

```bash
offline_map_dir="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-offline-map.XXXXXX")"
evidence-graph --input examples/offline_evidence_map/records.jsonl \
  --entity "虚构指标甲" --depth 1 --format html \
  --output "$offline_map_dir/evidence-map.html"
printf '%s\n' "$offline_map_dir/evidence-map.html"
```

命令退出后，双击输出的 HTML 或通过浏览器 `file://` 打开即可交互查看，无需运行后端，也不会自动上传资料。点击关系可核对同一三元组在当前来源范围内的全部导入记录及各自的立场、置信度和出处；未收录的定位或原文不会补造。`medgraph evidence-graph` 支持相同参数；追加 `--source source-a --source source-b` 使用两个来源的并集，不是仅取共同关系。

样例材料、单来源筛选及 Playwright 浏览器验收步骤见[一跳离线证据图示例](examples/offline_evidence_map/README.md)。

### 一键导出 GraphML

`examples/graphml_export/` 提供两份合成来源和八条虚构关系记录，包含分支、汇合以及同一条关系的多个来源，可用于观察 GraphML 导出如何保留网络方向和出处。样例说明见[GraphML 关系网络合成样例](examples/graphml_export/README.md)。安装完成后，可通过任一 CLI 入口把样例导出为标准 GraphML 文件：

```bash
graphml_output_dir="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-graphml.XXXXXX")"
evidence-graph \
  --input examples/graphml_export/records.jsonl \
  --entity "合成节点甲" --depth 2 \
  --format graphml \
  --output "$graphml_output_dir/evidence-graph.graphml"
printf '%s\n' "$graphml_output_dir/evidence-graph.graphml"
```

也可使用 `medgraph` 子命令；`--input` 可换成 `-i`，`--output` 可换成 `-o`：

```bash
medgraph evidence-graph \
  -i examples/graphml_export/records.jsonl \
  --entity "合成节点甲" --depth 2 \
  --format graphml -o "$graphml_output_dir/evidence-graph.graphml"
```

省略 `--output`（`-o`）时，GraphML XML 写到标准输出；指定后写入 UTF-8 文本文件。输入也可用位置参数提供，`--source` 可重复指定来源 ID 以筛选记录；这些选项和 `--entity`、`--depth` 在两种 CLI 入口中的含义与其他导出格式相同。GraphML 在满足 XML 命名和唯一性要求时沿用原始 ID，节点的 `entity_id` 和边的 `claim_id` 始终保留原始实体 ID 和关系 ID。图设为有向，边按主语到宾语保留原始方向，并导出标签、谓词、极性和置信度。每条边的 `provenance` 数据字段是 JSON 数组，逐项保留来源 ID、版本、定位、原文片段、字符范围、来源元数据和出处解析状态；`source_ids` 与 `source_versions` 另以 JSON 数组形式提供。图级数据包含查询状态、匹配实体、来源目录和诊断信息。

XML 1.0 无法表示的直接字段字符会被明确拒绝；出处 JSON 使用 ASCII 转义，因此可完整保留原文中的任意 Unicode 字符。

运行 `python scripts/smoke_medgraph_graphml_export.py` 可在临时目录安装正式 CLI，用合成资料逐项核对 JSON 查询与 GraphML 的节点、关系方向和出处，并检查原始输入未被修改。

### 快速验证与实体查询

在仓库根目录运行已有的一键冒烟脚本。脚本在临时目录安装并验证 CLI，退出时清理临时虚拟环境；HTML、JSON 和 Mermaid 导出保留在 `${TMPDIR:-/tmp}/evidence-graph-validation/`，可直接打开检查。Markdown 导出另有独立的安装后 CLI 冒烟验证 `python scripts/smoke_entity_evidence_export.py`；相关关系回归测试可运行 `python -m pytest tests/test_evidence_graph_relationships.py`。

```bash
bash scripts/smoke_evidence_graph.sh
```

完成前面的安装后，可用内置实体 ID 查询医学目录。以下命令分别展开一层和两层关系，结果输出到终端。

```bash
medgraph evidence-graph --entity DIS:OPH_001 --depth 1 --format json
medgraph evidence-graph --entity HP:0200026 --depth 2 --format mermaid
```

`medgraph evidence-graph` 与 `evidence-graph` 共用参数。`--entity` 接受实体 ID、标签或已有别名。`--depth` 支持 `1` 和 `2`，默认值为 `1`，表示从匹配实体沿入边或出边展开的最短关系距离，导出仍保留每条关系的原方向。未指定实体时，JSONL 输入导出全图。未指定输入文件但提供实体时查询内置目录，完全未提供输入文件和实体时从标准输入读取 JSONL。

整理单个实体的一跳资料时，可直接导出 Markdown：

```bash
entity_evidence_dir="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-entity-evidence.XXXXXX")"
medgraph evidence-graph --entity DIS:OPH_001 --depth 1 \
  --format markdown --output "$entity_evidence_dir/entity-evidence.md"
printf '%s\n' "$entity_evidence_dir/entity-evidence.md"
```

同名查询可能命中多个实体；先查看结果中的“匹配实体”及 ID，再用所选 ID 重新执行上述命令，即只导出该实体的一跳关系。没有匹配实体与实体存在但没有关系会分别说明，不会联网补充关系或自动增加展开层数。

比较两个实体时，可用 `compare-entities` 查看它们的一跳共享邻居及两侧各自的关系证据。每侧查询可使用图谱中已收录的实体 ID、精确名称或别名；只有唯一精确匹配时才会继续，名称或别名命中多个实体时会拒绝比较并列出候选 ID，不会自动猜选。报告以 Markdown 输出到终端，也可用 `--output` 或 `-o` 写入文件。以下完整示例从仓库根目录创建临时虚拟环境、安装当前项目，再由安装后的正式 CLI 读取仓库内合成资料并输出对照报告。

```bash
set -eu
export TMPDIR="${TMPDIR:-/tmp}"
WORK_DIR="$(mktemp -d "$TMPDIR/medgraph-compare.XXXXXX")"
python3 -m venv "$WORK_DIR/venv"
"$WORK_DIR/venv/bin/python" -m pip install --no-cache-dir .
"$WORK_DIR/venv/bin/medgraph" compare-entities \
  '中心甲' '中心乙' \
  --input examples/shared_neighbors/records.jsonl \
  --output "$WORK_DIR/shared-neighbors.md"
```

样例中的“中心甲”和“中心乙”共同关联到“共同节点”。每个共享邻居分别列出两侧的关系类型、原始方向、极性与置信度，以及来源标识/版本、定位和原文片段（若有）；表格另行标明谓词与方向是否相同。若任一侧没有匹配实体，报告会说明无法比较；若两侧均匹配但没有共享邻居，则报告当前范围内没有共享邻居。共享邻居只表示输入图谱中两侧均有关系连接到同一实体，不代表因果关系、临床相互作用、诊断结论或治疗建议；报告仅用于研究资料核对，整理当前数据集已有内容，不联网补充。

更多纯合成共享邻居边界案例见[共享邻居比较示例](examples/shared_neighbors/README.md)，其中演示多来源证据、关系方向差异、无共享邻居和同名查询歧义。报告明确提示两侧关系方向相同或不同，并继续分别保留两侧的关系与出处证据。

现有正式关系查询与共同依据核对可从上述单实体导出、`medgraph compare-entities` 和下方[关系来源对照](#关系来源对照)入手；本次排查与验证记录见[Issue #145 CI 与正式查询核对](docs/ci-repair-145.md)。查询不构成诊断或治疗建议，核对共同依据时仍应按每条关系的原方向检查来源、定位与原文，不把共享邻居视为相同结论。

### 关系来源对照

整理某条关系的出处时，可用 `compare-relation-sources` 按主语实体 ID、关系谓词和宾语实体 ID 对照来源。命令只接受图谱中已收录的实体 ID，不接受名称或别名；比较指定 JSONL 文件时，必须从同一文件查询并确认 ID，不能把内置目录的 ID 与 JSONL 输入混用。查询实体时显式传入 `--input`：

```bash
medgraph evidence-graph --input examples/evidence-graph/records.jsonl \
  --entity '补水提醒计划' --format markdown
```

从结果中确认主语“补水提醒计划”和宾语“头痛天数减少”的 ID 后，运行完整示例：

```bash
medgraph compare-relation-sources \
  entity:58d07f7fb45f9f68d46f "关联" entity:a6b26e22a2351837a67e \
  examples/evidence-graph/records.jsonl --output relation-sources.md
```

该样例报告列出两个虚构来源对同一关系的支持与反驳记录，并保留来源定位和原文片段。一般用法为 `medgraph compare-relation-sources 主语实体ID 谓词 宾语实体ID [JSONL] --output 报告.md`；省略 JSONL 时查询内置目录。报告只收录方向和谓词都完全匹配的关系，按来源 ID/版本分组列出关系极性、置信度、来源状态、定位及原文片段；未匹配到来源、缺少定位或未收录原文片段时会明确标示，不补造信息。实体 ID 不存在时命令会报错；实体存在但没有完全匹配的关系时报告会说明没有匹配记录。此对照仅用于医学文献整理和出处核查，不构成诊断、治疗或临床决策支持。

### 按来源查看关系

`source-relations` 按完整来源 ID 或标题片段查询该来源记录的全部关系，并保留关系方向、来源定位和原文片段。输入 JSONL 可通过位置参数或 `--input`（`-i`）指定，也支持 `--format markdown` 和 `--output`（`-o`）。指定 JSONL 时，来源查询必须来自同一文件；多匹配时仅列出候选来源，同一来源有多个版本时可用 `--source-version` 明确选择。`examples/source_relations/` 是纯合成演示数据，不构成医疗建议。

```bash
medgraph source-relations synthetic-hydration-source-a \
  --input examples/source_relations/records.jsonl \
  --format markdown \
  --output /tmp/source-a-relations.md
```

### 来源间关系比较

`compare-source-relations` 对照同一概念在两个明确指定来源中的全部直接关系；只比较指定来源，不把输入文件中其他来源的关系并入结果。通过 `--input` 指定 JSONL，`--format markdown` 选择 Markdown 报告，`--output` 写入报告文件。使用 `--first-source-version` 和 `--second-source-version` 分别明确两个来源版本；若来源有多个版本，应显式选择，避免把不同版本混在一起。

以下使用仅含来源甲、乙的纯合成样例比较“补水提醒计划”的全部直接关系。共同关系是“饮水更加规律”，甲独有关系是“头痛天数减少”，乙独有关系是“记录完成率提高”：

```bash
medgraph compare-source-relations "补水提醒计划" \
  synthetic-hydration-comparison-source-a \
  synthetic-hydration-comparison-source-b \
  --input examples/source_relation_compare/records.jsonl \
  --format markdown \
  --output source-relation-comparison.md \
  --first-source-version 1 \
  --second-source-version 1
```

概念必须能在指定输入中匹配；若查无匹配概念，命令应明确报告无匹配，不应臆造关系。可将概念替换为样例中不存在的名称以核对该状态：

```bash
medgraph compare-source-relations "仅用于无匹配状态验证的合成概念" \
  synthetic-hydration-comparison-source-a \
  synthetic-hydration-comparison-source-b \
  --input examples/source_relation_compare/records.jsonl \
  --format markdown \
  --output unmatched-concept.md \
  --first-source-version 1 \
  --second-source-version 1
```

样例及命令只整理指定本地 JSONL 中已有的关系，不联网补充信息；某来源未收录某关系不表示反驳、无效或缺乏证据。全部来源、摘录与置信度均为纯合成软件演示数据，不是真实医疗证据，不构成诊断、治疗或临床决策建议。正式样例仅包含甲、乙；离线冒烟脚本会另外在临时输入中加入第三来源，验证比较结果不会混入未选择来源。更多 fixture 结构与预期范围见[合成样例说明](examples/source_relation_compare/README.md)。

### 有向关系路径查询

安装项目后，可用 `medgraph relation-paths QUERY --max-hops N` 从一个起点实体查询最多 `N` 跳的有向关系路径。`QUERY` 可填写实体 ID、名称或别名；省略输入文件时查询内置医学图谱，也可通过 `--input`（`-i`）指定本地 JSONL 关系记录。查询只沿 `subject → object` 方向前进，并列出每条可达路径前缀。

在仓库根目录运行以下命令，从合成样例起点查询最多两跳的路径；默认以可读格式输出到终端：

```bash
medgraph relation-paths "虚构模块甲" \
  --input examples/relation_paths/records.jsonl \
  --max-hops 2
```

该样例会列出从“虚构模块甲”出发的三条一跳前缀，以及三条两跳前缀：两条分别经由“虚构模块乙”和“虚构模块丁”到“虚构结果丙”，另一条经由“虚构模块戊”到“虚构模块己”。如需保存 Markdown 报告，可使用 `--format markdown` 并指定输出文件：

```bash
medgraph relation-paths "虚构模块甲" \
  --input examples/relation_paths/records.jsonl \
  --max-hops 2 \
  --format markdown \
  --output relation-paths.md
```

`--max-hops` 设置路径最大跳数，必须为正整数，默认值为 `3`；每条关系计一跳。支持 `terminal`、`json` 和 `markdown` 三种格式，默认格式为 `terminal`；省略 `--output`（`-o`）时，结果输出到终端，指定后则写入文件。可重复传入 `--source 来源ID`，将查询限制在选定来源的关系记录中；重复指定时使用所选来源的并集。

各格式都会列出路径节点名称与 ID，并逐跳记录关系谓词、极性、置信度和出处。每跳的出处可包含来源 ID、版本、定位、字符范围及输入记录中的原文片段；缺失或无法唯一确认的来源会明确标记。路径由不同来源的关系串接而成时，每一跳仍单独标注其出处；这不表示任一来源单独报告了整条路径。样例仅为非医学的合成软件演示数据，不是真实医学证据，也不构成诊断、治疗或临床决策建议。

没有匹配到起点实体时，状态为 `no_match`；起点实体在最大跳数内没有可达的有向关系时，状态为 `no_relationships`。查询会保留匹配起点、最大跳数及状态说明。

一键冒烟脚本验证两条有向路径、逐跳出处和 Markdown 导出：

```bash
python scripts/smoke_medgraph_relation_paths.py
```

### 双端点概念路径查询

安装项目后，运行 `medgraph concept-path START END` 查询两个概念之间的有向关联路径。`START` 和 `END` 分别指定起点和终点，均可使用实体 ID、名称或别名；命令优先精确匹配 ID，其次对名称和别名规范化后精确匹配。路径只沿关系的 `subject → object` 方向前进，结果只包含最大跳数范围内跳数最少的路径；如果有多条并列最短路径，会全部列出。最短按关系条数（跳数）计算，不代表证据更强、关系成立或存在因果关系。省略输入文件时查询内置医学图谱。可把 JSONL 文件作为位置参数或通过 `--input`（`-i`）传入，使用 `-` 可从标准输入读取。

在仓库根目录运行以下命令，从合成样例查询“虚构模块甲”到“虚构结果丙”的路径，并在终端显示可读结果：

```bash
medgraph concept-path "虚构模块甲" "虚构结果丙" \
  --input examples/relation_paths/records.jsonl \
  --max-hops 3 \
  --format terminal
```

`--max-hops` 接受正整数，默认值为 `3`；每条关系计一跳，它是搜索上限而不是要求路径必须达到的长度。样例中可达的三跳路线会被忽略，因为另有两条两跳路线；输出应是经由“虚构模块乙”和“虚构模块丁”的两条并列最短路径，而不是置信度最高路径或所有上限内路径。支持 `terminal`、`json` 和 `markdown` 格式，默认格式为 `json`；`terminal` 适合直接查看，`--output`（`-o`）可将结果写入指定文件，省略时输出到终端。终端逐跳显示 Claim ID、关系方向与谓词、极性、置信度、出处解析状态、来源 ID 与版本、定位、字符范围和输入中已有的原文片段；JSON 和 Markdown 保留相同的逐跳证据细节。已匹配来源时标为 `resolved`，找不到对应来源记录时标为 `missing`，同一来源 ID 有多个版本且无法确定所引版本时标为 `ambiguous`。

起点或终点没找到匹配实体时，状态为 `no_match`；同一个名称或别名匹配多个实体时，状态为 `ambiguous`，并列出候选 ID，选定 ID 后可重新查询。两个端点均已确定但在当前输入、来源范围和最大跳数内不可达时，状态为 `no_path`；这不表示更大的跳数、其他来源或其他数据中也不存在路径。用 `--source` 限定时，只在所选来源记录的关系中搜索；重复指定多个来源 ID 表示来源并集。每跳出处分别标注，路径可能串接不同来源的边，不代表任一来源单独记录了整条路径。缺少原文片段时，Markdown 显示“原文片段：未提供出处”，JSON 保留空字符串。所有路径只展示输入关系之间的关联，不证明因果、疗效或任何医学结论，也不构成诊断、治疗或临床决策建议。

参数错误和查询状态均提供中文提示。例如，`--max-hops 0` 会提示“`--max-hops` 必须为正整数”，空白起点或终点会提示“起点查询和终点查询均不能为空”；重复提供位置输入文件和 `--input` 会提示只能指定一次。未匹配实体、实体歧义、未知来源及无路径会分别报告对应状态，不会静默改为其他实体或全库查询。

一键冒烟脚本通过 Python 模块入口和安装后的 `medgraph` 命令验证直接路径、两跳路径、反向不可达和缺少出处文本的报告。

```bash
python scripts/smoke_medgraph_concept_path.py
```

### 按来源限定双端点概念路径

此功能面向整理文献关系、核对出处并追踪概念间关系链的研究者。概念路径可能由多条关系记录串接而成；若不限定来源，路径可以把不同文献分别记录的边接在一起，看起来像一条完整链路，但这不表示任何一篇文献单独报告了整条路径。用 `--source` 指定完整来源 ID，可只在该来源记录的关系中搜索；重复指定多个 `--source` 时按来源并集搜索（任一所选来源中的边都可参与路径），不是要求每篇所选来源都包含整条路径。路径在所选范围内仍只返回跳数最少的所有并列路线；来源范围变化可能改变哪些路径最短。省略 `--source` 不做来源筛选：指定 `--input` 时使用该 JSONL 中的全部来源，不指定 `--input` 时使用内置图谱中的全部来源。

以下仓库样例仅含两条完全虚构的非医学演示关系：来源甲记录“虚构起点甲 → 虚构中继乙”，来源乙记录“虚构中继乙 → 虚构终点丙”。在仓库根目录运行，单独限定来源甲应无路径；重复指定来源甲和乙则会得到两跳路径；省略来源参数时也会在整个 JSONL 中找到该路径：

```bash
medgraph concept-path '虚构起点甲' '虚构终点丙' \
  --input examples/source_scoped_paths/records.jsonl \
  --source synthetic-path-source-a \
  --format markdown

medgraph concept-path '虚构起点甲' '虚构终点丙' \
  --input examples/source_scoped_paths/records.jsonl \
  --source synthetic-path-source-a \
  --source synthetic-path-source-b \
  --format markdown

medgraph concept-path '虚构起点甲' '虚构终点丙' \
  --input examples/source_scoped_paths/records.jsonl \
  --format markdown
```

该样例的合成数据不表达医学含义，路径结果仅用于展示关系筛选与出处追踪，不证明因果关系、疗效或任何医疗结论，也不构成诊断、治疗或临床决策建议。更多样例背景见 [`examples/source_scoped_paths/README.md`](examples/source_scoped_paths/README.md)。

### JSONL 输入格式

输入为 UTF-8 文本，每个非空行是一个完整 JSON 对象，代表一条带出处的关系。下面是一行最小示例。

```jsonl
{"source_id":"synthetic-note","source_version":"1","text":"虚构记录中，提醒方案与记录结果相关。","subject":"提醒方案","predicate":"相关","object":"记录结果","polarity":"supports","confidence":0.7}
```

| 必填字段 | 含义 |
| --- | --- |
| `source_id`、`source_version` | 来源标识和版本，均为非空字符串 |
| `text` | 用于核对出处的原文文本 |
| `subject`、`predicate`、`object` | 关系主体、关系名称和客体，均为非空字符串 |
| `polarity` | `supports`、`refutes` 或 `uncertain`，分别表示支持、反驳或不确定 |
| `confidence` | `0` 到 `1` 的数值，保留输入记录的置信度标注 |

可选字段包括来源地址 `locator`、来源信息对象 `metadata`，以及用于明确合并同一实体的 `subject_identity` 和 `object_identity`。`start`、`end` 可指定 `text` 内从零开始、包含起点且不含终点的字符范围，省略时使用完整文本。

仓库样例包含支持和反驳同一关系的记录，以及用于观察第二层展开的关联关系。可直接使用样例文件导出资料，以下命令会保留产物并打印输出目录。

```bash
evidence_graph_output_dir="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-evidence-graph.XXXXXX")"
evidence-graph --input examples/evidence-graph/records.jsonl \
  --entity "补水提醒计划" --depth 2 \
  --format html --output "$evidence_graph_output_dir/evidence-graph.html"
evidence-graph --input examples/evidence-graph/records.jsonl \
  --entity "补水提醒计划" --depth 2 \
  --format json --output "$evidence_graph_output_dir/evidence-graph.json"
evidence-graph --input examples/evidence-graph/records.jsonl \
  --entity "补水提醒计划" --depth 1 \
  --format markdown --output "$evidence_graph_output_dir/evidence-graph.md"
evidence-graph --input examples/evidence-graph/records.jsonl \
  --entity "补水提醒计划" --depth 2 \
  --format mermaid --output "$evidence_graph_output_dir/evidence-graph.mmd"
evidence-graph --input examples/evidence-graph/records.jsonl \
  --entity "补水提醒计划" --depth 2 \
  --format graphml --output "$evidence_graph_output_dir/evidence-graph.graphml"
printf '%s\n' "$evidence_graph_output_dir"
```

### 导出与来源核对

| 输出目录中的文件 | 内容与使用方法 |
| --- | --- |
| `evidence-graph.html` | 在浏览器直接打开，离线查看交互图谱，数据、样式和脚本均包含在单个文件中 |
| `evidence-graph.json` | 结构化查询结果，含节点、关系、来源、诊断信息和查询状态 |
| `evidence-graph.md` | 可在 Markdown 查看器中阅读的报告，列出匹配实体、节点层数、关系方向、极性、置信度，以及每条关系的来源 ID/版本、解析状态、定位、原文摘录和字符范围；来源元数据存在时也会列出 |
| `evidence-graph.mmd` | Mermaid 图谱源码，可用于支持 Mermaid 的文档或编辑器 |
| `evidence-graph.graphml` | UTF-8 GraphML 网络文件，节点的 `entity_id` 和边的 `claim_id` 保留原始 ID，XML ID 必要时作确定性映射；同时保留有向关系、谓词、极性、置信度、出处 JSON 数组和图级查询状态；出处数组中的每项包含来源 ID/版本、定位、原文片段、字符范围、元数据和解析状态 |

打开 HTML 后，点击节点查看实体详情和相连关系，选择关系查看原始方向、支持/反驳/不确定标记及置信度。HTML 和 Markdown 均保留来源 ID、版本、定位、原文摘录和字符范围，便于对照来源逐条核查。Markdown 对未解析出处显示“未匹配到来源记录”或“同一来源标识对应多个版本，无法确定”；缺少版本时显示“版本未确定”，缺少定位或原文片段时明确标注“未收录”，不会补造出处信息。来源匹配状态只说明是否匹配到图谱中的来源记录，不代表链接可访问、本地文件存在或内容已通过真实性核验。样例中的相对来源路径以仓库根目录为起点。JSON 的 `status` 为 `ok`、`no_match` 或 `no_relationships`，分别表示找到关系、未匹配实体或实体没有可展开的关系。

### 使用限制

- 图谱只整理输入记录中已有的关系，支持与反驳记录会同时保留，需结合原文核对含义和适用范围。
- 实体标签会做 Unicode、大小写和空白规范化。已有别名来自输入数据或内置目录，其他医学同义词需通过显式实体标识对齐。
- 层数表示图上的关系距离。输入中的关联和置信度保留原始标注，内置图谱的置信度表示目录关联权重或显式目录、规则成员关系。医学判断需由专业人员结合实际情况完成。
- 内置图谱只覆盖随仓库发布的表型词表、疾病与表型关联、推荐检查、指南关联、专科目录中的相应记录，以及部分药物相互作用和疾病禁忌规则；它不是完整医学知识库，不涵盖全部疾病、药物、专科或指南，也不会自动联网检索论文或更新资料。其他论文或指南关系需先整理成 JSONL 再导入。
- 内置图谱中每条关系的证据文本是仓库目录记录或安全规则的规范化 JSON 快照，并不等同于原始论文或指南全文。记录可能只保存原始出处名称、年份或链接等部分元数据；未收录的链接、章节、页码和原文不会由导出器推测补齐。使用时需核对目录版本、实际原始来源和发布日期，真实指南资料的更新需手动维护。

样例来源和记录说明见[证据图谱示例](examples/evidence-graph/README.md)。

## 从个人用药清单整理服药时间表

在患者详情打开“个人用药清单”，找到一条当前用药记录并点击“加入每日时间表”。系统会把该记录的药名和剂量带入“按医嘱记录服药情况”中的服药计划表单，并保留原记录中的频次和备注，供查看及打印。根据医嘱，在表单中填写每天的一个或多个具体服药时间（24 小时制，例如 `08:00, 12:00, 20:00`）和计划起止日期，再保存“服药计划”。频次文字不会被转换成具体时间；请先核对药名、剂量和时间。

保存后可在“已保存计划”中重新编辑安排。选择患者和日期，点击“打印最近七天”，即可按日期和计划时间生成一周打印视图，列出药品名称、剂量、原记录频次及用药备注，并保留每次状态与备注。可使用浏览器打印或另存为 PDF。安排保存在本机 SQLite 文件 `~/.local/share/medgraph-agent/medication-checklist.sqlite3`；可通过 `MEDGRAPH_MEDICATION_CHECKLIST_DB` 更改该文件位置。个人用药原记录仍保存在 `~/.local/share/medgraph-agent/medication-list.sqlite3`，可通过 `MEDGRAPH_MEDICATION_LIST_DB` 更改。

该功能把个人用药信息整理成便于日常核对的时间表，不会自动更改个人用药记录或医疗处方，也不会推荐或补全用法、剂量。具体服用安排请以医嘱为准。

## 每日服药计划

在患者详情打开“服药清单”，选择患者和查看日期后新增计划，填写药品名称、每天固定的一个或多个服用时间，以及计划起止日期；页面还可填写剂量原文并关联已有医嘱来源。选择计划可编辑已保存的信息；计划暂不再适用时可停用，需要继续记录时可恢复。停用后的计划不会在其生效截止日期之后生成每日安排。

选择查看日期并点击“查看当天清单”，页面会按计划周期列出当天各个服用时间。可为每项保存完成状态、实际服用时间和备注，也可再次保存以更正。清单只显示所选日期内生效的计划及其记录；没有填写状态的项目显示为“未记录”，不表示漏服。

使用“打印当天清单”查看并打印所选日期，或使用“打印最近七天”打印以所选日期为结束日的连续七天记录；打印页面可通过浏览器打印或另存为 PDF。打印内容列出药品、计划时间、完成状态、实际服用时间及备注。请与医务人员核对计划和记录。本功能只保存用户输入，不推荐药物、不计算或调整剂量、不评价治疗效果，也不提供诊断或用药建议。

## 个人用药清单

在患者详情打开“个人用药清单”，填写药品名称、本人实际使用的用法、开始日期、可选的停用日期和个人备注，再保存记录。每位患者的记录分开保存，关闭并重新启动工作台后仍可查看。选择记录可编辑，包括更正开始或停用日期；也可使用“停用”操作结束当前记录。停用时若未填写停用日期，系统会记录当天日期。停用后的记录保留在历史用药中，供就诊时核对。

清单分别显示当前用药和历史用药。就诊前点击“打印就诊携带页”打开打印页面，再使用浏览器打印或另存为 PDF。打印版包含记录中的药品名称、用法、开始与停用日期、备注和状态，并标明生成日期。请在就诊时与医护人员核对；此功能只整理用户录入的信息，不进行诊断，也不提供用药建议。

## 家庭血压日记

启动工作台后，选择虚构患者进入患者详情，在个人记录中打开家庭血压日记。填写实际测量日期和时间、收缩压、舒张压、脉搏及备注后保存，同一天可录入多次测量。血压单位固定为 `mmHg`，脉搏单位固定为 `次/分`。记录列表可直接编辑和删除，修改后会同步更新当天统计与趋势。

设置开始和结束日期后查看该范围的趋势、每日测量次数及算术均值。均值由当天实际保存的各次测量计算，点击图点可以核对当天原始读数和备注。缺测日期的次数为 0，数值和趋势保持空白，图线颜色只用于区分收缩压、舒张压与脉搏。

就诊前选好日期范围，打开打印预览或下载 CSV。打印页包含每日趋势、测量次数、均值和带实际测量时间的原始记录；CSV 在列名中保留 `mmHg`、`次/分`，并保留缺测日期的空值。可使用浏览器打印或另存为 PDF。

读数按患者单独保存在本机 SQLite 文件 `~/.local/share/medgraph-agent/blood-pressure.sqlite3`，重新打开工作台后仍可查看。设置 `MEDGRAPH_BLOOD_PRESSURE_DB` 可更改保存位置。此功能用于整理家庭测量情况、帮助就诊沟通，范围为手工记录、查看、打印和导出。诊断及用药调整由医护人员处理。

## 个人健康指标趋势

在工作台顶部打开“个人指标趋势”，选择患者，在“个人记录”中填写指标名称、记录日期、数值、单位和备注后保存。需要更正时，可在记录明细中选择“编辑”。选择要查看的指标并设置开始和结束日期，再点“查看趋势”；页面会显示对应趋势图和筛选范围内的明细。就诊前点击“打印当前指标”，打印页保留每条记录的日期和单位，可使用浏览器打印或另存为 PDF。

## 个人就诊时间线

启动工作台并打开患者详情，在“就诊时间线”的“我的就诊、检查和治疗记录”区域选择患者。新增记录时填写日期、记录类型和主要问题；医疗机构、科室、补充记录和个人备注可按需填写。保存后，记录会按日期分组显示，选择“查看详情”可回看完整内容；选择“编辑”可修改记录，选择“删除”可移除记录。按记录类型筛选可缩小列表范围。

创建或编辑记录时，可从同一患者已有的个人用药清单和就诊提问单中选择一项或多项关联。点击“打印个人就诊历史”会打开所选患者的打印摘要，可使用浏览器打印或另存为 PDF。摘要包含该患者的个人就诊记录及明确关联的清单内容，只整理用户录入的信息，不生成诊断、剂量或治疗建议。

记录保存在本机 SQLite 数据库 `~/.local/share/medgraph-agent/visit-timeline.sqlite3`，关闭并重新启动工作台后仍可查看。如需更改位置，可在启动前设置 `MEDGRAPH_VISIT_TIMELINE_DB` 环境变量。

工作台“就诊时间线”中还可按日期范围和来源类型查看已保存的提问单、检验、用药及症状日记记录，并选择条目打印。该汇总与患者详情中的个人就诊记录互补，分别用于回看已有健康资料和维护自己的就诊经历。

## 健康时间线

在本地工作台打开患者详情并选择患者，进入“健康时间线”查看按日期排列的个人健康记录和就诊事件。每条记录会标明日期、记录类型、来源和摘要。设置开始与结束日期、选择记录类型后即可缩小列表；选择来源链接可直接打开原始记录核对上下文。需要准备就诊资料时，可从时间线选择记录并加入“个人记录就诊摘要”，再按该页面流程预览、补充个人备注或打印。

时间线只汇集现有记录，不根据记录内容作诊断推断、不补造缺失信息，也不替代医护人员的判断。就诊摘要仅整理用户选择的内容，仍保留来源以便核对。

## 就诊前问题清单

在患者详情选择患者后，进入“就诊提问单”，填写就诊日期和本次就诊主题并新建提问单。逐条输入想咨询医生的问题，同时填写问题主题（例如“症状”“检查结果”或“用药”）；需要携带个人记录时，可从“关联已有记录（可选）”中选择个人用药、家庭血压或健康指标记录作为背景；化验结果可从趋势记录中的“围绕此记录提问”快捷入口关联。保存后可修改问题内容和主题、删除问题，或调整同一主题内的顺序。每项问题均可分别标记“已携带”和“已与医生沟通”。

就诊前点“打印提问单”预览清单，问题按主题分组，主题内沿用已整理的顺序，并分别显示“已携带”或“待携带”及“已沟通”或“待沟通”状态；关联记录的摘要和来源链接也会随问题显示。也可下载离线 HTML，再使用浏览器打印或另存为 PDF。每位患者的提问单会单独保存在本机，重启工作台后仍可重新打开。默认文件为 `~/.local/share/medgraph-agent/visit-question-lists.json`；设置 `MEDGRAPH_VISIT_QUESTION_LISTS_PATH` 可更改保存位置。

### 首次就诊记录与下次复诊

首次就诊前建立提问单；就诊后在每个问题的“本人记录的医生答复”中写下自己记录的答复，并分别更新“已携带”“已与医生沟通”和“已解决”状态。准备较晚日期的复诊提问单时，可从该患者先前日期中尚未解决的问题里选择要继续讨论的项目；新清单会保留原问题主题、本人记录的答复和问题沿袭关系，未选择的问题也仍可在之后的复诊中选择。已解决的问题不会作为未解决项再次推荐。答复和状态都是用户的个人记录，不代表系统核实了医疗事实，也不构成医疗建议。

端到端虚构示例、首诊样例数据和可复制的 API 命令见 [`examples/visit_followup/README.md`](examples/visit_followup/README.md)。启动本地工作台后可在真实浏览器中体验；也可从仓库根目录运行复诊流程的真实 Chromium 验收脚本，验证未解决问题筛选、选择延续问题、答复与状态保存及打印预览：

```bash
python3 scripts/smoke_visit_followup.py
```

首次运行前在仓库根目录安装项目依赖：`python3 -m pip install -e .`。验收脚本还需要 Node.js 和 Chromium；如浏览器不在默认路径，可设置 `CHROME_BIN`。脚本使用虚构患者和临时目录，结束后会清理。

## 就诊资料包

准备就诊时，在工作台选择示例患者（例如林岚）并打开患者详情，点击“准备就诊资料”。选择就诊记录的起止日期，再勾选需要携带的个人用药和待问问题，提交后查看打印预览。预览按“近期记录”“当前用药”“问题清单”分区，并注明资料生成日期；打印前可以逐条取消不需要的内容。就诊记录旁的详情链接可返回对应原始记录，便于核对上下文。确认后使用浏览器打印，或在打印对话框中选择另存为 PDF。

资料包只汇集患者已有记录和用户整理的问题，不补写未记录信息，也不生成诊断或用药建议。打印前请核对所选内容与原始记录。

## 个人记录就诊摘要

在本地工作台进入患者详情，先在上方“我的就诊、检查和治疗记录”中选择当前患者，再展开“整理个人记录为就诊摘要”。设置开始和结束日期，点击“载入个人记录”。页面按个人就诊 / 提问单、检查、治疗、检验、用药和症状日记等类型列出日期范围内的记录，并显示每条记录的标题、日期、来源和摘要。载入后范围内的记录默认选中；取消不需要携带的条目后，点击“生成就诊摘要”。

预览按日期整理所选内容，并为每条摘要保留记录日期、来源和可供核对的来源原文。每个分区都有“本人补充（单独标示）”文本框；补充只属于本次摘要，不会覆盖原始记录。症状日记的来源会明确标为“本人自述”。例如，摘要可分别呈现“2026-12-01，头痛，持续 30 分钟，影响程度 4/10（本人自述）”和“2026-12-03，眼科复诊，补充记录：医生告知……”，并保留各自的日期与来源。系统整理用户录入的内容，不核验诊断出具者，也不会将自述转换成医生诊断。

点击“下载 Markdown”可保存文本版，点击“预览 / 打印”可在独立页面检查摘要，再使用浏览器打印或另存为 PDF。摘要仅整理用户选定的记录，不推断诊断或修改用药内容。

`medgraph visit-summary` 命令也支持从 JSON 病历工作区创建和导出摘要，这是单独的命令行流程。记录格式与完整 CLI 示例见[就诊摘要文档](docs/visit-summary.md)。

```bash
medgraph visit-summary list --workspace medgraph_agent/visit_summary/fixtures/riley
medgraph visit-summary create --workspace medgraph_agent/visit_summary/fixtures/riley \
  --start-date 2024-10-10 --end-date 2024-10-13 \
  --output visit-summary.json
medgraph visit-summary edit visit-summary.json \
  --section reason_for_visit --text "复核持续的视物模糊。"
medgraph visit-summary export visit-summary.json --format html --output visit-summary.html
```

## 冒烟验证

家庭血压日记使用合成患者记录验证跨日录入、编辑、删除、每日均值、缺测日期、日期范围、患者隔离、重新打开后的持久化，以及打印和 CSV 导出的时间与单位。

```bash
python3 -m pytest -q tests/test_blood_pressure_diary_web.py
```

就诊资料包的浏览器冒烟脚本会启动真实工作台，选择仓库中的虚构患者林岚，并从 `medgraph_agent/medication_timeline/demo.json` 读取她的阿司匹林示例记录及原始引用。脚本将引用写入临时个人就诊记录和用药记录，另建仅用于烟测的问题清单；浏览器实际完成条目选择、预览、取消单条记录、打开原始详情，并生成有效 PDF：

```bash
node scripts/smoke_visit_pack_browser.mjs
```

该脚本需要 Chromium；如浏览器不在默认路径，可设置 `CHROME_BIN`。新增的个人记录、用药和问题均保存在临时目录，脚本结束后会清理。

验证记录（2026-12-10）：Chromium 159.0.8154.6、患者 `demo-linlan`，全流程通过；打印得到 195,918 字节的有效 PDF。

症状日记冒烟脚本会启动真实 FastAPI 服务，使用临时数据库完成记录新增、修改、删除、日期与症状筛选、趋势核对、患者隔离、重启持久化、打印页和 CSV 导出验证：

```bash
python scripts/smoke-symptom-diary.py
```

用药时间线也有独立冒烟脚本：

```bash
python scripts/smoke_medication_timeline.py
```

个人用药清单的 Python 冒烟脚本会启动真实工作台，通过 HTTP 接口验证当前和历史用药记录的新增、日期与备注保存、重启后重新读取、编辑、停用及打印清单内容：

```bash
python scripts/smoke_medication_list.py
```

就诊时间线冒烟脚本会启动真实工作台，使用虚构数据验证多条不同日期的个人就诊记录、编辑、日期排序、关联资料和打印摘要内容。个人记录在应用重建后的持久化由 `tests/test_visit_timeline_personal_web.py` 验证：

```bash
python3 scripts/smoke_visit_timeline.py
```

如需在真实 Chromium 浏览器中实测就诊时间线，并从患者详情中的个人记录选择日期范围、生成摘要、编辑备注和检查打印预览，可运行：

```bash
node scripts/smoke_visit_timeline_browser.mjs
```

该浏览器脚本需要 Chromium；如浏览器不在默认路径，可设置 `CHROME_BIN` 指向可执行文件。

脚本只使用仓库内的合成患者和临时目录，不会访问生产服务或真实患者资料。

就诊准备清单的冒烟脚本会启动真实工作台服务，通过 HTTP 入口创建和编辑提问单、关联已有个人记录、分别更新携带与沟通状态，并检查打印预览内容和重启后的记录恢复：

```bash
python3 scripts/smoke_appointment_questions.py
```

如需验证真实页面操作，可运行 Chromium 浏览器冒烟脚本。它会使用仓库中的虚构患者和 `HGB-002` 示例检验记录，从页面选取问题、分别标记“已携带”和“已与医生沟通”，并逐题核对打印预览中的问题、对应状态及检验结果摘要，然后生成 PDF：

```bash
node scripts/smoke_appointment_questions_browser.mjs
```

该脚本需要 Chromium；如浏览器不在默认路径，可设置 `CHROME_BIN`。工作台数据写入临时目录，脚本结束后会清理。

化验指标趋势示例会实际启动工作台，逐条核对趋势记录与报告来源，并检查不同单位、参考范围、定性结果及缺失值；同一脚本也会确认就诊摘要接口仍可打开：

```bash
python3 scripts/smoke_lab_result_trends.py
```

个人健康指标趋势的浏览器冒烟脚本会在真实页面中新增虚构记录，按指标和日期筛选、查看趋势，再打开打印页核对日期与单位：

```bash
node scripts/smoke_health_metric_trends.mjs
```

患者详情中原有的用药时间线可用以下脚本单独实测：

```bash
python3 scripts/smoke_medication_timeline.py
```

每日服药计划的 Python 冒烟脚本会启动真实工作台，使用虚构患者和临时数据库检查新增计划、按日期筛选、完成状态保存、当天打印页，以及计划编辑和停用：

```bash
python3 scripts/smoke_medication_checklist.py
```

服药时间表的实跑冒烟脚本会启动真实工作台，从个人用药记录生成计划，验证每日时间安排可保存和编辑，并核对最近七天打印视图中的日期、药名、剂量及备注：

```bash
python3 scripts/smoke_medication_schedule.py
```

Node 冒烟脚本会在真实 Chromium 浏览器中操作工作台界面，验证新增和保存、重启服务后重新打开、编辑、删除、简体中文打印摘要及 PDF 生成：

```bash
node scripts/smoke_medication_list.mjs
```

两个脚本均使用仓库中的虚构患者、合成药品内容和临时 SQLite 数据库；Node 脚本需要可用的 Chromium，也可通过 `CHROME_BIN` 指定浏览器路径。它会在结束时清理临时数据。

## 其他离线演示

```bash
medgraph demo --case acute_glaucoma --json
medgraph validate-kg
medgraph benchmark --suite clinical_300
```

通过 `medgraph --help` 和 `medgraph serve --help` 查看帮助。服务端 API 文档在启动后访问 <http://127.0.0.1:8000/docs>。
冒烟脚本均使用虚构数据和临时目录。更多症状日记示例见 [`examples/symptom_diary/README.md`](examples/symptom_diary/README.md)。

## 测试与代码检查

```bash
python -m ruff check .
python -m pytest -q
python scripts/smoke_medgraph_concept_path.py
python scripts/smoke-symptom-diary.py
```

概念路径冒烟脚本会调用已安装的 `medgraph` 命令，核对医学概念之间的路径方向、关系和出处，并检查 Markdown 导出内容。GitHub Actions 会在 Python 3.10、3.11 和 3.12 上运行 Ruff、知识图谱校验、测试、离线基准及工作台健康检查。

Issue #145 的历史失败、本地命令退出码与尚未完成的检查分别记录在 [CI 与正式查询核对](docs/ci-repair-145.md)中；本地通过或既有提交的远端绿灯不代表本次改动已通过全部 CI。

## 数据与安全边界

症状日记只保存用户输入的原始观察；影响程度明确标为用户自述。它不会把日记自动写入已核对的医疗结论，也不会推断诊断或提供自行调整用药的建议。症状日记与用药时间线、化验趋势各自独立。

用药时间线只整理原始记录中明确出现的药名、剂量、频次、开始或停止文字；它不会根据下一次就诊、药品常识或日期间隔猜测停药时间。人工核对备注与病历来源分开存储，导出时同时标明来源链接，方便逐条复核。

个人用药清单只保存用户录入的药品名称、用法、开始日期、停用日期和备注，并区分当前与历史记录。通过“停用”结束记录时，如未填写停用日期，应用会记录当天日期。打印版保留用户输入及记录状态，注明生成日期，不会根据药名推断或补全用药信息，也不会生成诊断或用药建议。请在就诊时与医护人员核对。

每日服药计划、由个人用药记录整理出的时间表和清单只保存用户输入的计划、状态与备注。应用不会根据药品名称或原记录频次推断用法和服药时间，不推荐药物，不计算、补全或调整剂量，不把“未记录”推断为未服药，也不评价治疗效果或提供诊断、用药建议。整理时间表不会改动原有个人用药记录或医疗处方。请在就诊时和医务人员核对记录及医嘱来源。

化验趋势只呈现已有记录，不做单位换算，不插补未记录的数值，也不生成诊断或治疗建议。每行记录和导出清单保留采样日期、检验指标、检验结果、单位、参考范围、来源报告和来源记录。

项目内置的安全规则用于演示病历质控，不能替代医务人员审核。请勿把真实患者信息提交到公开仓库或未授权环境。

## 开源协议

本项目采用 [MIT License](LICENSE) 授权。
