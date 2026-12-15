#!/usr/bin/env node

// 在真实 Chromium 中检查时间线筛选、来源链接和打印预览。
import { spawn } from "node:child_process";
import { mkdtemp, rm, access, mkdir, readdir, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:net";

const root = process.cwd();
const patientId = "demo-linlan";

async function freePort() {
  const server = createServer();
  await new Promise((resolve, reject) => server.listen(0, "127.0.0.1", resolve).once("error", reject));
  const { port } = server.address();
  await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
  return port;
}

async function findChrome() {
  const candidates = [
    process.env.CHROME_BIN,
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    "/root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome",
    "/root/.cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell",
  ].filter(Boolean);
  for (const candidate of candidates) {
    try { await access(candidate); return candidate; } catch { /* try next */ }
  }
  throw new Error("未找到 Chromium。请安装 Chromium，或设置 CHROME_BIN。");
}

class DevTools {
  constructor(url) {
    this.socket = new WebSocket(url);
    this.nextId = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.socket.addEventListener("open", resolve, { once: true });
      this.socket.addEventListener("error", reject, { once: true });
    });
    this.socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(message.error.message));
        else resolve(message.result || {});
      }
    });
  }

  async send(method, params = {}, sessionId) {
    await this.ready;
    const id = ++this.nextId;
    const response = new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
    this.socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    return response;
  }

  async attach(targetId) {
    const { sessionId } = await this.send("Target.attachToTarget", { targetId, flatten: true });
    await Promise.all([
      this.send("Page.enable", {}, sessionId),
      this.send("Runtime.enable", {}, sessionId),
    ]);
    return sessionId;
  }

  async evaluate(expression, sessionId) {
    const response = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    }, sessionId);
    if (response.exceptionDetails) {
      throw new Error(response.exceptionDetails.exception?.description || response.exceptionDetails.text);
    }
    return response.result?.value;
  }

  async waitFor(expression, sessionId, description) {
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      if (await this.evaluate(expression, sessionId)) return;
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    const statuses = await this.evaluate(
      `Array.from(document.querySelectorAll('[role="status"]')).map((item) => item.textContent.trim()).filter(Boolean)`,
      sessionId,
    );
    const diagnostics = await this.evaluate(`({
      readyState: document.readyState,
      title: document.title,
      body: document.body?.innerText?.slice(0, 500) || '',
      patientSelect: document.querySelector('#visitTimelinePatient')?.outerHTML || '',
      statuses: Array.from(document.querySelectorAll('[role="status"]')).map((item) => item.textContent.trim()).filter(Boolean)
    })`, sessionId);
    throw new Error(`等待超时：${description}；页面诊断：${JSON.stringify(diagnostics || statuses)}`);
  }
}

async function waitForServer(baseUrl, process, details) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (process.exitCode !== null) throw new Error(`工作台提前退出，退出码 ${process.exitCode}\n${details()}`);
    try {
      const response = await fetch(`${baseUrl}/api/health`, { signal: AbortSignal.timeout(1000) });
      if (response.ok && (await response.json()).status === "ok") return;
    } catch { /* wait for the server */ }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(`工作台在 90 秒内未就绪\n${details()}`);
}

async function stop(process) {
  if (!process || process.exitCode !== null) return;
  process.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => process.once("exit", resolve)),
    new Promise((resolve) => setTimeout(() => { process.kill("SIGKILL"); resolve(); }, 5000)),
  ]);
}

async function waitForDownload(directory, filename) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const files = await readdir(directory);
    if (files.includes(filename) && !files.some((file) => file.endsWith(".crdownload"))) {
      return readFile(join(directory, filename), "utf8");
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`Markdown 下载未完成：${JSON.stringify(await readdir(directory))}`);
}

async function addSyntheticRecord(baseUrl, path, record) {
  const response = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ patient_id: patientId, ...record }),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(`${path} 返回 HTTP ${response.status}：${JSON.stringify(result)}`);
  return result;
}

