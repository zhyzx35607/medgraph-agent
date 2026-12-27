# Issue #145：CI 与正式查询核对

记录日期：2026-12-27（UTC）。以下区分历史失败、本地验证和未完成事项，不将部分通过记为全量 CI 通过。原始证据保存在本次环境的 `$TMPDIR/ci-repair-evidence`，不随仓库提交；`workflow-command-manifest.json` 只是工作流命令快照，不是执行结果。

## 历史失败：根因尚未确认

- 历史 GitHub Actions run：`51245073768`；对应 SHA：`553a8c5750912e8fdccc7e9c062755381801e420`。
- 公开页面确认的失败步骤如下；`graph-paths` 失败在共享邻居冒烟，而非此前的路径步骤。

| Job | Job ID | 失败步骤 |
| --- | --- | --- |
| `quality-cli` | `158290581717` | `Run Ruff lint check` |
| `graph-paths` | `158290582008` | `Run shared-neighbor smoke verification` |
| `evidence-shared` | `158290582584` | `运行共享实体资料关联冒烟验证` |

- 三个页面均只公开 `Process completed with exit code 1.`，详细日志需登录；annotation API 均因限流返回 `403`。证据见 `historical-failure-evidence.md` 与 `historical-public-pages/`。未取得三个 job 的首个异常，不能断言它们具有共同根因，也不能把下面的本地超时认作历史失败原因。
- 历史命令来自失败 SHA 的 `historical-public-pages/553a8c5-ci.yml`，不是已经取得的历史执行日志；本地日志则只记录当前工作区的实际运行。
- 当前工作区基于既有修复提交 `86db0c1524be38d177a7fa36075755a9055a7049`，不是上述历史 SHA。因此，在当前工作区运行成功也不能反推历史故障已经定位。

## 本次改动范围

本次代码改动只补齐 `evidence_graph.cli` 与 `medgraph_agent.cli` 两个入口中 `evidence-graph`、`compare-entities`、`concept-path`、`relation-paths` 的中文帮助：保留关系方向、来源定位和原文片段，说明仅用于知识整理，不构成诊断、治疗或临床决策建议。新增两个入口乘四条命令的 8 项真实 CLI 帮助回归，保留既有断言；不修改查询算法，不重做 #143 的共同邻居实现，也不放宽工作流检查。

#143 已由 PR #144 实现，其合并提交 `60e7fbe` 已在当前祖先中。公开修复 `445bbf63` 中的引文 B、`require` 缺失消息参数与关系显示标签修正，当前代码也已具备；这些不是本轮新增修复，补丁本身也不能替代历史异常日志或证明三个 job 的共同根因。

现有操作示例继续使用 [README](../README.md) 中的正式查询入口和仓库合成输入。共享邻居只表示输入图谱中的连接关系，不能把它解释成因果关系或相同结论；仍需逐项核对两侧原始方向与来源。

## 本地命令与退出码

“修改前／修改后”指本次帮助改动前后，不是历史 run 的结果。`—` 表示该阶段没有完成对应复测，而非通过。

| 检查／原始命令 | 修改前 | 首次修改后 | 后续复测 | 证据与限制 |
| --- | --- | --- | --- | --- |
| Ruff（完整原命令见下方） | `0` | `0` | Python 3.11：`0` | `quality-cli-before.log`、`quality-cli-after.log`、`python311-critical-1.log`；仅为 Ruff，不是整个 `quality-cli` job |
| `python scripts/smoke_medgraph_concept_path.py` | `0` | — | — | `concept-before.log` |
| `python scripts/smoke_medgraph_relation_paths.py` | `0` | — | Python 3.11：`0` | `relation-before.log`、`python311-critical-2.log` |
| `python scripts/smoke_medgraph_source_filter.py` | `0` | — | — | `source_filter-before.log` |
| `python scripts/smoke_medgraph_shared_neighbors.py` | `1` | Python 3.12：`0` | Python 3.11：`0` | `shared_neighbors-before.log`、`shared_neighbors-after.log`、`python311-critical-3.log`；早期修改前日志在创建 `venv` 时超过 90 秒，后续通过不能证明帮助改动修复了超时 |
| `python scripts/smoke_shared_entity_evidence.py` | `1` | 首次：`1`；后续 Python 3.12：`0` | Python 3.11：`0` | `evidence_shared-before.log`、`evidence_shared-after.log`、`evidence_shared-after-rerun312.log`、`python311-critical-4.log`；早期两次均在创建 `venv` 时超过 90 秒，清理时的 `Directory not empty` 是超时后的次生异常；后续成功只证明新一轮本地运行通过 |
| `python -m pytest -q` | `2` | — | — | `pytest-original.exit-code.txt`、`pytest-original.final-output.log`；全量测试被中断，未得到完整结果 |
| `pytest -v` | — | Python 3.12：`0` | Python 3.11：待本轮完成 | `pytest-after.log`、`pytest-after.exit-code.txt`；3.12 为 `628 passed, 1 warning in 463.86s`；3.11 日志为 `pytest-after311.log` |

