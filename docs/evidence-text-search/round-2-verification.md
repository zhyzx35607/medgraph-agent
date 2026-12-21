# 证据原文检索：第二轮审阅补充

验证日期：2026-12-21。检索、关系与出处全部来自仓库内的合成输入，不含真实患者数据，不构成医学结论。本轮只补充可审阅差异、真实安装执行记录与烟测日志，不改变检索语义。

## 1. 原提交的完整差异与正式入口

原提交为 `0ea635282397dc61533e0cf0bcf48a00fb1569a9`。同目录的 [0ea6352.patch](0ea6352.patch) 保存该提交的**全部文件差异**，不是只摘录测试或 README：9 个文件、1181 行新增、20 行删除；`--unified=0` 仅省略未改动的上下文，不省略任何改动行。复核命令：

```bash
git show --format=fuller --full-index --binary --no-renames --unified=0 0ea6352 |
  cmp docs/evidence-text-search/0ea6352.patch -
sha256sum docs/evidence-text-search/0ea6352.patch
```

`cmp` 退出码为 `0`；SHA-256 为 `d4e9f8fb4aa2fc8b7407eed7c607a7cc25c615c69cddccb82c8493e3dba0f0b6`。

| 入口／文件 | 实际职责与变更 |
| --- | --- |
| `pyproject.toml` 的 `[project.scripts]` | 已有正式入口 `medgraph = "medgraph_agent.cli:main"`、`evidence-graph = "evidence_graph.cli:main"`；原提交无需改动此文件。不是依赖 `python -m` 或临时脚本冒充安装入口。 |
| `medgraph_agent/cli.py` | 正式 `evidence-graph` 子命令更新帮助文本，并继续调用共享的 `add_evidence_graph_arguments`。 |
| `src/evidence_graph/cli.py` | 两个入口共享 `--search-text` 参数与分派；拒绝空关键词、与 `--entity` 混用及不支持的格式；支持 JSONL、标准输入和内置图谱，导出 JSON／Markdown。零命中输出范围提示，但正常检索退出 `0`。 |
| `src/evidence_graph/text_search.py` | 对已收录 `provenance.text` 逐字子串检索；按来源、版本、范围和原文分组，保留同证据多条有向关系、极性、置信度及实体 ID；报告命中位置、上下文、原文缺失和来源解析情况。不读取定位文件，不联网或以元数据替代原文。 |
| `.github/workflows/ci.yml` | 新增两条真实命令 `ruff check scripts/smoke_evidence_text_search.py` 与 `python3 scripts/smoke_evidence_text_search.py`，在 Python 3.10／3.11／3.12 矩阵中执行；没有删减原有检查。 |
| `scripts/smoke_evidence_text_search.py` | 仓库外建虚拟环境、非 editable 安装、调用两个正式入口；核对中文命中、同证据多关系／反向关系、独立来源、原文缺失、零命中、旧实体查询／出处导出与输入字节不变。本轮让每条真实命令打印退出码、stdout／stderr 及实际导出文件，替代只打印汇总。 |
| `tests/test_evidence_text_search.py` | 具体检索契约、来源版本／范围、方向与元数据边界、CLI 参数与既有行为回归。 |
| `examples/evidence-text-search/records.jsonl`、该目录的 `README.md`、根 `README.md` | 五条合成关系、三个来源及可复用的实体 ID；注明只搜索已收录片段，不代表外部文献全文检索。 |

## 2. 真实安装后的命令与输出

[installed-cli-smoke.txt](installed-cli-smoke.txt) 是 Python 3.12 的工作流原文检索步骤的**完整输出**：包括建虚拟环境、`pip install` 构建 wheel、两个安装入口的完整 JSON、所有命令退出码、stdout／stderr，以及两个 Markdown 导出文件的实际内容。没有以测试名称或人工拼接摘要替代执行输出。

脱敏只替换三个运行机绝对路径前缀：烟测临时目录统一为 `/tmp/medgraph-evidence-text-smoke`，外层 CI Python 虚拟环境为 `/tmp/medgraph-ci-python`，离线依赖缓存为 `/tmp/medgraph-wheelhouse`。来源 ID、版本、实体／关系 ID、原文、区间、退出码与错误流均保留；下文节选省略的字段仍完整保存在该日志中。日志中的临时目录由脚本生成并自动清理，不能当作已存在的交付路径。

实际安装命令（退出码 `0`）：

```text
$ /tmp/medgraph-ci-python/bin/python3 -m venv /tmp/medgraph-evidence-text-smoke/venv
[exit_code=0]
$ /tmp/medgraph-evidence-text-smoke/venv/bin/python -m pip install --disable-pip-version-check --no-cache-dir /tmp/medgraph-evidence-text-smoke/source
[exit_code=0]
Successfully built medgraph-agent
```

`source` 是包含 `pyproject.toml`、`README.md`、`medgraph_agent` 和 `src` 的临时安装源副本；没有使用 `-e`、`--system-site-packages` 或源码路径注入。执行目录是仓库外的 `outside-repository`，子进程移除了 `PYTHONPATH`／`PYTHONHOME`。本地工作流使用预先下载的 wheel 缓存安装依赖；检索和导出本身离线运行。

### 中文命中与同证据多条有向关系

