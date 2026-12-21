# 证据原文检索：第三轮提交与实机核验

验证日期：2026-12-21。以下 CLI 输入均为仓库内合成样例，不含真实患者或研究数据；结果只证明在已收录原文中的搜索行为，不构成医学结论。第三轮只补交差异核对、工作流实跑和安装后输出证据，没有改动检索实现。

## 1. 两次功能提交相对基线的真实差异

基线为 `origin/main` / `2cd618e`。两次功能提交及其逐文件统计如下，可用 `git show --stat --oneline <提交>` 复核：

| 提交 | 实际变更 | 核心内容 |
| --- | --- | --- |
| `0ea6352` | 9 个文件，新增 1181 行、删除 20 行 | 新增 `src/evidence_graph/text_search.py`（238 行）和 `tests/test_evidence_text_search.py`（497 行）；在共享参数解析器正式加入 `--search-text`，由既有 `medgraph evidence-graph` 与 `evidence-graph` 两个已安装入口共同调用，并在 CLI 分派中接入检索；更新两处命令帮助；新增 328 行非 editable 安装冒烟脚本、合成 JSONL 样例及说明；CI 加入 Ruff 与该安装冒烟步骤；README 加入用法说明。 |
| `3aad314` | 5 个文件，新增 2346 行、删除 13 行 | `scripts/smoke_evidence_text_search.py` 增加逐命令退出码、stdout/stderr、缺失原文输入和 Markdown 导出文件的实跑输出；README 增加验证记录链接；新增首提交完整 patch（1266 行）、安装冒烟日志（894 行）及第二轮核验记录（176 行）。本提交没有改动检索实现或测试语义。 |

合计 `git diff --stat origin/main..3aad314` 为 12 个文件、3514 行新增、20 行删除。第一提交的完整 patch 已保存为 [0ea6352.patch](0ea6352.patch)，不是摘要；第二提交的实际代码差异是 smoke 脚本从汇总输出改为逐命令输出并显示实际 Markdown 文件，另加上述审阅证据。复核第二提交可运行：

```bash
git show --format= --stat 3aad314
git show --format= --unified=3 3aad314 -- README.md scripts/smoke_evidence_text_search.py
```

### 正式 CLI 入口与检索行为

`pyproject.toml` 在基线中已注册两个 console script：`medgraph = medgraph_agent.cli:main` 和 `evidence-graph = evidence_graph.cli:main`，两次提交都没有修改入口注册表。`0ea6352` 把 `--search-text` 加到 `src/evidence_graph/cli.py:add_arguments`；该共享解析器由两个已安装入口调用，因此实际命令分别是 `medgraph evidence-graph --search-text ...` 和 `evidence-graph --search-text ...`。`medgraph_agent/cli.py` 同步更新 `evidence-graph` 子命令帮助文案。这里的正式注册指 argparse 子命令参数注册，不是新增 console script，也不是用源码路径或临时命令代替已安装 CLI。

| 文件 | 可复核的实际行为 |
| --- | --- |
| `src/evidence_graph/cli.py` | 解析并分派 `--search-text`；验证空词、与实体查询混用和格式参数；支持 JSON/Markdown、JSONL/标准输入及内置图谱。 |
| `src/evidence_graph/text_search.py` | 只搜索 `provenance.text` 中已收录的非空原文；不读 locator 指向的文件、不联网、不用标题或实体名补命中；按来源/版本/范围保留原文片段和关系，包含同证据多条有向 claim；报告位置、上下文及原文缺失数。 |
| `tests/test_evidence_text_search.py` | 新增 497 行回归测试，覆盖检索边界、来源/版本/范围、方向与多关系、缺失原文、CLI 参数和既有实体行为。 |
| `scripts/smoke_evidence_text_search.py` | 从仓库外的干净执行目录构建并安装非 editable wheel；运行 `medgraph` 与 `evidence-graph`，验证命中、缺失原文、零命中、实体查询/出处导出及输入字节未变。 |
| `.github/workflows/ci.yml` | 新增 `ruff check scripts/smoke_evidence_text_search.py` 和 `python3 scripts/smoke_evidence_text_search.py`。CI 定义 Python 3.10、3.11、3.12 矩阵。 |

## 2. 本地工作流核验

已按 `.github/workflows/ci.yml` 的命令顺序运行 Python/browser job，环境为 Python 3.12.3。结果：Ruff 通过、KG 校验 0 errors、`pytest -v` 为 `601 passed, 1 warning`、P95 延迟门槛通过、300-case 离线 benchmark 通过、CLI demo 通过；全部既有 CLI 冒烟与四项真实 Chromium 冒烟均通过，新增原文检索安装冒烟也通过。完整运行输出在本机 `/tmp/medgraph-round3-ci.log`，未把含机器路径的原日志提交。

同一 workflow 的 Compose job 也已本地按原命令执行：`MEDGRAPH_PORT=18000 docker compose up --build --detach --wait --wait-timeout 120`、health/root/JS 三个 curl 探针、`MEDGRAPH_PORT=18000 docker compose down --volumes --remove-orphans`。健康探针返回 `status=ok`、`phenotype_count=537`、`disease_count=122`，HTML 和静态 JS 探针通过；Buildx 缺失只产生构建提示，未使构建或探针失败。

