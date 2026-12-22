# 按来源查看关系的合成样例

本目录的两篇来源和全部关系均为纯合成数据，不含真实患者、真实研究或真实医疗证据，仅用于软件演示和验证，不构成医疗建议。记录中的置信度也是演示数值，不代表研究质量或临床效果。

## 文件与预期关系

- `source-a.md`：虚构来源甲，来源 ID 为 `synthetic-hydration-source-a`，版本为 `1`。
- `source-b.md`：虚构来源乙，来源 ID 为 `synthetic-hydration-source-b`，版本为 `1`。
- `records.jsonl`：可由正式 CLI 加载的四条关系记录；每条记录的摘录均可在对应材料中逐字找到。

| 有向关系 | 来源甲 | 来源乙 |
| --- | --- | --- |
| 补水提醒计划 → 关联 → 饮水更加规律 | 支持 | 支持 |
| 补水提醒计划 → 关联 → 头痛天数减少 | 支持 | 未收录 |
| 补水提醒计划 → 关联 → 记录完成率提高 | 未收录 | 支持 |

加载后应有两个来源、四个实体、四条关系记录，且无导入诊断。同一有向关系的两条出处记录分别保留，不合并为一条。表中“未收录”只表示该来源没有对应记录，不表示反驳或证据不足。

## 加载与核对

安装项目后，在仓库根目录运行以下命令。显式指定本目录的 JSONL，以免查询到内置图谱或其他样例。

```bash
medgraph evidence-graph --input examples/source_relations/records.jsonl --format json

evidence-graph examples/source_relations/records.jsonl \
  --entity '补水提醒计划' --format markdown
```

也可先从同一文件查询实体，核对 ID 后对照共同关系的出处：

```bash
medgraph evidence-graph --input examples/source_relations/records.jsonl \
  --entity '饮水更加规律' --format json

medgraph compare-relation-sources \
  entity:58d07f7fb45f9f68d46f '关联' entity:aadbf418d1347ccf613b \
  --input examples/source_relations/records.jsonl
```

最后一条命令应列出来源甲和来源乙的两条支持记录，以及各自的来源路径和原文片段。两个 ID 分别对应本样例的“补水提醒计划”和“饮水更加规律”；关系方向与谓词必须完全匹配。

## 未附出处关系的格式限制

当前 JSONL 导入要求每条记录包含非空的 `source_id` 和 `source_version`，并据此注册来源、生成出处。因此本样例不伪造未知来源，也不包含无法通过正式导入的“未附出处关系”。空原文片段或空定位不等于没有出处，不能用来替代这种记录。
