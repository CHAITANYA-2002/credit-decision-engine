/* CreditLens dashboard — vanilla JS SPA */
(function () {
  "use strict";

  // ------------------------------------------------------------------
  // Field configuration (mirrors ml/features.py)
  // ------------------------------------------------------------------
  const FIELDS = [
    { name: "age", label: "Age", type: "number", min: 21, max: 65, step: 1 },
    { name: "annual_income", label: "Annual income (₹)", type: "number", min: 200000, max: 5000000, step: "any" },
    { name: "employment_type", label: "Employment type", type: "select", options: ["salaried", "self_employed", "contract"] },
    { name: "employment_tenure_years", label: "Employment tenure (yrs)", type: "number", min: 0, max: 30, step: "any" },
    { name: "credit_history_length_years", label: "Credit history (yrs)", type: "number", min: 0, max: 25, step: "any" },
    { name: "num_open_accounts", label: "Open accounts", type: "number", min: 0, max: 12, step: 1 },
    { name: "credit_utilization", label: "Credit utilization (0–1)", type: "number", min: 0, max: 1, step: "any" },
    { name: "num_late_payments_12m", label: "Late payments (12m)", type: "number", min: 0, max: 10, step: 1 },
    { name: "repayment_history_score", label: "Repayment score", type: "number", min: 300, max: 900, step: 1 },
    { name: "prior_defaults", label: "Prior defaults", type: "number", min: 0, max: 3, step: 1 },
    { name: "debt_to_income_ratio", label: "Debt-to-income ratio", type: "number", min: 0, max: 0.9, step: "any" },
    { name: "existing_emi_burden", label: "Existing EMI burden", type: "number", min: 0, max: 0.7, step: "any" },
    { name: "savings_balance", label: "Savings balance (₹)", type: "number", min: 0, max: 3000000, step: "any" },
    { name: "loan_amount", label: "Loan amount (₹)", type: "number", min: 50000, max: 2500000, step: "any" },
    { name: "loan_term_months", label: "Loan term (months)", type: "select", options: [12, 24, 36, 48, 60] },
    { name: "loan_purpose", label: "Loan purpose", type: "select", options: ["home_improvement", "vehicle", "education", "business", "personal", "medical"] },
    { name: "residence_type", label: "Residence type", type: "select", options: ["owned", "rented", "family"] },
    { name: "num_dependents", label: "Dependents", type: "number", min: 0, max: 5, step: 1 },
  ];

  const STAGE_LABELS = {
    document_verification: "Document verification",
    income_validation: "Income validation",
    risk_scoring: "Risk scoring",
    officer_review: "Officer review",
  };

  const state = { page: 1, perPage: 12, total: 0, presets: null, chartRefs: {} };

  const $ = (sel) => document.querySelector(sel);

  function fmt(value) {
    return String(value).replace(/_/g, " ");
  }

  async function api(path, options) {
    const response = await fetch(path, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const err = new Error(body.message || "Request failed");
      err.body = body;
      throw err;
    }
    return body;
  }

  // ------------------------------------------------------------------
  // Routing
  // ------------------------------------------------------------------
  const VIEWS = ["new", "queue", "metrics", "fairness"];

  function route() {
    const hash = (location.hash || "#new").slice(1);
    const view = VIEWS.includes(hash) ? hash : "new";
    VIEWS.forEach((name) => {
      $("#view-" + name).classList.toggle("hidden", name !== view);
    });
    document.querySelectorAll(".nav-link").forEach((link) => {
      link.classList.toggle("active", link.dataset.view === view);
    });
    if (view === "queue") loadQueue();
    if (view === "metrics") loadMetrics();
    if (view === "fairness") loadFairness();
  }
  window.addEventListener("hashchange", route);

  // ------------------------------------------------------------------
  // New application form
  // ------------------------------------------------------------------
  function buildForm() {
    const container = $("#form-fields");
    container.innerHTML = FIELDS.map((field) => {
      if (field.type === "select") {
        const options = field.options
          .map((option) => `<option value="${option}">${fmt(option)}</option>`)
          .join("");
        return `<div class="field"><label for="f-${field.name}">${field.label}</label>
          <select class="select" id="f-${field.name}" name="${field.name}">${options}</select></div>`;
      }
      return `<div class="field"><label for="f-${field.name}">${field.label}</label>
        <input class="input" id="f-${field.name}" name="${field.name}" type="number"
          min="${field.min}" max="${field.max}" step="${field.step}" required></div>`;
    }).join("");
  }

  function setForm(values) {
    FIELDS.forEach((field) => {
      const el = $("#f-" + field.name);
      if (el && values[field.name] !== undefined) el.value = values[field.name];
    });
  }

  function readForm() {
    const payload = {};
    FIELDS.forEach((field) => {
      const raw = $("#f-" + field.name).value;
      if (field.type === "select") {
        payload[field.name] = field.name === "loan_term_months" ? Number(raw) : raw;
      } else {
        payload[field.name] = raw === "" ? null : Number(raw);
      }
    });
    return payload;
  }

  async function loadPresets() {
    if (!state.presets) state.presets = await api("/api/samples");
    return state.presets;
  }

  document.querySelectorAll("[data-preset]").forEach((button) => {
    button.addEventListener("click", async () => {
      const presets = await loadPresets();
      setForm(presets[button.dataset.preset]);
      $("#form-error").textContent = "";
    });
  });

  $("#application-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("#submit-btn");
    button.disabled = true;
    button.textContent = "Scoring…";
    $("#form-error").textContent = "";
    try {
      const result = await api("/api/applications", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(readForm()),
      });
      renderDecision(result);
    } catch (err) {
      const details = err.body && err.body.details;
      $("#form-error").textContent = details && details.length
        ? `${details[0].field}: ${details[0].message}`
        : err.message;
    } finally {
      button.disabled = false;
      button.textContent = "Submit application";
    }
  });

  function renderDecision(result) {
    $("#decision-empty").classList.add("hidden");
    $("#decision-result").classList.remove("hidden");

    const label = $("#decision-label");
    const map = {
      auto_approved: ["Auto-approved", "ok"],
      approved: ["Approved", "ok"],
      auto_rejected: ["Auto-rejected", "bad"],
      rejected: ["Rejected", "bad"],
      pending_review: ["Pending officer review", "wait"],
    };
    const [text, cls] = map[result.status] || [fmt(result.status), "wait"];
    label.textContent = text;
    label.className = "decision-label " + cls;

    const band = $("#decision-band");
    if (result.risk_band) {
      band.textContent = result.risk_band + " RISK";
      band.className = "band-chip band-" + result.risk_band;
      band.classList.remove("hidden");
    } else {
      band.classList.add("hidden");
    }

    // Gauge — approval confidence
    const confidence = result.approval_confidence != null ? result.approval_confidence : 0;
    const arc = $("#gauge-arc");
    const length = arc.getTotalLength();
    arc.style.strokeDasharray = length;
    arc.style.strokeDashoffset = length;
    const colors = { LOW: "#16a34a", MEDIUM: "#d97706", HIGH: "#ea580c", CRITICAL: "#dc2626" };
    arc.style.stroke = colors[result.risk_band] || "#94a3b8";
    requestAnimationFrame(() => {
      arc.style.strokeDashoffset = length * (1 - confidence / 100);
    });
    $("#gauge-value").textContent = result.risk_probability == null ? "—" : confidence.toFixed(1) + "%";

    // Funnel stepper
    const ran = {};
    result.stages.forEach((stage) => { ran[stage.stage] = stage; });
    $("#funnel-stepper").innerHTML = Object.keys(STAGE_LABELS).map((key, index, keys) => {
      const stage = ran[key];
      const status = stage ? stage.result : "SKIP";
      const code = stage ? stage.reason_code : "not reached";
      const icon = status === "PASS" ? "✓" : status === "FAIL" ? "✕" : status === "FLAG" ? "!" : "·";
      const line = index < keys.length - 1 ? '<div class="step-line"></div>' : "";
      return `<div class="step">
        <div class="step-rail"><div class="step-dot ${status}">${icon}</div>${line}</div>
        <div class="step-body">
          <div class="step-title">${STAGE_LABELS[key]}</div>
          <div class="step-code">${code}</div>
        </div>
      </div>`;
    }).join("");

    // Reasoning
    const reasoning = result.reasoning || [];
    const maxImpact = Math.max(1, ...reasoning.map((r) => r.impact));
    $("#reasoning-list").innerHTML = reasoning.length
      ? reasoning.map((reason) => {
          const up = reason.direction === "increases_risk";
          return `<div class="reason-row">
            <span class="reason-arrow ${up ? "up" : "down"}">${up ? "↑" : "↓"}</span>
            <span class="reason-name">${fmt(reason.feature)}</span>
            <span class="reason-bar-track"><span class="reason-bar ${up ? "up" : "down"}"
              style="width:${(reason.impact / maxImpact) * 100}%"></span></span>
            <span class="reason-impact">${reason.impact.toFixed(1)} pp</span>
          </div>`;
        }).join("")
      : '<p class="muted small">No model reasoning — the application was rejected before risk scoring.</p>';
  }

  // ------------------------------------------------------------------
  // Queue
  // ------------------------------------------------------------------
  async function loadQueue() {
    const status = $("#status-filter").value;
    const query = new URLSearchParams({ page: state.page, per_page: state.perPage });
    if (status) query.set("status", status);
    const data = await api("/api/applications?" + query);
    state.total = data.total;

    $("#queue-body").innerHTML = data.items.length
      ? data.items.map((item) => `<tr data-id="${item.id}">
          <td class="mono">${item.id}</td>
          <td>${new Date(item.created_at).toLocaleString()}</td>
          <td><span class="status-chip st-${item.status}">${fmt(item.status)}</span></td>
          <td>${item.risk_band ? `<span class="band-chip band-${item.risk_band}">${item.risk_band}</span>` : "—"}</td>
          <td>${item.risk_probability != null ? (item.risk_probability * 100).toFixed(1) + "%" : "—"}</td>
          <td>${item.decision ? fmt(item.decision) : "—"}</td>
        </tr>`).join("")
      : '<tr><td colspan="6" class="muted center" style="padding:32px">No applications yet.</td></tr>';

    const pages = Math.max(1, Math.ceil(data.total / state.perPage));
    $("#page-label").textContent = `Page ${state.page} of ${pages} · ${data.total} applications`;
    $("#prev-page").disabled = state.page <= 1;
    $("#next-page").disabled = state.page >= pages;

    document.querySelectorAll("#queue-body tr[data-id]").forEach((row) => {
      row.addEventListener("click", () => openDrawer(row.dataset.id));
    });
  }

  $("#status-filter").addEventListener("change", () => { state.page = 1; loadQueue(); });
  $("#refresh-queue").addEventListener("click", loadQueue);
  $("#prev-page").addEventListener("click", () => { if (state.page > 1) { state.page--; loadQueue(); } });
  $("#next-page").addEventListener("click", () => { state.page++; loadQueue(); });

  // ------------------------------------------------------------------
  // Detail drawer
  // ------------------------------------------------------------------
  function closeDrawer() {
    $("#drawer").classList.add("hidden");
    $("#drawer-backdrop").classList.add("hidden");
  }
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#drawer-backdrop").addEventListener("click", closeDrawer);

  async function openDrawer(id) {
    const item = await api("/api/applications/" + id);
    $("#drawer-title").textContent = "Application " + id;

    const payloadRows = Object.entries(item.payload)
      .map(([key, value]) => `<span class="k">${fmt(key)}</span><span>${typeof value === "number" ? value.toLocaleString() : fmt(value)}</span>`)
      .join("");

    const trail = item.audit_trail.map((entry, index) => {
      const line = index < item.audit_trail.length - 1 ? '<div class="tl-line"></div>' : "";
      return `<div class="tl-item">
        <div class="tl-rail"><div class="tl-dot ${entry.result}"></div>${line}</div>
        <div class="tl-body">
          <div><strong>${STAGE_LABELS[entry.stage] || fmt(entry.stage)}</strong> — ${entry.result}</div>
          <div class="step-code">${entry.reason_code}</div>
          <div class="tl-time">${new Date(entry.created_at).toLocaleString()}</div>
        </div>
      </div>`;
    }).join("");

    const summary = `<div class="drawer-section">
        <h4>Summary</h4>
        <div class="kv">
          <span class="k">Status</span><span><span class="status-chip st-${item.status}">${fmt(item.status)}</span></span>
          <span class="k">Risk band</span><span>${item.risk_band ? `<span class="band-chip band-${item.risk_band}">${item.risk_band}</span>` : "—"}</span>
          <span class="k">P(default)</span><span>${item.risk_probability != null ? (item.risk_probability * 100).toFixed(1) + "%" : "—"}</span>
          <span class="k">Decision</span><span>${item.decision ? fmt(item.decision) : "—"}</span>
        </div>
      </div>`;

    const review = item.status === "pending_review"
      ? `<div class="drawer-section review-box">
          <h4>Officer review</h4>
          <textarea id="review-note" rows="2" placeholder="Decision note (optional)"></textarea>
          <div class="review-actions">
            <button class="btn btn-approve" data-review="approve">Approve</button>
            <button class="btn btn-reject" data-review="reject">Reject</button>
          </div>
        </div>`
      : "";

    $("#drawer-body").innerHTML = summary
      + `<div class="drawer-section"><h4>Audit trail</h4><div class="timeline">${trail}</div></div>`
      + `<div class="drawer-section"><h4>Application data</h4><div class="kv">${payloadRows}</div></div>`
      + review;

    document.querySelectorAll("[data-review]").forEach((button) => {
      button.addEventListener("click", async () => {
        await api(`/api/applications/${id}/review`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            action: button.dataset.review,
            note: $("#review-note").value,
          }),
        });
        closeDrawer();
        loadQueue();
      });
    });

    $("#drawer").classList.remove("hidden");
    $("#drawer-backdrop").classList.remove("hidden");
  }

  // ------------------------------------------------------------------
  // Metrics
  // ------------------------------------------------------------------
  function destroyChart(name) {
    if (state.chartRefs[name]) {
      state.chartRefs[name].destroy();
      delete state.chartRefs[name];
    }
  }

  async function loadMetrics() {
    const data = await api("/api/metrics");
    const gbm = data.model.gradient_boosting;
    const logistic = data.model.logistic_baseline;
    const simulation = data.model.business_simulation;

    $("#metric-cards").innerHTML = `
      <div class="card metric-card hero">
        <div class="metric-label">Precision on risk flags</div>
        <div class="metric-value">${(gbm.precision * 100).toFixed(1)}%</div>
        <div class="metric-note">headline claim · target ≥ 87%</div>
      </div>
      <div class="card metric-card hero">
        <div class="metric-label">Simulated default reduction</div>
        <div class="metric-value">${simulation.simulated_default_reduction_pct}%</div>
        <div class="metric-note">vs rule-based baseline</div>
      </div>
      <div class="card metric-card">
        <div class="metric-label">Recall</div>
        <div class="metric-value">${(gbm.recall * 100).toFixed(1)}%</div>
        <div class="metric-note">of true defaults flagged</div>
      </div>
      <div class="card metric-card">
        <div class="metric-label">ROC-AUC</div>
        <div class="metric-value">${gbm.roc_auc.toFixed(3)}</div>
        <div class="metric-note">test set</div>
      </div>
      <div class="card metric-card">
        <div class="metric-label">PR-AUC</div>
        <div class="metric-value">${gbm.pr_auc.toFixed(3)}</div>
        <div class="metric-note">test set</div>
      </div>
      <div class="card metric-card">
        <div class="metric-label">Median scoring latency</div>
        <div class="metric-value">${data.model.median_scoring_latency_ms} ms</div>
        <div class="metric-note">single application, full pipeline</div>
      </div>`;

    destroyChart("baseline");
    state.chartRefs.baseline = new Chart($("#baseline-chart"), {
      type: "bar",
      data: {
        labels: ["Precision", "Recall", "F1", "ROC-AUC", "PR-AUC"],
        datasets: [
          {
            label: "Gradient boosting",
            data: [gbm.precision, gbm.recall, gbm.f1, gbm.roc_auc, gbm.pr_auc],
            backgroundColor: "#2563eb",
            borderRadius: 4,
          },
          {
            label: "Logistic baseline",
            data: [logistic.precision, logistic.recall, logistic.f1, logistic.roc_auc, logistic.pr_auc],
            backgroundColor: "#cbd5e1",
            borderRadius: 4,
          },
        ],
      },
      options: {
        scales: { y: { beginAtZero: true, max: 1 } },
        plugins: { legend: { position: "bottom" } },
      },
    });

    const cm = gbm.confusion_matrix;
    $("#confusion-matrix").innerHTML = `
      <div></div>
      <div class="cm-head">Predicted: no default</div>
      <div class="cm-head">Predicted: default</div>
      <div class="cm-head">Actual: no default</div>
      <div class="cm-cell cm-good"><div class="n">${cm.true_negative.toLocaleString()}</div><div class="l">true negative</div></div>
      <div class="cm-cell cm-bad"><div class="n">${cm.false_positive.toLocaleString()}</div><div class="l">false positive</div></div>
      <div class="cm-head">Actual: default</div>
      <div class="cm-cell cm-bad"><div class="n">${cm.false_negative.toLocaleString()}</div><div class="l">false negative</div></div>
      <div class="cm-cell cm-good"><div class="n">${cm.true_positive.toLocaleString()}</div><div class="l">true positive</div></div>`;

    const bandCounts = gbm.risk_band_counts;
    const bandOrder = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
    destroyChart("band");
    state.chartRefs.band = new Chart($("#band-chart"), {
      type: "doughnut",
      data: {
        labels: bandOrder,
        datasets: [{
          data: bandOrder.map((band) => bandCounts[band] || 0),
          backgroundColor: ["#16a34a", "#d97706", "#ea580c", "#dc2626"],
        }],
      },
      options: { plugins: { legend: { position: "bottom" } } },
    });

    $("#simulation-panel").innerHTML = `
      <div class="sim-row"><span>Rule baseline</span><span class="mono">${simulation.rule_baseline}</span></div>
      <div class="sim-row"><span>Default rate — rule-approved loans</span><strong>${(simulation.rule_approved_default_rate * 100).toFixed(2)}%</strong></div>
      <div class="sim-row"><span>Default rate — model-approved loans</span><strong>${(simulation.model_approved_default_rate * 100).toFixed(2)}%</strong></div>
      <div class="sim-row"><span>Relative reduction</span><span class="sim-highlight">−${simulation.simulated_default_reduction_pct}%</span></div>`;
  }

  // ------------------------------------------------------------------
  // Fairness
  // ------------------------------------------------------------------
  async function loadFairness() {
    const data = await api("/api/metrics");
    const fairness = data.fairness;
    const bands = ["low", "mid", "high"];

    destroyChart("fairness");
    state.chartRefs.fairness = new Chart($("#fairness-chart"), {
      type: "bar",
      data: {
        labels: ["Low income (<₹5L)", "Mid income (₹5–15L)", "High income (>₹15L)"],
        datasets: [
          { label: "Precision", data: bands.map((b) => fairness.bands[b].precision), backgroundColor: "#2563eb", borderRadius: 4 },
          { label: "Recall", data: bands.map((b) => fairness.bands[b].recall), backgroundColor: "#60a5fa", borderRadius: 4 },
          { label: "Approval rate", data: bands.map((b) => fairness.bands[b].approval_rate), backgroundColor: "#cbd5e1", borderRadius: 4 },
        ],
      },
      options: {
        scales: { y: { beginAtZero: true, max: 1 } },
        plugins: { legend: { position: "bottom" } },
      },
    });

    const ok = fairness.within_tolerance;
    $("#fairness-explainer").innerHTML = `
      <p><strong>What is being checked:</strong> whether the model treats applicants
      differently depending on their income band. We compute precision, recall and
      approval rate separately for low / mid / high income groups on the held-out
      test set. The income band is derived from annual income for this analysis
      only — it is <strong>never</strong> a model feature.</p>
      <p><strong>Why it matters:</strong> a model can look accurate overall while
      systematically over-flagging one group. Comparing group-level error rates is
      a standard first-line fairness check (equalized-odds style) for credit models.</p>
      <p><strong>Result:</strong> max precision gap
      <strong>${fairness.max_precision_gap}</strong>, max recall gap
      <strong>${fairness.max_recall_gap}</strong> across bands —
      <span class="tolerance-chip ${ok ? "tolerance-ok" : "tolerance-warn"}">
      ${ok ? "within" : "exceeds"} the 0.10 demo tolerance</span>.
      ${ok ? "" : "Mitigation: per-band threshold review before any production use (see MODEL_CARD.md)."}</p>`;
  }

  // ------------------------------------------------------------------
  // Boot
  // ------------------------------------------------------------------
  buildForm();
  loadPresets().then((presets) => setForm(presets.safe)).catch(() => {});
  route();
})();
