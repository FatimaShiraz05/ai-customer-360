"use client";
import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Avatar, BarChart, Chip, Empty, ErrorBox, fillMonths, label, Loading, mon, pct, rm, useLoad } from "@/components/ui";
import { api, post } from "@/lib/api";

export default function Page() {
  return <Shell page="customers">{q => <Profile num={q.get("n") || ""} />}</Shell>;
}

function Brief({ b }: { b: any }) {
  if (!b) return <p className="muted small">No brief yet. The brief is written by a small local AI model from this customer&apos;s records only; every point links to its source.</p>;
  const jump = (src: string) => {
    const el = document.getElementById("src-" + src);
    if (el) { el.scrollIntoView({ behavior: "smooth", block: "center" }); el.style.background = "var(--warnbg)"; setTimeout(() => (el.style.background = ""), 1600); }
  };
  return <>
    <ul className="plain">{b.bullets.map((x: any, i: number) => (
      <li key={i}>{x.text}{" "}
        <span className="src" data-tip={x.by === "ai" ? "Sentence written by the AI from the linked record, then checked by code" : "Written by code straight from the record"}>{x.by === "ai" ? "AI" : "code"}</span>
        {x.sources.map((s: string) => <a key={s} className="src" href={"#src-" + s} onClick={e => { e.preventDefault(); jump(s); }}>{s}</a>)}
      </li>))}</ul>
    <p className="small muted"><Chip cls={b.status}>{b.status === "ok" ? "AI brief" : "code fallback"}</Chip>{" "}
      {b.status === "ok" ? `Numbers written by code; message summaries by ${b.model_version}, checked by code (source exists, numbers match). Click a source to see it.`
        : `The AI answer did not pass the checks${b.error ? " (" + b.error + ")" : ""}, so these are plain facts written by code.`}
      {" "}Sources retrieved {b.retrieved_at}.
      {b.rejected?.length ? ` ${b.rejected.length} AI point(s) were dropped by the checks: ${b.rejected.map((r: any) => r.reason).join("; ")}.` : ""}</p>
  </>;
}

