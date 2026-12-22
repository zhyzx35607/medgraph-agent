# GraphML 关系网络合成样例

本目录包含两份来源材料和八条完全虚构的关系记录，用于演示 `evidence-graph` 的 GraphML 导出。节点、谓词、来源、原文片段和置信度都是软件测试数据，不是医学证据，也不构成医疗建议。

## 文件与网络

- `source-a.md` 的来源 ID 是 `synthetic-graphml-source-a`，记录从“合成节点甲”分流到“合成节点乙”和“合成节点戊”，以及后续的汇入和标记关系。
- `source-b.md` 的来源 ID 是 `synthetic-graphml-source-b`，记录“合成节点戊”汇入“合成节点丙”、另一条“合成节点乙”到“合成节点己”的关系，以及同一“合成节点甲”到“合成节点乙”关系的第二份出处。
- `records.jsonl` 是 UTF-8 JSONL。每行都带有来源 ID、版本、定位、原文片段、实体身份、方向、极性和演示置信度。

以“合成节点甲”为中心进行两层展开时，网络包含分支、汇合和继续延伸的节点。GraphML 中每条边仍按记录中的“主语 → 谓词 → 宾语”保留方向，同一关系的两份来源记录保留为独立边，并附带来源、定位和原文属性。

## 导出

在仓库根目录运行正式 CLI，将两层关系网络写入 GraphML 文件：

```bash
graphml_output_dir="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-graphml.XXXXXX")"
evidence-graph \
  --input examples/graphml_export/records.jsonl \
  --entity '合成节点甲' \
  --depth 2 \
  --format graphml \
  --output "$graphml_output_dir/evidence-graph.graphml"
printf '%s\n' "$graphml_output_dir/evidence-graph.graphml"
```

生成的 `evidence-graph.graphml` 可由支持 GraphML 的图分析工具读取。省略 `--output` 时内容写到标准输出。该命令只读取本目录的合成 JSONL，不会补充网络或外部来源。
