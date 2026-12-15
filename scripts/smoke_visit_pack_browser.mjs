#!/usr/bin/env node

// 在真实 Chromium 中验证患者就诊资料包的选择、预览、来源详情和打印。
import { spawn } from "node:child_process";
import { mkdtemp, rm, access, readFile, writeFile, symlink } from "node:fs/promises";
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
      this.send("Page.enable", {}, sessionId),
      this.send("Runtime.enable", {}, sessionId),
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
    throw new Error(`等待超时：${label}`);
  }
}

async function waitForServer(baseUrl, process, details) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (process.exitCode !== null) throw new Error(`工作台提前退出，退出码 ${process.exitCode}\n${details()}`);
    try {
      const response = await fetch(`${baseUrl}/api/health`, { signal: AbortSignal.timeout(1000) });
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

async function post(baseUrl, path, body) {
  const response = await fetch(`${baseUrl}${path}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(`${path} 返回 HTTP ${response.status}：${JSON.stringify(result)}`);
  return result;
}

async function readJson(path) {
  return JSON.parse(await readFile(path, "utf8"));
}

async function newPage(devtools, previousIds, pageSession) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const { targetInfos } = await devtools.send("Target.getTargets");
    const target = targetInfos.find((item) => item.type === "page"
      && !previousIds.has(item.targetId) && item.openerId);
    if (target) return { target, sessionId: await devtools.attach(target.targetId) };
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("生成资料包后未打开预览页");
}

const temporary = await mkdtemp(join(tmpdir(), "visit-pack-browser-"));
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
let app;
let chrome;
let devtools;
let chromeTempDirectory;
let appStderr = "";
const pageIdsToClose = [];

try {
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_REPORT_GLOSSARY_PATH: join(temporary, "report-glossaries.json"),
    MEDGRAPH_SYMPTOM_DIARY_DB: join(temporary, "symptom-diary.sqlite3"),
    MEDGRAPH_VISIT_QUESTION_LISTS_PATH: join(temporary, "visit-question-lists.json"),
    MEDGRAPH_VISIT_TIMELINE_DB: join(temporary, "visit-timeline.sqlite3"),
    MEDGRAPH_MEDICATION_LIST_DB: join(temporary, "medication-list.sqlite3"),
    MEDGRAPH_MEDICATION_CHECKLIST_DB: join(temporary, "medication-checklist.sqlite3"),
    MEDGRAPH_MEDICATION_TIMELINE_NOTES: join(temporary, "medication-notes.json"),
    MEDGRAPH_LAB_RESULT_TRENDS_PATH: join(temporary, "lab-trends.json"),
  };
  app = spawn("python3", ["-m", "uvicorn", "medgraph_agent.web.app:app", "--host", "127.0.0.1", "--port", String(appPort)], {
    cwd: root, env: environment, stdio: ["ignore", "ignore", "pipe"],
  });
  app.stderr.setEncoding("utf8").on("data", (chunk) => { appStderr = `${appStderr}${chunk}`.slice(-5000); });
  await waitForServer(baseUrl, app, () => appStderr.trim());

  const medicationDemo = await readJson(join(root, "medgraph_agent/medication_timeline/demo.json"));
  const demoMedication = medicationDemo.records.find((record) => record.id === "demo-med-001");
  if (!demoMedication || demoMedication.patient_id !== patientId) {
    throw new Error("仓库演示数据中未找到 demo-linlan 的阿司匹林记录");
  }
  const followUpMedication = medicationDemo.records.find((record) => record.id === "demo-med-002");
  if (!followUpMedication || followUpMedication.patient_id !== patientId) {
    throw new Error("仓库演示数据中未找到 demo-linlan 的阿司匹林随访记录");
  }
  const records = [
    {
      date: demoMedication.recorded_date,
      kind: "visit",
      title: "烟测临时门诊记录",
      summary: demoMedication.source_quote,
    },
    {
      date: followUpMedication.recorded_date,
      kind: "visit",
      title: "烟测临时随访记录",
      summary: followUpMedication.source_quote,
    },
    { date: "2023-12-30", kind: "exam", title: "烟测临时范围外记录", summary: "仅用于验证日期筛选" },
  ];
  const createdRecords = [];
  for (const record of records) {
    const result = await post(baseUrl, "/api/visit-timeline/entries", { patient_id: patientId, ...record });
    createdRecords.push(result.entry);
  }
  const medicationResult = await post(baseUrl, "/api/medication-list", {
    patient_id: patientId,
    medication_name: demoMedication.medication_name,
    dose: demoMedication.dose,
    frequency: demoMedication.frequency,
    start_date: demoMedication.start_date === "未记录" ? "" : demoMedication.start_date,
    end_date: demoMedication.stop_date === "未记录" ? "" : demoMedication.stop_date,
    active: demoMedication.stop_date === "未记录",
    notes: demoMedication.source_quote,
  });
  const medication = medicationResult.entry;
  const listResult = await post(baseUrl, "/api/visit-question-lists", {
    patient_id: patientId, visit_date: demoMedication.recorded_date, topic: "烟测临时就诊准备",
  });
  const questions = [];
  for (const text of [
    "烟测临时待问问题甲（仅用于浏览器烟测）",
    "烟测临时待问问题乙（仅用于浏览器烟测）",
  ]) {
    const result = await post(baseUrl, `/api/visit-question-lists/${encodeURIComponent(listResult.list.id)}/questions`, {
      patient_id: patientId, text, topic: "烟测临时整理问题",
    });
    questions.push(result.list.questions.at(-1));
  }

  const chromeBinary = await findChrome();
  chromeTempDirectory = await mkdtemp(join("/tmp", "mg-"));
  const chromeTempAlias = join(chromeTempDirectory, "tmp");
  await symlink(temporary, chromeTempAlias, "dir");
  let chromeStderr = "";
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${join(temporary, "chrome-profile")}`, "about:blank",
  ], { env: {
    ...process.env,
    HOME: temporary,
    XDG_CONFIG_HOME: join(temporary, "config"),
    TMPDIR: chromeTempAlias,
  }, stdio: ["ignore", "ignore", "pipe"] });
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
    `document.readyState === 'complete' && document.querySelector('#visitTimelinePatient option[value="${patientId}"]')`,
    pageSession, "示例患者加载到真实患者详情页",
  );
  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#visitTimelinePatient');
    patient.value = ${JSON.stringify(patientId)};
    patient.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor("document.querySelector('#openVisitPackBtn')", pageSession, "就诊资料入口");
  await devtools.evaluate(`(() => {
    document.querySelector('#visitPackStartDate').value = '2024-01-01';
    document.querySelector('#visitPackEndDate').value = '2024-03-31';
    document.querySelector('#openVisitPackBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelector('#visitPackDialog')?.open"
      + " && document.querySelector('#visitPackRecords')?.querySelectorAll('input[type=checkbox]').length >= 2"
      + " && document.querySelector('#visitPackMedications')?.querySelectorAll('input[type=checkbox]').length >= 1"
      + " && document.querySelector('#visitPackQuestions')?.querySelectorAll('input[type=checkbox]').length >= 2",
    pageSession, "加载资料包的记录、用药和待问问题选项",
  );
  await devtools.evaluate(`(() => {
    for (const selector of ['#visitPackRecords', '#visitPackMedications', '#visitPackQuestions']) {
      for (const input of document.querySelectorAll(selector + ' input[type="checkbox"]')) {
        input.checked = true;
        input.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
  })()`, pageSession);

  const previous = await devtools.send("Target.getTargets");
  const previousIds = new Set(previous.targetInfos.map((target) => target.targetId));
  await devtools.evaluate("document.querySelector('#generateVisitPackBtn').click()", pageSession);
  const preview = await newPage(devtools, previousIds, pageSession);
  pageIdsToClose.push(preview.target.targetId);
  await devtools.waitFor(
    "document.readyState === 'complete' && document.querySelectorAll('.pack-item').length >= 5 && document.querySelector('#printButton')",
    preview.sessionId, "生成就诊资料包打印预览",
  );
  const initialText = await devtools.evaluate("document.body.innerText", preview.sessionId);
  for (const expected of [
    "资料生成日期：", "近期记录", "烟测临时门诊记录", "烟测临时随访记录",
    demoMedication.source_quote, followUpMedication.source_quote,
    "当前用药", demoMedication.medication_name, demoMedication.dose, demoMedication.frequency,
    "问题清单", questions[0].text, questions[1].text,
  ]) {
    if (!initialText.includes(expected)) throw new Error(`预览缺少来源记录内容：${expected}`);
  }
  if (initialText.includes("烟测临时范围外记录")) throw new Error("预览包含日期范围外的临时记录");

  await devtools.evaluate(`(() => {
    const item = Array.from(document.querySelectorAll('.pack-item')).find((node) => node.innerText.includes('烟测临时随访记录'));
    if (!item) throw new Error('找不到待移除的记录');
    item.querySelector('.include-control input').click();
  })()`, preview.sessionId);
  const remainingText = await devtools.evaluate("document.body.innerText", preview.sessionId);
  if (remainingText.includes("烟测临时随访记录")) throw new Error("取消勾选后，记录仍显示在打印预览中");
  if (!remainingText.includes("烟测临时门诊记录")) throw new Error("取消一项后，剩余近期记录也被移除");
  if (!remainingText.includes(demoMedication.source_quote)) throw new Error("当前用药备注与仓库演示记录不一致");

  const recordHref = await devtools.evaluate(`Array.from(document.querySelectorAll('.pack-item'))
    .find((node) => node.innerText.includes('烟测临时门诊记录'))?.querySelector('.detail-link')?.getAttribute('href')`, preview.sessionId);
  if (!recordHref || !recordHref.includes(`/api/visit-timeline/entries/${createdRecords[0].id}`)) {
    throw new Error(`资料包未链接到对应原始记录详情：${recordHref}`);
  }
  const detailTarget = await devtools.send("Target.createTarget", { url: new URL(recordHref, baseUrl).href });
  pageIdsToClose.push(detailTarget.targetId);
  const detailSession = await devtools.attach(detailTarget.targetId);
  await devtools.waitFor(
    "document.readyState === 'complete' && document.body.innerText.includes('烟测临时门诊记录')",
    detailSession, "从资料中的记录打开原始详情",
  );

  await devtools.send("Emulation.setEmulatedMedia", { media: "print" }, preview.sessionId);
  const pdf = await devtools.send("Page.printToPDF", { printBackground: true }, preview.sessionId);
  const pdfBytes = Buffer.from(pdf.data, "base64");
  if (pdfBytes.subarray(0, 4).toString() !== "%PDF" || pdfBytes.length < 1000) {
    throw new Error("浏览器打印未生成有效 PDF");
  }
  if (process.env.VISIT_PACK_PDF_OUTPUT) {
    await writeFile(process.env.VISIT_PACK_PDF_OUTPUT, pdfBytes);
    console.log(`打印产物：${process.env.VISIT_PACK_PDF_OUTPUT}`);
  }
  console.log("真实 Chromium 烟测通过：预览包含 demo-linlan 的仓库阿司匹林演示记录和临时烟测就诊/问题资料；可取消记录、打开原始详情并打印 PDF。");
  console.log(`验证环境：${version.Browser}；患者 ${patientId}；就诊与问题为本次烟测临时新增，全部保存在临时 API 存储中；打印 PDF ${pdfBytes.length} 字节。`);
} finally {
  if (devtools?.socket.readyState === WebSocket.OPEN) {
    for (const targetIdToClose of pageIdsToClose) await devtools.send("Target.closeTarget", { targetId: targetIdToClose }).catch(() => {});
    devtools.socket.close();
  }
  await stop(chrome);
  await stop(app);
  if (chromeTempDirectory) await rm(chromeTempDirectory, { recursive: true, force: true });
  await rm(temporary, { recursive: true, force: true });
}