function Profile({ num }: { num: string }) {
  const enc = encodeURIComponent(num);
  const { data: d, error, reload } = useLoad<any>(() => api("/api/customers/" + enc), [num]);
  const tl = useLoad<any[]>(() => api(`/api/customers/${enc}/timeline`), [num]);
  const [brief, setBrief] = useState<any>(undefined);
  const [briefErr, setBriefErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [flagged, setFlagged] = useState<Record<string, boolean>>({});
  const [actErr, setActErr] = useState<any>(null);

  if (!num) return <Empty>No customer chosen.</Empty>;
  if (error) return <><p><Link href="/customers/">← Customers</Link></p><ErrorBox error={error} /></>;
  if (!d) return <Loading n={3} />;
  const a = d.account, h = d.health, P = d.permissions, thr = h?.threshold ?? 0.5;

  const gen = async () => {
    setBusy(true); setBriefErr(null);
    try { setBrief(await post(`/api/customers/${enc}/brief`)); } catch (e) { setBriefErr(e); }
    setBusy(false);
  };
  const flag = async (kind: string, ref: string) => {
    try { await post("/api/insights/flag", { kind, ref, reason: "flagged from profile" }); setFlagged(f => ({ ...f, [ref]: true })); }
    catch (e) { setActErr(e); }
  };
  const act = async (fn: () => Promise<unknown>) => { setActErr(null); try { await fn(); reload(); } catch (e) { setActErr(e); } };

  return (
    <>
      <p className="small"><Link href="/customers/">← Customer 360</Link></p>
      <div className="card">
        <div className="hero">
          <Avatar name={a.name} size={56} />
          <div style={{ flex: 1, minWidth: 220 }}>
            <div className="row"><h1>{a.name}</h1>{h && <Chip cls={h.band}>{h.band === "inactive" ? "inactive customer" : h.band + " churn risk"}</Chip>}
              {a.crm_status === "inactive" && <Chip cls="neutral">CRM: inactive</Chip>}</div>
            <p className="muted small" style={{ margin: "4px 0 0" }}>{a.account_number} · <span className="pill">{a.segment}</span> · {a.region} · owner {a.owner_name}</p>
          </div>
          <div className="small muted" style={{ textAlign: "right" }}>
            <a href={a.crm_link} rel="noopener" data-tip="Link to the record in Dynamics 365 (simulated environment, so it will not open)">Open in CRM ↗</a>
            <div>synced {a.synced_at}</div></div>
        </div>
        <div className="tiles">
          <div className="tile"><div className="l">Lifetime sales</div><div className="v">{rm(d.orders.total_rm)}</div></div>
          <div className="tile"><div className="l">Orders</div><div className="v">{d.orders.count}</div></div>
          <div className="tile"><div className="l">Last order</div><div className="v" style={{ fontSize: 16 }}>{d.orders.last || "–"}</div></div>
          <div className="tile"><div className="l">Open support cases</div><div className="v">{d.cases.filter((c: any) => c.status === "open").length}
            <span className="small muted"> of {d.cases.length}</span></div></div>
          <div className="tile"><div className="l">Churn estimate</div><div className="v">{h?.probability != null ? pct(h.probability) : "–"}</div></div>
        </div>
        <p className="small muted" style={{ marginBottom: 0 }}>Figures counted by code from the synced records (data as of {d.as_of}).</p>
      </div>
      {(() => {
        const r = d.recommendations.find((x: any) => x.status === "open");
        return r ? <div className="nextstep" style={{ marginTop: 14 }}><div className="k">Suggested next step</div>
          <p style={{ margin: "4px 0" }}><b>{r.text}</b></p><div className="small muted">{r.rationale} · details below</div></div> : null;
      })()}
      <ErrorBox error={actErr} />
      <div style={{ height: 14 }} />
      <div className="grid two">
        <div className="card">
          <div className="row"><h2 style={{ margin: 0 }}>Customer brief</h2><span className="grow" />
            {P.brief && <button onClick={gen} disabled={busy}>{busy ? "Writing… (local AI, up to ~1 min)" : brief ? "Generate again" : "Generate customer brief"}</button>}</div>
          <div aria-live="polite" style={{ marginTop: 8 }}>{briefErr ? <ErrorBox error={briefErr} /> : <Brief b={brief ?? d.last_brief} />}</div>
        </div>
        <div className="card"><h2>Churn estimate</h2>
          {!h || h.probability == null
            ? <p>{h ? h.signals.map((x: any) => x[1]).join("; ") : "Not scored."} This customer is not scored because they have not ordered for over 120 days.</p>
            : <>
              <div className="big">{pct(h.probability)}</div>
              <div className="small muted">estimated chance of <b>no order in the next 90 days</b></div>
              <div className="meter" data-tip={`Estimate ${pct(h.probability)}; alert line at ${pct(thr)}`}>
                <i style={{ width: `${h.probability * 100}%`, background: `var(${h.band === "high" ? "--bad" : h.band === "medium" ? "--warn" : "--good"})` }} />
                <b style={{ left: `${thr * 100}%` }} /></div>
              <div className="small muted">Black line = alert threshold {pct(thr)}. This is an estimate, not a certainty: see AI insights for how often the model is right.</div>
              <h3>Why (signals)</h3>
              {h.signals.length ? <ul className="plain">{h.signals.map((x: any, i: number) => <li key={i}>{x[1]}</li>)}</ul> : <p className="small muted">No warning signs.</p>}
              <p className="small muted">Model {h.model_version} · scored {h.as_of} · rule score {h.rule_score}/100
                {P.flag && <> · {flagged["account:" + num] ? "Flagged" : <a href="#" onClick={e => { e.preventDefault(); flag("churn", "account:" + num); }}>Flag as wrong</a>}</>}</p>
            </>}
        </div>
      </div>

      <div className="grid half" style={{ marginTop: 14 }}>
        <div className="card"><h2>Purchase history</h2>
          <p className="small muted">{d.orders.count} orders, {rm(d.orders.total_rm)} in total, last {d.orders.last || "–"}.</p>
          <BarChart points={fillMonths(d.orders.monthly_12m, d.as_of)} valueKey="sales_rm" xLabel={p => mon(p.month)} tip={p => `${p.month}: ${rm(p.sales_rm)}`} h={150} />
          <h3>Opportunities</h3>
          {d.opportunities.length ? <table><tbody>{d.opportunities.map((o: any) => (
            <tr key={o.crm_id || o.name}><td>{o.name}<div className="small muted">{o.stage} · close {o.close_date}</div></td>
              <td className="num">{rm(o.value_rm)}</td><td><Chip cls={o.state === "lost" ? "high" : o.state === "won" ? "low" : "neutral"}>{o.state}</Chip></td></tr>))}</tbody></table>
            : <Empty>No opportunities.</Empty>}
          <h3>Contacts</h3>
          {d.contacts.length ? d.contacts.map((c: any, i: number) => <div key={i} className="small">{c.full_name} · {c.job_title} · {c.email}</div>) : <Empty>No contacts.</Empty>}
        </div>
        <div className="card"><h2>Support cases &amp; messages</h2>
          {d.cases.length ? d.cases.slice(0, 8).map((c: any) => (
            <div className="case" id={"src-case:" + c.case_number} key={c.case_number}>
              <div className="row small"><b>{c.case_number}</b><span className="muted">{c.opened}</span>
                <Chip cls={c.status === "open" ? "medium" : "neutral"}>{c.status}</Chip>
                {c.sentiment && <Chip cls={c.sentiment} />}{c.intent && <Chip cls={c.intent}>{label(c.intent)}</Chip>}</div>
              <p>{c.description}</p>
              <div className="small muted">AI confidence: intent {pct(c.intent_conf)}, sentiment {pct(c.sentiment_conf)}
                {c.intent_conf < 0.5 && <b> (low, check yourself)</b>} · {c.model_version} · <a href={c.crm_link} rel="noopener">CRM record</a>
                {P.flag && <> · {flagged["case:" + c.case_number] ? "Flagged, thank you"
                  : <a href="#" onClick={e => { e.preventDefault(); flag("intent", "case:" + c.case_number); }}>Flag label as wrong</a>}</>}</div>
            </div>)) : <Empty>No support cases.</Empty>}
          {d.cases.length > 8 && <p className="small muted">{d.cases.length - 8} older cases in the activity timeline.</p>}
        </div>
      </div>

      <div className="grid half" style={{ marginTop: 14 }}>
        <div className="card"><h2>Suggested next steps</h2>
          {d.recommendations.length ? d.recommendations.map((r: any) => (
            <div className="case" key={r.rec_id}><p>{r.text}</p>
              <div className="small muted">{r.rationale} · evidence {JSON.parse(r.evidence).map((e: string) => <span key={e} className="src">{e}</span>)} ·{" "}
                <Chip cls={r.status === "open" ? "neutral" : "low"}>{r.status}</Chip></div>
              {r.status === "open" && P.decide && <div className="row" style={{ marginTop: 6 }}>
                <button onClick={() => act(() => post("/api/recommendations/" + encodeURIComponent(r.rec_id), { action: "accept" }))}>Accept → task</button>
                <button className="ghost" onClick={() => act(() => post("/api/recommendations/" + encodeURIComponent(r.rec_id), { action: "dismiss" }))}>Dismiss</button>
              </div>}
            </div>)) : <Empty>No suggestions for this customer.</Empty>}
          {P.decide && <>
            <h3>Follow-up task</h3>
            <form className="row" onSubmit={e => {
              e.preventDefault(); const form = e.currentTarget; const title = String(new FormData(form).get("title"));
              act(async () => { await post(`/api/customers/${enc}/tasks`, { title, due_days: 3 }); form.reset(); });
            }}>
              <input type="text" name="title" required minLength={3} maxLength={200} placeholder="e.g. Call about the late delivery" aria-label="Task title" style={{ flex: 1 }} />
              <button>Create task</button></form>
            <p className="small muted">Tasks are saved in this app. Writing back to Dynamics is switched off in this phase.</p>
          </>}
          {d.tasks.length > 0 && <ul className="plain small">{d.tasks.map((t: any, i: number) => <li key={i}>{t.title} · {t.assignee} · due {t.due}</li>)}</ul>}
        </div>
        <div className="card"><h2>Activity timeline</h2>
          {tl.error ? <ErrorBox error={tl.error} /> : !tl.data ? <Loading n={1} /> : !tl.data.length ? <Empty>No activity.</Empty> :
            <table><tbody>{tl.data.slice(0, 25).map((e: any, i: number) => (
              <tr key={i}><td className="small muted" style={{ whiteSpace: "nowrap" }}>{e.day}</td>
                <td><Chip cls={e.kind === "case" ? "medium" : "neutral"}>{e.kind}</Chip></td><td className="small">{e.text}</td></tr>))}</tbody></table>}
          <p className="small"><Link href={`/activity/?q=${enc}`}>All activity for this customer →</Link></p>
        </div>
      </div>
    </>
  );
}
