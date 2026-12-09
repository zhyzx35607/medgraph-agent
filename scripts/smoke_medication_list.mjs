#!/usr/bin/env node

// Drive the real workbench in headless Chromium through Chrome DevTools Protocol.
// Uses only synthetic values and temporary storage; no browser automation package is needed.
import { spawn } from "node:child_process";
import { mkdtemp, rm, readFile, access } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:net";

const root = process.cwd();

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
    ...["/root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome",
      "/root/.cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell"],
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
    this.events = [];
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
      } else if (message.method) {
        this.events.push(message);
      }
    });
  }

  async send(method, params = {}, sessionId) {
    await this.ready;
    const id = ++this.nextId;
    const result = new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
    this.socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    return result;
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
    throw new Error(`等待超时：${description}`);
  }
}

async function waitForServer(url, process, label, details = () => "") {
  const deadline = Date.now() + 90000;
  let lastResponse = "无 HTTP 响应";
  while (Date.now() < deadline) {
    if (process.exitCode !== null) throw new Error(`${label}提前退出，退出码 ${process.exitCode}`);
    try {
      const response = await fetch(`${url}/api/health`, { signal: AbortSignal.timeout(1000) });
      const body = await response.text();
      lastResponse = `HTTP ${response.status}: ${body.slice(0, 300)}`;
      if (response.ok && JSON.parse(body).status === "ok") return;
    } catch (error) { lastResponse = error.message; }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(`${label}在 90 秒内未就绪（${lastResponse}）${details()}`);
}

async function stop(process) {
  if (process && process.exitCode === null) {
    process.kill("SIGTERM");
    await Promise.race([
      new Promise((resolve) => process.once("exit", resolve)),
      new Promise((resolve) => setTimeout(() => { process.kill("SIGKILL"); resolve(); }, 5000)),
    ]);
  }
}

const temporary = await mkdtemp(join(tmpdir(), "medgraph-medication-list-smoke-"));
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
const synthetic = {
  name: "冒烟测试药品A",
  dose: "每次1片",
  frequency: "每日1次",
  notes: "自动化验证用虚构记录",
};
let app;
let chrome;
let devtools;
let appStderr = "";

try {
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_MEDICATION_LIST_DB: join(temporary, "medication-list.sqlite3"),
    MEDGRAPH_SYMPTOM_DIARY_DB: join(temporary, "symptom-diary.sqlite3"),
  };
  const startApp = () => spawn("python3", ["-m", "uvicorn", "medgraph_agent.web.app:app",
    "--host", "127.0.0.1", "--port", String(appPort)], {
    cwd: root, env: environment, stdio: ["ignore", "ignore", "pipe"],
  });
  app = startApp();
  app.stderr.setEncoding("utf8").on("data", (chunk) => {
    appStderr = `${appStderr}${chunk}`.slice(-4000);
  });
  await waitForServer(baseUrl, app, "工作台", () => appStderr.trim());

  const chromeBinary = await findChrome();
  let chromeStderr = "";
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${join(temporary, "chrome-profile")}`,
    "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe"] });
  chrome.stderr.setEncoding("utf8").on("data", (chunk) => {
    chromeStderr = `${chromeStderr}${chunk}`.slice(-4000);
  });
  let version;
  const chromeDeadline = Date.now() + 45000;
  while (Date.now() < chromeDeadline) {
    if (chrome.exitCode !== null) throw new Error(`Chromium提前退出，退出码 ${chrome.exitCode}`);
    try {
      const response = await fetch(`${debugUrl}/json/version`, { signal: AbortSignal.timeout(500) });
      if (response.ok) { version = await response.json(); break; }
    } catch { /* Chromium is starting */ }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!version?.webSocketDebuggerUrl) {
    throw new Error(`Chromium DevTools 在 45 秒内未就绪（端口 ${debugPort}）。${chromeStderr.trim()}`);
  }

  devtools = new DevTools(version.webSocketDebuggerUrl);
  const { targetId } = await devtools.send("Target.createTarget", { url: "about:blank" });
  const pageSession = await devtools.attach(targetId);
  await devtools.send("Page.navigate", { url: `${baseUrl}/` }, pageSession);
  await devtools.waitFor(
    "document.readyState === 'complete' && document.querySelector('#personalMedicationPatient option[value=\"demo-linlan\"]')",
    pageSession, "个人用药页面和虚构患者加载",
  );

  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#personalMedicationPatient');
    patient.value = 'demo-linlan';
    patient.dispatchEvent(new Event('change', { bubbles: true }));
    document.querySelector('#personalMedicationName').value = ${JSON.stringify(synthetic.name)};
    document.querySelector('#personalMedicationDose').value = ${JSON.stringify(synthetic.dose)};
    document.querySelector('#personalMedicationFrequency').value = ${JSON.stringify(synthetic.frequency)};
    document.querySelector('#personalMedicationNotes').value = ${JSON.stringify(synthetic.notes)};
    document.querySelector('#personalMedicationForm').requestSubmit();
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#personalMedicationStatus').textContent.includes('用药记录已保存') && document.querySelector('#personalMedicationEntries').innerText.includes(${JSON.stringify(synthetic.name)})`,
    pageSession, "新增记录保存并出现在记录列表",
  );

  await stop(app);
  app = startApp();
  await waitForServer(baseUrl, app, "重新启动的工作台", () => appStderr.trim());
  await devtools.send("Page.reload", { ignoreCache: true }, pageSession);
  await devtools.waitFor(
    `document.readyState === 'complete' && document.querySelector('#personalMedicationPatient option[value="demo-linlan"]')`,
    pageSession, "重启服务后重新打开工作台",
  );
  await devtools.evaluate(`(() => {
    document.querySelector('#personalMedicationPatient').value = 'demo-linlan';
    document.querySelector('#loadPersonalMedicationBtn').click();
  })()`, pageSession);
  const savedValues = [synthetic.name, synthetic.dose, synthetic.frequency, synthetic.notes]
    .map((value) => JSON.stringify(value)).join(", ");
  await devtools.waitFor(
    `document.querySelector('#personalMedicationStatus').textContent.includes('已载入 1 条记录') && [${savedValues}].every((value) => document.querySelector('#personalMedicationEntries').innerText.includes(value))`,
    pageSession, "查看记录并核对完整字段",
  );

  await devtools.evaluate(`(() => {
    document.querySelector('.personal-medication-edit').click();
    const patient = document.querySelector('#personalMedicationPatient');
    patient.value = 'demo-zhoucen';
    patient.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelector('#personalMedicationStatus').textContent.includes('已载入 0 条记录') && document.querySelector('#personalMedicationEditingId').value === '' && document.querySelector('#personalMedicationFormTitle').textContent === '新增用药记录' && document.querySelector('#personalMedicationEntries').innerText.includes('暂无用药记录')",
    pageSession, "切换患者后自动读取独立记录并取消原患者的编辑状态",
  );
  await devtools.evaluate(`(() => {
    const patient = document.querySelector('#personalMedicationPatient');
    patient.value = 'demo-linlan';
    patient.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#personalMedicationStatus').textContent.includes('已载入 1 条记录') && document.querySelector('#personalMedicationEntries').innerText.includes(${JSON.stringify(synthetic.name)})`,
    pageSession, "切回原患者后自动重新读取已保存记录",
  );

  const beforeTargets = await devtools.send("Target.getTargets");
  const buttonPoint = await devtools.evaluate(`(() => {
    const button = document.querySelector('#printPersonalMedicationBtn');
    button.scrollIntoView({ block: 'center' });
    const rect = button.getBoundingClientRect();
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  })()`, pageSession);
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mousePressed", x: buttonPoint.x, y: buttonPoint.y, button: "left", clickCount: 1,
  }, pageSession);
  await devtools.send("Input.dispatchMouseEvent", {
    type: "mouseReleased", x: buttonPoint.x, y: buttonPoint.y, button: "left", clickCount: 1,
  }, pageSession);

  let printTarget;
  const popupDeadline = Date.now() + 10000;
  while (Date.now() < popupDeadline) {
    const targets = await devtools.send("Target.getTargets");
    printTarget = targets.targetInfos.find((target) => target.type === "page"
      && !beforeTargets.targetInfos.some((prior) => prior.targetId === target.targetId));
    if (printTarget) break;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!printTarget) {
    const printStatus = await devtools.evaluate("document.querySelector('#personalMedicationStatus').textContent", pageSession);
    const targets = await devtools.send("Target.getTargets");
    const pages = targets.targetInfos.filter((target) => target.type === "page").map((target) => ({
      targetId: target.targetId, url: target.url,
    }));
    throw new Error(`点击打印摘要按钮后没有打开摘要页面（状态：${printStatus}；页面：${JSON.stringify(pages)}）`);
  }

  const printSession = await devtools.attach(printTarget.targetId);
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes(${JSON.stringify(synthetic.name)}) && document.body.innerText.includes('更新时间')`,
    printSession, "打印摘要页面展示药名和更新时间",
  );
  const printChecks = await devtools.evaluate(`(() => ({
    title: document.title,
    body: document.body.innerText,
    hasPrintStyles: [...document.styleSheets].some((sheet) => {
      try { return [...sheet.cssRules].some((rule) => rule.conditionText?.includes('print')); }
      catch { return false; }
    }) || document.documentElement.innerHTML.includes('@media print'),
  }))()`, printSession);
  for (const value of [synthetic.dose, synthetic.frequency, synthetic.notes, "供就诊时核对"]) {
    if (!printChecks.body.includes(value)) throw new Error(`打印摘要缺少内容：${value}`);
  }
  await devtools.send("Emulation.setEmulatedMedia", { media: "print" }, printSession);
  const pdf = await devtools.send("Page.printToPDF", { printBackground: true }, printSession);
  const pdfBytes = Buffer.from(pdf.data, "base64");
  if (pdfBytes.subarray(0, 4).toString() !== "%PDF" || pdfBytes.length < 1000) {
    throw new Error("打印摘要未能生成有效 PDF");
  }

  const rawPrintResponse = await fetch(`${baseUrl}/api/medication-list/print?patient_id=demo-linlan`);
  const html = await rawPrintResponse.text();
  if (!rawPrintResponse.ok || !html.includes("@media print")) throw new Error("打印页面缺少打印样式");
  console.log("真实浏览器冒烟验证通过：新增与保存、服务重启后重新打开、查看记录、打印摘要页面和 PDF 生成均正常。");
  console.log(`验证环境：${version.Browser}；测试记录使用虚构患者 demo-linlan 和临时 SQLite 存储。`);
  console.log(`打印验证：摘要含药名、剂量、频次、备注、更新时间与核对提示；PDF ${pdfBytes.length} 字节。`);
} finally {
  if (devtools?.socket.readyState === WebSocket.OPEN) devtools.socket.close();
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
}
