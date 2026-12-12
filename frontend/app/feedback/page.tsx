"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { Chip, Donut, ErrorBox, HBars, label, Loading, mon, NumbersTable, pct, StackedBars, ThemeBars, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";

export default function Page() {
  return <Shell page="feedback">{q => <Feedback q={q} />}</Shell>;
}

const S = [
  { key: "negative", name: "Negative", color: "var(--sbad)" },
  { key: "neutral", name: "Neutral", color: "var(--sneu)" },
  { key: "positive", name: "Positive", color: "var(--sgood)" },
];

function Feedback({ q }: { q: URLSearchParams }) {
  const router = useRouter();
  const months = +(q.get("months") || 12), segment = q.get("segment") || "";
  const { data: d, error } = useLoad<any>(() => api("/api/feedback?" + qs({ months, segment })), [months, segment]);
  const go = (o: Record<string, string | number>) => router.push("/feedback/?" + qs({ months, segment, ...o }));

  return (
    <>
      <div className="hello"><h1>Feedback &amp; sentiment</h1>
        <p className="muted">How customers feel in their support messages, and what they write about.</p></div>
      {error ? <ErrorBox error={error} /> : !d ? <Loading n={2} /> : <>
        <div className="bar-filters">
          <span className="seg" role="group" aria-label="Date range">
            {d.range_options.map((m: number) => <button key={m} className={m === months ? "on" : ""} aria-pressed={m === months} onClick={() => go({ months: m })}>{m}M</button>)}
          </span>
          <select aria-label="Segment" value={segment} onChange={e => go({ segment: e.target.value })}><option value="">All segments</option>
            {d.segment_options.map((x: string) => <option key={x}>{x}</option>)}</select>
          <span className="small muted">From {d.range_start} to {d.as_of}{d.scope === "assigned" ? " · only your assigned customers" : ""}</span>
        </div>
        <div className="tiles" style={{ marginTop: 0, marginBottom: 14 }}>
          <div className="tile card"><div className="l">Support messages</div><div className="v">{d.total}</div></div>
          <div className="tile card"><div className="l">Negative</div><div className="v">{pct(d.sentiment.negative / Math.max(1, d.total))}</div><div className="small muted">{d.sentiment.negative} messages</div></div>
          <div className="tile card"><div className="l">Positive</div><div className="v">{pct(d.sentiment.positive / Math.max(1, d.total))}</div><div className="small muted">{d.sentiment.positive} messages</div></div>
          <div className="tile card"><div className="l">Low model confidence</div><div className="v">{d.low_confidence}</div><div className="small muted">worth checking by hand</div></div>
        </div>
        <div className="grid two">
          <div className="card">
            <div className="chead"><h2>Sentiment by month</h2><span className="small muted">messages opened each month</span></div>
            <StackedBars points={d.monthly} series={S} xLabel={p => mon(p.month)}
              tip={p => `${p.month}${p.partial ? " (so far)" : ""}: ${p.negative} negative, ${p.neutral} neutral, ${p.positive} positive`} />
            <div className="legend small">{S.map(s => <span key={s.key}><i className="sw" style={{ background: s.color }} />{s.name}</span>)}</div>
            <NumbersTable head={["Month", "Negative", "Neutral", "Positive"]} rows={d.monthly.map((m: any) => [m.month, m.negative, m.neutral, m.positive])} />
          </div>
          <div className="card">
            <div className="chead"><h2>Overall</h2></div>
            <Donut center={String(d.total)} sub="messages" parts={S.map(s => ({ name: s.name, value: d.sentiment[s.key], color: s.color }))} />
            <p className="small muted">Sentiment comes from a classification model; its measured accuracy is on AI insights.</p>
          </div>
        </div>
        <div className="grid three" style={{ marginTop: 14 }}>
          <div className="card">
            <div className="chead"><h2>What negative messages are about</h2></div>
            <ThemeBars t={d.themes} />
            <p className="small muted">Themes come from keyword rules (code, not AI); one message can have several.</p>
          </div>
          <div className="card">
            <div className="chead"><h2>By segment</h2><span className="small muted">click to filter</span></div>
            <HBars rows={d.by_segment.map((s: any) => ({ name: s.segment, ...s }))} parts={S} onPick={n => go({ segment: n })} />
            <div className="legend small">{S.map(s => <span key={s.key}><i className="sw" style={{ background: s.color }} />{s.name}</span>)}</div>
            <NumbersTable head={["Segment", "Negative", "Neutral", "Positive"]} rows={d.by_segment.map((s: any) => [s.segment, s.negative, s.neutral, s.positive])} />
          </div>
          <div className="card">
            <div className="chead"><h2>Why customers wrote</h2><span className="small muted">intent model</span></div>
            <HBars rows={Object.entries(d.intents).map(([k, v]) => ({ name: label(k), n: v }))} parts={[{ key: "n", name: "Messages", color: "var(--s1)" }]} />
          </div>
        </div>
        <div className="card" style={{ marginTop: 14 }}>
          <div className="chead"><h2>Latest negative messages</h2><span className="grow" /><Link className="linkbtn" href="/insights/?kind=attention">All in AI insights →</Link></div>
          {!d.recent_negative.length ? <p className="muted small">No negative messages in this period.</p> :
            <div className="scroll"><table className="list"><thead><tr><th>Customer</th><th>Message</th><th>Model</th></tr></thead>
              <tbody>{d.recent_negative.map((i: any) => (
                <tr key={i.case_number}><td><Link href={`/customer/?n=${encodeURIComponent(i.account_number)}`}><b>{i.name}</b></Link>
                  <div className="small muted">{i.case_number} · {i.opened} · {i.status}</div></td>
                  <td>{i.description}<div className="small muted">Themes: {i.themes.join(", ") || "none"}</div></td>
                  <td style={{ whiteSpace: "nowrap" }}><Chip cls={i.intent}>{label(i.intent)}</Chip><div className="small muted">confidence {pct(i.intent_conf)}</div></td></tr>))}
              </tbody></table></div>}
        </div>
      </>}
    </>
  );
}
