"use strict";
// AI Customer 360 front end. Plain JS, no build step. The token lives in sessionStorage (cleared when the tab closes).
const $ = s => document.querySelector(s);
const main = $("#main");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const rm = n => "RM " + Number(n).toLocaleString("en-MY", {maximumFractionDigits: 0});
const pct = p => p == null ? "–" : Math.round(p * 100) + "%";
const ICON = {high: "▲", negative: "▲", cancel_threat: "▲", failed: "✕", denied: "✕", medium: "●", partial: "●", complaint: "●",
              low: "✓", positive: "✓", success: "✓", praise: "✓", allowed: "✓", ok: "✓"};
const chip = (cls, text) => `<span class="chip ${esc(cls)}">${ICON[cls] ? ICON[cls] + " " : ""}${esc(text ?? cls)}</span>`;
const S = {token: sessionStorage.getItem("c360_token"), org: sessionStorage.getItem("c360_org"), me: null};

const NAV = [
  ["overview", "Executive overview", "view_overview"], ["customers", "Customers", "view_customers"],
  ["activity", "Customer activity", "view_customers"], ["insights", "AI insights", ["view_customers", "view_ai_quality"]],
  ["recommendations", "Recommendations", "decide_recommendation"],
  ["integrations", "Integrations", "view_integrations"], ["audit", "Security & audit", "view_audit"], ["settings", "Settings", "view_settings"],
];

class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }
async function api(path, opts = {}) {
  const headers = {"Content-Type": "application/json"};
  if (S.token) headers.Authorization = "Bearer " + S.token;
  if (S.org) headers["X-Org-Id"] = S.org;
  const r = await fetch(path, {...opts, headers});
  if (r.status === 401 && S.token) { signOutLocal("Your session ended. Please sign in again."); throw new ApiError(401, "signed out"); }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new ApiError(r.status, typeof m === "string" ? m : JSON.stringify(m)); }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r.text();
}
const perms = () => (S.me?.orgs.find(o => o.org_id === S.org)?.permissions) || [];
const can = p => Array.isArray(p) ? p.some(x => perms().includes(x)) : perms().includes(p);
const role = () => S.me?.orgs.find(o => o.org_id === S.org)?.role;

function errorBox(e) {
  if (e.status === 401) return "";
  const msg = e.status === 403 ? "You do not have permission to see this." : e.status === 404 ? "Not found (or not available to you)." : "Something went wrong: " + e.message;
  return `<div class="banner bad" role="alert">${esc(msg)}</div>`;
}
const loading = (n = 3) => `<div class="grid kpis" aria-busy="true">${"<div class='skel'></div>".repeat(n)}</div>`;
const empty = t => `<p class="muted">${esc(t)}</p>`;

// ---------------------------------------------------------------- tooltip (hover + keyboard focus)
const tip = $("#tip");
document.addEventListener("mousemove", e => {
  const t = e.target.closest?.("[data-tip]");
  if (!t) { tip.style.display = "none"; return; }
  tip.textContent = t.dataset.tip; tip.style.display = "block";
  tip.style.left = Math.min(e.clientX + 12, innerWidth - 290) + "px"; tip.style.top = (e.clientY + 14) + "px";
});

// ---------------------------------------------------------------- sign-in
async function signInPage(note) {
  $("#nav").innerHTML = ""; $("#orgwrap").hidden = true; $("#signout").hidden = true; $("#who").textContent = "";
  main.innerHTML = loading(1);
  let users = [];
  try { users = await api("/api/dev/users"); } catch (e) { main.innerHTML = errorBox(e); return; }
  main.innerHTML = `<h1>Sign in</h1>
    ${note ? `<div class="banner warn">${esc(note)}</div>` : ""}
    <p class="muted">Development sign-in: pick a fictional demo user. There are no passwords here; in production this is replaced by
    Firebase Authentication (or Microsoft Entra ID) and the server verifies the ID token. Roles come from the app's own membership records.</p>
    <div class="users">${users.map(u => `<button data-user="${esc(u.user_id)}" ${u.status !== "active" ? "aria-describedby='inact'" : ""}>
      <strong>${esc(u.name)}</strong><br><span class="small muted">${u.orgs.map(o => esc(o.org_id + ": " + o.role + (o.status !== "active" ? " (inactive)" : ""))).join(", ")}</span></button>`).join("")}</div>
    <p class="small muted" id="inact">Ivan is deactivated: signing in as Ivan is refused (try it).</p>`;
  main.querySelectorAll("[data-user]").forEach(b => b.addEventListener("click", async () => {
    try {
      const r = await api("/api/dev/login", {method: "POST", body: JSON.stringify({user_id: b.dataset.user})});
      S.token = r.token; sessionStorage.setItem("c360_token", r.token);
      await loadMe(); location.hash = "#/" + (NAV.find(n => can(n[2]))?.[0] || "overview"); route();
    } catch (e) { main.insertAdjacentHTML("afterbegin", `<div class="banner bad" role="alert">Sign-in refused: ${esc(e.message)}</div>`); }
  }));
}
async function loadMe() {
  S.me = await api("/api/me");
  if (!S.me.orgs.find(o => o.org_id === S.org)) S.org = S.me.orgs[0]?.org_id || null;
  sessionStorage.setItem("c360_org", S.org || "");
  const sel = $("#org");
  sel.innerHTML = S.me.orgs.map(o => `<option value="${esc(o.org_id)}" ${o.org_id === S.org ? "selected" : ""}>${esc(o.name)}</option>`).join("");
  $("#orgwrap").hidden = S.me.orgs.length < 2;
  $("#who").textContent = `${S.me.name} · ${role() || "no access"}`;
  $("#signout").hidden = false;
  drawNav();
}
$("#org").addEventListener("change", e => { S.org = e.target.value; sessionStorage.setItem("c360_org", S.org); loadMe().then(() => { location.hash = "#/" + (NAV.find(n => can(n[2]))?.[0] || ""); route(); }); });
function signOutLocal(note) { S.token = null; S.me = null; sessionStorage.removeItem("c360_token"); signInPage(note); }
$("#signout").addEventListener("click", async () => { try { await api("/api/logout", {method: "POST"}); } catch {} signOutLocal("Signed out. The old token is revoked on the server."); });
function drawNav() {
  const cur = location.hash.split("/")[1] || "";
  $("#nav").innerHTML = NAV.filter(n => can(n[2])).map(n => `<a href="#/${n[0]}" class="${cur === n[0] || (cur === "customer" && n[0] === "customers") ? "on" : ""}">${n[1]}</a>`).join("");
}

