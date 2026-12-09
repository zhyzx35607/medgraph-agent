# MedGraph-Agent

MedGraph-Agent 是一个离线优先、可追溯的临床记录整理与知识图谱演示工具。它包含表型标准化、知识图谱推理、信息增益追问、循证资料检索、病历质控，以及个人用药清单、用药时间线、症状日记和家族史。个人用药清单可将用户录入的信息整理成就诊时可打印的摘要。仓库中的患者、病历与指南示例均为虚构或教学材料。本项目仅用于科研、教学和软件验证，不构成诊断、处方或医疗建议。

## 功能亮点

- **症状日记**：在患者详情中按日期记录症状、发生时间、持续分钟数、用户自述影响程度（0–10）和补充说明；同一天可记录多个症状和多次发作。可以新增、编辑或删除记录，按症状及日期范围查看趋势和原始记录，并选择日期范围打印或导出 CSV。趋势分数是用户自述，不是临床测量，也不会自动写入已核对的医疗结论或生成诊断、用药建议。
- **用药时间线**：在患者详情中选择患者和日期范围，按时间查看原始记录中的药名、剂量、频次、开始或停止记录；原文引用和来源链接可直接打开。原始记录没有停止日期时显示“未记录”，系统不会推断停药时间。
- **手动服药清单**：患者可按已有医嘱填写药名、剂量原文、每天固定服药时间和起止日期，并可关联已有医嘱来源。工作台显示当天各次计划，用户可标记“已服”或“跳过”，保留实际服用时间和备注，也可更正记录。最近七天的打印页按日期列出计划、剂量原文、状态和来源；“未记录”会单独显示，不会被当作漏服。
- **个人用药清单**：在工作台“个人用药”中按患者整理当前使用的药品名称、剂量、频次和备注，可新增、编辑、停用并查看记录。可生成简体中文打印摘要，注明信息由用户录入并显示更新时间，供就诊时与医护人员核对。
- **化验指标趋势**：在患者详情中手动录入检验结果，或先预览 CSV 再确认导入；可按需明确合并同义项目名称。搜索项目、筛选日期后查看历次结果，数值趋势按单位分开展示，定性结果与缺失值保留在记录表中。每次记录保留自己的单位、原报告参考范围和来源，可编辑记录、打开来源报告，并打印或导出当前项目的中文明细。
- **核对与导出**：按药名筛选，为并列记录保存人工核对备注。备注单独保存，不会修改病历原文；可导出包含来源链接的中文用药清单，并重新打开确认备注仍在。
- **可解释推理**：从表型抽取到知识图谱评分、信息增益追问、证据检索和 EMR 质控，每一步都保留来源与结构化结果。
- **本地工作台**：FastAPI 服务提供患者详情、治疗记录、症状日记、家族史、证据表和报告术语解释等入口；无需外部模型或密钥即可运行。

## 安装

需要 Python 3.10 或更高版本：

```bash
git clone https://github.com/zhyzx35607/medgraph-agent.git
cd medgraph-agent
python -m pip install -e ".[dev]"
```

也可以把虚拟环境放在临时目录：

```bash
python -m venv "${TMPDIR:-/tmp}/venv/medgraph-agent"
"${TMPDIR:-/tmp}/venv/medgraph-agent/bin/pip" install -e ".[dev]"
```

## 一键启动

安装后启动本地工作台：

```bash
medgraph serve --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000/>，选择虚构患者（例如林岚）进入患者详情。可在“症状日记”录入、编辑和筛选记录；填写影响程度时，页面会说明 0 表示无影响、10 表示影响极大，留空表示未评分。就诊前选择日期范围，可打印原始记录或下载 CSV。日记保存在本机 SQLite 文件 `~/.local/share/medgraph-agent/symptom-diary.sqlite3`；如需更改位置，可在启动前设置 `MEDGRAPH_SYMPTOM_DIARY_DB` 环境变量。

患者详情中的“服药清单”用于记录患者根据医嘱安排的计划和实际执行情况。具体填写与打印步骤见下方[手动服药清单](#手动服药清单)。

工作台顶部的“个人用药”用于整理当前使用的药品名称、剂量、频次和备注。每位患者的记录会保存在本机 SQLite 文件 `~/.local/share/medgraph-agent/medication-list.sqlite3`；如需更改位置，可在启动前设置 `MEDGRAPH_MEDICATION_LIST_DB` 环境变量。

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
```

运行内置演示、校验知识图谱，或整理本地治疗记录：

```bash
medgraph demo --case acute_glaucoma --json
medgraph validate-kg
medgraph timeline docs/sample-treatment-note.txt
medgraph timeline docs/sample-treatment-note.txt --format csv --output timeline.csv
```

## 手动服药清单

在患者详情打开“服药清单”，按已有医嘱新增计划：填写药名、剂量原文、每天固定的一个或多个时间，以及计划起止日期；如患者的原始记录中已有对应医嘱来源，可一并关联。请照录医嘱，不要用本功能推算或改写剂量。

每天查看当天清单，为每个时间点选择“已服”或“跳过”；“已服”会记录实际时间，也可补充备注。尚未操作的时间点显示“未记录”，可之后补记或更正错误状态。每个计划按所填日期范围出现，清单只反映用户记录的情况。

就诊前打开打印入口，可预览最近七个自然日（含所选结束日）的按日记录，再使用浏览器打印或另存为 PDF。打印页保留剂量原文和已关联的来源，并分别标明“已服”“跳过”与“未记录”；“未记录”仅表示没有填写记录，不代表未服药。请把打印记录交由医务人员与医嘱核对。服药安排以医嘱为准；本功能不推荐药物、不计算或调整剂量，也不评价治疗效果。