Ruff 原命令如下，不以范围不同的 `ruff check .` 替代本次记录：

```bash
ruff check medgraph_agent src/evidence_graph tests benchmarks scripts/smoke_evidence_brief.py scripts/smoke_evidence_matrix.py scripts/smoke_entity_evidence_export.py scripts/smoke_shared_entity_evidence.py scripts/smoke_relation_source_comparison.py scripts/smoke_medgraph_search_filters.py scripts/smoke_publication_year_filter.py scripts/smoke_selected_evidence_ris.py scripts/smoke_pubmed_nbib_import.py scripts/smoke_reference_comparison_csv.py scripts/smoke_installed_screening_export.py scripts/smoke_reference_ris_export.py scripts/smoke_literature_ris_export.py scripts/smoke_reading_status_notes.py scripts/smoke_reading_list.py scripts/smoke_literature_import_dedup.py scripts/smoke_ris_export.py scripts/smoke_bibliography_export.py scripts/smoke_bibtex_export.py scripts/smoke_imported_abstract_reader.py scripts/smoke_literature_comparison.py scripts/smoke_evidence_checklist.py scripts/smoke_study_evidence_table.py scripts/smoke_study_comparison.py scripts/smoke_study_comparison_differences.py scripts/smoke_medication_list.py scripts/smoke_medication_schedule.py scripts/smoke_visit_timeline.py scripts/smoke_appointment_questions.py scripts/smoke_doi_dedup.py scripts/smoke_citation_completeness_report.py scripts/smoke_duplicate_literature_audit.py scripts/smoke_reference_duplicates.py scripts/smoke_literature_deduplication.py scripts/smoke_medgraph_concept_path.py scripts/smoke_medgraph_relation_paths.py scripts/smoke_medgraph_source_relations.py scripts/smoke_medgraph_source_filter.py scripts/smoke_medgraph_source_compare.py scripts/smoke_medgraph_evidence_map.py scripts/smoke_medgraph_citation_list.py scripts/smoke_medgraph_graphml_export.py scripts/smoke_medgraph_shared_neighbors.py
```

被中断的全量测试已报告 `tests/test_citation_list_cli.py::test_citation_list_defaults_to_terminal_output` 的 CLI 子进程超过 30 秒；捕获输出中已有报告文本，异常为 `subprocess.TimeoutExpired`，不是断言不匹配。该次退出 `2` 不等于测试通过，也不能据此认定历史 job 根因。

随后原样运行的 `pytest -v` 于 `2026-12-27T05:32:25Z` 完成，退出 `0`。汇总中的 1 条 warning 是 Starlette TestClient 引用 `anyio.abc.BlockingPortal` 的弃用警告；运行启动时仍提示下述 `pytest_asyncio` 配置弃用信息。此次 Python 3.12 全量通过与此前中断是两次独立记录，不覆盖其他 Python 版本或工作流门禁。

帮助回归使用以下原始命令：

```bash
PYTHONPATH=src:. python -m pytest tests/test_evidence_graph_relationships.py -k test_cli_help_preserves_direction_provenance_and_nonclinical_boundary --tb=short
PYTHONPATH=src:. python -m pytest tests/test_source_scoped_cli.py -k source_scoped_options_are_documented_in_chinese_help --tb=short
```

- 第一条在补齐帮助前为 `8 failed, 32 deselected`（退出 `1`），修改后为 `8 passed, 32 deselected`（退出 `0`）；它复现的是本地帮助缺项，不是历史三个 job 的异常。
- 第二条修改后为 `1 passed, 3 deselected`（退出 `0`）。上述专项运行仍有既存 `pytest_asyncio` 默认 fixture loop scope 未配置的弃用警告；未修改相关配置。

## 已有安装的真实 CLI 核对

