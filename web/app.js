const fmtINR = (v) => {
  if (v === null || v === undefined) return "-";
  const abs = Math.abs(v);
  if (abs >= 1e7) return `₹${(v / 1e7).toFixed(2)} Cr`;
  if (abs >= 1e5) return `₹${(v / 1e5).toFixed(2)} L`;
  return `₹${Math.round(v).toLocaleString("en-IN")}`;
};

const qs = () => {
  const p = new URLSearchParams();
  const map = {
    start_month: document.getElementById("f-start").value,
    end_month: document.getElementById("f-end").value,
    region: document.getElementById("f-region").value,
    channel: document.getElementById("f-channel").value,
    category: document.getElementById("f-category").value,
  };
  Object.entries(map).forEach(([k, v]) => {
    if (v && v !== "ALL") p.set(k, v);
  });
  return p;
};

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "Request failed");
  }
  return res.json();
}

function fillSelect(id, items, includeAll = true, defaultVal = null) {
  const el = document.getElementById(id);
  el.innerHTML = "";
  if (includeAll) el.add(new Option("All", "ALL"));
  items.forEach((v) => el.add(new Option(v, v)));
  if (defaultVal && items.includes(defaultVal)) el.value = defaultVal;
}

function renderKPIs(k, anomalyCount) {
  const mom = k.latest_mom_growth_pct === null ? "-" : `${k.latest_mom_growth_pct >= 0 ? "+" : ""}${k.latest_mom_growth_pct}% MoM`;
  const cards = [
    ["Net Revenue", fmtINR(k.net_revenue), mom],
    ["Gross Margin", `${k.gross_margin_pct}%`, fmtINR(k.gross_profit)],
    ["Contribution Margin", fmtINR(k.contribution_margin), `${k.contribution_margin_pct}% of net rev`],
    ["Active Customers", k.active_customers.toLocaleString("en-IN"), `AOV ${fmtINR(k.aov)}`],
    ["Blended ROAS", `${k.roas}x`, `CAC ${fmtINR(k.blended_cac)}`],
    ["Margin Anomalies", String(anomalyCount), "Rolling 6M |Z| >= 2.0"],
  ];
  document.getElementById("kpi-grid").innerHTML = cards
    .map(
      ([label, val, sub]) => `
      <div class="bg-white border border-slate-200 rounded p-3">
        <div class="text-xs text-slate-500">${label}</div>
        <div class="text-lg font-semibold mt-0.5 num">${val}</div>
        <div class="text-[11px] text-slate-500 mt-0.5 num">${sub}</div>
      </div>`
    )
    .join("");
}

function renderOverview(data) {
  const t = data.monthly_trend;
  Plotly.newPlot(
    "chart-trend",
    [
      { x: t.map((r) => r.month_label), y: t.map((r) => r.net_revenue), name: "Net Revenue", type: "bar", marker: { color: "#cbd5e1" } },
      { x: t.map((r) => r.month_label), y: t.map((r) => r.contribution_margin), name: "Contribution", type: "scatter", mode: "lines+markers", line: { color: "#0f172a", width: 2 } },
    ],
    { margin: { t: 10, r: 10, b: 40, l: 55 }, legend: { orientation: "h", y: 1.12 }, yaxis: { tickprefix: "₹" } },
    { responsive: true, displayModeBar: false }
  );

  const ch = data.channel_mix;
  Plotly.newPlot(
    "chart-channel",
    [
      { x: ch.map((r) => r.channel), y: ch.map((r) => r.contribution_margin), name: "Contribution", type: "bar", marker: { color: "#334155" } },
    ],
    { margin: { t: 10, r: 10, b: 45, l: 55 }, yaxis: { tickprefix: "₹" } },
    { responsive: true, displayModeBar: false }
  );

  document.getElementById("tbl-regions").innerHTML = data.region_mix
    .map(
      (r) => `<tr>
        <td class="py-2 font-medium">${r.region}</td>
        <td class="py-2 text-right">${r.orders.toLocaleString("en-IN")}</td>
        <td class="py-2 text-right">${fmtINR(r.net_revenue)}</td>
        <td class="py-2 text-right">${fmtINR(r.gross_profit)}</td>
        <td class="py-2 text-right">${r.gross_margin_pct}%</td>
      </tr>`
    )
    .join("");
}

