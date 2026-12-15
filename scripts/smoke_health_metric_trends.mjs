#!/usr/bin/env node

// 在真实工作台页面新增、筛选健康指标记录，并检查趋势图和打印页。
import { spawn } from "node:child_process";
import { access, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { createServer } from "node:net";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const metricName = "冒烟虚构收缩压";
const unit = "mmHg";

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
    this.runtimeErrors = [];
    this.ready = new Promise((resolve, reject) => {
      this.socket.addEventListener("open", resolve, { once: true });
      this.socket.addEventListener("error", reject, { once: true });
    });
    this.socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.method === "Runtime.exceptionThrown") {
        this.runtimeErrors.push(message.params.exceptionDetails.exception?.description
          || message.params.exceptionDetails.text);
      }
      if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") {
        this.runtimeErrors.push(message.params.args.map((argument) => argument.value || "").join(" "));
      }
      if (message.method === "Network.loadingFailed") {
        this.runtimeErrors.push(`网络请求失败：${message.params.errorText}`);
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
    const pageState = await this.evaluate(`JSON.stringify({
      url: location.href,
      readyState: document.readyState,
      title: document.title,
      patientOptions: document.querySelector('#healthMetricPatient')?.innerHTML,
      healthMetricStatus: document.querySelector('#healthMetricStatus')?.innerText,
      scripts: [...document.scripts].map((script) => script.src),
      resources: performance.getEntriesByType('resource').map((resource) => ({
        name: resource.name, duration: resource.duration, transferSize: resource.transferSize,
        responseStatus: resource.responseStatus
      })),
      pageText: document.body?.innerText.slice(0, 1200)
    })`, sessionId).catch((error) => `无法读取页面状态：${error.message}`);
    throw new Error(`等待超时：${description}\n页面状态：${pageState}\n浏览器错误：${this.runtimeErrors.join("\n")}`);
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

async function waitForTarget(devtools, currentTargetId, urlPart) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const { targetInfos } = await devtools.send("Target.getTargets");
    const target = targetInfos.find((item) => item.type === "page"
      && item.targetId !== currentTargetId && item.url.includes(urlPart));
    if (target) return target;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`点击打印入口后未打开页面：${urlPart}`);
}

async function stop(process) {
  if (!process || process.exitCode !== null) return;
  process.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => process.once("exit", resolve)),
    new Promise((resolve) => setTimeout(() => { process.kill("SIGKILL"); resolve(); }, 5000)),
  ]);
}

const temporary = await mkdtemp(join(tmpdir(), "health-metric-trends-smoke-"));
const appPort = await freePort();
const debugPort = await freePort();
const baseUrl = `http://127.0.0.1:${appPort}`;
const debugUrl = `http://127.0.0.1:${debugPort}`;
let app;
let chrome;
let devtools;
let appStderr = "";
let chromeStderr = "";

