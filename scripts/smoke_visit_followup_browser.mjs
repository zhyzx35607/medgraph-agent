#!/usr/bin/env node

import { execFileSync } from "node:child_process";
import { spawn } from "node:child_process";
import { mkdtemp, rm, access, mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createServer } from "node:net";

const root = process.cwd();
const patientId = "demo-linlan";
const oldVisitDate = "2026-12-10";
const newVisitDate = "2026-12-20";
const resolvedQuestionText = "烟测已解决问题（不应继续跟进）";
const answeredQuestionText = "烟测已答复但仍需跟进的问题";
const unansweredQuestionText = "烟测尚未答复的问题（将取消选择）";
const originalAnswer = "烟测本人答复：如再次出现则联系门诊。";
const editedFollowUpText = "烟测复诊修改后的跟进问题";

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
  throw new Error("未找到 Chromium。请使用现有 Chromium，或设置 CHROME_BIN。");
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
        this.pageErrors.push({
          sessionId: message.sessionId || null,
          text,
          url: details.url || null,
          lineNumber: details.lineNumber ?? null,
        });
        this.browserErrors.push(`uncaught page error${message.sessionId ? ` [${message.sessionId}]` : ""}: ${text}`);
      } else if (message.method === "Network.responseReceived") {
        const response = message.params.response;
        this.httpResponses.push({
          sessionId: message.sessionId || null,
          status: response.status,
          url: response.url,
          type: message.params.type,
        });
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

  async evaluate(expression, sessionId) {
    const response = await this.send("Runtime.evaluate", {
      expression, awaitPromise: true, returnByValue: true,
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
      patient: document.querySelector('#labTrendPatient')?.value || '',
      listStatus: document.querySelector('#visitQuestionStatus')?.textContent || '',
      followUpStatus: document.querySelector('#visitQuestionFollowUpStatus')?.textContent || '',
      body: document.body?.innerText?.slice(0, 500) || ''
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

async function saveFailureDiagnostics(directory, {
  error,
  devtools,
  appStderr,
  chromeStderr,
  baseUrl,
  temporaryPaths,
}) {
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
        statuses: Array.from(document.querySelectorAll('[role="status"], #visitQuestionStatus, #visitQuestionFollowUpStatus'))
          .map((element) => ({ id: element.id || null, text: element.innerText || element.textContent || '' })),
        formValues: {
          patient: document.querySelector('#labTrendPatient')?.value || '',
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
      const screenshotBytes = Buffer.from(screenshot.data || "", "base64");
      if (!screenshotBytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))) {
        throw new Error("Chromium 未返回有效 PNG 数据。");
      }
      const screenshotPath = join(directory, `${filename}.png`);
      await writeFile(screenshotPath, screenshotBytes);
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
    temporaryPaths,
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

async function startApp(environment) {
  appStderr = "";
  app = spawn("python3", ["-m", "uvicorn", "medgraph_agent.web.app:app", "--host", "127.0.0.1", "--port", String(appPort)], {
    cwd: root, env: environment, stdio: ["ignore", "ignore", "pipe"],
  });
  app.stderr.setEncoding("utf8").on("data", (chunk) => { appStderr = `${appStderr}${chunk}`.slice(-5000); });
  await waitForServer(baseUrl, app, () => appStderr.trim());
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
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mousePressed", x: point.x, y: point.y, button: "left", clickCount: 1,
  }, sessionId);
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: point.x, y: point.y, button: "left", clickCount: 1,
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

async function getList(baseUrl, listId) {
  const response = await fetch(`${baseUrl}/api/visit-question-lists/${encodeURIComponent(listId)}?patient_id=${patientId}`);
  const data = await response.json();
  if (!response.ok) throw new Error(`读取提问单失败：HTTP ${response.status} ${JSON.stringify(data)}`);
  return data.list;
}

const temporaryRoot = resolve(tmpdir());
const artifactDirectory = join(
  resolve(process.env.MEDGRAPH_BROWSER_ARTIFACTS_DIR || temporaryRoot),
  `visit-followup-smoke-artifacts-${Date.now()}-${process.pid}`,
);
let temporary;
let chromeTemporary;
let appPort;
let baseUrl;
let app;
let chrome;
let devtools;
let appStderr = "";
let chromeStderr = "";

try {
  temporary = await mkdtemp(join(temporaryRoot, "visit-followup-browser-"));
  chromeTemporary = await mkdtemp(join(temporaryRoot, "visit-followup-chrome-"));
  appPort = await freePort();
  const debugPort = await freePort();
  baseUrl = `http://127.0.0.1:${appPort}`;
  const debugUrl = `http://127.0.0.1:${debugPort}`;
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_VISIT_QUESTION_LISTS_PATH: join(temporary, "visit-question-lists.json"),
    MEDGRAPH_SYMPTOM_DIARY_DB: join(temporary, "symptom-diary.sqlite3"),
    MEDGRAPH_MEDICATION_LIST_DB: join(temporary, "medication-list.sqlite3"),
    MEDGRAPH_BLOOD_PRESSURE_DB: join(temporary, "blood-pressure.sqlite3"),
    MEDGRAPH_LAB_RESULT_TRENDS_PATH: join(temporary, "lab-trends.json"),
  };
  await startApp(environment);

  const chromeBinary = resolve(await findChrome());
  const chromeEnvironment = { ...process.env };
  // Keep Chromium's Unix socket paths short while all files stay under temporaryRoot.
  if (process.platform !== "win32") chromeEnvironment.TMPDIR = ".";
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, "--user-data-dir=profile", "about:blank",
  ], { cwd: chromeTemporary, env: chromeEnvironment, stdio: ["ignore", "ignore", "pipe"] });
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
    pageSession, "虚构患者载入页面",
  );
  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#labTrendPatient');
    patient.value = ${JSON.stringify(patientId)};
    patient.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionListSelect option')`
      + ` && !document.querySelector('#visitQuestionListForm button[type="submit"]')?.disabled`,
    pageSession, "加载虚构患者的提问单控制项",
  );

  await devtools.evaluate(`(() => {
    document.querySelector('#visitQuestionDate').value = ${JSON.stringify(oldVisitDate)};
    document.querySelector('#visitQuestionTopic').value = '烟测既往就诊';
  })()`, pageSession);
  await clickSelector(devtools, pageSession, "#visitQuestionListForm button[type='submit']");
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('提问单已新建')`,
    pageSession, "在真实界面新建既往提问单",
  );

  async function addQuestion(text, topic, count) {
    await devtools.evaluate(`(() => {
      document.querySelector('#visitQuestionCategory').value = ${JSON.stringify(topic)};
      const input = document.querySelector('#visitQuestionText');
      input.value = ${JSON.stringify(text)};
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`, pageSession);
    await clickSelector(devtools, pageSession, "#visitQuestionAddForm button[type='submit']");
    await devtools.waitFor(
      `document.querySelectorAll('#visitQuestionItems [data-question-id]').length === ${count}`
        + ` && document.querySelector('#visitQuestionItems').innerText.includes(${JSON.stringify(text)})`,
      pageSession, `通过界面添加第 ${count} 个既往问题`,
    );
    return devtools.evaluate(`Array.from(document.querySelectorAll('#visitQuestionItems [data-question-id]'))
      .find((card) => card.innerText.includes(${JSON.stringify(text)}))?.dataset.questionId`, pageSession);
  }

  const resolvedId = await addQuestion(resolvedQuestionText, "烟测状态", 1);
  const answeredId = await addQuestion(answeredQuestionText, "烟测状态", 2);
  const unansweredId = await addQuestion(unansweredQuestionText, "烟测状态", 3);
  if (!resolvedId || !answeredId || !unansweredId) throw new Error("未能通过界面定位三个既往问题。");

  await devtools.evaluate(`(() => {
    const card = document.querySelector('#visitQuestionItems [data-question-id="${resolvedId}"]');
    const state = card.querySelector('[data-question-resolved]');
    state.value = 'true';
    state.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('问题已标记为解决')`,
    pageSession, "通过界面标记已解决问题",
  );
  await devtools.evaluate(`(() => {
    const card = document.querySelector('#visitQuestionItems [data-question-id="${answeredId}"]');
    const answer = card.querySelector('[data-question-answer]');
    answer.value = ${JSON.stringify(originalAnswer)};
    answer.dispatchEvent(new Event('input', { bubbles: true }));
  })()`, pageSession);
  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${answeredId}"] [data-question-answer-form] button[type='submit']`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('本人记录的答复已保存')`,
    pageSession, "通过界面保存本人答复",
  );

  const originalListId = await devtools.evaluate("document.querySelector('#visitQuestionListSelect').value", pageSession);
  const originalBefore = await getList(baseUrl, originalListId);
  const originalQuestions = Object.fromEntries(originalBefore.questions.map((question) => [question.id, question]));
  if (originalQuestions[resolvedId]?.resolved !== true
    || originalQuestions[answeredId]?.answer !== originalAnswer
    || originalQuestions[unansweredId]?.answer !== "") {
    throw new Error(`原始问题状态未持久化：${JSON.stringify(originalBefore.questions)}`);
  }

  await devtools.evaluate("window.__visitQuestionSmokeBeforeReload = true", pageSession);
  await devtools.send("Page.reload", { ignoreCache: true }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && window.__visitQuestionSmokeBeforeReload === undefined`
      + ` && Boolean(document.querySelector('#labTrendPatient option[value=\"${patientId}\"]'))`,
    pageSession, "等待首诊答复和解决状态保存后页面刷新",
  );
  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#labTrendPatient');
    if (patient.value !== ${JSON.stringify(patientId)}) {
      patient.value = ${JSON.stringify(patientId)};
      patient.dispatchEvent(new Event('change', { bubbles: true }));
    }
  })()`, pageSession);
  await devtools.waitFor(
    `Array.from(document.querySelectorAll('#visitQuestionListSelect option')).some((option) => option.value === ${JSON.stringify(originalListId)})`,
    pageSession, "刷新后恢复首诊提问单选项",
  );
  await devtools.evaluate(`(() => {
    const selector = document.querySelector('#visitQuestionListSelect');
    selector.value = ${JSON.stringify(originalListId)};
    selector.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelectorAll('#visitQuestionItems [data-question-id]').length === 3`
      + ` && document.querySelector('#visitQuestionItems [data-question-id=\"${resolvedId}\"] [data-question-resolved]').value === 'true'`
      + ` && document.querySelector('#visitQuestionItems [data-question-id=\"${answeredId}\"] [data-question-answer]').value === ${JSON.stringify(originalAnswer)}`,
    pageSession, "确认刷新后首诊答复和已解决状态仍显示",
  );

  await devtools.evaluate(`(() => {
    const date = document.querySelector('#visitQuestionDate');
    date.value = ${JSON.stringify(newVisitDate)};
    date.dispatchEvent(new Event('change', { bubbles: true }));
    document.querySelector('#visitQuestionTopic').value = '烟测复诊';
  })()`, pageSession);
  await clickSelector(devtools, pageSession, "#loadVisitQuestionFollowUpsBtn");
  await devtools.waitFor(
    `document.querySelectorAll('#visitQuestionFollowUpCandidates [data-follow-up-question-id]').length === 2`,
    pageSession, "载入未解决的已答复和未答复问题",
  );
  const candidates = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitQuestionFollowUpCandidates [data-follow-up-question-id]')).map((input) => ({
    id: input.dataset.followUpQuestionId,
    checked: input.checked,
    text: input.closest('label').innerText
  }))`, pageSession);
  if (candidates.some((candidate) => candidate.id === resolvedId)
    || !candidates.some((candidate) => candidate.id === answeredId && candidate.text.includes(originalAnswer))
    || !candidates.some((candidate) => candidate.id === unansweredId)) {
    throw new Error(`可追问候选内容不符合预期：${JSON.stringify(candidates)}`);
  }

  await clickSelector(devtools, pageSession, `#visitQuestionFollowUpCandidates [data-follow-up-question-id="${answeredId}"]`);
  await clickSelector(devtools, pageSession, `#visitQuestionFollowUpCandidates [data-follow-up-question-id="${unansweredId}"]`);
  await clickSelector(devtools, pageSession, `#visitQuestionFollowUpCandidates [data-follow-up-question-id="${unansweredId}"]`);
  const selectedIds = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitQuestionFollowUpCandidates [data-follow-up-question-id]:checked'))
    .map((input) => input.dataset.followUpQuestionId)`, pageSession);
  if (selectedIds.length !== 1 || selectedIds[0] !== answeredId) {
    throw new Error(`勾选与取消后选中问题不正确：${JSON.stringify(selectedIds)}`);
  }
  await clickSelector(devtools, pageSession, `#visitQuestionFollowUpCandidates [data-follow-up-question-id="${unansweredId}"]`);
  const finalSelectedIds = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitQuestionFollowUpCandidates [data-follow-up-question-id]:checked'))
    .map((input) => input.dataset.followUpQuestionId)`, pageSession);
  if (finalSelectedIds.length !== 2 || !finalSelectedIds.includes(answeredId) || !finalSelectedIds.includes(unansweredId)) {
    throw new Error(`最终应选择两个未解决问题：${JSON.stringify(finalSelectedIds)}`);
  }
  await clickSelector(devtools, pageSession, "#visitQuestionListForm button[type='submit']");
  await devtools.waitFor(
    `document.querySelector('#visitQuestionStatus').textContent.includes('并带入 2 个问题')`
      + ` && document.querySelectorAll('#visitQuestionItems [data-question-id]').length === 2`,
    pageSession, "新建仅含两个选中问题的复诊提问单",
  );
  const followUpListId = await devtools.evaluate("document.querySelector('#visitQuestionListSelect').value", pageSession);
  const copiedQuestionIds = await devtools.evaluate(`Array.from(document.querySelectorAll('#visitQuestionItems [data-question-id]'))
    .map((card) => card.dataset.questionId)`, pageSession);
  if (!followUpListId || copiedQuestionIds.length !== 2 || copiedQuestionIds.includes(answeredId)
    || copiedQuestionIds.includes(unansweredId)) {
    throw new Error("复诊问题未创建两个独立的问题副本。");
  }
  const followUpBeforeEdit = await getList(baseUrl, followUpListId);
  const answeredCopy = followUpBeforeEdit.questions.find((question) => question.lineage_id === answeredId);
  const unansweredCopy = followUpBeforeEdit.questions.find((question) => question.lineage_id === unansweredId);
  if (!answeredCopy || !unansweredCopy || answeredCopy.id === answeredId || unansweredCopy.id === unansweredId
    || answeredCopy.answer !== "" || unansweredCopy.answer !== ""
    || answeredCopy.follow_up?.answer !== originalAnswer || unansweredCopy.follow_up?.answer !== "") {
    throw new Error(`新清单的两项快照或答复状态不正确：${JSON.stringify(followUpBeforeEdit.questions)}`);
  }

  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${answeredCopy.id}"] details summary`);
  await devtools.evaluate(`(() => {
    const card = document.querySelector('#visitQuestionItems [data-question-id="${answeredCopy.id}"]');
    const text = card.querySelector('[data-question-edit-form] textarea[name="text"]');
    text.value = ${JSON.stringify(editedFollowUpText)};
    text.dispatchEvent(new Event('input', { bubbles: true }));
  })()`, pageSession);
  await clickSelector(devtools, pageSession, `#visitQuestionItems [data-question-id="${answeredCopy.id}"] [data-question-edit-form] button[type='submit']`);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionItems').innerText.includes(${JSON.stringify(editedFollowUpText)})`
      + ` && document.querySelector('#visitQuestionItems').innerText.includes(${JSON.stringify(unansweredQuestionText)})`
      + ` && document.querySelector('#visitQuestionStatus').textContent.includes('问题内容和主题已更新')`,
    pageSession, "编辑复诊问题副本",
  );

  const originalAfter = await getList(baseUrl, originalListId);
  const followUpAfter = await getList(baseUrl, followUpListId);
  const savedSourceQuestion = originalAfter.questions.find((question) => question.id === answeredId);
  const savedAnsweredCopy = followUpAfter.questions.find((question) => question.id === answeredCopy.id);
  const savedUnansweredCopy = followUpAfter.questions.find((question) => question.id === unansweredCopy.id);
  if (savedSourceQuestion?.text !== answeredQuestionText || savedSourceQuestion?.answer !== originalAnswer
    || followUpAfter.questions.length !== 2 || savedAnsweredCopy?.text !== editedFollowUpText
    || savedAnsweredCopy.lineage_id !== answeredId || savedAnsweredCopy.answer !== ""
    || savedAnsweredCopy.follow_up?.visit_date !== oldVisitDate
    || savedAnsweredCopy.follow_up?.answer !== originalAnswer
    || savedUnansweredCopy?.text !== unansweredQuestionText
    || savedUnansweredCopy.lineage_id !== unansweredId || savedUnansweredCopy.answer !== ""
    || savedUnansweredCopy.follow_up?.answer !== "") {
    throw new Error(`复诊问题快照或原问题持久化不符合预期：${JSON.stringify({ savedSourceQuestion, followUpAfter })}`);
  }

  const firstAppProcess = app;
  app = null;
  await stop(firstAppProcess);
  await startApp(environment);
  const restartedOriginal = await getList(baseUrl, originalListId);
  const restartedQuestions = Object.fromEntries(restartedOriginal.questions.map((question) => [question.id, question]));
  const restartedFollowUp = await getList(baseUrl, followUpListId);
  if (restartedQuestions[resolvedId]?.resolved !== true
    || restartedQuestions[resolvedId]?.answer !== ""
    || restartedQuestions[answeredId]?.resolved !== false
    || restartedQuestions[answeredId]?.answer !== originalAnswer
    || restartedQuestions[unansweredId]?.resolved !== false
    || restartedQuestions[unansweredId]?.answer !== ""
    || restartedFollowUp.questions.length !== 2
    || restartedFollowUp.questions.find((question) => question.id === answeredCopy.id)?.text !== editedFollowUpText
    || restartedFollowUp.questions.find((question) => question.id === answeredCopy.id)?.follow_up?.answer !== originalAnswer
    || restartedFollowUp.questions.find((question) => question.id === unansweredCopy.id)?.text !== unansweredQuestionText
    || restartedFollowUp.questions.find((question) => question.id === unansweredCopy.id)?.follow_up?.answer !== "") {
    throw new Error(`重启服务后首诊三题答复/解决状态或复诊快照未持久化：${JSON.stringify({
      originalQuestions: restartedOriginal.questions,
      followUpQuestions: restartedFollowUp.questions,
    })}`);
  }

  await devtools.evaluate("window.__visitQuestionSmokeBeforeReload = true", pageSession);
  await devtools.send("Page.reload", { ignoreCache: true }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && window.__visitQuestionSmokeBeforeReload === undefined`
      + ` && Boolean(document.querySelector('#labTrendPatient option[value="${patientId}"]'))`,
    pageSession, "等待页面完整刷新以确认保存结果可恢复",
  );
  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#labTrendPatient');
    if (patient.value !== ${JSON.stringify(patientId)}) {
      patient.value = ${JSON.stringify(patientId)};
      patient.dispatchEvent(new Event('change', { bubbles: true }));
    }
  })()`, pageSession);
  await devtools.waitFor(
    `Array.from(document.querySelectorAll('#visitQuestionListSelect option')).some((option) => option.value === ${JSON.stringify(followUpListId)})`,
    pageSession, "刷新后恢复复诊提问单选项",
  );
  await devtools.evaluate(`(() => {
    const selector = document.querySelector('#visitQuestionListSelect');
    selector.value = ${JSON.stringify(followUpListId)};
    selector.dispatchEvent(new Event('change', { bubbles: true }));
    const originalOpen = window.open.bind(window);
    window.open = (...args) => {
      window.__visitQuestionPrintOpenedUrl = args[0];
      return originalOpen(...args);
    };
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#visitQuestionListSelect').value === ${JSON.stringify(followUpListId)}`
      + ` && document.querySelectorAll('#visitQuestionItems [data-question-id]').length === 2`
      + ` && document.querySelector('#visitQuestionItems').innerText.includes(${JSON.stringify(editedFollowUpText)})`
      + ` && document.querySelector('#visitQuestionItems').innerText.includes(${JSON.stringify(unansweredQuestionText)})`,
    pageSession, "打印前确认当前选择的是复诊提问单",
  );
  await devtools.evaluate(`document.querySelector('#visitQuestionListPanel').scrollIntoView({ block: 'start', behavior: 'instant' })`, pageSession);
  const screenshot = await devtools.send("Page.captureScreenshot", {
    format: "png", captureBeyondViewport: true,
  }, pageSession);
  const screenshotBytes = Buffer.from(screenshot.data || "", "base64");
  if (!screenshotBytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))) {
    throw new Error("Chromium 未生成有效的复诊提问单截图。");
  }
  await mkdir(artifactDirectory, { recursive: true });
  const screenshotPath = join(artifactDirectory, "visit-follow-up.png");
  await writeFile(screenshotPath, screenshotBytes);

  const { targetInfos } = await devtools.send("Target.getTargets");
  const previousIds = new Set(targetInfos.filter((item) => item.type === "page").map((item) => item.targetId));
  await clickSelector(devtools, pageSession, "#printVisitQuestionListBtn");
  const printDiagnostics = await devtools.evaluate(`({
    selectedListId: document.querySelector('#visitQuestionListSelect').value,
    openedUrl: window.__visitQuestionPrintOpenedUrl || ''
  })`, pageSession);
  let printPage;
  try {
    printPage = await waitForNewPage(
      devtools, previousIds, `/api/visit-question-lists/${followUpListId}/print`,
    );
  } catch (error) {
    const { targetInfos: currentTargets } = await devtools.send("Target.getTargets");
    const openedPages = currentTargets
      .filter((item) => item.type === "page" && !previousIds.has(item.targetId))
      .map(({ targetId: openedTargetId, url, openerId }) => ({ targetId: openedTargetId, url, openerId }));
    throw new Error(`${error.message}；点击时诊断：${JSON.stringify({ ...printDiagnostics, openedPages })}`);
  }
  const { target, sessionId: printSession } = printPage;
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes(${JSON.stringify(editedFollowUpText)})`,
    printSession, "通过打印按钮打开复诊提问单预览",
  );
  const pdf = await devtools.send("Page.printToPDF", { printBackground: true }, printSession);
  const pdfBytes = Buffer.from(pdf.data || "", "base64");
  if (!pdfBytes.subarray(0, 5).equals(Buffer.from("%PDF-")) || pdfBytes.length < 1000) {
    throw new Error(`Chromium 未生成有效复诊打印 PDF（${pdfBytes.length} 字节）`);
  }
  const pdfPath = join(artifactDirectory, "visit-follow-up.pdf");
  await writeFile(pdfPath, pdfBytes);
  const printedText = execFileSync("pdftotext", [pdfPath, "-"], { encoding: "utf8", maxBuffer: 2 * 1024 * 1024 });
  if (!printedText.includes(editedFollowUpText)
    || !printedText.includes(unansweredQuestionText)
    || !printedText.includes(oldVisitDate)
    || !printedText.includes(originalAnswer)
    || printedText.includes(resolvedQuestionText)
    || printedText.includes(answeredQuestionText)) {
    throw new Error(`打印 PDF 文本未只包含选中的复诊内容：${printedText}`);
  }
  await writeFile(join(artifactDirectory, "visit-follow-up-pdf.txt"), printedText, "utf8");
  if (devtools.browserErrors.length) {
    throw new Error(`真实浏览器运行中出现错误：${devtools.browserErrors.join("\n")}`);
  }
  console.log(`真实浏览器验证通过：排除已解决问题、验证候选勾选/取消、仅带入两个选中问题、独立编辑并刷新恢复，且打印 PDF (${pdfBytes.length} 字节)。`);
  console.log(`截图：${screenshotPath} (${screenshotBytes.length} 字节)`);
  console.log(`PDF：${pdfPath}；已用 pdftotext 验证复诊日期、答复与编辑内容，且排除已解决及未选问题。`);
  await devtools.send("Target.closeTarget", { targetId: target.targetId });
} catch (error) {
  const failure = error instanceof Error ? error : new Error(String(error));
  let artifactMessage;
  try {
    const artifacts = await saveFailureDiagnostics(artifactDirectory, {
      error: failure, devtools, appStderr, chromeStderr, baseUrl,
      temporaryPaths: { root: temporaryRoot, application: temporary, chromium: chromeTemporary },
    });
    artifactMessage = `\n失败现场已保存：${artifacts.directory}\n诊断文件：${artifacts.diagnosticsPath}`;
    const screenshots = artifacts.pages.filter((page) => page.screenshot).map((page) => page.screenshot);
    if (screenshots.length) artifactMessage += `\n页面截图：\n${screenshots.map((path) => `- ${path}`).join("\n")}`;
  } catch (diagnosticError) {
    artifactMessage = `\n失败现场写入失败：${diagnosticError.message}`;
  }
  const browserErrors = devtools?.browserErrors || [];
  if (browserErrors.length) {
    failure.message += `\n浏览器错误诊断：\n${browserErrors.map((item) => `- ${item}`).join("\n")}`;
  }
  failure.message += artifactMessage;
  throw failure;
} finally {
  devtools?.socket.close();
  await stop(chrome);
  await stop(app);
  if (temporary) await rm(temporary, { recursive: true, force: true });
  if (chromeTemporary) await rm(chromeTemporary, { recursive: true, force: true });
}
