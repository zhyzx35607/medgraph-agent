#!/usr/bin/env node

// 在真实工作台中录入多日期症状，并检查筛选、就诊携带页和打印输出。
import { spawn } from "node:child_process";
import { access, mkdtemp, rm } from "node:fs/promises";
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
  const playwrightCache = process.env.PLAYWRIGHT_BROWSERS_PATH
    || join(process.env.HOME || process.env.USERPROFILE || "", ".cache", "ms-playwright");
  const candidates = [
    process.env.CHROME_BIN,
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    join(playwrightCache, "chromium-1255", "chrome-linux64", "chrome"),
    join(playwrightCache, "chromium_headless_shell-1255", "chrome-headless-shell-linux64", "chrome-headless-shell"),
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
      if (!message.id || !this.pending.has(message.id)) return;
      const { resolve, reject } = this.pending.get(message.id);
      this.pending.delete(message.id);
      if (message.error) reject(new Error(message.error.message));
      else resolve(message.result || {});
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
      this.send("Page.enable", {}, sessionId), this.send("Runtime.enable", {}, sessionId),
    ]);
    return sessionId;
  }

  async evaluate(expression, sessionId) {
    const result = await this.send("Runtime.evaluate", {
      expression, awaitPromise: true, returnByValue: true,
    }, sessionId);
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    }
    return result.result?.value;
  }

  async waitFor(expression, sessionId, label) {
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      if (await this.evaluate(expression, sessionId)) return;
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    const detail = await this.evaluate("document.body?.innerText?.slice(0, 500) || ''", sessionId);
    throw new Error(`等待超时：${label}；页面内容：${detail}`);
  }
}

async function waitForServer(url, process, details) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (process.exitCode !== null) throw new Error(`工作台提前退出，退出码 ${process.exitCode}\n${details()}`);
    try {
      const response = await fetch(`${url}/api/health`, { signal: AbortSignal.timeout(1000) });
      if (response.ok && (await response.json()).status === "ok") return;
    } catch { /* 等待应用启动 */ }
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

async function openPage(devtools, previousIds, pageSession, pathPart) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const { targetInfos } = await devtools.send("Target.getTargets");
    const target = targetInfos.find((item) => item.type === "page"
      && !previousIds.has(item.targetId) && item.openerId && item.url.includes(pathPart));
    if (target) return { target, sessionId: await devtools.attach(target.targetId) };
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`点击打印入口后未打开页面：${pathPart}`);
}

async function printPdf(devtools, sessionId) {
  await devtools.send("Emulation.setEmulatedMedia", { media: "print" }, sessionId);
  const { data } = await devtools.send("Page.printToPDF", { printBackground: true }, sessionId);
  const bytes = Buffer.from(data, "base64");
  if (bytes.subarray(0, 4).toString() !== "%PDF" || bytes.length < 1000) {
    throw new Error("浏览器打印未生成有效 PDF");
  }
  return bytes.length;
}

const temporary = await mkdtemp(join(tmpdir(), "symptom-diary-browser-"));
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
let app;
let chrome;
let devtools;
let appStderr = "";
const pages = [];

