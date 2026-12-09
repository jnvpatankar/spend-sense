const CATEGORIES = [
  "Food",
  "Transport",
  "Shopping",
  "Bills",
  "Rent",
  "Entertainment",
  "Transfers",
  "Other",
];

const state = {
  userId: 1,
  month: null,
  dashboard: null,
  transactions: [],
  rules: [],
  selectedFile: null,
  activeTab: "overview",
};

// ---------------------------------------------------------------------------
// DOM & Formatting Helpers (all text inserted safely via textContent)
// ---------------------------------------------------------------------------
function $(id) {
  return document.getElementById(id);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function formatINR(amount) {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(Number(amount || 0));
}

function showToast(message, isError = false) {
  const region = $("toast-region");
  const toast = el("div", isError ? "toast error" : "toast", message);
  region.appendChild(toast);
  setTimeout(() => toast.remove(), 4200);
}

async function apiFetch(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const errBody = await response.json();
      if (errBody?.detail) detail = errBody.detail;
    } catch {
      // Ignore JSON parse failure
    }
    throw new Error(detail);
  }
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    return response.json();
  }
  return response.text();
}

// ---------------------------------------------------------------------------
// Theme Management
// ---------------------------------------------------------------------------
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("spendsense_theme", theme);
  $("btn-theme").textContent = theme === "dark" ? "☾" : "☀";
  if (state.dashboard) {
    renderCharts(state.dashboard);
  }
}

function initTheme() {
  const saved = localStorage.getItem("spendsense_theme");
  const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (prefersDark ? "dark" : "light"));
}

// ---------------------------------------------------------------------------
// Populate Static Category Selects
// ---------------------------------------------------------------------------
function populateCategorySelects() {
  const selectIds = ["filter-category", "rule-category", "budget-category", "edit-category"];
  for (const id of selectIds) {
    const select = $(id);
    const keepFirst = id === "filter-category";
    while (select.options.length > (keepFirst ? 1 : 0)) {
      select.remove(keepFirst ? 1 : 0);
    }
    for (const cat of CATEGORIES) {
      const opt = document.createElement("option");
      opt.value = cat;
      opt.textContent = cat;
      select.appendChild(opt);
    }
  }
}

// ---------------------------------------------------------------------------
// Data Loading & Real-Time SSE Sync
// ---------------------------------------------------------------------------
async function refreshAll() {
  const monthParam = state.month ? `&month=${encodeURIComponent(state.month)}` : "";
  const [dash, txns, rules] = await Promise.all([
    apiFetch(`/dashboard?user_id=${state.userId}${monthParam}`),
    apiFetch(`/transactions?user_id=${state.userId}`),
    apiFetch("/rules"),
  ]);

  state.dashboard = dash;
  state.month = dash.month;
  state.transactions = txns;
  state.rules = rules;

  renderMonthSelect(dash);
  renderDashboard(dash);
  renderTransactionsTable();
  renderRulesTable(rules);
  renderBudgetsDetail(dash.budgets || []);
}

function connectLiveEvents() {
  const pill = $("live-pill");
  const pillText = $("live-pill-text");
  const source = new EventSource("/events");

  source.addEventListener("connected", () => {
    pill.classList.add("online");
    pillText.textContent = "Live Sync";
  });

  source.addEventListener("dashboard_update", async () => {
    try {
      await refreshAll();
    } catch (err) {
      console.error("Live refresh failed:", err);
    }
  });

  source.onerror = () => {
    pill.classList.remove("online");
    pillText.textContent = "Reconnecting...";
  };
}

// ---------------------------------------------------------------------------
// Renderers
// ---------------------------------------------------------------------------
function renderMonthSelect(dash) {
  const sel = $("month-select");
  const months = dash.available_months?.length ? dash.available_months : [dash.month];
  sel.innerHTML = "";
  for (const m of months) {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    if (m === dash.month) opt.selected = true;
    sel.appendChild(opt);
  }
  $("btn-export").href = `/export/csv?user_id=${state.userId}&month=${encodeURIComponent(dash.month)}`;
}