版本边界：当前容器只有 Python 3.12.3，因此本地实跑证据只覆盖 3.12；workflow 配置保留 3.10/3.11/3.12 矩阵，不能把本地结果表述为三版本都已实跑。

## 3. 真实安装和 CLI 输出

以下路径中的 `/tmp/medgraph-evidence-text-smoke` 是脱敏占位前缀，替代烟测随机临时目录；命令、参数、返回码、合成 source/claim/entity ID 和输出值来自非 editable wheel 安装后的实际输出。完整逐条 stdout/stderr 与 Markdown 文件内容见 [installed-cli-smoke.txt](installed-cli-smoke.txt)。安装执行目录位于仓库外，子进程移除 `PYTHONPATH`/`PYTHONHOME`：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/python -m pip install --disable-pip-version-check --no-cache-dir /tmp/medgraph-evidence-text-smoke/source
[exit_code=0]
Successfully built medgraph-agent
Successfully installed ... medgraph-agent-2.0.0 ...
```

### 中文命中与同证据多关系

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --search-text '午后短时步行' --format json
[exit_code=0]
[stdout / 关键字段摘录]
query = "午后短时步行"
status = "ok"
source_count = 3
claim_count = 5
evidence_count = 3
searchable_evidence_count = 2
missing_text_evidence_count = 1
hits[*].source_id = ["synthetic-text-search-walking-copy", "synthetic-text-search-walking-pilot"]
```

实际 JSON 报告 `status=ok`、3 个来源、5 条关系、3 个去重证据、2 个可检索非空原文片段、1 个缺原文证据；`hits` 保留两个独立来源 `synthetic-text-search-walking-copy` 和 `synthetic-text-search-walking-pilot`。pilot 的同一证据片段中，实际输出分别保留以下三条有向关系及 claim ID：

```text
claim:437d0e1af6b0a3438ab4  虚构步行试点 → 观察主题 → 步行提醒计划
claim:51a431f89116aa735c1c  步行提醒计划 → 关联 → 活动记录完整度
claim:767afab09445de0050f4  活动记录完整度 → 观察结果来自 → 步行提醒计划
```

第二正式入口 `evidence-graph` 也以同一输入和关键词执行，退出码 `0`；日志保留两个入口的完整 JSON。关键词位置为 `[50,56)`，报告包含原文片段和上下文。Markdown 导出实际命令及导出内容也记录在安装烟测日志中。

### 原文未收录与零命中

缺失原文用例中，关键词只出现在实体、metadata 和 locator 文件里；记录的 `text` 只有空白。实际执行结果：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/missing-original.jsonl --search-text '只在实体和定位中出现的离线关键词' --format json
[exit_code=0]
{"query":"只在实体和定位中出现的离线关键词","status":"no_match","source_count":1,"claim_count":1,"evidence_count":1,"searchable_evidence_count":0,"missing_text_evidence_count":1,"sources_without_text_count":1,"hits":[],"entities":[]}
```

普通零命中也退出 `0`，但 stdout 明确把结论限定在已收录原文，stderr 明确提示未收录原文不匹配且不会联网：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --search-text '零命中紫色风筝' --format markdown
[exit_code=0]
[stdout] 状态：零命中，未找到匹配原文；命中：0 个去重证据片段，共 0 处。
当前已收录原文范围内没有该关键词；这不表示完整来源或外部文献中不存在相关内容。
[stderr] 未找到匹配原文：仅检查已收录证据原文；未收录原文不会匹配，也不会联网检索。
```

### 既有实体查询与出处导出

使用检索结果中的实体 ID 继续执行原有查询，退出码 `0`，JSON 中 `matched_entity_ids` 为 `entity:35745e4c63766b79faad`、`status=ok`：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/medgraph evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --entity entity:35745e4c63766b79faad --depth 1 --format json
[exit_code=0]
[stdout / JSON 摘录]
"query": "entity:35745e4c63766b79faad",
"matched_entity_ids": ["entity:35745e4c63766b79faad"],
"status": "ok"
```

再以既有名称查询通过第二入口导出 Markdown，命令退出 `0`，stdout/stderr 为空；实际导出含实体 `步行提醒计划`、关系 ID、来源版本和字符范围：

```text
$ /tmp/medgraph-evidence-text-smoke/venv/bin/evidence-graph --input /tmp/medgraph-evidence-text-smoke/fixtures/records.jsonl --entity '步行提醒计划' --format markdown --output /tmp/medgraph-evidence-text-smoke/entity.md
[exit_code=0]
[导出文件]
# 实体证据报告
- 查询：`步行提醒计划`
- 状态：已找到关系
- `entity:35745e4c63766b79faad` — `步行提醒计划`
### `claim:4295f184ed07afd7a204`：`步行提醒计划` → `关联` → `活动记录完整度`
- 来源：`synthetic-text-search-walking-copy` @ `1`
- 字符范围：[0, 136)
```

该导出只展示合成 fixture 中记录的出处；原记录没有 locator 时报告为未收录，没有虚构外链。上述每一类完整输出和实体 Markdown 全文均保留在 [installed-cli-smoke.txt](installed-cli-smoke.txt)，该日志中的全部来源和原文均为合成数据。