try {
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_SYMPTOM_DIARY_DB: join(temporary, "symptom-diary.sqlite3"),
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
  ], { env: { ...process.env, HOME: temporary, XDG_CONFIG_HOME: join(temporary, "config") }, stdio: ["ignore", "ignore", "pipe"] });
  chrome.stderr.setEncoding("utf8").on("data", (chunk) => { chromeStderr = `${chromeStderr}${chunk}`.slice(-4000); });
  let version;
  const chromeDeadline = Date.now() + 45000;
  while (Date.now() < chromeDeadline) {
    if (chrome.exitCode !== null) throw new Error(`Chromium提前退出，退出码 ${chrome.exitCode}\n${chromeStderr.trim()}`);
    try {
      const response = await fetch(`${debugUrl}/json/version`, { signal: AbortSignal.timeout(500) });
      if (response.ok) { version = await response.json(); break; }
    } catch { /* Chromium 正在启动 */ }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!version?.webSocketDebuggerUrl) throw new Error(`Chromium DevTools 未就绪\n${chromeStderr.trim()}`);

  devtools = new DevTools(version.webSocketDebuggerUrl);
  const { targetId } = await devtools.send("Target.createTarget", { url: "about:blank" });
  const pageSession = await devtools.attach(targetId);
  await devtools.send("Page.navigate", { url: `${baseUrl}/` }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && document.querySelector('#diaryPatientSelect option[value="${patientId}"]')`,
    pageSession, "虚构患者加载到症状日记",
  );

  const records = [
    { symptom: "头痛", occurred: "2024-02-28T08:30", severity: 2, note: "烟测范围外记录" },
    { symptom: "头痛", occurred: "2024-03-02T09:15", severity: 4, note: "烟测三月头痛甲" },
    { symptom: "咳嗽", occurred: "2024-03-04T10:20", severity: 3, note: "烟测三月咳嗽" },
    { symptom: "头痛", occurred: "2024-03-07T11:45", severity: 6, note: "烟测三月头痛乙" },
  ];
  await devtools.evaluate(`(() => {
    document.querySelector('#diaryStartDate').value = '2024-02-01';
    document.querySelector('#diaryEndDate').value = '2024-03-31';
    const patient = document.querySelector('#diaryPatientSelect');
    patient.value = ${JSON.stringify(patientId)};
    patient.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  for (const record of records) {
    await devtools.evaluate(`(() => {
      document.querySelector('#diarySymptom').value = ${JSON.stringify(record.symptom)};
      document.querySelector('#diaryOccurredAt').value = ${JSON.stringify(record.occurred)};
      document.querySelector('#diarySeverity').value = ${JSON.stringify(String(record.severity))};
      document.querySelector('#diaryNotes').value = ${JSON.stringify(record.note)};
      document.querySelector('#symptomDiaryForm').requestSubmit();
    })()`, pageSession);
    await devtools.waitFor(
      `document.querySelector('#diaryEntries')?.innerText.includes(${JSON.stringify(record.note)})`,
      pageSession, `保存并浏览 ${record.note}`,
    );
  }

  await devtools.evaluate(`(() => {
    document.querySelector('#diaryStartDate').value = '2024-03-01';
    document.querySelector('#diaryEndDate').value = '2024-03-31';
    document.querySelector('#loadDiaryBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelectorAll('#diaryEntries .diary-entry').length === 3",
    pageSession, "按日期浏览三月症状时间线",
  );
  const timeline = await devtools.evaluate("document.querySelector('#diaryEntries').innerText", pageSession);
  if (!timeline.includes("烟测三月头痛甲") || !timeline.includes("烟测三月咳嗽")
    || !timeline.includes("烟测三月头痛乙") || timeline.includes("烟测范围外记录")) {
    throw new Error("三月时间线未正确显示范围内记录或排除范围外记录");
  }

  let previous = await devtools.send("Target.getTargets");
  const previousIds = new Set(previous.targetInfos.map((target) => target.targetId));
  await devtools.evaluate("document.querySelector('#printDiaryBtn').click()", pageSession);
  const rawPrint = await openPage(devtools, previousIds, pageSession, "/api/symptom-diary/export");
  pages.push(rawPrint.target.targetId);
  await devtools.waitFor("document.readyState === 'complete' && document.body.innerText.includes('烟测三月头痛甲')", rawPrint.sessionId, "原始症状记录打印预览");
  const rawText = await devtools.evaluate("document.body.innerText", rawPrint.sessionId);
  if (!rawText.includes("烟测三月咳嗽") || rawText.includes("烟测范围外记录")) {
    throw new Error("原始记录打印预览与三月筛选范围不符");
  }
  const rawPdfSize = await printPdf(devtools, rawPrint.sessionId);

  await devtools.evaluate(`(() => {
    const filter = document.querySelector('#diarySymptomFilter');
    filter.value = '头痛';
    filter.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelectorAll('#diaryEntries .diary-entry').length === 2 && !document.querySelector('#diaryEntries').innerText.includes('烟测三月咳嗽')",
    pageSession, "按症状筛选头痛记录",
  );

  previous = await devtools.send("Target.getTargets");
  const priorPrintIds = new Set(previous.targetInfos.map((target) => target.targetId));
  const visitButton = await devtools.evaluate("document.querySelector('#printDiaryVisitBtn')?.textContent.trim()", pageSession);
  if (!visitButton?.includes("打印就诊携带页")) throw new Error("症状日记中缺少“打印就诊携带页”入口");
  await devtools.evaluate("document.querySelector('#printDiaryVisitBtn').click()", pageSession);
  const visitPrint = await openPage(devtools, priorPrintIds, pageSession, "/api/symptom-diary/export");
  pages.push(visitPrint.target.targetId);
  await devtools.waitFor("document.readyState === 'complete' && document.body.innerText.includes('烟测三月头痛甲')", visitPrint.sessionId, "就诊携带页打印预览");
  const visitText = await devtools.evaluate("document.body.innerText", visitPrint.sessionId);
  if (!visitPrint.target.url.includes("format=visit") || !visitText.includes("烟测三月头痛乙")
    || visitText.includes("烟测三月咳嗽") || visitText.includes("烟测范围外记录")) {
    throw new Error("就诊携带页没有遵循日期和症状筛选结果");
  }
  const visitPdfSize = await printPdf(devtools, visitPrint.sessionId);
  console.log(`真实 Chromium 烟测通过：录入 ${records.length} 条多日期记录，浏览日期/症状筛选时间线，并检查原始记录与就诊携带页打印预览；PDF ${rawPdfSize} / ${visitPdfSize} 字节。`);
} finally {
  if (devtools?.socket.readyState === WebSocket.OPEN) {
    for (const pageId of pages) await devtools.send("Target.closeTarget", { targetId: pageId }).catch(() => {});
    devtools.socket.close();
  }
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
}