function renderDashboard(dash) {
  $("kpi-debit").textContent = formatINR(dash.total_debit);
  $("kpi-credit").textContent = formatINR(dash.total_credit);
  const netEl = $("kpi-net");
  netEl.textContent = formatINR(dash.net_flow);
  netEl.className = `kpi-value ${dash.net_flow >= 0 ? "credit" : "debit"}`;
  $("kpi-count").textContent = `${dash.transaction_count} / ${dash.anomalies.length}`;

  // Alerts strip: anomalies + 80%/100% budget warnings
  const alertsStrip = $("alerts-strip");
  alertsStrip.innerHTML = "";

  for (const anom of dash.anomalies) {
    const div = el("div", "alert alert-warning");
    const strong = el("strong", "", `${anom.merchant} (${formatINR(anom.amount)} on ${anom.date}): `);
    div.append(strong, document.createTextNode(anom.anomaly_reason || "Unusual spend detected"));
    alertsStrip.appendChild(div);
  }

  for (const b of dash.budgets) {
    if (b.status === "warning" || b.status === "exceeded") {
      const cls = b.status === "exceeded" ? "alert alert-error" : "alert alert-warning";
      const div = el("div", cls, b.message);
      alertsStrip.appendChild(div);
    }
  }
  alertsStrip.hidden = alertsStrip.children.length === 0;

  const isEmpty = dash.transaction_count === 0;
  $("empty-state").hidden = !isEmpty;
  $("charts-section").hidden = isEmpty;

  if (!isEmpty) {
    renderCharts(dash);
  }

  const ovBudgets = $("overview-budgets-card");
  ovBudgets.hidden = !dash.budgets || dash.budgets.length === 0;
  if (!ovBudgets.hidden) {
    renderBudgetBars($("overview-budgets-list"), dash.budgets);
  }
}

function getPlotlyTheme() {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  return {
    paper_bgcolor: "transparent",
    plot_bgcolor: "transparent",
    font: { color: isDark ? "#e2e8f0" : "#0f172a", family: "Inter, system-ui, sans-serif" },
    gridColor: isDark ? "#1f2937" : "#e2e8f0",
  };
}

function renderCharts(dash) {
  if (typeof window.Plotly === "undefined") return;
  const theme = getPlotlyTheme();
  const cfg = { responsive: true, displayModeBar: false };

  // 1. Spend by Category Donut
  const cats = dash.spend_by_category || [];
  window.Plotly.react(
    "chart-category",
    [
      {
        type: "pie",
        hole: 0.48,
        labels: cats.map((c) => c.category),
        values: cats.map((c) => c.amount),
        textinfo: "label+percent",
        hovertemplate: "%{label}: ₹%{value:,.2f}<extra></extra>",
      },
    ],
    {
      ...theme,
      margin: { t: 10, b: 10, l: 10, r: 10 },
      showlegend: false,
    },
    cfg
  );

  // 2. Top Merchants Horizontal Bar
  const merch = [...(dash.top_merchants || [])].reverse();
  window.Plotly.react(
    "chart-merchants",
    [
      {
        type: "bar",
        orientation: "h",
        x: merch.map((m) => m.amount),
        y: merch.map((m) => m.merchant),
        marker: { color: "#2563eb" },
        hovertemplate: "%{y}: ₹%{x:,.2f}<extra></extra>",
      },
    ],
    {
      ...theme,
      margin: { t: 10, b: 35, l: 130, r: 15 },
      xaxis: { gridcolor: theme.gridColor, tickprefix: "₹" },
      yaxis: { automargin: true },
    },
    cfg
  );

  // 3. Daily Trend
  const daily = dash.daily_trend || [];
  window.Plotly.react(
    "chart-daily",
    [
      {
        type: "bar",
        name: "Debit",
        x: daily.map((d) => d.date),
        y: daily.map((d) => d.debit),
        marker: { color: "#ef4444" },
      },
      {
        type: "bar",
        name: "Credit",
        x: daily.map((d) => d.date),
        y: daily.map((d) => d.credit),
        marker: { color: "#10b981" },
      },
    ],
    {
      ...theme,
      barmode: "group",
      margin: { t: 10, b: 35, l: 55, r: 15 },
      yaxis: { gridcolor: theme.gridColor, tickprefix: "₹" },
      legend: { orientation: "h", y: 1.12 },
    },
    cfg
  );

  // 4. Credit vs Debit
  window.Plotly.react(
    "chart-flow",
    [
      {
        type: "bar",
        x: ["Debit", "Credit"],
        y: [dash.total_debit, dash.total_credit],
        marker: { color: ["#ef4444", "#10b981"] },
        text: [formatINR(dash.total_debit), formatINR(dash.total_credit)],
        textposition: "auto",
      },
    ],
    {
      ...theme,
      margin: { t: 15, b: 35, l: 55, r: 15 },
      yaxis: { gridcolor: theme.gridColor, tickprefix: "₹" },
    },
    cfg
  );
}

