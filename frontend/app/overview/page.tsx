"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { Chip, Donut, ErrorBox, FreshnessNote, HBars, KpiCard, LineChart, Loading, mon, pct, rm, StackedBars, ThemeBars, useLoad } from "@/components/ui";
import { API_BASE, api, headers, qs, store } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function Page() {
  return <Shell page="overview">{q => <Overview segment={q.get("segment") || ""} months={+(q.get("months") || 12)} />}</Shell>;
}

const greeting = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };
const BANDS: Record<string, { name: string; color: string }> = {
  low: { name: "Low risk", color: "var(--sgood)" }, medium: { name: "Medium risk", color: "var(--swarn)" },
  high: { name: "High risk", color: "var(--sbad)" }, inactive: { name: "Inactive (no recent orders)", color: "var(--sneu)" },
};

function Numbers({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <details className="small"><summary className="muted" style={{ cursor: "pointer" }}>Show the numbers</summary>
      <div className="scroll"><table><thead><tr>{head.map((h, i) => <th key={h} className={i ? "num" : ""}>{h}</th>)}</tr></thead>
        <tbody>{rows.map(r => <tr key={String(r[0])}>{r.map((c, i) => <td key={i} className={i ? "num" : ""}>{c}</td>)}</tr>)}</tbody></table></div>
    </details>
  );
}