// ---------------------------------------------------------------- charts
function barChart(points, key, label, tipFn, h = 190) {
  if (!points.length) return empty("No data in this period.");
  const w = 640, pad = {l: 52, r: 8, t: 10, b: 26}, max = Math.max(...points.map(p => p[key]), 1);
  const step = Math.pow(10, Math.floor(Math.log10(max))), top = Math.ceil(max / step) * step, bw = (w - pad.l - pad.r) / points.length;
  let s = `<svg viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="Bar chart">`;
  for (let i = 0; i <= 4; i++) { const y = pad.t + (h - pad.t - pad.b) * (1 - i / 4), v = top * i / 4;
    s += `<line x1="${pad.l}" x2="${w - pad.r}" y1="${y}" y2="${y}" stroke="var(--line)"/><text x="${pad.l - 6}" y="${y + 4}" text-anchor="end">${v >= 1000 ? (v / 1000).toLocaleString() + "k" : v}</text>`; }
  points.forEach((p, i) => { const v = p[key], bh = (h - pad.t - pad.b) * v / top, x = pad.l + i * bw + 2, y = h - pad.b - bh, bwi = Math.max(bw - 4, 2);
    s += `<g data-tip="${esc(tipFn(p))}"><rect x="${pad.l + i * bw}" y="${pad.t}" width="${bw}" height="${h - pad.t - pad.b}" fill="transparent"/>` +
      (bh > 4 ? `<path d="M${x},${h - pad.b} V${y + 4} a4,4 0 0 1 4,-4 H${x + bwi - 4} a4,4 0 0 1 4,4 V${h - pad.b} Z" fill="${p.partial ? "var(--bar2)" : "var(--bar)"}"/>` : `<rect x="${x}" y="${y}" width="${bwi}" height="${bh}" fill="var(--bar)"/>`) + `</g>`;
    if (points.length <= 13 || i % 2 === 0) s += `<text x="${pad.l + i * bw + bw / 2}" y="${h - 8}" text-anchor="middle">${esc(label(p))}</text>`; });
  return s + "</svg>";
}
function fillMonths(list, asOf) {
  const have = Object.fromEntries(list.map(x => [x.month, x.sales_rm])), out = [];
  const end = new Date(asOf + "T00:00:00");
  for (let i = 11; i >= 0; i--) { const d = new Date(end.getFullYear(), end.getMonth() - i, 1);
    const k = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0"); out.push({month: k, sales_rm: have[k] || 0, partial: i === 0}); }
  return out;
}
const mon = m => new Date(m + "-01T00:00:00").toLocaleString("en", {month: "short"}) + (m.endsWith("-01") ? " " + m.slice(2, 4) : "");

function kpiCard(k) {
  const delta = k.compare && k.compare.value ? Math.round((k.value - k.compare.value) / k.compare.value * 100) : null;
  return `<div class="card kpi"><div class="l">${esc(k.label)}</div><div class="v">${k.unit === "RM" ? rm(k.value) : esc(k.value)}
    <span class="small muted">${k.unit !== "RM" ? esc(k.unit) : ""}</span></div>
    ${delta != null ? `<div class="small ${delta < 0 ? "down" : ""}">${delta < 0 ? "▼" : "▲"} ${Math.abs(delta)}% vs ${esc(k.compare.label)} (${rm(k.compare.value)})</div>` : ""}
    <details><summary>Definition &amp; source</summary><dl><dt>Means</dt><dd>${esc(k.definition)}</dd><dt>Source</dt><dd>${esc(k.source)}</dd>
    <dt>Window</dt><dd>${esc(k.window)}</dd><dt>Updated</dt><dd>${esc(k.updated || "never")}</dd></dl></details></div>`;
}

// ---------------------------------------------------------------- pages
function freshnessNote(f) {
  if (!f || !f.last_run) return `<div class="banner warn" role="status">CRM has never been synced.</div>`;
  let out = "";
  if (f.stale) out += `<div class="banner bad" role="status">Data may be stale: no successful CRM sync in the last ${f.stale_after_hours} hours (last success: ${esc(f.last_success || "never")}).</div>`;
  if (f.last_run.status !== "success") out += `<div class="banner warn" role="status">Last CRM sync was <b>${esc(f.last_run.status)}</b> (${esc(f.last_run.finished)}). Records from these tables may be out of date: ${esc(Object.keys(JSON.parse(f.last_run.errors || "{}")).join(", ") || "all")}.</div>`;
  return out;
}
function themeBars(t) {
  const e = Object.entries(t || {}); if (!e.length) return empty("No negative messages in this period.");
  const max = Math.max(...e.map(x => x[1]));
  return `<table><tbody>${e.map(([k, v]) => `<tr><td style="width:45%">${esc(k)}</td><td><div class="meter" style="margin:4px 0" data-tip="${esc(k)}: ${v}"><i style="width:${v / max * 100}%;background:var(--bar)"></i></div></td><td class="num">${v}</td></tr>`).join("")}</tbody></table>`;
}
async function overviewPage(params) {
  const segment = params?.get("segment") || "";
  main.innerHTML = loading(5);
  const d = await api("/api/overview?" + new URLSearchParams({segment}));
  const f = d.freshness, sync = f.last_run;
  const syncNote = freshnessNote(f);
  const cs = d.case_sentiment, tot = cs.reduce((a, m) => ({n: a.n + m.negative, u: a.u + m.neutral, p: a.p + m.positive}), {n: 0, u: 0, p: 0});
  const all = tot.n + tot.u + tot.p || 1;
  main.innerHTML = `<div class="row"><h1>${esc(d.org.name)}</h1><span class="grow"></span>
      <label class="small">Segment <select id="seg" aria-label="Filter by segment"><option value="">All segments</option>${d.segment_options.map(s => `<option ${s === segment ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label></div>
    <p class="muted small">${esc(d.org.about)} · data as of ${esc(d.as_of)} · last successful CRM sync ${esc(f.last_success || "never")}
      ${sync ? " · last run " + chip(sync.status) : ""} · ${f.failed_or_partial_30d} failed or partial sync(s) in 30 days</p>${syncNote}
    ${segment ? `<div class="banner info">Showing segment <b>${esc(segment)}</b> only. <a href="#/overview">Show all</a></div>` : ""}
    <div class="grid kpis">${d.kpis.map(kpiCard).join("")}</div>
    <div class="grid two" style="margin-top:14px">
      <div class="card"><h2>Monthly sales</h2><p class="small muted">Last 12 months. The lighter bar is the current month (not finished yet).</p>
        ${barChart(d.monthly_sales, "sales_rm", p => mon(p.month), p => `${p.month}${p.partial ? " (so far)" : ""}: ${rm(p.sales_rm)} · ${p.orders} orders · ${p.buying_accounts} customers`)}</div>
      <div class="card"><h2>Support message sentiment, 12 months</h2>
        <div class="stack" role="img" aria-label="Negative ${tot.n}, neutral ${tot.u}, positive ${tot.p}">
          <span style="flex:${tot.n};background:var(--bad)" data-tip="Negative: ${tot.n}"></span><span style="flex:${tot.u};background:var(--neu)" data-tip="Neutral: ${tot.u}"></span><span style="flex:${tot.p};background:var(--good)" data-tip="Positive: ${tot.p}"></span></div>
        <div class="legend"><span><i class="sw" style="background:var(--bad)"></i>Negative ${tot.n} (${pct(tot.n / all)})</span><span><i class="sw" style="background:var(--neu)"></i>Neutral ${tot.u}</span><span><i class="sw" style="background:var(--good)"></i>Positive ${tot.p}</span></div>
        <p class="small muted">Classified by model (see AI insights for its measured accuracy). Hover the bar for counts.</p>
        <h2 style="margin-top:14px">What negative messages are about (90 days)</h2>${themeBars(d.negative_themes_90d)}
        <p class="small muted">Themes come from simple keyword rules (code, not AI); one message can have several.</p>
        <h2 style="margin-top:14px">Health by segment</h2>
        <div class="scroll"><table><thead><tr><th>Segment</th><th class="num">Customers</th><th class="num">High risk</th><th class="num">Medium</th><th class="num">Inactive</th></tr></thead>
        <tbody>${d.segments.map(s => `<tr><td>${esc(s.segment)}</td><td class="num">${s.accounts}</td><td class="num">${s.high_risk}</td><td class="num">${s.medium_risk}</td><td class="num">${s.inactive}</td></tr>`).join("")}</tbody></table></div>
        <div class="row" style="margin-top:10px">${can("export_aggregate") ? `<button class="ghost" id="exp">Export segment table (CSV)</button><span class="small muted">Aggregates only; the export is logged.</span>` : ""}</div>
      </div></div>
    ${d.can_open_customers ? `<p><a href="#/customers?band=high">Open the high-risk customer list →</a></p>` : `<p class="small muted">Your role sees aggregates only. Customer-level records are limited to sales and support roles.</p>`}`;
  $("#seg").addEventListener("change", e => { location.hash = "#/overview" + (e.target.value ? "?segment=" + encodeURIComponent(e.target.value) : ""); });
  $("#exp")?.addEventListener("click", async () => {
    const r = await fetch("/api/export/segments.csv", {headers: {Authorization: "Bearer " + S.token, "X-Org-Id": S.org}});
    const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = `segment_health_${S.org}.csv`; a.click();
  });
}

async function customersPage(params) {
  const q = params.get("q") || "", band = params.get("band") || "", segment = params.get("segment") || "", owner = params.get("owner") || "", page = +params.get("page") || 1;
  main.innerHTML = `<h1>Customers</h1>` + loading(1);
  const d = await api(`/api/customers?${new URLSearchParams({q, band, segment, owner, page, size: 25})}`);
  const pages = Math.max(1, Math.ceil(d.total / d.size));
  main.innerHTML = `<h1>Customers</h1>
    ${d.scope === "assigned" ? `<div class="banner info">You see only the customers assigned to you (${d.total}).</div>` : ""}
    <form class="filters" id="f" role="search"><input type="search" name="q" value="${esc(q)}" placeholder="Search name or account number" aria-label="Search customers">
      <select name="band" aria-label="Risk band"><option value="">All risk levels</option>${["high", "medium", "low", "inactive"].map(b => `<option ${b === band ? "selected" : ""}>${b}</option>`).join("")}</select>
      <select name="segment" aria-label="Segment"><option value="">All segments</option>${(d.segments || []).map(s => `<option ${s === segment ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
      <select name="owner" aria-label="Owner"><option value="">All owners</option>${(d.owners || []).map(s => `<option ${s === owner ? "selected" : ""}>${esc(s)}</option>`).join("")}</select>
      <button>Apply</button></form>
    ${!d.items.length ? empty("No customers match these filters.") : `<div class="card scroll"><table><thead><tr><th>Customer</th><th>Segment</th><th>Owner</th><th>Last activity</th><th>Churn estimate</th></tr></thead><tbody>
      ${d.items.map(c => `<tr><td><a href="#/customer/${esc(c.account_number)}">${esc(c.name)}</a><div class="small muted">${esc(c.account_number)} · ${esc(c.region)}${c.crm_status === "inactive" ? " · CRM: inactive" : ""}</div></td>
        <td>${esc(c.segment)}</td><td>${esc(c.owner_name)}</td><td>${esc(c.last_activity || "–")}</td>
        <td>${c.band ? chip(c.band, c.band === "inactive" ? "inactive" : `${c.band} · ${pct(c.probability)}`) : "–"}</td></tr>`).join("")}</tbody></table>
      <div class="pager"><span class="small muted">${d.total} customers · page ${d.page} of ${pages}</span>
        <button class="ghost" id="prev" ${d.page <= 1 ? "disabled" : ""}>Previous</button><button class="ghost" id="next" ${d.page >= pages ? "disabled" : ""}>Next</button></div></div>`}`;
  const go = p => { const f = new FormData($("#f")); f.set("page", p); location.hash = "#/customers?" + new URLSearchParams(f); };
  $("#f").addEventListener("submit", e => { e.preventDefault(); go(1); });
  $("#prev")?.addEventListener("click", () => go(d.page - 1)); $("#next")?.addEventListener("click", () => go(d.page + 1));
}

function briefHtml(b) {
  if (!b) return `<p class="muted small">No brief yet. The brief is written by a small local AI model from this customer's records only; every point links to its source.</p>`;
  const note = b.status === "ok" ? `Numbers written by code; message summaries by ${esc(b.model_version)}, checked by code (source exists, numbers match). Click a source to see it.` :
    `The AI answer did not pass the checks${b.error ? " (" + esc(b.error) + ")" : ""}, so these are plain facts written by code.`;
  return `<ul class="plain">${b.bullets.map(x => `<li>${esc(x.text)} <span class="src" data-tip="${x.by === "ai" ? "Sentence written by the AI from the linked record, then checked by code" : "Written by code straight from the record"}">${x.by === "ai" ? "AI" : "code"}</span>${x.sources.map(s => `<a class="src" href="#src-${esc(s)}" data-src="${esc(s)}">${esc(s)}</a>`).join("")}</li>`).join("")}</ul>
    <p class="small muted">${chip(b.status, b.status === "ok" ? "AI brief" : "code fallback")} ${note} Sources retrieved ${esc(b.retrieved_at)}.
    ${b.rejected?.length ? `${b.rejected.length} AI point(s) were dropped by the checks: ${b.rejected.map(r => esc(r.reason)).join("; ")}.` : ""}</p>`;
}

async function customerPage(num) {
  main.innerHTML = loading(3);
  const d = await api("/api/customers/" + encodeURIComponent(num));
  const a = d.account, h = d.health, P = d.permissions;
  const thr = h?.threshold ?? 0.5;
  main.innerHTML = `<p><a href="#/customers">← Customers</a></p>
    <div class="row"><h1>${esc(a.name)}</h1>${h ? chip(h.band, h.band === "inactive" ? "inactive customer" : h.band + " churn risk") : ""}</div>
    <p class="muted small">${esc(a.account_number)} · ${esc(a.segment)} · ${esc(a.region)} · owner ${esc(a.owner_name)} · CRM status ${esc(a.crm_status)} ·
      <a href="${esc(a.crm_link)}" rel="noopener" data-tip="Link to the record in Dynamics 365 (simulated environment, so it will not open)">open in CRM</a> · synced ${esc(a.synced_at)}</p>
    <div class="grid two">
      <div class="card"><div class="row"><h2 style="margin:0">Customer brief</h2><span class="grow"></span>
        ${P.brief ? `<button id="gen">Generate customer brief</button>` : ""}</div><div id="brief" aria-live="polite" style="margin-top:8px">${briefHtml(d.last_brief)}</div></div>
      <div class="card"><h2>Churn estimate</h2>${!h || h.probability == null ? `<p>${h ? esc(h.signals.map(s => s[1]).join("; ")) : "Not scored."} This customer is not scored because they have not ordered for over 120 days.</p>` : `
        <div class="big">${pct(h.probability)}</div><div class="small muted">estimated chance of <b>no order in the next 90 days</b></div>
        <div class="meter" data-tip="Estimate ${pct(h.probability)}; alert line at ${pct(thr)}"><i style="width:${h.probability * 100}%;background:var(${h.band === "high" ? "--bad" : h.band === "medium" ? "--warn" : "--good"})"></i><b style="left:${thr * 100}%"></b></div>
        <div class="small muted">Black line = alert threshold ${pct(thr)}. This is an estimate, not a certainty: see AI insights for how often the model is right.</div>
        <h3>Why (signals)</h3>${h.signals.length ? `<ul class="plain">${h.signals.map(s => `<li>${esc(s[1])}</li>`).join("")}</ul>` : `<p class="small muted">No warning signs.</p>`}
        <p class="small muted">Model ${esc(h.model_version)} · scored ${esc(h.as_of)} · rule score ${h.rule_score}/100
        ${P.flag ? ` · <a href="#" id="flagchurn">Flag as wrong</a>` : ""}</p>`}</div></div>
    <div class="grid half" style="margin-top:14px">
      <div class="card"><h2>Purchase history</h2><p class="small muted">${d.orders.count} orders, ${rm(d.orders.total_rm)} in total, last ${esc(d.orders.last || "–")}.</p>
        ${barChart(fillMonths(d.orders.monthly_12m, d.as_of), "sales_rm", p => mon(p.month), p => `${p.month}: ${rm(p.sales_rm)}`, 150)}
        <h3>Opportunities</h3>${d.opportunities.length ? `<table><tbody>${d.opportunities.map(o => `<tr><td>${esc(o.name)}<div class="small muted">${esc(o.stage)} · close ${esc(o.close_date)}</div></td><td class="num">${rm(o.value_rm)}</td><td>${chip(o.state === "lost" ? "high" : o.state === "won" ? "low" : "neutral", o.state)}</td></tr>`).join("")}</tbody></table>` : empty("No opportunities.")}
        <h3>Contacts</h3>${d.contacts.map(c => `<div class="small">${esc(c.full_name)} · ${esc(c.job_title)} · ${esc(c.email)}</div>`).join("") || empty("No contacts.")}</div>
      <div class="card"><h2>Support cases &amp; messages</h2>${d.cases.length ? d.cases.slice(0, 8).map(c => `<div class="case" id="src-case:${esc(c.case_number)}">
          <div class="row small"><b>${esc(c.case_number)}</b><span class="muted">${esc(c.opened)}</span>${chip(c.status === "open" ? "medium" : "neutral", c.status)}
            ${c.sentiment ? chip(c.sentiment, c.sentiment) : ""}${c.intent ? chip(c.intent, c.intent.replace("_", " ")) : ""}</div>
          <p>${esc(c.description)}</p>
          <div class="small muted">AI confidence: intent ${pct(c.intent_conf)}, sentiment ${pct(c.sentiment_conf)}${c.intent_conf < 0.5 ? " <b>(low, check yourself)</b>" : ""} · ${esc(c.model_version)}
            · <a href="${esc(c.crm_link)}" rel="noopener">CRM record</a>${P.flag ? ` · <a href="#" data-flag="${esc(c.case_number)}">Flag label as wrong</a>` : ""}</div></div>`).join("") : empty("No support cases.")}
        ${d.cases.length > 8 ? `<p class="small muted">${d.cases.length - 8} older cases in the activity timeline.</p>` : ""}</div></div>
    <div class="grid half" style="margin-top:14px">
      <div class="card"><h2>Suggested next steps</h2>${d.recommendations.length ? d.recommendations.map(r => `<div class="case"><p>${esc(r.text)}</p>
        <div class="small muted">${esc(r.rationale)} · evidence ${JSON.parse(r.evidence).map(e => `<span class="src">${esc(e)}</span>`).join("")} · ${chip(r.status === "open" ? "neutral" : "low", r.status)}</div>
        ${r.status === "open" && P.decide ? `<div class="row" style="margin-top:6px"><button data-rec="${esc(r.rec_id)}" data-act="accept">Accept → task</button><button class="ghost" data-rec="${esc(r.rec_id)}" data-act="dismiss">Dismiss</button></div>` : ""}</div>`).join("") : empty("No suggestions for this customer.")}
        ${P.decide ? `<h3>Follow-up task</h3><form id="task" class="row"><input type="text" name="title" required minlength="3" maxlength="200" placeholder="e.g. Call about the late delivery" aria-label="Task title" style="flex:1">
          <button>Create task</button></form><p class="small muted">Tasks are saved in this app. Writing back to Dynamics is switched off in this phase.</p>` : ""}
        ${d.tasks.length ? `<ul class="plain small">${d.tasks.map(t => `<li>${esc(t.title)} · ${esc(t.assignee)} · due ${esc(t.due)}</li>`).join("")}</ul>` : ""}</div>
      <div class="card"><h2>Activity timeline</h2><div id="tl">${loading(1)}</div></div></div>`;

  api(`/api/customers/${encodeURIComponent(num)}/timeline`).then(ev => {
    $("#tl").innerHTML = ev.length ? `<table><tbody>${ev.slice(0, 25).map(e => `<tr><td class="small muted" style="white-space:nowrap">${esc(e.day)}</td><td>${chip(e.kind === "case" ? "medium" : "neutral", e.kind)}</td><td class="small">${esc(e.text)}</td></tr>`).join("")}</tbody></table>` : empty("No activity.");
  }).catch(e => { $("#tl").innerHTML = errorBox(e); });
  $("#gen")?.addEventListener("click", async e => {
    e.target.disabled = true; e.target.textContent = "Writing… (local AI, up to ~1 min)";
    try { $("#brief").innerHTML = briefHtml(await api(`/api/customers/${encodeURIComponent(num)}/brief`, {method: "POST"})); }
    catch (err) { $("#brief").innerHTML = errorBox(err); }
    e.target.disabled = false; e.target.textContent = "Generate again";
  });
  main.addEventListener("click", e => {
    const s = e.target.closest("[data-src]"); if (!s) return;
    e.preventDefault(); const el = document.getElementById("src-" + s.dataset.src);
    if (el) { el.scrollIntoView({behavior: "smooth", block: "center"}); el.style.background = "var(--warnbg)"; setTimeout(() => el.style.background = "", 1600); }
  });
  main.querySelectorAll("[data-flag]").forEach(x => x.addEventListener("click", async e => {
    e.preventDefault(); await api("/api/insights/flag", {method: "POST", body: JSON.stringify({kind: "intent", ref: "case:" + x.dataset.flag, reason: "flagged from profile"})});
    x.replaceWith(Object.assign(document.createElement("span"), {textContent: "Flagged, thank you"}));
  }));
  $("#flagchurn")?.addEventListener("click", async e => {
    e.preventDefault(); await api("/api/insights/flag", {method: "POST", body: JSON.stringify({kind: "churn", ref: "account:" + num, reason: "flagged from profile"})});
    e.target.replaceWith(Object.assign(document.createElement("span"), {textContent: "Flagged"}));
  });
  main.querySelectorAll("[data-rec]").forEach(b => b.addEventListener("click", async () => {
    try { await api("/api/recommendations/" + encodeURIComponent(b.dataset.rec), {method: "POST", body: JSON.stringify({action: b.dataset.act})}); customerPage(num); }
    catch (err) { b.insertAdjacentHTML("afterend", errorBox(err)); }
  }));
  $("#task")?.addEventListener("submit", async e => {
    e.preventDefault(); const title = new FormData(e.target).get("title");
    try { await api(`/api/customers/${encodeURIComponent(num)}/tasks`, {method: "POST", body: JSON.stringify({title, due_days: 3})}); customerPage(num); }
    catch (err) { e.target.insertAdjacentHTML("afterend", errorBox(err)); }
  });
}

async function recommendationsPage() {
  main.innerHTML = `<h1>Recommendations</h1>` + loading(2);
  const recs = await api("/api/recommendations");
  main.innerHTML = `<h1>Recommendations</h1><p class="muted small">Suggested next steps for customers with medium or high churn estimates. Made by plain rules from the signals; each shows its evidence.
    Nothing is sent to customers. Accept or route creates a follow-up task; every decision is logged.</p>
    ${recs.length ? `<div class="card scroll"><table><thead><tr><th>Customer</th><th>Suggestion</th><th>Evidence</th><th></th></tr></thead><tbody>
    ${recs.map(r => `<tr><td><a href="#/customer/${esc(r.account_number)}">${esc(r.name)}</a><div>${chip(r.band, `${r.band} · ${pct(r.probability)}`)}</div></td>
      <td>${esc(r.text)}<div class="small muted">${esc(r.rationale)}</div></td><td>${r.evidence.map(e => `<span class="src">${esc(e)}</span>`).join(" ")}</td>
      <td style="white-space:nowrap"><button data-rec="${esc(r.rec_id)}" data-act="accept">Accept</button>
        <button class="ghost" data-rec="${esc(r.rec_id)}" data-act="dismiss">Dismiss</button>
        ${role() === "sales_manager" ? `<button class="ghost" data-rec="${esc(r.rec_id)}" data-act="route">Route to support</button>` : ""}</td></tr>`).join("")}</tbody></table></div>` : empty("No open recommendations. Good news, or nothing is assigned to you.")}`;
  main.querySelectorAll("[data-rec]").forEach(b => b.addEventListener("click", async () => {
    const body = {action: b.dataset.act}; if (b.dataset.act === "route") body.assignee = S.org === "org-a" ? "u-chen" : "u-hana";
    try { await api("/api/recommendations/" + encodeURIComponent(b.dataset.rec), {method: "POST", body: JSON.stringify(body)}); recommendationsPage(); }
    catch (err) { b.parentElement.insertAdjacentHTML("beforeend", errorBox(err)); }
  }));
}

function scoreTable(title, s) {
  if (!s) return "";
  return `<h3>${esc(title)} · macro F1 ${s.macro_f1} · accuracy ${pct(s.accuracy)}</h3><table><thead><tr><th>Class</th><th class="num">Precision</th><th class="num">Recall</th><th class="num">F1</th><th class="num">Messages</th></tr></thead>
    <tbody>${Object.entries(s.per_class).map(([k, v]) => `<tr><td>${esc(k.replace("_", " "))}</td><td class="num">${v.precision.toFixed(2)}</td><td class="num">${v.recall.toFixed(2)}</td><td class="num">${v["f1-score"].toFixed(2)}</td><td class="num">${v.support}</td></tr>`).join("")}</tbody></table>`;
}
function calib(c) {
  return `<table><thead><tr><th>Estimate range</th><th class="num">Customers</th><th class="num">Avg estimate</th><th class="num">Actually stopped</th></tr></thead><tbody>
    ${c.map(b => `<tr><td>${pct(b.from)}–${pct(b.to)}</td><td class="num">${b.n}</td><td class="num">${pct(b.mean_predicted)}</td><td class="num">${pct(b.observed_rate)}</td></tr>`).join("")}</tbody></table>`;
}
async function insightsPage(params) {
  const kind = params?.get("kind") || "attention";
  main.innerHTML = `<h1>AI insights</h1>` + loading(3);
  let ev = "";
  if (can("view_customers")) {
    const x = await api("/api/insights?" + new URLSearchParams({kind, days: 90}));
    const tab = (k, t) => `<a href="#/insights?kind=${k}" class="${k === kind ? "chip neutral" : ""}" style="padding:2px 8px">${t}</a>`;
    ev = `<div class="card" style="margin-bottom:14px"><div class="row"><h2 style="margin:0">Messages that need attention</h2><span class="grow"></span>
        ${tab("attention", "Negative or leaving")} ${tab("low_confidence", "Low confidence")} ${tab("all", "All")}</div>
      <p class="small muted">Last 90 days, only customers you may open. Each row is a model output with its confidence and version; the message itself is the evidence. ${x.total} found.</p>
      ${x.total ? `<div class="legend" style="margin-bottom:8px">${Object.entries(x.themes).map(([k, v]) => `<span class="chip neutral">${esc(k)} ${v}</span>`).join("")}</div>
      <div class="scroll"><table><thead><tr><th>Customer</th><th>Message (evidence)</th><th>Model output</th><th></th></tr></thead><tbody>
      ${x.items.slice(0, 60).map(i => `<tr><td><a href="#/customer/${esc(i.account_number)}">${esc(i.name)}</a><div class="small muted">${esc(i.case_number)} · ${esc(i.opened)} · ${esc(i.status)}</div>
          ${i.band ? chip(i.band, i.band === "inactive" ? "inactive" : `churn ${pct(i.probability)}`) : ""}</td>
        <td>${esc(i.description)}<div class="small muted">Themes: ${esc(i.themes.join(", ") || "none")}</div></td>
        <td style="white-space:nowrap">${chip(i.sentiment)} ${pct(i.sentiment_conf)}<br>${chip(i.intent, i.intent.replace("_", " "))} ${pct(i.intent_conf)}${i.intent_conf < 0.5 ? " <b class='small'>low</b>" : ""}<div class="small muted">${esc(i.model_version)}</div></td>
        <td>${i.flags ? `<span class="small muted">flagged ${i.flags}×</span>` : `<button class="ghost" data-flagcase="${esc(i.case_number)}">Flag as wrong</button>`}</td></tr>`).join("")}</tbody></table></div>` : empty("Nothing to show for this filter.")}</div>`;
  }
  if (!can("view_ai_quality")) {
    main.innerHTML = `<h1>AI insights</h1>${ev}<p class="small muted">Model quality reports are shown to sales managers, analysts and the platform admin.</p>`;
    bindFlags(); return;
  }
  const d = await api("/api/ai-quality");
  const n = d.nlp, ch = d.churn;
  const m = ch?.test, be = d.brief_eval;
  main.innerHTML = `<h1>AI insights</h1>${ev}<h2>Model quality</h2><p class="muted small">How well each AI part works, measured on data it did not learn from. Low numbers are shown as they are.</p>
    <div class="grid half">
    <div class="card"><h2>Sentiment &amp; intent of support messages</h2>${!n ? empty("Not evaluated yet. Run eval_nlp.py.") : `
      <p class="small muted">${n.n_test} held-out messages written from templates the model never saw (${n.n_train} for training). ${esc(n.held_out)}.</p>
      <h3>In use: ${esc(n.baseline.version)}</h3>${scoreTable("Intent", n.baseline.intent)}${scoreTable("Sentiment", n.baseline.sentiment)}
      ${n.llm ? `<h3>Compared: ${esc(n.llm.version)} (local LLM, ${n.llm.seconds_per_message}s per message, ${n.llm.answers_rejected_by_code} answers rejected by code checks)</h3>
        ${scoreTable("Intent", n.llm.intent)}${scoreTable("Sentiment", n.llm.sentiment)}` : ""}
      <p class="small muted">${d.cases_classified} cases classified; ${d.low_confidence_cases} have intent confidence under 50% and are marked "check yourself" on the profile.</p>`}</div>
    <div class="card"><h2>Churn estimate</h2>${!ch ? empty("Not evaluated yet.") : `
      <p class="small muted">Predicts: <b>${esc(ch.outcome)}</b>. Trained on cutoffs ${esc(ch.split.train[0])}…${esc(ch.split.train.at(-1))}, threshold picked on ${esc(ch.split.validation.join(", "))},
      tested once on ${esc(ch.split.test.join(", "))} (${ch.rows.test} customer-months, ${pct(ch.base_rate.test)} actually stopped).</p>
      <table><thead><tr><th></th><th class="num">PR-AUC</th><th class="num">Precision</th><th class="num">Recall</th><th class="num">Flagged</th><th class="num">Brier</th></tr></thead><tbody>
      <tr><td>Rule score (baseline)</td><td class="num">${m.rule_baseline.pr_auc}</td><td class="num">${pct(m.rule_baseline.precision)}</td><td class="num">${pct(m.rule_baseline.recall)}</td><td class="num">${m.rule_baseline.flagged}</td><td class="num">${m.rule_baseline.brier}</td></tr>
      <tr><td><b>Tree model (in use)</b></td><td class="num">${m.tree_model.pr_auc}</td><td class="num">${pct(m.tree_model.precision)}</td><td class="num">${pct(m.tree_model.recall)}</td><td class="num">${m.tree_model.flagged}</td><td class="num">${m.tree_model.brier}</td></tr></tbody></table>
      <p class="small muted">PR-AUC: 1.0 is perfect; guessing scores about ${ch.base_rate.test}. Precision: of the customers we flag, how many really stopped. Recall: of those who stopped, how many we flagged. Brier: lower is better (the rule score is not a probability, so its Brier is only rough).</p>
      <h3>Calibration (tree model, test data)</h3>${calib(m.tree_model.calibration)}
      <p class="small muted">If "avg estimate" and "actually stopped" are close, the percentages can be read as real chances.</p>`}</div></div>
    <div class="grid half" style="margin-top:14px">
      <div class="card"><h2>Customer briefs</h2>
        ${be ? `<p class="small">Test run (${esc(be.model)}): ${be.ok}/${be.customers} briefs passed the code checks, ${be.points_rejected} AI sentences rejected, about ${be.avg_seconds}s each.
          ${be.manual_review ? `<b>Read by hand: ${be.manual_review.accurate} of ${be.manual_review.ai_sentences} AI sentences accurate</b>, ${be.manual_review.imprecise} imprecise
          (e.g. "${esc(be.manual_review.imprecise_examples[0].sentence)}" for a message that threatens to switch supplier).` : ""}</p><p class="small muted">${esc(be.note)}</p>` : ""}
        <h3>Briefs generated in this organization</h3>${d.briefs.length ? `<table><tbody>${d.briefs.map(b => `<tr><td>${chip(b.status, b.status)}</td><td class="num">${b.n} briefs</td><td class="num">avg ${b.avg_s?.toFixed(1)}s</td></tr>`).join("")}</tbody></table>
        <p class="small muted">${d.brief_bullets_rejected} AI points were dropped by the code checks (unknown source, number not in source, or an email address).</p>` : empty("No briefs generated yet.")}</div>
      <div class="card"><h2>Negative message themes (90 days)</h2>${themeBars(d.negative_themes_90d)}
        <details class="small"><summary>Keyword rules</summary>${Object.entries(d.theme_rules).map(([k, v]) => `<div><b>${esc(k)}</b>: <code>${esc(v)}</code></div>`).join("")}</details>
        <h2 style="margin-top:14px">Flags from users</h2>${d.flags.length ? `<table><tbody>${d.flags.map(f => `<tr><td>${esc(f.kind)}</td><td>${esc(f.ref)}</td><td class="small muted">${esc(f.user_id)} · ${esc(f.created_at)}</td></tr>`).join("")}</tbody></table>` : empty("No flags yet. People can flag a wrong label or estimate on the customer page.")}</div></div>`;
  bindFlags();
}
function bindFlags() {
  main.querySelectorAll("[data-flagcase]").forEach(b => b.addEventListener("click", async () => {
    try { await api("/api/insights/flag", {method: "POST", body: JSON.stringify({kind: "intent", ref: "case:" + b.dataset.flagcase, reason: "flagged from AI insights"})});
      b.replaceWith(Object.assign(document.createElement("span"), {className: "small muted", textContent: "Flagged, thank you"})); }
    catch (err) { b.insertAdjacentHTML("afterend", errorBox(err)); }
  }));
}

async function activityPage(params) {
  const type = params.get("type") || "", days = params.get("days") || "30", q = params.get("q") || "", page = +params.get("page") || 1;
  main.innerHTML = `<h1>Customer activity</h1>` + loading(1);
  const d = await api("/api/activity?" + new URLSearchParams({type, days, q, page, size: 50}));
  const pages = Math.max(1, Math.ceil(d.total / d.size));
  const label = {order: "Orders", case: "Support cases", phonecall: "Calls", email: "Emails", appointment: "Meetings"};
  main.innerHTML = `<h1>Customer activity</h1><p class="muted small">Orders (ERP), support cases and sales activities (CRM), newest first. Only customers you may open.</p>
    ${d.scope === "assigned" ? `<div class="banner info">Showing activity for your assigned customers only.</div>` : ""}
    <form class="filters" id="af"><input type="search" name="q" value="${esc(q)}" placeholder="Customer name or number" aria-label="Customer">
      <select name="type" aria-label="Activity type"><option value="">All types</option>${d.types.map(t => `<option value="${t}" ${t === type ? "selected" : ""}>${label[t]}</option>`).join("")}</select>
      <select name="days" aria-label="Period">${[7, 30, 90, 365].map(n => `<option value="${n}" ${String(n) === days ? "selected" : ""}>Last ${n} days</option>`).join("")}</select><button>Apply</button></form>
    ${!d.items.length ? empty("No activity for these filters.") : `<div class="card scroll"><table><thead><tr><th>Date</th><th>Type</th><th>Customer</th><th>What happened</th><th>Source</th></tr></thead><tbody>
      ${d.items.map(e => `<tr><td class="small" style="white-space:nowrap">${esc(e.day)}</td><td>${chip(e.kind === "case" ? "medium" : "neutral", label[e.kind] ? label[e.kind].replace(/s$/, "") : e.kind)}</td>
        <td><a href="#/customer/${esc(e.account_number)}">${esc(e.name)}</a></td>
        <td class="small">${esc(e.text)}${e.sentiment ? " " + chip(e.sentiment) + " " + chip(e.intent, e.intent.replace("_", " ")) : ""}</td>
        <td class="small" style="white-space:nowrap">${e.crm_link ? `<a href="${esc(e.crm_link)}" rel="noopener" data-tip="Opens the record in Dynamics 365 (simulated environment, so it will not load)">CRM record</a>` : esc(e.ref || "ERP")}</td></tr>`).join("")}</tbody></table>
      <div class="pager"><span class="small muted">${d.total} events since ${esc(d.since)} · page ${d.page} of ${pages}</span>
        <button class="ghost" id="aprev" ${d.page <= 1 ? "disabled" : ""}>Newer</button><button class="ghost" id="anext" ${d.page >= pages ? "disabled" : ""}>Older</button></div></div>`}`;
  const go = p => { const f = new FormData($("#af")); f.set("page", p); location.hash = "#/activity?" + new URLSearchParams(f); };
  $("#af").addEventListener("submit", e => { e.preventDefault(); go(1); });
  $("#aprev")?.addEventListener("click", () => go(d.page - 1)); $("#anext")?.addEventListener("click", () => go(d.page + 1));
}

async function integrationsPage() {
  main.innerHTML = `<h1>Integrations</h1>` + loading(2);
  const d = await api("/api/integrations");
  const f = d.freshness;
  main.innerHTML = `<h1>Integrations</h1>${freshnessNote(f)}
    <p class="small muted">Last successful sync ${esc(f.last_success || "never")}${f.hours_since_success != null ? ` (${f.hours_since_success} h ago)` : ""} ·
      ${f.failed_or_partial_30d} failed or partial run(s) in 30 days · data counts as stale after ${f.stale_after_hours} h.</p>
    <div class="grid half"><div class="card"><h2>CRM: ${esc(d.crm.type)}</h2><p class="small">${esc(d.crm.mode)} · ${esc(d.crm.env_url)}</p>
      <h3>Columns read (only these)</h3>${Object.entries(d.crm.tables).map(([t, c]) => `<div class="small"><b>${esc(t)}</b>: <span class="muted">${esc(c.join(", "))}</span></div>`).join("")}
      <h3>Checkpoints (incremental sync)</h3>${d.checkpoints.map(c => `<div class="small">${esc(c.table_name)}: changes after ${esc(c.last_modified)}</div>`).join("")}</div>
      <div class="card"><h2>Run a sync</h2>${d.can_run ? `<p class="small muted">Reads changes from the simulated Dataverse API. You can inject a failure to see how it is handled.</p>
        <form id="sync" class="row"><select name="simulate" aria-label="Simulate"><option value="none">Normal</option><option value="throttle">CRM throttling (429/503)</option>
        <option value="table_down">One table failing</option><option value="bad_secret">Wrong client secret</option></select><button>Sync now</button></form><div id="syncres" aria-live="polite"></div>`
        : `<p class="muted">Only the platform admin can start a sync.</p>`}
      <h3>ERP</h3><p class="small">${esc(d.erp.type)} · ${d.erp.rows} order rows</p></div></div>
    <div class="card" style="margin-top:14px"><h2>Sync history</h2><div class="scroll"><table><thead><tr><th>#</th><th>Started</th><th>Status</th><th>By</th><th>Rows read</th><th>Errors</th></tr></thead><tbody>
      ${d.runs.map(r => `<tr><td>${r.run_id}</td><td class="small">${esc(r.started)}</td><td>${chip(r.status)}</td><td class="small">${esc(r.triggered_by)}</td>
        <td class="small">${esc(Object.entries(r.counts).map(([k, v]) => k + " " + v).join(", "))}</td><td class="small">${esc(Object.entries(r.errors).map(([k, v]) => k + ": " + v).join("; ")) || "–"}</td></tr>`).join("")}</tbody></table></div></div>`;
  $("#sync")?.addEventListener("submit", async e => {
    e.preventDefault(); const b = e.target.querySelector("button"); b.disabled = true; b.textContent = "Syncing…";
    try { const r = await api("/api/integrations/sync", {method: "POST", body: JSON.stringify({simulate: new FormData(e.target).get("simulate")})});
      $("#syncres").innerHTML = `<p>${chip(r.status)} ${r.retries} retries. ${esc(Object.keys(r.errors).length ? "Errors: " + Object.entries(r.errors).map(([k, v]) => k + ": " + v).join("; ") : "No errors.")}</p>`;
      setTimeout(integrationsPage, 1500);
    } catch (err) { $("#syncres").innerHTML = errorBox(err); }
    b.disabled = false; b.textContent = "Sync now";
  });
}

async function auditPage(params) {
  const outcome = params.get("outcome") || "", page = +params.get("page") || 1;
  main.innerHTML = `<h1>Security &amp; audit</h1>` + loading(1);
  const [d, sec] = [await api(`/api/audit?${new URLSearchParams({outcome, page, size: 50})}`), await api("/api/security")];
  main.innerHTML = `<h1>Security &amp; audit</h1>
    ${sec.alerts.length ? sec.alerts.map(a => `<div class="banner warn" role="status">⚠ ${esc(a.text)}</div>`).join("") : `<div class="banner info">No alerts in the last 24 hours.</div>`}
    <div class="grid half">
      <div class="card"><h2>Access failures, last 24 hours</h2>${sec.denied.length ? `<table><thead><tr><th>Who</th><th>Tried to</th><th class="num">Times</th></tr></thead><tbody>
        ${sec.denied.map(x => `<tr><td>${esc(x.actor)}</td><td>${esc(x.action)}</td><td class="num">${x.n}</td></tr>`).join("")}</tbody></table>` : empty("No denied requests.")}
        <h3>Exports, last 24 hours</h3>${sec.exports.length ? sec.exports.map(x => `<div class="small">${esc(x.actor)}: ${x.n}</div>`).join("") : empty("No exports.")}
        <details class="small" style="margin-top:8px"><summary>Alert rules</summary><ul class="plain">${sec.alert_rules.map(r => `<li>${esc(r)}</li>`).join("")}</ul></details></div>
      <div class="card"><h2>Users and roles</h2><div class="scroll"><table><thead><tr><th>User</th><th>Role</th><th>Status</th>${sec.can_manage ? "<th></th>" : ""}</tr></thead><tbody>
        ${sec.members.map(m => `<tr><td>${esc(m.name)}<div class="small muted">${esc(m.user_id)}</div></td>
          <td>${sec.can_manage && m.role !== "platform_admin" && m.user_id !== S.me.user_id ? `<select data-role="${esc(m.user_id)}" aria-label="Role of ${esc(m.name)}">${sec.assignable_roles.map(r => `<option ${r === m.role ? "selected" : ""}>${r}</option>`).join("")}</select>` : esc(m.role)}</td>
          <td>${chip(m.status === "active" ? "ok" : "inactive", m.status)}</td>
          ${sec.can_manage ? `<td>${m.role !== "platform_admin" && m.user_id !== S.me.user_id ? `<button class="ghost" data-status="${esc(m.user_id)}" data-to="${m.status === "active" ? "inactive" : "active"}">${m.status === "active" ? "Deactivate" : "Reactivate"}</button>` : ""}</td>` : ""}</tr>`).join("")}</tbody></table></div>
        <p class="small muted">${sec.can_manage ? "Changes take effect on the user's next request and are written to the audit log." : "Only the organization admin can change roles."}</p><div id="memres"></div></div></div>
    <h2 style="margin-top:14px">Audit log</h2><p class="muted small">Append-only: the database refuses edits and deletes. No tokens, secrets or message text are stored here.</p>
    <div class="filters"><a href="#/audit">All</a> · <a href="#/audit?outcome=denied">Denied only</a> · <a href="#/audit?outcome=allowed">Allowed only</a></div>
    <div class="card scroll"><table><thead><tr><th>Time (UTC)</th><th>Who</th><th>Action</th><th>Resource</th><th>Result</th><th>Detail</th></tr></thead><tbody>
    ${d.items.map(e => `<tr><td class="small">${esc(e.ts)}</td><td>${esc(e.actor)}</td><td>${esc(e.action)}</td><td class="small">${esc(e.resource)}</td><td>${chip(e.outcome)}</td><td class="small muted">${esc(e.detail || "")}</td></tr>`).join("")}</tbody></table>
    <div class="pager"><span class="small muted">${d.total} events</span>${page > 1 ? `<a href="#/audit?${new URLSearchParams({outcome, page: page - 1})}">Newer</a>` : ""}
    ${page * 50 < d.total ? `<a href="#/audit?${new URLSearchParams({outcome, page: page + 1})}">Older</a>` : ""}</div></div>`;
  const change = async (uid, body) => {
    try { await api("/api/members/" + encodeURIComponent(uid), {method: "PUT", body: JSON.stringify(body)}); auditPage(params); }
    catch (err) { $("#memres").innerHTML = errorBox(err); }
  };
  main.querySelectorAll("[data-role]").forEach(s => s.addEventListener("change", () => change(s.dataset.role, {role: s.value})));
  main.querySelectorAll("[data-status]").forEach(b => b.addEventListener("click", () => change(b.dataset.status, {status: b.dataset.to})));
}

async function settingsPage() {
  main.innerHTML = `<h1>Settings</h1>` + loading(2);
  const d = await api("/api/settings");
  main.innerHTML = `<h1>Settings</h1><div class="grid half">
    <div class="card"><h2>AI settings</h2><table><tbody>${Object.entries(d.settings).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</tbody></table>
      ${d.can_change ? `<form id="thr" class="row" style="margin-top:10px"><label>Churn alert threshold <input type="number" name="t" min="0.05" max="0.95" step="0.01" value="${esc(d.settings.churn_threshold)}"></label><button>Save</button></form>
        <p class="small muted">Lower = more customers flagged (more recall, more false alarms). The change is logged.</p><div id="thrres"></div>` : `<p class="small muted">Only the platform admin can change these.</p>`}</div>
    <div class="card"><h2>Members &amp; roles</h2><table><tbody>${d.members.map(m => `<tr><td>${esc(m.name)}</td><td>${esc(m.role)}</td><td>${chip(m.status === "active" ? "ok" : "inactive", m.status)}</td></tr>`).join("")}</tbody></table>
      <details style="margin-top:10px"><summary>What each role can do</summary>${Object.entries(d.roles).map(([r, p]) => `<div class="small"><b>${esc(r)}</b>: <span class="muted">${esc(p.join(", "))}</span></div>`).join("")}</details></div></div>`;
  $("#thr")?.addEventListener("submit", async e => {
    e.preventDefault();
    try { const r = await api("/api/settings", {method: "PUT", body: JSON.stringify({churn_threshold: +new FormData(e.target).get("t")})}); $("#thrres").innerHTML = `<p class="small">Saved: ${r.churn_threshold}</p>`; }
    catch (err) { $("#thrres").innerHTML = errorBox(err); }
  });
}

// ---------------------------------------------------------------- router
async function route() {
  if (!S.token) return signInPage();
  if (!S.me) { try { await loadMe(); } catch { return; } }
  const [path, qs] = (location.hash.slice(2) || "").split("?");
  const [page, arg] = path.split("/");
  const params = new URLSearchParams(qs || "");
  drawNav();
  const allowed = NAV.find(n => n[0] === page);
  if (!page || (allowed && !can(allowed[2]))) { const first = NAV.find(n => can(n[2])); if (first && page !== first[0]) { location.hash = "#/" + first[0]; return; } }
  try {
    if (!S.org) main.innerHTML = `<div class="banner bad">You have no active membership in any organization.</div>`;
    else if (page === "overview") await overviewPage(params);
    else if (page === "activity") await activityPage(params);
    else if (page === "customers") await customersPage(params);
    else if (page === "customer") await customerPage(arg);
    else if (page === "recommendations") await recommendationsPage();
    else if (page === "insights") await insightsPage(params);
    else if (page === "integrations") await integrationsPage();
    else if (page === "audit") await auditPage(params);
    else if (page === "settings") await settingsPage();
    else main.innerHTML = empty("Page not found.");
  } catch (e) { main.innerHTML = errorBox(e); }
  main.focus({preventScroll: true});
}
addEventListener("hashchange", route);
route();
