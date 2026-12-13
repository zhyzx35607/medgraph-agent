# 首次就诊到下次复诊：虚构示例

这里的患者 `demo-linlan`、就诊日期、问题和本人记录均为虚构的脱敏演示数据，不对应真实个人或真实医疗建议。`first-visit.json` 是提问单本地存储格式的首诊样例：前两项仍未解决，第三项已解决。将样例复制到临时位置后启动工作台，不会覆盖你平时的本地数据。

## 浏览器操作

1. 按下方“可复制命令”在第一个终端准备临时样例数据并启动工作台；保持服务运行，然后打开 `http://127.0.0.1:8000/`，在患者详情选择示例患者林岚，进入“就诊提问单”。
2. 选择 `2026-12-01` 的首诊样例，核对每题的本人答复和“已携带”“已与医生沟通”“已解决”状态。未解决的前两题可继续跟进；第三题不会作为未解决项出现。
3. 创建日期为 `2026-12-20` 的复诊提问单，选择要继续讨论的问题。新问题保留原主题、已记录答复和问题来源；可在新清单中补充本次答复并更新状态。
4. 将某一延续问题标为已解决，再准备更晚日期的提问单；该问题不再出现在未解决候选中，其他未解决问题仍可选择。

## 可复制命令

以下命令适用于 macOS/Linux，需 Python 3.10 或更高版本。在仓库根目录的第一个终端创建并激活虚拟环境、安装项目，将示例数据装入临时文件并启动本地服务；保持该终端运行：

```bash
venv_dir="$(mktemp -d)/venv"
python3 -m venv "$venv_dir"
source "$venv_dir/bin/activate"
python -m pip install -e .
example_data_dir="$(mktemp -d)"
export MEDGRAPH_VISIT_QUESTION_LISTS_PATH="$example_data_dir/visit-question-lists.json"
cp examples/visit_followup/first-visit.json "$MEDGRAPH_VISIT_QUESTION_LISTS_PATH"
medgraph serve
```

在第二个终端，从虚构患者的首诊记录读取未解决候选。结果应包含 `sample-question-headache-log` 和 `sample-question-contact-clinic`，不包含已解决的 `sample-question-records`：

```bash
curl -fsS 'http://127.0.0.1:8000/api/visit-question-lists/follow-up-candidates?patient_id=demo-linlan&before_date=2026-12-20' | python3 -m json.tool
```

新建复诊提问单时，把要延续的问题 ID 放入 `follow_up_question_ids`。下面示例选择第一题；第二题仍留在未解决候选中：

```bash
base_url='http://127.0.0.1:8000'
created_list="$(curl -fsS -X POST "$base_url/api/visit-question-lists" \
  -H 'Content-Type: application/json' \
  -d '{"patient_id":"demo-linlan","visit_date":"2026-12-20","topic":"复诊准备","follow_up_question_ids":["sample-question-headache-log"]}')"
list_id="$(printf '%s' "$created_list" | python3 -c 'import json,sys; print(json.load(sys.stdin)["list"]["id"])')"
question_id="$(printf '%s' "$created_list" | python3 -c 'import json,sys; print(json.load(sys.stdin)["list"]["questions"][0]["id"])')"
printf '%s\n' "$created_list" | python3 -m json.tool
```

复诊后可保存本人记录的答复及状态。这里将延续的问题标记为已沟通、已携带但仍未解决；该操作只更新个人提问单：

```bash
curl -fsS -X PATCH "$base_url/api/visit-question-lists/$list_id/questions/$question_id?patient_id=demo-linlan" \
  -H 'Content-Type: application/json' \
  -d '{"answer":"本人记录：本次已补充讨论，仍有内容待核对。","communicated":true,"carried":true,"resolved":false}' \
  | python3 -m json.tool
```

再次查询 `before_date=2026-12-27` 的候选时，该题仍可继续延续。将上述请求中的 `"resolved":false` 改为 `true` 后，它会从未解决候选中移除。所有日期和答复仅为可替换的虚构示例。

## 真实浏览器冒烟

仓库提供复诊流程的真实 Chromium 验收脚本，可从命令行启动本地工作台，操作虚构提问单页面，检查未解决问题筛选、选择延续问题、答复与状态保存及打印预览。首次运行前先安装项目依赖；还需要 Node.js 和 Chromium。若 Chromium 不在默认位置，可设置 `CHROME_BIN`：

```bash
python3 -m pip install -e .
python3 scripts/smoke_visit_followup.py
```

脚本使用临时数据目录，运行后会清理。也可运行 API 层的提问单测试：

```bash
python3 -m pytest -q tests/test_visit_question_lists_web.py
```

## 真实浏览器验收记录

2026-12-13 在本仓库提交上使用本地 Chromium 实跑。下面命令会由脚本自行启动本地 Uvicorn 工作台、临时数据和真实 Chromium 浏览器；没有使用模拟 API 或浏览器接口替身：

```bash
CHROME_BIN=/root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  python3 scripts/smoke_visit_followup.py
```

实跑退出码为 `0`。脚本断言结果：

- 在浏览器中修改首诊问题状态并保存答复，读取服务端数据确认已写入；重启服务后再次确认答复和状态仍持久化。
- 候选仅含未解决问题；已解决问题不出现，且从两个未解决候选中只勾选一个、取消另一个。
- 新建的复诊清单仅含选中问题，清单和问题副本均为独立 ID；编辑副本并重启后恢复成功，首诊问题及答复保持不变。
- 通过真实页面打印生成 PDF，并用 `pdftotext` 确认含本次选中问题、复诊日期和必要答复摘要；不含已解决问题、未选问题及未选候选。

该次运行报告生成有效截图和 PDF，PDF 为 202690 字节；脚本运行结束后会清理临时服务和数据目录。
