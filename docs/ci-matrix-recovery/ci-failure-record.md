# Python 矩阵 CI 故障记录

## 官方运行 50304812621

- 提交：`fd914466d2d391dcd77352d07534f8dca4560fc7`，触发时间：2026-12-18。
- `test (3.12)` 是实际失败作业，失败步骤为 `Run Ruff lint check`。
- `test (3.11)` 与 `test (3.10)` 均由矩阵 fail-fast 在 3.12 失败后取消；两者不是独立测试失败。官方注解显示 3.11 在 Checkout 时取消，3.10 在依赖安装步骤取消。
- 官方页面只向未登录访问者显示作业注解，不提供完整日志；本地 GitHub CLI 未登录，未认证日志 API 请求受限。因此这里不把本地回放日志冒充为该运行的完整官方日志。
- 官方运行页面：<https://github.com/zhyzx35607/medgraph-agent/actions/runs/50304812621>。

## 本地回放与修复

- 对提交 `41449c6` 的 Python 3.10.22 本地回放记录了 Ruff 根因：`EXE001 Shebang is present but file is not executable`，位置为冒烟脚本首行。
- 原回放的 3.10 pytest、基准、CLI 命令冒烟步骤通过；Ruff 因上述错误失败。其后浏览器冒烟由于本地 Chromium 临时目录的 socket 路径过长而失败，且后续步骤未完成。这是本地环境差异，不是指定官方运行的作业日志或成功证据。
- 修复是为 `scripts/smoke_python_matrix_recovery.py` 设置可执行位；保留 shebang 与完整 Ruff 检查目标，不缩小检查范围。

## 工作流差异核对

- Ruff 命令只在原有目标列表末尾新增 `scripts/smoke_python_matrix_recovery.py`；其他目标均保留。
- 在 PubMed NBIB 冒烟步骤后新增对该正式 CLI 冒烟脚本的执行。
- Python 3.10/3.11/3.12 矩阵、pytest、既有断言、浏览器步骤及 `compose-smoke` 均保留；未移除或弱化检查。

原始本地回放含机器路径及大量与故障无关的输出，已删除，避免把未脱敏环境日志入库。上述精简记录仅保留诊断所需信息。