try {
  const environment = {
    ...process.env,
    XDG_DATA_HOME: join(temporary, "data"),
    MEDGRAPH_HEALTH_METRIC_DB: join(temporary, "health-metrics.sqlite3"),
  };
  app = spawn("python3", ["-m", "uvicorn", "medgraph_agent.web.app:app",
    "--host", "127.0.0.1", "--port", String(appPort)], {
    cwd: root, env: environment, stdio: ["ignore", "ignore", "pipe"],
  });
  app.stderr.setEncoding("utf8").on("data", (chunk) => {
    appStderr = `${appStderr}${chunk}`.slice(-5000);
  });
  await waitForServer(baseUrl, app, () => appStderr.trim());

  const chromeBinary = await findChrome();
  chrome = spawn(chromeBinary, [
    "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
    "--disable-popup-blocking", "--no-first-run", "--no-default-browser-check",
    `--remote-debugging-port=${debugPort}`, `--user-data-dir=${join(temporary, "chrome-profile")}`, "about:blank",
  ], { env: { ...process.env, HOME: temporary, XDG_CONFIG_HOME: join(temporary, "config") }, stdio: ["ignore", "ignore", "pipe"] });
  chrome.stderr.setEncoding("utf8").on("data", (chunk) => {
    chromeStderr = `${chromeStderr}${chunk}`.slice(-3000);
  });

  let version;
  const chromeDeadline = Date.now() + 45000;
  while (Date.now() < chromeDeadline) {
    if (chrome.exitCode !== null) throw new Error(`Chromium提前退出，退出码 ${chrome.exitCode}\n${chromeStderr}`);
    try {
      const response = await fetch(`${debugUrl}/json/version`, { signal: AbortSignal.timeout(500) });
      if (response.ok) { version = await response.json(); break; }
    } catch { /* Chromium is starting */ }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (!version?.webSocketDebuggerUrl) throw new Error(`Chromium DevTools 未就绪\n${chromeStderr}`);

  devtools = new DevTools(version.webSocketDebuggerUrl);
  const { targetId } = await devtools.send("Target.createTarget", { url: "about:blank" });
  const pageSession = await devtools.attach(targetId);
  await devtools.send("Page.navigate", { url: `${baseUrl}/` }, pageSession);
  await devtools.waitFor(
    "document.readyState === 'complete' && document.querySelector('#healthMetricPatient option[value=\"demo-linlan\"]')",
    pageSession, "健康指标面板和虚构患者加载",
  );

  const records = [
    { date: "2026-02-01", metric: metricName, value: "120", unit },
    { date: "2026-03-15", metric: metricName, value: "126", unit },
    { date: "2026-05-12", metric: metricName, value: "134", unit },
    { date: "2026-02-12", metric: "冒烟虚构心率", value: "72", unit: "次/分" },
  ];
  for (const record of records) {
    const form = {
      patient: "demo-linlan",
      metric: record.metric,
      date: record.date,
      value: record.value,
      unit: record.unit,
    };
    await devtools.evaluate(`(() => {
      const values = ${JSON.stringify(form)};
      const set = (selector, value) => {
        const element = document.querySelector(selector);
        element.value = value;
        element.dispatchEvent(new Event('input', { bubbles: true }));
        element.dispatchEvent(new Event('change', { bubbles: true }));
      };
      set('#healthMetricPatient', values.patient);
      set('#healthMetricName', values.metric);
      set('#healthMetricDate', values.date);
      set('#healthMetricValue', values.value);
      set('#healthMetricUnit', values.unit);
      set('#healthMetricNotes', '仅供冒烟验证的虚构数据');
      document.querySelector('#saveHealthMetricBtn').click();
    })()`, pageSession);
    await devtools.waitFor(
      `document.querySelector('#healthMetricResults').innerText.includes(${JSON.stringify(record.value)})`
        + ` && document.querySelector('#healthMetricResults').innerText.includes(${JSON.stringify(record.date)})`,
      pageSession, `保存并显示 ${record.metric} ${record.date} 记录`,
    );
  }

  const allEntriesResponse = await fetch(
    `${baseUrl}/api/health-metric-trends?patient_id=demo-linlan&metric_name=${encodeURIComponent(metricName)}`,
  );
  if (!allEntriesResponse.ok) throw new Error("无法读取新增的健康指标记录");
  const allEntries = (await allEntriesResponse.json()).entries;
  const entryToEdit = allEntries.find((entry) => entry.recorded_at.startsWith("2026-02-01"));
  if (!entryToEdit) throw new Error("找不到要编辑的冒烟记录");
  await devtools.evaluate(`(() => {
    const filter = document.querySelector('#healthMetricFilter');
    filter.value = ${JSON.stringify(metricName)};
    filter.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#healthMetricResults').querySelector('[data-edit-health-entry="${entryToEdit.id}"]')`,
    pageSession, "按指标类型筛选后加载编辑入口",
  );
  await devtools.evaluate(`(() => {
    const button = document.querySelector('[data-edit-health-entry="${entryToEdit.id}"]');
    if (!button) throw new Error('找不到指标记录编辑入口');
    button.click();
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelector('#healthMetricValue').value === '120'", pageSession, "编辑表单加载原始记录",
  );
  await devtools.evaluate(`(() => {
    const value = document.querySelector('#healthMetricValue');
    value.value = '121';
    value.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('#saveHealthMetricBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelector('#healthMetricResults').innerText.includes('121')", pageSession, "保存修改后的指标值",
  );

  await devtools.evaluate(`(() => {
    const set = (selector, value) => {
      const element = document.querySelector(selector);
      element.value = value;
      element.dispatchEvent(new Event('input', { bubbles: true }));
      element.dispatchEvent(new Event('change', { bubbles: true }));
    };
    set('#healthMetricFilter', ${JSON.stringify(metricName)});
    set('#healthMetricStartDate', '2026-02-01');
    set('#healthMetricEndDate', '2026-03-31');
    document.querySelector('#loadHealthMetricTrendBtn').click();
  })()`, pageSession);
  await devtools.waitFor(
    "document.querySelector('#healthMetricResults').innerText.includes('121')"
      + " && document.querySelector('#healthMetricResults').innerText.includes('126')"
      + " && document.querySelector('#healthMetricResults svg')"
      + " && document.querySelectorAll('#healthMetricResults [data-health-entry-id]').length === 2"
      + " && !document.querySelector('#loadHealthMetricTrendBtn').disabled",
    pageSession, "按指标和日期范围显示趋势图",
  );
  const filteredText = await devtools.evaluate(
    "document.querySelector('#healthMetricResults').innerText", pageSession,
  );
  for (const expected of [metricName, "2026-02-01", "2026-03-15", "121", "126", unit]) {
    if (!filteredText.includes(expected)) throw new Error(`趋势明细缺少 ${expected}`);
  }
  if (filteredText.includes("134") || filteredText.includes("冒烟虚构心率")) {
    throw new Error("指标或日期范围筛选未排除范围外记录");
  }

  await devtools.evaluate("document.querySelector('#printHealthMetricTrendBtn').click()", pageSession);
  const printTarget = await waitForTarget(devtools, targetId, "/api/health-metric-trends/print");
  const printSession = await devtools.attach(printTarget.targetId);
  await devtools.waitFor("document.readyState === 'complete' && document.querySelector('body')", printSession, "打印页加载");
  const printContent = await devtools.evaluate("document.body.innerText", printSession);
  for (const expected of [metricName, "2026-02-01", "2026-03-15", "121", "126", unit]) {
    if (!printContent.includes(expected)) throw new Error(`打印页缺少 ${expected}`);
  }
  await devtools.evaluate(`(() => {
    window.__smokePrintCalled = false;
    window.print = () => { window.__smokePrintCalled = true; };
    [...document.querySelectorAll('button')].find((button) => button.innerText.includes('打印')).click();
  })()`, printSession);
  await devtools.waitFor("window.__smokePrintCalled === true", printSession, "打印入口调用浏览器打印");

  console.log("健康指标页面冒烟通过：已新增并编辑虚构数据、按指标和日期筛选趋势图、生成含日期和单位的打印页。");
} finally {
  if (devtools) devtools.socket.close();
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
}
