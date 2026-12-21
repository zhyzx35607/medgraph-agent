# 本地证据图谱样例

本目录包含三份完全虚构的医学材料与对应关系记录，用于软件演示和验证。材料没有真实患者信息，所有研究描述和关系均为编写的示例。

`records.jsonl` 保存带版本的关系记录，每条记录指向同目录的本地来源材料并保留原文摘录。两份研究材料对同一关系分别给出支持与反驳，便于核对冲突和来源。样例还包含“补水提醒计划 → 头痛天数减少 → 日常活动改善”关联链，可比较一跳和两跳展开结果。

如需比较同一关系的多个来源（包括如何从同一 JSONL 查询实体 ID），请参阅[根目录 README 的关系来源对照示例](../../README.md#关系来源对照)。

在仓库根目录运行以下命令。

```sh
bash scripts/smoke_evidence_graph.sh
```

脚本会在 `${TMPDIR:-/tmp}` 内建立临时虚拟环境，安装当前项目并调用实际的 `evidence-graph` 和 `medgraph evidence-graph` 命令。它验证实体检索、关系方向、一跳和两跳展开、冲突、来源、无结果查询，以及 HTML、JSON、Mermaid 导出。脚本退出时会清理临时虚拟环境和中间文件，三种导出保留在 `${TMPDIR:-/tmp}/evidence-graph-validation/`，可直接打开 HTML 检查。

如需手动保留导出结果，先按根目录 README 安装项目，然后运行以下命令。

```sh
evidence-graph examples/evidence-graph/records.jsonl \
  --entity '补水提醒计划' --depth 2 --format html \
  --output "${TMPDIR:-/tmp}/evidence-graph.html"
evidence-graph examples/evidence-graph/records.jsonl \
  --entity '补水提醒计划' --depth 2 --format json \
  --output "${TMPDIR:-/tmp}/evidence-graph.json"
evidence-graph examples/evidence-graph/records.jsonl \
  --entity '补水提醒计划' --depth 2 --format mermaid \
  --output "${TMPDIR:-/tmp}/evidence-graph.mmd"
```
