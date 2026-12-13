#!/usr/bin/env node

import { spawn } from "node:child_process";
import { mkdtemp, mkdir, readdir, readFile, rm, access, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:net";

const root = process.cwd();
const patientId = "demo-linlan";
const sampleRecordId = "fixture-HGB-002";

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
    try { await access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chromium。请安装 Chromium，或设置 CHROME_BIN。");
}

async function createChromeTemporaryDirectory() {
  const candidates = [...new Set(process.platform === "win32" ? [tmpdir()] : ["/tmp", tmpdir()])]
    .sort((left, right) => left.length - right.length);
  let lastError;
  for (const candidate of candidates) {
    try {
      return await mkdtemp(join(candidate, "medgraph-chrome-"));
    } catch (error) {
      if (!new Set(["EACCES", "ENOENT", "EPERM"]).has(error.code)) throw error;
      lastError = error;
    }
  }
  throw new Error(`无法创建 Chromium 临时目录：${lastError?.message || "没有可用的临时目录"}`);
}

class DevTools {
  constructor(url) {
    this.socket = new WebSocket(url);
    this.nextId = 0;
    this.pending = new Map();
    this.browserErrors = [];
    this.consoleMessages = [];
    this.pageErrors = [];
    this.httpResponses = [];
    this.sessions = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.socket.addEventListener("open", resolve, { once: true });
      this.socket.addEventListener("error", reject, { once: true });
    });
    this.socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.method === "Runtime.consoleAPICalled") {
        const text = (message.params.args || []).map((argument) => argument.value ?? argument.description ?? "").join(" ");
        const entry = { type: message.params.type, sessionId: message.sessionId || null, text };
        this.consoleMessages.push(entry);
        if (message.params.type === "error") {
          this.browserErrors.push(`console.error${message.sessionId ? ` [${message.sessionId}]` : ""}: ${text}`);
        }
      } else if (message.method === "Runtime.exceptionThrown") {
        const details = message.params.exceptionDetails || {};
        const text = details.exception?.description || details.text || "未知异常";
        this.pageErrors.push({ sessionId: message.sessionId || null, text, url: details.url || null, lineNumber: details.lineNumber ?? null });
        this.browserErrors.push(`uncaught page error${message.sessionId ? ` [${message.sessionId}]` : ""}: ${text}`);
      } else if (message.method === "Network.responseReceived") {
        const response = message.params.response;
        this.httpResponses.push({ sessionId: message.sessionId || null, status: response.status, url: response.url, type: message.params.type });
        if (response.status >= 500) {
          this.browserErrors.push(`HTTP ${response.status}${message.sessionId ? ` [${message.sessionId}]` : ""}: ${response.url}`);
        }
      }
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
      this.send("Network.enable", {}, sessionId),
    ]);
    this.sessions.set(targetId, sessionId);
    return sessionId;
  }

  assertNoBrowserErrors() {
    if (this.browserErrors.length) {
      throw new Error(`浏览器检测到错误：\n${this.browserErrors.map((error) => `- ${error}`).join("\n")}`);
    }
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
    const diagnostics = await this.evaluate(`({
      readyState: document.readyState,
      title: document.title,
      body: document.body?.innerText?.slice(0, 600) || '',
      status: document.querySelector('#visitQuestionStatus')?.textContent || '',
      labStatus: document.querySelector('#labTrendStatus')?.textContent || ''
    })`, sessionId);
    throw new Error(`等待超时：${description}；页面诊断：${JSON.stringify(diagnostics)}`);
  }
}