async function loadBridge() {
  const p = qs();
  p.set("p1_start", document.getElementById("b-p1s").value);
  p.set("p1_end", document.getElementById("b-p1e").value);
  p.set("p2_start", document.getElementById("b-p2s").value);
  p.set("p2_end", document.getElementById("b-p2e").value);
  const d = await api(`/api/margin-bridge?${p.toString()}`);

  document.getElementById("bridge-check").textContent = `Delta: ${fmtINR(d.total_delta)} | Reconciliation diff: ₹${d.reconciliation_diff}`;
  Plotly.newPlot(
    "chart-bridge",
    [
      {
        type: "waterfall",
        x: d.steps.map((s) => s.name),
        y: d.steps.map((s) => s.value),
        measure: d.steps.map((s) => s.type),
        increasing: { marker: { color: "#15803d" } },
        decreasing: { marker: { color: "#b91c1c" } },
        totals: { marker: { color: "#0f172a" } },
        textposition: "outside",
        text: d.steps.map((s) => fmtINR(s.value)),
      },
    ],
    { margin: { t: 20, r: 15, b: 55, l: 60 }, yaxis: { tickprefix: "₹" } },
    { responsive: true, displayModeBar: false }
  );
}

function renderCohortsAndRFM(coh, rfm) {
  const xLabels = Array.from({ length: coh.max_months }, (_, i) => `M${i}`);
  const yLabels = coh.cohorts.map((c) => `${c.cohort_month} (n=${c.cohort_size})`);
  const zVals = coh.cohorts.map((c) => c.retention);

  Plotly.newPlot(
    "chart-cohorts",
    [{ z: zVals, x: xLabels, y: yLabels, type: "heatmap", colorscale: "Blues", hovertemplate: "%{y} | %{x}: %{z}%<extra></extra>" }],
    { margin: { t: 10, r: 20, b: 35, l: 130 }, yaxis: { autorange: "reversed" } },
    { responsive: true, displayModeBar: false }
  );

  const segs = rfm.segments;
  Plotly.newPlot(
    "chart-rfm",
    [{ x: segs.map((s) => s.segment), y: segs.map((s) => s.total_revenue), type: "bar", marker: { color: "#475569" } }],
    { margin: { t: 10, r: 10, b: 45, l: 55 }, yaxis: { tickprefix: "₹" } },
    { responsive: true, displayModeBar: false }
  );

  document.getElementById("tbl-rfm").innerHTML = segs
    .map(
      (s) => `<tr>
        <td class="py-2 font-medium">${s.segment}</td>
        <td class="py-2 text-right">${s.customer_count.toLocaleString("en-IN")}</td>
        <td class="py-2 text-right">${s.avg_recency_days}</td>
        <td class="py-2 text-right">${s.avg_frequency}</td>
        <td class="py-2 text-right">${fmtINR(s.total_revenue)}</td>
        <td class="py-2 text-right">${s.revenue_share_pct}%</td>
      </tr>`
    )
    .join("");
}

