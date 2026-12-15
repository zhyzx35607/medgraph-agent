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
    let lastError;
    while (Date.now() < deadline) {
      try {
        if (await this.evaluate(expression, sessionId)) return;
        lastError = undefined;
      } catch (error) {
        lastError = error;
      }
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    throw new Error(`等待超时：${description}${lastError ? `（最近错误：${lastError.message}）` : ""}`);
  }

  async waitForEvent(method, sessionId, description) {
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline) {
      const index = this.events.findIndex((event) => event.method === method
        && (!sessionId || event.sessionId === sessionId));
      if (index >= 0) return this.events.splice(index, 1)[0];
      await new Promise((resolve) => setTimeout(resolve, 50));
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
  ], { env: { ...process.env, HOME: temporary, XDG_CONFIG_HOME: join(temporary, "config") }, stdio: ["ignore", "ignore", "pipe"] });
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

  const edited = {
    dose: "每次2片",
    notes: "自动化验证编辑后的虚构备注",
  };
  await devtools.evaluate(`document.querySelector('.personal-medication-edit').click()`, pageSession);
  const editForm = await devtools.evaluate(`(() => ({
    title: document.querySelector('#personalMedicationFormTitle').textContent,
    name: document.querySelector('#personalMedicationName').value,
    dose: document.querySelector('#personalMedicationDose').value,
    frequency: document.querySelector('#personalMedicationFrequency').value,
    notes: document.querySelector('#personalMedicationNotes').value,
    entryId: document.querySelector('#personalMedicationEditingId').value,
  }))()`, pageSession);
  if (editForm.title !== "编辑用药记录" || editForm.name !== synthetic.name
    || editForm.dose !== synthetic.dose || editForm.frequency !== synthetic.frequency
    || editForm.notes !== synthetic.notes || !editForm.entryId) {
    throw new Error(`编辑表单未载入原始记录：${JSON.stringify(editForm)}`);
  }
  await devtools.evaluate(`(() => {
    document.querySelector('#personalMedicationDose').value = ${JSON.stringify(edited.dose)};
    document.querySelector('#personalMedicationNotes').value = ${JSON.stringify(edited.notes)};
    document.querySelector('#personalMedicationForm').requestSubmit();
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#personalMedicationStatus').textContent.includes('用药记录已更新') && document.querySelector('#personalMedicationEntries').innerText.includes(${JSON.stringify(edited.dose)}) && document.querySelector('#personalMedicationEntries').innerText.includes(${JSON.stringify(edited.notes)})`,
    pageSession, "通过工作台编辑记录并保存修改",
  );

  const clickPageButton = async (selector, description) => {
    const buttonPoint = await devtools.evaluate(`(() => {
      const button = document.querySelector(${JSON.stringify(selector)});
      if (!button) return null;
      button.scrollIntoView({ block: 'center', behavior: 'instant' });
      return new Promise((resolve) => {
        let previousRect;
        let stableFrames = 0;
        const deadline = performance.now() + 8000;
        const sample = () => {
          const rect = button.getBoundingClientRect();
          const x = rect.x + rect.width / 2;
          const y = rect.y + rect.height / 2;
          const hit = document.elementFromPoint(x, y);
          const point = {
            x,
            y,
            visible: rect.width > 0 && rect.height > 0 && rect.top >= 0 && rect.bottom <= innerHeight,
            hitButton: hit === button || button.contains(hit),
            hitTarget: hit ? hit.tagName.toLowerCase() + "#" + hit.id + "." + hit.className : null,
            top: rect.top,
            bottom: rect.bottom,
            scrollY: window.scrollY,
          };
          const settled = previousRect
            && Math.abs(rect.top - previousRect.top) < 0.5
            && Math.abs(rect.left - previousRect.left) < 0.5;
          stableFrames = point.visible && point.hitButton && settled ? stableFrames + 1 : 0;
          if (stableFrames >= 3 || performance.now() >= deadline) resolve(point);
          else {
            previousRect = rect;
            requestAnimationFrame(sample);
          }
        };
        requestAnimationFrame(sample);
      });
    })()`, pageSession);
    if (!buttonPoint?.visible || !buttonPoint.hitButton) {
      throw new Error(`${description}当前不可点击：${JSON.stringify(buttonPoint)}`);
    }
    await devtools.send("Input.dispatchMouseEvent", {
      type: "mouseMoved", x: buttonPoint.x, y: buttonPoint.y,
    }, pageSession);
    await devtools.send("Input.dispatchMouseEvent", {
      type: "mousePressed", x: buttonPoint.x, y: buttonPoint.y, button: "left", clickCount: 1,
    }, pageSession);
    await devtools.send("Input.dispatchMouseEvent", {
      type: "mouseReleased", x: buttonPoint.x, y: buttonPoint.y, button: "left", clickCount: 1,
    }, pageSession);
    return buttonPoint;
  };

  const clickAndOpenPage = async (selector, description, statusSelector) => {
    const beforeTargets = await devtools.send("Target.getTargets");
    await devtools.send("Target.activateTarget", { targetId });
    const buttonPoint = await clickPageButton(selector, description);
    let target;
    const popupDeadline = Date.now() + 10000;
    while (Date.now() < popupDeadline) {
      const targets = await devtools.send("Target.getTargets");
      target = targets.targetInfos.find((candidate) => candidate.type === "page"
        && !beforeTargets.targetInfos.some((prior) => prior.targetId === candidate.targetId));
      if (target) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (!target) {
      const status = await devtools.evaluate(`document.querySelector(${JSON.stringify(statusSelector)})?.textContent || ""`, pageSession);
      throw new Error(`点击${description}后没有打开预览页（状态：${status}；按钮坐标：${JSON.stringify(buttonPoint)}）`);
    }
    return { target, session: await devtools.attach(target.targetId) };
  };

  await clickPageButton(".personal-medication-create-checklist-plan", "加入每日时间表");
  await devtools.waitFor(
    `document.querySelector('#checklistMedicationEntryId').value && !document.querySelector('#checklistMedicationEntryInfo').hidden && document.querySelector('#checklistMedicationName').value === ${JSON.stringify(synthetic.name)} && document.querySelector('#checklistDoseText').value === ${JSON.stringify(edited.dose)} && document.querySelector('#checklistMedicationEntryInfo').textContent.includes(${JSON.stringify(synthetic.frequency)}) && document.querySelector('#checklistMedicationEntryInfo').textContent.includes(${JSON.stringify(edited.notes)})`,
    pageSession, "个人用药记录已带入每日时间表表单",
  );
  const schedule = await devtools.evaluate(`(() => ({
    start: document.querySelector('#checklistStartDate').value,
    end: document.querySelector('#checklistEndDate').value,
    patient: document.querySelector('#checklistPatientSelect').value,
    entryId: document.querySelector('#checklistMedicationEntryId').value,
  }))()`, pageSession);
  const dailyTimes = ["08:00", "12:00", "18:00", "22:00"];
  await devtools.evaluate(`(() => {
    const times = document.querySelector('#checklistDailyTimes');
    times.value = ${JSON.stringify(dailyTimes.join(", "))};
    times.dispatchEvent(new Event('input', { bubbles: true }));
    times.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await clickPageButton("#saveChecklistPlanBtn", "保存服药计划");
  await devtools.waitFor(
    `document.querySelector('#checklistStatus').textContent.includes('服药计划已保存') && document.querySelector('#checklistPlanList').innerText.includes(${JSON.stringify(synthetic.name)}) && document.querySelector('#checklistPlanList').innerText.includes(${JSON.stringify(edited.dose)}) && document.querySelector('#checklistPlanList').innerText.includes(${JSON.stringify(synthetic.frequency)}) && document.querySelector('#checklistPlanList').innerText.includes(${JSON.stringify(edited.notes)}) && ${JSON.stringify(dailyTimes)}.every((time) => document.querySelector('#checklistPlanList').innerText.includes(time))`,
    pageSession, "服药计划保存并显示药名、剂量、原频次、备注和明确时间",
  );
  await devtools.evaluate(`(() => {
    const date = document.querySelector('#checklistDate');
    date.value = ${JSON.stringify(schedule.end)};
    date.dispatchEvent(new Event('change', { bubbles: true }));
  })()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#checklistStatus').textContent.includes(${JSON.stringify(`${schedule.end} 的服药清单已更新`)}) && document.querySelector('#checklistDayList').innerText.includes(${JSON.stringify(synthetic.name)})`,
    pageSession, "计划末日每日清单已显示药品",
  );

  let { target: checklistPrintTarget, session: checklistPrintSession } = await clickAndOpenPage(
    "#printChecklistBtn", "打印最近七天", "#checklistStatus",
  );
  await devtools.waitFor(
    `document.readyState === 'complete' && document.querySelectorAll('tbody tr.day-heading').length === 7 && document.body.innerText.includes(${JSON.stringify(synthetic.name)})`,
    checklistPrintSession, "打开一周服药时间表打印预览并载入七天数据",
  );
  const checklistPrint = await devtools.evaluate(`(() => {
    const days = [...document.querySelectorAll('tbody tr.day-heading')]
      .map((row) => row.innerText.trim());
    const rows = [...document.querySelectorAll('tbody tr:not(.day-heading)')]
      .filter((row) => row.cells[1]?.textContent.trim() === ${JSON.stringify(synthetic.name)});
    const times = Object.fromEntries(${JSON.stringify(dailyTimes)}.map((time) => [
      time, rows.filter((row) => row.cells[0]?.textContent.trim() === time).length,
    ]));
    const body = document.body.innerText;
    return {
      days,
      doseRows: rows.length,
      times,
      sourceFrequencyRows: rows.filter((row) => row.cells[3]?.textContent.trim() === ${JSON.stringify(synthetic.frequency)}).length,
      sourceNoteRows: rows.filter((row) => row.cells[4]?.textContent.trim() === ${JSON.stringify(edited.notes)}).length,
      hasHeaders: ["原记录频次", "用药备注", "剂量记录"].every((header) => body.includes(header)),
      hasMedication: body.includes(${JSON.stringify(synthetic.name)}),
      hasDose: body.includes(${JSON.stringify(edited.dose)}),
    };
  })()`, checklistPrintSession);
  const expectedDays = Array.from({ length: 7 }, (_, index) => {
    const day = new Date(`${schedule.start}T00:00:00Z`);
    day.setUTCDate(day.getUTCDate() + index);
    return day.toISOString().slice(0, 10);
  });
  if (JSON.stringify(checklistPrint.days) !== JSON.stringify(expectedDays)
    || checklistPrint.doseRows !== dailyTimes.length * 7
    || checklistPrint.sourceFrequencyRows !== dailyTimes.length * 7
    || checklistPrint.sourceNoteRows !== dailyTimes.length * 7
    || dailyTimes.some((time) => checklistPrint.times[time] !== 7)
    || !checklistPrint.hasHeaders || !checklistPrint.hasMedication || !checklistPrint.hasDose) {
    throw new Error(`一周打印预览数据不完整：${JSON.stringify(checklistPrint)}`);
  }
  await devtools.send("Target.closeTarget", { targetId: checklistPrintTarget.targetId });

  const openPrintPage = async () => {
    const beforeTargets = await devtools.send("Target.getTargets");
    await devtools.send("Target.activateTarget", { targetId });
    const buttonPoint = await clickPageButton("#printPersonalMedicationBtn", "打印就诊携带页");

    let target;
    const popupDeadline = Date.now() + 10000;
    while (Date.now() < popupDeadline) {
      const targets = await devtools.send("Target.getTargets");
      target = targets.targetInfos.find((candidate) => candidate.type === "page"
        && !beforeTargets.targetInfos.some((prior) => prior.targetId === candidate.targetId));
      if (target) break;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (!target) {
      const printStatus = await devtools.evaluate("document.querySelector('#personalMedicationStatus').textContent", pageSession);
      throw new Error(`点击打印摘要按钮后没有打开摘要页面（状态：${printStatus}；按钮坐标：${JSON.stringify(buttonPoint)}）`);
    }
    return { target, session: await devtools.attach(target.targetId) };
  };

  let { target: printTarget, session: printSession } = await openPrintPage();
  await devtools.waitFor(
    `document.readyState === 'complete' && document.body.innerText.includes(${JSON.stringify(synthetic.name)}) && document.body.innerText.includes('信息更新时间')`,
    printSession, "打印摘要页面展示药名和更新时间",
  );
  const printChecks = await devtools.evaluate("document.body.innerText", printSession);
  for (const value of [edited.dose, synthetic.frequency, edited.notes, "使用时间 / 频次", "供就诊时核对", "用户自行录入", "信息更新时间"]) {
    if (!printChecks.includes(value)) throw new Error(`打印摘要缺少内容：${value}`);
  }
  for (const value of ["建议服用", "请调整剂量"]) {
    if (printChecks.includes(value)) throw new Error(`打印摘要意外包含医疗建议：${value}`);
  }
  await devtools.send("Emulation.setEmulatedMedia", { media: "print" }, printSession);
  const pdf = await devtools.send("Page.printToPDF", { printBackground: true }, printSession);
  const pdfBytes = Buffer.from(pdf.data, "base64");
  if (pdfBytes.subarray(0, 4).toString() !== "%PDF" || pdfBytes.length < 1000) {
    throw new Error("打印摘要未能生成有效 PDF");
  }
  await devtools.send("Target.closeTarget", { targetId: printTarget.targetId });

  await devtools.evaluate(`document.querySelector('.personal-medication-deactivate').click()`, pageSession);
  await devtools.waitFor(
    `document.querySelector('#personalMedicationStatus').textContent.includes('记录已停用') && document.querySelector('.personal-medication-group[aria-label="历史用药"] .personal-medication-card')?.innerText.includes(${JSON.stringify(synthetic.name)}) && !document.querySelector('.personal-medication-deactivate')`,
    pageSession, "通过工作台停用记录并查看停用状态",
  );

  ({ target: printTarget, session: printSession } = await openPrintPage());
  await devtools.waitFor(
    `document.readyState === 'complete' && document.querySelector('h2')?.innerText === '当前用药' && document.querySelector('h2')?.nextElementSibling?.innerText === '暂无记录' && [...document.querySelectorAll('h2')].some((heading) => heading.innerText === '历史用药' && heading.nextElementSibling?.innerText.includes(${JSON.stringify(synthetic.name)}))`,
    printSession, "停用后打印摘要将记录保留在历史用药中",
  );
  const stoppedPrintText = await devtools.evaluate("document.body.innerText", printSession);
  for (const value of [synthetic.name, edited.dose, synthetic.frequency, edited.notes]) {
    if (!stoppedPrintText.includes(value)) throw new Error(`停用后的打印摘要缺少历史记录内容：${value}`);
  }
  await devtools.send("Target.closeTarget", { targetId: printTarget.targetId });

  const rawPrintResponse = await fetch(`${baseUrl}/api/medication-list/print?patient_id=demo-linlan`);
  const html = await rawPrintResponse.text();
  if (!rawPrintResponse.ok || !html.includes("@media print") || !html.includes(synthetic.name)
    || !html.includes("暂无记录")) throw new Error("停用后的打印页面未同时展示空当前清单和历史记录");

  const deleteClick = devtools.evaluate("document.querySelector('.personal-medication-delete').click()", pageSession);
  await devtools.waitForEvent("Page.javascriptDialogOpening", pageSession, "永久删除确认框");
  await devtools.send("Page.handleJavaScriptDialog", { accept: true }, pageSession);
  await deleteClick;
  await devtools.waitFor(
    `document.querySelector('#personalMedicationStatus').textContent.includes('记录已删除') && !document.querySelector('.personal-medication-card')`,
    pageSession, "确认永久删除并从记录列表移除",
  );
  const remaining = await fetch(`${baseUrl}/api/medication-list?patient_id=demo-linlan`).then((response) => response.json());
  if (!remaining.entries || remaining.entries.length !== 0) throw new Error("永久删除后 API 仍返回用药记录");
  const deletedPrint = await fetch(`${baseUrl}/api/medication-list/print?patient_id=demo-linlan`);
  const deletedHtml = await deletedPrint.text();
  const emptyCurrentSection = '<h2>当前用药</h2><p class="empty">暂无记录</p>';
  const emptyHistorySection = '<h2>历史用药</h2><p class="empty">暂无记录</p>';
  if (!deletedPrint.ok || deletedHtml.includes(synthetic.name)
    || !deletedHtml.includes(emptyCurrentSection) || !deletedHtml.includes(emptyHistorySection)) {
    throw new Error("永久删除后的打印摘要未分别显示空的当前和历史用药区");
  }

  console.log("真实浏览器冒烟验证通过：新增与保存、重启后查看、界面编辑、打印摘要与 PDF、停用及确认永久删除均正常。");
  console.log(`验证环境：${version.Browser}；测试记录使用虚构患者 demo-linlan 和临时 SQLite 存储。`);
  console.log(`打印验证：摘要含药名、编辑后的剂量和备注、使用时间 / 频次、更新时间与核对提示；PDF ${pdfBytes.length} 字节；停用或删除后药品均不再显示。`);
} finally {
  if (devtools?.socket.readyState === WebSocket.OPEN) devtools.socket.close();
  await stop(chrome);
  await stop(app);
  await rm(temporary, { recursive: true, force: true });
}
