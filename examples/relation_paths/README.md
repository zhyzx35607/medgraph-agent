# 关系路径合成样例

本目录包含三份完全虚构的材料和七条关系记录，仅用于演示软件中的有向关系路径查询。节点、谓词、来源、原文片段和置信度均为合成内容，不是医学证据，不得用于医学推断、诊断、治疗或真实决策。

## 数据结构

- `source-a.md`（来源 ID：`synthetic-relation-path-source-a`）记录路径“虚构模块甲 → 虚构模块乙 → 虚构结果丙”。
- `source-b.md`（来源 ID：`synthetic-relation-path-source-b`）记录另一条路径“虚构模块甲 → 虚构模块丁 → 虚构结果丙”。
- `source-c.md`（来源 ID：`synthetic-relation-path-source-c`）记录三跳路径“虚构模块甲 → 虚构模块戊 → 虚构模块己 → 虚构结果丙”。
- `records.jsonl` 是可导入的 UTF-8 JSONL；每行一条带来源、原文片段和实体身份的有向关系。

从“虚构模块甲”到“虚构结果丙”有两条并列的两跳最短路径，分别经过“虚构模块乙”和“虚构模块丁”；来源丙还提供一条三跳备选路线。关系方向按“主语 → 谓词 → 宾语”解释。路径只按跳数确定最短，不表示证据更强或存在因果；它们也不构成医学证据或诊疗建议。

## 运行

在仓库根目录运行 `relation-paths`，只提供起点查询，不指定终点。显式传入样例 JSONL，避免读取内置图谱或其他数据；`--max-hops 2` 允许最多两跳。以下命令以可读格式显示两条到达终点的两跳路径、另一条三跳路线的两跳前缀，以及三个起点一跳前缀：

```bash
PYTHONPATH=src:. python -m medgraph_agent.cli relation-paths '虚构模块甲' \
  --input examples/relation_paths/records.jsonl \
  --max-hops 2 \
  --format terminal
```

需要保存为 Markdown 报告时，改用 `--format markdown` 并指定输出文件：

```bash
PYTHONPATH=src:. python -m medgraph_agent.cli relation-paths '虚构模块甲' \
  --input examples/relation_paths/records.jsonl \
  --max-hops 2 \
  --format markdown \
  --output relation-paths.md
```

结果应展示从起点出发的三条一跳前缀和三条两跳前缀。其中两条到达“虚构结果丙”，分别经由“虚构模块乙”和“虚构模块丁”；第三条经由“虚构模块戊”到“虚构模块己”，还未到达终点。各关系应保留对应来源 ID 与原文片段；两条到达终点的路径分别来自 `synthetic-relation-path-source-a` 和 `synthetic-relation-path-source-b`。

`relation-paths` 的查询参数是起点实体的 ID、名称或别名；`--input` 指定 JSONL，`--max-hops` 设置最大跳数，`--format terminal` 在终端显示可读结果，`--format markdown` 生成 Markdown 报告，`--output` 指定报告文件。本 fixture 也可复用于双端点 `concept-path`：查询“虚构模块甲”到“虚构结果丙”、将 `--max-hops` 设为 `3` 时，应只返回两条并列的两跳最短路径，不返回可达但更长的三跳路线。两类查询结果仅展示合成数据中的关联，不表达因果或现实世界结论，也不构成诊断、治疗或临床决策建议。
