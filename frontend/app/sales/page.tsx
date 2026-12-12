"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { ErrorBox, HBars, Loading, mon, NumbersTable, pct, rm, StackedBars, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";

export default function Page() {
  return <Shell page="sales">{q => <Sales q={q} />}</Shell>;
}

// Validated categorical palette (dataviz validator, light + dark). Colour follows the segment's place in the org's
// segment list, so filtering to one segment keeps its colour.
const CAT = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)"];

function Sales({ q }: { q: URLSearchParams }) {
  const router = useRouter();
  const months = +(q.get("months") || 12), segment = q.get("segment") || "";
  const { data: d, error } = useLoad<any>(() => api("/api/sales?" + qs({ months, segment })), [months, segment]);
  const go = (o: Record<string, string | number>) => router.push("/sales/?" + qs({ months, segment, ...o }));
  const color = (s: string) => d.segment_options.includes(s) ? CAT[d.segment_options.indexOf(s) % CAT.length] : "var(--cnone)";

  return (
    <>
      <div className="hello"><h1>Sales analytics</h1>
        <p className="muted">Where the revenue comes from: by month, segment and region, compared with the period before.</p></div>
      {error ? <ErrorBox error={error} /> : !d ? <Loading n={2} /> : <>
        <div className="bar-filters">
          <span className="seg" role="group" aria-label="Date range">
            {d.range_options.map((m: number) => <button key={m} className={m === months ? "on" : ""} aria-pressed={m === months} onClick={() => go({ months: m })}>{m}M</button>)}
          </span>
          <select aria-label="Segment" value={segment} onChange={e => go({ segment: e.target.value })}><option value="">All segments</option>
            {d.segment_options.map((x: string) => <option key={x}>{x}</option>)}</select>
          <span className="small muted">From {d.range_start} to {d.as_of}</span>
        </div>
        <div className="tiles" style={{ marginTop: 0, marginBottom: 14 }}>
          <div className="tile card"><div className="l">Sales</div><div className="v">{rm(d.totals.sales_rm)}</div>
            <div className="small">{d.totals.change == null ? <span className="muted">no earlier data</span> :
              <span className={d.totals.change >= 0 ? "up" : "down"}>{d.totals.change >= 0 ? "▲" : "▼"} {pct(Math.abs(d.totals.change))}</span>}
              <span className="muted"> vs {d.totals.previous.from} to {d.totals.previous.to} ({rm(d.totals.previous.sales_rm)})</span></div></div>
          <div className="tile card"><div className="l">Orders</div><div className="v">{d.totals.orders.toLocaleString()}</div>
            <div className="small muted">previous period {d.totals.previous.orders.toLocaleString()}</div></div>
          <div className="tile card"><div className="l">Buying customers</div><div className="v">{d.totals.customers}</div></div>
          <div className="tile card"><div className="l">Average order</div><div className="v">{rm(d.totals.avg_order_rm)}</div></div>
        </div>
        <div className="card">
          <div className="chead"><h2>Sales by month and segment</h2><span className="small muted">RM; the current month is not finished</span></div>
          <StackedBars h={260} points={d.monthly} series={d.series.map((s: string) => ({ key: s, name: s, color: color(s) }))} xLabel={p => mon(p.month)}
            tip={p => `${p.month}${p.partial ? " (so far)" : ""}: ${rm(p.total)} from ${p.orders} orders` + d.series.map((s: string) => ` · ${s} ${rm(p[s] || 0)}`).join("")} />
          <div className="legend small">{d.series.map((s: string) => <span key={s}><i className="sw" style={{ background: color(s) }} />{s}</span>)}</div>
          <NumbersTable head={["Month", ...d.series, "Total", "Orders", "Avg order"]}
            rows={d.monthly.map((m: any) => [m.month, ...d.series.map((s: string) => (m[s] || 0).toLocaleString()), m.total.toLocaleString(), m.orders, m.avg_order.toLocaleString()])} />
        </div>
        <div className="grid three" style={{ marginTop: 14 }}>
          <div className="card">
            <div className="chead"><h2>By segment</h2><span className="small muted">click to filter</span></div>
            {d.by_segment.map((s: any) => (
              <div key={s.name} className="segrow" role="button" tabIndex={0} onClick={() => go({ segment: s.name })} onKeyDown={e => e.key === "Enter" && go({ segment: s.name })}>
                <span><i className="sw" style={{ background: color(s.name) }} />{s.name}</span>
                <b>{rm(s.sales_rm)}</b><span className="small muted">{pct(s.sales_rm / Math.max(1, d.totals.sales_rm))}</span></div>))}
            {segment && <button className="ghost" style={{ marginTop: 8 }} onClick={() => go({ segment: "" })}>Show all segments</button>}
          </div>
          <div className="card">
            <div className="chead"><h2>By region</h2><span className="small muted">RM</span></div>
            <HBars rows={d.by_region.map((r: any) => ({ name: r.name, v: r.sales_rm }))} parts={[{ key: "v", name: "Sales (RM)", color: "var(--s1)" }]} />
            <NumbersTable head={["Region", "Sales (RM)"]} rows={d.by_region.map((r: any) => [r.name, r.sales_rm.toLocaleString()])} />
          </div>
          <div className="card">
            <div className="chead"><h2>Top customers</h2><span className="small muted">this period</span></div>
            {d.top_customers ? <table className="list"><tbody>{d.top_customers.slice(0, 8).map((t: any, i: number) => (
              <tr key={t.account_number}><td className="small muted">{i + 1}</td>
                <td><Link href={`/customer/?n=${encodeURIComponent(t.account_number)}`}>{t.name}</Link><div className="small muted">{t.segment} · {t.orders} orders</div></td>
                <td className="num" style={{ whiteSpace: "nowrap" }}>{rm(t.sales_rm)}</td></tr>))}</tbody></table>
              : <p className="small muted">Customer names are shown to sales managers only. Totals above include every customer.</p>}
          </div>
        </div>
        <p className="small muted" style={{ marginTop: 10 }}>{d.definitions.sales} {d.definitions.previous}</p>
      </>}
    </>
  );
}
