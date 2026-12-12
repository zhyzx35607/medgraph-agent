#!/usr/bin/env node

import { spawn } from "node:child_process";
import { mkdtemp, rm, access } from "node:fs/promises";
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
  await Promise.race([
    new Promise((resolve) => process.once("exit", resolve)),
    new Promise((resolve) => setTimeout(() => { process.kill("SIGKILL"); resolve(); }, 5000)),
  ]);
}

async function clickSelector(devtools, sessionId, selector) {
  await devtools.send("Page.bringToFront", {}, sessionId);
  const point = await devtools.evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    if (!element) return null;
    element.scrollIntoView({ block: 'center', behavior: 'instant' });
    const rect = element.getBoundingClientRect();
    const x = rect.x + rect.width / 2;
    const y = rect.y + rect.height / 2;
    const hit = document.elementFromPoint(x, y);
    if (!hit || (hit !== element && !element.contains(hit))) return null;
    return { x, y };
  })()`, sessionId);
  if (!point) throw new Error(`找不到可见且可点击的元素：${selector}`);
  await devtools.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: point.x, y: point.y }, sessionId);
  const hoveredPoint = await devtools.evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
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

const temporary = await mkdtemp(join(tmpdir(), "appointment-questions-browser-"));
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
let app;
let chrome;
let devtools;
let appStderr = "";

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
  let chromeStderr = "";
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${join(temporary, "chrome-profile")}`, "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe"] });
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
  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${secondId}"] [data-question-communicated]`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionItems [data-question-id="${secondId}"] [data-question-communicated]').checked && document.querySelector('#visitQuestionStatus').textContent.includes('沟通状态已保存')`,
    pageSession, "逐项保存第二题已与医生沟通状态",
  );

  const listId = await devtools.evaluate("document.querySelector('#visitQuestionListSelect').value", pageSession);
  const persistedResponse = await fetch(`${baseUrl}/api/visit-question-lists/${encodeURIComponent(listId)}?patient_id=${patientId}`);
  const persistedData = await persistedResponse.json();
  if (!persistedResponse.ok) throw new Error(`提问单读取失败：HTTP ${persistedResponse.status}`);
  const persistedQuestions = persistedData.list.questions;
  const savedFirst = persistedQuestions.find((question) => question.id === firstId);
  const savedSecond = persistedQuestions.find((question) => question.id === secondId);
  if (!savedFirst?.carried || savedFirst.communicated || !savedSecond?.communicated || savedSecond.carried) {
    throw new Error(`逐项状态未保存：${JSON.stringify(persistedQuestions.map(({ text, carried, communicated }) => ({ text, carried, communicated })))}`);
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
  if (!followupQuestion.statuses.includes("咨询状态：已沟通")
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
  console.log(`真实浏览器验证通过：虚构样例 ${sampleRecordId} → 2 项问题及对应状态/来源 → 打印预览 PDF ${pdfBytes.length} 字节（${target.url}）。`);
} finally {
  devtools?.socket.close();
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
}