async function withTimeout(promise, milliseconds) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((resolve, reject) => {
        timer = setTimeout(() => reject(new Error(`操作在 ${milliseconds} 毫秒内未完成`)), milliseconds);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

async function saveFailureDiagnostics(directory, { error, devtools, appStderr, chromeStderr, baseUrl }) {
  await mkdir(directory, { recursive: true });
  let targets = [];
  if (devtools) {
    try {
      ({ targetInfos: targets } = await withTimeout(devtools.send("Target.getTargets"), 3000));
    } catch {}
  }

  const pages = [];
  for (const [targetId, sessionId] of devtools?.sessions || []) {
    const target = targets.find((item) => item.targetId === targetId);
    const page = {
      targetId,
      targetUrl: target?.url || null,
      targetTitle: target?.title || null,
    };
    const filename = `page-${targetId.replace(/[^a-zA-Z0-9_-]/g, "_")}`;
    try {
      page.state = await withTimeout(devtools.evaluate(`({
        url: location.href,
        title: document.title,
        readyState: document.readyState,
        viewport: { width: innerWidth, height: innerHeight, scrollX, scrollY },
        bodyText: document.body?.innerText?.slice(0, 5000) || '',
        statuses: Array.from(document.querySelectorAll('[role="status"], #visitQuestionStatus, #visitQuestionFollowUpStatus, #labTrendStatus, #visitPrepSummaryStatus'))
          .map((element) => ({ id: element.id || null, text: element.innerText || element.textContent || '' })),
        formValues: {
          patient: document.querySelector('#labTrendPatient')?.value || '',
          analyte: document.querySelector('#labTrendAnalyte')?.value || '',
          visitDate: document.querySelector('#visitQuestionDate')?.value || '',
          visitTopic: document.querySelector('#visitQuestionTopic')?.value || '',
          question: document.querySelector('#visitQuestionText')?.value || '',
          listId: document.querySelector('#visitQuestionListSelect')?.value || ''
        }
      })`, sessionId), 4000);
    } catch (diagnosticError) {
      page.stateError = diagnosticError.message;
    }
    try {
      const screenshot = await withTimeout(devtools.send("Page.captureScreenshot", {
        format: "png", captureBeyondViewport: true, fromSurface: true,
      }, sessionId), 5000);
      const screenshotPath = join(directory, `${filename}.png`);
      await writeFile(screenshotPath, Buffer.from(screenshot.data, "base64"));
      page.screenshot = screenshotPath;
    } catch (screenshotError) {
      page.screenshotError = screenshotError.message;
    }
    pages.push(page);
  }

  const details = {
    capturedAt: new Date().toISOString(),
    failure: { name: error.name, message: error.message, stack: error.stack },
    application: { baseUrl, stderr: appStderr.trim() },
    chromium: { stderr: chromeStderr.trim() },
    browser: {
      errors: devtools?.browserErrors || [],
      console: devtools?.consoleMessages || [],
      pageErrors: devtools?.pageErrors || [],
      httpResponses: devtools?.httpResponses || [],
    },
    pages,
  };
  const diagnosticsPath = join(directory, "diagnostics.json");
  await writeFile(diagnosticsPath, `${JSON.stringify(details, null, 2)}\n`);
  return { directory, diagnosticsPath, pages };
}

async function waitForServer(baseUrl, process, details) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (process.exitCode !== null) throw new Error(`工作台提前退出，退出码 ${process.exitCode}\n${details()}`);
    try {
      const response = await fetch(`${baseUrl}/api/health`, { signal: AbortSignal.timeout(1000) });
      if (response.ok && (await response.json()).status === "ok") return;
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(`工作台在 90 秒内未就绪\n${details()}`);
}

async function stop(process) {
  if (!process || process.exitCode !== null) return;
  process.kill("SIGTERM");
  let timeout;
  try {
    await Promise.race([
      new Promise((resolve) => process.once("exit", resolve)),
      new Promise((resolve) => {
        timeout = setTimeout(() => { process.kill("SIGKILL"); resolve(); }, 5000);
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

async function clickSelector(devtools, sessionId, selector) {
  await devtools.send("Page.bringToFront", {}, sessionId);
  let lastPoint = null;
  let lastHit = null;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const point = await devtools.evaluate(`(async () => {
      const element = document.querySelector(${JSON.stringify(selector)});
      if (!element) return null;
      let previousScroll = window.scrollY;
      let stableScrollFrames = 0;
      for (let frame = 0; frame < 180 && stableScrollFrames < 3; frame += 1) {
        await new Promise(requestAnimationFrame);
        stableScrollFrames = Math.abs(window.scrollY - previousScroll) < 0.5 ? stableScrollFrames + 1 : 0;
        previousScroll = window.scrollY;
      }
      element.scrollIntoView({ block: 'center', behavior: 'instant' });
      let previous = null;
      let stableFrames = 0;
      for (let frame = 0; frame < 180; frame += 1) {
        await new Promise(requestAnimationFrame);
        const rect = element.getBoundingClientRect();
        const current = [rect.x, rect.y, rect.width, rect.height, window.scrollX, window.scrollY];
        stableFrames = previous && current.every((value, index) => Math.abs(value - previous[index]) < 0.5)
          ? stableFrames + 1 : 0;
        previous = current;
        if (stableFrames < 3 || rect.width <= 0 || rect.height <= 0) continue;
        const x = rect.x + rect.width / 2;
        const y = rect.y + rect.height / 2;
        if (x < 0 || y < 0 || x >= window.innerWidth || y >= window.innerHeight) continue;
        const hit = document.elementFromPoint(x, y);
        if (hit && (hit === element || element.contains(hit))) return { x, y };
      }
      return { diagnostic: true, rect: previous && { x: previous[0], y: previous[1], width: previous[2], height: previous[3] }, scroll: { x: window.scrollX, y: window.scrollY }, viewport: { width: innerWidth, height: innerHeight } };
    })()`, sessionId);
    if (!point || point.diagnostic) throw new Error(`找不到滚动稳定且可点击的元素：${selector}；诊断：${JSON.stringify(point)}`);
    await devtools.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: point.x, y: point.y }, sessionId);
    const hoveredPoint = await devtools.evaluate(`(async () => {
      await new Promise(requestAnimationFrame);
      await new Promise(requestAnimationFrame);
      const element = document.querySelector(${JSON.stringify(selector)});
      if (!element) return null;
      const rect = element.getBoundingClientRect();
      const x = ${point.x};
      const y = ${point.y};
      const hit = document.elementFromPoint(x, y);
      const matches = Boolean(hit && (hit === element || element.contains(hit))
        && x >= rect.left && x < rect.right && y >= rect.top && y < rect.bottom);
      return { x, y, hit: hit?.id || hit?.tagName, matches };
    })()`, sessionId);
    if (hoveredPoint?.matches) {
      await devtools.send("Input.dispatchMouseEvent", {
        type: "mousePressed", x: hoveredPoint.x, y: hoveredPoint.y, button: "left", clickCount: 1,
      }, sessionId);
      await devtools.send("Input.dispatchMouseEvent", {
        type: "mouseReleased", x: hoveredPoint.x, y: hoveredPoint.y, button: "left", clickCount: 1,
      }, sessionId);
      return;
    }
    lastPoint = hoveredPoint || point;
    lastHit = hoveredPoint?.hit || "不可见";
  }
  throw new Error(`鼠标悬停后点击目标仍被遮挡：${selector}；最后命中：${JSON.stringify({ ...lastPoint, hit: lastHit })}`);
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
  throw new Error(`未打开预期打印预览页面：${pathPart}；新页面：${JSON.stringify(openedPages)}`);
}

async function waitForDownload(directory, previousNames) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const names = await readdir(directory);
    const completed = names.find((name) => !previousNames.has(name) && !name.endsWith(".crdownload"));
    if (completed) {
      return { name: completed, content: await readFile(join(directory, completed), "utf8") };
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`摘要下载超时；目录内容：${JSON.stringify(await readdir(directory))}`);
}

async function readQuestionList(baseUrl, patientId, listId) {
  const url = new URL(`/api/visit-question-lists/${encodeURIComponent(listId)}`, baseUrl);
  url.searchParams.set("patient_id", patientId);
  const response = await fetch(url);
  if (!response.ok) throw new Error(`提问单读取失败：HTTP ${response.status}`);
  return (await response.json()).list;
}

async function waitForPersistedQuestion(baseUrl, patientId, listId, questionId, predicate, description) {
  const deadline = Date.now() + 15000;
  let lastQuestion;
  while (Date.now() < deadline) {
    const list = await readQuestionList(baseUrl, patientId, listId);
    lastQuestion = list.questions.find((question) => question.id === questionId);
    if (predicate(lastQuestion)) return lastQuestion;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`等待服务端持久化超时：${description}；最后状态：${JSON.stringify(lastQuestion)}`);
}

function assertSummaryProjection(summary, { includeResolved, firstQuestionText, secondQuestionText, firstAnswer, secondAnswer }) {
  const questions = Array.isArray(summary?.questions) ? summary.questions : [];
  const pending = Array.isArray(summary?.pending_confirmation) ? summary.pending_confirmation : [];
  const includedTexts = questions.map((question) => question.text);
  const pendingTexts = pending.map((question) => question.text);
  if (!includedTexts.includes(secondQuestionText) || includedTexts.includes(firstQuestionText) !== includeResolved) {
    throw new Error(`JSON 摘要的问题投影不匹配：${JSON.stringify(includedTexts)}；include_resolved=${includeResolved}`);
  }
  const second = questions.find((question) => question.text === secondQuestionText);
  const first = questions.find((question) => question.text === firstQuestionText);
  if (second?.answer !== secondAnswer || second?.communicated !== false || second?.resolved !== false) {
    throw new Error(`JSON 摘要未保留待确认问题的答复或状态：${JSON.stringify(second)}`);
  }
  if (first && (first.answer !== firstAnswer || first.resolved !== true)) {
    throw new Error(`JSON 摘要未保留已解决问题的答复或状态：${JSON.stringify(first)}`);
  }
  if (pendingTexts.length !== 1 || pendingTexts[0] !== secondQuestionText || pending[0]?.answer !== secondAnswer) {
    throw new Error(`JSON 摘要的待确认项不匹配：${JSON.stringify(pending)}`);
  }
}

function assertSummaryHtmlProjection(html, { includeResolved, firstQuestionText, secondQuestionText, firstAnswer, secondAnswer }) {
  if (!html.includes(secondQuestionText) || !html.includes(secondAnswer)) {
    throw new Error(`摘要 HTML 缺少待确认问题或本人答复：${html.slice(0, 500)}`);
  }
  if (html.includes(firstQuestionText) !== includeResolved) {
    throw new Error(`摘要 HTML 的已解决问题投影不匹配：include_resolved=${includeResolved}`);
  }
  const pendingSection = html.match(/<section class="pending">([\s\S]*?)<\/section>/)?.[1] || "";
  if (!pendingSection.includes(secondQuestionText) || pendingSection.includes(firstQuestionText)) {
    throw new Error(`摘要 HTML 的待确认区域不匹配：${pendingSection}`);
  }
  if (!html.includes("沟通状态：待沟通") || !html.includes("跟进状态：继续跟进")) {
    throw new Error("摘要 HTML 未保留待确认问题的沟通或跟进状态");
  }
  if (includeResolved && (!html.includes(firstAnswer) || !html.includes("跟进状态：已解决"))) {
    throw new Error("摘要 HTML 缺少已解决问题的本人答复或状态");
  }
}

function assertSummaryPreviewProjection(preview, { includeResolved, firstQuestionText, secondQuestionText, firstAnswer, secondAnswer }) {
  const questions = Array.isArray(preview?.questions) ? preview.questions : [];
  const pending = Array.isArray(preview?.pending) ? preview.pending : [];
  if (!questions.some((question) => question.includes(secondQuestionText))
    || questions.some((question) => question.includes(firstQuestionText)) !== includeResolved) {
    throw new Error(`页面摘要的问题投影不匹配：${JSON.stringify(preview)}`);
  }
  if (pending.length !== 1 || !pending[0].includes(secondQuestionText) || pending[0].includes(firstQuestionText)) {
    throw new Error(`页面摘要的待确认项不匹配：${JSON.stringify(pending)}`);
  }
  if (!pending[0].includes(secondAnswer)) {
    throw new Error(`页面摘要未保留待确认问题的本人答复：${JSON.stringify(pending[0])}`);
  }
  const resolvedQuestion = questions.find((question) => question.includes(firstQuestionText));
  if (resolvedQuestion && (!resolvedQuestion.includes(firstAnswer) || !resolvedQuestion.includes("跟进状态：已解决"))) {
    throw new Error(`页面摘要未保留已解决问题的本人答复或状态：${resolvedQuestion}`);
  }
}

const temporary = await mkdtemp(join(tmpdir(), "appointment-questions-browser-"));
const chromeTemporary = await createChromeTemporaryDirectory();
const downloadDirectory = join(temporary, "downloads");
await mkdir(downloadDirectory, { recursive: true });
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
let app;
let chrome;
let devtools;
let appStderr = "";
let chromeStderr = "";
const diagnosticsRoot = process.env.SMOKE_ARTIFACT_DIR || tmpdir();
const diagnosticsDirectory = join(
  diagnosticsRoot,
  `appointment-questions-browser-failure-${Date.now()}-${process.pid}`,
);

try {
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_VISIT_QUESTION_LISTS_PATH: join(temporary, "visit-question-lists.json"),
    MEDGRAPH_SYMPTOM_DIARY_DB: join(temporary, "symptom-diary.sqlite3"),
    MEDGRAPH_MEDICATION_LIST_DB: join(temporary, "medication-list.sqlite3"),
    MEDGRAPH_BLOOD_PRESSURE_DB: join(temporary, "blood-pressure.sqlite3"),
    MEDGRAPH_LAB_RESULT_TRENDS_PATH: join(temporary, "lab-trends.json"),
  };
  app = spawn("python3", ["-m", "uvicorn", "medgraph_agent.web.app:app", "--host", "127.0.0.1", "--port", String(appPort)], {
    cwd: root, env: environment, stdio: ["ignore", "ignore", "pipe"],
  });
  app.stderr.setEncoding("utf8").on("data", (chunk) => { appStderr = `${appStderr}${chunk}`.slice(-5000); });
  await waitForServer(baseUrl, app, () => appStderr.trim());

  const chromeBinary = await findChrome();
  const chromeEnvironment = { ...process.env };
  if (process.platform !== "win32") chromeEnvironment.TMPDIR = chromeTemporary;
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${join(chromeTemporary, "profile")}`, "about:blank",
  ], { env: chromeEnvironment, stdio: ["ignore", "ignore", "pipe"] });
  chrome.stderr.setEncoding("utf8").on("data", (chunk) => { chromeStderr = `${chromeStderr}${chunk}`.slice(-4000); });
  let version;
  const chromeDeadline = Date.now() + 45000;
  while (Date.now() < chromeDeadline) {
    if (chrome.exitCode !== null) throw new Error(`Chromium提前退出，退出码 ${chrome.exitCode}\n${chromeStderr.trim()}`);
    try {
      const response = await fetch(`${debugUrl}/json/version`, { signal: AbortSignal.timeout(500) });
      if (response.ok) { version = await response.json(); break; }
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!version?.webSocketDebuggerUrl) throw new Error(`Chromium DevTools 未就绪\n${chromeStderr.trim()}`);

  devtools = new DevTools(version.webSocketDebuggerUrl);
  await devtools.send("Browser.setDownloadBehavior", {
    behavior: "allow", downloadPath: downloadDirectory, eventsEnabled: true,
  });
  const { targetId } = await devtools.send("Target.createTarget", { url: "about:blank" });
  const pageSession = await devtools.attach(targetId);
  await devtools.send("Page.navigate", { url: `${baseUrl}/` }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && Boolean(document.querySelector('#labTrendPatient option[value="${patientId}"]'))`,
    pageSession, "虚构患者加载到检验趋势选择器",
  );

  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#labTrendPatient');
    patient.value = ${JSON.stringify(patientId)};
    patient.dispatchEvent(new Event('change', { bubbles: true }));
    const analyte = document.querySelector('#labTrendAnalyte');
    analyte.value = '血红蛋白';
    analyte.dispatchEvent(new Event('input', { bubbles: true }));
    analyte.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await clickSelector(devtools, pageSession, "#loadLabTrendBtn");
  await devtools.waitFor(
    `document.querySelector('#labTrendStatus').textContent.includes('已载入') && document.querySelector('.lab-add-question[data-record-id="${sampleRecordId}"]')`,
    pageSession, "从本地示例加载 2025-03-20 血红蛋白记录",
  );
  await clickSelector(devtools, pageSession, `.lab-add-question[data-record-id="${sampleRecordId}"]`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionSource').value === 'lab|${sampleRecordId}' && document.querySelector('#visitQuestionText').value.includes('2025-03-20')`,
    pageSession, "从示例检验记录选择提问内容并关联来源",
  );

  const visitDate = new Date().toISOString().slice(0, 10);
  await devtools.evaluate(`(() => {
    document.querySelector('#visitQuestionDate').value = ${JSON.stringify(visitDate)};
    document.querySelector('#visitQuestionTopic').value = '示例检验复诊准备';
  })()`, pageSession);
  await clickSelector(devtools, pageSession, "#visitQuestionListForm button[type='submit']");
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('提问单已新建') && !document.querySelector("#visitQuestionAddForm button[type='submit']")?.disabled`,
    pageSession, "新建示例就诊提问单",
  );
  const firstQuestionText = await devtools.evaluate(
    "document.querySelector('#visitQuestionText').value", pageSession,
  );
  if (!firstQuestionText.includes("2025-03-20")) throw new Error(`示例提问草稿未引用已选择记录：${firstQuestionText}`);
  await devtools.evaluate(`(() => {
    document.querySelector('#visitQuestionCategory').value = '检查结果';
  })()`, pageSession);
  await clickSelector(devtools, pageSession, "#visitQuestionAddForm button[type='submit']");
  await devtools.waitFor(
    `document.querySelectorAll('#visitQuestionItems [data-question-id]').length === 1 && document.querySelector('#visitQuestionItems').innerText.includes('2025-03-20')`,
    pageSession, "添加关联示例检验记录的问题",
  );

  const secondQuestionText = "后续是否需要复查血红蛋白？";
  await devtools.evaluate(`(() => {
    document.querySelector('#visitQuestionCategory').value = '复查安排';
    document.querySelector('#visitQuestionSource').value = '';
    document.querySelector('#visitQuestionText').value = ${JSON.stringify(secondQuestionText)};
    document.querySelector('#visitQuestionText').dispatchEvent(new Event('input', { bubbles: true }));
  })()`, pageSession);
  await clickSelector(devtools, pageSession, "#visitQuestionAddForm button[type='submit']");
  await devtools.waitFor(
    `document.querySelectorAll('#visitQuestionItems [data-question-id]').length === 2 && document.querySelector('#visitQuestionItems').innerText.includes(${JSON.stringify(secondQuestionText)})`,
    pageSession, "添加第二个独立复查问题",
  );

  const questionCards = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitQuestionItems [data-question-id]')).map((card) => ({
    id: card.dataset.questionId,
    text: card.querySelector('.visit-question-card-header h3').innerText,
    carried: card.querySelector('[data-question-carried]').checked,
    communicated: card.querySelector('[data-question-communicated]').checked
  }))`, pageSession);
  const firstId = questionCards.find((question) => question.text.includes("2025-03-20"))?.id;
  const secondId = questionCards.find((question) => question.text.includes(secondQuestionText))?.id;
  if (!firstId || !secondId) throw new Error(`未找到预期提问项：${JSON.stringify(questionCards)}`);
  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${firstId}"] [data-question-carried]`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionItems [data-question-id="${firstId}"] [data-question-carried]').checked && document.querySelector('#visitQuestionStatus').textContent.includes('携带状态已保存')`,
    pageSession, "逐项保存第一题已携带状态",
  );
  const listId = await devtools.evaluate("document.querySelector('#visitQuestionListSelect').value", pageSession);
  await waitForPersistedQuestion(
    baseUrl, patientId, listId, firstId, (question) => question?.carried === true,
    "第一题已携带状态",
  );
  const firstAnswer = "医生建议结合症状，三个月后复查。";
  const secondAnswer = "本人计划询问复查时间，以及是否需要空腹。";
  await devtools.evaluate(`(() => {
    const card = document.querySelector('#visitQuestionItems [data-question-id="${firstId}"]');
    card.querySelector('[data-question-answer]').value = ${JSON.stringify(firstAnswer)};
    card.querySelector('[data-question-answer]').dispatchEvent(new Event('input', { bubbles: true }));
  })()`, pageSession);
  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${firstId}"] [data-question-answer-form] button[type='submit']`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('本人记录的答复已保存') && document.querySelector('#visitQuestionItems [data-question-id="${firstId}"] [data-question-answer]').value === ${JSON.stringify(firstAnswer)}`,
    pageSession, "保存第一题本人答复",
  );
  await waitForPersistedQuestion(
    baseUrl, patientId, listId, firstId, (question) => question?.answer === firstAnswer,
    "第一题本人答复",
  );
  await devtools.evaluate(`(() => {
    const card = document.querySelector('#visitQuestionItems [data-question-id="${secondId}"]');
    card.querySelector('[data-question-answer]').value = ${JSON.stringify(secondAnswer)};
    card.querySelector('[data-question-answer]').dispatchEvent(new Event('input', { bubbles: true }));
  })()`, pageSession);
  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${secondId}"] [data-question-answer-form] button[type='submit']`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('本人记录的答复已保存') && document.querySelector('#visitQuestionItems [data-question-id="${secondId}"] [data-question-answer]').value === ${JSON.stringify(secondAnswer)}`,
    pageSession, "保存第二题本人答复",
  );
  await waitForPersistedQuestion(
    baseUrl, patientId, listId, secondId, (question) => question?.answer === secondAnswer,
    "第二题本人答复",
  );
  await devtools.evaluate(`(() => {
    const status = document.querySelector('#visitQuestionItems [data-question-id="${firstId}"] [data-question-resolved]');
    status.value = 'true';
    status.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('问题已标记为解决') && document.querySelector('#visitQuestionItems [data-question-id="${firstId}"] [data-question-resolved]').value === 'true'`,
    pageSession, "将第一题标记为已解决",
  );
  await waitForPersistedQuestion(
    baseUrl, patientId, listId, firstId, (question) => question?.resolved === true,
    "第一题已解决状态",
  );
  const persistedQuestions = (await readQuestionList(baseUrl, patientId, listId)).questions;
  const savedFirst = persistedQuestions.find((question) => question.id === firstId);
  const savedSecond = persistedQuestions.find((question) => question.id === secondId);
  if (!savedFirst?.carried || savedFirst.communicated || !savedFirst.resolved || savedFirst.answer !== firstAnswer
    || savedSecond?.communicated || savedSecond.carried || savedSecond.resolved || savedSecond.answer !== secondAnswer) {
    throw new Error(`问题答复或状态未持久化：${JSON.stringify(persistedQuestions.map(({ text, carried, communicated, resolved, answer }) => ({ text, carried, communicated, resolved, answer })))}`);
  }

  const { targetInfos } = await devtools.send("Target.getTargets");
  const previousIds = new Set(targetInfos.filter((item) => item.type === "page").map((item) => item.targetId));
  await clickSelector(devtools, pageSession, "#printVisitQuestionListBtn");
  const { target, sessionId: printSession } = await waitForNewPage(
    devtools, previousIds, `/api/visit-question-lists/${listId}/print`,
  );
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes(${JSON.stringify(secondQuestionText)})`,
    printSession, "打开包含已选择问题与状态的打印预览",
  );
  const preview = await devtools.evaluate(`({
    title: document.title,
    text: document.body.innerText,
    questions: Array.from(document.querySelectorAll('article')).map((article) => ({
      text: article.querySelector('.question')?.innerText.replace(/^\\d+\\.\\s*/, '').trim() || '',
      statuses: Array.from(article.querySelectorAll('.statuses .status')).map((status) => status.innerText.trim()),
      source: article.querySelector('.source')?.innerText || '',
      sourceUrl: article.querySelector('.source a')?.getAttribute('href') || ''
    })),
    printButton: typeof window.print === 'function',
    printStyles: Array.from(document.styleSheets).some((sheet) => {
      try { return Array.from(sheet.cssRules).some((rule) => rule.conditionText === 'print'); }
      catch { return false; }
    })
  })`, printSession);
  const sourceQuestion = preview.questions.find((question) => question.text.includes(firstQuestionText));
  const followupQuestion = preview.questions.find((question) => question.text.includes(secondQuestionText));
  if (!sourceQuestion || !followupQuestion) {
    throw new Error(`打印预览的问题与已选内容不符：${JSON.stringify(preview.questions)}`);
  }
  if (!sourceQuestion.statuses.includes("咨询状态：待沟通")
    || !sourceQuestion.statuses.includes("携带状态：已携带")) {
    throw new Error(`打印预览中检验问题的状态不匹配：${JSON.stringify(sourceQuestion)}`);
  }
  if (!followupQuestion.statuses.includes("咨询状态：待沟通")
    || !followupQuestion.statuses.includes("携带状态：待携带")) {
    throw new Error(`打印预览中复查问题的状态不匹配：${JSON.stringify(followupQuestion)}`);
  }
  if (!sourceQuestion.source.includes("2025-03-20")
    || !sourceQuestion.source.includes("138 g/L")
    || !sourceQuestion.source.includes("120–160 g/L")
    || !sourceQuestion.sourceUrl.includes("HGB-002")) {
    throw new Error(`打印预览缺少已关联的 HGB-002 摘要或来源：${JSON.stringify(sourceQuestion)}`);
  }
  if (!preview.printButton) throw new Error("打印预览未提供浏览器打印功能");
  const pdf = await devtools.send("Page.printToPDF", { printBackground: true }, printSession);
  const pdfBytes = Buffer.from(pdf.data || "", "base64");
  if (!pdfBytes.subarray(0, 5).equals(Buffer.from("%PDF-")) || pdfBytes.length < 1000) {
    throw new Error(`Chromium 未生成有效打印 PDF（${pdfBytes.length} 字节）`);
  }
  const summaryProjection = { firstQuestionText, secondQuestionText, firstAnswer, secondAnswer };
  const summaryPrintPdfs = [];
  for (const includeResolved of [false, true]) {
    await devtools.evaluate(`(() => {
      const checkbox = document.querySelector('#includeResolvedVisitPrepSummary');
      checkbox.checked = ${includeResolved};
      checkbox.dispatchEvent(new Event('change', { bubbles: true }));
    })()`, pageSession);
    await clickSelector(devtools, pageSession, "#buildVisitPrepSummaryBtn");
    await devtools.waitFor(`(() => {
      const status = document.querySelector('#visitPrepSummaryStatus')?.textContent;
      const questions = Array.from(document.querySelectorAll('#visitPrepSummaryPreview .visit-prep-summary-questions li'))
        .map((item) => item.innerText);
      const link = document.querySelector('#downloadVisitPrepSummaryLink');
      return status === '摘要已生成。'
        && questions.some((question) => question.includes(${JSON.stringify(secondQuestionText)}))
        && questions.some((question) => question.includes(${JSON.stringify(firstQuestionText)})) === ${includeResolved}
        && link?.href.includes('include_resolved=${includeResolved}');
    })()`, pageSession, `生成${includeResolved ? "包含" : "不包含"}已解决问题的摘要`);

    const summaryPreview = await devtools.evaluate(`({
      questions: Array.from(document.querySelectorAll('#visitPrepSummaryPreview .visit-prep-summary-questions li'))
        .map((item) => item.innerText),
      pending: Array.from(document.querySelectorAll('#visitPrepSummaryPreview .visit-prep-summary-pending li'))
        .map((item) => item.innerText)
    })`, pageSession);
    assertSummaryPreviewProjection(summaryPreview, { ...summaryProjection, includeResolved });

    const summaryUrl = new URL(`/api/visit-question-lists/${encodeURIComponent(listId)}/summary`, baseUrl);
    summaryUrl.searchParams.set("patient_id", patientId);
    summaryUrl.searchParams.set("include_resolved", String(includeResolved));
    const summaryResponse = await fetch(summaryUrl);
    if (!summaryResponse.ok) throw new Error(`JSON 摘要读取失败：HTTP ${summaryResponse.status}`);
    const summaryData = await summaryResponse.json();
    assertSummaryProjection(summaryData.summary, { ...summaryProjection, includeResolved });

    const downloadHref = await devtools.evaluate(
      "document.querySelector('#downloadVisitPrepSummaryLink').href", pageSession,
    );
    const downloadUrl = new URL(downloadHref);
    if (downloadUrl.pathname !== `/api/visit-question-lists/${listId}/summary/download`
      || downloadUrl.searchParams.get("include_resolved") !== String(includeResolved)
      || downloadUrl.searchParams.get("patient_id") !== patientId) {
      throw new Error(`摘要下载链接参数不匹配：${downloadHref}`);
    }

    const { targetInfos: currentTargets } = await devtools.send("Target.getTargets");
    const summaryPreviousIds = new Set(currentTargets.filter((item) => item.type === "page").map((item) => item.targetId));
    await clickSelector(devtools, pageSession, "#printVisitPrepSummaryBtn");
    const { target: summaryPrintTarget, sessionId: summaryPrintSession } = await waitForNewPage(
      devtools, summaryPreviousIds, `/api/visit-question-lists/${listId}/summary/print`,
    );
    await devtools.waitFor(
      `document.readyState === 'complete' && document.querySelector('section.pending') && document.body.innerText.includes(${JSON.stringify(secondQuestionText)})`,
      summaryPrintSession, `打开${includeResolved ? "包含" : "不包含"}已解决问题的摘要打印页`,
    );
    const summaryPrintPage = await devtools.evaluate(`({
      html: document.documentElement.outerHTML,
      canPrint: typeof window.print === 'function'
    })`, summaryPrintSession);
    assertSummaryHtmlProjection(summaryPrintPage.html, { ...summaryProjection, includeResolved });
    const printUrl = new URL(summaryPrintTarget.url);
    if (printUrl.pathname !== `/api/visit-question-lists/${listId}/summary/print`
      || printUrl.searchParams.get("include_resolved") !== String(includeResolved)
      || printUrl.searchParams.get("patient_id") !== patientId) {
      throw new Error(`摘要打印页路由参数不匹配：${summaryPrintTarget.url}`);
    }
    if (!summaryPrintPage.canPrint) throw new Error("摘要打印页未提供浏览器打印功能");
    const summaryPdf = await devtools.send("Page.printToPDF", { printBackground: true }, summaryPrintSession);
    const summaryPdfBytes = Buffer.from(summaryPdf.data || "", "base64");
    if (!summaryPdfBytes.subarray(0, 5).equals(Buffer.from("%PDF-")) || summaryPdfBytes.length < 1000) {
      throw new Error(`Chromium 未生成有效摘要打印 PDF（${summaryPdfBytes.length} 字节）`);
    }
    summaryPrintPdfs.push(`${includeResolved ? "含已解决" : "默认"} ${summaryPdfBytes.length} 字节`);

    const existingDownloads = new Set(await readdir(downloadDirectory));
    await clickSelector(devtools, pageSession, "#downloadVisitPrepSummaryLink");
    const download = await waitForDownload(downloadDirectory, existingDownloads);
    assertSummaryHtmlProjection(download.content, { ...summaryProjection, includeResolved });
    await rm(join(downloadDirectory, download.name));
  }
  devtools.assertNoBrowserErrors();
  console.log(`真实浏览器验证通过：虚构样例 ${sampleRecordId} → 2 项问题及对应状态/来源 → 原提问单 PDF ${pdfBytes.length} 字节 → 默认/含已解决摘要预览、打印与下载（${summaryPrintPdfs.join("；")}）。`);
} catch (error) {
  const failure = error instanceof Error ? error : new Error(String(error));
  let artifactMessage = "";
  try {
    const artifacts = await saveFailureDiagnostics(diagnosticsDirectory, {
      error: failure, devtools, appStderr, chromeStderr, baseUrl,
    });
    artifactMessage = `\n失败现场已保存：${artifacts.directory}\n诊断文件：${artifacts.diagnosticsPath}`;
    const screenshots = artifacts.pages.filter((page) => page.screenshot).map((page) => page.screenshot);
    if (screenshots.length) artifactMessage += `\n页面截图：\n${screenshots.map((path) => `- ${path}`).join("\n")}`;
  } catch (diagnosticError) {
    artifactMessage = `\n失败现场写入失败：${diagnosticError.message}`;
  }
  const browserErrors = devtools?.browserErrors || [];
  if (browserErrors.length) {
    failure.message = `${failure.message}\n浏览器错误诊断：\n${browserErrors.map((item) => `- ${item}`).join("\n")}`;
  }
  failure.message += artifactMessage;
  throw failure;
} finally {
  devtools?.socket.close();
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
  await rm(chromeTemporary, { recursive: true, force: true });
}
