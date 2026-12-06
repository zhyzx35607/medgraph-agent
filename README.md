# MedGraph-Agent

MedGraph-Agent 是一个离线优先、可追溯的临床记录整理与知识图谱演示框架。它使用完全虚构的示例数据，提供表型标准化、知识图谱推理、信息增益追问、循证资料检索、病历质控，以及可核对的患者用药时间线。项目仅用于科研、教学和软件验证，不构成诊断、处方或医疗建议。

## 功能亮点

- **用药时间线**：在患者详情中选择患者和日期范围，按时间查看原始记录中的药名、剂量、频次、开始或停止记录；原文引用和来源链接可直接打开。原始记录没有停止日期时显示“未记录”，系统不会推断停药时间。
- **化验指标趋势**：在患者详情中搜索并选择化验指标、筛选日期，查看历次结果和原始报告。不同单位分开展示，每条结果保留自己的单位和参考范围；定性结果与缺失值保留在记录表中，不强行绘制成连续数值。可点击记录回看报告来源，并导出中文记录清单。
- **核对与导出**：按药名筛选，为并列记录保存人工核对备注。备注单独保存，不会修改病历原文；可导出包含来源链接的中文用药清单，并重新打开确认备注仍在。
- **可解释推理**：从表型抽取到知识图谱评分、信息增益追问、证据检索和 EMR 质控，每一步都保留来源与结构化结果。
- **本地工作台**：FastAPI 服务提供患者详情、治疗记录、症状日记、家族史、证据表和报告术语解释等入口；无需外部模型或密钥即可运行。
- **合成数据**：仓库中的患者、病历和指南均为虚构或教学摘录，不代表真实个人。

## 安装

需要 Python 3.10 或更高版本：

```bash
git clone https://github.com/zhyzx35607/medgraph-agent.git
cd medgraph-agent
python -m pip install -e ".[dev]"
```

建议把虚拟环境放在系统临时目录：

```bash
python -m venv "${TMPDIR:-/tmp}/venv/medgraph-agent"
"${TMPDIR:-/tmp}/venv/medgraph-agent/bin/pip" install -e ".[dev]"
```

## 一键启动

```bash
medgraph serve --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000/>，在患者详情中选择虚构患者，进入“化验指标趋势”即可搜索指标、筛选日期、查看原始数值表并导出中文清单；进入“用药时间线”可查看来源、填写核对备注和下载用药清单。工作台界面及按钮文案使用简体中文。

也可以用 Docker Compose 启动：

```bash
MEDGRAPH_PORT=8000 docker compose up --build
```

若只需要整理一段记录中的治疗及结局文字，可使用原有治疗时间线命令：

```bash
medgraph timeline docs/sample-treatment-note.txt
medgraph timeline docs/sample-treatment-note.txt --format csv --output timeline.csv
```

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

以下脚本会实际启动 FastAPI 应用，完成虚构患者选择、日期筛选、原文跳转、备注保存、中文清单导出，并重新打开确认备注持久化：

```bash
python scripts/smoke_medication_timeline.py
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

## 其他离线演示

```bash
medgraph demo --case acute_glaucoma --json
medgraph validate-kg
medgraph benchmark --suite clinical_300
python -m medgraph_agent.evidence_table compare examples/evidence-papers --output /tmp/evidence-table.md
```

通过 `medgraph --help` 和 `medgraph serve --help` 查看帮助。服务端 API 文档在启动后访问 <http://127.0.0.1:8000/docs>。

## 测试与代码检查

```bash
ruff check medgraph_agent src/evidence_graph tests benchmarks
pytest -q
python scripts/smoke_medication_timeline.py
```

GitHub Actions 会在 Python 3.10、3.11 和 3.12 上执行 Ruff、知识图谱校验、测试、离线基准及工作台健康检查。

## 数据与安全边界

用药时间线只整理原始记录中明确出现的药名、剂量、频次、开始或停止文字；它不会根据下一次就诊、药品常识或日期间隔猜测停药时间，也不会给出调药建议。人工核对备注与病历来源分开存储，导出时同时标明来源链接，方便逐条复核。

化验趋势只呈现已有记录，不做单位换算，不插补未记录的数值，也不生成诊断或治疗建议。每行记录和导出清单保留采样日期、检验指标、检验结果、单位、参考范围、来源报告和来源记录。

项目内置的安全规则用于演示病历质控，不能替代医务人员审核。请勿把真实患者信息提交到公开仓库或未授权环境。

## 开源协议

本项目采用 [MIT License](LICENSE) 授权。