两个正式安装入口都实际执行并退出 `0`，完整 JSON 分别见日志第 62、234 行：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --search-text '午后短时步行' --format json
[exit_code=0]
$ /tmp/medgraph-evidence-text-smoke/venv/bin/evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --search-text '午后短时步行' --format json
[exit_code=0]
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --search-text '午后短时步行' --format markdown --output /tmp/medgraph-evidence-text-smoke/search.md
[exit_code=0]
```

实际 `search.md` 节选（全文从日志第 412 行起）：

```text
- 检索范围：当前图谱 3 个来源版本、5 条关系中，3 个去重证据片段的 2 个非空原文片段。
- 命中：2 个去重证据片段，共 2 处。
- 来源：`synthetic-text-search-walking-pilot` @ `1`
- 来源状态：已匹配来源
- 定位：未收录
- 已收录原文范围：[0, 136)
- 命中字符位置：[50, 56)
- 上下文字符范围：[10, 96)
- 片段内命中偏移：[50, 56)
```

同一 pilot 证据片段实际列出的三条关系如下，既没有丢弃反向关系，也没有把多个类型合成一条：

```text
- `虚构步行试点` (`entity:04b6e93de3c7221a0f83`) → `观察主题` → `步行提醒计划` (`entity:35745e4c63766b79faad`)
  - 关系 ID：`claim:437d0e1af6b0a3438ab4`；极性：supports；置信度：0.9
- `步行提醒计划` (`entity:35745e4c63766b79faad`) → `关联` → `活动记录完整度` (`entity:e5f0bdbb463b3be44d23`)
  - 关系 ID：`claim:51a431f89116aa735c1c`；极性：supports；置信度：0.72
- `活动记录完整度` (`entity:e5f0bdbb463b3be44d23`) → `观察结果来自` → `步行提醒计划` (`entity:35745e4c63766b79faad`)
  - 关系 ID：`claim:767afab09445de0050f4`；极性：supports；置信度：0.61
```

相同文字还命中独立来源 `synthetic-text-search-walking-copy` @ `1`，其关系 ID 为 `claim:4295f184ed07afd7a204`；报告保留两个来源，不按相同文字跨来源合并。以上实体 ID 可直接用于下一步 `--entity`，不是不可查询的显示标签。

### 无原文来源不匹配

日志第 6 行完整记录合成输入 `synthetic-missing-original` @ `v1`：关键词存在于实体标签、`metadata.title`、`metadata.text` 和 `locator` 指向的真实临时文件内容中，但唯一可检索字段 `text` 只是 `" \t\n"`。实际命令及 JSON 节选（完整结果在日志第 508 行起）：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/missing-original.jsonl --search-text '只在实体和定位中出现的离线关键词' --format json
[exit_code=0]
```

```json
{
  "query": "只在实体和定位中出现的离线关键词",
  "status": "no_match",
  "source_count": 1,
  "claim_count": 1,
  "evidence_count": 1,
  "searchable_evidence_count": 0,
  "missing_text_evidence_count": 1,
  "sources_without_text_count": 1,
  "hits": [],
  "entities": []
}
```

### 零命中范围说明

实际命令与输出节选（完整 stdout／stderr 从日志第 486 行起）：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --search-text '零命中紫色风筝' --format markdown
[exit_code=0]
[stdout]
- 状态：零命中，未找到匹配原文
- 命中：0 个去重证据片段，共 0 处。
当前已收录原文范围内没有该关键词；这不表示完整来源或外部文献中不存在相关内容。
原文未收录的来源不参与匹配，不从名称、元数据、定位链接或关联实体补造命中。
[stderr]
未找到匹配原文：仅检查已收录证据原文；未收录原文不会匹配，也不会联网检索。
```

### 既有实体查询与出处导出

实际按搜索结果中的实体 ID 继续查询（完整 JSON 在日志第 532 行起）：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --entity entity:35745e4c63766b79faad --depth 1 --format json
[exit_code=0]
```

```json
{
  "query": "entity:35745e4c63766b79faad",
  "depth": 1,
  "matched_entity_ids": ["entity:35745e4c63766b79faad"],
  "status": "ok"
}
```

再通过独立入口沿用既有名称查询与 Markdown 导出（日志第 740 行起，全文包含全部五条关系及出处）：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --entity '步行提醒计划' --format markdown --output /tmp/medgraph-evidence-text-smoke/entity.md
[exit_code=0]
[stdout]
（空）
[stderr]
（空）
[导出文件 /tmp/medgraph-evidence-text-smoke/entity.md]
# 实体证据报告
- 查询：`步行提醒计划`
- 状态：已找到关系
- `entity:35745e4c63766b79faad` — `步行提醒计划`
### `claim:4295f184ed07afd7a204`：`步行提醒计划` (`entity:35745e4c63766b79faad`) → `关联` → `活动记录完整度` (`entity:e5f0bdbb463b3be44d23`)
- 来源：`synthetic-text-search-walking-copy` @ `1`
- 来源状态：已匹配来源
- 定位：未收录
- 字符范围：[0, 136)
```

报告如实显示缺失的定位，没有伪造外部链接。实际导出文件也保留了合成原文、元数据与原文未收录的来源 `synthetic-text-search-uncollected`，可与命中报告及原始输入逐条核对。

## 3. 复现方式

从仓库根目录执行与 CI 完全相同的命令；脚本自动准备临时输入并打印上述全过程，退出时清理临时目录：

```bash
ruff check scripts/smoke_evidence_text_search.py
python3 scripts/smoke_evidence_text_search.py
```

项目安装需要可用的软件包源或已准备好的兼容 wheel 缓存；无需 API 密钥、真实医学文献或患者数据。标准安装命令、原文检索、继续查询实体及 Markdown 导出示例也保留在根 `README.md` 的“从证据原文措辞找到实体与出处”一节。