function renderBudgetBars(container, budgets) {
  container.innerHTML = "";
  if (!budgets.length) {
    container.appendChild(el("p", "muted", "No monthly budgets configured yet."));
    return;
  }

  for (const b of budgets) {
    const wrap = el("div", "budget-item");
    const head = el("div", "budget-item-head");
    head.append(
      el("span", "", b.category),
      el("span", "", `${formatINR(b.spent)} / ${formatINR(b.monthly_limit)} (${b.usage_pct.toFixed(1)}%)`)
    );

    const track = el("div", "progress-track");
    const fill = el("div", `progress-fill ${b.status !== "ok" ? b.status : ""}`);
    fill.style.width = `${Math.min(100, b.usage_pct)}%`;
    track.appendChild(fill);

    wrap.append(head, track);
    if (b.message) {
      wrap.appendChild(el("p", "muted", b.message));
    }
    container.appendChild(wrap);
  }
}

function renderBudgetsDetail(budgets) {
  renderBudgetBars($("budgets-detail-list"), budgets);
}

function renderTransactionsTable() {
  const search = $("filter-search").value.trim().toLowerCase();
  const cat = $("filter-category").value;
  const type = $("filter-type").value;
  const source = $("filter-source").value;
  const anomOnly = $("filter-anomalies").checked;

  const filtered = state.transactions.filter((tx) => {
    if (cat && tx.category !== cat) return false;
    if (type && tx.type !== type) return false;
    if (source && tx.source !== source) return false;
    if (anomOnly && !tx.is_anomaly) return false;
    if (search) {
      const hay = `${tx.merchant} ${tx.txn_ref || ""} ${tx.account_last4 || ""} ${tx.category}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  $("tx-count-badge").textContent = `${filtered.length} items`;
  const tbody = $("tx-tbody");
  tbody.innerHTML = "";

  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = el("td", "muted", "No transactions match your current filters.");
    td.colSpan = 9;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const tx of filtered) {
    const tr = document.createElement("tr");

    const merchantCell = el("td");
    merchantCell.appendChild(document.createTextNode(tx.merchant));
    if (tx.is_anomaly) {
      const flag = el("span", "badge badge-anomaly", "Anomaly");
      flag.title = tx.anomaly_reason || "Unusual spend";
      merchantCell.appendChild(flag);
    }

    const catCell = el("td");
    catCell.appendChild(el("span", "badge", tx.category));

    const typeCell = el("td", tx.type === "credit" ? "credit" : "debit", tx.type);
    const amtCell = el("td", `num ${tx.type === "credit" ? "credit" : "debit"}`, formatINR(tx.amount));

    const actionsCell = el("td", "actions-cell");
    const editBtn = el("button", "btn btn-secondary btn-sm", "Edit");
    editBtn.type = "button";
    editBtn.addEventListener("click", () => openEditModal(tx));

    const delBtn = el("button", "btn btn-danger btn-sm", "Delete");
    delBtn.type = "button";
    delBtn.addEventListener("click", () => handleDeleteTransaction(tx.id));

    actionsCell.append(editBtn, delBtn);

    tr.append(
      el("td", "", tx.date),
      merchantCell,
      catCell,
      typeCell,
      amtCell,
      el("td", "", tx.source),
      el("td", "", tx.account_last4 ? `••${tx.account_last4}` : "—"),
      el("td", "muted", tx.txn_ref || "—"),
      actionsCell
    );
    tbody.appendChild(tr);
  }
}

function renderRulesTable(rules) {
  const tbody = $("rules-tbody");
  tbody.innerHTML = "";
  if (!rules.length) {
    const tr = document.createElement("tr");
    const td = el("td", "muted", "No custom merchant rules saved yet.");
    td.colSpan = 4;
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const rule of rules) {
    const tr = document.createElement("tr");
    const act = el("td");
    const delBtn = el("button", "btn btn-danger btn-sm", "Remove");
    delBtn.type = "button";
    delBtn.addEventListener("click", async () => {
      try {
        await apiFetch(`/rules/${rule.id}`, { method: "DELETE" });
        showToast(`Removed rule for "${rule.merchant}"`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
    act.appendChild(delBtn);

    tr.append(
      el("td", "", rule.merchant),
      el("td", "", rule.category),
      el("td", "", rule.set_by),
      act
    );
    tbody.appendChild(tr);
  }
}

// ---------------------------------------------------------------------------
// Actions & Event Handlers
// ---------------------------------------------------------------------------
function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    const active = panel.id === `tab-${tabName}`;
    panel.classList.toggle("active", active);
    panel.hidden = !active;
  });
  if (tabName === "overview" && state.dashboard && state.dashboard.transaction_count > 0) {
    setTimeout(() => renderCharts(state.dashboard), 30);
  }
}

async function handleSeedDemo() {
  const btn = $("btn-seed");
  btn.disabled = true;
  try {
    const res = await apiFetch(`/demo/seed?user_id=${state.userId}`, { method: "POST" });
    showToast(`Added ${res.inserted_count} sample transactions (${res.duplicate_count} duplicates skipped).`);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
}

function renderIngestSummary(container, res, label) {
  container.innerHTML = "";
  container.hidden = false;
  const header = el(
    "strong",
    "",
    `${label}: ${res.inserted_count} saved, ${res.duplicate_count} duplicate(s) skipped, ${res.ignored_count} ignored.`
  );
  container.appendChild(header);

  if (res.transactions?.length) {
    const list = el("ul");
    for (const tx of res.transactions.slice(0, 8)) {
      list.appendChild(
        el("li", "", `${tx.date} • ${tx.merchant} • ${formatINR(tx.amount)} (${tx.type}) → ${tx.category}`)
      );
    }
    container.appendChild(list);
  }
}

async function handleSmsSubmit(event) {
  event.preventDefault();
  const smsText = $("sms-textarea").value.trim();
  if (!smsText) return;

  const btn = $("btn-submit-sms");
  btn.disabled = true;
  try {
    const res = await apiFetch("/transactions/sms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sms_text: smsText,
        user_id: state.userId,
        keep_raw_text: $("sms-keep-raw").checked,
      }),
    });
    renderIngestSummary($("sms-result"), res, "SMS Batch");
    showToast(`Saved ${res.inserted_count} transaction(s) from SMS`);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
}

function setSelectedScreenshot(file) {
  state.selectedFile = file || null;
  if (!file) {
    $("ocr-preview-wrap").hidden = true;
    $("btn-submit-ocr").disabled = true;
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    $("ocr-preview").src = reader.result;
    $("ocr-filename").textContent = file.name;
    $("ocr-preview-wrap").hidden = false;
  };
  reader.readAsDataURL(file);
  $("btn-submit-ocr").disabled = false;
}

async function handleOcrSubmit(event) {
  event.preventDefault();
  if (!state.selectedFile) return;

  const btn = $("btn-submit-ocr");
  btn.disabled = true;
  btn.textContent = "Running OCR...";
  try {
    const form = new FormData();
    form.append("file", state.selectedFile);
    form.append("user_id", String(state.userId));
    form.append("keep_raw_text", String($("ocr-keep-raw").checked));

    const res = await apiFetch("/transactions/screenshot", { method: "POST", body: form });
    renderIngestSummary($("ocr-result"), res, "Screenshot OCR");
    showToast(
      res.duplicate_count > 0 && res.inserted_count === 0
        ? "Duplicate payment detected — skipped"
        : `Extracted ${res.inserted_count} transaction from screenshot`
    );
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "Run OCR & Save Transaction";
  }
}

function openEditModal(tx) {
  $("edit-tx-id").value = tx.id;
  $("edit-tx-summary").textContent = `${tx.merchant} • ${formatINR(tx.amount)} • ${tx.date}`;
  $("edit-category").value = tx.category;
  $("edit-create-rule").checked = true;
  $("edit-dialog").showModal();
}

async function handleEditSubmit(event) {
  event.preventDefault();
  const txId = $("edit-tx-id").value;
  const category = $("edit-category").value;
  const createRule = $("edit-create-rule").checked;
  try {
    await apiFetch(`/transactions/${txId}/category`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        category,
        create_rule: createRule,
        apply_to_merchant_history: createRule,
      }),
    });
    $("edit-dialog").close();
    showToast(`Category updated to ${category}`);
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function handleDeleteTransaction(txId) {
  try {
    await apiFetch(`/transactions/${txId}`, { method: "DELETE" });
    showToast("Transaction deleted");
    await refreshAll();
  } catch (err) {
    showToast(err.message, true);
  }
}

// ---------------------------------------------------------------------------
// Initialization
// ---------------------------------------------------------------------------
function bindEvents() {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("btn-theme").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "dark" ? "light" : "dark");
  });

  $("month-select").addEventListener("change", async (e) => {
    state.month = e.target.value;
    await refreshAll();
  });

  $("btn-seed").addEventListener("click", handleSeedDemo);
  $("btn-empty-seed").addEventListener("click", handleSeedDemo);
  $("btn-empty-ingest").addEventListener("click", () => switchTab("ingest"));

  $("btn-fill-sample").addEventListener("click", async () => {
    try {
      $("sms-textarea").value = await apiFetch("/sample-sms");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("sms-form").addEventListener("submit", handleSmsSubmit);
  $("ocr-form").addEventListener("submit", handleOcrSubmit);

  const dropzone = $("dropzone");
  const fileInput = $("ocr-file");
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files?.length) setSelectedScreenshot(e.dataTransfer.files[0]);
  });
  fileInput.addEventListener("change", () => {
    if (fileInput.files?.length) setSelectedScreenshot(fileInput.files[0]);
  });

  ["filter-search", "filter-category", "filter-type", "filter-source", "filter-anomalies"].forEach((id) => {
    $(id).addEventListener("input", renderTransactionsTable);
    $(id).addEventListener("change", renderTransactionsTable);
  });

  $("rule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const merchant = $("rule-merchant").value.trim();
    const category = $("rule-category").value;
    if (!merchant) return;
    try {
      await apiFetch("/rules", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ merchant, category }),
      });
      $("rule-merchant").value = "";
      showToast(`Saved rule: ${merchant} → ${category}`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("budget-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const category = $("budget-category").value;
    const monthlyLimit = Number($("budget-limit").value);
    try {
      await apiFetch("/budgets", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: state.userId, category, monthly_limit: monthlyLimit }),
      });
      showToast(`Budget updated for ${category}`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  const dialog = $("edit-dialog");
  $("edit-form").addEventListener("submit", handleEditSubmit);
  $("edit-cancel").addEventListener("click", () => dialog.close());
  $("edit-cancel-x").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) dialog.close();
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  populateCategorySelects();
  initTheme();
  bindEvents();
  connectLiveEvents();
  try {
    await refreshAll();
  } catch (err) {
    showToast(`Failed to load dashboard: ${err.message}`, true);
  }
});

