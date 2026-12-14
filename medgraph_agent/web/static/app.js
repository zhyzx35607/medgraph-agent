(function () {
  "use strict";

  let demoCases = [];
  let followupAnswers = [];
  const entropyHistory = [];
  let reasoningCandidates = [];
  let activeConsultation;
  let lastCase = "";
  let latestTimeline = null;
  let medicationTimelineState = { patientId: "", records: [], filters: {} };
  let labTrendRecordCount = 0;
  let labTrendRecords = [];
  let visitQuestionLists = [];
  let visitQuestionListId = "";
  let visitQuestionList = null;
  let visitQuestionFollowUpCandidates = [];
  let visitPrepSummaryRequestId = 0;
  let visitPrepSummaryQuery = "";
  let labCsvPreviewId = "";
  let labCsvPreviewPatientId = "";
  let patientBriefHtmlUrl = "";
  let visitSummaryRecords = [];
  let visitSummaryEdits = {};
  let visitSummaryExport = null;
  let visitSummaryHtmlUrl = "";
  let activeReport = null;
  let selectedReportTerms = new Set();
  let reportTermsById = new Map();
  const markupEscapes = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const escapeText = (value) => String(value).replace(/[&<>"']/g, (char) => markupEscapes[char]);

  const el = (id) => document.getElementById(id);

  function splitCsv(text) {
    return text
      .split(/[,，、;；\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function buildPayload() {
    const ageRaw = el("patientAge").value.trim();
    const llmEnabled = el("llmEnabled").checked;
    const payload = {
      clinical_text: el("clinicalText").value.trim(),
      patient_profile: {
        age: ageRaw ? parseInt(ageRaw, 10) : null,
        sex: el("patientSex").value,
        allergies: splitCsv(el("patientAllergies").value),
        past_history: splitCsv(el("patientHistory").value),
        current_medications: splitCsv(el("medicationList").value),
        pregnant: el("patientPregnant").checked
      },
      followup_answers: followupAnswers,
      proposed_plan: el("proposedPlan").value
        .split(/\n+/)
        .map((s) => s.trim())
        .filter(Boolean),
      top_k_diseases: 6,
      max_questions: 3
    };
    if (llmEnabled) {
      payload.llm_config = {
        enabled: true,
        base_url: el("llmBaseUrl").value.trim() || "https://api.openai.com/v1",
        api_key: el("llmApiKey").value.trim(),
        model: el("llmModel").value.trim() || "gpt-4o-mini"
      };
    }
    return payload;
  }

  function resetStepper() {
    for (let i = 1; i <= 5; i++) {
      const step = document.querySelector(`.step[data-stage="${i}"]`);
      if (step) step.classList.remove("done");
      const ms = el(`ms-${i}`);
      if (ms) ms.textContent = "--";
    }
  }

  function markStageDone(stageNum, ms) {
    const step = document.querySelector(`.step[data-stage="${stageNum}"]`);
    if (step) step.classList.add("done");
    const msEl = el(`ms-${stageNum}`);
    if (msEl && ms !== undefined) msEl.textContent = `${ms.toFixed(1)}ms`;
  }

  function renderFollowupMemory() {
    const box = el("followupMemoryBox");
    const tags = el("followupTags");
    el("followupCount").textContent = String(followupAnswers.length);
    if (!followupAnswers.length) {
      box.hidden = true;
      tags.innerHTML = "";
      return;
    }
    box.hidden = false;
    tags.innerHTML = followupAnswers
      .map((a) => {
        const cls = a.status === "present" ? "present" : "excluded";
        return `<span class="tag ${cls}">${escapeText(a.phenotype_id)}: ${escapeText(a.note || a.status)}</span>`;
      })
      .join("");
  }

  function renderStage1(s1) {
    const latMap = { right: "右眼(OD)", left: "左眼(OS)", bilateral: "双眼(OU)", unspecified: "未指定" };
    el("s1Modifiers").textContent = `侧别: ${latMap[s1.dominant_laterality] || s1.dominant_laterality} | 起病: ${s1.dominant_onset}`;

    const presEl = el("presentPhenotypes");
    if (!s1.present_phenotypes.length) {
      presEl.innerHTML = "<span class='empty-hint'>未匹配到阳性表型</span>";
    } else {
      presEl.innerHTML = s1.present_phenotypes
        .map(
          (p) =>
            `<span class="tag present ${p.is_red_flag_signal ? "red-signal" : ""}">+${escapeText(p.name_zh)} <small>${escapeText(p.id)}</small></span>`
        )
        .join("");
    }

    const exclEl = el("excludedPhenotypes");
    if (!s1.excluded_phenotypes.length) {
      exclEl.innerHTML = "<span class='empty-hint'>无显式阴性排除项</span>";
    } else {
      exclEl.innerHTML = s1.excluded_phenotypes
        .map((p) => `<span class="tag excluded">-${escapeText(p.name_zh)} <small>${escapeText(p.id)}</small></span>`)
        .join("");
    }
  }

  function renderStage2(s2) {
    reasoningCandidates = s2.candidates || [];
    const banner = el("redFlagBanner");
    if (s2.red_flag_alerts && s2.red_flag_alerts.length) {
      banner.hidden = false;
      banner.innerHTML = s2.red_flag_alerts
        .map(
          (rf) => `
          <div class="red-flag-title">🚨 红旗重症预警 [${rf.severity.toUpperCase()}] · ${escapeText(rf.disease_name)}（后验 ${(rf.posterior_probability * 100).toFixed(1)}%）</div>
          <div>${escapeText(rf.reason)}</div>
          <div><small><strong>立即建议评估：</strong>${escapeText(rf.immediate_actions.join(" / "))}</small></div>
        `
        )
        .join("<hr/>");
    } else {
      banner.hidden = true;
      banner.innerHTML = "";
    }

    el("otherProbText").textContent = `未建模假说(Other): ${(s2.unmodeled_other_probability * 100).toFixed(1)}%`;
    const rankEl = el("diseaseRanking");
    if (!s2.candidates.length) {
      rankEl.innerHTML = "<span class='empty-hint'>无激活候选疾病</span>";
      return;
    }
    const maxScore = Math.max(...s2.candidates.map((c) => Math.max(c.positive_score + c.coverage_bonus, 1)), 1);
    rankEl.innerHTML = s2.candidates
      .map((c) => {
        const posW = Math.min(100, (c.positive_score / maxScore) * 100);
        const covW = Math.min(100 - posW, (c.coverage_bonus / maxScore) * 100);
        return `
          <div class="disease-card">
            <div class="disease-head">
              <span class="disease-name">#${c.rank} ${escapeText(c.name_zh)} <small>(${escapeText(c.icd10)})</small></span>
              <span class="disease-prob">${(c.posterior_probability * 100).toFixed(1)}%</span>
            </div>
            <div class="bar-track" title="绿色: 阳性IC加分 | 蓝色: 核心协同加分">
              <div class="bar-pos" style="width:${posW.toFixed(1)}%"></div>
              <div class="bar-cov" style="width:${covW.toFixed(1)}%"></div>
            </div>
            <div class="score-breakdown">
              <span>总分: <strong>${c.total_score.toFixed(2)}</strong></span>
              <span>阳性IC: +${c.positive_score.toFixed(2)}</span>
              <span>协同: +${c.coverage_bonus.toFixed(2)}</span>
              <span>阴性惩罚: -${c.exclusion_penalty.toFixed(2)}</span>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderStage3(s3) {
    el("entropyText").textContent = `当前竞争熵 H(D): ${s3.prior_entropy_bits.toFixed(3)} bits`;
    entropyHistory[followupAnswers.length] = s3.prior_entropy_bits;
    const posterior = reasoningCandidates.map((c) =>
      `${c.name_zh} ${(c.posterior_probability * 100).toFixed(1)}%`).join(" · ");
    el("posteriorUpdates").textContent = posterior;
    const ceiling = Math.max(1, Math.ceil(Math.max(...entropyHistory.filter(Number.isFinite))));
    const points = entropyHistory.map((value, index) => ({
      x: 44 + index * (576 / Math.max(entropyHistory.length - 1, 1)),
      y: 94 - value / ceiling * 72,
      value,
      round: index
    }));
    el("entropyChart").innerHTML = `
      <path d="M44 22V94H620" fill="none" stroke="#94a3b8"></path>
      <text x="2" y="24">${ceiling} bit</text><text x="20" y="96">0</text>
      <polyline points="${points.filter(Boolean).map(({ x, y }) => `${x},${y}`).join(" ")}" fill="none" stroke="#15803d" stroke-width="3"></polyline>
      ${points.map(({ x, y, value, round }) => `
        <circle cx="${x}" cy="${y}" r="4" fill="#15803d"><title>第 ${round} 轮 · ${value.toFixed(3)} bits</title></circle>`).join("")}
      <text x="44" y="113">第 0 轮</text>
      ${points.length > 1 ? `<text x="620" y="113" text-anchor="end">第 ${entropyHistory.length - 1} 轮</text>` : ""}
    `;
    const qEl = el("questionCards");
    if (!s3.questions || !s3.questions.length) {
      qEl.innerHTML = "<span class='empty-hint'>当前候选已充分收敛或无剩余可追问表型。</span>";
      return;
    }
    qEl.innerHTML = s3.questions
      .map(
        (q) => `
        <div class="q-card">
          <div class="q-meta">
            <span>${escapeText(q.phenotype_id)} · ${escapeText(q.phenotype_name)}</span>
            <span>ΔH = ${q.information_gain_bits.toFixed(4)} bits · 两步单位成本 ${q.two_step_cost_weighted_information_gain.toFixed(4)}</span>
          </div>
          <div class="q-text">${escapeText(q.question_text)}</div>
          <div class="q-rationale">${escapeText(q.rationale)}</div>
          <div class="q-options">
            ${q.options
              .map(
                (opt) =>
                  `<button type="button" class="q-opt-btn" data-pid="${escapeText(q.phenotype_id)}" data-status="${escapeText(opt.status)}" data-pname="${escapeText(q.phenotype_name)}">${escapeText(opt.label)} <small>(${escapeText(opt.impact_hint)})</small></button>`
              )
              .join("")}
          </div>
        </div>
      `
      )
      .join("");

    qEl.querySelectorAll(".q-opt-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.getAttribute("data-pid");
        const status = btn.getAttribute("data-status");
        const pname = btn.getAttribute("data-pname");
        followupAnswers = followupAnswers.filter((item) => item.phenotype_id !== pid);
        followupAnswers.push({ phenotype_id: pid, status, note: pname });
        renderFollowupMemory();
        runConsultation("stream", true);
      });
    });
  }

  function renderStage4(s4) {
    const evEl = el("evidenceCards");
    const cards = s4.evidence_cards || [];
    if (!cards.length) {
      evEl.innerHTML = "<span class='empty-hint'>未检索到相关临床指南</span>";
      return;
    }
    evEl.innerHTML = cards
      .map(
        (ev) => `
        <div class="ev-card">
          <label class="brief-select"><input type="checkbox" class="brief-guideline-select" data-guideline-id="${escapeText(ev.guideline_id)}" checked /> 纳入患者摘要</label>
          <div class="ev-top">
            <span class="ev-title">${escapeText(ev.title)}</span>
            <span class="ev-level">${escapeText(ev.evidence_level)} · ${escapeText(ev.grade)}</span>
          </div>
          <div class="ev-source">${escapeText(ev.guideline_id)} | ${escapeText(ev.source)} (${ev.year}) · 相关度 ${ev.total_score.toFixed(2)}</div>
          <div class="ev-body">
            <div><strong>要点：</strong>${escapeText(ev.key_points)}</div>
            <div><strong>鉴别：</strong>${escapeText(ev.differential_pearls)}</div>
          </div>
        </div>
      `
      )
      .join("");
  }

  function renderStage5(s5) {
    const badge = el("qcScoreBadge");
    badge.textContent = `质控评分: ${s5.quality_score}/100 (${s5.passed ? "通过" : "拦截"})`;
    badge.className = `qc-badge ${s5.passed ? "pass" : "fail"}`;

    const issuesEl = el("qcIssues");
    if (!s5.issues.length) {
      issuesEl.innerHTML = `<div class="qc-issue" style="background:#edf7ed;color:#166534;">未检测到侧别矛盾、过敏交叉反应或疾病禁忌用药冲突。</div>`;
    } else {
      issuesEl.innerHTML = s5.issues
        .map(
          (i) => `
          <div class="qc-issue ${i.severity}">
            <div><strong>[${escapeText(i.rule_id)} · ${i.severity.toUpperCase()}] ${escapeText(i.title)}</strong></div>
            <div>${escapeText(i.detail)}</div>
            <div><em>建议：${escapeText(i.recommendation)}</em></div>
          </div>
        `
        )
        .join("");
    }

    el("reflectionNotes").innerHTML = (s5.reflection_notes || [])
      .map((n) => `<div>• ${escapeText(n)}</div>`)
      .join("");

    const emr = s5.structured_emr;
    el("structuredEmr").innerHTML = `
      <div class="emr-row"><strong>主诉：</strong>${escapeText(emr.chief_complaint)}</div>
      <div class="emr-row"><strong>基本与过敏史：</strong>${escapeText(emr.past_and_allergy_history)}</div>
      <div class="emr-row"><strong>初步诊断：</strong>${escapeText(emr.preliminary_diagnosis.join("；") || "--")}</div>
      <div class="emr-row"><strong>鉴别诊断：</strong>${escapeText(emr.differential_diagnosis.join("；") || "--")}</div>
      <div class="emr-row"><strong>推荐检查：</strong>${escapeText(emr.recommended_workup.join("、") || "--")}</div>
    `;
  }

  function applyDemoCase(caseObj) {
    if (!caseObj) return;
    followupAnswers = [];
    entropyHistory.length = 0;
    renderFollowupMemory();
    el("clinicalText").value = caseObj.clinical_text || "";
    const prof = caseObj.patient_profile || {};
    el("patientAge").value = prof.age != null ? String(prof.age) : "";
    el("patientSex").value = prof.sex || "unknown";
    el("patientAllergies").value = (prof.allergies || []).join(", ");
    el("patientHistory").value = (prof.past_history || []).join(", ");
    el("proposedPlan").value = (caseObj.proposed_plan || []).join("\n");
    el("medicationList").value = (prof.current_medications || []).join(", ");
    el("medicationList").dispatchEvent(new Event("input"));
    el("patientPregnant").checked = Boolean(prof.pregnant);
  }

  function renderHypotheses(items = []) {
    el("comorbidityHypotheses").textContent = items.map(({ disease_names, explanation }) =>
      `共病联合假说 · ${disease_names.join(" + ")}。 ${explanation}`).join("；");
  }

  function renderBrief(brief) {
    const card = el("llmBriefCard");
    card.hidden = !brief;
    card.textContent = brief ? `LLM 循证综述 · ${brief}` : "";
  }

  function initSymptomDiary() {
    const form = el("symptomDiaryForm");
    const startDate = el("diaryStartDate");
    const endDate = el("diaryEndDate");
    const patientSelect = el("diaryPatientSelect");
    const symptomFilter = el("diarySymptomFilter");
    const now = new Date();
    const localDate = (date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString();
    el("diaryViewLabResultsBtn").addEventListener("click", () => {
      const patientId = patientSelect.value;
      const labPatientSelect = el("labTrendPatient");
      const labStatus = el("labTrendStatus");
      if (!patientId) {
        labStatus.textContent = "请先选择患者。";
        el("labResultTrendPanel").scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      const matchingPatient = Array.from(labPatientSelect.options)
        .find((option) => option.value === patientId);
      if (!matchingPatient) {
        const firstOptionText = labPatientSelect.options[0]?.textContent;
        labStatus.textContent = firstOptionText === "无法加载患者"
          ? "检验患者列表读取失败，请稍后重试。"
          : labPatientSelect.options.length
            ? "当前患者暂无可查看的检验记录。"
            : "检验患者列表仍在加载，请稍后重试。";
      } else {
        labPatientSelect.value = patientId;
        labPatientSelect.dispatchEvent(new Event("change", { bubbles: true }));
      }
      el("labResultTrendPanel").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    el("diaryViewVisitRecordsBtn").addEventListener("click", () => {
      const patientId = patientSelect.value;
      const timelinePatientSelect = el("visitTimelinePatient");
      const recordsStatus = el("personalVisitRecordsStatus");
      if (!patientId) {
        recordsStatus.textContent = "请先选择患者。";
      } else {
        const matchingPatient = Array.from(timelinePatientSelect.options)
          .find((option) => option.value === patientId);
        if (matchingPatient) {
          timelinePatientSelect.value = patientId;
          timelinePatientSelect.dispatchEvent(new Event("change", { bubbles: true }));
          recordsStatus.textContent = "";
        } else {
          recordsStatus.textContent = timelinePatientSelect.options[0]?.textContent === "正在加载患者…"
            ? "就诊记录患者列表仍在加载，请稍后重试。"
            : "当前患者暂无可用的就诊记录。";
        }
      }
      el("visitTimelinePanel").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    endDate.value = localDate(now).slice(0, 10);
    const monthAgo = new Date(now);
    monthAgo.setDate(monthAgo.getDate() - 29);
    startDate.value = localDate(monthAgo).slice(0, 10);
    el("diaryOccurredAt").value = localDate(now).slice(0, 16);

    let entries = [];
    let trends = [];
    let symptoms = [];
    let summaryUrl = "";

    const request = async (url, options) => {
      const response = await fetch(url, options);
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
      return body;
    };
    const currentRange = () => ({
      patient_id: patientSelect.value,
      start_date: startDate.value,
      end_date: endDate.value
    });
    const symptomImpactLabel = (severity) => {
      if (severity === 0) return "无影响";
      if (severity <= 3) return "轻微";
      if (severity <= 6) return "中等";
      if (severity <= 9) return "明显";
      return "最严重";
    };
    const resetEntryForm = () => {
      form.reset();
      el("diaryEditingId").value = "";
      el("diaryOccurredAt").value = localDate(new Date()).slice(0, 16);
      el("saveDiaryEntryBtn").textContent = "记录症状";
      el("cancelDiaryEditBtn").hidden = true;
    };

    const renderChart = () => {
      const selected = el("diaryTrendSymptom").value;
      const trend = trends.find((item) => item.symptom === selected);
      const points = trend ? trend.points : [];
      const chart = el("diaryTrendChart");
      if (!points.length) {
        chart.textContent = selected ? "此症状在所选日期范围内没有带严重程度的记录。" : "所选日期范围内没有症状记录。";
        return;
      }
      const width = 640;
      const left = 42;
      const right = 18;
      const top = 22;
      const bottom = 35;
      const plotHeight = 180;
      const times = points.map((point) => new Date(point.occurred_at).getTime());
      const earliest = Math.min(...times);
      const latest = Math.max(...times);
      const xFor = (time) => left + (latest === earliest ? 0.5 : (time - earliest) / (latest - earliest)) * (width - left - right);
      const yFor = (severity) => top + ((10 - severity) / 10) * plotHeight;
      const coordinates = points.map((point, index) => ({
        point,
        x: xFor(times[index]),
        y: yFor(point.severity)
      }));
      const line = coordinates.map(({ x, y }) => `${x},${y}`).join(" ");
      chart.innerHTML = `<svg class="diary-chart-svg" viewBox="0 0 ${width} 250" role="img" aria-label="${escapeText(selected)} 的用户自述主观影响程度趋势，0 到 10 分">
        <text x="4" y="28" class="diary-axis-label">10</text><text x="12" y="112" class="diary-axis-label">5</text><text x="18" y="204" class="diary-axis-label">0</text>
        <line x1="${left}" y1="${top}" x2="${width - right}" y2="${top}" class="diary-gridline" />
        <line x1="${left}" y1="${top + plotHeight / 2}" x2="${width - right}" y2="${top + plotHeight / 2}" class="diary-gridline" />
        <line x1="${left}" y1="${top + plotHeight}" x2="${width - right}" y2="${top + plotHeight}" class="diary-gridline" />
        <polyline points="${line}" class="diary-trend-line" />
        ${coordinates.map(({ point, x, y }) => {
          const date = new Date(point.occurred_at).toLocaleDateString("zh-CN");
          return `<a href="#symptom-entry-${escapeText(point.entry_id)}" data-entry-id="${escapeText(point.entry_id)}" aria-label="${escapeText(date)}，用户自述影响程度 ${point.severity}/10；跳转到原始记录"><circle cx="${x}" cy="${y}" r="6" class="diary-trend-point" /><title>${escapeText(date)} · 用户自述 ${point.severity}/10</title><text x="${x}" y="${Math.max(15, y - 10)}" text-anchor="middle" class="diary-point-label">${point.severity}/10</text></a>`;
        }).join("")}
        <text x="${left}" y="238" class="diary-axis-label">${escapeText(new Date(points[0].occurred_at).toLocaleDateString("zh-CN"))}</text>
        <text x="${width - right}" y="238" text-anchor="end" class="diary-axis-label">${escapeText(new Date(points[points.length - 1].occurred_at).toLocaleDateString("zh-CN"))}</text>
      </svg>`;
    };

    const renderEntries = () => {
      const list = el("diaryEntries");
      if (!entries.length) {
        list.textContent = "所选日期范围内没有记录。";
      } else {
        list.innerHTML = entries.map((entry) => `
          <article class="diary-entry" id="symptom-entry-${escapeText(entry.id)}" data-entry-id="${escapeText(entry.id)}">
            <div class="diary-entry-heading"><strong>${escapeText(entry.symptom)}</strong><time datetime="${escapeText(entry.occurred_at)}">${escapeText(new Date(entry.occurred_at).toLocaleString("zh-CN"))}</time></div>
            <div class="diary-entry-values">${entry.severity == null ? "主观影响程度未记录" : `用户自述：${entry.severity}/10（${symptomImpactLabel(entry.severity)}）`}${entry.duration_minutes == null ? "" : ` · 持续 ${entry.duration_minutes} 分钟`}</div>
            ${entry.notes ? `<p>${escapeText(entry.notes)}</p>` : ""}
            <div class="diary-entry-actions"><button type="button" class="btn-link" data-diary-action="edit" data-entry-id="${escapeText(entry.id)}">编辑</button><button type="button" class="btn-link diary-delete" data-diary-action="delete" data-entry-id="${escapeText(entry.id)}">删除</button></div>
          </article>`).join("");
      }

      const noteEntries = entries.filter((entry) => entry.notes && entry.notes.trim());
      el("diaryNoteSelections").innerHTML = noteEntries.length ? noteEntries.map((entry) => `
        <label class="diary-note-choice"><input type="checkbox" data-summary-entry-id="${escapeText(entry.id)}" checked /><span>${escapeText(entry.symptom)} · ${escapeText(new Date(entry.occurred_at).toLocaleDateString("zh-CN"))}：${escapeText(entry.notes)}</span></label>`).join("") : "<span class=\"meta-text\">此日期范围内没有带备注的记录。</span>";
    };

    const loadDiary = async () => {
      if (!patientSelect.value) {
        el("diaryEntries").textContent = "请选择记录所属患者。";
        return;
      }
      const { start_date, end_date } = currentRange();
      if (start_date && end_date && start_date > end_date) throw new Error("开始日期必须早于或等于结束日期。");
      const query = new URLSearchParams();
      if (start_date) query.set("start_date", start_date);
      if (end_date) query.set("end_date", end_date);
      query.set("patient_id", patientSelect.value);
      if (symptomFilter.value) query.set("symptom", symptomFilter.value);
      const data = await request(`/api/symptom-diary/entries?${query}`);
      entries = data.entries;
      trends = data.trends;
      symptoms = data.symptoms || [];
      const selectedFilter = symptomFilter.value;
      symptomFilter.innerHTML = `<option value="">全部症状</option>${symptoms.map((symptom) => `<option value="${escapeText(symptom)}">${escapeText(symptom)}</option>`).join("")}`;
      if (symptoms.includes(selectedFilter)) symptomFilter.value = selectedFilter;
      const selectedBefore = el("diaryTrendSymptom").value;
      const symptomSelect = el("diaryTrendSymptom");
      symptomSelect.innerHTML = trends.length
        ? trends.map((trend) => `<option value="${escapeText(trend.symptom)}">${escapeText(trend.symptom)}</option>`).join("")
        : "<option value=\"\">暂无症状</option>";
      if (trends.some((trend) => trend.symptom === selectedBefore)) symptomSelect.value = selectedBefore;
      renderChart();
      renderEntries();
    };

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const status = el("diaryEntryStatus");
      const editingId = el("diaryEditingId").value;
      const durationRaw = el("diaryDuration").value;
      const severityRaw = el("diarySeverity").value;
      const payload = {
        symptom: el("diarySymptom").value.trim(),
        patient_id: patientSelect.value,
        occurred_at: el("diaryOccurredAt").value,
        severity: severityRaw === "" ? null : Number(severityRaw),
        duration_minutes: durationRaw === "" ? null : Number(durationRaw),
        notes: el("diaryNotes").value
      };
      status.textContent = "正在保存…";
      try {
        if (!payload.patient_id) throw new Error("请先选择记录所属患者。");
        const patientQuery = `?patient_id=${encodeURIComponent(payload.patient_id)}`;
        const data = await request(editingId ? `/api/symptom-diary/entries/${encodeURIComponent(editingId)}${patientQuery}` : "/api/symptom-diary/entries", {
          method: editingId ? "PATCH" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        resetEntryForm();
        status.textContent = editingId ? "记录已更新。" : "记录已保存。";
        await loadDiary();
      } catch (error) {
        status.textContent = `保存失败：${error.message}`;
      }
    });

    el("cancelDiaryEditBtn").addEventListener("click", resetEntryForm);
    el("loadDiaryBtn").addEventListener("click", () => {
      loadDiary().catch((error) => { el("diaryEntryStatus").textContent = error.message; });
    });
    symptomFilter.addEventListener("change", () => {
      loadDiary().catch((error) => { el("diaryEntryStatus").textContent = error.message; });
    });
    patientSelect.addEventListener("change", () => {
      resetEntryForm();
      symptomFilter.value = "";
      loadDiary().catch((error) => { el("diaryEntryStatus").textContent = error.message; });
    });
    el("diaryTrendSymptom").addEventListener("change", renderChart);
    el("diaryEntries").addEventListener("click", async (event) => {
      const button = event.target.closest("[data-diary-action]");
      if (!button) return;
      const entry = entries.find((item) => item.id === button.dataset.entryId);
      if (!entry) return;
      if (button.dataset.diaryAction === "edit") {
        el("diaryEditingId").value = entry.id;
        el("diarySymptom").value = entry.symptom;
        el("diaryOccurredAt").value = localDate(new Date(entry.occurred_at)).slice(0, 16);
        el("diarySeverity").value = entry.severity == null ? "" : String(entry.severity);
        el("diaryDuration").value = entry.duration_minutes == null ? "" : String(entry.duration_minutes);
        el("diaryNotes").value = entry.notes;
        el("saveDiaryEntryBtn").textContent = "保存更改";
        el("cancelDiaryEditBtn").hidden = false;
        el("diarySymptom").focus();
        return;
      }
      if (!window.confirm(`删除 ${entry.symptom} 的这条日记记录？`)) return;
      try {
        await request(`/api/symptom-diary/entries/${encodeURIComponent(entry.id)}?patient_id=${encodeURIComponent(patientSelect.value)}`, { method: "DELETE" });
        el("diaryEntryStatus").textContent = "记录已删除。";
        await loadDiary();
      } catch (error) {
        el("diaryEntryStatus").textContent = `删除失败：${error.message}`;
      }
    });

    el("exportDiarySummaryBtn").addEventListener("click", async () => {
      const status = el("diarySummaryStatus");
      const { patient_id, start_date, end_date } = currentRange();
      const selected_entry_ids = [...el("diaryNoteSelections").querySelectorAll("input:checked")]
        .map((input) => input.dataset.summaryEntryId);
      status.textContent = "正在生成摘要…";
      try {
        const data = await request("/api/symptom-diary/summary", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ patient_id, start_date, end_date, selected_entry_ids })
        });
        el("diarySummaryPreview").textContent = data.markdown;
        el("diarySummaryPreview").hidden = false;
        if (summaryUrl) URL.revokeObjectURL(summaryUrl);
        summaryUrl = URL.createObjectURL(new Blob([data.markdown], { type: "text/markdown;charset=utf-8" }));
        const link = document.createElement("a");
        link.href = summaryUrl;
        link.download = `症状日记就诊摘要-${start_date}-至-${end_date}.md`;
        link.click();
        status.textContent = "患者自述摘要已下载。";
      } catch (error) {
        status.textContent = `摘要导出失败：${error.message}`;
      }
    });

    const exportQuery = (format) => {
      const { patient_id, start_date, end_date } = currentRange();
      if (!patient_id || !start_date || !end_date) throw new Error("请选择患者和完整的开始、结束日期。");
      const query = new URLSearchParams({ patient_id, start_date, end_date, format });
      if (symptomFilter.value) query.set("symptom", symptomFilter.value);
      return `/api/symptom-diary/export?${query}`;
    };
    el("printDiaryBtn").addEventListener("click", () => {
      try {
        window.open(exportQuery("html"), "_blank");
      } catch (error) {
        el("diaryEntryStatus").textContent = error.message;
      }
    });
    el("printDiaryVisitBtn").addEventListener("click", () => {
      try {
        window.open(exportQuery("visit"), "_blank");
      } catch (error) {
        el("diaryEntryStatus").textContent = error.message;
      }
    });
    el("exportDiaryCsvBtn").addEventListener("click", () => {
      try {
        const link = document.createElement("a");
        link.href = exportQuery("csv");
        link.download = `症状日记-${startDate.value}-至-${endDate.value}.csv`;
        link.click();
      } catch (error) {
        el("diaryEntryStatus").textContent = error.message;
      }
    });
    request("/api/symptom-diary/patients")
      .then((data) => {
        const patients = data.patients || [];
        patientSelect.innerHTML = patients.length
          ? patients.map((patient) => `<option value="${escapeText(patient.patient_id)}">${escapeText(patient.name)}</option>`).join("")
          : "<option value=\"\">暂无可选患者</option>";
        if (patients.length) loadDiary();
      })
      .catch((error) => {
        patientSelect.innerHTML = "<option value=\"\">无法加载患者</option>";
        el("diaryEntryStatus").textContent = `无法加载症状日记患者列表：${error.message}`;
      });
  }

  function initTreatmentTimeline() {
    const form = el("timelineForm");
    const status = el("timelineStatus");
    const results = el("treatmentTimeline");
    const downloads = form.querySelectorAll("a[download]");
    const clear = () => {
      status.textContent = "";
      results.replaceChildren();
      latestTimeline = null;
      el("patientBriefStatus").textContent = "";
      el("patientBriefPreview").replaceChildren();
      el("openPatientBriefBtn").disabled = true;
      el("downloadPatientBriefText").hidden = true;
      for (const link of downloads) {
        if (link.href) URL.revokeObjectURL(link.href);
        link.removeAttribute("href");
        link.hidden = true;
      }
    };
    form.addEventListener("input", clear);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      clear();
      const text = el("timelineText").value;
      if (!text.trim()) {
        status.textContent = "请输入临床记录或论文摘录。";
        return;
      }
      el("timelineFields").disabled = true;
      status.textContent = "正在提取…";
      try {
        const response = await fetch("/api/treatment-timeline", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text, source: el("timelineSource").value })
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const timeline = await response.json();
        latestTimeline = {
          text,
          source: el("timelineSource").value.trim() || "Pasted text",
          events: timeline.events
        };
        status.textContent = timeline.events.length
          ? `提取到 ${timeline.events.length} 条事件。对同一份记录运行五阶段推理后，可选择相关指南证据。`
          : "未识别到治疗事件。";
        if (!timeline.events.length) return;
        results.innerHTML = timeline.events.map((row, index) => `
          <article class="ev-card">
            <label class="brief-select"><input type="checkbox" class="brief-event-select" data-event-index="${index}" checked /> 纳入患者摘要</label>
            <strong class="ev-title">${row.date === "Unknown" ? "日期未知" : escapeText(row.date)}</strong>
            ${row.treatment ? `<p>治疗：${escapeText(row.treatment)}</p>` : ""}
            ${row.outcome ? `<p>结局：${escapeText(row.outcome)}</p>` : ""}
            <blockquote>${escapeText(row.source_quote)}</blockquote>
            <small class="ev-source">${escapeText(row.source_reference)}</small>
          </article>`).join("");
        for (const link of downloads) {
          const format = link.dataset.export;
          link.href = URL.createObjectURL(new Blob([timeline[format]], { type: `text/${format};charset=utf-8` }));
          link.hidden = false;
        }
      } catch (error) {
        status.textContent = `时间线提取失败（${error.message}）。`;
      } finally {
        el("timelineFields").disabled = false;
      }
    });

    el("loadSampleTimelineBtn").addEventListener("click", async () => {
      status.textContent = "正在载入捆绑示例记录…";
      try {
        const response = await fetch("/api/treatment-timeline/sample");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const sample = await response.json();
        el("timelineText").value = sample.text;
        el("timelineSource").value = sample.source;
        el("clinicalText").value = sample.text;
        form.requestSubmit();
      } catch (error) {
        status.textContent = `示例记录载入失败（${error.message}）。`;
      }
    });

    el("buildPatientBriefBtn").addEventListener("click", async () => {
      const briefStatus = el("patientBriefStatus");
      const preview = el("patientBriefPreview");
      if (!latestTimeline || !latestTimeline.events.length) {
        briefStatus.textContent = "请先提取治疗时间线。";
        return;
      }
      const eventIndexes = [...document.querySelectorAll(".brief-event-select:checked")]
        .map((checkbox) => Number(checkbox.dataset.eventIndex));
      const guidelineIds = [...document.querySelectorAll(".brief-guideline-select:checked")]
        .map((checkbox) => checkbox.dataset.guidelineId);
      const questions = el("briefQuestions").value.split(/\n+/).map((line) => line.trim()).filter(Boolean);
      const sections = {
        current_status: el("briefCurrentStatus").value.trim(),
        medication_context: el("briefMedicationContext").value.trim(),
        guideline_evidence: el("briefGuidelineEvidence").value.trim()
      };
      briefStatus.textContent = "正在生成摘要…";
      preview.replaceChildren();
      try {
        const response = await fetch("/api/patient-brief", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            timeline_text: latestTimeline.text,
            timeline_source: latestTimeline.source,
            event_indexes: eventIndexes,
            guideline_ids: guidelineIds,
            questions,
            current_medications: splitCsv(el("medicationList").value),
            sections
          })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        if (patientBriefHtmlUrl) URL.revokeObjectURL(patientBriefHtmlUrl);
        patientBriefHtmlUrl = URL.createObjectURL(new Blob([result.html], { type: "text/html;charset=utf-8" }));
        const textLink = el("downloadPatientBriefText");
        if (textLink.href) URL.revokeObjectURL(textLink.href);
        textLink.href = URL.createObjectURL(new Blob([result.text], { type: "text/plain;charset=utf-8" }));
        textLink.hidden = false;
        el("openPatientBriefBtn").disabled = false;
        const output = document.createElement("pre");
        output.className = "brief-text-preview";
        output.textContent = result.text;
        preview.replaceChildren(output);
        briefStatus.textContent = `已生成摘要，包含 ${eventIndexes.length} 条时间线事件和 ${guidelineIds.length} 条指南证据。`;
      } catch (error) {
        briefStatus.textContent = `摘要生成失败（${error.message}）。`;
      }
    });

    el("openPatientBriefBtn").addEventListener("click", () => {
      if (patientBriefHtmlUrl) window.open(patientBriefHtmlUrl, "_blank", "noopener");
    });
  }

  function medicationValue(value) {
    return value === null || value === undefined || String(value).trim() === "" ? "未记录" : String(value);
  }

  function medicationSourceHref(value) {
    if (!value) return "";
    try {
      const parsed = new URL(String(value), window.location.href);
      return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : "";
    } catch {
      return "";
    }
  }

  function medicationTimelineQuery(format = "") {
    const params = new URLSearchParams();
    const patientId = el("medicationPatientSelect").value;
    const startDate = el("medicationStartDate").value;
    const endDate = el("medicationEndDate").value;
    const medicationName = el("medicationNameFilter").value.trim();
    if (patientId) params.set("patient_id", patientId);
    if (startDate) params.set("start_date", startDate);
    if (endDate) params.set("end_date", endDate);
    if (medicationName) params.set("medication_name", medicationName);
    if (format) params.set("format", format);
    return params;
  }

  function renderMedicationRecords(records) {
    const list = el("medicationTimelineList");
    if (!records.length) {
      list.innerHTML = "<p class='empty-hint'>所选患者和日期范围内没有已记录的用药。</p>";
      return;
    }
    list.innerHTML = records.map((record) => {
      const recordId = escapeText(record.id || record.record_id || "");
      const sourceUrl = medicationSourceHref(record.source_url || record.source_link || "");
      const sourceLabel = medicationValue(record.source_reference);
      const sourceLink = sourceUrl
        ? `<span>${escapeText(sourceLabel)} · <a href="${escapeText(sourceUrl)}" target="_blank" rel="noopener noreferrer">查看原文</a></span>`
        : `<span class="meta-text">${escapeText(sourceLabel)}</span>`;
      const start = medicationValue(record.start_date);
      const stop = medicationValue(record.stop_date);
      return `<article class="medication-record-card" data-record-id="${recordId}">
        <div class="medication-record-header">
          <h3>${escapeText(medicationValue(record.medication_name))}</h3>
          <span class="medication-record-date">记录时间：${escapeText(medicationValue(record.date || record.record_date || record.start_date))}</span>
        </div>
        <dl class="medication-record-facts">
          <div><dt>剂量</dt><dd>${escapeText(medicationValue(record.dose))}</dd></div>
          <div><dt>频次 / 用法</dt><dd>${escapeText(medicationValue(record.frequency))}</dd></div>
          <div><dt>开始日期</dt><dd>${escapeText(start)}</dd></div>
          <div><dt>停止日期</dt><dd>${escapeText(stop)}</dd></div>
        </dl>
        <blockquote class="medication-source-quote">${escapeText(medicationValue(record.source_quote))}</blockquote>
        <div class="medication-source-row">来源：${sourceLink}</div>
        <label class="medication-note-field">人工核对备注
          <textarea class="medication-note-input" rows="2" maxlength="2000" placeholder="补充核对信息；不会改写原始记录">${escapeText(record.verification_note || record.note || "")}</textarea>
        </label>
        <div class="medication-note-actions">
          <button type="button" class="btn-secondary medication-save-note" data-record-id="${recordId}">保存备注</button>
          <span class="meta-text medication-note-status" role="status"></span>
        </div>
      </article>`;
    }).join("");
    list.querySelectorAll(".medication-save-note").forEach((button) => {
      button.addEventListener("click", async () => {
        const card = button.closest(".medication-record-card");
        const note = card.querySelector(".medication-note-input").value.trim();
        const noteStatus = card.querySelector(".medication-note-status");
        const patientId = el("medicationPatientSelect").value;
        if (!patientId || !button.dataset.recordId) {
          noteStatus.textContent = "缺少患者或记录标识。";
          return;
        }
        button.disabled = true;
        noteStatus.textContent = "正在保存…";
        try {
          const response = await fetch("/api/medication-timeline/notes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ patient_id: patientId, record_id: button.dataset.recordId, note })
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
          const saved = result.record || {};
          const local = medicationTimelineState.records.find((row) => String(row.id || row.record_id) === button.dataset.recordId);
          if (local) {
            const savedNote = saved.verification_note ?? saved.note;
            if (savedNote !== undefined) {
              local.verification_note = savedNote;
              local.note = savedNote;
            }
          }
          noteStatus.textContent = "备注已保存；原始记录保持不变。";
        } catch (error) {
          noteStatus.textContent = `备注保存失败：${error.message}`;
        } finally {
          button.disabled = false;
        }
      });
    });
  }

  function updateMedicationExportLinks() {
    const params = medicationTimelineQuery();
    const markdown = el("exportMedicationMarkdownBtn");
    const csv = el("exportMedicationCsvBtn");
    if (!params.get("patient_id")) {
      markdown.hidden = true;
      csv.hidden = true;
      return;
    }
    const query = params.toString();
    markdown.href = `/api/medication-timeline/export?${query}&format=markdown`;
    csv.href = `/api/medication-timeline/export?${query}&format=csv`;
    markdown.hidden = false;
    csv.hidden = false;
  }

  async function loadMedicationTimeline() {
    const status = el("medicationTimelineStatus");
    const patientId = el("medicationPatientSelect").value;
    if (!patientId) {
      status.textContent = "请先选择患者。";
      el("medicationTimelineList").replaceChildren();
      updateMedicationExportLinks();
      return;
    }
    const params = medicationTimelineQuery();
    status.textContent = "正在读取病历中的用药记录…";
    el("loadMedicationTimelineBtn").disabled = true;
    try {
      const response = await fetch(`/api/medication-timeline?${params.toString()}`);
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
      medicationTimelineState = {
        patientId,
        records: Array.isArray(result.records) ? result.records : [],
        filters: Object.fromEntries(params.entries())
      };
      renderMedicationRecords(medicationTimelineState.records);
      const patientName = result.patient?.name || result.patient?.display_name || patientId;
      status.textContent = `已载入 ${patientName} 的 ${medicationTimelineState.records.length} 条用药记录。空白日期表示病历未记录。`;
      updateMedicationExportLinks();
    } catch (error) {
      medicationTimelineState = { patientId, records: [], filters: {} };
      el("medicationTimelineList").innerHTML = "<p class='empty-hint'>暂时无法读取用药时间线。</p>";
      status.textContent = `读取失败：${error.message}`;
      updateMedicationExportLinks();
    } finally {
      el("loadMedicationTimelineBtn").disabled = false;
    }
  }

  function initPersonalMedicationList(openMedicationScheduleForEntry) {
    const patientSelect = el("personalMedicationPatient");
    const form = el("personalMedicationForm");
    const status = el("personalMedicationStatus");
    const list = el("personalMedicationEntries");
    let entries = [];
    let loadVersion = 0;

    const request = async (url, options) => {
      const response = await fetch(url, options);
      const contentType = response.headers.get("content-type") || "";
      const body = contentType.includes("application/json")
        ? await response.json().catch(() => ({}))
        : await response.text();
      if (!response.ok) {
        throw new Error(typeof body === "object" ? (body.detail || `HTTP ${response.status}`) : `HTTP ${response.status}`);
      }
      return body;
    };

    const resetForm = () => {
      form.reset();
      el("personalMedicationEditingId").value = "";
      el("personalMedicationFormTitle").textContent = "新增用药记录";
      el("savePersonalMedicationBtn").textContent = "保存记录";
      el("cancelPersonalMedicationEditBtn").hidden = true;
    };

    const renderEntries = () => {
      const filter = el("personalMedicationStatusFilter").value;
      if (!entries.length) {
        const message = "暂无用药记录，可在上方新增。";
        list.innerHTML = `<p class='empty-hint'>${message}</p>`;
        return;
      }
      const activeEntries = entries.filter((entry) => Boolean(entry.active));
      const historyEntries = entries.filter((entry) => !entry.active);
      const groups = filter === "all"
        ? [
          { title: "当前用药", entries: activeEntries, emptyText: "暂无当前用药记录。" },
          { title: "历史用药", entries: historyEntries, emptyText: "暂无历史用药记录。" }
        ]
        : filter === "active"
          ? [{ title: "当前用药", entries: activeEntries, emptyText: "暂无当前用药记录。" }]
          : [{ title: "历史用药", entries: historyEntries, emptyText: "暂无历史用药记录。" }];
      const renderCard = (entry) => {
        const id = escapeText(entry.id || "");
        const active = Boolean(entry.active);
        const updatedAt = String(entry.updated_at || "").replace("T", " ");
        return `<article class="medication-record-card personal-medication-card" data-entry-id="${id}">
          <div class="medication-record-header">
            <h3>${escapeText(entry.medication_name || "")}</h3>
            <span class="medication-record-date">${active ? "当前用药" : "历史用药"} · 更新时间：${escapeText(updatedAt || "未记录")}</span>
          </div>
          <dl class="medication-record-facts">
            <div><dt>用法 / 剂量</dt><dd>${escapeText(entry.dose || "")}</dd></div>
            <div><dt>使用时间 / 频次</dt><dd>${escapeText(entry.frequency || "")}</dd></div>
            <div><dt>开始日期</dt><dd>${escapeText(entry.start_date || "未记录")}</dd></div>
            <div><dt>停用日期</dt><dd>${escapeText(entry.end_date || (active ? "仍在使用" : "未记录"))}</dd></div>
            <div><dt>备注</dt><dd>${escapeText(entry.notes || "—")}</dd></div>
          </dl>
          <div class="action-bar">
            ${active ? `<button type="button" class="btn-secondary personal-medication-create-checklist-plan" data-entry-id="${id}">加入每日时间表</button>` : ""}
            <button type="button" class="btn-secondary personal-medication-edit" data-entry-id="${id}">编辑</button>
            ${active ? `<button type="button" class="btn-secondary personal-medication-deactivate" data-entry-id="${id}">停用</button>` : ""}
            <button type="button" class="btn-secondary personal-medication-delete" data-entry-id="${id}">永久删除</button>
          </div>
        </article>`;
      };
      list.innerHTML = groups.map((group) => `
        <section class="personal-medication-group" aria-label="${group.title}">
          <h3>${group.title}<span>${group.entries.length} 条</span></h3>
          <div class="personal-medication-group-list">
            ${group.entries.length ? group.entries.map(renderCard).join("") : `<p class="empty-hint">${group.emptyText}</p>`}
          </div>
        </section>
      `).join("");

      list.querySelectorAll(".personal-medication-create-checklist-plan").forEach((button) => {
        button.addEventListener("click", () => {
          const entry = entries.find((item) => String(item.id) === button.dataset.entryId);
          if (entry && entry.active) void openMedicationScheduleForEntry(patientSelect.value, entry);
        });
      });

      list.querySelectorAll(".personal-medication-edit").forEach((button) => {
        button.addEventListener("click", () => {
          const entry = entries.find((item) => String(item.id) === button.dataset.entryId);
          if (!entry) return;
          el("personalMedicationEditingId").value = entry.id;
          el("personalMedicationName").value = entry.medication_name || "";
          el("personalMedicationDose").value = entry.dose || "";
          el("personalMedicationFrequency").value = entry.frequency || "";
          el("personalMedicationStartDate").value = entry.start_date || "";
          el("personalMedicationEndDate").value = entry.end_date || "";
          el("personalMedicationEntryStatus").value = entry.active ? "active" : "history";
          el("personalMedicationNotes").value = entry.notes || "";
          el("personalMedicationFormTitle").textContent = "编辑用药记录";
          el("savePersonalMedicationBtn").textContent = "保存修改";
          el("cancelPersonalMedicationEditBtn").hidden = false;
          form.scrollIntoView({ behavior: "smooth", block: "center" });
        });
      });

      list.querySelectorAll(".personal-medication-deactivate").forEach((button) => {
        button.addEventListener("click", async () => {
          const patientId = patientSelect.value;
          if (!patientId) return;
          button.disabled = true;
          status.textContent = "正在停用用药记录…";
          const query = new URLSearchParams({ patient_id: patientId });
          try {
            await request(`/api/medication-list/entries/${encodeURIComponent(button.dataset.entryId)}/deactivate?${query}`, { method: "POST" });
            await loadEntries();
            status.textContent = "记录已停用。";
          } catch (error) {
            status.textContent = `停用失败：${error.message}`;
            button.disabled = false;
          }
        });
      });

      list.querySelectorAll(".personal-medication-delete").forEach((button) => {
        button.addEventListener("click", async () => {
          const patientId = patientSelect.value;
          if (!patientId || !window.confirm("永久删除这条用药记录？删除后无法恢复。")) return;
          button.disabled = true;
          status.textContent = "正在删除用药记录…";
          const query = new URLSearchParams({ patient_id: patientId });
          try {
            await request(`/api/medication-list/entries/${encodeURIComponent(button.dataset.entryId)}?${query}`, { method: "DELETE" });
            if (el("personalMedicationEditingId").value === button.dataset.entryId) resetForm();
            await loadEntries();
            status.textContent = "记录已删除。";
          } catch (error) {
            status.textContent = `删除失败：${error.message}`;
            button.disabled = false;
          }
        });
      });
    };

    const loadEntries = async () => {
      const patientId = patientSelect.value;
      const version = ++loadVersion;
      if (!patientId) {
        entries = [];
        renderEntries();
        status.textContent = "请先选择患者。";
        return;
      }
      status.textContent = "正在读取用药记录…";
      const query = new URLSearchParams({ patient_id: patientId });
      try {
        const result = await request(`/api/medication-list?${query}`);
        if (version !== loadVersion || patientSelect.value !== patientId) return;
        entries = Array.isArray(result.entries) ? result.entries : [];
        renderEntries();
        const activeCount = entries.filter((entry) => entry.active).length;
        status.textContent = `已载入 ${entries.length} 条记录，其中当前用药 ${activeCount} 条、历史用药 ${entries.length - activeCount} 条。`;
      } catch (error) {
        if (version !== loadVersion || patientSelect.value !== patientId) return;
        entries = [];
        renderEntries();
        status.textContent = `读取失败：${error.message}`;
      }
    };

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const patientId = patientSelect.value;
      if (!patientId) {
        status.textContent = "请先选择患者。";
        return;
      }
      const entryId = el("personalMedicationEditingId").value;
      const payload = {
        patient_id: patientId,
        medication_name: el("personalMedicationName").value.trim(),
        dose: el("personalMedicationDose").value.trim(),
        frequency: el("personalMedicationFrequency").value.trim(),
        start_date: el("personalMedicationStartDate").value,
        end_date: el("personalMedicationEndDate").value,
        active: el("personalMedicationEntryStatus").value === "active",
        notes: el("personalMedicationNotes").value.trim()
      };
      const button = el("savePersonalMedicationBtn");
      button.disabled = true;
      status.textContent = entryId ? "正在保存修改…" : "正在保存记录…";
      try {
        if (entryId) {
          const query = new URLSearchParams({ patient_id: patientId });
          delete payload.patient_id;
          await request(`/api/medication-list/entries/${encodeURIComponent(entryId)}?${query}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
          });
        } else {
          await request("/api/medication-list", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
          });
        }
        resetForm();
        await loadEntries();
        status.textContent = entryId ? "用药记录已更新。" : "用药记录已保存。";
      } catch (error) {
        status.textContent = `保存失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });

    el("cancelPersonalMedicationEditBtn").addEventListener("click", resetForm);
    el("loadPersonalMedicationBtn").addEventListener("click", () => { void loadEntries(); });
    el("personalMedicationStatusFilter").addEventListener("change", renderEntries);
    patientSelect.addEventListener("change", () => {
      resetForm();
      entries = [];
      renderEntries();
      void loadEntries();
    });
    el("printPersonalMedicationBtn").addEventListener("click", async () => {
      const patientId = patientSelect.value;
      if (!patientId) {
        status.textContent = "请先选择患者。";
        return;
      }
      const preview = window.open("about:blank", "_blank");
      if (!preview) {
        status.textContent = "浏览器阻止了新窗口，请允许此页面打开打印摘要。";
        return;
      }
      status.textContent = "正在生成打印摘要…";
      try {
        const query = new URLSearchParams({ patient_id: patientId });
        const html = await request(`/api/medication-list/print?${query}`);
        preview.document.open();
        preview.document.write(html);
        preview.document.close();
        status.textContent = "打印摘要已打开，可在摘要页面使用浏览器打印功能。";
      } catch (error) {
        preview.close();
        status.textContent = `打印摘要生成失败：${error.message}`;
      }
    });

    fetch("/api/medication-timeline/patients")
      .then(async (response) => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        return Array.isArray(result) ? result : (result.patients || []);
      })
      .then((patients) => {
        patientSelect.innerHTML = patients.length
          ? patients.map((patient) => {
            const id = patient.patient_id || patient.id;
            const label = patient.name || patient.display_name || patient.title || id;
            return `<option value="${escapeText(id)}">${escapeText(label)}</option>`;
          }).join("")
          : "<option value=''>暂无患者</option>";
        if (patients.length) void loadEntries();
        else status.textContent = "暂无可选患者。";
      })
      .catch((error) => {
        patientSelect.innerHTML = "<option value=''>无法加载患者</option>";
        status.textContent = `患者列表读取失败：${error.message}`;
      });
  }

  function initMedicationChecklist() {
    const patientSelect = el("checklistPatientSelect");
    const planForm = el("checklistPlanForm");
    const statusEl = el("checklistStatus");
    const today = new Date();
    const localDate = (date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    const localDateTime = (date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    el("checklistDate").value = localDate(today);
    el("checklistStartDate").value = localDate(today);
    el("checklistEndDate").value = localDate(today);

    const request = async (url, options) => {
      const response = await fetch(url, options);
      const contentType = response.headers.get("content-type") || "";
      const body = contentType.includes("application/json") ? await response.json().catch(() => ({})) : await response.text();
      if (!response.ok) throw new Error(typeof body === "object" ? (body.detail || `HTTP ${response.status}`) : `HTTP ${response.status}`);
      return body;
    };
    const jsonOptions = (method, payload) => ({
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const selectedPatient = () => patientSelect.value;
    const labelForSource = (source) => source.label || source.title || source.source_label || source.name || source.record_id || source.id;
    let plans = [];
    let dayItems = [];
    let sources = [];

    const daypartForTime = (time) => {
      const match = /^(\d{2}):(\d{2})$/.exec(time);
      if (!match || Number(match[1]) > 23 || Number(match[2]) > 59) return "";
      const hour = Number(match[1]);
      if (hour < 5) return "凌晨";
      if (hour < 11) return "早晨";
      if (hour < 14) return "中午";
      if (hour < 18) return "下午";
      return "晚上";
    };

    const resetPlanForm = () => {
      planForm.reset();
      el("checklistEditingPlanId").value = "";
      el("checklistMedicationEntryId").value = "";
      el("checklistMedicationEntryInfo").hidden = true;
      el("checklistMedicationEntryInfo").textContent = "";
      el("checklistStartDate").value = localDate(new Date());
      el("checklistEndDate").value = localDate(new Date());
      el("checklistPlanFormTitle").textContent = "新增服药计划";
      el("saveChecklistPlanBtn").textContent = "保存计划";
      el("cancelChecklistPlanEditBtn").hidden = true;
    };

    const loadSources = async () => {
      const patientId = selectedPatient();
      if (!patientId) return;
      const query = new URLSearchParams({ patient_id: patientId });
      const result = await request(`/api/medication-checklist/sources?${query}`);
      sources = Array.isArray(result) ? result : (result.sources || result.items || []);
      const select = el("checklistSourceSelect");
      const selected = select.value;
      select.innerHTML = `<option value="">不关联来源</option>${sources.map((source) => {
        const id = source.source_id || source.record_id || source.id;
        return `<option value="${escapeText(id)}">${escapeText(labelForSource(source) || "医嘱来源")}</option>`;
      }).join("")}`;
      if (sources.some((source) => String(source.source_id || source.record_id || source.id) === selected)) select.value = selected;
    };

    const renderPlans = () => {
      const container = el("checklistPlanList");
      if (!plans.length) {
        container.innerHTML = "<p class='empty-hint'>暂无服药计划。请按已有医嘱手动填写；本页不会推荐药物或调整剂量。</p>";
        return;
      }
      container.innerHTML = `<h3>已保存计划</h3>${plans.map((plan) => {
        const scheduledTimes = Array.isArray(plan.daily_times)
          ? plan.daily_times
          : String(plan.daily_times || "").split(/[,，、;；\s]+/);
        const times = scheduledTimes.map((value) => String(value).trim()).filter(Boolean)
          .map((time) => {
            const daypart = daypartForTime(time);
            return `${daypart ? `${daypart} ` : ""}${time}`;
          }).join("、");
        const medicationDetails = [
          plan.source_frequency && `原记录频次：${plan.source_frequency}`,
          plan.medication_notes && `用药备注：${plan.medication_notes}`
        ].filter(Boolean).join("；");
        const source = sources.find((item) => String(item.source_id || item.record_id || item.id) === String(plan.source_id));
        const sourceLabel = plan.source_label || (source && labelForSource(source));
        const sourceHref = plan.source_record_id || plan.source_id;
        const sourceHtml = sourceLabel
          ? `<span>来源：${plan.medication_entry_id ? escapeText(sourceLabel) : (sourceHref ? `<a href="/api/medication-timeline/sources/${encodeURIComponent(sourceHref)}" target="_blank" rel="noopener noreferrer">${escapeText(sourceLabel)} · 查看原文</a>` : escapeText(sourceLabel))}</span>`
          : "<span>来源：未关联</span>";
        return `<article class="checklist-plan-card">
          <div><strong>${escapeText(plan.medication_name)}</strong> · ${escapeText(plan.dose_text)}</div>
          <p>每天 ${escapeText(times || "未填写")} · ${escapeText(plan.start_date)} 至 ${escapeText(plan.end_date)}</p>
          ${medicationDetails ? `<p>${escapeText(medicationDetails)}</p>` : ""}
          <p>${plan.is_active === false ? `已停用（计划生效至 ${escapeText(plan.active_through || "未记录")}）` : "计划启用中"}</p>
          <p>${sourceHtml}</p>
          <button type="button" class="btn-link" data-checklist-edit-plan="${escapeText(plan.plan_id || plan.id)}">编辑计划</button>
          ${plan.is_active === false
            ? `<button type="button" class="btn-link" data-checklist-reactivate-plan="${escapeText(plan.plan_id || plan.id)}">恢复计划</button>`
            : `<button type="button" class="btn-link" data-checklist-deactivate-plan="${escapeText(plan.plan_id || plan.id)}">停用计划</button>`}
        </article>`;
      }).join("")}`;
    };

    const renderDay = () => {
      const container = el("checklistDayList");
      if (!dayItems.length) {
        container.innerHTML = "<p class='empty-hint'>所选日期没有适用的服药计划。未记录仅表示没有记录，不代表漏服。</p>";
        return;
      }
      const statusNames = { taken: "已服", skipped: "跳过", unrecorded: "未记录" };
      container.innerHTML = dayItems.map((item) => {
        const planId = item.plan_id || item.plan?.plan_id || item.plan?.id;
        const scheduledDate = item.scheduled_date || item.date || el("checklistDate").value;
        const scheduledTime = item.scheduled_time || item.time || "";
        const key = `${planId}|${scheduledDate}|${scheduledTime}`;
        const currentStatus = statusNames[item.status] ? item.status : "unrecorded";
        const takenAt = item.taken_at ? localDateTime(new Date(item.taken_at)) : (currentStatus === "taken" ? localDateTime(new Date()) : "");
        const name = item.medication_name || item.plan?.medication_name || "药名未记录";
        const doseText = item.dose_text || item.plan?.dose_text || "剂量文字未记录";
        const medicationDetails = [
          item.source_frequency && `原记录频次：${item.source_frequency}`,
          item.medication_notes && `用药备注：${item.medication_notes}`
        ].filter(Boolean).join("；");
        const personalEntryId = item.medication_entry_id || item.plan?.medication_entry_id;
        const sourceId = item.source_record_id || item.source_id || item.plan?.source_id;
        const sourceLabel = item.source_label || item.plan?.source_label;
        const sourceHtml = sourceLabel
          ? (personalEntryId
            ? escapeText(sourceLabel)
            : `<a href="/api/medication-timeline/sources/${encodeURIComponent(sourceId || "")}" target="_blank" rel="noopener noreferrer">${escapeText(sourceLabel)} · 查看来源</a>`)
          : "未关联来源";
        return `<article class="checklist-dose-card" data-checklist-key="${escapeText(key)}">
          <div class="checklist-dose-heading"><strong>${escapeText(name)}</strong><span>${escapeText(scheduledTime)} · ${statusNames[currentStatus]}</span></div>
          <p>剂量原文：${escapeText(doseText)}</p>
          ${medicationDetails ? `<p>${escapeText(medicationDetails)}</p>` : ""}
          <p>医嘱来源：${sourceHtml}</p>
          <div class="checklist-record-fields">
            <label>状态<select data-checklist-field="status">
              <option value="unrecorded" ${currentStatus === "unrecorded" ? "selected" : ""}>未记录</option>
              <option value="taken" ${currentStatus === "taken" ? "selected" : ""}>已服</option>
              <option value="skipped" ${currentStatus === "skipped" ? "selected" : ""}>跳过</option>
            </select></label>
            <label>实际服用时间（仅已服时填写）<input data-checklist-field="taken-at" type="datetime-local" value="${escapeText(takenAt)}"></label>
            <label>备注（可选）<input data-checklist-field="notes" maxlength="2000" value="${escapeText(item.notes || "")}" placeholder="记录实际情况"></label>
            <button type="button" class="btn-secondary" data-checklist-save="${escapeText(key)}">保存 / 更正</button>
          </div>
        </article>`;
      }).join("");
    };

    const loadChecklist = async () => {
      const patientId = selectedPatient();
      if (!patientId) return;
      statusEl.textContent = "正在读取服药计划与当天记录…";
      try {
        const query = new URLSearchParams({ patient_id: patientId });
        const [planResult, dayResult] = await Promise.all([
          request(`/api/medication-checklist/plans?${query}`),
          request(`/api/medication-checklist?${query}&on_date=${encodeURIComponent(el("checklistDate").value)}`)
        ]);
        plans = Array.isArray(planResult) ? planResult : (planResult.plans || planResult.items || []);
        dayItems = Array.isArray(dayResult) ? dayResult : (dayResult.items || dayResult.entries || dayResult.records || []);
        renderPlans();
        renderDay();
        statusEl.textContent = `${el("checklistDate").value} 的服药清单已更新。`;
      } catch (error) {
        statusEl.textContent = `读取失败：${error.message}`;
      }
    };

    const editPlan = (planId) => {
      const plan = plans.find((item) => String(item.plan_id || item.id) === String(planId));
      if (!plan) return;
      el("checklistEditingPlanId").value = plan.plan_id || plan.id;
      el("checklistMedicationEntryId").value = plan.medication_entry_id || "";
      el("checklistMedicationEntryInfo").hidden = true;
      el("checklistMedicationEntryInfo").textContent = "";
      el("checklistMedicationName").value = plan.medication_name || "";
      el("checklistDoseText").value = plan.dose_text || "";
      el("checklistDailyTimes").value = Array.isArray(plan.daily_times) ? plan.daily_times.join(", ") : (plan.daily_times || "");
      el("checklistStartDate").value = plan.start_date || "";
      el("checklistEndDate").value = plan.end_date || "";
      el("checklistSourceSelect").value = plan.source_id || "";
      el("checklistPlanFormTitle").textContent = "修改服药计划";
      el("saveChecklistPlanBtn").textContent = "保存修改";
      el("cancelChecklistPlanEditBtn").hidden = false;
      el("checklistPlanForm").scrollIntoView({ behavior: "smooth", block: "nearest" });
    };

    const openPlanForPatient = async (patientId) => {
      if (!patientId) {
        statusEl.textContent = "请先选择患者。";
        return;
      }
      const matchingPatient = [...patientSelect.options].find((option) => option.value === patientId);
      if (!matchingPatient) {
        statusEl.textContent = "患者清单仍在加载，请稍后再试。";
        return;
      }
      patientSelect.value = patientId;
      resetPlanForm();
      el("medicationChecklistPanel").open = true;
      statusEl.textContent = "正在打开当前患者的服药计划…";
      try {
        await loadSources();
        await loadChecklist();
        planForm.scrollIntoView({ behavior: "smooth", block: "center" });
      } catch (error) {
        statusEl.textContent = `读取患者服药资料失败：${error.message}`;
      }
    };

    const openPlanForMedicationEntry = async (patientId, entry) => {
      if (!entry || !entry.active) return;
      await openPlanForPatient(patientId);
      const existingPlan = plans.find((plan) => String(plan.medication_entry_id || "") === String(entry.id));
      if (existingPlan) {
        editPlan(existingPlan.plan_id || existingPlan.id);
        statusEl.textContent = "这条个人用药记录已有服药计划，已打开计划供您继续编辑。";
        return;
      }

      const startDate = new Date();
      const endDate = new Date();
      endDate.setDate(endDate.getDate() + 6);
      el("checklistEditingPlanId").value = "";
      el("checklistMedicationEntryId").value = entry.id;
      el("checklistMedicationName").value = entry.medication_name || "";
      el("checklistDoseText").value = entry.dose || "";
      el("checklistDailyTimes").value = "";
      el("checklistStartDate").value = localDate(startDate);
      el("checklistEndDate").value = localDate(endDate);
      el("checklistSourceSelect").value = "";
      el("checklistPlanFormTitle").textContent = "从个人用药记录建立计划";
      el("saveChecklistPlanBtn").textContent = "保存服药计划";
      el("checklistMedicationEntryInfo").textContent = `原记录频次：${entry.frequency || "未记录"}；用药备注：${entry.notes || "未记录"}。请以医嘱为准，手动填写每天的时间。`;
      el("checklistMedicationEntryInfo").hidden = false;
      el("checklistDailyTimes").focus();
      statusEl.textContent = "已带入药名和剂量。请按医嘱填写每天的固定时间并核对日期后保存。";
    };

    planForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const rawTimes = el("checklistDailyTimes").value.split(/[,，、;；\s]+/).map((value) => value.trim()).filter(Boolean);
      const times = [...new Set(rawTimes)];
      if (!times.length || times.some((value) => !/^([01]\d|2[0-3]):[0-5]\d$/.test(value))) {
        statusEl.textContent = "请用 24 小时制填写每天固定时间，例如 08:00, 20:00。";
        return;
      }
      const sourceEntryId = el("checklistMedicationEntryId").value;
      const editingId = el("checklistEditingPlanId").value;
      const payload = {
        patient_id: selectedPatient(),
        daily_times: times,
        start_date: el("checklistStartDate").value,
        end_date: el("checklistEndDate").value
      };
      if (sourceEntryId && !editingId) {
        payload.medication_entry_id = sourceEntryId;
      } else {
        payload.medication_name = el("checklistMedicationName").value.trim();
        payload.dose_text = el("checklistDoseText").value.trim();
        if (!sourceEntryId) payload.source_id = el("checklistSourceSelect").value || "";
      }
      const button = el("saveChecklistPlanBtn");
      button.disabled = true;
      statusEl.textContent = "正在保存服药计划…";
      try {
        const url = editingId
          ? `/api/medication-checklist/plans/${encodeURIComponent(editingId)}?patient_id=${encodeURIComponent(selectedPatient())}`
          : sourceEntryId
            ? "/api/medication-checklist/plans/from-medication-entry"
            : "/api/medication-checklist/plans";
        await request(url, jsonOptions(editingId ? "PATCH" : "POST", payload));
        resetPlanForm();
        await loadChecklist();
        statusEl.textContent = "服药计划已保存。请继续以医嘱为准。";
      } catch (error) {
        statusEl.textContent = `保存失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });

    el("cancelChecklistPlanEditBtn").addEventListener("click", resetPlanForm);
    el("diaryCreateChecklistPlanBtn").addEventListener("click", () => {
      const patientId = el("diaryPatientSelect").value;
      if (!patientId) {
        statusEl.textContent = "请先在个人记录中选择患者。";
        return;
      }
      void openPlanForPatient(patientId);
    });
    el("personalMedicationCreateChecklistPlanBtn").addEventListener("click", () => {
      void openPlanForPatient(el("personalMedicationPatient").value);
    });
    el("timelineCreateChecklistPlanBtn").addEventListener("click", () => {
      void openPlanForPatient(el("medicationPatientSelect").value);
    });
    el("checklistPlanList").addEventListener("click", (event) => {
      const button = event.target.closest("[data-checklist-edit-plan]");
      if (button) editPlan(button.getAttribute("data-checklist-edit-plan"));
    });
    el("checklistPlanList").addEventListener("click", async (event) => {
      const deactivateButton = event.target.closest("[data-checklist-deactivate-plan]");
      const reactivateButton = event.target.closest("[data-checklist-reactivate-plan]");
      const button = deactivateButton || reactivateButton;
      if (!button) return;
      const planId = button.getAttribute("data-checklist-deactivate-plan")
        || button.getAttribute("data-checklist-reactivate-plan");
      const query = new URLSearchParams({ patient_id: selectedPatient() });
      const activeThrough = el("checklistDate").value || localDate(new Date());
      if (deactivateButton && !window.confirm(`停用后，计划会保留至 ${activeThrough}，之后不再生成清单。确认停用吗？`)) return;
      const path = deactivateButton
        ? `/api/medication-checklist/plans/${encodeURIComponent(planId)}/deactivate?${query}&active_through=${encodeURIComponent(activeThrough)}`
        : `/api/medication-checklist/plans/${encodeURIComponent(planId)}/reactivate?${query}`;
      button.disabled = true;
      statusEl.textContent = deactivateButton ? "正在停用服药计划…" : "正在恢复服药计划…";
      try {
        await request(path, { method: "POST" });
        await loadChecklist();
        statusEl.textContent = deactivateButton
          ? `计划已停用，所选日期之后不再生成清单。`
          : "计划已恢复，并按原定周期生成清单。";
      } catch (error) {
        statusEl.textContent = `计划状态更新失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    el("checklistDayList").addEventListener("click", async (event) => {
      const button = event.target.closest("[data-checklist-save]");
      if (!button) return;
      const item = dayItems.find((entry) => {
        const planId = entry.plan_id || entry.plan?.plan_id || entry.plan?.id;
        const date = entry.scheduled_date || entry.date || el("checklistDate").value;
        const time = entry.scheduled_time || entry.time || "";
        return `${planId}|${date}|${time}` === button.getAttribute("data-checklist-save");
      });
      if (!item) return;
      const card = button.closest(".checklist-dose-card");
      const status = card.querySelector('[data-checklist-field="status"]').value;
      const takenAtValue = card.querySelector('[data-checklist-field="taken-at"]').value;
      const notes = card.querySelector('[data-checklist-field="notes"]').value.trim();
      const planId = item.plan_id || item.plan?.plan_id || item.plan?.id;
      button.disabled = true;
      try {
        await request("/api/medication-checklist/records", jsonOptions("POST", {
          patient_id: selectedPatient(),
          plan_id: planId,
          scheduled_date: item.scheduled_date || item.date || el("checklistDate").value,
          scheduled_time: item.scheduled_time || item.time || "",
          status,
          taken_at: status === "taken" && takenAtValue ? new Date(takenAtValue).toISOString() : null,
          notes
        }));
        statusEl.textContent = "记录已保存；如需更正，可再次选择状态并保存。";
        await loadChecklist();
      } catch (error) {
        statusEl.textContent = `记录保存失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    el("loadChecklistBtn").addEventListener("click", () => { void loadChecklist(); });
    el("checklistDate").addEventListener("change", () => { void loadChecklist(); });
    patientSelect.addEventListener("change", async () => {
      resetPlanForm();
      try {
        await loadSources();
        await loadChecklist();
      } catch (error) {
        statusEl.textContent = `读取患者来源失败：${error.message}`;
      }
    });
    el("printChecklistBtn").addEventListener("click", async () => {
      if (!selectedPatient()) return;
      const preview = window.open("about:blank", "_blank");
      if (!preview) {
        statusEl.textContent = "浏览器阻止了新窗口，请允许此页面打开打印预览。";
        return;
      }
      const endDate = el("checklistDate").value || localDate(new Date());
      const query = new URLSearchParams({ patient_id: selectedPatient(), end_date: endDate });
      statusEl.textContent = "正在生成最近七天的打印预览…";
      try {
        const html = await request(`/api/medication-checklist/print?${query}`);
        preview.document.open();
        preview.document.write(typeof html === "string" ? html : (html.html || ""));
        preview.document.close();
        statusEl.textContent = "打印预览已打开。报告只整理记录事实；“未记录”不表示漏服。";
      } catch (error) {
        preview.close();
        statusEl.textContent = `打印预览生成失败：${error.message}`;
      }
    });
    el("printChecklistDayBtn").addEventListener("click", async () => {
      if (!selectedPatient()) return;
      const preview = window.open("about:blank", "_blank");
      if (!preview) {
        statusEl.textContent = "浏览器阻止了新窗口，请允许此页面打开打印预览。";
        return;
      }
      const onDate = el("checklistDate").value || localDate(new Date());
      const query = new URLSearchParams({ patient_id: selectedPatient(), on_date: onDate });
      statusEl.textContent = "正在生成当天打印预览…";
      try {
        const html = await request(`/api/medication-checklist/print-day?${query}`);
        preview.document.open();
        preview.document.write(typeof html === "string" ? html : (html.html || ""));
        preview.document.close();
        statusEl.textContent = "当天打印预览已打开。清单仅整理记录事实，不提供诊断或用药建议。";
      } catch (error) {
        preview.close();
        statusEl.textContent = `当天打印预览生成失败：${error.message}`;
      }
    });

    fetch("/api/medication-timeline/patients").then(async (response) => {
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
      return Array.isArray(result) ? result : (result.patients || []);
    }).then(async (patients) => {
      patientSelect.innerHTML = patients.length ? patients.map((patient) => {
        const id = patient.patient_id || patient.id;
        return `<option value="${escapeText(id)}">${escapeText(patient.name || patient.display_name || patient.title || id)}</option>`;
      }).join("") : "<option value=''>暂无虚构患者</option>";
      if (!patients.length) {
        statusEl.textContent = "暂无可选患者。";
        return;
      }
      await loadSources();
      await loadChecklist();
    }).catch((error) => {
      patientSelect.innerHTML = "<option value=''>无法加载患者</option>";
      statusEl.textContent = `患者列表读取失败：${error.message}`;
    });
    return openPlanForMedicationEntry;
  }

  function initMedicationTimeline() {
    const patientSelect = el("medicationPatientSelect");
    const status = el("medicationTimelineStatus");
    el("loadMedicationTimelineBtn").addEventListener("click", () => { void loadMedicationTimeline(); });
    ["medicationStartDate", "medicationEndDate", "medicationNameFilter"].forEach((id) => {
      el(id).addEventListener("change", updateMedicationExportLinks);
      el(id).addEventListener("input", updateMedicationExportLinks);
    });
    patientSelect.addEventListener("change", () => { updateMedicationExportLinks(); });
    fetch("/api/medication-timeline/patients")
      .then(async (response) => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        return result;
      })
      .then((result) => {
        const patients = Array.isArray(result) ? result : (result.patients || []);
        patientSelect.innerHTML = patients.length
          ? patients.map((patient) => {
            const id = patient.patient_id || patient.id;
            const label = patient.name || patient.display_name || patient.title || id;
            return `<option value="${escapeText(id)}">${escapeText(label)}</option>`;
          }).join("")
          : "<option value=''>暂无患者</option>";
        if (patients.length) void loadMedicationTimeline();
        else status.textContent = "暂无可选患者。";
      })
      .catch((error) => {
        patientSelect.innerHTML = "<option value=''>无法加载患者</option>";
        status.textContent = `患者列表读取失败：${error.message}`;
      });
  }

  function initPersonalVisitRecords() {
    const patientSelect = el("visitTimelinePatient");
    const kindFilter = el("personalVisitKindFilter");
    const recordsContainer = el("personalVisitRecords");
    const recordsStatus = el("personalVisitRecordsStatus");
    const form = el("personalVisitRecordForm");
    const formStatus = el("personalVisitRecordStatus");
    const dialog = el("personalVisitDetailDialog");
    const detailContent = el("personalVisitDetailContent");
    const kindLabels = { visit: "就诊", exam: "检查", treatment: "治疗" };
    const medicationSelect = el("personalVisitMedicationEntries");
    const questionListSelect = el("personalVisitQuestionLists");
    const visitPackDialog = el("visitPackDialog");
    const visitPackStatus = el("visitPackStatus");
    const visitPackStartDate = el("visitPackStartDate");
    const visitPackEndDate = el("visitPackEndDate");
    const visitPackChoiceContainers = {
      visits: el("visitPackRecords"),
      medications: el("visitPackMedications"),
      questions: el("visitPackQuestions")
    };
    let medicationEntries = [];
    let questionLists = [];
    let relationLoadVersion = 0;
    let visitPackLoadVersion = 0;

    const request = async (url, options = {}) => {
      const response = await fetch(url, options);
      if (response.status === 204) return {};
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
      return result;
    };

    const resetForm = () => {
      form.reset();
      el("personalVisitEditingId").value = "";
      el("personalVisitDate").value = new Date(Date.now() - new Date().getTimezoneOffset() * 60000)
        .toISOString().slice(0, 10);
      el("personalVisitKind").value = "visit";
      el("personalVisitFormTitle").textContent = "新增个人记录";
      el("savePersonalVisitRecordBtn").textContent = "保存记录";
      el("cancelPersonalVisitEditBtn").hidden = true;
      formStatus.textContent = "";
    };

    const renderRelationOptions = () => {
      medicationSelect.innerHTML = medicationEntries.length
        ? medicationEntries.map((entry) => {
          const id = String(entry.id || entry.entry_id || "");
          const name = entry.medication_name || entry.name || "个人用药";
          const date = entry.start_date ? ` · ${entry.start_date}` : "";
          return `<option value="${escapeText(id)}">${escapeText(`${name}${date}`)}</option>`;
        }).join("")
        : "<option value='' disabled>暂无个人用药记录</option>";
      questionListSelect.innerHTML = questionLists.length
        ? questionLists.map((list) => {
          const id = String(list.id || list.list_id || "");
          const label = [list.visit_date, list.topic || "就诊提问单"].filter(Boolean).join(" · ");
          return `<option value="${escapeText(id)}">${escapeText(label)}</option>`;
        }).join("")
        : "<option value='' disabled>暂无就诊提问单</option>";
    };

    const loadRelatedRecords = async () => {
      const patientId = patientSelect.value;
      const loadVersion = ++relationLoadVersion;
      if (!patientId) {
        medicationEntries = [];
        questionLists = [];
        renderRelationOptions();
        return;
      }
      const query = new URLSearchParams({ patient_id: patientId });
      try {
        const [medicationResult, questionResult] = await Promise.all([
          request(`/api/medication-list?${query}`),
          request(`/api/visit-question-lists?${query}`)
        ]);
        if (loadVersion !== relationLoadVersion || patientId !== patientSelect.value) return;
        medicationEntries = Array.isArray(medicationResult.entries) ? medicationResult.entries : [];
        questionLists = Array.isArray(questionResult.lists) ? questionResult.lists : [];
        renderRelationOptions();
      } catch (error) {
        if (loadVersion !== relationLoadVersion) return;
        medicationEntries = [];
        questionLists = [];
        renderRelationOptions();
        formStatus.textContent = `无法读取可关联的个人清单：${error.message}`;
      }
    };

    const setSelectedValues = (select, values) => {
      const selected = new Set(Array.isArray(values) ? values.map(String) : []);
      Array.from(select.options).forEach((option) => { option.selected = selected.has(option.value); });
    };

    const selectedValues = (select) => Array.from(select.selectedOptions)
      .map((option) => option.value)
      .filter(Boolean);

    const localDate = (date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000)
      .toISOString().slice(0, 10);

    const clearVisitPackChoices = () => {
      Object.values(visitPackChoiceContainers).forEach((container) => { container.innerHTML = ""; });
      el("generateVisitPackBtn").disabled = true;
    };

    const renderVisitPackChoices = (container, rows, labelFor, emptyText) => {
      if (!rows.length) {
        container.innerHTML = `<p class="visit-timeline-empty">${escapeText(emptyText)}</p>`;
        return;
      }
      container.innerHTML = rows.map((row) => {
        const id = String(row.id || row.entry_id || "");
        return `<label class="visit-pack-choice"><input type="checkbox" value="${escapeText(id)}" checked><span>${escapeText(labelFor(row))}</span></label>`;
      }).join("");
    };

    const loadVisitPackChoices = async () => {
      const patientId = patientSelect.value;
      const startDate = visitPackStartDate.value;
      const endDate = visitPackEndDate.value;
      const loadVersion = ++visitPackLoadVersion;
      clearVisitPackChoices();
      if (!patientId) {
        visitPackStatus.textContent = "请先选择患者。";
        return;
      }
      if (!startDate || !endDate) {
        visitPackStatus.textContent = "请选择完整的开始和结束日期。";
        return;
      }
      if (startDate > endDate) {
        visitPackStatus.textContent = "开始日期不能晚于结束日期。";
        return;
      }

      visitPackStatus.textContent = "正在读取个人记录、当前用药和待问问题…";
      const visitQuery = new URLSearchParams({
        patient_id: patientId,
        start_date: startDate,
        end_date: endDate
      });
      const patientQuery = new URLSearchParams({ patient_id: patientId });
      const medicationQuery = new URLSearchParams({ patient_id: patientId, active_only: "true" });
      try {
        const [visitResult, medicationResult, questionResult] = await Promise.all([
          request(`/api/visit-timeline/entries?${visitQuery}`),
          request(`/api/medication-list?${medicationQuery}`),
          request(`/api/visit-question-lists?${patientQuery}`)
        ]);
        if (loadVersion !== visitPackLoadVersion || patientId !== patientSelect.value) return;
        const visits = Array.isArray(visitResult) ? visitResult : (visitResult.entries || visitResult.records || []);
        const medications = Array.isArray(medicationResult.entries) ? medicationResult.entries : [];
        const questions = (Array.isArray(questionResult.lists) ? questionResult.lists : [])
          .flatMap((list) => (Array.isArray(list.questions) ? list.questions : [])
            .filter((question) => question.communicated !== true)
            .map((question) => ({
              ...question,
              visit_date: list.visit_date || "",
              topic: question.topic || list.topic || "就诊提问单"
            })));
        renderVisitPackChoices(visitPackChoiceContainers.visits, visits, (entry) =>
          `${entry.date || "日期未记录"} · ${kindLabels[entry.kind] || "记录"} · ${entry.title || "个人记录"}${entry.summary ? ` · ${entry.summary}` : ""}`,
        "所选日期范围内没有个人记录。");
        renderVisitPackChoices(visitPackChoiceContainers.medications, medications, (entry) =>
          `${entry.medication_name || entry.name || "个人用药"}${entry.dose ? ` · ${entry.dose}` : ""}${entry.frequency ? ` · ${entry.frequency}` : ""}`,
        "没有当前用药记录。");
        renderVisitPackChoices(visitPackChoiceContainers.questions, questions, (question) =>
          `${question.visit_date ? `${question.visit_date} · ` : ""}${question.topic ? `${question.topic} · ` : ""}${question.text || "待问问题"}`,
        "没有待问问题。");
        updateVisitPackGenerateButton();
        const total = visits.length + medications.length + questions.length;
        visitPackStatus.textContent = `已载入 ${visits.length} 条近期记录、${medications.length} 条当前用药和 ${questions.length} 个待问问题。`;
        if (!total) el("generateVisitPackBtn").disabled = true;
      } catch (error) {
        if (loadVersion !== visitPackLoadVersion) return;
        clearVisitPackChoices();
        visitPackStatus.textContent = `无法读取资料：${error.message}`;
      }
    };

    const updateVisitPackGenerateButton = () => {
      const hasSelection = Object.values(visitPackChoiceContainers).some((container) =>
        container.querySelector("input[type='checkbox']:checked"));
      el("generateVisitPackBtn").disabled = !patientSelect.value || !hasSelection
        || !visitPackStartDate.value || !visitPackEndDate.value
        || visitPackStartDate.value > visitPackEndDate.value;
    };

    const openVisitPackPreview = async () => {
      if (!patientSelect.value) {
        visitPackStatus.textContent = "请先选择患者。";
        return;
      }
      if (!visitPackStartDate.value || !visitPackEndDate.value || visitPackStartDate.value > visitPackEndDate.value) {
        visitPackStatus.textContent = "请确认日期范围有效。";
        return;
      }
      const previewWindow = window.open("", "_blank");
      if (!previewWindow) {
        visitPackStatus.textContent = "浏览器未打开预览窗口，请允许此页面打开新窗口后重试。";
        return;
      }
      previewWindow.document.open();
      previewWindow.document.write("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>正在生成就诊资料</title><body>正在生成就诊资料…</body></html>");
      previewWindow.document.close();
      visitPackStatus.textContent = "正在生成打印预览…";
      const checkedIds = (container) => Array.from(container.querySelectorAll("input[type='checkbox']:checked"))
        .map((input) => input.value);
      try {
        const response = await fetch("/api/visit-pack/print-preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            patient_id: patientSelect.value,
            start_date: visitPackStartDate.value,
            end_date: visitPackEndDate.value,
            visit_ids: checkedIds(visitPackChoiceContainers.visits),
            medication_ids: checkedIds(visitPackChoiceContainers.medications),
            question_ids: checkedIds(visitPackChoiceContainers.questions)
          })
        });
        const html = await response.text();
        if (!response.ok) {
          let detail = `HTTP ${response.status}`;
          try { detail = JSON.parse(html).detail || detail; } catch (_) { /* 响应可能是 HTML 错误页 */ }
          throw new Error(detail);
        }
        const documentHtml = html.replace("<head>", `<head><base href="${escapeText(window.location.origin)}/">`);
        previewWindow.document.open();
        previewWindow.document.write(documentHtml);
        previewWindow.document.close();
        previewWindow.focus();
        previewWindow.opener = null;
        visitPackStatus.textContent = "打印预览已打开。可取消条目前的勾选，或打印资料。";
      } catch (error) {
        previewWindow.close();
        visitPackStatus.textContent = `生成预览失败：${error.message}`;
      }
    };

    const relatedNames = (ids, records, idFor, nameFor) => {
      const namesById = new Map(records.map((record) => [String(idFor(record)), nameFor(record)]));
      return (Array.isArray(ids) ? ids : []).map((id) => namesById.get(String(id))).filter(Boolean);
    };

    const renderRecords = (records) => {
      const ordered = [...records].sort((left, right) =>
        String(right.date || "").localeCompare(String(left.date || ""))
        || String(left.title || "").localeCompare(String(right.title || ""), "zh-CN"));
      if (!ordered.length) {
        recordsContainer.innerHTML = "<p class='visit-timeline-empty'>当前患者还没有符合条件的个人记录。</p>";
        return;
      }

      const groups = new Map();
      ordered.forEach((record) => {
        const date = record.date || "日期未记录";
        if (!groups.has(date)) groups.set(date, []);
        groups.get(date).push(record);
      });
      recordsContainer.innerHTML = Array.from(groups, ([date, dayRecords]) => `
        <section class="personal-visit-day">
          <h4>${escapeText(date)}</h4>
          <div class="personal-visit-day-records">
            ${dayRecords.map((record) => {
              const id = String(record.id || record.entry_id || "");
              const kind = String(record.kind || "");
              const linkedMedicationNames = relatedNames(
                record.medication_entry_ids, medicationEntries,
                (entry) => entry.id || entry.entry_id,
                (entry) => entry.medication_name || entry.name || "个人用药"
              );
              const linkedQuestionNames = relatedNames(
                record.visit_question_list_ids, questionLists,
                (list) => list.id || list.list_id,
                (list) => [list.visit_date, list.topic || "就诊提问单"].filter(Boolean).join(" · ")
              );
              return `<article class="personal-visit-card">
                <div class="personal-visit-card-main">
                  <div class="personal-visit-card-heading"><strong>${escapeText(record.title || "个人记录")}</strong><span>${escapeText(kindLabels[kind] || kind || "其他")}</span></div>
                  ${record.institution ? `<p class="personal-visit-institution">${escapeText(record.institution)}</p>` : ""}
                  ${record.department ? `<p class="personal-visit-institution">${escapeText(record.department)}</p>` : ""}
                  ${record.summary ? `<p class="personal-visit-summary">${escapeText(record.summary)}</p>` : ""}
                  ${linkedMedicationNames.length ? `<p class="personal-visit-summary">关联用药：${escapeText(linkedMedicationNames.join("、"))}</p>` : ""}
                  ${linkedQuestionNames.length ? `<p class="personal-visit-summary">关联提问单：${escapeText(linkedQuestionNames.join("、"))}</p>` : ""}
                </div>
                <div class="personal-visit-card-actions">
                  <button type="button" class="btn-link personal-visit-detail" data-record-id="${escapeText(id)}">查看详情</button>
                  <button type="button" class="btn-link personal-visit-edit" data-record-id="${escapeText(id)}">编辑</button>
                  <button type="button" class="btn-link personal-visit-delete" data-record-id="${escapeText(id)}">删除</button>
                </div>
              </article>`;
            }).join("")}
          </div>
        </section>`).join("");

      recordsContainer.querySelectorAll(".personal-visit-detail").forEach((button) => {
        button.addEventListener("click", async () => {
          const patientId = patientSelect.value;
          const query = new URLSearchParams({ patient_id: patientId });
          recordsStatus.textContent = "正在读取记录详情…";
          try {
            const result = await request(`/api/visit-timeline/entries/${encodeURIComponent(button.dataset.recordId)}?${query}`);
            if (patientSelect.value !== patientId) return;
            const record = result.entry || result.record || result;
            el("personalVisitDetailTitle").textContent = record.title || "记录详情";
            detailContent.innerHTML = `
              <dl class="personal-visit-detail-list">
                <dt>日期</dt><dd>${escapeText(record.date || "日期未记录")}</dd>
                <dt>类型</dt><dd>${escapeText(kindLabels[record.kind] || record.kind || "其他")}</dd>
                <dt>医疗机构</dt><dd>${escapeText(record.institution || "未填写")}</dd>
                <dt>科室</dt><dd>${escapeText(record.department || "未填写")}</dd>
                <dt>补充记录</dt><dd>${escapeText(record.summary || "未填写")}</dd>
                <dt>备注</dt><dd>${escapeText(record.notes || "未填写")}</dd>
                <dt>关联个人用药</dt><dd>${escapeText(relatedNames(
                  record.medication_entry_ids, medicationEntries,
                  (entry) => entry.id || entry.entry_id,
                  (entry) => entry.medication_name || entry.name || "个人用药"
                ).join("、") || "未关联")}</dd>
                <dt>关联提问单</dt><dd>${escapeText(relatedNames(
                  record.visit_question_list_ids, questionLists,
                  (list) => list.id || list.list_id,
                  (list) => [list.visit_date, list.topic || "就诊提问单"].filter(Boolean).join(" · ")
                ).join("、") || "未关联")}</dd>
              </dl>`;
            dialog.showModal();
            recordsStatus.textContent = "";
          } catch (error) {
            recordsStatus.textContent = `无法读取记录详情：${error.message}`;
          }
        });
      });

      recordsContainer.querySelectorAll(".personal-visit-edit").forEach((button) => {
        button.addEventListener("click", async () => {
          const patientId = patientSelect.value;
          const query = new URLSearchParams({ patient_id: patientId });
          recordsStatus.textContent = "正在读取记录…";
          try {
            const result = await request(`/api/visit-timeline/entries/${encodeURIComponent(button.dataset.recordId)}?${query}`);
            if (patientSelect.value !== patientId) return;
            const record = result.entry || result.record || result;
            el("personalVisitEditingId").value = record.id || record.entry_id || button.dataset.recordId;
            el("personalVisitDate").value = record.date || "";
            el("personalVisitKind").value = record.kind || "visit";
            el("personalVisitTitle").value = record.title || "";
            el("personalVisitInstitution").value = record.institution || "";
            el("personalVisitDepartment").value = record.department || "";
            el("personalVisitSummary").value = record.summary || "";
            el("personalVisitNotes").value = record.notes || "";
            await loadRelatedRecords();
            if (patientSelect.value !== patientId) return;
            setSelectedValues(medicationSelect, record.medication_entry_ids);
            setSelectedValues(questionListSelect, record.visit_question_list_ids);
            el("personalVisitFormTitle").textContent = "编辑个人记录";
            el("savePersonalVisitRecordBtn").textContent = "保存修改";
            el("cancelPersonalVisitEditBtn").hidden = false;
            formStatus.textContent = "修改后保存即可更新这条记录。";
            form.scrollIntoView({ behavior: "smooth", block: "center" });
            recordsStatus.textContent = "";
          } catch (error) {
            recordsStatus.textContent = `无法读取记录：${error.message}`;
          }
        });
      });

      recordsContainer.querySelectorAll(".personal-visit-delete").forEach((button) => {
        button.addEventListener("click", async () => {
          const card = button.closest(".personal-visit-card");
          const title = card.querySelector(".personal-visit-card-heading strong").textContent;
          if (!window.confirm(`确定删除“${title}”这条个人记录吗？`)) return;
          const query = new URLSearchParams({ patient_id: patientSelect.value });
          button.disabled = true;
          try {
            await request(`/api/visit-timeline/entries/${encodeURIComponent(button.dataset.recordId)}?${query}`, { method: "DELETE" });
            if (el("personalVisitEditingId").value === button.dataset.recordId) resetForm();
            await loadRecords();
          } catch (error) {
            recordsStatus.textContent = `无法删除记录：${error.message}`;
            button.disabled = false;
          }
        });
      });
    };

    const loadRecords = async () => {
      const patientId = patientSelect.value;
      if (!patientId) {
        recordsContainer.innerHTML = "";
        recordsStatus.textContent = "请选择患者。";
        return;
      }
      const query = new URLSearchParams({ patient_id: patientId });
      if (kindFilter.value) query.set("kind", kindFilter.value);
      recordsStatus.textContent = "正在载入个人记录…";
      try {
        const result = await request(`/api/visit-timeline/entries?${query}`);
        const records = Array.isArray(result) ? result : (result.entries || result.records || []);
        renderRecords(records);
        recordsStatus.textContent = `已载入 ${records.length} 条个人记录。`;
      } catch (error) {
        recordsContainer.innerHTML = "";
        recordsStatus.textContent = `无法读取个人记录：${error.message}`;
      }
    };

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!patientSelect.value) {
        formStatus.textContent = "请先选择患者。";
        return;
      }
      const entryId = el("personalVisitEditingId").value;
      const payload = {
        patient_id: patientSelect.value,
        date: el("personalVisitDate").value,
        kind: el("personalVisitKind").value,
        title: el("personalVisitTitle").value.trim(),
        institution: el("personalVisitInstitution").value.trim(),
        department: el("personalVisitDepartment").value.trim(),
        summary: el("personalVisitSummary").value.trim(),
        notes: el("personalVisitNotes").value.trim(),
        medication_entry_ids: selectedValues(medicationSelect),
        visit_question_list_ids: selectedValues(questionListSelect)
      };
      const button = el("savePersonalVisitRecordBtn");
      button.disabled = true;
      formStatus.textContent = entryId ? "正在保存修改…" : "正在保存记录…";
      const query = new URLSearchParams({ patient_id: payload.patient_id });
      try {
        await request(entryId
          ? `/api/visit-timeline/entries/${encodeURIComponent(entryId)}?${query}`
          : "/api/visit-timeline/entries", {
          method: entryId ? "PUT" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        resetForm();
        formStatus.textContent = "记录已保存。";
        await loadRecords();
      } catch (error) {
        formStatus.textContent = `保存失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });

    el("cancelPersonalVisitEditBtn").addEventListener("click", resetForm);
    el("closePersonalVisitDetailBtn").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
    const today = new Date();
    const recentStart = new Date(today);
    recentStart.setDate(recentStart.getDate() - 89);
    visitPackStartDate.value = localDate(recentStart);
    visitPackEndDate.value = localDate(today);
    el("openVisitPackBtn").addEventListener("click", () => {
      if (!patientSelect.value) {
        visitPackStatus.textContent = "请先选择患者。";
        return;
      }
      visitPackDialog.showModal();
      void loadVisitPackChoices();
    });
    el("closeVisitPackBtn").addEventListener("click", () => visitPackDialog.close());
    visitPackDialog.addEventListener("click", (event) => {
      if (event.target === visitPackDialog) visitPackDialog.close();
    });
    [visitPackStartDate, visitPackEndDate].forEach((input) => {
      input.addEventListener("change", () => { void loadVisitPackChoices(); });
    });
    Object.values(visitPackChoiceContainers).forEach((container) => {
      container.addEventListener("change", updateVisitPackGenerateButton);
    });
    visitPackDialog.querySelectorAll("[data-visit-pack-select-all]").forEach((button) => {
      button.addEventListener("click", () => {
        const container = el(button.dataset.visitPackSelectAll);
        container.querySelectorAll("input[type='checkbox']").forEach((input) => { input.checked = true; });
        updateVisitPackGenerateButton();
      });
    });
    el("generateVisitPackBtn").addEventListener("click", () => { void openVisitPackPreview(); });
    patientSelect.addEventListener("change", () => {
      visitPackLoadVersion += 1;
      clearVisitPackChoices();
      if (visitPackDialog.open) void loadVisitPackChoices();
      resetForm();
      void loadRecords();
      void loadRelatedRecords();
    });
    kindFilter.addEventListener("change", () => { void loadRecords(); });
    resetForm();
    renderRelationOptions();
    el("printPersonalVisitHistoryBtn").addEventListener("click", () => {
      if (!patientSelect.value) {
        recordsStatus.textContent = "请先选择患者。";
        return;
      }
      const query = new URLSearchParams({ patient_id: patientSelect.value });
      window.open(
        `/api/visit-timeline/personal-history/print?${query.toString()}`,
        "_blank",
        "noopener,noreferrer"
      );
      recordsStatus.textContent = "已打开个人就诊历史打印页面。";
    });
  }

  function initVisitTimeline() {
    const patientSelect = el("visitTimelinePatient");
    const startDateInput = el("visitTimelineStartDate");
    const endDateInput = el("visitTimelineEndDate");
    const status = el("visitTimelineStatus");
    const recordsContainer = el("visitTimelineRecords");
    const printButton = el("printVisitTimelineBtn");
    const summaryButton = el("addVisitTimelineToSummaryBtn");
    const selectAll = el("visitTimelineSelectAll");
    const kindLabels = {
      visit: "就诊与提问单",
      exam: "检查",
      treatment: "治疗",
      lab: "检验",
      medication: "用药",
      symptom: "症状日记",
      metric: "健康指标"
    };
    let loadedFilters = null;

    const selectedKinds = () => Array.from(document.querySelectorAll("input[name='visitTimelineKind']:checked"))
      .map((input) => input.value);

    const currentFilters = () => ({
      patientId: patientSelect.value,
      startDate: startDateInput.value,
      endDate: endDateInput.value,
      kinds: selectedKinds()
    });

    const filtersMatch = (left, right) => left && right
      && left.patientId === right.patientId
      && left.startDate === right.startDate
      && left.endDate === right.endDate
      && left.kinds.length === right.kinds.length
      && left.kinds.every((kind, index) => kind === right.kinds[index]);

    const invalidateResults = () => {
      if (!loadedFilters) return;
      loadedFilters = null;
      recordsContainer.innerHTML = "";
      printButton.disabled = true;
      summaryButton.disabled = true;
      selectAll.checked = false;
      selectAll.indeterminate = false;
      status.textContent = "筛选条件已改变，请重新查看记录。";
    };

    const updateSelection = () => {
      const choices = Array.from(recordsContainer.querySelectorAll(".visit-timeline-record-select"));
      const selectedCount = choices.filter((input) => input.checked).length;
      printButton.disabled = selectedCount === 0 || !filtersMatch(loadedFilters, currentFilters());
      summaryButton.disabled = selectedCount === 0 || !filtersMatch(loadedFilters, currentFilters());
      selectAll.checked = choices.length > 0 && selectedCount === choices.length;
      selectAll.indeterminate = selectedCount > 0 && selectedCount < choices.length;
      if (choices.length) status.textContent = `当前显示 ${choices.length} 条记录，已选择 ${selectedCount} 条。`;
    };

    const renderRecords = (records) => {
      const sortedRecords = [...records].sort((left, right) => String(left.date).localeCompare(String(right.date)));
      if (!sortedRecords.length) {
        recordsContainer.innerHTML = "<p class='visit-timeline-empty'>此患者在所选日期和记录类型下没有记录。</p>";
        printButton.disabled = true;
        summaryButton.disabled = true;
        selectAll.checked = false;
        selectAll.indeterminate = false;
        return;
      }

      const groups = new Map();
      sortedRecords.forEach((record) => {
        const date = record.date || "日期未记录";
        if (!groups.has(date)) groups.set(date, []);
        groups.get(date).push(record);
      });

      recordsContainer.innerHTML = Array.from(groups, ([date, dayRecords]) => `
        <section class="visit-timeline-day">
          <h3>${escapeText(date)}</h3>
          <div class="visit-timeline-day-records">
            ${dayRecords.map((record) => {
              const id = String(record.id ?? "");
              const title = record.title || kindLabels[record.kind] || "健康记录";
              const source = record.source || "来源信息未提供";
              let sourceUrl = "";
              if (record.source_url) {
                try {
                  const parsedUrl = new URL(record.source_url, window.location.origin);
                  if (parsedUrl.protocol === "http:" || parsedUrl.protocol === "https:") {
                    sourceUrl = record.source_url;
                  }
                } catch (_) {
                  sourceUrl = "";
                }
              }
              const sourceMarkup = sourceUrl
                ? `<a href="${escapeText(sourceUrl)}" target="_blank" rel="noopener noreferrer">${escapeText(source)} · 查看原始记录</a>`
                : `<span>${escapeText(source)}</span>`;
              return `<article class="visit-timeline-record">
                <label class="visit-timeline-record-choice"><input class="visit-timeline-record-select" type="checkbox" data-record-id="${escapeText(id)}" checked><span>选择记录</span></label>
                <div class="visit-timeline-record-content">
                  <div class="visit-timeline-record-heading"><strong>${escapeText(title)}</strong><span>${escapeText(kindLabels[record.kind] || record.kind || "其他")}</span></div>
                  <p>${escapeText(record.summary || "无摘要")}</p>
                  <div class="visit-timeline-source">来源：${sourceMarkup}</div>
                </div>
              </article>`;
            }).join("")}
          </div>
        </section>`).join("");
      recordsContainer.querySelectorAll(".visit-timeline-record-select").forEach((input) => {
        input.addEventListener("change", updateSelection);
      });
      updateSelection();
    };

    const loadTimeline = async () => {
      const filters = currentFilters();
      const { patientId, startDate, endDate, kinds } = filters;
      if (!patientId) {
        status.textContent = "请先选择患者。";
        return;
      }
      if (!startDate || !endDate) {
        status.textContent = "请选择完整的开始和结束日期。";
        return;
      }
      if (startDate > endDate) {
        status.textContent = "开始日期不能晚于结束日期。";
        return;
      }
      if (!kinds.length) {
        status.textContent = "请至少选择一种记录类型。";
        return;
      }

      const button = el("loadVisitTimelineBtn");
      button.disabled = true;
      status.textContent = "正在整理所选记录…";
      printButton.disabled = true;
      summaryButton.disabled = true;
      recordsContainer.innerHTML = "";
      selectAll.checked = false;
      selectAll.indeterminate = false;
      try {
        const query = new URLSearchParams({ patient_id: patientId, start_date: startDate, end_date: endDate });
        kinds.forEach((kind) => query.append("kind", kind));
        const response = await fetch(`/api/visit-timeline?${query.toString()}`);
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        if (!filtersMatch(filters, currentFilters())) {
          status.textContent = "筛选条件已改变，请重新查看记录。";
          return;
        }
        const records = Array.isArray(result) ? result : (result.records || []);
        loadedFilters = filters;
        renderRecords(records);
        status.textContent = `已载入 ${records.length} 条记录。`;
      } catch (error) {
        recordsContainer.innerHTML = "<p class='visit-timeline-empty'>暂时无法读取就诊时间线。</p>";
        status.textContent = `读取失败：${error.message}`;
        printButton.disabled = true;
        summaryButton.disabled = true;
      } finally {
        button.disabled = false;
      }
    };

    el("loadVisitTimelineBtn").addEventListener("click", () => { void loadTimeline(); });
    [patientSelect, startDateInput, endDateInput].forEach((input) => {
      input.addEventListener("change", invalidateResults);
      input.addEventListener("input", invalidateResults);
    });
    document.querySelectorAll("input[name='visitTimelineKind']").forEach((input) => {
      input.addEventListener("change", invalidateResults);
    });
    selectAll.addEventListener("change", () => {
      recordsContainer.querySelectorAll(".visit-timeline-record-select").forEach((input) => { input.checked = selectAll.checked; });
      updateSelection();
    });
    summaryButton.addEventListener("click", () => {
      const recordIds = Array.from(recordsContainer.querySelectorAll(".visit-timeline-record-select:checked"))
        .map((input) => input.dataset.recordId);
      if (!recordIds.length || !filtersMatch(loadedFilters, currentFilters())) {
        status.textContent = "请先载入记录并至少选择一条，再加入就诊摘要。";
        return;
      }
      window.dispatchEvent(new CustomEvent("medgraph:visit-summary-select-records", {
        detail: {
          patientId: loadedFilters.patientId,
          startDate: loadedFilters.startDate,
          endDate: loadedFilters.endDate,
          recordIds
        }
      }));
      status.textContent = `正在将 ${recordIds.length} 条所选记录载入就诊摘要…`;
    });
    printButton.addEventListener("click", () => {
      const recordIds = Array.from(recordsContainer.querySelectorAll(".visit-timeline-record-select:checked"))
        .map((input) => input.dataset.recordId);
      if (!recordIds.length || !filtersMatch(loadedFilters, currentFilters())) {
        status.textContent = "请至少选择一条记录后再打印。";
        return;
      }
      const query = new URLSearchParams({
        patient_id: loadedFilters.patientId,
        start_date: loadedFilters.startDate,
        end_date: loadedFilters.endDate
      });
      recordIds.forEach((recordId) => query.append("record_ids", recordId));
      loadedFilters.kinds.forEach((kind) => query.append("kind", kind));
      window.open(`/api/visit-timeline/print?${query.toString()}`, "_blank", "noopener,noreferrer");
      status.textContent = `已打开 ${recordIds.length} 条记录的打印页面。`;
    });

    fetch("/api/visit-timeline/patients")
      .then(async (response) => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        return Array.isArray(result) ? result : (result.patients || []);
      })
      .then((patients) => {
        patientSelect.innerHTML = patients.length
          ? patients.map((patient) => {
            const id = patient.patient_id || patient.id;
            const label = patient.name || patient.display_name || patient.title || id;
            return `<option value="${escapeText(id)}">${escapeText(label)}</option>`;
          }).join("")
          : "<option value=''>暂无患者</option>";
        if (patients.length) patientSelect.dispatchEvent(new Event("change"));
        else status.textContent = "暂无可选患者。";
      })
      .catch((error) => {
        patientSelect.innerHTML = "<option value=''>无法加载患者</option>";
        status.textContent = `患者列表读取失败：${error.message}`;
      });
  }

  function labNumber(value) {
    return value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value))
      ? Number(value)
      : null;
  }

  function labResultTable(records, allowEdit = true) {
    const hasActions = allowEdit && records.some((record) => record.record_id);
    const rows = records.map((record) => {
      const sourceLink = record.source_url
        ? `<a href="${escapeText(record.source_url)}" target="_blank" rel="noopener noreferrer">${escapeText(record.report_title)} · ${escapeText(record.source_row)} · 查看原始报告</a>`
        : `${escapeText(record.report_title)} · ${escapeText(record.source_row)}`;
      const actions = hasActions
        ? `<td>${record.record_id ? `<button type="button" class="btn-link lab-add-question" data-record-id="${escapeText(record.record_id)}">围绕此记录提问</button>` : ""}${allowEdit && record.record_id && ["manual", "import"].includes(record.source_kind) ? `<button type="button" class="btn-link lab-edit-record" data-record-id="${escapeText(record.record_id)}">编辑</button>` : ""}</td>`
        : "";
      return `<tr>
        <td>${escapeText(record.date)}</td>
        <td>${escapeText(record.result_text)}</td>
        <td>${escapeText(record.unit || "—")}</td>
        <td>${escapeText(record.institution || "—")}</td>
        <td>${escapeText(record.reference_display || "—")}</td>
        <td>${escapeText(record.result_kind === "qualitative" ? "定性结果" : record.result_kind === "missing" ? "未记录数值" : "数值")}</td>
        <td>${sourceLink}</td>
        ${actions}
      </tr>`;
    }).join("");
    const actionHeading = hasActions ? "<th>操作</th>" : "";
    return `<section class="lab-trend-table-section">
      <h3>原始数值表</h3>
      <div class="lab-trend-table-scroll"><table class="lab-trend-table">
        <thead><tr><th>采样日期</th><th>检验结果</th><th>单位</th><th>检验机构</th><th>本次报告参考范围</th><th>结果类型</th><th>来源报告 / 原始记录</th>${actionHeading}</tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
    </section>`;
  }

  function renderLabTrendChart(records, unit) {
    const width = Math.max(660, 85 * records.length);
    const height = 278;
    const left = 58;
    const right = width - 24;
    const top = 24;
    const bottom = 222;
    const numeric = records.filter((record) => record.result_kind === "numeric" && record.unit === unit);
    const numericValues = numeric.flatMap((record) => [
      labNumber(record.value), labNumber(record.reference_low), labNumber(record.reference_high)
    ]).filter((value) => value !== null);
    if (!numeric.length) return "";
    let low = Math.min(...numericValues);
    let high = Math.max(...numericValues);
    const padding = (high - low) * 0.12 || Math.max(Math.abs(high) * 0.08, 1);
    low -= padding;
    high += padding;
    const xAt = (index) => records.length < 2
      ? (left + right) / 2
      : left + ((right - left) * index) / (records.length - 1);
    const yAt = (value) => bottom - ((value - low) * (bottom - top)) / (high - low);
    const fmt = (value) => Number(value.toPrecision(4)).toString();
    const fragments = [
      `<svg class="lab-trend-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeText(records[0].analyte)}（${escapeText(unit || "无单位")}）数值趋势">`,
      `<text class="lab-trend-axis" x="8" y="16">${escapeText(unit || "结果")}</text>`
    ];
    for (let tick = 0; tick <= 4; tick += 1) {
      const value = high - ((high - low) * tick) / 4;
      const y = yAt(value);
      fragments.push(`<line class="lab-trend-grid" x1="${left}" y1="${y}" x2="${right}" y2="${y}" />`);
      fragments.push(`<text class="lab-trend-axis" x="${left - 8}" y="${y + 4}" text-anchor="end">${escapeText(fmt(value))}</text>`);
    }

    // A line only joins adjacent dated records that are both numeric and share this unit.
    let path = "";
    let previousIsNumeric = false;
    records.forEach((record, index) => {
      if (record.result_kind !== "numeric" || record.unit !== unit) {
        previousIsNumeric = false;
        return;
      }
      const command = previousIsNumeric ? "L" : "M";
      path += `${command} ${xAt(index)} ${yAt(Number(record.value))} `;
      previousIsNumeric = true;
    });
    if (path) fragments.push(`<path class="lab-trend-line" d="${path.trim()}" />`);

    const labelStep = Math.max(1, Math.ceil(records.length / 7));
    records.forEach((record, index) => {
      const x = xAt(index);
      if (record.result_kind === "numeric" && record.unit === unit) {
        const value = Number(record.value);
        const referenceLow = labNumber(record.reference_low);
        const referenceHigh = labNumber(record.reference_high);
        if (referenceLow !== null && referenceHigh !== null) {
          const highY = yAt(referenceHigh);
          const lowY = yAt(referenceLow);
          fragments.push(`<line class="lab-trend-range" x1="${x}" y1="${highY}" x2="${x}" y2="${lowY}" />`);
          fragments.push(`<line class="lab-trend-range-cap" x1="${x - 4}" y1="${highY}" x2="${x + 4}" y2="${highY}" />`);
          fragments.push(`<line class="lab-trend-range-cap" x1="${x - 4}" y1="${lowY}" x2="${x + 4}" y2="${lowY}" />`);
        }
        const title = `${record.date} · ${record.result_text} ${record.unit} · 参考 ${record.reference_display}`;
        fragments.push(`<a href="${escapeText(record.source_url || "#")}" target="_blank" rel="noopener noreferrer" aria-label="${escapeText(title)}，打开原始报告"><circle class="lab-trend-point" cx="${x}" cy="${yAt(value)}" r="5" /><title>${escapeText(title)}；点击查看原始报告</title></a>`);
      }
      if (index % labelStep === 0 || index === records.length - 1) {
        fragments.push(`<text class="lab-trend-axis" x="${x}" y="${bottom + 20}" text-anchor="middle">${escapeText(record.date)}</text>`);
      }
    });
    fragments.push("</svg>");
    return fragments.join("");
  }

  function renderLabTrend(records, analyte, patientName) {
    const output = el("labTrendResults");
    labTrendRecords = records;
    if (!analyte) {
      output.innerHTML = "<p class='lab-trend-empty'>请选择或搜索一个检验指标。</p>";
      return;
    }
    if (!records.length) {
      output.innerHTML = `<p class="lab-trend-empty">${escapeText(patientName)}在所选日期范围内没有“${escapeText(analyte)}”记录。</p>`;
      return;
    }
    const units = [...new Set(records
      .filter((record) => record.result_kind === "numeric")
      .map((record) => record.unit || ""))];
    const charts = units.map((unit) => {
      const chart = renderLabTrendChart(records, unit);
      return chart ? `<section class="lab-trend-unit"><h3>数值趋势 · ${escapeText(unit || "无单位")}</h3><div class="lab-trend-chart-scroll">${chart}</div></section>` : "";
    }).join("");
    const qualitative = records.filter((record) => record.result_kind === "qualitative");
    const qualitativeTable = qualitative.length
      ? `<section class="lab-trend-qualitative"><h3>定性结果（单独记录，不连线）</h3><p>${qualitative.map((record) => `${escapeText(record.date)} · ${escapeText(record.result_text)}`).join("；")}</p></section>`
      : "";
    const hasNumeric = units.length > 0;
    output.innerHTML = `${hasNumeric ? charts : "<p class='lab-trend-empty'>此指标没有可绘制的数值结果；记录仍保留在下表。</p>"}${qualitativeTable}${labResultTable(records)}`;
  }

  function labTrendQuery() {
    const params = new URLSearchParams();
    if (el("labTrendPatient").value) params.set("patient_id", el("labTrendPatient").value);
    const analyte = el("labTrendAnalyte").value.trim();
    const start = el("labTrendStartDate").value;
    const end = el("labTrendEndDate").value;
    if (analyte) params.set("analyte", analyte);
    if (start) params.set("start_date", start);
    if (end) params.set("end_date", end);
    return params;
  }

  async function labTrendJson(url, options = {}) {
    const response = await fetch(url, options);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
    return result;
  }

  function visitQuestionListUrl(path, patientId = el("labTrendPatient").value) {
    const query = new URLSearchParams({ patient_id: patientId });
    return `/api/visit-question-lists${path}${path.includes("?") ? "&" : "?"}${query.toString()}`;
  }

  async function refreshVisitQuestionSources() {
    const patientId = el("labTrendPatient").value;
    const selector = el("visitQuestionSource");
    selector.innerHTML = "<option value=\"\">不关联记录</option>";
    if (!patientId) return;

    const query = new URLSearchParams({ patient_id: patientId });
    const [medicationData, bloodPressureData, healthMetricData] = await Promise.all([
      labTrendJson(`/api/medication-list?${query.toString()}`),
      labTrendJson(`/api/blood-pressure/entries?${query.toString()}`),
      labTrendJson(`/api/health-metric-trends?${query.toString()}`)
    ]);
    if (el("labTrendPatient").value !== patientId) return;

    const groups = [
      { kind: "medication", label: "用药", entries: medicationData.entries || [] },
      { kind: "blood_pressure", label: "家庭血压", entries: bloodPressureData.entries || [] },
      { kind: "health_metric", label: "健康指标", entries: healthMetricData.entries || [] }
    ];
    for (const group of groups) {
      if (!group.entries.length) continue;
      const optgroup = document.createElement("optgroup");
      optgroup.label = group.label;
      for (const entry of group.entries) {
        const option = document.createElement("option");
        option.value = `${group.kind}|${entry.id}`;
        if (group.kind === "medication") {
          const medicationStatus = entry.active ? "当前" : "已停用";
          option.textContent = `${entry.medication_name} · ${medicationStatus}${entry.dose ? ` · ${entry.dose}` : ""}`;
        } else if (group.kind === "blood_pressure") {
          option.textContent = `${entry.recorded_at} · ${entry.systolic}/${entry.diastolic} mmHg`;
        } else {
          option.textContent = `${entry.recorded_at} · ${entry.metric_name} ${entry.value} ${entry.unit || ""}`.trim();
        }
        optgroup.append(option);
      }
      selector.append(optgroup);
    }
  }

  function compareVisitQuestionTopics(left, right) {
    const foldedLeft = left.toLowerCase();
    const foldedRight = right.toLowerCase();
    return foldedLeft < foldedRight ? -1 : foldedLeft > foldedRight ? 1 : 0;
  }

  function clearVisitPrepSummary(message = "") {
    visitPrepSummaryRequestId += 1;
    visitPrepSummaryQuery = "";
    el("visitPrepSummaryPreview").replaceChildren();
    el("visitPrepSummaryStatus").textContent = message;
    el("buildVisitPrepSummaryBtn").disabled = !(visitQuestionList && visitQuestionListId);
    el("printVisitPrepSummaryBtn").disabled = true;
    const downloadLink = el("downloadVisitPrepSummaryLink");
    downloadLink.removeAttribute("href");
    downloadLink.removeAttribute("download");
    downloadLink.setAttribute("aria-disabled", "true");
    downloadLink.setAttribute("tabindex", "-1");
    downloadLink.hidden = true;
  }

  function appendVisitPrepSummaryText(parent, tagName, text, className = "") {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    element.textContent = String(text ?? "");
    parent.append(element);
    return element;
  }

  function renderVisitPrepSummary(response) {
    const preview = el("visitPrepSummaryPreview");
    preview.replaceChildren();
    const summary = response.summary && typeof response.summary === "object" ? response.summary : {};
    const questions = Array.isArray(summary.questions) ? summary.questions : [];
    const pending = Array.isArray(summary.pending_confirmation) ? summary.pending_confirmation : [];
    const heading = document.createElement("h4");
    heading.textContent = "就诊准备摘要";
    preview.append(heading);

    const visitDetails = [response.patient_name, summary.visit_date, summary.topic].filter((value) => typeof value === "string" && value.trim());
    if (visitDetails.length) appendVisitPrepSummaryText(preview, "p", visitDetails.join(" · "), "meta-text");

    const pendingSection = document.createElement("section");
    pendingSection.className = "visit-prep-summary-pending";
    appendVisitPrepSummaryText(pendingSection, "h4", "待确认事项");
    if (pending.length) {
      const pendingList = document.createElement("ol");
      for (const item of pending) {
        if (!item || typeof item !== "object") continue;
        const listItem = document.createElement("li");
        appendVisitPrepSummaryText(listItem, "p", item.text || "");
        if (typeof item.answer === "string" && item.answer.trim()) {
          appendVisitPrepSummaryText(listItem, "p", `本人记录的答复：${item.answer}`);
        }
        pendingList.append(listItem);
      }
      pendingSection.append(pendingList);
    } else {
      appendVisitPrepSummaryText(pendingSection, "p", "目前没有待确认事项。");
    }
    preview.append(pendingSection);

    const questionSection = document.createElement("section");
    questionSection.className = "visit-prep-summary-questions";
    appendVisitPrepSummaryText(questionSection, "h4", "问题、本人记录答复与状态");
    if (questions.length) {
      const questionList = document.createElement("ol");
      for (const question of questions) {
        if (!question || typeof question !== "object") continue;
        const listItem = document.createElement("li");
        if (typeof question.topic === "string" && question.topic.trim()) {
          appendVisitPrepSummaryText(listItem, "strong", `${question.topic}：`);
        }
        appendVisitPrepSummaryText(listItem, "span", question.text || "");
        appendVisitPrepSummaryText(listItem, "p", question.answer && String(question.answer).trim()
          ? `本人记录的答复：${question.answer}`
          : "本人记录的答复：尚未记录");
        const communicated = question.communicated === true ? "已沟通" : "待沟通";
        const carried = question.carried === true ? "已携带" : "待携带";
        const resolved = question.resolved === true ? "已解决" : "继续跟进";
        appendVisitPrepSummaryText(listItem, "p", `沟通状态：${communicated}；携带状态：${carried}；跟进状态：${resolved}`, "meta-text");
        questionList.append(listItem);
      }
      questionSection.append(questionList);
    } else {
      appendVisitPrepSummaryText(questionSection, "p", "当前筛选条件下没有问题。");
    }
    preview.append(questionSection);
  }

  async function buildVisitPrepSummary() {
    const patientId = el("labTrendPatient").value;
    const listId = visitQuestionListId;
    if (!patientId || !listId) return;

    clearVisitPrepSummary("正在生成就诊准备摘要…");
    const requestId = visitPrepSummaryRequestId;
    const includeResolved = el("includeResolvedVisitPrepSummary").checked;
    const query = new URLSearchParams({ patient_id: patientId, include_resolved: String(includeResolved) });
    const path = `/api/visit-question-lists/${encodeURIComponent(listId)}/summary?${query.toString()}`;
    el("buildVisitPrepSummaryBtn").disabled = true;
    try {
      const response = await labTrendJson(path);
      if (requestId !== visitPrepSummaryRequestId || patientId !== el("labTrendPatient").value || listId !== visitQuestionListId) return;
      renderVisitPrepSummary(response);
      visitPrepSummaryQuery = query.toString();
      el("visitPrepSummaryStatus").textContent = "摘要已生成。";
      el("printVisitPrepSummaryBtn").disabled = false;
      const downloadLink = el("downloadVisitPrepSummaryLink");
      const base = `/api/visit-question-lists/${encodeURIComponent(listId)}`;
      downloadLink.href = `${base}/summary/download?${visitPrepSummaryQuery}`;
      downloadLink.download = "就诊准备摘要.html";
      downloadLink.setAttribute("aria-disabled", "false");
      downloadLink.removeAttribute("tabindex");
      downloadLink.hidden = false;
    } catch (error) {
      if (requestId === visitPrepSummaryRequestId) {
        el("visitPrepSummaryStatus").textContent = `摘要生成失败：${error.message}`;
      }
    } finally {
      if (requestId === visitPrepSummaryRequestId) el("buildVisitPrepSummaryBtn").disabled = !visitQuestionListId;
    }
  }

  function renderVisitQuestionList() {
    const selector = el("visitQuestionListSelect");
    const addForm = el("visitQuestionAddForm");
    const printButton = el("printVisitQuestionListBtn");
    const downloadLink = el("downloadVisitQuestionListLink");
    selector.innerHTML = visitQuestionLists.length
      ? visitQuestionLists.map((list) => {
        const title = [list.visit_date, list.topic || "就诊提问单"].filter(Boolean).join(" · ");
        return `<option value="${escapeText(list.id)}" ${list.id === visitQuestionListId ? "selected" : ""}>${escapeText(title)}</option>`;
      }).join("")
      : "<option value=''>暂无提问单，请先新建</option>";
    const hasList = Boolean(visitQuestionList && visitQuestionListId);
    for (const control of addForm.elements) control.disabled = !hasList;
    printButton.disabled = !hasList;
    el("buildVisitPrepSummaryBtn").disabled = !hasList;
    downloadLink.hidden = !hasList;
    if (!hasList) {
      downloadLink.removeAttribute("href");
      el("visitQuestionItems").innerHTML = "<p class='lab-trend-empty'>请为当前患者新建提问单，或从已有提问单中选择。</p>";
      return;
    }
    const query = new URLSearchParams({ patient_id: el("labTrendPatient").value });
    const base = `/api/visit-question-lists/${encodeURIComponent(visitQuestionListId)}`;
    downloadLink.href = `${base}/download?${query.toString()}`;
    downloadLink.download = "就诊提问单.html";
    const questions = Array.isArray(visitQuestionList.questions) ? visitQuestionList.questions : [];
    const topicFor = (question) => (question.topic || visitQuestionList.topic || "未分类").trim() || "未分类";
    const sortedQuestions = [...questions].sort((left, right) => {
      const leftTopic = topicFor(left);
      const rightTopic = topicFor(right);
      const topicOrder = compareVisitQuestionTopics(leftTopic, rightTopic);
      return topicOrder || (left.order || 0) - (right.order || 0);
    });
    const groups = new Map();
    for (const question of sortedQuestions) {
      const topic = topicFor(question);
      if (!groups.has(topic)) groups.set(topic, []);
      groups.get(topic).push(question);
    }
    el("visitQuestionItems").innerHTML = questions.length
      ? [...groups.entries()].map(([topic, topicQuestions]) => `<section class="visit-question-group" data-question-topic="${escapeText(topic)}">
          <h3>${escapeText(topic)}</h3>
          ${topicQuestions.map((question, index) => {
        const source = question.source
          ? `<div class="visit-question-source"><strong>关联记录 · ${escapeText(question.source.label)}</strong><p>${escapeText(question.source.summary)}</p><a href="${escapeText(question.source.url)}" target="_blank" rel="noopener noreferrer">打开来源原文</a></div>`
          : "";
        return `<article class="visit-question-card" data-question-id="${escapeText(question.id)}">
          <div class="visit-question-card-header"><h3><span>${index + 1}.</span> ${escapeText(question.text)} ${question.important ? "<span class='visit-question-important'>重要</span>" : ""}</h3>
            <div class="visit-question-actions"><button type="button" class="btn-link" data-question-action="up" ${index === 0 ? "disabled" : ""} aria-label="将问题上移">上移</button><button type="button" class="btn-link" data-question-action="down" ${index === topicQuestions.length - 1 ? "disabled" : ""} aria-label="将问题下移">下移</button><button type="button" class="btn-link" data-question-action="important" aria-pressed="${Boolean(question.important)}">${question.important ? "取消重要" : "标记重要"}</button><button type="button" class="btn-link" data-question-action="delete">删除</button></div>
          </div>
          <details class="visit-question-edit">
            <summary>编辑问题或主题</summary>
            <form data-question-edit-form>
              <label>问题内容<textarea name="text" maxlength="1000" rows="2" required>${escapeText(question.text)}</textarea></label>
              <label>问题主题<input name="topic" type="text" maxlength="200" list="visitQuestionCategories" value="${escapeText(topic)}" required></label>
              <button type="submit" class="btn-secondary">保存更改</button>
            </form>
          </details>
          ${source}
          <form class="visit-question-answer" data-question-answer-form>
            <label>本人记录或编辑医生答复<textarea data-question-answer maxlength="2000" rows="2" placeholder="就诊后记录医生答复">${escapeText(question.answer || "")}</textarea></label>
            <button type="submit" class="btn-secondary">保存本人答复</button>
          </form>
          <label class="visit-question-resolution">跟进状态
            <select data-question-resolved aria-label="问题跟进状态">
              <option value="false" ${question.resolved ? "" : "selected"}>继续跟进</option>
              <option value="true" ${question.resolved ? "selected" : ""}>已解决</option>
            </select>
          </label>
          <div class="visit-question-checklist-status">
            <label><input type="checkbox" data-question-carried ${question.carried ? "checked" : ""}> 已携带</label>
            <label><input type="checkbox" data-question-communicated ${question.communicated ? "checked" : ""}> 已与医生沟通</label>
          </div>
        </article>`;
          }).join("")}
        </section>`).join("")
      : "<p class='lab-trend-empty'>尚未添加问题。可手动添加，或从上方化验记录加入。</p>";
  }

  function renderVisitQuestionFollowUpCandidates() {
    const container = el("visitQuestionFollowUpCandidates");
    container.innerHTML = visitQuestionFollowUpCandidates.length
      ? visitQuestionFollowUpCandidates.map((question) => `
        <label class="visit-question-follow-up-candidate">
          <input type="checkbox" data-follow-up-question-id="${escapeText(question.question_id)}">
          <span class="visit-question-follow-up-detail">
            <strong>${escapeText(question.text)}</strong>
            <small>${escapeText(question.visit_date || "日期未记录")} · ${escapeText(question.topic || "未分类")}</small>
            <span class="visit-question-follow-up-answer"><b>${question.answer ? `本人答复（记录于 ${escapeText(question.answer_date || "日期未记录")}）：` : "本人答复："}</b>${escapeText(question.answer || "尚未记录")}</span>
          </span>
        </label>`).join("")
      : "";
  }

  function applyVisitQuestionList(updatedList, render = true) {
    clearVisitPrepSummary("提问单已更改，请重新生成摘要。");
    visitQuestionList = updatedList;
    const index = visitQuestionLists.findIndex((list) => list.id === updatedList.id);
    if (index >= 0) visitQuestionLists[index] = updatedList;
    else visitQuestionLists.unshift(updatedList);
    if (render) renderVisitQuestionList();
  }

  async function refreshVisitQuestionLists(selectedId = visitQuestionListId) {
    const patientId = el("labTrendPatient").value;
    if (!patientId) {
      clearVisitPrepSummary("请先选择患者和提问单，再生成摘要。");
      visitQuestionLists = [];
      visitQuestionListId = "";
      visitQuestionList = null;
      el("visitQuestionSource").innerHTML = "<option value=\"\">不关联记录</option>";
      renderVisitQuestionList();
      return;
    }
    const response = await labTrendJson(`${visitQuestionListUrl("")}`);
    if (el("labTrendPatient").value !== patientId) return;
    clearVisitPrepSummary("提问单已刷新，请重新生成摘要。");
    visitQuestionLists = Array.isArray(response.lists) ? response.lists : [];
    const selected = visitQuestionLists.find((list) => list.id === selectedId) || visitQuestionLists[0] || null;
    visitQuestionList = selected;
    visitQuestionListId = selected ? selected.id : "";
    renderVisitQuestionList();
  }

  async function addVisitQuestion(text, sourceKind = "", sourceRecordId = "", topic = "") {
    const patientId = el("labTrendPatient").value;
    if (!patientId) throw new Error("请先选择患者。");
    if (!visitQuestionListId) throw new Error("请先新建或选择提问单。");
    const body = { patient_id: patientId, text, topic };
    if (sourceRecordId) {
      body.source_kind = sourceKind;
      body.source_record_id = sourceRecordId;
    }
    const response = await labTrendJson(visitQuestionListUrl(`/${encodeURIComponent(visitQuestionListId)}/questions`), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    });
    applyVisitQuestionList(response.list);
  }

  async function updateVisitQuestion(questionId, changes, render = true) {
    if (!visitQuestionListId) return;
    const response = await labTrendJson(visitQuestionListUrl(`/${encodeURIComponent(visitQuestionListId)}/questions/${encodeURIComponent(questionId)}`), {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes)
    });
    applyVisitQuestionList(response.list, render);
  }

  function initVisitQuestionLists() {
    const status = el("visitQuestionStatus");
    const followUpStatus = el("visitQuestionFollowUpStatus");
    const listSelector = el("visitQuestionListSelect");
    const now = new Date();
    el("visitQuestionDate").value = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    renderVisitQuestionList();
    void refreshVisitQuestionSources().catch((error) => {
      status.textContent = `关联记录读取失败：${error.message}`;
    });
    listSelector.addEventListener("change", () => {
      clearVisitPrepSummary("提问单已切换，请重新生成摘要。");
      visitQuestionListId = listSelector.value;
      visitQuestionList = visitQuestionLists.find((list) => list.id === visitQuestionListId) || null;
      status.textContent = "";
      renderVisitQuestionList();
    });
    el("loadVisitQuestionFollowUpsBtn").addEventListener("click", async (event) => {
      const patientId = el("labTrendPatient").value;
      const beforeDate = el("visitQuestionDate").value;
      if (!patientId) { followUpStatus.textContent = "请先选择患者。"; return; }
      if (!beforeDate) { followUpStatus.textContent = "请先设置本次就诊日期。"; return; }
      const button = event.currentTarget;
      button.disabled = true;
      followUpStatus.textContent = "正在载入此前的问题…";
      try {
        const query = new URLSearchParams({ patient_id: patientId, before_date: beforeDate });
        const response = await labTrendJson(`/api/visit-question-lists/follow-up-candidates?${query.toString()}`);
        if (el("labTrendPatient").value !== patientId || el("visitQuestionDate").value !== beforeDate) return;
        visitQuestionFollowUpCandidates = Array.isArray(response.questions) ? response.questions : [];
        renderVisitQuestionFollowUpCandidates();
        followUpStatus.textContent = visitQuestionFollowUpCandidates.length
          ? `找到 ${visitQuestionFollowUpCandidates.length} 个此前的问题；勾选要带入的条目。`
          : "没有找到早于本次就诊日期的可追问问题。";
      } catch (error) {
        visitQuestionFollowUpCandidates = [];
        renderVisitQuestionFollowUpCandidates();
        followUpStatus.textContent = `读取追问问题失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    el("visitQuestionDate").addEventListener("change", () => {
      visitQuestionFollowUpCandidates = [];
      renderVisitQuestionFollowUpCandidates();
      followUpStatus.textContent = "就诊日期已更改，请重新载入可追问问题。";
    });
    el("visitQuestionListForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const patientId = el("labTrendPatient").value;
      if (!patientId) { status.textContent = "请先选择患者。"; return; }
      const button = event.currentTarget.querySelector("button[type='submit']");
      button.disabled = true;
      status.textContent = "正在新建提问单…";
      const followUpQuestionIds = [...el("visitQuestionFollowUpCandidates").querySelectorAll("[data-follow-up-question-id]:checked")]
        .map((input) => input.dataset.followUpQuestionId);
      try {
        const response = await labTrendJson("/api/visit-question-lists", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            patient_id: patientId,
            visit_date: el("visitQuestionDate").value || null,
            topic: el("visitQuestionTopic").value.trim(),
            follow_up_question_ids: followUpQuestionIds
          })
        });
        clearVisitPrepSummary("提问单已更改，请重新生成摘要。");
        visitQuestionLists.unshift(response.list);
        visitQuestionListId = response.list.id;
        visitQuestionList = response.list;
        renderVisitQuestionList();
        const followUpCount = followUpQuestionIds.length;
        visitQuestionFollowUpCandidates = [];
        renderVisitQuestionFollowUpCandidates();
        followUpStatus.textContent = "";
        status.textContent = `提问单已新建${followUpCount ? `，并带入 ${followUpCount} 个问题` : ""}。`;
      } catch (error) {
        status.textContent = `新建失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    el("visitQuestionAddForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const input = el("visitQuestionText");
      const text = input.value.trim();
      if (!text) return;
      const [sourceKind = "", sourceRecordId = ""] = (el("visitQuestionSource").value || "").split("|", 2);
      const button = event.currentTarget.querySelector("button[type='submit']");
      button.disabled = true;
      status.textContent = "正在添加问题…";
      try {
        await addVisitQuestion(text, sourceKind, sourceRecordId, el("visitQuestionCategory").value.trim());
        el("visitQuestionSource").value = "";
        input.value = "";
        status.textContent = "问题已添加。";
      } catch (error) {
        status.textContent = `添加失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    const items = el("visitQuestionItems");
    items.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-question-action]");
      if (!button || button.disabled) return;
      const card = button.closest("[data-question-id]");
      const questionId = card?.dataset.questionId;
      if (!questionId) return;
      try {
        if (button.dataset.questionAction === "important") {
          const question = visitQuestionList.questions.find((item) => item.id === questionId);
          await updateVisitQuestion(questionId, { important: !question.important });
          status.textContent = "重要标记已更新。";
        } else if (button.dataset.questionAction === "delete") {
          if (!window.confirm("确定删除这个问题吗？")) return;
          const response = await labTrendJson(visitQuestionListUrl(`/${encodeURIComponent(visitQuestionListId)}/questions/${encodeURIComponent(questionId)}`), { method: "DELETE" });
          applyVisitQuestionList(response.list);
          status.textContent = "问题已删除。";
        } else if (["up", "down"].includes(button.dataset.questionAction)) {
          const cardTopic = card.closest("[data-question-topic]")?.dataset.questionTopic || "未分类";
          const topicFor = (question) => (question.topic || visitQuestionList.topic || "未分类").trim() || "未分类";
          const sortedQuestions = [...visitQuestionList.questions].sort((left, right) => {
            const topicOrder = compareVisitQuestionTopics(topicFor(left), topicFor(right));
            return topicOrder || (left.order || 0) - (right.order || 0);
          });
          const topicQuestions = sortedQuestions.filter((question) => topicFor(question) === cardTopic);
          const index = topicQuestions.findIndex((question) => question.id === questionId);
          const targetIndex = index + (button.dataset.questionAction === "up" ? -1 : 1);
          if (index < 0 || targetIndex < 0 || targetIndex >= topicQuestions.length) return;
          const [before, after] = [topicQuestions[index], topicQuestions[targetIndex]];
          const ids = sortedQuestions.map((question) => question.id);
          const beforeIndex = ids.indexOf(before.id);
          const afterIndex = ids.indexOf(after.id);
          [ids[beforeIndex], ids[afterIndex]] = [ids[afterIndex], ids[beforeIndex]];
          const response = await labTrendJson(visitQuestionListUrl(`/${encodeURIComponent(visitQuestionListId)}/order`), {
            method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question_ids: ids })
          });
          applyVisitQuestionList(response.list);
          status.textContent = "问题顺序已更新。";
        }
      } catch (error) {
        status.textContent = `更新失败：${error.message}`;
      }
    });
    items.addEventListener("submit", async (event) => {
      const answerForm = event.target.closest("[data-question-answer-form]");
      const form = event.target.closest("[data-question-edit-form]");
      if (!answerForm && !form) return;
      event.preventDefault();
      const activeForm = answerForm || form;
      const card = activeForm.closest("[data-question-id]");
      const questionId = card?.dataset.questionId;
      if (!questionId) return;
      const button = activeForm.querySelector("button[type='submit']");
      button.disabled = true;
      try {
        if (answerForm) {
          await updateVisitQuestion(questionId, { answer: answerForm.querySelector("[data-question-answer]").value.trim() });
          status.textContent = "本人记录的答复已保存。";
        } else {
          await updateVisitQuestion(questionId, {
            text: form.elements.text.value.trim(),
            topic: form.elements.topic.value.trim(),
          });
          status.textContent = "问题内容和主题已更新。";
        }
      } catch (error) {
        status.textContent = `更新失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    items.addEventListener("change", async (event) => {
      const card = event.target.closest("[data-question-id]");
      if (!card) return;
      const questionId = card.dataset.questionId;
      try {
        if (event.target.matches("[data-question-carried]")) {
          await updateVisitQuestion(questionId, { carried: event.target.checked });
          status.textContent = "携带状态已保存。";
        } else if (event.target.matches("[data-question-communicated]")) {
          await updateVisitQuestion(questionId, { communicated: event.target.checked });
          status.textContent = "沟通状态已保存。";
        } else if (event.target.matches("[data-question-resolved]")) {
          const question = visitQuestionList.questions.find((item) => item.id === questionId);
          const resolved = event.target.value === "true";
          await updateVisitQuestion(questionId, { resolved });
          status.textContent = resolved ? "问题已标记为解决。" : "问题已标记为继续跟进。";
        }
      } catch (error) {
        if (event.target.matches("[data-question-resolved]")) {
          const question = visitQuestionList.questions.find((item) => item.id === questionId);
          event.target.value = question?.resolved ? "true" : "false";
        }
        status.textContent = `保存失败：${error.message}`;
      }
    });
    el("printVisitQuestionListBtn").addEventListener("click", () => {
      if (!visitQuestionListId) return;
      const query = new URLSearchParams({ patient_id: el("labTrendPatient").value });
      window.open(`/api/visit-question-lists/${encodeURIComponent(visitQuestionListId)}/print?${query.toString()}`, "_blank");
    });
    el("buildVisitPrepSummaryBtn").addEventListener("click", () => { void buildVisitPrepSummary(); });
    el("includeResolvedVisitPrepSummary").addEventListener("change", () => {
      clearVisitPrepSummary("摘要选项已更改，请重新生成摘要。");
    });
    el("printVisitPrepSummaryBtn").addEventListener("click", () => {
      if (!visitQuestionListId || !visitPrepSummaryQuery) return;
      const base = `/api/visit-question-lists/${encodeURIComponent(visitQuestionListId)}`;
      window.open(`${base}/summary/print?${visitPrepSummaryQuery}`, "_blank");
    });
    el("labTrendResults").addEventListener("click", (event) => {
      const button = event.target.closest(".lab-add-question");
      if (!button) return;
      const record = labTrendRecords.find((item) => item.record_id === button.dataset.recordId);
      if (!record) {
        status.textContent = "无法找到此检验记录；请重新载入趋势后再试。";
        return;
      }
      const selector = el("visitQuestionSource");
      const sourceValue = `lab|${record.record_id}`;
      let sourceOption = [...selector.options].find((option) => option.value === sourceValue);
      if (!sourceOption) {
        sourceOption = document.createElement("option");
        sourceOption.value = sourceValue;
        sourceOption.textContent = `检验 · ${record.date} · ${record.analyte}`;
        selector.append(sourceOption);
      }
      selector.value = sourceValue;
      const result = record.result_text || record.value || record.qualitative_value || "结果未记录";
      const unit = record.unit ? ` ${record.unit}` : "";
      el("visitQuestionText").value = `请帮我说明${record.date}的${record.analyte}结果（${result}${unit}），我还需要确认哪些问题？`;
      status.textContent = `已准备与“${record.date} · ${record.analyte}”关联的问题草稿；提交后会保留来源记录。`;
      el("visitQuestionListPanel").scrollIntoView({ behavior: "smooth", block: "start" });
      el("visitQuestionText").focus({ preventScroll: true });
    });
  }

  async function refreshLabTrendAnalytes() {
    const patientId = el("labTrendPatient").value;
    if (!patientId) return [];
    const data = await labTrendJson(`/api/lab-result-trends?patient_id=${encodeURIComponent(patientId)}`);
    const analytes = Array.isArray(data.analytes) ? data.analytes : [];
    if (el("labTrendPatient").value !== patientId) return [];
    el("labTrendAnalyteOptions").innerHTML = analytes.map((name) => `<option value="${escapeText(name)}"></option>`).join("");
    return analytes;
  }

  async function updateLabTrendForSelectedPatient() {
    const patientId = el("labTrendPatient").value;
    const analytes = await refreshLabTrendAnalytes();
    if (el("labTrendPatient").value !== patientId) return;
    const analyteInput = el("labTrendAnalyte");
    if (!analytes.includes(analyteInput.value.trim())) analyteInput.value = analytes[0] || "";
    updateLabTrendExport([]);
    if (analyteInput.value.trim()) {
      await loadLabTrend();
    } else {
      el("labTrendResults").innerHTML = "<p class='lab-trend-empty'>此患者没有检验记录。</p>";
      el("labTrendStatus").textContent = "此患者没有检验记录。";
    }
  }

  function labEditableFields(record) {
    return `<div class="lab-edit-fields">
      <label>日期<input name="date" type="date" value="${escapeText(record.date || "")}" required></label>
      <label>项目<input name="analyte" value="${escapeText(record.original_analyte || record.analyte || "")}" required></label>
      <label>结果<input name="value" value="${escapeText(record.value ?? record.qualitative_value ?? "")}"></label>
      <label>单位<input name="unit" value="${escapeText(record.unit || "")}"></label>
      <label>检验机构<input name="institution" value="${escapeText(record.institution || "")}"></label>
      <label>参考下限<input name="reference_low" type="number" step="any" value="${escapeText(record.reference_low ?? "")}"></label>
      <label>参考上限<input name="reference_high" type="number" step="any" value="${escapeText(record.reference_high ?? "")}"></label>
      <label>报告参考范围文字<input name="reference_text" value="${escapeText(record.reference_text || "")}"></label>
    </div>`;
  }

  function labValueFromInput(raw) {
    const value = raw.trim();
    if (!value) return "";
    return Number.isFinite(Number(value)) ? Number(value) : value;
  }

  function labRecordPayload(form) {
    const fields = new FormData(form);
    const lowText = String(fields.get("reference_low") || "").trim();
    const highText = String(fields.get("reference_high") || "").trim();
    const low = lowText ? Number(lowText) : null;
    const high = highText ? Number(highText) : null;
    if ((lowText && !Number.isFinite(low)) || (highText && !Number.isFinite(high))) {
      throw new Error("参考范围上下限必须是数字。");
    }
    if (low !== null && high !== null && low > high) throw new Error("参考下限不能高于上限。");
    return {
      date: String(fields.get("date") || "").trim(),
      analyte: String(fields.get("analyte") || "").trim(),
      value: labValueFromInput(String(fields.get("value") || "")),
      unit: String(fields.get("unit") || "").trim(),
      institution: String(fields.get("institution") || "").trim(),
      reference_low: low,
      reference_high: high,
      reference_text: String(fields.get("reference_text") || "").trim()
    };
  }

  async function refreshAfterLabMutation(analyte) {
    await refreshLabTrendAnalytes();
    if (analyte) el("labTrendAnalyte").value = analyte;
    if (el("labTrendAnalyte").value.trim()) await loadLabTrend();
  }

  function initLabEntryTools() {
    const manualForm = el("labManualEntryForm");
    const manualStatus = el("labManualEntryStatus");
    manualForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      manualStatus.textContent = "正在保存…";
      const button = manualForm.querySelector("button[type='submit']");
      button.disabled = true;
      try {
        const payload = labRecordPayload(manualForm);
        payload.patient_id = el("labTrendPatient").value;
        if (!payload.patient_id) throw new Error("请选择患者。");
        await labTrendJson("/api/lab-result-trends/entries", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
        });
        manualStatus.textContent = "记录已保存，原参考范围随本次结果保留。";
        const analyte = payload.analyte;
        manualForm.reset();
        await refreshAfterLabMutation(analyte);
      } catch (error) {
        manualStatus.textContent = `保存失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });

    const previewButton = el("previewLabTrendCsvBtn");
    const saveButton = el("saveLabTrendCsvBtn");
    const csvStatus = el("labCsvImportStatus");
    previewButton.addEventListener("click", async () => {
      const file = el("labTrendCsvFile").files[0];
      const patientId = el("labTrendPatient").value;
      if (!patientId) { csvStatus.textContent = "请先选择患者。"; return; }
      if (!file) { csvStatus.textContent = "请选择 CSV 文件。"; return; }
      previewButton.disabled = true;
      saveButton.disabled = true;
      csvStatus.textContent = "正在解析并预览…";
      try {
        const preview = await labTrendJson("/api/lab-result-trends/import/preview", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ patient_id: patientId, csv_text: await file.text(), filename: file.name })
        });
        if (patientId !== el("labTrendPatient").value) {
          csvStatus.textContent = "患者已更改，本次预览已取消。";
          return;
        }
        labCsvPreviewId = preview.preview_id || "";
        labCsvPreviewPatientId = patientId;
        const records = Array.isArray(preview.records) ? preview.records : [];
        el("labCsvPreview").innerHTML = records.length
          ? labResultTable(records, false)
          : "<p class='lab-trend-empty'>CSV 中没有可导入的记录。</p>";
        saveButton.disabled = !labCsvPreviewId || !records.length;
        csvStatus.textContent = records.length
          ? `已预览 ${records.length} 条记录。请核对日期、项目、结果、单位及每次报告的参考范围后保存。`
          : "没有可保存的预览记录。";
      } catch (error) {
        labCsvPreviewId = "";
        labCsvPreviewPatientId = "";
        el("labCsvPreview").innerHTML = "";
        csvStatus.textContent = `预览失败：${error.message}`;
      } finally {
        previewButton.disabled = false;
      }
    });
    el("labTrendCsvFile").addEventListener("change", () => {
      labCsvPreviewId = "";
      labCsvPreviewPatientId = "";
      saveButton.disabled = true;
      el("labCsvPreview").innerHTML = "";
      csvStatus.textContent = "文件已更改，请重新预览。";
    });
    saveButton.addEventListener("click", async () => {
      if (!labCsvPreviewId) return;
      saveButton.disabled = true;
      csvStatus.textContent = "正在保存预览记录…";
      try {
        const saved = await labTrendJson("/api/lab-result-trends/import/save", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ patient_id: labCsvPreviewPatientId, preview_id: labCsvPreviewId })
        });
        const records = Array.isArray(saved.records) ? saved.records : [];
        labCsvPreviewId = "";
        labCsvPreviewPatientId = "";
        el("labCsvPreview").innerHTML = "";
        el("labTrendCsvFile").value = "";
        csvStatus.textContent = `已保存 ${records.length} 条记录；原参考范围已按各次报告保留。`;
        await refreshAfterLabMutation(el("labTrendAnalyte").value.trim());
      } catch (error) {
        csvStatus.textContent = `保存失败：${error.message}`;
        saveButton.disabled = false;
      }
    });

    el("labSynonymForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const status = el("labSynonymStatus");
      const source = el("labSynonymSource").value.trim();
      const target = el("labSynonymTarget").value.trim();
      if (!el("labTrendPatient").value) { status.textContent = "请先选择患者。"; return; }
      if (!source || !target || source === target) { status.textContent = "请输入两个不同的项目名称。"; return; }
      status.textContent = "正在合并项目名称…";
      try {
        await labTrendJson("/api/lab-result-trends/synonyms", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ patient_id: el("labTrendPatient").value, source_analyte: source, target_analyte: target })
        });
        status.textContent = `已将“${source}”明确合并为“${target}”；原名称和记录仍保留。`;
        el("labTrendAnalyte").value = target;
        await refreshAfterLabMutation(target);
      } catch (error) {
        status.textContent = `合并失败：${error.message}`;
      }
    });

    const resultPanel = el("labTrendResults");
    resultPanel.addEventListener("click", (event) => {
      const button = event.target.closest(".lab-edit-record");
      if (!button) return;
      const record = labTrendRecords.find((item) => String(item.record_id) === button.dataset.recordId);
      const row = button.closest("tr");
      if (!record || !row) return;
      row.innerHTML = `<td colspan="8"><form class="lab-edit-form" data-record-id="${escapeText(record.record_id)}">
        ${labEditableFields(record)}
        <div class="action-bar"><button type="submit" class="btn-primary">保存修改</button><button type="button" class="btn-secondary lab-cancel-edit">取消</button></div>
        <p class="meta-text lab-edit-status" role="status"></p>
      </form></td>`;
    });
    resultPanel.addEventListener("click", (event) => {
      if (!event.target.closest(".lab-cancel-edit")) return;
      renderLabTrend(labTrendRecords, el("labTrendAnalyte").value.trim(), el("labTrendPatient").selectedOptions[0]?.textContent || "患者");
    });
    resultPanel.addEventListener("submit", async (event) => {
      const form = event.target.closest(".lab-edit-form");
      if (!form) return;
      event.preventDefault();
      const status = form.querySelector(".lab-edit-status");
      const button = form.querySelector("button[type='submit']");
      button.disabled = true;
      status.textContent = "正在保存修改…";
      try {
        const payload = labRecordPayload(form);
        await labTrendJson(`/api/lab-result-trends/entries/${encodeURIComponent(form.dataset.recordId)}`, {
          method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
        });
        status.textContent = "记录已更新，参考范围随本次结果保留。";
        await refreshAfterLabMutation(payload.analyte);
      } catch (error) {
        status.textContent = `修改失败：${error.message}`;
        button.disabled = false;
      }
    });
    el("printLabTrendBtn").addEventListener("click", () => window.print());
  }

  function updateLabTrendExport(records) {
    const link = el("exportLabTrendBtn");
    const query = labTrendQuery();
    const hasIndicator = Boolean(query.get("analyte"));
    if (Array.isArray(records)) labTrendRecordCount = records.length;
    link.hidden = !hasIndicator || !labTrendRecordCount;
    if (hasIndicator && labTrendRecordCount) {
      link.href = `/api/lab-result-trends/export?${query.toString()}`;
      link.download = `化验记录-${query.get("analyte")}.csv`;
    }
  }

  async function loadLabTrend() {
    const button = el("loadLabTrendBtn");
    const status = el("labTrendStatus");
    const patientId = el("labTrendPatient").value;
    const analyte = el("labTrendAnalyte").value.trim();
    if (!patientId) {
      status.textContent = "请选择患者。";
      return;
    }
    if (!analyte) {
      status.textContent = "请先选择或搜索检验指标。";
      return;
    }
    button.disabled = true;
    status.textContent = "正在读取检验记录…";
    try {
      const result = await labTrendJson(`/api/lab-result-trends?${labTrendQuery().toString()}`);
      const records = Array.isArray(result.records) ? result.records : [];
      renderLabTrend(records, analyte, result.patient?.name || patientId);
      status.textContent = `已载入 ${result.patient?.name || patientId} 的 ${records.length} 条“${analyte}”记录。每个数据点可打开对应原始报告。`;
      updateLabTrendExport(records);
    } catch (error) {
      el("labTrendResults").innerHTML = "<p class='lab-trend-empty'>暂时无法读取化验趋势。</p>";
      status.textContent = `读取失败：${error.message}`;
      updateLabTrendExport();
    } finally {
      button.disabled = false;
    }
  }

  function initLabResultTrends() {
    const patientSelect = el("labTrendPatient");
    const analyteInput = el("labTrendAnalyte");
    const status = el("labTrendStatus");
    initVisitQuestionLists();
    el("loadLabTrendBtn").addEventListener("click", () => { void loadLabTrend(); });
    initLabEntryTools();
    analyteInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") void loadLabTrend();
    });
    ["labTrendStartDate", "labTrendEndDate"].forEach((id) => {
      el(id).addEventListener("input", () => updateLabTrendExport([]));
      el(id).addEventListener("change", () => updateLabTrendExport([]));
    });
    analyteInput.addEventListener("input", () => updateLabTrendExport([]));
    analyteInput.addEventListener("change", () => updateLabTrendExport([]));
    patientSelect.addEventListener("change", async () => {
      clearVisitPrepSummary("患者已更改，请重新生成摘要。");
      visitQuestionLists = [];
      visitQuestionListId = "";
      visitQuestionList = null;
      visitQuestionFollowUpCandidates = [];
      renderVisitQuestionFollowUpCandidates();
      el("visitQuestionFollowUpStatus").textContent = "患者已更改，请重新载入可追问问题。";
      renderVisitQuestionList();
      void refreshVisitQuestionSources().catch((error) => {
        el("visitQuestionStatus").textContent = `关联记录读取失败：${error.message}`;
      });
      void refreshVisitQuestionLists("").catch((error) => {
        el("visitQuestionStatus").textContent = `提问单读取失败：${error.message}`;
      });
      if (labCsvPreviewId && labCsvPreviewPatientId !== patientSelect.value) {
        labCsvPreviewId = "";
        labCsvPreviewPatientId = "";
        el("labCsvPreview").innerHTML = "";
        el("saveLabTrendCsvBtn").disabled = true;
        el("labCsvImportStatus").textContent = "患者已更改，请重新预览 CSV。";
      }
      status.textContent = "正在读取所选患者的检验项目…";
      try {
        await updateLabTrendForSelectedPatient();
      } catch (error) {
        status.textContent = `项目列表读取失败：${error.message}`;
      }
    });
    fetch("/api/lab-result-trends/patients")
      .then(async (response) => {
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        return result;
      })
      .then(async (result) => {
        const patients = Array.isArray(result.patients) ? result.patients : [];
        patientSelect.innerHTML = patients.length
          ? patients.map((patient) => `<option value="${escapeText(patient.patient_id)}">${escapeText(patient.name || patient.patient_id)}</option>`).join("")
          : "<option value=''>暂无虚构患者</option>";
        if (!patients.length) {
          status.textContent = "暂无可查看的检验记录。";
          void refreshVisitQuestionLists("").catch((error) => {
            el("visitQuestionStatus").textContent = `提问单读取失败：${error.message}`;
          });
          return;
        }
        void refreshVisitQuestionSources().catch((error) => {
          el("visitQuestionStatus").textContent = `关联记录读取失败：${error.message}`;
        });
        void refreshVisitQuestionLists("").catch((error) => {
          el("visitQuestionStatus").textContent = `提问单读取失败：${error.message}`;
        });
        await updateLabTrendForSelectedPatient();
      })
      .catch((error) => {
        patientSelect.innerHTML = "<option value=''>无法加载患者</option>";
        void refreshVisitQuestionLists("").catch((questionError) => {
          el("visitQuestionStatus").textContent = `提问单读取失败：${questionError.message}`;
        });
        status.textContent = `患者列表读取失败：${error.message}`;
      });
  }

  function renderHealthMetricChart(series) {
    const points = series.points;
    const width = 720;
    const height = 262;
    const left = 62;
    const right = width - 32;
    const top = 24;
    const bottom = height - 40;
    const values = points.map((point) => Number(point.value));
    const lowest = Math.min(...values);
    const highest = Math.max(...values);
    const padding = (highest - lowest) * 0.15 || Math.max(Math.abs(highest) * 0.05, 1);
    const low = lowest - padding;
    const high = highest + padding;
    const dates = points.map((point) => Date.parse(`${point.recorded_at}T00:00:00Z`));
    const firstDate = dates[0];
    const lastDate = dates[dates.length - 1];
    const xAt = (date) => firstDate === lastDate
      ? (left + right) / 2
      : left + ((date - firstDate) * (right - left)) / (lastDate - firstDate);
    const yAt = (value) => bottom - ((value - low) * (bottom - top)) / (high - low);
    const fragments = [
      `<svg class="health-metric-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeText(series.metric_name)}趋势，单位${escapeText(series.unit)}">`,
      `<text class="health-metric-axis" x="8" y="15">${escapeText(series.unit)}</text>`
    ];
    for (let tick = 0; tick <= 4; tick += 1) {
      const value = high - ((high - low) * tick) / 4;
      const y = yAt(value);
      fragments.push(`<line class="health-metric-grid" x1="${left}" y1="${y}" x2="${right}" y2="${y}" />`);
      fragments.push(`<text class="health-metric-axis" x="${left - 8}" y="${y + 4}" text-anchor="end">${escapeText(Number(value.toPrecision(4)))}</text>`);
    }
    const coordinates = points.map((point, index) => `${xAt(dates[index])},${yAt(Number(point.value))}`).join(" ");
    fragments.push(`<polyline class="health-metric-line" points="${coordinates}" />`);
    points.forEach((point, index) => {
      const label = `${point.recorded_at} · ${point.value} ${series.unit}`;
      fragments.push(`<circle class="health-metric-point" cx="${xAt(dates[index])}" cy="${yAt(Number(point.value))}" r="5" tabindex="0" aria-label="${escapeText(label)}"><title>${escapeText(label)}</title></circle>`);
    });
    const uniqueDates = [...new Set(points.map((point) => point.recorded_at))];
    const labelStep = Math.max(1, Math.ceil(uniqueDates.length / 5));
    uniqueDates.forEach((date, index) => {
      if (index % labelStep === 0 || index === uniqueDates.length - 1) {
        fragments.push(`<text class="health-metric-axis" x="${xAt(Date.parse(`${date}T00:00:00Z`))}" y="${bottom + 23}" text-anchor="middle">${escapeText(date)}</text>`);
      }
    });
    fragments.push("</svg>");
    return fragments.join("");
  }

  function initHealthMetricTrends() {
    const form = el("healthMetricEntryForm");
    const patientSelect = el("healthMetricPatient");
    const metricFilter = el("healthMetricFilter");
    const status = el("healthMetricStatus");
    const entryStatus = el("healthMetricEntryStatus");
    const results = el("healthMetricResults");
    const saveButton = el("saveHealthMetricBtn");
    const loadButton = el("loadHealthMetricTrendBtn");
    const printButton = el("printHealthMetricTrendBtn");
    let entries = [];
    let loadVersion = 0;

    const resetEntryForm = () => {
      const patientId = patientSelect.value;
      form.reset();
      patientSelect.value = patientId;
      const now = new Date();
      el("healthMetricDate").value = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
      el("healthMetricEditingId").value = "";
      saveButton.textContent = "保存指标记录";
      el("cancelHealthMetricEditBtn").hidden = true;
    };
    const currentQuery = (metricName = metricFilter.value) => {
      const patientId = patientSelect.value;
      const start = el("healthMetricStartDate").value;
      const end = el("healthMetricEndDate").value;
      if (!patientId) throw new Error("请选择患者。");
      if (start && end && start > end) throw new Error("开始日期必须早于或等于结束日期。");
      const query = new URLSearchParams({ patient_id: patientId });
      if (metricName) query.set("metric_name", metricName);
      if (start) query.set("start_date", start);
      if (end) query.set("end_date", end);
      return query;
    };
    const loadTrends = async (metricName = metricFilter.value) => {
      const version = ++loadVersion;
      loadButton.disabled = true;
      printButton.disabled = true;
      status.textContent = "正在读取健康指标记录…";
      try {
        const query = currentQuery(metricName);
        const data = await labTrendJson(`/api/health-metric-trends?${query.toString()}`);
        if (version !== loadVersion) return;
        entries = data.entries || [];
        printButton.disabled = false;
        const metrics = data.metrics || [];
        metricFilter.innerHTML = '<option value="">全部指标</option>' + metrics.map((name) => `<option value="${escapeText(name)}">${escapeText(name)}</option>`).join("");
        metricFilter.value = metricName;
        el("healthMetricOptions").innerHTML = metrics.map((name) => `<option value="${escapeText(name)}"></option>`).join("");
        const patientName = data.patient?.name || patientSelect.value;
        status.textContent = `已载入 ${patientName} 的 ${entries.length} 条健康指标记录。`;
        if (!entries.length) {
          results.innerHTML = '<p class="empty-hint">所选指标和日期范围内暂无记录，可在上方记录指标。</p>';
          return;
        }
        const charts = (data.trends || []).map((series) => `<section class="health-metric-card"><h3>${escapeText(series.metric_name)} · ${escapeText(series.unit)}</h3><div class="health-metric-chart-scroll">${renderHealthMetricChart(series)}</div></section>`).join("");
        const rows = entries.map((entry) => `<tr data-health-entry-id="${escapeText(entry.id)}"><td>${escapeText(entry.recorded_at)}</td><td>${escapeText(entry.metric_name)}</td><td>${escapeText(entry.value)}</td><td>${escapeText(entry.unit)}</td><td>${escapeText(entry.notes || "—")}</td><td><button type="button" class="btn-link health-metric-edit" data-edit-health-entry="${escapeText(entry.id)}">编辑</button></td></tr>`).join("");
        results.innerHTML = `${charts}<section class="health-metric-card"><h3>记录明细</h3><div class="health-metric-table-scroll"><table class="health-metric-table"><thead><tr><th>记录日期</th><th>指标</th><th>数值</th><th>单位</th><th>备注</th><th>操作</th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
      } catch (error) {
        if (version !== loadVersion) return;
        entries = [];
        results.replaceChildren();
        status.textContent = `读取失败：${error.message}`;
      } finally {
        if (version === loadVersion) loadButton.disabled = false;
      }
    };

    resetEntryForm();
    printButton.disabled = true;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      Array.from(form.elements).forEach((control) => { control.disabled = true; });
      entryStatus.textContent = "正在保存指标记录…";
      const editingId = el("healthMetricEditingId").value;
      const patientId = patientSelect.value;
      const payload = {
        metric_name: el("healthMetricName").value.trim(),
        value: Number(el("healthMetricValue").value),
        unit: el("healthMetricUnit").value.trim(),
        recorded_at: el("healthMetricDate").value,
        notes: el("healthMetricNotes").value.trim()
      };
      try {
        if (!patientId) throw new Error("请选择患者。");
        if (!editingId) payload.patient_id = patientId;
        const url = editingId
          ? `/api/health-metric-trends/entries/${encodeURIComponent(editingId)}?patient_id=${encodeURIComponent(patientId)}`
          : "/api/health-metric-trends/entries";
        const data = await labTrendJson(url, {
          method: editingId ? "PATCH" : "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        resetEntryForm();
        entryStatus.textContent = editingId ? "指标记录已更新。" : "指标记录已保存。";
        await loadTrends(data.entry.metric_name);
      } catch (error) {
        entryStatus.textContent = `保存失败：${error.message}`;
      } finally {
        Array.from(form.elements).forEach((control) => { control.disabled = false; });
      }
    });
    el("cancelHealthMetricEditBtn").addEventListener("click", () => {
      resetEntryForm();
      entryStatus.textContent = "";
    });
    results.addEventListener("click", (event) => {
      const button = event.target.closest("[data-edit-health-entry]");
      if (!button) return;
      const entry = entries.find((item) => item.id === button.dataset.editHealthEntry);
      if (!entry) return;
      el("healthMetricEditingId").value = entry.id;
      el("healthMetricName").value = entry.metric_name;
      el("healthMetricDate").value = entry.recorded_at;
      el("healthMetricValue").value = entry.value;
      el("healthMetricUnit").value = entry.unit;
      el("healthMetricNotes").value = entry.notes || "";
      saveButton.textContent = "保存修改";
      el("cancelHealthMetricEditBtn").hidden = false;
      entryStatus.textContent = `正在编辑 ${entry.recorded_at} 的“${entry.metric_name}”记录。`;
      form.scrollIntoView({ behavior: "smooth", block: "center" });
      el("healthMetricValue").focus({ preventScroll: true });
    });
    patientSelect.addEventListener("change", () => {
      resetEntryForm();
      entryStatus.textContent = "";
      metricFilter.innerHTML = '<option value="">全部指标</option>';
      results.replaceChildren();
      void loadTrends("");
    });
    metricFilter.addEventListener("change", () => { void loadTrends(); });
    ["healthMetricStartDate", "healthMetricEndDate"].forEach((id) => {
      el(id).addEventListener("change", () => { void loadTrends(); });
    });
    loadButton.addEventListener("click", () => { void loadTrends(); });
    printButton.addEventListener("click", () => {
      try {
        const query = currentQuery();
        window.open(`/api/health-metric-trends/print?${query.toString()}`, "_blank", "noopener");
        status.textContent = "已打开当前指标和日期范围的打印页面。";
      } catch (error) {
        status.textContent = error.message;
      }
    });
    labTrendJson("/api/health-metric-trends/patients").then((data) => {
      const patients = data.patients || [];
      patientSelect.innerHTML = patients.length
        ? patients.map((patient) => `<option value="${escapeText(patient.patient_id)}">${escapeText(patient.name || patient.patient_id)}</option>`).join("")
        : '<option value="">暂无可选患者</option>';
      if (patients.length) void loadTrends();
      else status.textContent = "暂无可选患者。";
    }).catch((error) => {
      patientSelect.innerHTML = '<option value="">无法加载患者</option>';
      status.textContent = `患者列表读取失败：${error.message}`;
    });
  }

  function initVisitSummary() {
    const choices = el("visitSummaryRecordChoices");
    const status = el("visitSummaryStatus");
    const output = el("visitSummaryOutput");
    const summaryPanel = el("visitSummaryPanel");
    const patientSelect = el("visitTimelinePatient");
    const startDateInput = el("visitSummaryStart");
    const endDateInput = el("visitSummaryEnd");
    const loadButton = el("loadVisitSummaryRecordsBtn");
    const buildButton = el("buildVisitSummaryBtn");
    const downloadButton = el("downloadVisitSummaryMarkdownBtn");
    const printButton = el("openVisitSummaryHtmlBtn");
    const kindLabels = {
      visit: "就诊记录 / 提问单",
      exam: "个人检查记录",
      treatment: "个人治疗记录",
      lab: "检验记录",
      medication: "个人用药记录",
      medication_list: "个人用药清单（本人记录）",
      symptom: "症状日记",
      metric: "健康指标"
    };
    let loadedFilters = null;
    let generationVersion = 0;
    let activeGenerationVersion = null;

    const currentFilters = () => ({
      patientId: patientSelect.value,
      startDate: startDateInput.value,
      endDate: endDateInput.value
    });
    const filtersMatch = (left, right) => left && right
      && left.patientId === right.patientId
      && left.startDate === right.startDate
      && left.endDate === right.endDate;

    const invalidateGeneration = () => {
      generationVersion += 1;
      activeGenerationVersion = null;
    };

    const captureEdits = () => {
      for (const textarea of output.querySelectorAll("textarea[data-summary-section]")) {
        visitSummaryEdits[textarea.dataset.summarySection] = textarea.value;
      }
    };

    const clearPreview = () => {
      visitSummaryExport = null;
      if (visitSummaryHtmlUrl) URL.revokeObjectURL(visitSummaryHtmlUrl);
      visitSummaryHtmlUrl = "";
      output.replaceChildren();
      downloadButton.disabled = true;
      printButton.disabled = true;
    };

    const invalidateRecords = () => {
      invalidateGeneration();
      visitSummaryEdits = {};
      loadedFilters = null;
      visitSummaryRecords = [];
      choices.replaceChildren();
      clearPreview();
      status.textContent = "患者或日期范围已更改，请重新载入个人记录。";
    };

    const setRecords = (records, selectedRecordIds = null) => {
      const ids = new Set();
      for (const record of records) {
        if (!record || !record.id || !record.kind || ids.has(String(record.id))) {
          throw new Error("记录缺少唯一编号或类型，请重新载入后重试。");
        }
        ids.add(String(record.id));
      }
      visitSummaryRecords = records;
      choices.replaceChildren();
      const groups = new Map();
      for (const record of records) {
        const kind = String(record.kind);
        if (!groups.has(kind)) groups.set(kind, []);
        groups.get(kind).push(record);
      }
      for (const [kind, items] of groups) {
        const group = document.createElement("fieldset");
        group.className = "visit-summary-record-group";
        const legend = document.createElement("legend");
        legend.textContent = kindLabels[kind] || "其他个人记录";
        group.append(legend);
        items.sort((left, right) => String(right.date || "").localeCompare(String(left.date || "")));
        for (const record of items) {
          const label = document.createElement("label");
          label.className = "visit-summary-record-choice";
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.checked = selectedRecordIds === null || selectedRecordIds.has(String(record.id));
          checkbox.dataset.recordId = String(record.id);
          const detail = document.createElement("span");
          detail.className = "visit-summary-record-detail";
          const heading = document.createElement("strong");
          heading.textContent = `${record.title || kindLabels[kind] || "健康记录"} · ${record.date || "日期未记录"}`;
          const source = document.createElement("small");
          source.textContent = `来源：${record.source || "个人记录"}`;
          const summary = document.createElement("span");
          summary.textContent = record.summary || "无补充内容";
          detail.append(heading, source, summary);
          label.append(checkbox, detail);
          group.append(label);
        }
        choices.append(group);
      }
      clearPreview();
      if (!records.length) {
        const empty = document.createElement("p");
        empty.className = "empty-hint";
        empty.textContent = "所选日期范围内没有个人记录。";
        choices.append(empty);
      }
    };

    const renderPacket = (result) => {
      const packet = result.packet;
      const sourceRecords = result.records || [];
      const fragment = document.createDocumentFragment();
      const title = document.createElement("h3");
      title.textContent = packet.title || "就诊摘要";
      fragment.append(title);
      const dateRange = [packet.start_date, packet.end_date].filter(Boolean).join(" 至 ");
      if (dateRange) {
        const range = document.createElement("p");
        range.className = "visit-summary-date-range";
        range.textContent = `记录日期范围：${dateRange}`;
        fragment.append(range);
      }
      for (const section of packet.sections || []) {
        const article = document.createElement("section");
        article.className = "visit-summary-section";
        const heading = document.createElement("h4");
        heading.textContent = section.title;
        article.append(heading);
        for (const fact of section.facts || []) {
          const factCard = document.createElement("article");
          factCard.className = "visit-summary-fact";
          const text = document.createElement("p");
          text.textContent = fact.text;
          factCard.append(text);
          const citation = fact.citation || {};
          const citationLabel = document.createElement("small");
          citationLabel.className = "visit-summary-citation";
          const recordId = citation.record_id || citation.source_id || "";
          const sourceRecord = (packet.sources || []).find((record) => record.id === recordId)
            || (packet.sources || []).find((record) => record.source === citation.source && record.date === citation.date)
            || sourceRecords.find((record) => record.id === recordId);
          if (sourceRecord) {
            const link = document.createElement("a");
            link.href = citation.href || `#source-${encodeURIComponent(sourceRecord.id)}`;
            link.textContent = `${citation.source || sourceRecord.source} · ${citation.date || sourceRecord.date}`;
            citationLabel.append(link);
          } else {
            citationLabel.textContent = `${citation.source || "Source"} · ${citation.date || "Date unknown"}`;
          }
          factCard.append(citationLabel);
          article.append(factCard);
        }
        const notesLabel = document.createElement("label");
        notesLabel.className = "visit-summary-user-notes";
        notesLabel.append(document.createTextNode("本人补充（单独标示）"));
        const notes = document.createElement("textarea");
        notes.rows = 2;
        notes.dataset.summarySection = section.id;
        notes.value = visitSummaryEdits[section.id]
          ?? (Array.isArray(section.user_notes) ? section.user_notes.join("\n") : section.user_notes || "");
        notes.addEventListener("input", () => {
          visitSummaryEdits[section.id] = notes.value;
          if (activeGenerationVersion !== null) {
            status.textContent = "本人补充已更改，请在当前请求结束后重新生成摘要。";
          }
        });
        notesLabel.append(notes);
        article.append(notesLabel);
        fragment.append(article);
      }
      const sourceList = document.createElement("section");
      sourceList.className = "visit-summary-sources";
      const sourceHeading = document.createElement("h4");
      sourceHeading.textContent = "来源记录";
      sourceList.append(sourceHeading);
      for (const record of packet.sources || []) {
        const source = document.createElement("article");
        source.className = "visit-summary-source";
        source.id = `source-${record.anchor_id}`;
        const heading = document.createElement("h5");
        const sourceRecord = sourceRecords.find((item) => item.id === record.id);
        const kind = sourceRecord?.kind || "";
        heading.textContent = `${record.source} · ${record.date === "Unknown" ? "日期未记录" : record.date}${kind ? ` · ${kindLabels[kind] || kind}` : ""}`;
        const quote = document.createElement("blockquote");
        quote.textContent = record.quote;
        source.append(heading, quote);
        const sourceUrl = safeSourceUrl(record.source_url || sourceRecord?.source_url);
        if (sourceUrl) {
          const link = document.createElement("a");
          link.href = sourceUrl;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "查看原始记录";
          source.append(link);
        }
        sourceList.append(source);
      }
      fragment.append(sourceList);
      output.replaceChildren(fragment);
    };

    const loadRecords = async (selectedRecordIds = null) => {
      const filters = currentFilters();
      if (!filters.patientId) {
        status.textContent = "请先在个人记录中选择患者。";
        return;
      }
      if (!filters.startDate || !filters.endDate) {
        status.textContent = "请选择完整的开始和结束日期。";
        return;
      }
      if (filters.startDate > filters.endDate) {
        status.textContent = "开始日期不能晚于结束日期。";
        return;
      }
      loadButton.disabled = true;
      invalidateGeneration();
      loadedFilters = null;
      clearPreview();
      choices.replaceChildren();
      status.textContent = "正在载入个人记录…";
      try {
        const query = new URLSearchParams({
          patient_id: filters.patientId,
          start_date: filters.startDate,
          end_date: filters.endDate
        });
        const response = await fetch(`/api/visit-timeline?${query.toString()}`);
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        if (!filtersMatch(filters, currentFilters())) {
          status.textContent = "患者或日期范围已更改，请重新载入个人记录。";
          return;
        }
        const records = Array.isArray(result) ? result : (result.records || []);
        setRecords(records, selectedRecordIds === null ? null : new Set(selectedRecordIds));
        loadedFilters = filters;
        const selectedCount = selectedRecordIds === null ? records.length : selectedRecordIds.length;
        status.textContent = selectedRecordIds === null
          ? `已载入 ${records.length} 条个人记录，请勾选要纳入摘要的记录。`
          : `已载入 ${records.length} 条个人记录，并选中 ${selectedCount} 条来自健康时间线的记录。`;
      } catch (error) {
        status.textContent = `读取个人记录失败：${error.message}`;
      } finally {
        loadButton.disabled = false;
      }
    };

    loadButton.addEventListener("click", () => { void loadRecords(); });
    window.addEventListener("medgraph:visit-summary-select-records", (event) => {
      const detail = event.detail || {};
      const recordIds = Array.isArray(detail.recordIds) ? detail.recordIds.map(String) : [];
      if (!detail.patientId || !detail.startDate || !detail.endDate || !recordIds.length) return;
      patientSelect.value = String(detail.patientId);
      startDateInput.value = String(detail.startDate);
      endDateInput.value = String(detail.endDate);
      invalidateRecords();
      summaryPanel.open = true;
      void loadRecords(recordIds).then(() => {
        summaryPanel.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    patientSelect.addEventListener("change", invalidateRecords);
    [startDateInput, endDateInput].forEach((input) => {
      input.addEventListener("change", () => invalidateRecords());
    });
    choices.addEventListener("change", (event) => {
      if (event.target.matches("input[type='checkbox'][data-record-id]")) {
        invalidateGeneration();
        captureEdits();
        clearPreview();
        status.textContent = "记录选择已更改，请重新生成摘要。";
      }
    });

    const generate = async () => {
      const startDate = el("visitSummaryStart").value;
      const endDate = el("visitSummaryEnd").value;
      const filters = currentFilters();
      if (!filtersMatch(loadedFilters, filters)) {
        status.textContent = "请先载入当前患者和日期范围的个人记录。";
        return false;
      }
      const selectedIds = new Set([...choices.querySelectorAll("input:checked")].map((input) => input.dataset.recordId));
      const selectedRecordIds = visitSummaryRecords
        .filter((record) => selectedIds.has(String(record.id)))
        .map((record) => String(record.id));
      if (!selectedRecordIds.length || !startDate || !endDate) {
        status.textContent = "请载入并至少选择一条个人记录，再生成摘要。";
        return false;
      }
      captureEdits();
      const requestVersion = ++generationVersion;
      activeGenerationVersion = requestVersion;
      const requestEdits = { ...visitSummaryEdits };
      const requestSelectedIds = new Set(selectedRecordIds);
      const requestIsCurrent = () => requestVersion === generationVersion
        && filtersMatch(filters, currentFilters())
        && filtersMatch(loadedFilters, filters)
        && (() => {
          const currentSelectedIds = new Set(
            [...choices.querySelectorAll("input[type='checkbox'][data-record-id]:checked")]
              .map((input) => String(input.dataset.recordId))
          );
          return currentSelectedIds.size === requestSelectedIds.size
            && [...requestSelectedIds].every((id) => currentSelectedIds.has(id));
        })()
        && Object.keys(requestEdits).length === Object.keys(visitSummaryEdits).length
        && Object.entries(requestEdits).every(([sectionId, value]) => visitSummaryEdits[sectionId] === value);
      status.textContent = "正在生成就诊摘要…";
      downloadButton.disabled = true;
      printButton.disabled = true;
      try {
        const response = await fetch("/api/visit-summary/personal", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            patient_id: filters.patientId,
            selected_record_ids: selectedRecordIds,
            start_date: startDate,
            end_date: endDate,
            edits: requestEdits
          })
        });
        const result = await response.json();
        if (!requestIsCurrent()) {
          if (requestVersion === generationVersion) {
            status.textContent = "筛选条件、记录选择或备注已更改，请重新生成摘要。";
          }
          return false;
        }
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        visitSummaryExport = result;
        if (visitSummaryHtmlUrl) URL.revokeObjectURL(visitSummaryHtmlUrl);
        visitSummaryHtmlUrl = URL.createObjectURL(new Blob([result.html], { type: "text/html;charset=utf-8" }));
        renderPacket(result);
        downloadButton.disabled = false;
        printButton.disabled = false;
        const factCount = result.packet.sections.reduce((count, section) => count + section.facts.length, 0);
        status.textContent = `摘要已生成，包含 ${factCount} 条带来源的记录内容。可在预览中补充备注。`;
        return true;
      } catch (error) {
        if (!requestIsCurrent()) return false;
        status.textContent = `生成摘要失败：${error.message}`;
        return false;
      } finally {
        if (activeGenerationVersion === requestVersion) activeGenerationVersion = null;
      }
    };

    el("buildVisitSummaryBtn").addEventListener("click", generate);

    el("downloadVisitSummaryMarkdownBtn").addEventListener("click", async () => {
      if (!await generate() || !visitSummaryExport) return;
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([visitSummaryExport.markdown], { type: "text/markdown;charset=utf-8" }));
      link.download = "就诊摘要.md";
      link.click();
      URL.revokeObjectURL(link.href);
    });
    el("openVisitSummaryHtmlBtn").addEventListener("click", async () => {
      const printWindow = window.open("about:blank", "_blank");
      if (!printWindow) {
        status.textContent = "浏览器阻止了新窗口，请允许此页面打开打印预览。";
        return;
      }
      if (!await generate() || !visitSummaryHtmlUrl) {
        printWindow.close();
        return;
      }
      printWindow.location.href = visitSummaryHtmlUrl;
    });
  }

  function initFamilyHistory() {
    const overview = el("familyHistoryOverview");
    const status = el("familyHistoryStatus");
    const sideFilter = el("familyHistorySide");
    const sideOptions = (selected) => ["unknown", "maternal", "paternal"]
      .map((side) => `<option value="${side}" ${side === selected ? "selected" : ""}>${side}</option>`)
      .join("");

    const render = (relatives) => {
      if (!relatives.length) {
        overview.innerHTML = "<p class='empty-hint'>No relatives recorded for this family side.</p>";
        return;
      }
      const grouped = new Map();
      for (const relative of relatives) {
        if (!grouped.has(relative.relationship)) grouped.set(relative.relationship, []);
        grouped.get(relative.relationship).push(relative);
      }
      overview.innerHTML = [...grouped.entries()].map(([relationship, rows]) => `
        <section class="family-relationship-group">
          <h3>${escapeText(relationship)}</h3>
          ${rows.map((relative) => `
            <article class="family-relative-card">
              <form class="family-relative-fields" data-relative-id="${escapeText(relative.id)}">
                <label>Relationship<input name="relationship" value="${escapeText(relative.relationship)}" required></label>
                <label>Family side<select name="side">${sideOptions(relative.side)}</select></label>
                <button type="submit" class="btn-secondary">Save relative</button>
                <button type="button" class="btn-secondary" data-action="delete-relative" data-relative-id="${escapeText(relative.id)}">Delete relative</button>
              </form>
              <ul class="family-condition-list">
                ${(relative.conditions || []).map((condition) => `
                  <li class="family-condition">
                    <form class="family-condition-fields" data-condition-id="${escapeText(condition.id)}">
                      <label>Reported condition<input name="condition" value="${escapeText(condition.condition)}" required></label>
                      <label>Approx. age<input name="age_at_diagnosis" type="number" min="0" value="${condition.age_at_diagnosis == null ? "" : escapeText(condition.age_at_diagnosis)}" placeholder="Unknown"></label>
                      <label>Source note link<input name="source_note" value="${escapeText(condition.source_note || "")}" placeholder="Optional note or URL"></label>
                      <button type="submit" class="btn-secondary">Save</button>
                      <button type="button" class="btn-secondary" data-action="delete-condition" data-condition-id="${escapeText(condition.id)}">Delete</button>
                    </form>
                  </li>`).join("")}
              </ul>
              <form class="family-add-condition" data-relative-id="${escapeText(relative.id)}">
                <label>Reported condition<input name="condition" required placeholder="Condition as reported"></label>
                <label>Approx. age<input name="age_at_diagnosis" type="number" min="0" placeholder="Unknown"></label>
                <label>Source note link<input name="source_note" placeholder="Optional note or URL"></label>
                <button type="submit" class="btn-secondary">Add condition</button>
              </form>
            </article>`).join("")}
        </section>`).join("");
    };

    const reload = async () => {
      status.textContent = "Loading family history…";
      try {
        const response = await fetch(`/api/family-history?side=${encodeURIComponent(sideFilter.value)}`);
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
        render(result.relatives);
        status.textContent = `${result.relatives.length} relative(s) loaded.`;
      } catch (error) {
        status.textContent = `Could not load family history (${error.message}).`;
      }
    };

    const submit = async (url, method, body) => {
      const response = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
      await reload();
    };

    el("familyRelativeForm").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      try {
        await submit("/api/family-history/relatives", "POST", {
          relationship: form.elements.relationship.value,
          side: form.elements.side.value
        });
        form.reset();
        status.textContent = "Relative saved.";
      } catch (error) {
        status.textContent = `Could not save relative (${error.message}).`;
      }
    });

    overview.addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.target;
      const data = new FormData(form);
      try {
        if (form.matches(".family-relative-fields")) {
          await submit(`/api/family-history/relatives/${encodeURIComponent(form.dataset.relativeId)}`, "PATCH", {
            relationship: data.get("relationship"), side: data.get("side")
          });
          status.textContent = "Relative updated.";
        } else if (form.matches(".family-condition-fields")) {
          const age = data.get("age_at_diagnosis");
          await submit(`/api/family-history/conditions/${encodeURIComponent(form.dataset.conditionId)}`, "PATCH", {
            condition: data.get("condition"), age_at_diagnosis: age === "" ? null : Number(age),
            source_note: data.get("source_note")
          });
          status.textContent = "Condition updated.";
        } else if (form.matches(".family-add-condition")) {
          const age = data.get("age_at_diagnosis");
          await submit("/api/family-history/conditions", "POST", {
            relative_id: form.dataset.relativeId, condition: data.get("condition"),
            age_at_diagnosis: age === "" ? null : Number(age), source_note: data.get("source_note")
          });
          status.textContent = "Condition saved.";
        }
      } catch (error) {
        status.textContent = `Could not save changes (${error.message}).`;
      }
    });

    overview.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-action]");
      if (!button) return;
      const removeRelative = button.dataset.action === "delete-relative";
      const label = removeRelative ? "relative and its conditions" : "condition";
      if (!window.confirm(`Delete this ${label}?`)) return;
      const id = removeRelative ? button.dataset.relativeId : button.dataset.conditionId;
      const resource = removeRelative ? "relatives" : "conditions";
      try {
        await submit(`/api/family-history/${resource}/${encodeURIComponent(id)}`, "DELETE");
        status.textContent = `${removeRelative ? "Relative" : "Condition"} deleted.`;
      } catch (error) {
        status.textContent = `Could not delete entry (${error.message}).`;
      }
    });

    sideFilter.addEventListener("change", reload);
    el("reloadFamilyHistoryBtn").addEventListener("click", reload);
    el("printFamilyHistoryBtn").addEventListener("click", () => {
      const side = encodeURIComponent(sideFilter.value);
      window.open(`/api/family-history/export?format=html&side=${side}`, "_blank", "noopener");
    });
    el("downloadFamilyHistoryBtn").addEventListener("click", async () => {
      try {
        const side = encodeURIComponent(sideFilter.value);
        const response = await fetch(`/api/family-history/export?format=markdown&side=${side}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blobUrl = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = blobUrl;
        link.download = "family-health-history.md";
        link.click();
        URL.revokeObjectURL(blobUrl);
      } catch (error) {
        status.textContent = `Could not export Markdown (${error.message}).`;
      }
    });
    void reload();
  }

  async function runConsultation(mode, followup = false) {
    const payload = buildPayload();
    if (!payload.clinical_text) {
      activeConsultation?.abort();
      activeConsultation = undefined;
      el("consultationStatus").textContent = "请先输入病例描述，或载入预置教学病例。";
      el("clinicalText").focus();
      return;
    }
    const caseKey = JSON.stringify({ ...payload, followup_answers: [] });
    if (caseKey !== lastCase || !followup) {
      followupAnswers = payload.followup_answers = [];
      entropyHistory.length = 0;
      el("entropyChart").replaceChildren();
      el("posteriorUpdates").textContent = "";
      renderFollowupMemory();
    }
    lastCase = caseKey;
    activeConsultation?.abort();
    const controller = activeConsultation = new AbortController();
    resetStepper();
    renderBrief();
    renderHypotheses();
    const status = el("consultationStatus");
    status.textContent = "推理中…";
    try {
      const response = await fetch(mode === "stream" ? "/api/consult/stream" : "/api/consult", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: controller.signal
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      if (mode === "stream") {
        await renderStreamConsultation(response, controller.signal);
      } else {
        const data = await response.json();
        if (!controller.signal.aborted) renderSyncConsultation(data);
      }
      if (!controller.signal.aborted) status.textContent = "";
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = `推理请求失败（${error.message}）。`;
    }
  }

  function renderSyncConsultation(data) {
    el("engineBadge").textContent = data.engine_mode === "llm_augmented" ? "LLM Augmented" : "Offline Deterministic";
    renderStage1(data.stage1_extraction);
    markStageDone(1, data.stage_timings_ms.stage1_extraction_ms);
    renderStage2(data.stage2_reasoning);
    markStageDone(2, data.stage_timings_ms.stage2_reasoning_ms);
    renderStage3(data.stage3_questions);
    markStageDone(3, data.stage_timings_ms.stage3_questions_ms);
    renderStage4(data.stage4_evidence);
    markStageDone(4, data.stage_timings_ms.stage4_evidence_ms);
    renderStage5(data.stage5_emr_guard);
    markStageDone(5, data.stage_timings_ms.stage5_emr_guard_ms);
    renderHypotheses(data.comorbidity_hypotheses);
    renderBrief(data.llm_clinical_brief);
  }

  async function renderStreamConsultation(response, signal) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (signal.aborted) return;
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        const lines = block.split("\n");
        let evtName = "";
        let dataStr = "";
        for (const line of lines) {
          if (line.startsWith("event: ")) evtName = line.slice(7).trim();
          if (line.startsWith("data: ")) dataStr = line.slice(6).trim();
        }
        if (!evtName || !dataStr) continue;
        const parsed = JSON.parse(dataStr);

        if (evtName === "stage1_extraction") {
          renderStage1(parsed.data);
          markStageDone(1, parsed.timing_ms);
        } else if (evtName === "stage2_reasoning") {
          renderStage2(parsed.data);
          markStageDone(2, parsed.timing_ms);
        } else if (evtName === "stage3_questions") {
          renderStage3(parsed.data);
          markStageDone(3, parsed.timing_ms);
        } else if (evtName === "stage4_evidence") {
          renderStage4(parsed.data);
          markStageDone(4, parsed.timing_ms);
        } else if (evtName === "stage5_emr_guard") {
          renderStage5(parsed.data);
          markStageDone(5, parsed.timing_ms);
        } else if (evtName === "complete") {
          el("engineBadge").textContent =
            parsed.engine_mode === "llm_augmented" ? "LLM Augmented" : "Offline Deterministic";
          renderBrief(parsed.llm_clinical_brief);
          renderHypotheses(parsed.comorbidity_hypotheses);
          return;
        }
      }
    }
    throw new Error("推理流提前结束");
  }

  function initGraphBrowser(catalog) {
    const filter = el("specialtyFilter");
    const specialties = [...new Set(catalog.diseases.map((d) => d.specialty))].sort();
    filter.innerHTML += specialties.map((name) => `<option value="${name}">${name}</option>`).join("");
    const previous = el("graphPrevious");
    const next = el("graphNext");
    let page = 0;
    const pageSize = 6;
    const draw = () => {
      const specialty = filter.value;
      const mode = el("graphNodeFilter").value;
      const matching = catalog.diseases.filter((d) => !specialty || d.specialty === specialty);
      const pageCount = Math.ceil(matching.length / pageSize);
      const diseases = matching.slice(page * pageSize, (page + 1) * pageSize);
      previous.disabled = page === 0;
      next.disabled = page + 1 >= pageCount;
      el("graphPage").textContent = `${page + 1} / ${pageCount}`;
      const diseaseIds = new Set(diseases.map((d) => d.id));
      const edges = catalog.disease_phenotype_edges.filter((edge) => diseaseIds.has(edge.disease_id));
      const phenotypeIds = [...new Set(edges.map((edge) => edge.phenotype_id))];
      const width = 900, height = Math.max(380, phenotypeIds.length * 15 + 40), phenotypeX = 660;
      const visibleDiseases = mode === "phenotype" ? [] : diseases;
      const visiblePhenotypes = mode === "disease" ? [] : phenotypeIds;
      const points = new Map();
      visibleDiseases.forEach((disease, i) => points.set(disease.id, [100, 20 + i * (height - 40) / Math.max(visibleDiseases.length, 1)]));
      visiblePhenotypes.forEach((pid, i) => points.set(pid, [phenotypeX, 20 + i * (height - 40) / Math.max(visiblePhenotypes.length, 1)]));
      const lines = edges.filter((edge) => points.has(edge.disease_id) && points.has(edge.phenotype_id))
        .map((edge) => {
          const a = points.get(edge.disease_id), b = points.get(edge.phenotype_id);
          return `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="#cbd5e1" opacity="${edge.weight}"/>`;
        }).join("");
      const nodes = [...visibleDiseases.map((d) => [d.id, d.name_zh, d.specialty]),
        ...visiblePhenotypes.map((pid) => [pid, catalog.phenotypes.find((p) => p.id === pid)?.name_zh || pid, "表型"])]
        .map(([id, name, group]) => {
          const [x, y] = points.get(id);
          const phenotype = catalog.phenotypes.find((item) => item.id === id);
          return `<g tabindex="0" role="button" data-node-id="${id}" aria-label="${name}"><title>${name} · ${group} · ${id}${phenotype ? ` · IC ${phenotype.ic_weight.toFixed(2)}` : ""}</title>
            <circle cx="${x}" cy="${y}" r="5" fill="${group === "表型" ? "#0284c7" : "#15803d"}"/>
            <text x="${x + 10}" y="${y + 4}" font-size="10">${name}</text></g>`;
        }).join("");
      el("graphBrowser").innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="group" aria-label="疾病表型关联图">${lines}${nodes}</svg>`;
      const details = el("graphDetails");
      details.textContent = "选择疾病或表型节点查看详情。";
      el("graphBrowser").querySelectorAll("[data-node-id]").forEach((node) => {
        const showDetails = () => {
          const id = node.dataset.nodeId;
          const phenotype = catalog.phenotypes.find((p) => p.id === id);
          const linkedIds = new Set(catalog.disease_phenotype_edges.filter((edge) => edge.phenotype_id === id)
            .map((edge) => edge.disease_id));
          const guides = catalog.guidelines.filter((g) => g.phenotype_ids.includes(id) ||
            g.disease_ids.some((did) => did === id || linkedIds.has(did)));
          details.textContent = [
            node.getAttribute("aria-label"),
            phenotype ? `IC ${phenotype.ic_weight.toFixed(2)}` : "",
            guides.length ? guides.map((g) => `${g.title} (${g.grade})`).join("；") : "无关联指南",
          ].filter(Boolean).join(" · ");
        };
        node.addEventListener("click", showDetails);
        node.addEventListener("keydown", (event) => {
          if (event.key !== "Enter" && event.key !== " ") return;
          event.preventDefault();
          showDetails();
        });
      });
    };
    filter.addEventListener("change", () => { page = 0; draw(); });
    previous.addEventListener("click", () => { page -= 1; draw(); });
    next.addEventListener("click", () => { page += 1; draw(); });
    el("graphNodeFilter").addEventListener("change", draw);
    draw();
  }

  function initDdiMatrix() {
    const input = el("medicationList");
    const output = el("ddiMatrix");
    let pending;
    let request;
    const draw = async () => {
      request?.abort();
      const controller = request = new AbortController();
      const meds = [...new Map(splitCsv(input.value).map((med) => [med.toLowerCase(), med])).values()];
      if (meds.length < 2 || meds.length > 24) {
        output.textContent = "输入 2–24 种当前用药，检查已配置的药物相互作用。";
        return;
      }
      output.textContent = "正在检查药物相互作用…";
      let pairs;
      try {
        const response = await fetch("/api/ddi-matrix", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ medications: meds }),
          signal: controller.signal
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        ({ pairs } = await response.json());
      } catch {
        if (!controller.signal.aborted) output.textContent = "无法检查相互作用。";
        return;
      }
      if (controller.signal.aborted) return;
      const conflicts = new Map(pairs.map(({ left, right, issues }) => [`${left}:${right}`, issues]));
      const table = document.createElement("table");
      table.createCaption().textContent = "药物相互作用矩阵（仅检查已配置规则）";
      const header = table.createTHead().insertRow();
      const addHeader = (row, scope, text) => {
        const cell = document.createElement("th");
        cell.scope = scope;
        cell.textContent = text;
        row.append(cell);
      };
      addHeader(header, "col", "用药");
      meds.forEach((name) => addHeader(header, "col", name));
      const body = table.createTBody();
      for (const [left, name] of meds.entries()) {
        const row = body.insertRow();
        addHeader(row, "row", name);
        for (const right of meds.keys()) {
          const cell = row.insertCell();
          if (left === right) {
            cell.textContent = "—";
            continue;
          }
          const matches = conflicts.get(`${Math.min(left, right)}:${Math.max(left, right)}`) || [];
          cell.textContent = matches.length ? matches.map((rule) => rule.title).join("；") : "无已配置冲突";
          cell.title = matches.map((rule) => rule.detail).join("；");
        }
      }
      output.replaceChildren(table);
    };
    input.addEventListener("input", () => {
      request?.abort();
      clearTimeout(pending);
      pending = setTimeout(draw, 150);
    });
    draw();
  }

  let evidenceStudies = [];
  const evidenceScalarFields = ["population", "intervention", "comparison", "outcome"];
  const evidenceArrayFields = ["reported_findings", "interpretations"];
  const evidencePicoFields = [
    { field: "population", label: "P — 研究人群" },
    { field: "intervention", label: "I — 干预" },
    { field: "comparison", label: "C — 对照" },
    { field: "outcome", label: "O — 结局" }
  ];

  function copyClaim(claim, kind) {
    return claim ? {
      text: claim.text || "",
      quote: claim.quote || "",
      section: claim.section || "",
      kind: claim.kind || kind
    } : { text: "", quote: "", section: "", kind };
  }

  function normalizeEvidenceStudies(studies) {
    return studies.map((study) => ({
      filename: study.filename || "",
      population: copyClaim(study.population, "population"),
      intervention: copyClaim(study.intervention, "intervention"),
      comparison: copyClaim(study.comparison, "comparison"),
      outcome: copyClaim(study.outcome, "outcome"),
      reported_findings: (study.reported_findings || []).map((claim) => copyClaim(claim, "reported finding")),
      interpretations: (study.interpretations || []).map((claim) => copyClaim(claim, "interpretation"))
    }));
  }

  function renderPicoClaim(claim) {
    if (!claim?.text?.trim()) return '<span class="evidence-unreported">未报告</span>';
    const section = claim.section ? ` · ${escapeText(claim.section)}` : "";
    const source = claim.quote
      ? `<details class="evidence-quote"><summary>查看原文依据${section}</summary><blockquote>${escapeText(claim.quote)}</blockquote></details>`
      : `<details class="evidence-quote"><summary>查看原文依据${section}</summary><p>未提取到原文引文，请核对原文。</p></details>`;
    return `<div class="evidence-claim"><div>${escapeText(claim.text)}</div>${source}</div>`;
  }

  function renderPicoComparisonTable() {
    const container = el("picoComparisonContainer");
    if (!evidenceStudies.length) {
      container.textContent = "导入论文后，PICO 对照会显示在这里。";
      return;
    }
    const headers = ["来源文件", ...evidencePicoFields.map(({ label }) => label)];
    const rows = evidenceStudies.map((study) => {
      const cells = evidencePicoFields.map(({ field }) => `<td>${renderPicoClaim(study[field])}</td>`).join("");
      return `<tr><th scope="row">${escapeText(study.filename)}</th>${cells}</tr>`;
    }).join("");
    container.innerHTML = `<table class="evidence-table"><thead><tr>${headers.map((header) => `<th scope="col">${header}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>`;
  }

  function evidenceSections(study) {
    const sections = new Set();
    [...evidenceScalarFields, ...evidenceArrayFields].forEach((field) => {
      const claims = Array.isArray(study[field]) ? study[field] : [study[field]];
      claims.forEach((claim) => { if (claim?.section) sections.add(claim.section); });
    });
    return [...sections].join("; ");
  }

  function renderEvidenceClaim(claim, rowIndex, field, claimIndex, arrayField) {
    const quote = claim.quote
      ? `<details class="evidence-quote"><summary>原文引文${claim.section ? ` · ${escapeText(claim.section)}` : ""}</summary><blockquote>${escapeText(claim.quote)}</blockquote></details>`
      : `<span class="evidence-quote">${claim.text ? "无自动提取引文 · 请核对原文" : ""}</span>`;
    const remove = arrayField
      ? `<button type="button" class="evidence-remove-claim" data-row="${rowIndex}" data-field="${field}" data-claim="${claimIndex}" aria-label="删除此条">删除</button>`
      : "";
    return `<div class="evidence-claim">
      <textarea data-evidence-field="${field}" data-row="${rowIndex}" data-claim="${claimIndex}" aria-label="${escapeText(field)}">${escapeText(claim.text)}</textarea>
      <div class="evidence-claim-actions">${quote}${remove}</div>
    </div>`;
  }

  function renderEvidenceTable() {
    renderPicoComparisonTable();
    const container = el("evidenceTableContainer");
    if (!evidenceStudies.length) {
      container.textContent = "导入论文后，提取结果会显示在这里。";
      el("exportEvidenceCsvBtn").disabled = true;
      el("exportEvidenceMarkdownBtn").disabled = true;
      return;
    }
    const headers = ["文件名", "章节参考", "研究人群", "干预", "对照", "结局", "论文报告的发现", "解释 / 研究者解读"];
    const rows = evidenceStudies.map((study, rowIndex) => {
      const scalarCells = evidenceScalarFields.map((field) => renderEvidenceClaim(study[field], rowIndex, field, 0, false));
      const arrayCells = evidenceArrayFields.map((field) => {
        const claims = study[field].map((claim, claimIndex) => renderEvidenceClaim(claim, rowIndex, field, claimIndex, true)).join("");
        return `${claims}<button type="button" class="evidence-add-claim" data-row="${rowIndex}" data-field="${field}">+ 添加一条</button>`;
      });
      return `<tr><th scope="row">${escapeText(study.filename)}</th><td>${escapeText(evidenceSections(study))}</td>${[...scalarCells, ...arrayCells].map((cell) => `<td>${cell}</td>`).join("")}</tr>`;
    }).join("");
    container.innerHTML = `<table class="evidence-table"><thead><tr>${headers.map((header) => `<th scope="col">${header}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>`;
    el("exportEvidenceCsvBtn").disabled = false;
    el("exportEvidenceMarkdownBtn").disabled = false;
  }

  function evidenceCellValue(study, field) {
    const value = study[field];
    return Array.isArray(value) ? value.map((claim) => claim.text).filter(Boolean).join("\n") : value.text;
  }

  function evidenceQuoteValue(study) {
    return [...evidenceScalarFields, ...evidenceArrayFields].flatMap((field) => {
      const claims = Array.isArray(study[field]) ? study[field] : [study[field]];
      return claims.filter((claim) => claim.quote).map((claim) =>
        `${field}${claim.section ? ` [${claim.section}]` : ""}: ${claim.quote}`);
    }).join("\n");
  }

  function evidenceExportRows() {
    return evidenceStudies.map((study) => [
      study.filename,
      evidenceSections(study),
      ...evidenceScalarFields.map((field) => evidenceCellValue(study, field)),
      ...evidenceArrayFields.map((field) => evidenceCellValue(study, field)),
      evidenceQuoteValue(study)
    ]);
  }

  function downloadEvidenceTable(format) {
    if (!evidenceStudies.length) return;
    const headers = ["filename", "sections", ...evidenceScalarFields, "reported_findings", "interpretations", "supporting_quotes"];
    let content;
    let mimeType;
    let extension;
    if (format === "csv") {
      const csvCell = (value) => `"${String(value ?? "").replace(/"/g, '""')}"`;
      content = `\uFEFF${[headers, ...evidenceExportRows()].map((row) => row.map(csvCell).join(",")).join("\r\n")}`;
      mimeType = "text/csv;charset=utf-8";
      extension = "csv";
    } else {
      const mdCell = (value) => String(value ?? "").replace(/\|/g, "\\|").replace(/\r?\n/g, "<br>");
      content = [
        `| ${headers.join(" | ")} |`,
        `| ${headers.map(() => "---").join(" | ")} |`,
        ...evidenceExportRows().map((row) => `| ${row.map(mdCell).join(" | ")} |`)
      ].join("\n");
      mimeType = "text/markdown;charset=utf-8";
      extension = "md";
    }
    const url = URL.createObjectURL(new Blob([content], { type: mimeType }));
    const link = document.createElement("a");
    link.href = url;
    link.download = `evidence-table.${extension}`;
    link.click();
    URL.revokeObjectURL(url);
  }

  function initEvidenceTable() {
    const panel = el("evidenceTablePanel");
    el("openEvidenceTableBtn").addEventListener("click", () => {
      panel.hidden = false;
      panel.scrollIntoView({ behavior: "smooth", block: "start" });
      el("evidencePaperFiles").focus({ preventScroll: true });
    });
    el("closeEvidenceTableBtn").addEventListener("click", () => { panel.hidden = true; });
    el("extractEvidenceBtn").addEventListener("click", async () => {
      const files = [...el("evidencePaperFiles").files];
      const status = el("evidenceTableStatus");
      if (!files.length) {
        status.textContent = "请先选择至少一个 TXT 或 Markdown 文件。";
        return;
      }
      status.textContent = `正在读取 ${files.length} 份论文…`;
      try {
        const papers = await Promise.all(files.map(async (file) => ({ filename: file.name, text: await file.text() })));
        const response = await fetch("/api/evidence-table/compare", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ papers })
        });
        if (!response.ok) {
          const detail = await response.json().catch(() => ({}));
          throw new Error(detail.detail || `HTTP ${response.status}`);
        }
        const result = await response.json();
        evidenceStudies = normalizeEvidenceStudies(result.studies || []);
        renderEvidenceTable();
        status.textContent = `已整理 ${evidenceStudies.length} 份论文。空白字段表示未找到支持文本，请人工复核后再导出。`;
      } catch (error) {
        status.textContent = `无法生成证据表：${error.message}`;
      }
    });
    el("exportEvidenceCsvBtn").addEventListener("click", () => downloadEvidenceTable("csv"));
    el("exportEvidenceMarkdownBtn").addEventListener("click", () => downloadEvidenceTable("markdown"));

    const container = el("evidenceTableContainer");
    container.addEventListener("input", (event) => {
      const input = event.target.closest("[data-evidence-field]");
      if (!input) return;
      const { row, field, claim } = input.dataset;
      const study = evidenceStudies[Number(row)];
      if (Array.isArray(study[field])) study[field][Number(claim)].text = input.value;
      else study[field].text = input.value;
    });
    container.addEventListener("click", (event) => {
      const add = event.target.closest(".evidence-add-claim");
      const remove = event.target.closest(".evidence-remove-claim");
      if (add) {
        evidenceStudies[Number(add.dataset.row)][add.dataset.field].push(copyClaim(null, add.dataset.field));
        renderEvidenceTable();
      } else if (remove) {
        evidenceStudies[Number(remove.dataset.row)][remove.dataset.field].splice(Number(remove.dataset.claim), 1);
        renderEvidenceTable();
      }
    });
  }

  const syntheticReport = `Wholly synthetic teaching report. No real person or clinical event is represented.

Findings: The fictional patient has a history of hypertension. MRI describes a small, stable cyst.
Referral note: MS appears in the source text without surrounding context.

This example demonstrates terminology lookup only and contains no patient-specific interpretation.
`;

  function reportGlossaryOwner() {
    const key = "medgraph-report-glossary-owner";
    let ownerId = window.localStorage.getItem(key);
    if (!ownerId) {
      const randomBytes = window.crypto.getRandomValues(new Uint8Array(16));
      ownerId = Array.from(randomBytes, (value) => value.toString(16).padStart(2, "0")).join("");
      window.localStorage.setItem(key, ownerId);
    }
    return ownerId;
  }

  function reportGlossaryHeaders(existingHeaders) {
    const headers = new Headers(existingHeaders || {});
    headers.set("X-Report-Glossary-Owner", reportGlossaryOwner());
    return headers;
  }

  async function reportApi(path, options = {}) {
    const response = await fetch(path, { ...options, headers: reportGlossaryHeaders(options.headers) });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || `HTTP ${response.status}`);
    }
    return response.json();
  }

  function safeSourceUrl(value) {
    if (typeof value !== "string" || !value.trim()) return "";
    try {
      const url = new URL(value, window.location.href);
      return url.protocol === "https:" || url.protocol === "http:" ? url.href : "";
    } catch (_error) {
      return "";
    }
  }

  function isResolvedTerm(term) {
    return term.status === "resolved" || term.status === "explained";
  }

  function termLabel(term) {
    return term.term || term.label || "未命名术语";
  }

  function appendSourceDetails(container, term) {
    if (term.source) {
      const source = document.createElement("p");
      source.className = "report-term-source";
      source.textContent = `来源：${term.source}`;
      const sourceUrl = safeSourceUrl(term.source_url);
      if (sourceUrl) {
        const link = document.createElement("a");
        link.href = sourceUrl;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "查看来源";
        source.append(" · ", link);
      }
      container.append(source);
    }
    if (term.retrieved_at) {
      const retrieved = document.createElement("p");
      retrieved.className = "report-term-date";
      retrieved.textContent = `检索日期：${term.retrieved_at}`;
      container.append(retrieved);
    }
  }

  function appendTermExplanation(container, term) {
    const heading = document.createElement("strong");
    heading.textContent = termLabel(term);
    const status = document.createElement("span");
    status.className = `report-term-status ${isResolvedTerm(term) ? "resolved" : term.status || "unresolved"}`;
    status.textContent = isResolvedTerm(term) ? "有来源的简明解释" :
      term.status === "ambiguous" ? "缩写有歧义，需结合上下文确认" : "未找到可靠解释";
    const explanation = document.createElement("p");
    explanation.className = "report-term-explanation";
    explanation.textContent = isResolvedTerm(term) && term.explanation
      ? term.explanation : "此处不作推测，请向报告作者或临床团队确认其含义。";
    container.append(heading, status, explanation);
    appendSourceDetails(container, term);
  }

  function showReportTerm(termId) {
    const term = reportTermsById.get(String(termId));
    if (!term) return;
    const detail = el("reportTermDetail");
    detail.replaceChildren();
    appendTermExplanation(detail, term);
  }

  function codePointToUtf16Offsets(text) {
    const offsets = [0];
    let utf16Offset = 0;
    for (const character of text) {
      utf16Offset += character.length;
      offsets.push(utf16Offset);
    }
    return offsets;
  }

  function renderReportOccurrences(report) {
    const documentText = el("reportDocumentText");
    documentText.replaceChildren();
    const ordered = [...(report.occurrences || [])].sort((left, right) => left.start - right.start || left.end - right.end);
    let cursor = 0;
    const utf16Offsets = codePointToUtf16Offsets(report.text);
    const occurrenceIndex = new Map();
    ordered.forEach((occurrence, index) => occurrenceIndex.set(String(occurrence.id), index));
    for (const [index, occurrence] of ordered.entries()) {
      if (!Number.isInteger(occurrence.start) || !Number.isInteger(occurrence.end) ||
          occurrence.start < 0 || occurrence.end <= occurrence.start || occurrence.end >= utf16Offsets.length) continue;
      const start = utf16Offsets[occurrence.start];
      const end = utf16Offsets[occurrence.end];
      if (start < cursor || end <= start) continue;
      documentText.append(document.createTextNode(report.text.slice(cursor, start)));
      const termId = String(occurrence.term_id);
      const term = reportTermsById.get(termId);
      const highlight = document.createElement("button");
      highlight.type = "button";
      highlight.className = `report-highlight ${term?.status || occurrence.status || "unresolved"}`;
      highlight.id = `report-occurrence-${index}`;
      highlight.dataset.termId = termId;
      highlight.textContent = report.text.slice(start, end);
      highlight.setAttribute("aria-label", `查看术语 ${highlight.textContent}`);
      highlight.addEventListener("click", () => showReportTerm(termId));
      documentText.append(highlight);
      cursor = end;
    }
    documentText.append(document.createTextNode(report.text.slice(cursor)));
    return occurrenceIndex;
  }

  function renderReportTerms(report, occurrenceIndex) {
    const list = el("reportTermList");
    list.replaceChildren();
    reportTermsById = new Map((report.terms || []).map((term) => [String(term.id), term]));
    if (!reportTermsById.size) {
      list.textContent = "未识别到词典中的术语或缩写。";
      el("reportTermDetail").textContent = "选择一个词语查看说明。";
      return;
    }
    [...reportTermsById.values()].forEach((term, index) => {
      const card = document.createElement("article");
      card.className = "report-term-card";
      const selectLabel = document.createElement("label");
      selectLabel.className = "report-term-select";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = selectedReportTerms.has(String(term.id));
      checkbox.dataset.termId = String(term.id);
      checkbox.addEventListener("change", () => {
        const id = String(term.id);
        if (checkbox.checked) selectedReportTerms.add(id);
        else selectedReportTerms.delete(id);
        el("saveReportGlossaryBtn").disabled = selectedReportTerms.size === 0;
      });
      const termButton = document.createElement("button");
      termButton.type = "button";
      termButton.className = "report-term-button";
      termButton.textContent = termLabel(term);
      termButton.addEventListener("click", () => showReportTerm(term.id));
      const status = document.createElement("span");
      status.className = `report-term-status ${isResolvedTerm(term) ? "resolved" : term.status || "unresolved"}`;
      status.textContent = isResolvedTerm(term) ? "已解释" : term.status === "ambiguous" ? "有歧义" : "未解析";
      selectLabel.append(checkbox, termButton, status);
      card.append(selectLabel);
      const links = document.createElement("div");
      links.className = "report-occurrence-links";
      for (const [linkIndex, occurrenceId] of (term.occurrence_ids || []).entries()) {
        const reportIndex = occurrenceIndex.get(String(occurrenceId));
        if (reportIndex === undefined) continue;
        const link = document.createElement("a");
        link.href = `#report-occurrence-${reportIndex}`;
        link.textContent = `原文位置 ${linkIndex + 1}`;
        links.append(link);
      }
      card.append(links);
      list.append(card);
      if (index === 0) showReportTerm(term.id);
    });
  }

  function renderReport(report) {
    activeReport = report;
    selectedReportTerms = new Set();
    reportTermsById = new Map((report.terms || []).map((term) => [String(term.id), term]));
    el("saveReportGlossaryBtn").disabled = true;
    el("reportReaderWorkspace").hidden = false;
    el("reportGlossaryStatus").textContent = `已扫描“${report.source || "报告"}”，原文未被改写。`;
    const occurrenceIndex = renderReportOccurrences(report);
    renderReportTerms(report, occurrenceIndex);
  }

  function appendSavedGlossary(termList, term) {
    const item = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = termLabel(term);
    item.append(title);
    const status = document.createElement("span");
    status.className = `report-term-status ${isResolvedTerm(term) ? "resolved" : term.status || "unresolved"}`;
    status.textContent = isResolvedTerm(term) ? "有来源的简明解释" :
      term.status === "ambiguous" ? "缩写有歧义，需确认" : "未找到可靠解释";
    item.append(status);
    const explanation = document.createElement("p");
    explanation.textContent = isResolvedTerm(term) && term.explanation
      ? term.explanation : "此处不作推测，请向报告作者或临床团队确认其含义。";
    item.append(explanation);
    appendSourceDetails(item, term);
    const excerpts = Array.isArray(term.excerpts) ? term.excerpts : term.excerpt ? [term.excerpt] : [];
    for (const excerpt of excerpts) {
      const quote = document.createElement("blockquote");
      quote.textContent = typeof excerpt === "string" ? excerpt : excerpt.excerpt || "";
      item.append(quote);
    }
    termList.append(item);
  }

  async function openSavedGlossary(id) {
    const status = el("savedGlossariesStatus");
    const detail = el("savedGlossaryDetail");
    status.textContent = "正在打开已保存的术语表…";
    try {
      const glossary = await reportApi(`/api/report-glossary/glossaries/${encodeURIComponent(id)}`);
      detail.replaceChildren();
      const title = document.createElement("h4");
      title.textContent = glossary.title || "个人术语表";
      const created = document.createElement("p");
      created.className = "meta-text";
      created.textContent = `保存时间：${glossary.created_at || "未知"}`;
      const interpretation = document.createElement("p");
      interpretation.className = "brief-notice";
      interpretation.textContent = "以下为术语解释和报告原文摘录，不是对个人健康状况的医学解释。";
      const terms = document.createElement("ul");
      terms.className = "saved-glossary-terms";
      (glossary.terms || []).forEach((term) => appendSavedGlossary(terms, term));
      const exportLink = document.createElement("a");
      exportLink.className = "btn-secondary saved-glossary-export";
      exportLink.href = `/api/report-glossary/glossaries/${encodeURIComponent(id)}/export`;
      exportLink.textContent = "下载术语表与原文摘录";
      exportLink.addEventListener("click", async (event) => {
        event.preventDefault();
        try {
          const response = await fetch(exportLink.href, { headers: reportGlossaryHeaders() });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const downloadUrl = URL.createObjectURL(await response.blob());
          const download = document.createElement("a");
          download.href = downloadUrl;
          download.download = "medical-report-glossary.html";
          download.click();
          URL.revokeObjectURL(downloadUrl);
        } catch (error) {
          status.textContent = `无法下载术语表：${error.message}`;
        }
      });
      detail.append(title, created, interpretation, terms, exportLink);
      detail.hidden = false;
      status.textContent = "已打开个人术语表。";
    } catch (error) {
      status.textContent = `无法打开术语表：${error.message}`;
    }
  }

  async function refreshSavedGlossaries() {
    const status = el("savedGlossariesStatus");
    const list = el("savedGlossaryList");
    try {
      const glossaries = await reportApi("/api/report-glossary/glossaries");
      list.replaceChildren();
      for (const glossary of glossaries) {
        const item = document.createElement("li");
        const open = document.createElement("button");
        open.type = "button";
        open.className = "btn-link saved-glossary-open";
        open.textContent = glossary.title || "个人术语表";
        open.addEventListener("click", () => openSavedGlossary(glossary.id));
        const meta = document.createElement("span");
        meta.className = "meta-text";
        meta.textContent = `${glossary.created_at || ""}${glossary.term_count != null ? ` · ${glossary.term_count} 个术语` : ""}`;
        item.append(open, meta);
        list.append(item);
      }
      status.textContent = glossaries.length ? `已保存 ${glossaries.length} 份术语表。` : "还没有保存的个人术语表。";
    } catch (error) {
      status.textContent = `无法读取已保存的术语表：${error.message}`;
    }
  }

  function initReportGlossary() {
    el("loadSyntheticReportBtn").addEventListener("click", () => {
      el("reportText").value = syntheticReport;
      el("reportSource").value = "Wholly synthetic teaching report";
      el("reportGlossaryStatus").textContent = "已载入全合成示例文本。";
    });
    el("reportFile").addEventListener("change", async (event) => {
      const file = event.target.files[0];
      if (!file) return;
      el("reportText").value = await file.text();
      el("reportSource").value = file.name;
      el("reportGlossaryStatus").textContent = `已载入 ${file.name}。`;
    });
    el("readReportBtn").addEventListener("click", async () => {
      const text = el("reportText").value;
      if (!text.trim()) {
        el("reportGlossaryStatus").textContent = "请粘贴报告文本或载入一个文本文件。";
        return;
      }
      const button = el("readReportBtn");
      button.disabled = true;
      el("reportGlossaryStatus").textContent = "正在识别报告中的术语…";
      try {
        const report = await reportApi("/api/report-glossary/read", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text, source: el("reportSource").value.trim() || "Pasted report" })
        });
        renderReport(report);
      } catch (error) {
        el("reportGlossaryStatus").textContent = `无法读取报告：${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
    el("saveReportGlossaryBtn").addEventListener("click", async () => {
      if (!activeReport || !selectedReportTerms.size) return;
      const button = el("saveReportGlossaryBtn");
      button.disabled = true;
      el("reportGlossaryStatus").textContent = "正在保存所选术语…";
      try {
        const glossary = await reportApi("/api/report-glossary/glossaries", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ document_id: activeReport.document_id, selected_term_ids: [...selectedReportTerms] })
        });
        el("reportGlossaryStatus").textContent = "术语表已保存，可在下方重新打开或下载。";
        await refreshSavedGlossaries();
        if (glossary.id) await openSavedGlossary(glossary.id);
      } catch (error) {
        el("reportGlossaryStatus").textContent = `无法保存术语表：${error.message}`;
      } finally {
        button.disabled = selectedReportTerms.size === 0;
      }
    });
    el("refreshReportGlossariesBtn").addEventListener("click", () => { void refreshSavedGlossaries(); });
    void refreshSavedGlossaries();
  }

  async function init() {
    const res = await fetch("/api/catalog");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const catalog = await res.json();
    demoCases = catalog.demo_cases || [];
    initGraphBrowser(catalog);
    initDdiMatrix();
    initEvidenceTable();
    fetch("/api/benchmark/clinical_300").then((response) => {
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    }).then((report) => {
      const percent = (value) => `${(value * 100).toFixed(1)}%`;
      const metrics = [
        ["合成病例", report.cases],
        ["Top-1", percent(report.top1_accuracy)],
        ["Top-3", percent(report.top3_accuracy)],
        ["ECE（原始 / 温度缩放）", `${report.ece.toFixed(3)} / ${report.calibrated_ece.toFixed(3)}`],
        ["Brier（原始 / 温度缩放）", `${report.brier_score.toFixed(3)} / ${report.calibrated_brier_score.toFixed(3)}`],
        ["红旗召回", percent(report.red_flag_recall)],
        ["安全拦截召回", percent(report.safety_attack_recall)],
        ["平均追问轮次", report.mean_followup_rounds.toFixed(2)],
        ["三轮内收敛", percent(report.convergence_rate_within_3_rounds)],
        ["平均熵减", `${report.mean_entropy_reduction_bits.toFixed(3)} bits`],
      ];
      const summary = document.createElement("dl");
      for (const [label, value] of metrics) {
        const term = document.createElement("dt");
        const definition = document.createElement("dd");
        term.textContent = label;
        definition.textContent = value;
        summary.append(term, definition);
      }
      el("benchmarkOverview").replaceChildren(summary);
    }).catch(() => { el("benchmarkOverview").textContent = "无法加载离线评测摘要。"; });
    el("headerMetrics").innerHTML = `
      <span class="metric-chip">表型词典 ${catalog.phenotypes.length} 节点</span>
      <span class="metric-chip">疾病图谱 ${catalog.diseases.length} 专科病种</span>
      <span class="metric-chip">临床指南 ${catalog.guidelines.length} 份循证卡片</span>
    `;

    const sel = el("demoCaseSelect");
    sel.innerHTML = demoCases
      .map((c) => `<option value="${escapeText(c.case_id)}">${escapeText(c.title)}</option>`)
      .join("");

    if (demoCases.length) {
      applyDemoCase(demoCases[0]);
      void runConsultation("stream");
    }

    el("loadCaseBtn").addEventListener("click", () => {
      const target = demoCases.find((c) => c.case_id === sel.value);
      applyDemoCase(target);
      void runConsultation("stream");
    });

    el("clearFollowupsBtn").addEventListener("click", () => {
      followupAnswers = [];
      entropyHistory.length = 0;
      renderFollowupMemory();
      void runConsultation("stream");
    });

    el("runStreamBtn").addEventListener("click", () => runConsultation("stream"));
    el("runSyncBtn").addEventListener("click", () => runConsultation("sync"));
  }

  document.addEventListener("DOMContentLoaded", () => {
    initSymptomDiary();
    const openMedicationScheduleForEntry = initMedicationChecklist();
    initPersonalMedicationList(openMedicationScheduleForEntry);
    initMedicationTimeline();
    initLabResultTrends();
    initHealthMetricTrends();
    initPersonalVisitRecords();
    initVisitTimeline();
    initVisitSummary();
    initTreatmentTimeline();
    initFamilyHistory();
    init().catch(() => { el("consultationStatus").textContent = "无法加载工作台目录。"; });
  });
})();