## 个人用药清单

在工作台顶部打开“个人用药”并选择患者；选择患者后会自动载入该患者的记录，也可点“查看记录”重新读取。填写药品名称、剂量、频次和备注后，选择“保存记录”。在记录卡片中选择“编辑”可修改记录，保存按钮会显示为“保存修改”；不再使用的项目可选择“停用”。每位患者的记录分开保存在本机，关闭并重新启动工作台后仍可再次查看。停用记录会保留并标记为已停用，便于查看和核对。

就诊前选择“打印就诊用药摘要”打开打印页面，再使用浏览器打印或另存为 PDF。摘要只列出当前使用项目的药品名称、剂量、频次和备注，并注明这些信息由用户录入、显示更新时间；已停用项目仍保留在记录列表中，不会列入当前用药摘要。请与医护人员核对记录；此功能只整理输入的信息，不进行诊断，也不提供用药建议。

## 就诊摘要

工作台的“就诊摘要”可载入虚构示例或上传 JSON 病历，按日期选择病程、检验和用药记录。每条摘要事实保留来源和日期，手工补充内容单独标记；支持导出 Markdown 和适合打印的 HTML。记录格式和完整 CLI 流程见[就诊摘要文档](docs/visit-summary.md)。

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

症状日记冒烟脚本会启动真实 FastAPI 服务，使用临时数据库完成记录新增、修改、删除、日期与症状筛选、趋势核对、患者隔离、重启持久化、打印页和 CSV 导出验证：

```bash
python scripts/smoke-symptom-diary.py
```

用药时间线也有独立冒烟脚本：

```bash
python scripts/smoke_medication_timeline.py
```

个人用药清单的 Python 冒烟脚本会启动真实工作台，通过 HTTP 接口验证用药记录新增、重启后重新读取、编辑、停用及打印摘要内容：

```bash
python scripts/smoke_medication_list.py
```

脚本只使用仓库内的合成患者和临时目录，不会访问生产服务或真实患者资料。

化验指标趋势示例会实际启动工作台，逐条核对趋势记录与报告来源，并检查不同单位、参考范围、定性结果及缺失值；同一脚本也会确认就诊摘要接口仍可打开：

```bash
python3 scripts/smoke_lab_result_trends.py
```

患者详情中原有的用药时间线可用以下脚本单独实测：

```bash
python3 scripts/smoke_medication_timeline.py
```

服药清单会在患者详情中单独保存计划和逐次记录，打印预览覆盖七天并支持更正后重新查看；相关页面使用虚构患者与临时数据库验证。

Node 冒烟脚本会在真实 Chromium 浏览器中操作工作台界面，验证新增和保存、重启服务后重新打开、查看记录、简体中文打印摘要及 PDF 生成：

```bash
node scripts/smoke_medication_list.mjs
```

两个脚本均使用仓库中的虚构患者、合成药品内容和临时 SQLite 数据库；Node 脚本需要可用的 Chromium，也可通过 `CHROME_BIN` 指定浏览器路径。它会在结束时清理临时数据。

## 其他离线演示

```bash
medgraph demo --case acute_glaucoma --json
medgraph validate-kg
medgraph benchmark --suite clinical_300
python -m medgraph_agent.evidence_table compare examples/evidence-papers --output /tmp/evidence-table.md
```

通过 `medgraph --help` 和 `medgraph serve --help` 查看帮助。服务端 API 文档在启动后访问 <http://127.0.0.1:8000/docs>。
冒烟脚本均使用虚构数据和临时目录。更多症状日记示例见 [`examples/symptom_diary/README.md`](examples/symptom_diary/README.md)。

## 测试与代码检查

```bash
ruff check medgraph_agent src/evidence_graph tests benchmarks
pytest -q
python scripts/smoke-symptom-diary.py
```

GitHub Actions 会在 Python 3.10、3.11 和 3.12 上运行 Ruff、知识图谱校验、测试、离线基准及工作台健康检查。

## 数据与安全边界

症状日记只保存用户输入的原始观察；影响程度明确标为用户自述。它不会把日记自动写入已核对的医疗结论，也不会推断诊断或提供自行调整用药的建议。症状日记与用药时间线、化验趋势各自独立。

用药时间线只整理原始记录中明确出现的药名、剂量、频次、开始或停止文字；它不会根据下一次就诊、药品常识或日期间隔猜测停药时间。人工核对备注与病历来源分开存储，导出时同时标明来源链接，方便逐条复核。

个人用药清单只保存用户录入的药品名称、剂量、频次和备注。打印摘要保留用户输入，不会根据药名推断或补全用药信息，也不会生成诊断或用药建议。请在就诊时与医护人员核对。

手动服药清单是用户依据已有医嘱填写和维护的个人记录。剂量以用户输入的医嘱原文呈现；应用不推荐药物，不计算、补全或调整剂量，不将“未记录”推断为未服药，也不对记录作治疗效果判断。请在就诊时和医务人员核对记录及医嘱来源。

化验趋势只呈现已有记录，不做单位换算，不插补未记录的数值，也不生成诊断或治疗建议。每行记录和导出清单保留采样日期、检验指标、检验结果、单位、参考范围、来源报告和来源记录。

项目内置的安全规则用于演示病历质控，不能替代医务人员审核。请勿把真实患者信息提交到公开仓库或未授权环境。

## 开源协议

本项目采用 [MIT License](LICENSE) 授权。