async function clickSelector(devtools, sessionId, selector, index = 0) {
  await devtools.send("Page.bringToFront", {}, sessionId);
  const point = await devtools.evaluate(`(() => {
    const element = document.querySelectorAll(${JSON.stringify(selector)})[${index}];
    if (!element) return null;
    element.scrollIntoView({ block: 'center', behavior: 'instant' });
    const rect = element.getBoundingClientRect();
    const x = rect.x + rect.width / 2;
    const y = rect.y + rect.height / 2;
    const hit = document.elementFromPoint(x, y);
    if (!hit || (hit !== element && !element.contains(hit))) return null;
    window.__visitTimelineSmokeClick = { delivered: false, target: "未收到 click 事件" };
    const markClick = (event) => {
      window.__visitTimelineSmokeClick.target = event.target.id || event.target.tagName;
      if (event.target === element || element.contains(event.target)) {
        window.__visitTimelineSmokeClick.delivered = true;
        document.removeEventListener('click', markClick, { capture: true });
      }
    };
    window.__visitTimelineSmokeMarkClick = markClick;
    document.addEventListener('click', markClick, { capture: true });
    return { x, y };
  })()`, sessionId);
  if (!point) throw new Error(`找不到可见且可点击的元素：${selector}`);
  await devtools.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: point.x, y: point.y }, sessionId);
  const hoveredPoint = await devtools.evaluate(`(() => {
    const element = document.querySelectorAll(${JSON.stringify(selector)})[${index}];
    if (!element) return null;
    const rect = element.getBoundingClientRect();
    const x = rect.x + rect.width / 2;
    const y = rect.y + rect.height / 2;
    const hit = document.elementFromPoint(x, y);
    return { x, y, hit: hit?.id || hit?.tagName, matches: Boolean(hit && (hit === element || element.contains(hit))) };
  })()`, sessionId);
  if (!hoveredPoint?.matches) {
    throw new Error(`鼠标悬停后点击目标被遮挡：${selector}；命中：${JSON.stringify(hoveredPoint)}`);
  }
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mouseMoved", x: hoveredPoint.x, y: hoveredPoint.y,
  }, sessionId);
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mousePressed", x: hoveredPoint.x, y: hoveredPoint.y, button: "left", clickCount: 1,
  }, sessionId);
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: hoveredPoint.x, y: hoveredPoint.y, button: "left", clickCount: 1,
  }, sessionId);
  const clickResult = await devtools.evaluate(`(() => {
    document.removeEventListener('click', window.__visitTimelineSmokeMarkClick, { capture: true });
    const result = window.__visitTimelineSmokeClick;
    delete window.__visitTimelineSmokeClick;
    delete window.__visitTimelineSmokeMarkClick;
    return result;
  })()`, sessionId);
  if (!clickResult?.delivered) throw new Error(`Chromium 未向目标元素派发点击：${selector}；命中：${clickResult?.target}`);
}

async function waitForNewPage(devtools, previousIds, pathPart) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const { targetInfos } = await devtools.send("Target.getTargets");
    const target = targetInfos.find((item) => item.type === "page"
      && !previousIds.has(item.targetId) && item.url.includes(pathPart));
    if (target) return { target, sessionId: await devtools.attach(target.targetId) };
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  const { targetInfos } = await devtools.send("Target.getTargets");
  const openedPages = targetInfos
    .filter((item) => item.type === "page" && !previousIds.has(item.targetId))
    .map(({ targetId, url, openerId }) => ({ targetId, url, openerId }));
  throw new Error(`点击来源或打印入口后未打开页面：${pathPart}；新页面：${JSON.stringify(openedPages)}`);
}

const temporary = await mkdtemp(join(tmpdir(), "visit-timeline-browser-"));
const downloadDirectory = join(temporary, "downloads");
await mkdir(downloadDirectory);
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
const kinds = ["lab", "symptom"];
let app;
let chrome;
let devtools;
let appStderr = "";
let printTargetId;
let sourceTargetIds = [];

