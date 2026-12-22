"""通过正式安装 CLI 和断网浏览器验证离线关系证据图。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

CONCEPT = "虚构指标甲"
FOCUS_LABEL = "虚构指标甲<>&\"'"
SOURCE_IDS = {"source-a", "source-b"}
NOTICE = "仅用于知识整理，不构成诊断或治疗建议。"


class ChineseArgumentParser(argparse.ArgumentParser):
    def format_help(self) -> str:
        return (
            super()
            .format_help()
            .replace("usage:", "用法：", 1)
            .replace("options:", "选项：")
            .replace("optional arguments:", "选项：")
        )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(
    artifacts: Path,
    name: str,
    command: list[str],
    environment: dict[str, str],
    *,
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    actual_command = shlex.join(command)
    print(f"执行：{actual_command}", flush=True)
    (artifacts / f"{name}.command.txt").write_text(actual_command + "\n", encoding="utf-8")
    try:
        result = subprocess.run(
            command,
            cwd=artifacts,
            env=environment,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        for stream in ("stdout", "stderr"):
            output = getattr(error, stream) or ""
            if isinstance(output, bytes):
                output = output.decode("utf-8", errors="replace")
            (artifacts / f"{name}.{stream}.txt").write_text(output, encoding="utf-8")
        (artifacts / f"{name}.exit-code.txt").write_text("timeout\n", encoding="utf-8")
        raise RuntimeError(f"命令 {name} 超过 {timeout} 秒；输出已保留") from error
    except OSError as error:
        (artifacts / f"{name}.stderr.txt").write_text(str(error), encoding="utf-8")
        (artifacts / f"{name}.exit-code.txt").write_text("not-started\n", encoding="utf-8")
        raise
    for stream in ("stdout", "stderr"):
        (artifacts / f"{name}.{stream}.txt").write_text(getattr(result, stream), encoding="utf-8")
    (artifacts / f"{name}.exit-code.txt").write_text(f"{result.returncode}\n", encoding="utf-8")
    require(result.returncode == 0, f"命令 {name} 失败：\n{result.stdout}\n{result.stderr}")
    print(f"通过：{name}（退出码 0）", flush=True)
    return result


def install_project(repository: Path, artifacts: Path, temporary: Path) -> tuple[dict[str, str], Path]:
    staged_source = temporary / "source"
    staged_source.mkdir()
    for filename in ("pyproject.toml", "README.md"):
        shutil.copy2(repository / filename, staged_source / filename)
    for package in ("medgraph_agent", "src"):
        shutil.copytree(
            repository / package,
            staged_source / package,
            ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
        )
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    environment.update(
        TMPDIR=str(temporary),
        PIP_CACHE_DIR=str(temporary / "pip-cache"),
        PYTHONPYCACHEPREFIX=str(temporary / "pycache"),
        PYTHONIOENCODING="utf-8",
        PYTHONNOUSERSITE="1",
    )
    virtual_environment = temporary / "venv"
    print(f"隔离安装环境：{virtual_environment}", flush=True)
    run(artifacts, "create-venv", [sys.executable, "-m", "venv", str(virtual_environment)], environment)
    python = virtual_environment / "bin" / "python"
    wheels = artifacts / "wheels"
    wheels.mkdir()
    run(
        artifacts,
        "build-wheel",
        [
            str(python), "-m", "pip", "wheel", "--disable-pip-version-check", "--no-cache-dir",
            "--no-deps", "--wheel-dir", str(wheels), str(staged_source),
        ],
        environment,
        timeout=600,
    )
    built_wheels = list(wheels.glob("medgraph_agent-*.whl"))
    require(len(built_wheels) == 1, "临时源码没有构建出唯一 MedGraph 分发包")
    run(
        artifacts,
        "install-wheel",
        [
            str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir",
            str(built_wheels[0]),
        ],
        environment,
        timeout=600,
    )
    layout_result = run(
        artifacts,
        "installed-layout",
        [
            str(python), "-I", "-c",
            (
                "import evidence_graph, json, medgraph_agent, sys; "
                "print(json.dumps({'prefix': sys.prefix, 'packages': "
                "[evidence_graph.__file__, medgraph_agent.__file__]}))"
            ),
        ],
        environment,
    )
    require(not layout_result.stderr, f"安装位置验证产生错误输出：{layout_result.stderr}")
    layout = json.loads(layout_result.stdout)
    require(Path(layout["prefix"]).resolve() == virtual_environment.resolve(), "未使用隔离虚拟环境")
    for package_path in layout["packages"]:
        require(
            Path(package_path).resolve().is_relative_to(virtual_environment.resolve()),
            f"导入包来自工作区而非安装分发包：{package_path}",
        )
    for executable in ("medgraph", "evidence-graph"):
        require((virtual_environment / "bin" / executable).is_file(), f"安装后缺少命令：{executable}")
    write_json(
        artifacts / "installation.json",
        {"venv": str(virtual_environment), "staged_source": str(staged_source), "wheel": str(built_wheels[0]),
         "installed_layout": layout, "working_directory": str(artifacts)},
    )
    return environment, virtual_environment


def load_records(path: Path) -> list[dict[str, Any]]:
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    require(len(records) == 5 and all(isinstance(record, dict) for record in records), "正式样例应有五条记录")
    require({record["source_id"] for record in records} == SOURCE_IDS, "正式样例应只含 source-a/source-b")
    direct = [record for record in records if record["subject"] == FOCUS_LABEL]
    require(len(direct) == 4, "样例应有四条中心实体的一跳关系记录")
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for record in direct:
        grouped.setdefault((record["subject"], record["predicate"], record["object"]), []).append(record)
    shared = [group for group in grouped.values() if len(group) == 2]
    require(len(shared) == 1 and len(grouped) == 3, "样例应含一条双来源关系及两条来源专属关系")
    require({record["source_id"] for record in shared[0]} == SOURCE_IDS, "共享关系没有保留双来源")
    require({record["polarity"] for record in shared[0]} == {"supports", "refutes"}, "共享关系缺少立场对照")
    require(any(not record["text"] and not record.get("locator") for record in direct), "样例缺少缺文缺定位记录")
    require(any("<img" in record["text"] for record in records), "样例缺少 HTML 属性注入样式的原文字符")
    require(any("</script><script>" in record["text"] for record in records), "样例缺少脚本闭合样式的原文字符")
    remote = [record for record in records if record not in direct]
    require(
        len(remote) == 1 and remote[0]["subject"] in {record["object"] for record in direct}
        and remote[0]["object"] not in {record["object"] for record in direct},
        "样例缺少仅通过一跳邻居连接的二跳实体",
    )
    return records


def expected_edges(graph: dict[str, Any], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    require(graph.get("disclaimer") == NOTICE, "正式导入 JSON 缺少用途声明")
    entities = graph["entities"]
    labels = {entity["label"]: entity["id"] for entity in entities}
    expected_labels = {record[side] for record in records for side in ("subject", "object")}
    require(set(labels) == expected_labels and len(entities) == len(labels), "导入实体标签或数量与样例不符")
    shared_records = [
        record for record in records
        if record["subject"] == FOCUS_LABEL and record["predicate"] == "伴随记录<>&\"'"
    ]
    require(len(shared_records) == 2, "样例缺少两条共享关系记录")
    conflicting_record = shared_records[1]
    expected_diagnostics = [{
        "code": "conflicting_claims",
        "severity": "warning",
        "record_index": records.index(conflicting_record),
        "message": (
            f"Contradictory polarity retained for {labels[conflicting_record['subject']]} "
            f"{conflicting_record['predicate']} {labels[conflicting_record['object']]}"
        ),
    }]
    require(
        graph.get("diagnostics") == expected_diagnostics,
        f"正式导入诊断与预期的立场冲突 warning 不符：{graph.get('diagnostics')}",
    )
    require(len(graph["claims"]) == len(records), "正式导入器未保留全部关系记录")
    sources: dict[tuple[str, str], dict[str, Any]] = {}
    remaining = list(graph["claims"])
    resolved: list[dict[str, Any]] = []
    for record in records:
        source = {
            "id": record["source_id"], "version": record["source_version"],
            "locator": record.get("locator", ""), "metadata": record.get("metadata", {}),
        }
        key = (source["id"], source["version"])
        require(key not in sources or sources[key] == source, "样例同一来源版本的信息不一致")
        sources[key] = source
        start = record.get("start", 0)
        end = record.get("end", len(record["text"]))
        reference = {
            "source_id": record["source_id"], "source_version": record["source_version"],
            "start": start, "end": end, "text": record["text"][start:end],
        }
        expected = {
            "subject_id": labels[record["subject"]], "predicate": record["predicate"],
            "object_id": labels[record["object"]], "polarity": record["polarity"],
            "confidence": record["confidence"], "provenance": [reference],
            "interpretation": "extracted_association",
        }
        matching = [claim for claim in remaining if {key: value for key, value in claim.items() if key != "id"} == expected]
        require(len(matching) == 1, f"正式导入未逐字保留关系或出处：{record['source_id']} / {record['predicate']}")
        claim = matching[0]
        remaining.remove(claim)
        resolved.append({
            **claim,
            "provenance": [{**reference, "locator": source["locator"], "metadata": source["metadata"],
                            "resolution": "resolved"}],
        })
    require(not remaining, "正式导入中出现额外关系记录")
    require(
        sorted(graph["sources"], key=lambda source: (source["id"], source["version"]))
        == [sources[key] for key in sorted(sources)],
        "正式导入未完整保留来源 ID、版本、定位及元数据",
    )
    return sorted(resolved, key=lambda edge: edge["id"])


def browser_candidates(playwright: Any) -> list[Path]:
    candidates: list[Path] = []
    configured = os.environ.get("CHROME_BIN")
    if configured:
        expanded = os.path.expandvars(os.path.expanduser(configured))
        candidates.append(Path(shutil.which(expanded) or expanded))
    candidates.append(Path(playwright.chromium.executable_path))
    cache_roots = [Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "ms-playwright"]
    browsers_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if browsers_path and browsers_path != "0":
        cache_roots.insert(0, Path(browsers_path).expanduser())
    for cache in cache_roots:
        for pattern in (
            "chromium-*/chrome-linux*/chrome", "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
            "chromium_headless_shell-*/chrome-linux*/headless_shell",
        ):
            candidates.extend(sorted(cache.glob(pattern), reverse=True))
    candidates.extend(sorted((Path.home() / ".cache/puppeteer/chrome").glob("*/chrome-linux*/chrome"), reverse=True))
    for executable in ("google-chrome", "google-chrome-stable"):
        installed = shutil.which(executable)
        if installed:
            candidates.append(Path(installed))
    candidates.extend([
        Path("/opt/google/chrome/chrome"),
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ])
    available: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved not in available and resolved.is_file() and os.access(resolved, os.X_OK):
            available.append(resolved)
    return available


def panel_fields(panel: Any) -> list[dict[str, str]]:
    return panel.locator("dl").evaluate_all(
        "lists => lists.map(list => Object.fromEntries(Array.from(list.querySelectorAll('dt')).map(term => "
        "[term.textContent, term.nextElementSibling.textContent])))"
    )


def verify_edge(page: Any, edge: dict[str, Any], graph: dict[str, Any]) -> dict[str, Any]:
    panel = page.locator("#detail-panel")
    labels = {node["id"]: node["label"] for node in graph["nodes"]}
    related = [
        candidate for candidate in graph["edges"]
        if all(candidate[key] == edge[key] for key in ("subject_id", "predicate", "object_id"))
    ]
    expected = [{"方向": f"{edge['subject_id']} → {edge['object_id']}", "关系": edge["predicate"]}]
    references: list[dict[str, Any]] = []
    for claim in related:
        expected.append({"关系 ID": claim["id"], "立场": claim["polarity"], "置信度": f"{claim['confidence']:g}"})
        for reference in claim["provenance"]:
            expected.append({
                "来源 ID": reference["source_id"], "版本": reference["source_version"] or "版本未确定",
                "定位": reference["locator"] or "定位未提供",
                "字符范围": f"[{reference['start']}, {reference['end']})", "来源解析": reference["resolution"],
                **reference["metadata"],
            })
            references.append(reference)
    require(panel_fields(panel) == expected, f"点击关系后字段、立场、置信度或全部出处不符：{edge['id']}")
    require(
        panel.locator("h3").first.text_content() == f"{labels[edge['subject_id']]} → {labels[edge['object_id']]}",
        "详情未按原始关系方向显示中文实体名称",
    )
    require(
        panel.locator("blockquote").all_text_contents() == [reference["text"] or "原文未收录" for reference in references],
        "详情原文未逐字显示，或缺失原文没有明确提示",
    )
    selected = page.locator("path.graph-edge.selected")
    require(selected.count() == 1 and selected.get_attribute("data-edge-path") == edge["id"], "所点关系未高亮")
    links = panel.get_by_role("link", name="查看来源版本", exact=True)
    require(links.count() == len(references), "详情未对全部出处提供来源版本链接")
    for index, reference in enumerate(references):
        source_index = next(
            position for position, source in enumerate(graph["sources"], start=1)
            if (source["id"], source["version"]) == (reference["source_id"], reference["source_version"])
        )
        anchor = f"#source_{source_index}"
        require(links.nth(index).get_attribute("href") == anchor, "来源链接跳转到错误版本")
        links.nth(index).click()
        require(urlsplit(page.url).fragment == anchor[1:], "实际点击来源链接未跳转到来源表格")
        require(page.locator(anchor).is_visible(), "来源表格目标不可见")
    return {"id": edge["id"], "claim_ids": [claim["id"] for claim in related],
            "provenance_count": len(references), "verified_fields": expected}


def verify_page(
    page: Any,
    path: Path,
    imported: dict[str, Any],
    all_edges: list[dict[str, Any]],
    records: list[dict[str, Any]],
    source_id: str | None,
    screenshots: list[str],
) -> dict[str, Any]:
    print(f"断网浏览器打开：{path.as_uri()}", flush=True)
    page.goto(path.as_uri(), wait_until="load")
    require(urlsplit(page.url).scheme == "file", "浏览器没有使用 file:// 打开导出文件")
    require(page.evaluate("navigator.onLine") is False, "浏览器上下文未处于断网状态")
    graph_data = page.locator("script#graph-data").text_content()
    require(graph_data is not None, "HTML 缺少内嵌图谱数据")
    graph = json.loads(graph_data)
    focus = next(entity for entity in imported["entities"] if entity["label"] == FOCUS_LABEL)
    edges = [
        edge for edge in all_edges
        if focus["id"] in (edge["subject_id"], edge["object_id"])
        and (source_id is None or all(reference["source_id"] == source_id for reference in edge["provenance"]))
    ]
    node_ids = {endpoint for edge in edges for endpoint in (edge["subject_id"], edge["object_id"])}
    sources = [source for source in imported["sources"] if source_id is None or source["id"] == source_id]
    expected_nodes = [
        {**entity, "depth": 0 if entity["id"] == focus["id"] else 1, "is_center": entity["id"] == focus["id"]}
        for entity in imported["entities"] if entity["id"] in node_ids
    ]
    require(graph.get("query") == CONCEPT and graph.get("depth") == 1, "省略 --depth 时未默认导出一跳关系")
    require(
        graph.get("status") == "ok" and graph.get("diagnostics") == imported["diagnostics"],
        "HTML 导出状态或诊断异常",
    )
    require(graph.get("matched_entity_ids") == [focus["id"]], "查询没有唯一匹配中文中心实体")
    require(graph["edges"] == edges, "HTML 的关系、出处或来源过滤结果与样例不符")
    require(
        sorted(graph["nodes"], key=lambda node: node["id"]) == sorted(expected_nodes, key=lambda node: node["id"]),
        "HTML 没有裁剪来源专属节点或二跳节点",
    )
    require(graph["sources"] == sorted(sources, key=lambda source: (source["id"], source["version"])), "HTML 来源未裁剪")
    require(graph.get("disclaimer") == NOTICE and NOTICE in page.locator("body").inner_text(), "HTML 缺少用途声明")
    require(page.locator("html").get_attribute("lang") == "zh-CN", "HTML 没有声明中文")
    require(page.locator(".graph-node").count() == len(node_ids), "关系图节点数不符")
    buttons = page.locator(".edge-label[data-edge-id]")
    require(buttons.count() == len(edges), "关系图按钮数不符")
    buttons_by_id = {
        buttons.nth(index).get_attribute("data-edge-id"): buttons.nth(index)
        for index in range(buttons.count())
    }
    require(set(buttons_by_id) == {edge["id"] for edge in edges}, "关系图按钮 ID 与内嵌关系不符")
    for index, source in enumerate(graph["sources"], start=1):
        cells = page.locator(f"#source_{index} td").all_text_contents()
        require(cells[:3] == [source["id"], source["version"], source["locator"] or "定位未提供"], "来源表格字段不符")
        require(len(cells) == 4 and json.loads(cells[3]) == source["metadata"], "来源表格元数据未逐字保留")
    require(page.locator('tr[id^="source_"]').count() == len(sources), "来源表格泄漏未选来源")
    table_rows = page.locator("table").first.locator("tbody > tr")
    require(table_rows.count() == len(edges), "静态关系证据表没有保留全部一跳记录")
    clicked = []
    shared_captured = False
    for index, edge in enumerate(edges):
        button = buttons_by_id[edge["id"]]
        button.click()
        require(button.get_attribute("aria-pressed") == "true", "点击关系未更新选择状态")
        result = verify_edge(page, edge, graph)
        clicked.append(result)
        cells = table_rows.nth(index).locator("td")
        labels = {node["id"]: node["label"] for node in graph["nodes"]}
        require(cells.nth(0).text_content() == f"{labels[edge['subject_id']]} → {labels[edge['object_id']]}", "证据表方向错误")
        require(cells.nth(1).locator("button").text_content() == edge["predicate"], "证据表谓词未逐字显示")
        require(
            cells.nth(2).locator("blockquote").all_text_contents()
            == [reference["text"] or "原文未收录" for reference in edge["provenance"]],
            "静态证据表原文或缺文提示不符",
        )
        if not shared_captured and any(character in edge["predicate"] for character in "<>&"):
            screenshot = path.with_name(f"{path.stem}-shared.png")
            page.screenshot(path=str(screenshot), full_page=True)
            screenshots.append(str(screenshot))
            shared_captured = True
        if source_id is None and any(not reference["text"] for reference in edge["provenance"]):
            screenshot = path.with_name(f"{path.stem}-missing-provenance.png")
            page.screenshot(path=str(screenshot), full_page=True)
            screenshots.append(str(screenshot))
    require(shared_captured, "没有实际点击并截图包含 HTML 特殊字符的共享关系")
    table_rows.first.locator("button[data-edge-id]").click()
    verify_edge(page, edges[0], graph)
    node_checks = []
    for index, node in enumerate(graph["nodes"]):
        button = page.locator(".graph-node").nth(index)
        require(button.get_attribute("data-node-id") == node["id"], "节点按钮 ID 不符")
        button.click()
        panel = page.locator("#detail-panel")
        expected_fields = {"实体 ID": node["id"], "类型": node["kind"], "深度": str(node["depth"])}
        if node["aliases"]:
            expected_fields["别名"] = "、".join(node["aliases"])
        require(panel_fields(panel) == [expected_fields], "点击实体没有显示正确 ID、类型和深度")
        require(panel.locator("h3").first.text_content() == node["label"], "中文或 HTML 特殊字符实体名未逐字显示")
        related = [edge for edge in edges if node["id"] in (edge["subject_id"], edge["object_id"])]
        labels = {candidate["id"]: candidate["label"] for candidate in graph["nodes"]}
        expected_buttons = [
            f"{'出向 →' if edge['subject_id'] == node['id'] else '入向 ←'} {edge['predicate']} · "
            f"{labels[edge['object_id'] if edge['subject_id'] == node['id'] else edge['subject_id']]} · {edge['polarity']}"
            for edge in related
        ]
        require(panel.locator(".detail-relation").all_text_contents() == expected_buttons, "实体详情方向或一跳关系不符")
        panel.locator(".detail-relation").first.click()
        verify_edge(page, related[0], graph)
        require(page.locator(".graph-node").count() == len(node_ids), "点击邻居后意外展开了二跳节点")
        node_checks.append({"id": node["id"], "depth": node["depth"], "relationship_count": len(related)})
    body = page.locator("body").inner_text()
    for record in records:
        if record["subject"] != FOCUS_LABEL:
            for forbidden in (record["object"], record["predicate"], record["text"]):
                require(forbidden not in body, "一跳 HTML 泄漏二跳实体、关系或原文")
        if source_id is not None and record["source_id"] != source_id:
            for forbidden in (record["source_id"], record.get("metadata", {}).get("标题"), record["text"]):
                if forbidden:
                    require(forbidden not in body, f"来源过滤泄漏了其他来源内容：{forbidden}")
    require(page.locator("script").count() == 2 and page.locator("svg").count() == 1, "原文字符被解释为脚本或 SVG")
    require(page.locator("img, iframe, object, embed, script[src], [onerror], [onload]").count() == 0, "原文字符形成了可执行 DOM")
    require(page.evaluate("window.__evidenceInjected === undefined"), "原文中的脚本已被执行")
    print(f"通过：{path.name}；{len(node_ids)} 个一跳实体、{len(edges)} 条记录、{len(sources)} 个来源版本", flush=True)
    return {"file": str(path), "source_filter": source_id, "node_count": len(node_ids), "edge_count": len(edges),
            "source_count": len(sources), "clicked_edges": clicked, "clicked_nodes": node_checks}


def verify_browser(
    artifacts: Path,
    exports: list[tuple[Path, str | None]],
    imported: dict[str, Any],
    edges: list[dict[str, Any]],
    records: list[dict[str, Any]],
) -> list[str]:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright Python 驱动；请先运行 python -m pip install playwright；不会下载浏览器") from error
    report: dict[str, Any] = {
        "status": "failed", "offline": True, "pages": [], "external_requests": [], "console_errors": [],
        "page_errors": [], "dialogs": [], "launch_failures": [], "screenshots": [],
    }
    try:
        with sync_playwright() as playwright:
            candidates = browser_candidates(playwright)
            require(bool(candidates), "未找到现有 Chrome；请设置 CHROME_BIN 或提供已有浏览器缓存（不会下载浏览器）")
            browser = None
            for candidate in candidates:
                print(f"使用已有浏览器启动 Playwright：{candidate}", flush=True)
                try:
                    browser = playwright.chromium.launch(executable_path=str(candidate), headless=True, args=["--no-sandbox"])
                except PlaywrightError as error:
                    report["launch_failures"].append({"executable": str(candidate), "error": str(error)})
                    continue
                report.update(browser_executable=str(candidate), browser_version=browser.version)
                break
            require(browser is not None, "现有浏览器均无法启动；请查阅 browser-report.json，不会自动下载浏览器")
            context = browser.new_context(viewport={"width": 1600, "height": 1100}, offline=True, service_workers="block")

            def external(url: str) -> bool:
                return urlsplit(url).scheme not in {"file", "data", "about", "blob"}

            def intercept(route: Any) -> None:
                if external(route.request.url):
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", intercept)
            context.on("request", lambda request: report["external_requests"].append(request.url) if external(request.url) else None)
            page = context.new_page()
            page.set_default_timeout(10_000)
            page.on("console", lambda message: report["console_errors"].append({"page": page.url, "text": message.text}) if message.type == "error" else None)
            page.on("pageerror", lambda error: report["page_errors"].append({"page": page.url, "text": str(error)}))

            def dismiss_dialog(dialog: Any) -> None:
                report["dialogs"].append({"page": page.url, "text": dialog.message})
                dialog.dismiss()

            page.on("dialog", dismiss_dialog)
            try:
                for path, source_id in exports:
                    report["pages"].append(verify_page(page, path, imported, edges, records, source_id, report["screenshots"]))
            finally:
                context.close()
                browser.close()
            for key, label in (("external_requests", "外部请求"), ("console_errors", "console.error"),
                               ("page_errors", "pageerror"), ("dialogs", "意外对话框")):
                require(not report[key], f"离线 HTML 出现{label}：{report[key]}")
            require(len(report["screenshots"]) == 4, "没有保存默认、缺失出处及两个来源过滤版本的真实截图")
            for screenshot in report["screenshots"]:
                require(Path(screenshot).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), "浏览器截图不是实际 PNG 文件")
            report["status"] = "passed"
    except PlaywrightError as error:
        report["error"] = str(error)
        raise RuntimeError(f"Playwright 浏览器验证失败：{error}") from error
    finally:
        write_json(artifacts / "browser-report.json", report)
    return report["screenshots"]


def verify(artifacts: Path, temporary: Path) -> list[str]:
    repository = Path(__file__).resolve().parents[1]
    fixture = repository / "examples/offline_evidence_map/records.jsonl"
    original = fixture.read_bytes()
    input_path = artifacts / "records.jsonl"
    input_path.write_bytes(original)
    records = load_records(input_path)
    environment, virtual_environment = install_project(repository, artifacts, temporary)
    medgraph = str(virtual_environment / "bin" / "medgraph")
    evidence_graph = str(virtual_environment / "bin" / "evidence-graph")
    help_result = run(artifacts, "installed-cli-help", [medgraph, "evidence-graph", "--help"], environment)
    require(all(marker in help_result.stdout for marker in ("用法", "--source", "--depth", "--format")), "正式 CLI 中文帮助不完整")
    imported_path = artifacts / "imported-graph.json"
    imported_result = run(
        artifacts, "formal-jsonl-import",
        [evidence_graph, "--input", str(input_path), "--format", "json", "--output", str(imported_path)],
        environment,
    )
    require(not imported_result.stdout and not imported_result.stderr, "正式导入命令产生意外标准输出或错误输出")
    imported = json.loads(imported_path.read_text(encoding="utf-8"))
    edges = expected_edges(imported, records)
    exports: list[tuple[Path, str | None]] = []
    for name, source_id in (("default-one-hop", None), ("source-a-one-hop", "source-a"), ("source-b-one-hop", "source-b")):
        output = artifacts / f"{name}.html"
        command = [medgraph, "evidence-graph", "--input", str(input_path), "--entity", CONCEPT,
                   "--format", "html", "--output", str(output)]
        if source_id:
            command.extend(["--source", source_id])
        result = run(artifacts, name, command, environment)
        require(not result.stdout and not result.stderr, f"HTML 导出产生意外输出：{result.stdout}{result.stderr}")
        require(output.is_file() and output.stat().st_size > 0, f"正式 CLI 未生成 HTML：{output}")
        exports.append((output, source_id))
    screenshots = verify_browser(artifacts, exports, imported, edges, records)
    require(input_path.read_bytes() == original and fixture.read_bytes() == original, "冒烟验证修改了 JSONL 输入")
    write_json(artifacts / "summary.json", {
        "status": "passed", "fixture": str(fixture), "input_sha256": hashlib.sha256(original).hexdigest(),
        "venv": str(virtual_environment), "exports": [str(path) for path, _ in exports], "screenshots": screenshots,
        "checks": ["正式分发包隔离安装", "中文和特殊字符逐字显示", "共享关系双来源与相反立场",
                   "完整出处及来源跳转", "缺文缺定位提示", "默认一跳与来源剪枝", "离线零外部请求",
                   "console.error/pageerror 均为零", "输入未被修改"],
    })
    return screenshots


def main() -> int:
    parser = ChineseArgumentParser(
        description="隔离构建并安装 MedGraph，调用正式 CLI 导出中文一跳证据图，再以 file:// 和断网 Playwright 实际点击验证。",
        epilog="需要已有 Playwright Python 驱动；依次查找 CHROME_BIN、已有浏览器缓存、系统 Google Chrome。"
        "所有安装与截图位于 $TMPDIR；不下载浏览器，不使用工作区包导入。",
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="显示此中文帮助信息并退出")
    parser.parse_args()
    temporary_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).resolve()
    temporary_parent.mkdir(parents=True, exist_ok=True)
    artifacts = Path(tempfile.mkdtemp(prefix="medgraph-evidence-map-artifacts.", dir=temporary_parent))
    print(f"实际命令、安装记录、HTML、浏览器报告和截图保留目录：{artifacts}", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="medgraph-evidence-map-install.", dir=temporary_parent) as directory:
            screenshots = verify(artifacts, Path(directory))
    except (AssertionError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(f"离线证据地图冒烟验证失败：{error}", file=sys.stderr)
        print(f"实际命令与诊断保留目录：{artifacts}", file=sys.stderr)
        return 1
    print("离线证据地图冒烟验证通过：双来源全部出处、立场置信度、中文特殊字符、缺文缺定位、一跳与来源剪枝。")
    print("真实断网浏览器：外部请求 0，console.error 0，pageerror 0；未下载浏览器。")
    for screenshot in screenshots:
        print(f"真实截图：{screenshot}")
    print(f"完整证据目录：{artifacts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