function renderPricingAndAnomalies(elList, anomalies) {
  document.getElementById("tbl-elasticity").innerHTML = elList
    .map(
      (e) => `<tr>
        <td class="py-2 font-medium">${e.category}</td>
        <td class="py-2 text-right">${e.elasticity}</td>
        <td class="py-2 text-right">${e.r_squared}</td>
        <td class="py-2 text-right">${e.gross_margin_pct}%</td>
        <td class="py-2">${e.tier}</td>
      </tr>`
    )
    .join("");

  document.getElementById("tbl-anomalies").innerHTML = anomalies.length
    ? anomalies
        .map(
          (a) => `<tr>
            <td class="py-2">${a.month_label}</td>
            <td class="py-2 font-mono">${a.sku_code}</td>
            <td class="py-2">${a.product_name}</td>
            <td class="py-2 text-right">${a.avg_discount_pct}% <span class="text-slate-400">(${a.baseline_discount_pct}%)</span></td>
            <td class="py-2 text-right">${a.gross_margin_pct}% <span class="text-slate-400">(${a.baseline_margin_pct}%)</span></td>
            <td class="py-2 text-right font-semibold">${a.margin_z}</td>
            <td class="py-2"><span class="px-1.5 py-0.5 rounded text-[10px] font-semibold ${a.severity === "CRITICAL" ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-800"}">${a.severity}</span></td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="py-4 text-center text-slate-400">No anomalies flagged for the active filter slice.</td></tr>`;
}

function renderAudit(health, logs) {
  document.getElementById("db-counts").innerHTML = Object.entries(health.tables)
    .map(
      ([tbl, n]) => `<div class="bg-slate-50 border border-slate-200 rounded p-2">
        <div class="text-slate-500 font-mono text-[11px]">${tbl}</div>
        <div class="text-sm font-semibold mt-0.5">${n.toLocaleString("en-IN")}</div>
      </div>`
    )
    .join("");

  document.getElementById("tbl-audit").innerHTML = logs
    .map(
      (r) => `<tr>
        <td class="py-2">#${r.run_id}</td>
        <td class="py-2">${r.run_timestamp.slice(0, 19).replace("T", " ")}</td>
        <td class="py-2 font-mono">${r.source_name}</td>
        <td class="py-2 text-right">${r.rows_received}</td>
        <td class="py-2 text-right">${r.rows_loaded}</td>
        <td class="py-2 text-right">${r.rows_rejected}</td>
        <td class="py-2 font-semibold">${r.status}</td>
        <td class="py-2 text-slate-600">${r.notes}</td>
      </tr>`
    )
    .join("");
}

async function refreshAll() {
  const q = qs().toString();
  const [ov, coh, rfm, el, anom, health, logs] = await Promise.all([
    api(`/api/overview?${q}`),
    api(`/api/cohorts?${q}`),
    api(`/api/rfm?${q}`),
    api(`/api/elasticity?${q}`),
    api(`/api/anomalies?${q}`),
    api("/api/health"),
    api("/api/audit-log"),
  ]);
  renderKPIs(ov.kpis, anom.length);
  renderOverview(ov);
  renderCohortsAndRFM(coh, rfm);
  renderPricingAndAnomalies(el, anom);
  renderAudit(health, logs);
  await loadBridge();
}

async function init() {
  const f = await api("/api/filters");
  fillSelect("f-start", f.months, true);
  fillSelect("f-end", f.months, true);
  fillSelect("f-region", f.regions, true);
  fillSelect("f-channel", f.channels, true);
  fillSelect("f-category", f.categories, true);

  fillSelect("b-p1s", f.months, false, f.months[6] || f.months[0]);
  fillSelect("b-p1e", f.months, false, f.months[11] || f.months[0]);
  fillSelect("b-p2s", f.months, false, f.months[18] || f.months[0]);
  fillSelect("b-p2e", f.months, false, f.months[f.months.length - 1]);
  fillSelect("sim-cat", f.categories, false, f.categories[0]);

  ["f-start", "f-end", "f-region", "f-channel", "f-category"].forEach((id) => {
    document.getElementById(id).addEventListener("change", refreshAll);
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
      btn.classList.add("active");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.remove("hidden");
      window.dispatchEvent(new Event("resize"));
    });
  });

  document.getElementById("btn-bridge-run").addEventListener("click", loadBridge);

  document.getElementById("btn-sim").addEventListener("click", async () => {
    const out = document.getElementById("sim-result");
    try {
      const res = await api("/api/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          category: document.getElementById("sim-cat").value,
          price_change_pct: Number(document.getElementById("sim-price").value),
          discount_change_pp: Number(document.getElementById("sim-disc").value),
          start_month: document.getElementById("f-start").value,
          end_month: document.getElementById("f-end").value,
          region: document.getElementById("f-region").value,
          channel: document.getElementById("f-channel").value,
        }),
      });
      out.innerHTML = `
        <div class="grid grid-cols-3 gap-2 num">
          <div><span class="text-slate-500">Units Delta</span><div class="font-semibold">${res.delta.units >= 0 ? "+" : ""}${res.delta.units.toLocaleString("en-IN")} (${res.delta.units_pct}%)</div></div>
          <div><span class="text-slate-500">Net Rev Delta</span><div class="font-semibold">${fmtINR(res.delta.net_revenue)} (${res.delta.net_revenue_pct}%)</div></div>
          <div><span class="text-slate-500">Gross Profit Delta</span><div class="font-semibold">${fmtINR(res.delta.gross_profit)} (${res.delta.gross_profit_pct}%)</div></div>
        </div>
        <div class="mt-2 text-slate-500">Elasticity used: ${res.elasticity} | Effective price change: ${res.effective_price_change_pct}% | New GM: ${res.projected.gross_margin_pct}%</div>`;
    } catch (e) {
      out.textContent = e.message;
    }
  });

  document.getElementById("btn-excel").addEventListener("click", () => {
    window.location.href = `/api/export/excel?${qs().toString()}`;
  });
  document.getElementById("btn-bi").addEventListener("click", () => {
    window.location.href = "/api/export/bi-pack";
  });

  const modal = document.getElementById("upload-modal");
  document.getElementById("btn-upload-open").addEventListener("click", () => {
    modal.classList.remove("hidden");
    modal.classList.add("flex");
  });
  document.getElementById("btn-upload-close").addEventListener("click", () => {
    modal.classList.add("hidden");
    modal.classList.remove("flex");
  });

  document.getElementById("btn-upload-go").addEventListener("click", async () => {
    const out = document.getElementById("up-out");
    const file = document.getElementById("up-file").files[0];
    const key = document.getElementById("up-key").value;
    if (!file) {
      out.classList.remove("hidden");
      out.textContent = "Choose a CSV file first.";
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await api("/api/etl/upload", { method: "POST", headers: { "X-API-Key": key }, body: fd });
      out.classList.remove("hidden");
      out.textContent = JSON.stringify(res, null, 2);
      await refreshAll();
    } catch (e) {
      out.classList.remove("hidden");
      out.textContent = e.message;
    }
  });

  await refreshAll();
}

init();