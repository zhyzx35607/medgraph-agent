# 一跳离线证据图示例

本目录的 `records.jsonl` 已整理好可导入的关系记录，`source-a.md` 与 `source-b.md` 是对应的本地来源材料。内容全部为虚构教学数据，不含真实患者资料，不构成诊断、处方或医疗建议；无需手工编写 JSONL 字段即可体验现有导出流程。

## 导出并离线打开

先按[根目录安装说明](../../README.md#快速开始安装与启动)安装项目，再在仓库根目录运行：

```bash
offline_map_dir="$(mktemp -d "${TMPDIR:-/tmp}/medgraph-offline-map.XXXXXX")"
evidence-graph --input examples/offline_evidence_map/records.jsonl \
  --entity "虚构指标甲" --depth 1 --format html \
  --output "$offline_map_dir/evidence-map.html"
printf '%s\n' "$offline_map_dir/evidence-map.html"
```

也可将命令入口换成 `medgraph evidence-graph`，其余参数不变。这里通过已有的标签部分匹配找到中心实体；`--depth 1` 只展开一跳，样例中的第二跳关系不会进入结果。中文标签中的 `<>&"'` 等字符应按文本显示。

命令结束后，双击 `evidence-map.html`，或在浏览器通过 `file://` 打开它。图谱数据、样式与脚本包含在同一文件中，不依赖仍在运行的 CLI、后端或在线资源；导入与查看不会自动上传资料。

## 逐条核对来源

- 点击节点查看实体及相连关系；点击共享关系的任一记录，可查看同一三元组在当前来源范围内的所有已导入记录，包括各自的支持／反驳等立场和置信度。
- 对照来源 ID、版本、定位、原文片段和字符范围，再手工核查 `source-a.md`、`source-b.md`。样例中的相对来源路径以仓库根目录为起点。
- 样例同时保留两个来源共有的关系、来源独有关系，以及缺少定位或摘录的记录。缺失信息会明确显示为未提供或未收录，不会从来源材料中猜测补齐。
- 来源匹配只表示已匹配到导入的来源记录，不保证文件存在、出处真实或医学结论成立。图谱不自动获取全文，也不提供诊断建议。

## 按来源筛选

在同一终端继续运行，分别导出单来源与双来源视图：

```bash
evidence-graph --input examples/offline_evidence_map/records.jsonl \
  --entity "虚构指标甲" --depth 1 --source source-a \
  --format html --output "$offline_map_dir/source-a.html"
evidence-graph --input examples/offline_evidence_map/records.jsonl \
  --entity "虚构指标甲" --depth 1 --source source-a --source source-b \
  --format html --output "$offline_map_dir/source-a-and-b.html"
```

重复 `--source` 使用现有的并集语义：保留任一所选来源的记录和出处，而不是只保留两者共同支持的关系。单来源视图会裁剪其他来源的记录和出处；共享关系可能仍然存在，但不会再显示被排除来源的证据。

## 真实浏览器验收

在仓库根目录运行：

```bash
python -m pip install playwright
python scripts/smoke_medgraph_evidence_map.py
```

脚本在 `${TMPDIR:-/tmp}` 下安装当前项目并保存导出文件与浏览器截图，使用安装后的正式 CLI 验证离线打开、关系交互、来源筛选和特殊字符显示。它复用本机已安装的 Chrome／Chromium；必要时通过 `CHROME_BIN` 指定浏览器可执行文件，无需另外下载 Playwright 浏览器。具体输出位置由脚本打印。
