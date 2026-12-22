# 来源关系比较合成样例

本目录为 `compare-source-relations` 准备纯合成输入。来源、摘录和全部关系均为虚构内容，不含真实患者、研究或医疗证据，也不构成医疗建议。置信度只是演示数值，不代表研究质量或临床效果。

## 文件与数据范围

- `source-a.md`、`source-b.md`：两个虚构来源材料，版本均为 `1`；各自的来源 ID、版本和 `metadata.title` 与材料标注一致。
- `records.jsonl`：四条关系记录。概念用文本标签及显式 `subject_identity` / `object_identity` 对齐，不依赖运行时生成的实体 ID。
- 来源甲与乙各有两条直接关系：一条共同关系，以及各自一条独有关系。
- “仅用于无匹配状态验证的合成概念”不出现在任何记录中，可用于检查无匹配概念状态。

| 有向关系（主语均为“补水提醒计划”） | 来源甲 | 来源乙 |
| --- | --- | --- |
| 关联 → 饮水更加规律 | 支持 | 支持 |
| 关联 → 头痛天数减少 | 支持 | 未收录 |
| 关联 → 记录完成率提高 | 未收录 | 支持 |

“未收录”只表示该来源在样例数据中没有对应记录，不表示反驳、无效或证据不足。

## 比较两个来源

从仓库根目录运行，显式选择来源 ID 和各自版本：

```bash
medgraph compare-source-relations "补水提醒计划" \
  synthetic-hydration-comparison-source-a \
  synthetic-hydration-comparison-source-b \
  --input examples/source_relation_compare/records.jsonl \
  --format markdown \
  --output source-relation-comparison.md \
  --first-source-version 1 \
  --second-source-version 1
```

命令对照指定 JSONL 中同一概念在两个选定来源内的全部直接关系。`--first-source-version` 与 `--second-source-version` 分别消歧第一个和第二个来源的版本；当某来源存在多个版本时应显式传入对应选项。`--format markdown` 选择 Markdown，`--output` 指定报告文件。样例预期内容为甲、乙的共同关系、甲独有关系和乙独有关系。

可以把概念替换为样例中未出现的名称，核对无匹配概念状态：

```bash
medgraph compare-source-relations "仅用于无匹配状态验证的合成概念" \
  synthetic-hydration-comparison-source-a \
  synthetic-hydration-comparison-source-b \
  --input examples/source_relation_compare/records.jsonl \
  --format markdown \
  --output unmatched-concept.md \
  --first-source-version 1 \
  --second-source-version 1
```

概念无匹配时应明确报告无匹配，不得猜测实体或补造关系。来源缺少某条关系不代表反驳或无效；报告只复述本地输入中所选来源的已有记录，不联网补充资料。以上全是软件演示用虚构材料，不适用于诊断、治疗、疗效推断或临床决策。
