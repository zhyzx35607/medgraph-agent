# 离线证据正文检索样例

本目录完全由合成资料组成，不含真实患者、真实研究结果或临床建议。`records.jsonl` 使用现有证据关系 JSONL 格式，无需密钥、网络或外部服务。所有来源的版本均为 `1`；空 `locator` 表示没有可打开的外部文件，不应尝试补取原文。

资料与验证用词约定：

- 正文连续短语 `午后短时步行` 不在实体标签中，可用于区分正文检索与实体名称检索。
- `synthetic-text-search-walking-pilot` 的同一原文片段关联三条关系，包含 `步行提醒计划 → 关联 → 活动记录完整度`、反向的 `活动记录完整度 → 观察结果来自 → 步行提醒计划`，以及不同类型的 `虚构步行试点 → 观察主题 → 步行提醒计划`。
- `synthetic-text-search-walking-copy` 故意使用与试点来源相同的文字，但具有独立来源 ID；检索结果和出处不能仅因文字相同而合并。
- 前两个来源的合成原文保存在记录的 `text` 中，导入后成为可检索的 `provenance.text`；省略区间时使用整个文本，字符位置从 `0` 开始、左闭右开。
- `synthetic-text-search-uncollected` 的 `text` 仅含一个空格，代表没有收录可检索的原文。空格让该记录符合现有导入器的非空区间要求，不是可供补写的摘录。其原文缺失说明只保存在元数据中，不能作为正文命中，也不会根据实体或关系补造原文。
- 零命中用词为 `零命中紫色风筝`；它不出现在 `records.jsonl` 中。

从仓库根目录运行已安装的正式入口：

```bash
medgraph evidence-graph --input examples/evidence-text-search/records.jsonl \
  --search-text '午后短时步行' --format markdown
medgraph evidence-graph --input examples/evidence-text-search/records.jsonl \
  --entity entity:35745e4c63766b79faad --depth 1 --format markdown
```

检索应得到两个独立来源的命中，其中试点来源的同一片段保留三条关系。范围统计为三个来源版本、五条关系、三个去重证据片段、两个可检索片段和一个原文缺失片段；没有可检索原文的来源版本为一个。独立入口 `evidence-graph` 支持相同参数。

共享实体的固定标识如下。identity 由导入器转换为稳定实体 ID，不应直接当作 CLI 的实体 ID 使用；处理自己的资料时应从实际搜索结果选取实体 ID。

| 实体 | identity | CLI 实体 ID |
| --- | --- | --- |
| 步行提醒计划 | `intervention:walking-reminder-plan` | `entity:35745e4c63766b79faad` |
| 活动记录完整度 | `outcome:activity-record-completeness` | `entity:e5f0bdbb463b3be44d23` |
| 虚构步行试点 | `study:synthetic-walking-pilot` | `entity:04b6e93de3c7221a0f83` |
| 短期观察措辞 | `concept:short-term-observation-wording` | `entity:913b1f3551b6ce7828f4` |
