"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { BarChart, Chip, ErrorBox, FreshnessNote, KpiCard, Loading, mon, pct, rm, ThemeBars, useLoad } from "@/components/ui";
import { API_BASE, api, headers, qs, store } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function Page() {
  return <Shell page="overview">{q => <Overview segment={q.get("segment") || ""} />}</Shell>;
}

function Overview({ segment }: { segment: string }) {
  const s = useSession();
  const router = useRouter();
  const { data: d, error } = useLoad<any>(() => api("/api/overview?" + qs({ segment })), [segment, s.org]);
  if (error) return <ErrorBox error={error} />;
  if (!d) return <Loading n={5} />;

  const f = d.freshness, sync = f.last_run;
  const tot = d.case_sentiment.reduce((a: any, m: any) => ({ n: a.n + m.negative, u: a.u + m.neutral, p: a.p + m.positive }), { n: 0, u: 0, p: 0 });
  const all = tot.n + tot.u + tot.p || 1;
  const exportCsv = async () => {
    const r = await fetch(API_BASE + "/api/export/segments.csv", { headers: headers() });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob()); a.download = `segment_health_${store.org}.csv`; a.click();
  };

  return (
    <>
      <div className="row"><h1>{d.org.name}</h1><span className="grow" />
        <label className="small">Segment{" "}
          <select aria-label="Filter by segment" value={segment}
            onChange={e => router.push("/overview/" + (e.target.value ? "?segment=" + encodeURIComponent(e.target.value) : ""))}>
            <option value="">All segments</option>
            {d.segment_options.map((x: string) => <option key={x}>{x}</option>)}
          </select>
        </label>
      </div>
      <p className="muted small">{d.org.about} · data as of {d.as_of} · last successful CRM sync {f.last_success || "never"}
        {sync && <> · last run <Chip cls={sync.status} /></>} · {f.failed_or_partial_30d} failed or partial sync(s) in 30 days</p>
      <FreshnessNote f={f} />
      {segment && <div className="banner info">Showing segment <b>{segment}</b> only. <Link href="/overview/">Show all</Link></div>}
      <div className="grid kpis">{d.kpis.map((k: any) => <KpiCard key={k.id} k={k} />)}</div>
      <div className="grid two" style={{ marginTop: 14 }}>
        <div className="card"><h2>Monthly sales</h2>
          <p className="small muted">Last 12 months. The lighter bar is the current month (not finished yet).</p>
          <BarChart points={d.monthly_sales} valueKey="sales_rm" xLabel={p => mon(p.month)}
            tip={p => `${p.month}${p.partial ? " (so far)" : ""}: ${rm(p.sales_rm)} · ${p.orders} orders · ${p.buying_accounts} customers`} />
        </div>
        <div className="card"><h2>Support message sentiment, 12 months</h2>
          <div className="stack" role="img" aria-label={`Negative ${tot.n}, neutral ${tot.u}, positive ${tot.p}`}>
            <span style={{ flex: tot.n, background: "var(--bad)" }} data-tip={`Negative: ${tot.n}`} />
            <span style={{ flex: tot.u, background: "var(--neu)" }} data-tip={`Neutral: ${tot.u}`} />
            <span style={{ flex: tot.p, background: "var(--good)" }} data-tip={`Positive: ${tot.p}`} />
          </div>
          <div className="legend">
            <span><i className="sw" style={{ background: "var(--bad)" }} />Negative {tot.n} ({pct(tot.n / all)})</span>
            <span><i className="sw" style={{ background: "var(--neu)" }} />Neutral {tot.u}</span>
            <span><i className="sw" style={{ background: "var(--good)" }} />Positive {tot.p}</span>
          </div>
          <p className="small muted">Classified by model (see AI insights for its measured accuracy). Hover the bar for counts.</p>
          <h2 style={{ marginTop: 14 }}>What negative messages are about (90 days)</h2>
          <ThemeBars t={d.negative_themes_90d} />
          <p className="small muted">Themes come from simple keyword rules (code, not AI); one message can have several.</p>
          <h2 style={{ marginTop: 14 }}>Health by segment</h2>
          <div className="scroll"><table>
            <thead><tr><th>Segment</th><th className="num">Customers</th><th className="num">High risk</th><th className="num">Medium</th><th className="num">Inactive</th></tr></thead>
            <tbody>{d.segments.map((x: any) => <tr key={x.segment}><td>{x.segment}</td><td className="num">{x.accounts}</td>
              <td className="num">{x.high_risk}</td><td className="num">{x.medium_risk}</td><td className="num">{x.inactive}</td></tr>)}</tbody>
          </table></div>
          {s.can("export_aggregate") && <div className="row" style={{ marginTop: 10 }}>
            <button className="ghost" onClick={exportCsv}>Export segment table (CSV)</button>
            <span className="small muted">Aggregates only; the export is logged.</span></div>}
        </div>
      </div>
      {d.can_open_customers
        ? <p><Link href="/customers/?band=high">Open the high-risk customer list →</Link></p>
        : <p className="small muted">Your role sees aggregates only. Customer-level records are limited to sales and support roles.</p>}
    </>
  );
}
