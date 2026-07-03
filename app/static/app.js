/* CreditLens dashboard — vanilla JS SPA */
(function () {
  "use strict";

  // ------------------------------------------------------------------
  // Field configuration (mirrors ml/features.py), grouped for the form
  // ------------------------------------------------------------------
  const FIELDS = [
    { name: "age", label: "Age", type: "number", min: 21, max: 65, step: 1, hint: "21–65 years" },
    { name: "annual_income", label: "Annual income (₹)", type: "number", min: 200000, max: 5000000, step: "any", hint: "₹2,00,000 – ₹50,00,000 gross" },
    { name: "employment_type", label: "Employment type", type: "select", options: ["salaried", "self_employed", "contract"] },
    { name: "employment_tenure_years", label: "Employment tenure", type: "number", min: 0, max: 30, step: "any", hint: "Years with current employer" },
    { name: "credit_history_length_years", label: "Credit history length", type: "number", min: 0, max: 25, step: "any", hint: "Age of oldest credit line, years" },
    { name: "num_open_accounts", label: "Open accounts", type: "number", min: 0, max: 12, step: 1, hint: "Currently open credit accounts" },
    { name: "credit_utilization", label: "Credit utilization", type: "number", min: 0, max: 1, step: "any", hint: "0.0 – 1.0 · risk rises sharply above 0.7" },
    { name: "num_late_payments_12m", label: "Late payments (12m)", type: "number", min: 0, max: 10, step: 1, hint: "Payments 30+ days late, last 12 months" },
    { name: "repayment_history_score", label: "Repayment score", type: "number", min: 300, max: 900, step: 1, hint: "Bureau-style score, 300–900" },
    { name: "prior_defaults", label: "Prior defaults", type: "number", min: 0, max: 3, step: 1, hint: "Historical defaults on record" },
    { name: "debt_to_income_ratio", label: "Debt-to-income ratio", type: "number", min: 0, max: 0.9, step: "any", hint: "Must be ≤ 0.65 to pass income validation" },
    { name: "existing_emi_burden", label: "Existing EMI burden", type: "number", min: 0, max: 0.7, step: "any", hint: "Monthly EMI ÷ monthly income, ≤ 0.6" },
    { name: "savings_balance", label: "Savings balance (₹)", type: "number", min: 0, max: 3000000, step: "any", hint: "Liquid savings, up to ₹30,00,000" },
    { name: "loan_amount", label: "Loan amount (₹)", type: "number", min: 50000, max: 2500000, step: "any", hint: "₹50,000 – ₹25,00,000 requested" },
    { name: "loan_term_months", label: "Loan term", type: "select", options: [12, 24, 36, 48, 60], format: (v) => v + " months" },
    { name: "loan_purpose", label: "Loan purpose", type: "select", options: ["home_improvement", "vehicle", "education", "business", "personal", "medical"] },
    { name: "residence_type", label: "Residence type", type: "select", options: ["owned", "rented", "family"] },
    { name: "num_dependents", label: "Dependents", type: "number", min: 0, max: 5, step: 1, hint: "Financial dependents" },
  ];
  const FIELD_BY_NAME = Object.fromEntries(FIELDS.map((f) => [f.name, f]));

  const FORM_GROUPS = [
    { title: "Applicant profile", fields: ["age", "num_dependents", "residence_type"] },
    { title: "Employment & income", fields: ["employment_type", "employment_tenure_years", "annual_income", "savings_balance"] },
    { title: "Credit profile", fields: ["repayment_history_score", "credit_history_length_years", "num_open_accounts", "credit_utilization", "num_late_payments_12m", "prior_defaults"] },
    { title: "Existing obligations", fields: ["debt_to_income_ratio", "existing_emi_burden"] },
    { title: "Loan request", fields: ["loan_amount", "loan_term_months", "loan_purpose"] },
  ];

  const STAGE_LABELS = {
    document_verification: "Document verification",
    income_validation: "Income validation",
    risk_scoring: "Risk scoring",
    officer_review: "Officer review",
  };

  const VIEW_TITLES = {
    overview: "Overview",
    new: "New Application",
    queue: "Applications",
    metrics: "Model Metrics",
    fairness: "Fairness",
  };

  const BAND_ORDER = { LOW: 0, MEDIUM: 1, HIGH: 2, CRITICAL: 3 };

  const state = {
    page: 1, perPage: 20, total: 0,
    sort: { key: "created_at", dir: "desc" },
    search: "",
    items: [],
    presets: null,
    metricsCache: null,
    chartRefs: {},
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => [...document.querySelectorAll(sel)];

  const fmt = (value) => String(value).replace(/_/g, " ");
  const inr = new Intl.NumberFormat("en-IN");
  const pct = (x, digits = 1) => (x * 100).toFixed(digits) + "%";
  const timeAgo = (iso) => {
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + "m ago";
    if (s < 86400) return Math.floor(s / 3600) + "h ago";
    return Math.floor(s / 86400) + "d ago";
  };
  const fmtDate = (iso) => new Date(iso).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });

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
  // Toasts
  // ------------------------------------------------------------------
  function toast(type, title, message) {
    const el = document.createElement("div");
    el.className = "toast " + type;
    el.setAttribute("role", "status");
    el.innerHTML = `
      <svg class="icon"><use href="#i-${type === "success" ? "check" : "alert"}"/></svg>
      <div><strong>${title}</strong>${message ? `<p>${message}</p>` : ""}</div>`;
    $("#toast-region").appendChild(el);
    setTimeout(() => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 300);
    }, 3600);
  }

  // ------------------------------------------------------------------
  // Theme
  // ------------------------------------------------------------------
  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function chartColors() {
    return {
      accent: cssVar("--accent"),
      accentSoft: "#60a5fa",
      mutedSeries: cssVar("--chart-muted-series"),
      green: cssVar("--green"),
      amber: cssVar("--amber"),
      orange: cssVar("--orange"),
      red: cssVar("--red"),
      grid: cssVar("--chart-grid"),
      tick: cssVar("--chart-tick"),
      card: cssVar("--card"),
    };
  }

  function applyChartDefaults() {
    if (!window.Chart) return;
    const c = chartColors();
    Chart.defaults.font.family = "'Inter', -apple-system, 'Segoe UI', sans-serif";
    Chart.defaults.font.size = 11.5;
    Chart.defaults.color = c.tick;
    Chart.defaults.borderColor = c.grid;
    Chart.defaults.plugins.legend.labels.boxWidth = 10;
    Chart.defaults.plugins.legend.labels.boxHeight = 10;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.tooltip.backgroundColor = "rgba(15, 23, 42, 0.92)";
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
    Chart.defaults.maintainAspectRatio = false;
  }

  function setTheme(theme, redraw = true) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("cl-theme", theme); } catch (e) { /* private mode */ }
    applyChartDefaults();
    if (redraw) route(); // re-runs the active loader; charts pick up new colors
  }

  $("#theme-toggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    setTheme(next);
  });

  // ------------------------------------------------------------------
  // Sidebar
  // ------------------------------------------------------------------
  const appEl = $("#app");

  function setCollapsed(collapsed) {
    appEl.classList.toggle("sidebar-collapsed", collapsed);
    try { localStorage.setItem("cl-sidebar", collapsed ? "1" : "0"); } catch (e) { /* ignore */ }
    const btn = $("#sidebar-toggle");
    btn.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
    btn.title = btn.getAttribute("aria-label");
  }

  $("#sidebar-toggle").addEventListener("click", () =>
    setCollapsed(!appEl.classList.contains("sidebar-collapsed")));

  function closeMobileSidebar() {
    appEl.classList.remove("sidebar-open");
    $("#sidebar-backdrop").hidden = true;
  }
  $("#menu-toggle").addEventListener("click", () => {
    appEl.classList.add("sidebar-open");
    $("#sidebar-backdrop").hidden = false;
  });
  $("#sidebar-backdrop").addEventListener("click", closeMobileSidebar);

  async function refreshPendingBadge() {
    try {
      const data = await api("/api/applications?status=pending_review&per_page=1");
      const badge = $("#nav-pending-badge");
      badge.hidden = data.total === 0;
      badge.textContent = data.total;
      $("#notif-dot").hidden = data.total === 0;
      $("#notifications-btn").title = data.total
        ? `${data.total} application(s) awaiting review` : "Notifications";
    } catch (e) { /* non-critical */ }
  }

  // ------------------------------------------------------------------
  // Routing
  // ------------------------------------------------------------------
  const VIEWS = Object.keys(VIEW_TITLES);

  function route() {
    const hash = (location.hash || "#overview").slice(1);
    const view = VIEWS.includes(hash) ? hash : "overview";
    VIEWS.forEach((name) => $("#view-" + name).classList.toggle("hidden", name !== view));
    $$(".nav-link").forEach((link) =>
      link.classList.toggle("active", link.dataset.view === view));
    $("#page-title").textContent = VIEW_TITLES[view];
    document.title = `${VIEW_TITLES[view]} · CreditLens`;
    closeMobileSidebar();
    if (view === "overview") loadOverview();
    if (view === "queue") loadQueue();
    if (view === "metrics") loadMetrics();
    if (view === "fairness") loadFairness();
  }
  window.addEventListener("hashchange", route);

  // Global search -> queue filter
  $("#global-search").addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    state.search = event.target.value.trim();
    state.page = 1;
    if (location.hash === "#queue") loadQueue();
    else location.hash = "#queue";
    const box = $("#queue-search");
    if (box) box.value = state.search;
  });

  // ------------------------------------------------------------------
  // Charts helper
  // ------------------------------------------------------------------
  function destroyChart(name) {
    if (state.chartRefs[name]) {
      state.chartRefs[name].destroy();
      delete state.chartRefs[name];
    }
  }
  function makeChart(name, canvas, config) {
    destroyChart(name);
    state.chartRefs[name] = new Chart(canvas, config);
  }

  async function getMetrics(force = false) {
    if (!state.metricsCache || force) state.metricsCache = await api("/api/metrics");
    return state.metricsCache;
  }

  const STATUS_LABELS = {
    auto_approved: "Auto-approved", approved: "Approved",
    auto_rejected: "Auto-rejected", rejected: "Rejected",
    pending_review: "Pending review",
  };

  // ------------------------------------------------------------------
  // Overview
  // ------------------------------------------------------------------
  async function loadOverview() {
    refreshPendingBadge();
    let metrics, recent, pending;
    try {
      [metrics, recent, pending] = await Promise.all([
        getMetrics(true),
        api("/api/applications?per_page=8"),
        api("/api/applications?status=pending_review&per_page=6"),
      ]);
    } catch (err) {
      toast("error", "Failed to load overview", err.message);
      return;
    }
    const c = chartColors();
    const model = metrics.model.gradient_boosting;
    const sim = metrics.model.business_simulation;
    const live = metrics.live;
    const approvedCount = (live.by_status.auto_approved || 0) + (live.by_status.approved || 0);
    const decidedCount = live.total_applications - (live.by_status.pending_review || 0);
    const approvalRate = decidedCount ? approvedCount / decidedCount : 0;

    const kpis = [
      { label: "Total applications", value: inr.format(live.total_applications), sub: "all time, live database", cls: "kpi-accent", icon: "i-inbox" },
      { label: "Pending review", value: inr.format(live.by_status.pending_review || 0), sub: "awaiting a loan officer", cls: "kpi-amber", icon: "i-clock" },
      { label: "Approval rate", value: pct(approvalRate), sub: "of decided applications", cls: "kpi-green", icon: "i-check" },
      { label: "Flag precision", value: pct(model.precision), sub: "held-out test set", cls: "kpi-accent", icon: "i-shield" },
      { label: "Default reduction", value: sim.simulated_default_reduction_pct + "%", sub: "vs rule-based baseline", cls: "kpi-green", icon: "i-chart" },
      { label: "Scoring latency", value: metrics.model.median_scoring_latency_ms + " ms", sub: "median, full pipeline", cls: "", icon: "i-activity" },
    ];
    $("#kpi-grid").innerHTML = kpis.map((k) => `
      <div class="card kpi-card ${k.cls}">
        <span class="kpi-label"><svg class="icon"><use href="#${k.icon}"/></svg>${k.label}</span>
        <span class="kpi-value">${k.value}</span>
        <span class="kpi-sub">${k.sub}</span>
      </div>`).join("");

    // status doughnut
    const statusOrder = ["auto_approved", "approved", "pending_review", "auto_rejected", "rejected"];
    const statusColors = [c.green, c.green, c.amber, c.red, c.red];
    const present = statusOrder.filter((s) => live.by_status[s]);
    makeChart("ovStatus", $("#ov-status-chart"), {
      type: "doughnut",
      data: {
        labels: present.map((s) => STATUS_LABELS[s]),
        datasets: [{
          data: present.map((s) => live.by_status[s]),
          backgroundColor: present.map((s) => statusColors[statusOrder.indexOf(s)]),
          borderColor: c.card, borderWidth: 2,
        }],
      },
      options: { cutout: "62%", plugins: { legend: { position: "right" } } },
    });

    // band bar
    const bandOrder = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
    makeChart("ovBand", $("#ov-band-chart"), {
      type: "bar",
      data: {
        labels: bandOrder,
        datasets: [{
          data: bandOrder.map((b) => live.by_band[b] || 0),
          backgroundColor: [c.green, c.amber, c.orange, c.red],
          borderRadius: 5, maxBarThickness: 46,
        }],
      },
      options: {
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: c.grid } }, x: { grid: { display: false } } },
      },
    });

    // system health
    $("#system-health").innerHTML = `
      <div class="health-row"><span class="k">API</span>
        <span class="v health-ok"><svg class="icon icon-sm"><use href="#i-check"/></svg>Operational</span></div>
      <div class="health-row"><span class="k">Model artifact</span>
        <span class="v health-ok"><svg class="icon icon-sm"><use href="#i-check"/></svg>Loaded</span></div>
      <div class="health-row"><span class="k">Decision threshold</span><span class="v">${metrics.threshold.toFixed(4)}</span></div>
      <div class="health-row"><span class="k">Test ROC-AUC</span><span class="v">${model.roc_auc.toFixed(3)}</span></div>
      <div class="health-row"><span class="k">Median latency</span><span class="v">${metrics.model.median_scoring_latency_ms} ms</span></div>
      <div class="health-row"><span class="k">Data</span><span class="v">100% synthetic</span></div>`;

    // recent applications
    $("#ov-recent-body").innerHTML = recent.items.length
      ? recent.items.map((item) => `<tr data-id="${item.id}" tabindex="0">
          <td class="mono" title="${item.id}">${item.id.slice(0, 8)}…</td>
          <td><span class="status-chip st-${item.status}">${STATUS_LABELS[item.status] || fmt(item.status)}</span></td>
          <td>${item.risk_band ? `<span class="band-chip band-${item.risk_band}">${item.risk_band}</span>` : "—"}</td>
          <td class="num">${item.risk_probability != null ? pct(item.risk_probability) : "—"}</td>
        </tr>`).join("")
      : `<tr><td colspan="4"><div class="empty-state"><svg class="icon empty-icon"><use href="#i-inbox"/></svg>
          <h3>No applications yet</h3><p>Submit your first application to populate the workspace.</p>
          <a class="btn btn-primary btn-sm" href="#new">New application</a></div></td></tr>`;
    $$("#ov-recent-body tr[data-id]").forEach(attachRowOpen);

    // pending reviews
    $("#ov-pending-count").textContent = pending.total;
    $("#ov-pending-list").innerHTML = pending.items.length
      ? pending.items.map((item) => `
        <div class="pending-row" data-id="${item.id}" tabindex="0" role="button"
             aria-label="Review application ${item.id}">
          <span class="band-chip band-${item.risk_band || "HIGH"}">${item.risk_band || "HIGH"}</span>
          <div class="pending-info">
            <div class="pending-id">${item.id}</div>
            <div class="pending-time">${timeAgo(item.created_at)} · P(default) ${pct(item.risk_probability)}</div>
          </div>
          <button class="btn btn-sm btn-ghost" type="button">Review</button>
        </div>`).join("")
      : `<div class="empty-state"><svg class="icon empty-icon"><use href="#i-check"/></svg>
          <h3>Queue is clear</h3><p>No applications are waiting for officer review.</p></div>`;
    $$("#ov-pending-list .pending-row").forEach(attachRowOpen);

    // audit feed: trails of the 3 most recent applications
    const feedEl = $("#ov-audit-list");
    feedEl.innerHTML = `<div class="skeleton" style="height:14px;margin:10px 0"></div>
      <div class="skeleton" style="height:14px;margin:10px 0;width:80%"></div>
      <div class="skeleton" style="height:14px;margin:10px 0;width:90%"></div>`;
    try {
      const details = await Promise.all(
        recent.items.slice(0, 3).map((item) => api("/api/applications/" + item.id)));
      const entries = details
        .flatMap((d) => d.audit_trail.map((t) => ({ ...t, app: d.id })))
        .sort((a, b) => b.created_at.localeCompare(a.created_at))
        .slice(0, 7);
      feedEl.innerHTML = entries.length
        ? entries.map((entry) => `
          <div class="audit-row">
            <span class="audit-ic ${entry.result}"><svg class="icon"><use href="#i-${entry.result === "PASS" ? "check" : entry.result === "FAIL" ? "x" : "alert"}"/></svg></span>
            <div class="audit-main">
              <div>${STAGE_LABELS[entry.stage] || fmt(entry.stage)} · <span class="mono">${entry.app}</span></div>
              <div class="audit-code">${entry.reason_code}</div>
            </div>
            <span class="audit-time">${timeAgo(entry.created_at)}</span>
          </div>`).join("")
        : `<div class="empty-state"><p>Audit entries appear as applications move through the funnel.</p></div>`;
    } catch (e) {
      feedEl.innerHTML = `<div class="empty-state"><p>Could not load audit activity.</p></div>`;
    }
  }

  function attachRowOpen(el) {
    const open = () => openDrawer(el.dataset.id);
    el.addEventListener("click", open);
    el.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(); }
    });
  }

  // ------------------------------------------------------------------
  // New application form
  // ------------------------------------------------------------------
  function fieldMarkup(field) {
    const id = "f-" + field.name;
    let control;
    if (field.type === "select") {
      const options = field.options.map((option) =>
        `<option value="${option}">${field.format ? field.format(option) : fmt(option)}</option>`).join("");
      control = `<select class="select" id="${id}" name="${field.name}">${options}</select>`;
    } else {
      control = `<input class="input" id="${id}" name="${field.name}" type="number" inputmode="decimal"
        min="${field.min}" max="${field.max}" step="${field.step}" required
        aria-describedby="${id}-hint">`;
    }
    return `<div class="field" data-field="${field.name}">
      <label for="${id}">${field.label}</label>
      ${control}
      ${field.hint ? `<p class="hint" id="${id}-hint">${field.hint}</p>` : ""}
      <p class="field-error" id="${id}-error"></p>
    </div>`;
  }

  function buildForm() {
    $("#form-fields").innerHTML = FORM_GROUPS.map((group) => `
      <fieldset class="form-section">
        <legend class="form-section-title">${group.title}</legend>
        <div class="form-grid">
          ${group.fields.map((name) => fieldMarkup(FIELD_BY_NAME[name])).join("")}
        </div>
      </fieldset>`).join("");
  }

  function setForm(values) {
    clearFieldErrors();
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

  function clearFieldErrors() {
    $$(".field.invalid").forEach((el) => el.classList.remove("invalid"));
    $("#form-error").textContent = "";
  }

  function showFieldErrors(details) {
    clearFieldErrors();
    let first = null;
    (details || []).forEach((detail) => {
      const wrap = document.querySelector(`.field[data-field="${detail.field}"]`);
      if (!wrap) return;
      wrap.classList.add("invalid");
      wrap.querySelector(".field-error").textContent = detail.message;
      if (!first) first = wrap;
    });
    if (first) first.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  async function loadPresets() {
    if (!state.presets) state.presets = await api("/api/samples");
    return state.presets;
  }

  $$("[data-preset]").forEach((button) => {
    button.addEventListener("click", async () => {
      const presets = await loadPresets();
      setForm(presets[button.dataset.preset]);
      toast("success", `Loaded "${button.dataset.preset}" sample`,
        "Values filled from the synthetic dataset.");
    });
  });

  $("#application-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("#submit-btn");
    button.disabled = true;
    button.classList.add("loading");
    clearFieldErrors();
    try {
      const result = await api("/api/applications", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(readForm()),
      });
      renderDecision(result);
      refreshPendingBadge();
    } catch (err) {
      const details = err.body && err.body.details;
      if (details && details.length) {
        showFieldErrors(details);
        $("#form-error").textContent = `${details.length} field${details.length > 1 ? "s" : ""} need attention.`;
      } else {
        $("#form-error").textContent = err.message;
        toast("error", "Submission failed", err.message);
      }
    } finally {
      button.disabled = false;
      button.classList.remove("loading");
    }
  });

  function renderDecision(result) {
    $("#decision-empty").classList.add("hidden");
    $("#decision-result").classList.remove("hidden");

    const map = {
      auto_approved: ["Auto-approved", "ok"],
      approved: ["Approved", "ok"],
      auto_rejected: ["Auto-rejected", "bad"],
      rejected: ["Rejected", "bad"],
      pending_review: ["Pending officer review", "wait"],
    };
    const [text, cls] = map[result.status] || [fmt(result.status), "wait"];
    const label = $("#decision-label");
    label.textContent = text;
    label.className = "decision-label " + cls;
    $("#decision-card").className = "card decision-card " + cls;

    const band = $("#decision-band");
    if (result.risk_band) {
      band.textContent = result.risk_band + " RISK";
      band.className = "band-chip band-" + result.risk_band;
      band.classList.remove("hidden");
      $("#decision-prob").textContent = `P(default) ${pct(result.risk_probability)}`;
    } else {
      band.classList.add("hidden");
      $("#decision-prob").textContent = "Rejected before risk scoring";
    }
    $("#decision-id").textContent =
      `Application ${result.application_id} · ${new Date().toLocaleString()}`;

    // Gauge
    const confidence = result.approval_confidence != null ? result.approval_confidence : 0;
    const arc = $("#gauge-arc");
    const length = arc.getTotalLength();
    arc.style.strokeDasharray = length;
    arc.style.strokeDashoffset = length;
    const colors = {
      LOW: cssVar("--green"), MEDIUM: cssVar("--amber"),
      HIGH: cssVar("--orange"), CRITICAL: cssVar("--red"),
    };
    arc.style.stroke = colors[result.risk_band] || cssVar("--faint");
    requestAnimationFrame(() => {
      arc.style.strokeDashoffset = length * (1 - confidence / 100);
    });
    $("#gauge-value").textContent =
      result.risk_probability == null ? "—" : confidence.toFixed(1) + "%";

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
            <span class="reason-arrow ${up ? "up" : "down"}" aria-hidden="true">${up ? "↑" : "↓"}</span>
            <span class="reason-name" title="${fmt(reason.feature)} ${up ? "increases" : "decreases"} risk">${fmt(reason.feature)}</span>
            <span class="reason-bar-track"><span class="reason-bar ${up ? "up" : "down"}"
              style="width:${(reason.impact / maxImpact) * 100}%"></span></span>
            <span class="reason-impact">${reason.impact >= 1 ? reason.impact.toFixed(1)
              : reason.impact >= 0.01 ? reason.impact.toFixed(2) : "<0.01"} pp</span>
          </div>`;
        }).join("")
      : `<div class="empty-state"><p>No model reasoning — the application was rejected before risk scoring.</p></div>`;

    $("#decision-result").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // ------------------------------------------------------------------
  // Queue
  // ------------------------------------------------------------------
  function sortItems(items) {
    const { key, dir } = state.sort;
    const mul = dir === "asc" ? 1 : -1;
    return [...items].sort((a, b) => {
      let va = a[key], vb = b[key];
      if (key === "risk_band") { va = va ? BAND_ORDER[va] : -1; vb = vb ? BAND_ORDER[vb] : -1; }
      if (va == null) return 1;
      if (vb == null) return -1;
      if (typeof va === "number") return (va - vb) * mul;
      return String(va).localeCompare(String(vb)) * mul;
    });
  }

  function filterItems(items) {
    if (!state.search) return items;
    const q = state.search.toLowerCase();
    return items.filter((item) =>
      [item.id, item.status, item.risk_band, item.decision]
        .filter(Boolean).some((v) => String(v).toLowerCase().includes(q)));
  }

  function skeletonRows(n = 6) {
    return Array.from({ length: n }, () => `<tr class="skeleton-row">
      ${Array.from({ length: 6 }, (_, i) =>
        `<td><span class="skeleton" style="width:${[70, 110, 90, 60, 45, 80][i]}px"></span></td>`).join("")}
    </tr>`).join("");
  }

  async function loadQueue() {
    const body = $("#queue-body");
    body.innerHTML = skeletonRows();
    const status = $("#status-filter").value;
    const query = new URLSearchParams({ page: state.page, per_page: state.perPage });
    if (status) query.set("status", status);
    let data;
    try {
      data = await api("/api/applications?" + query);
    } catch (err) {
      body.innerHTML = `<tr><td colspan="6"><div class="empty-state">
        <svg class="icon empty-icon"><use href="#i-alert"/></svg>
        <h3>Could not load applications</h3><p>${err.message}</p></div></td></tr>`;
      return;
    }
    state.total = data.total;
    state.items = data.items;

    const rows = sortItems(filterItems(state.items));
    body.innerHTML = rows.length
      ? rows.map((item) => `<tr data-id="${item.id}" tabindex="0" aria-label="Open application ${item.id}">
          <td class="mono">${item.id}</td>
          <td title="${fmtDate(item.created_at)}">${fmtDate(item.created_at)}</td>
          <td><span class="status-chip st-${item.status}">${STATUS_LABELS[item.status] || fmt(item.status)}</span></td>
          <td>${item.risk_band ? `<span class="band-chip band-${item.risk_band}">${item.risk_band}</span>` : "—"}</td>
          <td class="num">${item.risk_probability != null ? pct(item.risk_probability) : "—"}</td>
          <td>${item.decision ? (STATUS_LABELS[item.decision] || fmt(item.decision)) : "—"}</td>
        </tr>`).join("")
      : `<tr><td colspan="6"><div class="empty-state">
          <svg class="icon empty-icon"><use href="#i-inbox"/></svg>
          <h3>${state.search || status ? "No matching applications" : "No applications yet"}</h3>
          <p>${state.search || status
            ? "Try clearing the search or the status filter."
            : "Run a borrower through the funnel to see it here."}</p>
          ${state.search || status ? "" : '<a class="btn btn-primary btn-sm" href="#new">New application</a>'}
        </div></td></tr>`;

    const pages = Math.max(1, Math.ceil(data.total / state.perPage));
    const filteredNote = state.search ? ` · filtered: ${rows.length} shown` : "";
    $("#page-label").textContent =
      `Page ${state.page} of ${pages} · ${data.total} application${data.total === 1 ? "" : "s"}${filteredNote}`;
    $("#prev-page").disabled = state.page <= 1;
    $("#next-page").disabled = state.page >= pages;

    $$("#queue-body tr[data-id]").forEach(attachRowOpen);
  }

  $("#status-filter").addEventListener("change", () => { state.page = 1; loadQueue(); });
  $("#refresh-queue").addEventListener("click", () => { getMetrics(true); loadQueue(); refreshPendingBadge(); });
  $("#prev-page").addEventListener("click", () => { if (state.page > 1) { state.page--; loadQueue(); } });
  $("#next-page").addEventListener("click", () => { state.page++; loadQueue(); });
  $("#per-page").addEventListener("change", (event) => {
    state.perPage = Number(event.target.value);
    state.page = 1;
    loadQueue();
  });

  let searchDebounce;
  $("#queue-search").addEventListener("input", (event) => {
    clearTimeout(searchDebounce);
    searchDebounce = setTimeout(() => {
      state.search = event.target.value.trim();
      loadQueue();
    }, 220);
  });

  $$("#queue-table th[data-sort]").forEach((th) => {
    th.querySelector(".th-sort").addEventListener("click", () => {
      const key = th.dataset.sort;
      if (state.sort.key === key) {
        state.sort.dir = state.sort.dir === "asc" ? "desc" : "asc";
      } else {
        state.sort = { key, dir: key === "created_at" ? "desc" : "asc" };
      }
      $$("#queue-table th[data-sort]").forEach((h) => h.setAttribute("aria-sort",
        h.dataset.sort === state.sort.key
          ? (state.sort.dir === "asc" ? "ascending" : "descending") : "none"));
      loadQueue();
    });
  });

  // ------------------------------------------------------------------
  // Detail drawer
  // ------------------------------------------------------------------
  function closeDrawer() {
    $("#drawer").classList.add("hidden");
    $("#drawer-backdrop").classList.add("hidden");
  }
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#drawer-backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { closeDrawer(); closeMobileSidebar(); }
  });

  const CURRENCY_FIELDS = new Set(["annual_income", "savings_balance", "loan_amount"]);

  async function openDrawer(id) {
    let item;
    try {
      item = await api("/api/applications/" + id);
    } catch (err) {
      toast("error", "Could not load application", err.message);
      return;
    }
    $("#drawer-title").textContent = id;

    const payloadRows = Object.entries(item.payload).map(([key, value]) => {
      let display = value;
      if (CURRENCY_FIELDS.has(key)) display = "₹" + inr.format(value);
      else if (typeof value === "number") display = inr.format(value);
      else display = fmt(value);
      return `<span class="k">${fmt(key)}</span><span class="v">${display}</span>`;
    }).join("");

    const trail = item.audit_trail.map((entry, index) => {
      const line = index < item.audit_trail.length - 1 ? '<div class="tl-line"></div>' : "";
      const note = entry.detail && entry.detail.note ? `<div class="muted small">${entry.detail.note}</div>` : "";
      return `<div class="tl-item">
        <div class="tl-rail"><div class="tl-dot ${entry.result}"></div>${line}</div>
        <div class="tl-body">
          <div><strong>${STAGE_LABELS[entry.stage] || fmt(entry.stage)}</strong> — ${entry.result}</div>
          <div class="step-code">${entry.reason_code}</div>
          ${note}
          <div class="tl-time">${fmtDate(entry.created_at)}</div>
        </div>
      </div>`;
    }).join("");

    const summary = `<div class="drawer-section">
        <h4>Summary</h4>
        <div class="kv">
          <span class="k">Status</span><span class="v"><span class="status-chip st-${item.status}">${STATUS_LABELS[item.status] || fmt(item.status)}</span></span>
          <span class="k">Risk band</span><span class="v">${item.risk_band ? `<span class="band-chip band-${item.risk_band}">${item.risk_band}</span>` : "—"}</span>
          <span class="k">P(default)</span><span class="v">${item.risk_probability != null ? pct(item.risk_probability) : "—"}</span>
          <span class="k">Decision</span><span class="v">${item.decision ? (STATUS_LABELS[item.decision] || fmt(item.decision)) : "—"}</span>
          <span class="k">Created</span><span class="v">${fmtDate(item.created_at)}</span>
          ${item.decided_at ? `<span class="k">Decided</span><span class="v">${fmtDate(item.decided_at)}</span>` : ""}
        </div>
      </div>`;

    const review = item.status === "pending_review"
      ? `<div class="drawer-section review-box">
          <h4>Officer review</h4>
          <label class="visually-hidden" for="review-note">Decision note</label>
          <textarea id="review-note" rows="2" placeholder="Decision note (optional)"></textarea>
          <div class="review-actions">
            <button class="btn btn-approve" data-review="approve" type="button">
              <svg class="icon icon-sm"><use href="#i-check"/></svg>Approve</button>
            <button class="btn btn-reject" data-review="reject" type="button">
              <svg class="icon icon-sm"><use href="#i-x"/></svg>Reject</button>
          </div>
        </div>`
      : "";

    $("#drawer-body").innerHTML = summary
      + `<div class="drawer-section"><h4>Audit trail</h4><div class="timeline">${trail}</div></div>`
      + `<div class="drawer-section"><h4>Application data</h4><div class="kv">${payloadRows}</div></div>`
      + review;

    $$("[data-review]").forEach((button) => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await api(`/api/applications/${id}/review`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              action: button.dataset.review,
              note: $("#review-note").value,
            }),
          });
          closeDrawer();
          toast("success",
            button.dataset.review === "approve" ? "Application approved" : "Application rejected",
            `${id} moved out of the review queue.`);
          refreshPendingBadge();
          if (!$("#view-queue").classList.contains("hidden")) loadQueue();
          if (!$("#view-overview").classList.contains("hidden")) loadOverview();
        } catch (err) {
          button.disabled = false;
          toast("error", "Review failed", err.message);
        }
      });
    });

    $("#drawer").classList.remove("hidden");
    $("#drawer-backdrop").classList.remove("hidden");
    $("#drawer-close").focus();
  }

  // ------------------------------------------------------------------
  // Metrics
  // ------------------------------------------------------------------
  async function loadMetrics() {
    let data;
    try {
      data = await getMetrics();
    } catch (err) {
      toast("error", "Failed to load metrics", err.message);
      return;
    }
    const c = chartColors();
    const gbm = data.model.gradient_boosting;
    const logistic = data.model.logistic_baseline;
    const simulation = data.model.business_simulation;

    $("#metric-cards").innerHTML = `
      <div class="card metric-card hero">
        <div class="metric-label">Precision on risk flags</div>
        <div class="metric-value">${pct(gbm.precision)}</div>
        <div class="metric-note">headline claim · target ≥ 87%</div>
      </div>
      <div class="card metric-card hero">
        <div class="metric-label">Simulated default reduction</div>
        <div class="metric-value">${simulation.simulated_default_reduction_pct}%</div>
        <div class="metric-note">vs rule-based baseline</div>
      </div>
      <div class="card metric-card">
        <div class="metric-label">Recall</div>
        <div class="metric-value">${pct(gbm.recall)}</div>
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

    makeChart("baseline", $("#baseline-chart"), {
      type: "bar",
      data: {
        labels: ["Precision", "Recall", "F1", "ROC-AUC", "PR-AUC"],
        datasets: [
          { label: "Gradient boosting", data: [gbm.precision, gbm.recall, gbm.f1, gbm.roc_auc, gbm.pr_auc],
            backgroundColor: c.accent, borderRadius: 4, maxBarThickness: 34 },
          { label: "Logistic baseline", data: [logistic.precision, logistic.recall, logistic.f1, logistic.roc_auc, logistic.pr_auc],
            backgroundColor: c.mutedSeries, borderRadius: 4, maxBarThickness: 34 },
        ],
      },
      options: {
        scales: { y: { beginAtZero: true, max: 1, grid: { color: c.grid } }, x: { grid: { display: false } } },
        plugins: { legend: { position: "bottom" } },
      },
    });

    const cm = gbm.confusion_matrix;
    $("#confusion-matrix").innerHTML = `
      <div></div>
      <div class="cm-head">Predicted: no default</div>
      <div class="cm-head">Predicted: default</div>
      <div class="cm-head">Actual: no default</div>
      <div class="cm-cell cm-good"><div class="n">${inr.format(cm.true_negative)}</div><div class="l">true negative</div></div>
      <div class="cm-cell cm-bad"><div class="n">${inr.format(cm.false_positive)}</div><div class="l">false positive</div></div>
      <div class="cm-head">Actual: default</div>
      <div class="cm-cell cm-bad"><div class="n">${inr.format(cm.false_negative)}</div><div class="l">false negative</div></div>
      <div class="cm-cell cm-good"><div class="n">${inr.format(cm.true_positive)}</div><div class="l">true positive</div></div>`;

    const bandCounts = gbm.risk_band_counts;
    const bandOrder = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
    makeChart("band", $("#band-chart"), {
      type: "doughnut",
      data: {
        labels: bandOrder,
        datasets: [{
          data: bandOrder.map((band) => bandCounts[band] || 0),
          backgroundColor: [c.green, c.amber, c.orange, c.red],
          borderColor: c.card, borderWidth: 2,
        }],
      },
      options: { cutout: "60%", plugins: { legend: { position: "bottom" } } },
    });

    $("#simulation-panel").innerHTML = `
      <div class="sim-row"><span class="muted">Rule baseline</span><span class="mono">${simulation.rule_baseline}</span></div>
      <div class="sim-row"><span>Default rate — rule-approved loans</span><strong>${pct(simulation.rule_approved_default_rate, 2)}</strong></div>
      <div class="sim-row"><span>Default rate — model-approved loans</span><strong>${pct(simulation.model_approved_default_rate, 2)}</strong></div>
      <div class="sim-row"><span>Relative reduction</span><span class="sim-highlight">−${simulation.simulated_default_reduction_pct}%</span></div>`;
  }

  // ------------------------------------------------------------------
  // Fairness
  // ------------------------------------------------------------------
  async function loadFairness() {
    let data;
    try {
      data = await getMetrics();
    } catch (err) {
      toast("error", "Failed to load fairness report", err.message);
      return;
    }
    const c = chartColors();
    const fairness = data.fairness;
    const bands = ["low", "mid", "high"];

    makeChart("fairness", $("#fairness-chart"), {
      type: "bar",
      data: {
        labels: ["Low income (<₹5L)", "Mid income (₹5–15L)", "High income (>₹15L)"],
        datasets: [
          { label: "Precision", data: bands.map((b) => fairness.bands[b].precision), backgroundColor: c.accent, borderRadius: 4, maxBarThickness: 36 },
          { label: "Recall", data: bands.map((b) => fairness.bands[b].recall), backgroundColor: c.accentSoft, borderRadius: 4, maxBarThickness: 36 },
          { label: "Approval rate", data: bands.map((b) => fairness.bands[b].approval_rate), backgroundColor: c.mutedSeries, borderRadius: 4, maxBarThickness: 36 },
        ],
      },
      options: {
        scales: { y: { beginAtZero: true, max: 1, grid: { color: c.grid } }, x: { grid: { display: false } } },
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
  let storedTheme = "light";
  let storedSidebar = "0";
  try {
    storedTheme = localStorage.getItem("cl-theme")
      || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    storedSidebar = localStorage.getItem("cl-sidebar") || "0";
  } catch (e) { /* storage unavailable */ }
  document.documentElement.dataset.theme = storedTheme;
  if (storedSidebar === "1") appEl.classList.add("sidebar-collapsed");
  applyChartDefaults();

  buildForm();
  loadPresets().then((presets) => setForm(presets.safe)).catch(() => {});
  refreshPendingBadge();
  route();
})();
