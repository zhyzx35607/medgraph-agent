(function () {
  "use strict";

  let demoCases = [];
  let followupAnswers = [];
  const entropyHistory = [];
  let lastPosterior = "";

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
        current_medications: []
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
        return `<span class="tag ${cls}">${a.phenotype_id}: ${a.note || a.status}</span>`;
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
            `<span class="tag present ${p.is_red_flag_signal ? "red-signal" : ""}">+${p.name_zh} <small>${p.id}</small></span>`
        )
        .join("");
    }

    const exclEl = el("excludedPhenotypes");
    if (!s1.excluded_phenotypes.length) {
      exclEl.innerHTML = "<span class='empty-hint'>无显式阴性排除项</span>";
    } else {
      exclEl.innerHTML = s1.excluded_phenotypes
        .map((p) => `<span class="tag excluded">-${p.name_zh} <small>${p.id}</small></span>`)
        .join("");
    }
  }

  function renderStage2(s2) {
    window.lastReasoningCandidates = s2.candidates || [];
    const banner = el("redFlagBanner");
    if (s2.red_flag_alerts && s2.red_flag_alerts.length) {
      banner.hidden = false;
      banner.innerHTML = s2.red_flag_alerts
        .map(
          (rf) => `
          <div class="red-flag-title">🚨 红旗重症预警 [${rf.severity.toUpperCase()}] · ${rf.disease_name}（后验 ${(rf.posterior_probability * 100).toFixed(1)}%）</div>
          <div>${rf.reason}</div>
          <div><small><strong>立即建议评估：</strong>${rf.immediate_actions.join(" / ")}</small></div>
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
              <span class="disease-name">#${c.rank} ${c.name_zh} <small>(${c.icd10})</small></span>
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
    entropyHistory.push(s3.prior_entropy_bits);
    if (entropyHistory.length > 12) entropyHistory.shift();
    const posterior = (window.lastReasoningCandidates || []).map((c) =>
      `${c.name_zh} ${(c.posterior_probability * 100).toFixed(1)}%`).join(" · ");
    if (posterior && posterior !== lastPosterior) {
      lastPosterior = posterior;
      const node = el("posteriorUpdates");
      if (node) node.textContent = posterior;
    }
    const points = entropyHistory.map((value, index) =>
      `${16 + index * (608 / Math.max(entropyHistory.length - 1, 1))},${108 - Math.min(value, 7) * 14}`
    ).join(" ");
    el("entropyChart").innerHTML = `<polyline points="${points}" fill="none" stroke="#15803d" stroke-width="3"></polyline>
      <text x="8" y="15">H(D), bits</text>`;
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
            <span>${q.phenotype_id} · ${q.phenotype_name}</span>
            <span>ΔH = ${q.information_gain_bits.toFixed(4)} bits · 两步单位成本 ${q.two_step_cost_weighted_information_gain.toFixed(4)}</span>
          </div>
          <div class="q-text">${q.question_text}</div>
          <div class="q-rationale">${q.rationale}</div>
          <div class="q-options">
            ${q.options
              .map(
                (opt) =>
                  `<button type="button" class="q-opt-btn" data-pid="${q.phenotype_id}" data-status="${opt.status}" data-pname="${q.phenotype_name}">${opt.label} <small>(${opt.impact_hint})</small></button>`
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
        runStreamConsultation();
      });
    });
  }

  function renderStage4(s4) {
    const evEl = el("evidenceCards");
    if (!s4.evidence_cards || !s4.evidence_cards.length) {
      evEl.innerHTML = "<span class='empty-hint'>未检索到相关临床指南</span>";
      return;
    }
    evEl.innerHTML = s4.evidence_cards
      .map(
        (ev) => `
        <div class="ev-card">
          <div class="ev-top">
            <span class="ev-title">${ev.title}</span>
            <span class="ev-level">${ev.evidence_level} · ${ev.grade}</span>
          </div>
          <div class="ev-source">${ev.guideline_id} | ${ev.source} (${ev.year}) · 相关度 ${ev.total_score.toFixed(2)}</div>
          <div class="ev-body">
            <div><strong>要点：</strong>${ev.key_points}</div>
            <div><strong>鉴别：</strong>${ev.differential_pearls}</div>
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
            <div><strong>[${i.rule_id} · ${i.severity.toUpperCase()}] ${i.title}</strong></div>
            <div>${i.detail}</div>
            <div><em>建议：${i.recommendation}</em></div>
          </div>
        `
        )
        .join("");
    }

    el("reflectionNotes").innerHTML = (s5.reflection_notes || [])
      .map((n) => `<div>• ${n}</div>`)
      .join("");

    const emr = s5.structured_emr;
    el("structuredEmr").innerHTML = `
      <div class="emr-row"><strong>主诉：</strong>${emr.chief_complaint}</div>
      <div class="emr-row"><strong>基本与过敏史：</strong>${emr.past_and_allergy_history}</div>
      <div class="emr-row"><strong>初步诊断：</strong>${emr.preliminary_diagnosis.join("；") || "--"}</div>
      <div class="emr-row"><strong>鉴别诊断：</strong>${emr.differential_diagnosis.join("；") || "--"}</div>
      <div class="emr-row"><strong>推荐检查：</strong>${emr.recommended_workup.join("、") || "--"}</div>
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
  }

  async function runSyncConsultation() {
    const payload = buildPayload();
    if (!payload.clinical_text) return;
    resetStepper();
    const res = await fetch("/api/consult", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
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
  }

  async function runStreamConsultation() {
    const payload = buildPayload();
    if (!payload.clinical_text) return;
    resetStepper();
    el("llmBriefCard").hidden = true;

    const response = await fetch("/api/consult/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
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
          if (parsed.llm_clinical_brief) {
            el("llmBriefCard").hidden = false;
            el("llmBriefCard").innerHTML = `<strong>LLM 循证综述：</strong>${parsed.llm_clinical_brief}`;
          }
        }
      }
    }
  }

  function initGraphBrowser(catalog) {
    const filter = el("specialtyFilter");
    const specialties = [...new Set(catalog.diseases.map((d) => d.specialty))].sort();
    filter.innerHTML += specialties.map((name) => `<option value="${name}">${name}</option>`).join("");
    const draw = () => {
      const specialty = filter.value;
      const mode = el("graphNodeFilter").value;
      const diseases = catalog.diseases.filter((d) => !specialty || d.specialty === specialty).slice(0, 22);
      const diseaseIds = new Set(diseases.map((d) => d.id));
      const edges = catalog.disease_phenotype_edges.filter((edge) => diseaseIds.has(edge.disease_id));
      const phenotypeIds = [...new Set(edges.map((edge) => edge.phenotype_id))].slice(0, 48);
      const width = 900, height = 380, phenotypeX = 660;
      const visibleDiseases = mode === "phenotype" ? [] : diseases;
      const visiblePhenotypes = mode === "disease" ? [] : phenotypeIds;
      const points = new Map();
      visibleDiseases.forEach((disease, i) => points.set(disease.id, [100, 20 + i * 340 / Math.max(visibleDiseases.length, 1)]));
      visiblePhenotypes.forEach((pid, i) => points.set(pid, [phenotypeX, 20 + i * 340 / Math.max(visiblePhenotypes.length, 1)]));
      const lines = edges.filter((edge) => points.has(edge.disease_id) && points.has(edge.phenotype_id))
        .map((edge) => {
          const a = points.get(edge.disease_id), b = points.get(edge.phenotype_id);
          return `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" stroke="#cbd5e1" opacity="${edge.weight}"/>`;
        }).join("");
      const nodes = [...visibleDiseases.map((d) => [d.id, d.name_zh, d.specialty]),
        ...visiblePhenotypes.map((pid) => [pid, catalog.phenotypes.find((p) => p.id === pid)?.name_zh || pid, "表型"])]
        .map(([id, name, group]) => {
          const [x, y] = points.get(id);
          const tooltip = catalog.disease_phenotype_edges.find((edge) => edge.disease_id === id || edge.phenotype_id === id);
          return `<g tabindex="0" role="button" data-node-id="${id}" aria-label="${name}"><title>${name} · ${group} · ${id}${tooltip ? ` · IC ${(catalog.phenotypes.find((p) => p.id === id)?.ic_weight || tooltip.weight).toFixed(2)}` : ""}</title>
            <circle cx="${x}" cy="${y}" r="5" fill="${group === "表型" ? "#0284c7" : "#15803d"}"/>
            <text x="${x + 10}" y="${y + 4}" font-size="10">${name}</text></g>`;
        }).join("");
      el("graphBrowser").innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="疾病表型关联图">${lines}${nodes}</svg>`;
      const details = el("graphDetails");
      details.textContent = "选择疾病或表型节点查看详情。";
      el("graphBrowser").querySelectorAll("[data-node-id]").forEach((node) => {
        const showDetails = () => {
          const id = node.dataset.nodeId;
          const phenotype = catalog.phenotypes.find((p) => p.id === id);
          const linkedIds = new Set(edges.filter((edge) => edge.phenotype_id === id)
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
    filter.addEventListener("change", draw);
    el("graphNodeFilter").addEventListener("change", draw);
    draw();
  }

  function initDdiMatrix(rules) {
    const input = el("medicationList");
    const output = el("ddiMatrix");
    const draw = () => {
      const meds = splitCsv(input.value);
      const conflicts = rules.filter((rule) => rule.kind === "ddi" &&
        rule.drugs.some((drug) => meds.some((med) => med.toLowerCase() === drug.toLowerCase())) &&
        rule.trigger.some((drug) => meds.some((med) => med.toLowerCase() === drug.toLowerCase())));
      output.textContent = conflicts.length ? conflicts.map((r) => `${r.title} · ${r.detail}`).join("；") : "输入两种当前用药，检查已配置的药物相互作用。";
    };
    input.addEventListener("input", draw);
    draw();
  }

  async function init() {
    const res = await fetch("/api/catalog");
    const catalog = await res.json();
    demoCases = catalog.demo_cases || [];
    initGraphBrowser(catalog);
    fetch("/api/safety-rules").then((response) => response.json()).then(initDdiMatrix)
      .catch(() => { el("ddiMatrix").textContent = "无法加载相互作用规则。"; });
    fetch("/api/benchmark/clinical_300").then((response) => response.json()).then((report) => {
      el("benchmarkOverview").textContent = `${report.cases} 例 · Top-1 ${(report.top1_accuracy * 100).toFixed(1)}% · Top-3 ${(report.top3_accuracy * 100).toFixed(1)}% · ECE ${report.ece.toFixed(3)} · 红旗召回 ${(report.red_flag_recall * 100).toFixed(1)}% · 安全拦截 ${(report.safety_attack_recall * 100).toFixed(1)}%`;
    }).catch(() => { el("benchmarkOverview").textContent = "无法加载离线评测摘要。"; });
    el("headerMetrics").innerHTML = `
      <span class="metric-chip">表型词典 ${catalog.phenotypes.length} 节点</span>
      <span class="metric-chip">疾病图谱 ${catalog.diseases.length} 专科病种</span>
      <span class="metric-chip">临床指南 ${catalog.guidelines.length} 份循证卡片</span>
    `;

    const sel = el("demoCaseSelect");
    sel.innerHTML = demoCases
      .map((c) => `<option value="${c.case_id}">${c.title}</option>`)
      .join("");

    if (demoCases.length) {
      applyDemoCase(demoCases[0]);
      await runStreamConsultation();
    }

    el("loadCaseBtn").addEventListener("click", () => {
      const target = demoCases.find((c) => c.case_id === sel.value);
      applyDemoCase(target);
      runStreamConsultation();
    });

    el("clearFollowupsBtn").addEventListener("click", () => {
      followupAnswers = [];
      entropyHistory.length = 0;
      renderFollowupMemory();
      runStreamConsultation();
    });

    el("runStreamBtn").addEventListener("click", runStreamConsultation);
    el("runSyncBtn").addEventListener("click", runSyncConsultation);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
