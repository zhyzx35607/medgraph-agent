# 按来源限定概念路径：合成演示

> **非医学证据：本目录全部内容均为完全虚构的 CLI 演示数据，不得用于医学推断、诊断、治疗或任何真实决策。**

本例只演示路径查询如何按来源限定：两份资料分别提供一段相接的有向边，单独查看任一来源都无法从起点到终点连通；合并两个来源后，才出现一条两跳路径。节点名称、关系、来源、原文和置信度均为虚构，不表达医学含义。

## 文件和来源 ID

- `source-a.md`：合成资料甲，实际来源 ID 为 `synthetic-path-source-a`，版本 `1`；只包含“虚构起点甲 → 虚构中继乙”。
- `source-b.md`：合成资料乙，实际来源 ID 为 `synthetic-path-source-b`，版本 `1`；只包含“虚构中继乙 → 虚构终点丙”。
- `records.jsonl`：正式 JSONL 导入格式，每行记录一条关系，并保留对应来源、版本、定位和原文片段。

两个记录中的中继节点使用相同的显式身份 `demo-node:bridge`，因此导入后会连成同一个节点。每个来源自身只有一段边：资料甲没有到终点丙的边，资料乙没有从起点甲开始的边。

## 运行

从仓库根目录运行以下命令。每条命令都把 `--source` 限定为一个来源，结果应为 `no_path`：资料甲只有起点到中继，资料乙只有中继到终点，任一来源都不能独立连通起点和终点。

```bash
PYTHONPATH=src:. python -m evidence_graph.cli concept-path '虚构起点甲' '虚构终点丙' \
  --input examples/source_scoped_paths/records.jsonl \
  --max-hops 2 \
  --source synthetic-path-source-a \
  --format markdown

PYTHONPATH=src:. python -m evidence_graph.cli concept-path '虚构起点甲' '虚构终点丙' \
  --input examples/source_scoped_paths/records.jsonl \
  --max-hops 2 \
  --source synthetic-path-source-b \
  --format markdown
```

然后重复指定两个 `--source`；查询会合并这两个来源范围内的证据，并返回一条两跳路径，每条边保留各自来源出处：

```bash
PYTHONPATH=src:. python -m evidence_graph.cli concept-path '虚构起点甲' '虚构终点丙' \
  --input examples/source_scoped_paths/records.jsonl \
  --max-hops 2 \
  --source synthetic-path-source-a \
  --source synthetic-path-source-b \
  --format markdown
```

`concept-path` 的起点和终点是位置参数；`--input` 指定 JSONL，`--format markdown` 输出可读结果。`--source` 按完整来源 ID 限定关系，可重复指定以组合多个来源。所有数据仅为软件功能演示，不构成医学证据或建议。