function Overview({ segment, months }: { segment: string; months: number }) {
  const s = useSession();
  const router = useRouter();
  const { data: d, error } = useLoad<any>(() => api("/api/overview?" + qs({ segment, months })), [segment, months, s.org]);
  const go = (next: { segment?: string; months?: number }) => {
    const p = { segment, months, ...next };
    router.push("/overview/?" + qs({ segment: p.segment, months: p.months === 12 ? "" : p.months }));
  };
  if (error) return <ErrorBox error={error} />;
  if (!d) return <Loading n={5} />;

  const f = d.freshness, sync = f.last_run;
  const tot = d.case_sentiment.reduce((a: any, m: any) => ({ n: a.n + m.negative, u: a.u + m.neutral, p: a.p + m.positive }), { n: 0, u: 0, p: 0 });
  const span = months === 24 ? "24 months" : `${months} months`;
  const first = (s.me?.name || "").split(" ")[0];
  const segRows = [...d.segments].sort((a: any, b: any) => b.accounts - a.accounts)
    .map((x: any) => ({ name: x.segment, active: x.accounts - x.inactive, inactive: x.inactive, high: x.high_risk }));
  const churn = d.churn_distribution.filter((x: any) => x.band !== "medium" || x.customers > 0);
  const exportCsv = async () => {
    const r = await fetch(API_BASE + "/api/export/segments.csv", { headers: headers() });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob()); a.download = `segment_health_${store.org}.csv`; a.click();
  };

  return (
    <>
      <div className="hello">
        <h1>{greeting()}, {first}</h1>
        <p className="muted">Here&apos;s what&apos;s happening with your customers. <b>{d.org.name}</b> · data as of {d.as_of}
          {" "}· last CRM sync {f.last_success ? f.last_success.slice(0, 16).replace("T", " ") : "never"} {sync && <Chip cls={sync.status} />}</p>
      </div>

      <div className="bar-filters" role="group" aria-label="Filters for this page">
        <span className="seg" role="group" aria-label="Date range">
          {d.range_options.map((m: number) => <button key={m} className={m === months ? "on" : ""} aria-pressed={m === months} onClick={() => go({ months: m })}>{m}M</button>)}
        </span>
        <select aria-label="Filter by segment" value={segment} onChange={e => go({ segment: e.target.value })}>
          <option value="">All segments</option>
          {d.segment_options.map((x: string) => <option key={x}>{x}</option>)}
        </select>
        {segment && <button className="ghost" onClick={() => go({ segment: "" })}>Clear segment</button>}
        <span className="grow" style={{ flex: 1 }} />
        {s.can("export_aggregate") && <button className="ghost" onClick={exportCsv} title="Aggregates only; the export is logged">Export segment report (CSV)</button>}
      </div>
      <FreshnessNote f={f} />
      {segment && <div className="banner info">Showing segment <b>{segment}</b> only.</div>}

      <div className="grid kpis">{d.kpis.map((k: any) => <KpiCard key={k.id} k={k} />)}</div>

      <div className="grid two" style={{ marginTop: 16 }}>
        <div className="card">
          <div className="chead"><h2>Revenue overview</h2><span className="small muted">last {span}, from {mon(d.range_start)} {d.range_start.slice(0, 4)}</span></div>
          <p className="small muted">Monthly sales in RM. The dashed end is the current month, not finished yet. Hover for orders and buyers.</p>
          <LineChart h={290} points={d.monthly_sales} valueKey="sales_rm" xLabel={p => mon(p.month)}
            tip={p => `${p.month}${p.partial ? " (so far)" : ""}: ${rm(p.sales_rm)} · ${p.orders} orders · ${p.buying_accounts} customers`} />
          <Numbers head={["Month", "Sales (RM)", "Orders", "Customers"]} rows={d.monthly_sales.map((p: any) => [p.month, Math.round(p.sales_rm).toLocaleString(), p.orders, p.buying_accounts])} />
        </div>
        <div className="card">
          <div className="chead"><h2>Customer sentiment</h2><span className="small muted">support messages, last {span}</span></div>
          <Donut center={String(tot.n + tot.u + tot.p)} sub="messages" parts={[
            { name: "Negative", value: tot.n, color: "var(--sbad)" }, { name: "Neutral", value: tot.u, color: "var(--sneu)" },
            { name: "Positive", value: tot.p, color: "var(--sgood)" }]} />
          <p className="small muted">Classified by a model; its measured accuracy is on AI insights.</p>
          <h3>What negative messages are about (90 days)</h3>
          <ThemeBars t={d.negative_themes_90d} />
          <p className="small muted">Themes come from keyword rules (code, not AI); one message can have several.</p>
        </div>
      </div>

      <div className="grid three" style={{ marginTop: 16 }}>
        <div className="card">
          <div className="chead"><h2>Customer growth</h2><span className="small muted">buyers per month</span></div>
          <StackedBars w={380} h={250} points={d.customer_growth} xLabel={p => mon(p.month)}
            series={[{ key: "returning", name: "Returning", color: "var(--s1)" }, { key: "new", name: "New", color: "var(--s2)" }]}
            tip={p => `${p.month}${p.partial ? " (so far)" : ""}: ${p.new} new · ${p.returning} returning`} />
          <div className="legend"><span><i className="sw" style={{ background: "var(--s1)" }} />Returning</span><span><i className="sw" style={{ background: "var(--s2)" }} />New (first order that month)</span></div>
          {d.customer_growth.every((p: any) => !p.new) && <p className="small muted">No first-time buyers in this period: every demo customer placed a first order by March 2025. Choose 24M to see them.</p>}
          <Numbers head={["Month", "New", "Returning"]} rows={d.customer_growth.map((p: any) => [p.month, p.new, p.returning])} />
        </div>
        <div className="card">
          <div className="chead"><h2>Customer segments</h2><span className="small muted">all customers, now</span></div>
          <HBars rows={segRows} onPick={name => go({ segment: name })}
            parts={[{ key: "active", name: "Active", color: "var(--s1)" }, { key: "inactive", name: "Inactive", color: "var(--sneu)" }]} />
          <div className="legend" style={{ marginTop: 8 }}><span><i className="sw" style={{ background: "var(--s1)" }} />Active</span><span><i className="sw" style={{ background: "var(--sneu)" }} />Inactive</span></div>
          <p className="small muted">Click a segment to filter this page.</p>
        </div>
        <div className="card">
          <div className="chead"><h2>Churn risk</h2><span className="small muted">latest estimate{segment ? `, ${segment}` : ""}</span></div>
          <HBars rows={churn.map((x: any) => ({ name: BANDS[x.band].name, [x.band]: x.customers }))}
            parts={churn.map((x: any) => ({ key: x.band, name: "Customers", color: BANDS[x.band].color }))} />
          <p className="small" style={{ marginTop: 8 }}>
            {churn.map((x: any) => `${BANDS[x.band].name.split(" (")[0]} ${pct(x.customers / Math.max(1, churn.reduce((a: number, y: any) => a + y.customers, 0)))}`).join(" · ")}</p>
          <p className="small muted">An estimate from the churn model, not a fact.</p>
          {d.can_open_customers && <Link href="/customers/?band=high">Open the high-risk customers →</Link>}
        </div>
      </div>
      {!d.can_open_customers && <p className="small muted">Your role sees aggregates only. Customer-level records are limited to sales and support roles.</p>}
    </>
  );
}
