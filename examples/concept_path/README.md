# 概念路径查询样例

`demo.jsonl` 包含三条完全虚构的关系记录，用于演示和验证概念路径查询。

- 从「补水提醒计划」到「头痛天数减少」有一条直接路径。
- 从「补水提醒计划」经「头痛天数减少」到「日常功能改善」有一条两跳路径。反向查询没有路径。
- 从「补水提醒计划」到「定期饮水」的关系带有来源定位，原文片段为空。

安装项目后，在仓库根目录运行以下命令，将两跳路径及其出处写入 Markdown 报告。

```bash
medgraph concept-path "补水提醒计划" "日常功能改善" \
  --input examples/concept_path/demo.jsonl \
  --format markdown \
  --output concept-path.md
```

在仓库根目录运行 `python scripts/smoke_medgraph_concept_path.py` 可验证上述路径和出处。查询参数见[根目录 README](../../README.md#双端点概念路径查询)。