使用已有 `/usr/local/bin/medgraph`，未新建安装或虚拟环境，共执行 10 条真实命令（9 条 `medgraph` CLI 和 1 条安装身份核对），124 项断言通过；歧义查询按预期退出 `2`，其他命令退出 `0`。命令、输出位置及断言分别见 `dogfood-current.commands.jsonl`、`dogfood-current.summary.json`，不能据此认定安装型冒烟已经通过。

下面两条为实际运行的完整命令，仅将临时根目录写为 `$TMPDIR`、本次仓库根目录写为 `$REPO_ROOT`，未省略参数；执行目录为 `$TMPDIR/ci-repair-evidence`。

```bash
/usr/local/bin/medgraph compare-entities '中心甲' '中心乙' "$TMPDIR/medgraph-shared-neighbors.oike096v/records.jsonl"
```

退出 `0`；`dogfood-current.compare-terminal.stdout.txt` 的关键输出摘录：

```text
- 状态：已找到共享邻居
下表中的“共同关联”表示两侧都存在一跳关系连接，不表示两侧关系谓词或方向相同。
| 共同关联对象 | 左侧关系类型 | 左侧方向 | 右侧关系类型 | 右侧方向 | 谓词对照 | 方向对照 |
| --- | --- | --- | --- | --- | --- | --- |
| 共同节点 \(entity:5487766fc466cd114849\) | 连接 | 中心 → 共同关联 | 指向、连接 | 中心 → 共同关联、共同关联 → 中心 | 不同 | 部分相同 |
```

```bash
/usr/local/bin/medgraph relation-paths '虚构模块甲' --input "$REPO_ROOT/examples/relation_paths/records.jsonl" --max-hops 2
```

退出 `0`；`dogfood-current.relation-terminal.stdout.txt` 的首条路径摘录：

```text
路径 1（1 跳）
虚构模块甲 (entity:5959fdc3e94ce828e68c) → 虚构模块乙 (entity:015806a89109fcd413c3)
  关系 1：虚构模块甲 (entity:5959fdc3e94ce828e68c) → 指向 → 虚构模块乙 (entity:015806a89109fcd413c3)
    关系 ID：claim:60c5c3b723a27f679f17；极性：supports；置信度：0.9
    出处 1：synthetic-relation-path-source-a @ 1 （resolved）
      定位：examples/relation_paths/source-a.md
      字符范围：[0, 26)
      来源元数据：kind：non-medical synthetic software demo；title：合成来源甲
      原文片段：
        完全虚构的演示资料甲记录：虚构模块甲指向虚构模块乙。
```

四份合成输入的运行前后字节内容与 SHA-256 均未变；下面的哈希各自同时为运行前、运行后值：

| 输入 | SHA-256 |
| --- | --- |
| `$TMPDIR/medgraph-shared-neighbors.oike096v/records.jsonl` | `50e8dc4b341e3965e6c887f9e7b149ed28bdef8cc4010026d0dba267317e7236` |
| `$TMPDIR/medgraph-shared-neighbors.xpjirn1p/records.jsonl` | `50e8dc4b341e3965e6c887f9e7b149ed28bdef8cc4010026d0dba267317e7236` |
| `examples/shared_neighbors/records.jsonl` | `50e8dc4b341e3965e6c887f9e7b149ed28bdef8cc4010026d0dba267317e7236` |
| `examples/relation_paths/records.jsonl` | `ada03b4a00c1d428419992dddee30202eb4e324fcd79779e17e500c3137b1ff6` |

## 远端证据与未完成事项

实际执行的 GitHub CLI 命令为：

```bash
gh run list --commit "$(git rev-parse HEAD)" --json databaseId,headSha,status,conclusion,url
```

- 该命令因未认证退出 `4`，详见 `gh-run-list-head.json`；没有把它记为检查通过。
- 另一次匿名只读查询在既有 SHA `86db0c1524be38d177a7fa36075755a9055a7049` 上取得 27 项 `success`，保存在 `github-head-checks-access.json`。这些检查只覆盖既有提交，不包含本次未提交改动；分支保护接口返回 `401`，因此没有确认 required checks 规则。
- Python 3.10 矩阵、其余工作流命令及本次改动对应的远端 required checks 仍需完整验证；本次改动尚未提交、推送。
- `evidence-shared` 的早期本地创建环境超时在后续 Python 3.12 与 3.11 重跑中未复现；这不等同于确认超时原因。历史三个 job 的首个异常仍未取得，当前证据不足以宣称“CI 全绿”或“历史共同根因已修复”。