try {
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_REPORT_GLOSSARY_PATH: join(temporary, "report-glossaries.json"),
    MEDGRAPH_SYMPTOM_DIARY_DB: join(temporary, "symptom-diary.sqlite3"),
    MEDGRAPH_VISIT_QUESTION_LISTS_PATH: join(temporary, "visit-question-lists.json"),
    MEDGRAPH_MEDICATION_TIMELINE_NOTES: join(temporary, "medication-notes.json"),
    MEDGRAPH_MEDICATION_LIST_DB: join(temporary, "medication-list.sqlite3"),
    MEDGRAPH_MEDICATION_CHECKLIST_DB: join(temporary, "medication-checklist.sqlite3"),
    MEDGRAPH_LAB_RESULT_TRENDS_PATH: join(temporary, "lab-trends.json"),
  };
  app = spawn("python3", ["-m", "uvicorn", "medgraph_agent.web.app:app", "--host", "127.0.0.1", "--port", String(appPort)], {
    cwd: root, env: environment, stdio: ["ignore", "ignore", "pipe"],
  });
  app.stderr.setEncoding("utf8").on("data", (chunk) => { appStderr = `${appStderr}${chunk}`.slice(-5000); });
  await waitForServer(baseUrl, app, () => appStderr.trim());

  const lab = await addSyntheticRecord(baseUrl, "/api/lab-result-trends/entries", {
    date: "2024-03-12",
    analyte: "浏览器烟测虚构血红蛋白",
    value: 13.4,
    unit: "g/dL",
    institution: "虚构社区医院",
    reference_low: 12,
    reference_high: 16,
  });
  await addSyntheticRecord(baseUrl, "/api/symptom-diary/entries", {
    symptom: "浏览器烟测虚构头痛",
    occurred_at: "2024-03-19T10:30:00",
    severity: 3,
    duration_minutes: 20,
    notes: "浏览器烟测虚构症状原文",
  });
  await addSyntheticRecord(baseUrl, "/api/symptom-diary/entries", {
    symptom: "浏览器烟测范围外记录",
    occurred_at: "2024-04-02T08:00:00",
    notes: "不应出现在三月时间线",
  });

  const chromeBinary = await findChrome();
  let chromeStderr = "";
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${join(temporary, "chrome-profile")}`, "about:blank",
  ], { env: { ...process.env, HOME: temporary, XDG_CONFIG_HOME: join(temporary, "config") }, stdio: ["ignore", "ignore", "pipe"] });
  chrome.stderr.setEncoding("utf8").on("data", (chunk) => { chromeStderr = `${chromeStderr}${chunk}`.slice(-4000); });
  let version;
  const chromeDeadline = Date.now() + 45000;
  while (Date.now() < chromeDeadline) {
    if (chrome.exitCode !== null) throw new Error(`Chromium提前退出，退出码 ${chrome.exitCode}\n${chromeStderr.trim()}`);
    try {
      const response = await fetch(`${debugUrl}/json/version`, { signal: AbortSignal.timeout(500) });
      if (response.ok) { version = await response.json(); break; }
    } catch { /* Chromium is starting */ }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!version?.webSocketDebuggerUrl) throw new Error(`Chromium DevTools 未就绪\n${chromeStderr.trim()}`);

  devtools = new DevTools(version.webSocketDebuggerUrl);
  await devtools.send("Browser.setDownloadBehavior", {
    behavior: "allow",
    downloadPath: downloadDirectory,
  });
  const { targetId } = await devtools.send("Target.createTarget", { url: "about:blank" });
  const pageSession = await devtools.attach(targetId);
  await devtools.send("Page.navigate", { url: `${baseUrl}/` }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && Boolean(document.querySelector('#visitTimelinePatient option[value="${patientId}"]'))`,
    pageSession, "虚构患者加载到时间线筛选器",
  );

  const personalEntries = [
    { date: "2024-03-08", kind: "visit", title: "浏览器烟测个人复诊", institution: "虚构社区医院", summary: "复诊摘要", notes: "复诊备注" },
    { date: "2024-03-10", kind: "exam", title: "浏览器烟测个人检查", institution: "虚构影像中心", summary: "检查摘要", notes: "检查备注" },
    { date: "2024-03-12", kind: "treatment", title: "浏览器烟测个人治疗", institution: "虚构社区医院", summary: "治疗摘要", notes: "治疗备注" },
    { date: "2024-04-02", kind: "visit", title: "浏览器烟测范围外个人记录", institution: "虚构社区医院", summary: "范围外摘要", notes: "范围外备注" },
  ];
  for (const entry of personalEntries) {
    await devtools.evaluate(`(() => {
      const values = ${JSON.stringify(entry)};
      document.querySelector('#personalVisitDate').value = values.date;
      document.querySelector('#personalVisitKind').value = values.kind;
      document.querySelector('#personalVisitTitle').value = values.title;
      document.querySelector('#personalVisitInstitution').value = values.institution;
      document.querySelector('#personalVisitSummary').value = values.summary;
      document.querySelector('#personalVisitNotes').value = values.notes;
      document.querySelector('#personalVisitRecordForm').requestSubmit();
    })()`, pageSession);
    await devtools.waitFor(
      `document.querySelector('#personalVisitRecordStatus').textContent.includes('记录已保存') && document.querySelector('#personalVisitRecords').innerText.includes(${JSON.stringify(entry.title)})`,
      pageSession, `通过个人记录表单新增${entry.kind}记录`,
    );
  }
  await devtools.waitFor(
    `document.querySelector('#visitTimelinePatient option[value="${patientId}"]') && document.querySelector('#loadVisitSummaryRecordsBtn')`,
    pageSession, "个人摘要入口加载",
  );
  await devtools.evaluate(`(() => {
    document.querySelector('#visitTimelinePatient').value = ${JSON.stringify(patientId)};
    document.querySelector('#visitSummaryStart').value = '2024-03-01';
    document.querySelector('#visitSummaryEnd').value = '2024-04-30';
    document.querySelector('#loadVisitSummaryRecordsBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelectorAll('#visitSummaryRecordChoices .visit-summary-record-choice input[data-record-id]').length >= 4`,
    pageSession, "从真实患者记录载入摘要候选记录",
  );
  const summaryChoices = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitSummaryRecordChoices .visit-summary-record-choice input[data-record-id]')).map((input) => ({
    id: input.dataset.recordId,
    checked: input.checked,
    label: input.parentElement.innerText.trim(),
  }))`, pageSession);
  if (!personalEntries.every((entry) =>
    summaryChoices.some((choice) => choice.label.includes(entry.date) && choice.label.includes(entry.title)))) {
    throw new Error(`摘要未显示真实个人记录或日期：${JSON.stringify(summaryChoices)}`);
  }
  for (const title of ["浏览器烟测虚构血红蛋白", "浏览器烟测虚构头痛"]) {
    if (!summaryChoices.some((choice) => choice.label.includes(title))) {
      throw new Error(`摘要候选记录未显示时间线记录：${title}`);
    }
  }
  await devtools.evaluate(`(() => {
    const start = document.querySelector('#visitSummaryStart');
    const end = document.querySelector('#visitSummaryEnd');
    start.value = '2024-03-01';
    end.value = '2024-03-31';
    start.dispatchEvent(new Event('change', { bubbles: true }));
    end.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.evaluate("document.querySelector('#loadVisitSummaryRecordsBtn').click()", pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitSummaryStatus').textContent.includes('已载入') && document.querySelectorAll('#visitSummaryRecordChoices .visit-summary-record-choice input[data-record-id]').length > 0`,
    pageSession, "按三月日期范围重新载入摘要候选记录",
  );
  const marchChoices = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitSummaryRecordChoices .visit-summary-record-choice input[data-record-id]')).map((input) => ({
    checked: input.checked,
    label: input.parentElement.innerText.trim(),
  }))`, pageSession);
  if (!personalEntries.slice(0, 3).every((entry) =>
    marchChoices.some((choice) => choice.label.includes(entry.date) && choice.label.includes(entry.title)))
    || marchChoices.some((choice) => choice.label.includes("浏览器烟测范围外个人记录"))
    || !marchChoices.some((choice) => choice.label.includes("浏览器烟测虚构血红蛋白"))
    || !marchChoices.some((choice) => choice.label.includes("浏览器烟测虚构头痛"))) {
    throw new Error(`摘要候选记录未按三月日期范围筛选：${JSON.stringify(marchChoices)}`);
  }
  await devtools.evaluate(`(() => {
    const choices = Array.from(document.querySelectorAll('#visitSummaryRecordChoices .visit-summary-record-choice input[data-record-id]'));
    for (const input of choices) {
      input.checked = input.dataset.recordId.startsWith('lab:') || input.dataset.recordId.startsWith('symptom:');
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }
  })()`, pageSession);
  const selectedTimelineChoices = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitSummaryRecordChoices .visit-summary-record-choice input[data-record-id]:checked')).map((input) => ({
    id: input.dataset.recordId,
    label: input.parentElement.innerText.trim(),
  }))`, pageSession);
  if (selectedTimelineChoices.length !== 2
    || !selectedTimelineChoices.some((choice) => choice.id.startsWith("lab:"))
    || !selectedTimelineChoices.some((choice) => choice.id.startsWith("symptom:"))) {
    throw new Error(`摘要没有选择检验和症状时间线记录 ID：${JSON.stringify(selectedTimelineChoices)}`);
  }
  const expectedSummaryCitations = selectedTimelineChoices.map((choice) => {
    const date = choice.label.match(/\d{4}-\d{2}-\d{2}/)?.[0];
    const source = choice.label.match(/来源：([^\n]+)/)?.[1];
    if (!date || !source) throw new Error(`摘要候选记录缺少日期或来源：${JSON.stringify(choice)}`);
    return `${source} · ${date}`;
  });
  await clickSelector(devtools, pageSession, "#buildVisitSummaryBtn");
  await devtools.waitFor(
    `document.querySelector('#visitSummaryStatus').textContent.includes('摘要已生成')`,
    pageSession, "生成个人记录就诊摘要",
  );
  const summaryPreview = await devtools.evaluate(`({
    text: document.querySelector('#visitSummaryOutput').innerText,
    citations: Array.from(document.querySelectorAll('#visitSummaryOutput .visit-summary-citation a')).map((link) => link.innerText),
  })`, pageSession);
  for (const expected of ["浏览器烟测虚构血红蛋白", "结果：13.4 g/dL", "浏览器烟测虚构头痛", "浏览器烟测虚构症状原文", "2024-03-12", "2024-03-19"]) {
    if (!summaryPreview.text.includes(expected)) throw new Error(`摘要预览缺少所选个人记录或日期：${expected}`);
  }
  for (const excluded of ["浏览器烟测个人复诊", "浏览器烟测个人检查", "浏览器烟测个人治疗", "浏览器烟测范围外个人记录", "2024-04-02"]) {
    if (summaryPreview.text.includes(excluded)) throw new Error(`摘要预览包含未选或范围外记录：${excluded}`);
  }
  for (const citation of expectedSummaryCitations) {
    if (!summaryPreview.citations.includes(citation)) throw new Error(`摘要预览未保留记录来源：${citation}`);
  }
  await devtools.evaluate(`(() => {
    const notes = document.querySelector('#visitSummaryOutput textarea[data-summary-section="timeline_highlights"]');
    if (!notes) throw new Error('摘要预览没有可编辑的本人补充内容');
    notes.value = '烟测编辑的就诊补充';
    notes.dispatchEvent(new Event('input', { bubbles: true }));
  })()`, pageSession);
  const beforeSummaryPrint = await devtools.send("Target.getTargets");
  const previousSummaryPageIds = new Set(beforeSummaryPrint.targetInfos.map((target) => target.targetId));
  await clickSelector(devtools, pageSession, "#openVisitSummaryHtmlBtn");
  const summaryPrintPage = await waitForNewPage(devtools, previousSummaryPageIds, "blob:");
  sourceTargetIds.push(summaryPrintPage.target.targetId);
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes('烟测编辑的就诊补充')`,
    summaryPrintPage.sessionId, "打开包含本人编辑内容的打印预览",
  );
  const summaryPrintText = await devtools.evaluate("document.body.innerText", summaryPrintPage.sessionId);
  for (const expected of ["2024-03-12", "2024-03-19", "浏览器烟测虚构血红蛋白", "浏览器烟测虚构头痛", "烟测编辑的就诊补充"]) {
    if (!summaryPrintText.includes(expected)) throw new Error(`打印预览缺少摘要日期、来源或编辑内容：${expected}`);
  }
  if (summaryPrintText.includes("浏览器烟测个人检查") || summaryPrintText.includes("范围外个人记录")) {
    throw new Error("打印预览包含未选或日期范围之外的个人记录");
  }
  const printCitations = await devtools.evaluate(`Array.from(document.querySelectorAll('a[href^="#source-"]')).map((link) => link.innerText)`, summaryPrintPage.sessionId);
  for (const citation of expectedSummaryCitations) {
    if (!printCitations.includes(citation)) throw new Error(`打印预览未保留记录来源：${citation}`);
  }
  await devtools.send("Emulation.setEmulatedMedia", { media: "print" }, summaryPrintPage.sessionId);
  const summaryPdf = await devtools.send("Page.printToPDF", { printBackground: true }, summaryPrintPage.sessionId);
  const summaryPdfBytes = Buffer.from(summaryPdf.data, "base64");
  if (summaryPdfBytes.subarray(0, 4).toString() !== "%PDF" || summaryPdfBytes.length < 1000) {
    throw new Error("就诊摘要打印预览未生成有效 PDF");
  }
  await devtools.send("Target.closeTarget", { targetId: summaryPrintPage.target.targetId });
  sourceTargetIds.pop();

  await clickSelector(devtools, pageSession, "#downloadVisitSummaryMarkdownBtn");
  const summaryMarkdown = await waitForDownload(downloadDirectory, "就诊摘要.md");
  for (const expected of [
    "浏览器烟测虚构血红蛋白",
    "浏览器烟测虚构头痛",
    ...expectedSummaryCitations,
    "烟测编辑的就诊补充",
  ]) {
    if (!summaryMarkdown.includes(expected)) throw new Error(`下载的 Markdown 摘要缺少所选记录、来源或编辑内容：${expected}`);
  }
  for (const excluded of ["浏览器烟测个人检查", "浏览器烟测范围外个人记录", "2024-04-02"]) {
    if (summaryMarkdown.includes(excluded)) throw new Error(`下载的 Markdown 摘要包含未选或范围外记录：${excluded}`);
  }

  await devtools.evaluate(`(() => {
    const filter = document.querySelector('#personalVisitKindFilter');
    filter.value = 'exam';
    filter.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#personalVisitRecordsStatus').textContent.includes('已载入 1 条') && document.querySelector('#personalVisitRecords').innerText.includes('浏览器烟测个人检查')`,
    pageSession, "个人记录按检查类型筛选",
  );
  const filteredPersonalRecords = await devtools.evaluate(
    "document.querySelector('#personalVisitRecords').innerText", pageSession,
  );
  if (!filteredPersonalRecords.includes("浏览器烟测个人检查")
    || filteredPersonalRecords.includes("浏览器烟测个人复诊")
    || filteredPersonalRecords.includes("浏览器烟测个人治疗")) {
    throw new Error(`个人记录类型筛选结果不正确：${filteredPersonalRecords}`);
  }
  await clickSelector(devtools, pageSession, "#personalVisitRecords .personal-visit-detail");
  await devtools.waitFor(
    `document.querySelector('#personalVisitDetailDialog').open && document.querySelector('#personalVisitDetailContent').innerText.includes('检查备注')`,
    pageSession, "打开个人检查记录详情",
  );
  const personalDetail = await devtools.evaluate(
    "document.querySelector('#personalVisitDetailContent').innerText", pageSession,
  );
  for (const value of ["2024-03-10", "检查摘要", "检查备注", "虚构影像中心"]) {
    if (!personalDetail.includes(value)) throw new Error(`个人检查详情缺少内容：${value}`);
  }
  await devtools.evaluate("document.querySelector('#personalVisitDetailDialog').close()", pageSession);
  await devtools.evaluate(`(() => {
    const filter = document.querySelector('#personalVisitKindFilter');
    filter.value = '';
    filter.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#personalVisitRecordsStatus').textContent.includes('已载入 4 条')`,
    pageSession, "恢复全部个人记录",
  );
  await devtools.send("Page.navigate", { url: `${baseUrl}/` }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && document.querySelector('#visitTimelinePatient option[value="${patientId}"]') && document.querySelector('#personalVisitRecordsStatus').textContent.includes('已载入 4 条')`,
    pageSession, "重新打开页面并恢复全部个人记录",
  );
  const reopenedPersonalRecords = await devtools.evaluate(
    "document.querySelector('#personalVisitRecords').innerText", pageSession,
  );
  for (const entry of personalEntries) {
    if (!reopenedPersonalRecords.includes(entry.title)) {
      throw new Error(`重新打开页面后未显示个人记录：${entry.title}`);
    }
  }

  await devtools.evaluate(`(() => {
    document.querySelector('#visitTimelinePatient').value = ${JSON.stringify(patientId)};
    document.querySelector('#visitTimelineStartDate').value = '2024-03-01';
    document.querySelector('#visitTimelineEndDate').value = '2024-03-31';
    document.querySelectorAll('input[name="visitTimelineKind"]').forEach((input) => {
      input.checked = input.value === 'lab';
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    document.querySelector('#loadVisitTimelineBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitTimelineStatus').textContent.includes('已载入') && document.querySelector('#visitTimelineRecords').innerText.includes('浏览器烟测虚构血红蛋白')`,
    pageSession, "按日期和检验类型筛选记录",
  );
  const labView = await devtools.evaluate(`document.querySelector('#visitTimelineRecords').innerText`, pageSession);
  if (!labView.includes("2024-03-12") || labView.includes("浏览器烟测虚构头痛") || labView.includes("范围外记录")) {
    throw new Error(`检验类型或日期筛选结果不正确：${labView}`);
  }

  await devtools.evaluate(`(() => {
    document.querySelectorAll('input[name="visitTimelineKind"]').forEach((input) => {
      input.checked = ['lab', 'symptom'].includes(input.value);
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    document.querySelector('#loadVisitTimelineBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitTimelineStatus').textContent.includes('已载入') && document.querySelector('#visitTimelineRecords').innerText.includes('浏览器烟测虚构头痛')`,
    pageSession, "加载所选的检验和症状记录",
  );
  const timelineView = await devtools.evaluate(`document.querySelector('#visitTimelineRecords').innerText`, pageSession);
  if (!timelineView.includes("2024-03-12") || !timelineView.includes("2024-03-19")
    || timelineView.indexOf("2024-03-12") > timelineView.indexOf("2024-03-19")
    || timelineView.includes("范围外记录")) throw new Error(`时间线日期或记录范围不正确：${timelineView}`);

  const sourceLinks = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitTimelineRecords .visit-timeline-source a'))
    .map((link) => ({ href: link.href, text: link.innerText }))`, pageSession);
  if (sourceLinks.length !== 2) throw new Error(`预期有两条可打开的来源链接，实际为 ${sourceLinks.length}`);
  for (const [index, expectedText] of ["浏览器烟测虚构血红蛋白", "浏览器烟测虚构症状原文"].entries()) {
    const previous = await devtools.send("Target.getTargets");
    const previousIds = new Set(previous.targetInfos.map((target) => target.targetId));
    await clickSelector(devtools, pageSession, "#visitTimelineRecords .visit-timeline-source a", index);
    const opened = await waitForNewPage(devtools, previousIds, "/api/");
    sourceTargetIds.push(opened.target.targetId);
    await devtools.waitFor(
      `document.readyState === 'complete' && document.body.innerText.includes(${JSON.stringify(expectedText)})`,
      opened.sessionId, `打开第 ${index + 1} 条记录的原始来源`,
    );
    await devtools.send("Target.closeTarget", { targetId: opened.target.targetId });
    sourceTargetIds.pop();
  }

  const selectedTimelineRecordIds = await devtools.evaluate(`(() => {
    const choices = Array.from(document.querySelectorAll('#visitTimelineRecords .visit-timeline-record-select'));
    choices.forEach((input) => { input.checked = true; input.dispatchEvent(new Event('change', { bubbles: true })); });
    return choices.map((input) => input.dataset.recordId);
  })()`, pageSession);
  if (selectedTimelineRecordIds.length !== 2
    || !selectedTimelineRecordIds.some((id) => id.startsWith("lab:"))
    || !selectedTimelineRecordIds.some((id) => id.startsWith("symptom:"))) {
    throw new Error(`时间线没有选中检验和症状记录：${JSON.stringify(selectedTimelineRecordIds)}`);
  }
  await clickSelector(devtools, pageSession, "#addVisitTimelineToSummaryBtn");
  await devtools.waitFor(
    `document.querySelector('#visitSummaryStatus').textContent.includes('来自健康时间线的记录')`,
    pageSession, "从时间线所选记录载入就诊摘要",
  );
  const summarySelectionFromTimeline = await devtools.evaluate(`({
    patient: document.querySelector('#visitTimelinePatient').value,
    startDate: document.querySelector('#visitSummaryStart').value,
    endDate: document.querySelector('#visitSummaryEnd').value,
    checked: Array.from(document.querySelectorAll('#visitSummaryRecordChoices input[data-record-id]:checked')).map((input) => input.dataset.recordId),
    status: document.querySelector('#visitSummaryStatus').textContent
  })`, pageSession);
  if (summarySelectionFromTimeline.patient !== patientId
    || summarySelectionFromTimeline.startDate !== "2024-03-01"
    || summarySelectionFromTimeline.endDate !== "2024-03-31"
    || summarySelectionFromTimeline.checked.length !== selectedTimelineRecordIds.length
    || !selectedTimelineRecordIds.every((id) => summarySelectionFromTimeline.checked.includes(id))) {
    throw new Error(`时间线所选记录未准确带入摘要：${JSON.stringify(summarySelectionFromTimeline)}`);
  }
  await devtools.evaluate("document.querySelector('#buildVisitSummaryBtn').click()", pageSession);
  await devtools.waitFor(
    "document.querySelector('#openVisitSummaryHtmlBtn').disabled",
    pageSession, "开始重新生成包含时间线所选记录的就诊摘要",
  );
  await devtools.waitFor(
    `document.querySelector('#visitSummaryStatus').textContent.includes('摘要已生成') && !document.querySelector('#openVisitSummaryHtmlBtn').disabled`,
    pageSession, "生成包含时间线所选记录的就诊摘要",
  );
  const timelineSummary = await devtools.evaluate(`({
    text: document.querySelector('#visitSummaryOutput').innerText,
    citations: Array.from(document.querySelectorAll('#visitSummaryOutput .visit-summary-citation a')).map((link) => link.innerText)
  })`, pageSession);
  for (const expected of ["浏览器烟测虚构血红蛋白", "结果：13.4 g/dL", "浏览器烟测虚构头痛", "浏览器烟测虚构症状原文"]) {
    if (!timelineSummary.text.includes(expected)) throw new Error(`时间线摘要缺少所选记录：${expected}`);
  }
  for (const excluded of ["浏览器烟测个人复诊", "浏览器烟测个人检查", "浏览器烟测个人治疗", "浏览器烟测范围外个人记录"]) {
    if (timelineSummary.text.includes(excluded)) throw new Error(`时间线摘要包含未选记录：${excluded}`);
  }
  for (const choice of summaryChoices.filter((item) => selectedTimelineRecordIds.includes(item.id))) {
    const date = choice.label.match(/\d{4}-\d{2}-\d{2}/)?.[0];
    const source = choice.label.match(/来源：([^\n]+)/)?.[1];
    const citation = `${source} · ${date}`;
    if (!date || !source || !timelineSummary.citations.includes(citation)) {
      throw new Error(`时间线摘要未保留所选记录来源：${JSON.stringify(choice)}`);
    }
  }
  const previousTimelineSummaryPrint = await devtools.send("Target.getTargets");
  const previousTimelineSummaryIds = new Set(previousTimelineSummaryPrint.targetInfos.map((target) => target.targetId));
  await clickSelector(devtools, pageSession, "#openVisitSummaryHtmlBtn");
  const timelineSummaryPrint = await waitForNewPage(devtools, previousTimelineSummaryIds, "blob:");
  sourceTargetIds.push(timelineSummaryPrint.target.targetId);
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes('浏览器烟测虚构头痛')`,
    timelineSummaryPrint.sessionId, "打开由时间线选择记录生成的摘要打印预览",
  );
  const timelineSummaryPrintText = await devtools.evaluate("document.body.innerText", timelineSummaryPrint.sessionId);
  if (!timelineSummaryPrintText.includes("浏览器烟测虚构血红蛋白")
    || timelineSummaryPrintText.includes("浏览器烟测个人检查")) {
    throw new Error("时间线摘要打印预览未保留所选记录或混入未选记录");
  }
  await devtools.send("Target.closeTarget", { targetId: timelineSummaryPrint.target.targetId });
  sourceTargetIds.pop();

  await devtools.evaluate(`(() => {
    const choices = Array.from(document.querySelectorAll('#visitTimelineRecords .visit-timeline-record-select'));
    choices.forEach((input) => { input.checked = false; input.dispatchEvent(new Event('change', { bubbles: true })); });
    choices[0].checked = true;
    choices[0].dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  const selection = await devtools.evaluate(`({
    status: document.querySelector('#visitTimelineStatus').textContent,
    disabled: document.querySelector('#printVisitTimelineBtn').disabled
  })`, pageSession);
  if (!selection.status.includes("已选择 1 条") || selection.disabled) {
    throw new Error(`单条记录选择没有正确更新打印状态：${JSON.stringify(selection)}`);
  }

  const previous = await devtools.send("Target.getTargets");
  const previousIds = new Set(previous.targetInfos.map((target) => target.targetId));
  await clickSelector(devtools, pageSession, "#printVisitTimelineBtn");
  const printPage = await waitForNewPage(devtools, previousIds, "/api/visit-timeline/print");
  printTargetId = printPage.target.targetId;
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes('浏览器烟测虚构血红蛋白')`,
    printPage.sessionId, "打印页面展示勾选的时间线记录",
  );
  const printText = await devtools.evaluate("document.body.innerText", printPage.sessionId);
  for (const value of ["2024-03-12", "浏览器烟测虚构血红蛋白", "结果：13.4 g/dL"]) {
    if (!printText.includes(value)) throw new Error(`打印预览缺少日期、检验项目或结果：${value}`);
  }
  const printedSources = await devtools.evaluate(`Array.from(document.querySelectorAll('a[href]'))
    .map((link) => new URL(link.getAttribute('href'), location.origin).pathname)`, printPage.sessionId);
  if (!printedSources.length || !printedSources[0].startsWith("/api/")) {
    throw new Error(`打印预览没有保留原始记录来源链接：${JSON.stringify(printedSources)}`);
  }
  if (printText.includes("浏览器烟测虚构头痛")) throw new Error("打印预览包含未勾选的症状记录");
  if (printText.includes("范围外记录")) throw new Error("打印预览包含日期范围之外的记录");
  await devtools.send("Emulation.setEmulatedMedia", { media: "print" }, printPage.sessionId);
  const pdf = await devtools.send("Page.printToPDF", { printBackground: true }, printPage.sessionId);
  const pdfBytes = Buffer.from(pdf.data, "base64");
  if (pdfBytes.subarray(0, 4).toString() !== "%PDF" || pdfBytes.length < 1000) {
    throw new Error("时间线打印预览未生成有效 PDF");
  }

  console.log("真实 Chromium 烟测通过：日期与记录类型筛选、摘要 Markdown 下载、两条来源原文查看、时间线打印预览和 PDF 均正常。");
  console.log(`验证环境：${version.Browser}；记录均为虚构数据，存储位于临时目录。摘要 Markdown ${Buffer.byteLength(summaryMarkdown, "utf8")} 字节，打印 PDF ${pdfBytes.length} 字节。`);
} finally {
  if (devtools?.socket.readyState === WebSocket.OPEN) {
    for (const targetIdToClose of [...sourceTargetIds, ...(printTargetId ? [printTargetId] : [])]) {
      await devtools.send("Target.closeTarget", { targetId: targetIdToClose }).catch(() => {});
    }
    devtools.socket.close();
  }
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
}
