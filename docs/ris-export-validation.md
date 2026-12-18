# Zotero RIS 导出验证记录

验证日期：2026-12-18（UTC）。本文记录已有实现的入口及真实 CLI 往返验证；测试数据均为合成书目，不包含患者信息。

## 实现入口

- `medgraph pubmed --store <数据库> list` 接受 `--query`、`--year-from`、`--year-to` 筛选；`--export-ris <路径>` 和 `--export-csv <路径>` 分别导出筛选结果。参数在 `medgraph_agent/cli.py:316` 和 `medgraph_agent/cli.py:319` 定义，执行分支在 `medgraph_agent/cli.py:1018`–`medgraph_agent/cli.py:1041`。
- RIS 逐条生成 `TY  - JOUR` 记录；已有作者按输入顺序写为独立 `AU` 行，题名、期刊、年份、DOI、摘要等缺值不写占位字段。实现位于 `medgraph_agent/evidence_ris.py:60`。
- CSV 导出仍使用原来的 CSV 渲染器，并以 UTF-8 BOM 编码；空筛选时输出表头并提示无匹配记录。

## 真实 CLI 往返

使用三个合成 NBIB 记录执行以下真实 CLI 操作（临时目录路径已省略）：

```sh
medgraph pubmed --store <临时目录>/references.sqlite3 import-nbib <临时目录>/synthetic.nbib
medgraph pubmed --store <临时目录>/references.sqlite3 list \
  --query '青光眼' --year-from 2023 --year-to 2024 \
  --export-ris <临时目录>/filtered.ris \
  --export-csv <临时目录>/filtered.csv
```

- 导入 CLI 报告新增 3 条；关键词和 2023–2024 年份筛选只返回两条青光眼记录，排除了 2022 年的白内障记录。
- RIS 和 CSV 均导出两条独立记录。RIS 使用 UTF-8；独立 `rispy` 解析得到两条 `JOUR` 记录，没有把作者或文献合并。
- 中文作者逐位保留且顺序不变：第一条 `AU  - 林明`、第二条 `AU  - 周岚`，每位作者各有一条 `AU` 字段；英文合作者也分别保留。
- 已有题名、期刊、年份、DOI 和摘要按各自输入记录保留。第二条原记录没有 DOI 或摘要，导出中没有补造；没有来源 URL 的记录也没有 `UR` 字段。
- 对不存在的关键词再次执行导出时，CLI 输出“没有符合条件的本地文献”及 RIS 空结果提示；RIS 文件为空，CSV 文件仅有表头。
- 导出前后 CLI 清单与 SQLite 数据快照相同，证明筛选导出未改动本地书目。

本次往返结果摘要（临时路径已隐去）：

```text
导入完成：新增 3 条，跳过 0 条重复记录。
已导出本地文献 RIS：<临时目录>/filtered.ris
已导出本地文献 CSV：<临时目录>/filtered.csv
没有匹配记录；已生成 RIS 空结果文件：<临时目录>/empty.ris
没有匹配记录；已生成仅含表头的 CSV 空结果文件：<临时目录>/empty.csv
PASS: 3 条本地记录 → 2 条独立 RIS / CSV 记录；筛选、字段保留、缺失值不造值、空结果及只读验证。
```

仓库已有 `scripts/smoke_ris_export.py` 覆盖真实 CLI 的多篇导出、完整/缺字段记录；`scripts/smoke_reference_ris_export.py` 覆盖筛选、中文作者、独立 `rispy` 解析、空结果及只读验证。本记录中的往返另额外验证 CSV、年份范围和摘要保留，无需重复实现这些能力。

## CI 失败与当前复现情况

- 最近可见的失败为 GitHub Actions run `50170130144`，时间 `2026-12-17 22:11:58 UTC`，失败 job 为 `test (3.12)`。失败步骤是“运行就诊资料包浏览器打印冒烟验证”，命令为 `node scripts/smoke_visit_pack_browser.mjs`。
- 可见失败注释只报告 `Process completed with exit code 1.`，未包含浏览器脚本的错误输出或根因。当前可访问的 Actions job 日志接口返回 HTTP 403，因此不能据此断言具体原因或根治状态；这里明确将历史根因记为“证据不足，未知”，不猜测。
- 2026-12-18 在本地按 `.github/workflows/ci.yml` 的 `test` job 执行其 42 条 `run` 命令：Python 3.10、3.11、3.12 各为 42/42 exit 0。相同失败步骤在本地 Python 3.12 环境也通过，Chrome `159.0.8154.6`。结论是该失败目前未能复现，不代表已查明历史根因。
- `compose-smoke` 与 Python `test` job 分开记录：本地构建 `python:3.12-slim` 时 Docker Hub 元数据请求超时，故 HTTP probes 未执行；工作流的 teardown 命令成功（exit 0）。这属于当前环境的镜像网络阻塞，不计为全工作流绿灯。
