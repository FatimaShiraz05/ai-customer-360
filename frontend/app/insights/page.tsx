"use client";
import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Chip, Empty, ErrorBox, label, Loading, pct, ThemeBars, useLoad } from "@/components/ui";
import { api, post, qs } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function Page() {
  return <Shell page="insights">{q => <Insights kind={q.get("kind") || "attention"} />}</Shell>;
}

function Insights({ kind }: { kind: string }) {
  const s = useSession();
  return (
    <>
      <div className="hello"><h1>AI insights</h1>
        <p className="muted">Ask about your customers in plain English, check what the models flagged, and see how accurate they are.</p></div>
      {s.can("view_customers") && <Ask />}
      {s.can("view_customers") && <Evidence kind={kind} />}
      {s.can("view_ai_quality") ? <Quality />
        : <p className="small muted">Model quality reports are shown to sales managers, analysts and the platform admin.</p>}
    </>
  );
}

const BY: Record<string, string> = {
  ai: "read by the local AI model", keywords: "read by keyword rules (the AI was not used or failed)", you: "question type chosen by you",
};

function Ask() {
  const [text, setText] = useState("");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const send = async (question: string, intent?: string) => {
    if (question.trim().length < 3) return;
    setBusy(true); setErr(null);
    try { setRes(await post("/api/ask", { question, intent })); } catch (e) { setErr(e); }
    setBusy(false);
  };
  const examples: string[] = res?.examples || ["What were total sales in the last 90 days?", "Who are our top 5 customers this year?",
    "Which cafe customers might leave us?", "What are customers complaining about lately?"];
  return (
    <div className="card ask" style={{ marginBottom: 14 }}>
      <div className="chead"><h2>Ask about your customers</h2><span className="small muted">plain English</span></div>
      <form className="row" style={{ flexWrap: "nowrap" }} onSubmit={e => { e.preventDefault(); send(text); }}>
        <input type="text" value={text} onChange={e => setText(e.target.value)} maxLength={300} placeholder="e.g. Which restaurant customers might leave us?"
          aria-label="Your question" style={{ flex: 1 }} />
        <button disabled={busy || text.trim().length < 3}>{busy ? "Thinking…" : "Ask"}</button>
      </form>
      <div className="legend" style={{ marginTop: 8 }}>
        {examples.slice(0, 7).map(x => <button key={x} type="button" className="ghost exq" onClick={() => { setText(x); send(x); }}>{x}</button>)}
      </div>
      <div aria-live="polite">
        <ErrorBox error={err} />
        {res && <div className="answer">
          <p className="big-answer">{res.text}</p>
          {res.intent && <p className="small muted">
            I read this as <b>{res.intent_label}</b>
            {res.filters.segment && <> · segment <b>{res.filters.segment}</b></>}
            {res.filters.band && <> · <b>{res.filters.band}</b> risk</>}
            {res.filters.days && <> · last <b>{res.filters.days}</b> days</>}
            {res.filters.limit && <> · top <b>{res.filters.limit}</b></>}
            {" "}({BY[res.read_by]}{res.read_by === "ai" ? ", " + res.model_version : ""}). Numbers counted by code.
            {res.ai_error && <> AI note: {res.ai_error}.</>}</p>}
          <div className="row small">
            <label htmlFor="fix">{res.intent ? "Read it wrong? Answer it as:" : "Pick what you meant:"}</label>
            <select id="fix" value="" onChange={e => e.target.value && send(res.question, e.target.value)}>
              <option value="">choose a question type…</option>
              {Object.entries(res.intents).map(([k, v]) => <option key={k} value={k}>{String(v)}</option>)}</select>
          </div>
          {res.rows?.length > 0 && <div className="scroll" style={{ marginTop: 10 }}><table>
            <thead><tr>{res.head.map((h: string) => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{res.rows.map((r: any[], i: number) => <tr key={i}>{r.map((c, j) => <td key={j}>
              {c && typeof c === "object" ? <Link href={`/customer/?n=${encodeURIComponent(c.n)}`}>{c.name}</Link> : c}</td>)}</tr>)}</tbody>
          </table></div>}
          {res.more > 0 && <p className="small muted">{res.more} more not shown.</p>}
          {res.definition && <p className="small muted">{res.definition} Window: {res.window}. Data as of {res.as_of}
            {res.scope === "assigned" ? "; only customers assigned to you" : ""}.</p>}
        </div>}
      </div>
    </div>
  );
}

function Evidence({ kind }: { kind: string }) {
  const { data: x, error } = useLoad<any>(() => api("/api/insights?" + qs({ kind, days: 90 })), [kind]);
  const [flagged, setFlagged] = useState<Record<string, string>>({});
  const tab = (k: string, t: string) => <Link href={`/insights/?kind=${k}`} className={k === kind ? "chip neutral" : ""} style={{ padding: "2px 8px" }}>{t}</Link>;
  const flag = async (num: string) => {
    try { await post("/api/insights/flag", { kind: "intent", ref: "case:" + num, reason: "flagged from AI insights" }); setFlagged(f => ({ ...f, [num]: "Flagged, thank you" })); }
    catch (e: any) { setFlagged(f => ({ ...f, [num]: "Could not flag: " + e.message })); }
  };
  return (
    <div className="card" style={{ marginBottom: 14 }}>
      <div className="row"><h2 style={{ margin: 0 }}>Messages that need attention</h2><span className="grow" />
        {tab("attention", "Negative or leaving")} {tab("low_confidence", "Low confidence")} {tab("all", "All")}</div>
      {error ? <ErrorBox error={error} /> : !x ? <Loading n={1} /> : <>
        <p className="small muted">Last 90 days, only customers you may open. Each row is a model output with its confidence and version; the message itself is the evidence. {x.total} found.</p>
        {!x.total ? <Empty>Nothing to show for this filter.</Empty> : <>
          <div className="legend" style={{ marginBottom: 8 }}>{Object.entries(x.themes).map(([k, v]) => <span key={k} className="chip neutral">{k} {String(v)}</span>)}</div>
          <div className="scroll"><table>
            <thead><tr><th>Customer</th><th>Message (evidence)</th><th>Model output</th><th /></tr></thead>
            <tbody>{x.items.slice(0, 60).map((i: any) => (
              <tr key={i.case_number}>
                <td><Link href={`/customer/?n=${encodeURIComponent(i.account_number)}`}>{i.name}</Link>
                  <div className="small muted">{i.case_number} · {i.opened} · {i.status}</div>
                  {i.band && <Chip cls={i.band}>{i.band === "inactive" ? "inactive" : `churn ${pct(i.probability)}`}</Chip>}</td>
                <td>{i.description}<div className="small muted">Themes: {i.themes.join(", ") || "none"}</div></td>
                <td style={{ whiteSpace: "nowrap" }}><Chip cls={i.sentiment} /> {pct(i.sentiment_conf)}<br />
                  <Chip cls={i.intent}>{label(i.intent)}</Chip> {pct(i.intent_conf)}{i.intent_conf < 0.5 && <b className="small"> low</b>}
                  <div className="small muted">{i.model_version}</div></td>
                <td>{flagged[i.case_number] ? <span className="small muted">{flagged[i.case_number]}</span>
                  : i.flags ? <span className="small muted">flagged {i.flags}×</span>
                  : <button className="ghost" onClick={() => flag(i.case_number)}>Flag as wrong</button>}</td>
              </tr>))}</tbody>
          </table></div>
        </>}
      </>}
    </div>
  );
}

function ScoreTable({ title, s }: { title: string; s: any }) {
  if (!s) return null;
  return <>
    <h3>{title} · macro F1 {s.macro_f1} · accuracy {pct(s.accuracy)}</h3>
    <table><thead><tr><th>Class</th><th className="num">Precision</th><th className="num">Recall</th><th className="num">F1</th><th className="num">Messages</th></tr></thead>
      <tbody>{Object.entries<any>(s.per_class).map(([k, v]) => <tr key={k}><td>{label(k)}</td><td className="num">{v.precision.toFixed(2)}</td>
        <td className="num">{v.recall.toFixed(2)}</td><td className="num">{v["f1-score"].toFixed(2)}</td><td className="num">{v.support}</td></tr>)}</tbody></table>
  </>;
}

function Quality() {
  const { data: d, error } = useLoad<any>(() => api("/api/ai-quality"), []);
  if (error) return <ErrorBox error={error} />;
  if (!d) return <Loading n={2} />;
  const n = d.nlp, ch = d.churn, m = ch?.test, be = d.brief_eval;
  const row = (name: React.ReactNode, r: any) => <tr><td>{name}</td><td className="num">{r.pr_auc}</td><td className="num">{pct(r.precision)}</td>
    <td className="num">{pct(r.recall)}</td><td className="num">{r.flagged}</td><td className="num">{r.brier}</td></tr>;
  return <>
    <h2>Model quality</h2>
    <p className="muted small">How well each AI part works, measured on data it did not learn from. Low numbers are shown as they are.</p>
    <div className="grid half">
      <div className="card"><h2>Sentiment &amp; intent of support messages</h2>
        {!n ? <Empty>Not evaluated yet. Run eval_nlp.py.</Empty> : <>
          <p className="small muted">{n.n_test} held-out messages written from templates the model never saw ({n.n_train} for training). {n.held_out}.</p>
          <h3>In use: {n.baseline.version}</h3><ScoreTable title="Intent" s={n.baseline.intent} /><ScoreTable title="Sentiment" s={n.baseline.sentiment} />
          {n.llm && <><h3>Compared: {n.llm.version} (local LLM, {n.llm.seconds_per_message}s per message, {n.llm.answers_rejected_by_code} answers rejected by code checks)</h3>
            <ScoreTable title="Intent" s={n.llm.intent} /><ScoreTable title="Sentiment" s={n.llm.sentiment} /></>}
          <p className="small muted">{d.cases_classified} cases classified; {d.low_confidence_cases} have intent confidence under 50% and are marked &quot;check yourself&quot; on the profile.</p>
        </>}
      </div>
      <div className="card"><h2>Churn estimate</h2>
        {!ch ? <Empty>Not evaluated yet.</Empty> : <>
          <p className="small muted">Predicts: <b>{ch.outcome}</b>. Trained on cutoffs {ch.split.train[0]}…{ch.split.train.at(-1)}, threshold picked on {ch.split.validation.join(", ")},
            tested once on {ch.split.test.join(", ")} ({ch.rows.test} customer-months, {pct(ch.base_rate.test)} actually stopped).</p>
          <table><thead><tr><th /><th className="num">PR-AUC</th><th className="num">Precision</th><th className="num">Recall</th><th className="num">Flagged</th><th className="num">Brier</th></tr></thead>
            <tbody>{row("Rule score (baseline)", m.rule_baseline)}{row(<b>Tree model (in use)</b>, m.tree_model)}</tbody></table>
          <p className="small muted">PR-AUC: 1.0 is perfect; guessing scores about {ch.base_rate.test}. Precision: of the customers we flag, how many really stopped. Recall: of those who stopped, how many we flagged. Brier: lower is better (the rule score is not a probability, so its Brier is only rough).</p>
          <h3>Calibration (tree model, test data)</h3>
          <table><thead><tr><th>Estimate range</th><th className="num">Customers</th><th className="num">Avg estimate</th><th className="num">Actually stopped</th></tr></thead>
            <tbody>{m.tree_model.calibration.map((b: any, i: number) => <tr key={i}><td>{pct(b.from)}–{pct(b.to)}</td><td className="num">{b.n}</td>
              <td className="num">{pct(b.mean_predicted)}</td><td className="num">{pct(b.observed_rate)}</td></tr>)}</tbody></table>
          <p className="small muted">If &quot;avg estimate&quot; and &quot;actually stopped&quot; are close, the percentages can be read as real chances.</p>
        </>}
      </div>
    </div>
    <div className="grid half" style={{ marginTop: 14 }}>
      <div className="card"><h2>Customer briefs</h2>
        {be && <><p className="small">Test run ({be.model}): {be.ok}/{be.customers} briefs passed the code checks, {be.points_rejected} AI sentences rejected, about {be.avg_seconds}s each.{" "}
          {be.manual_review && <><b>Read by hand: {be.manual_review.accurate} of {be.manual_review.ai_sentences} AI sentences accurate</b>, {be.manual_review.imprecise} imprecise
            (e.g. &quot;{be.manual_review.imprecise_examples[0].sentence}&quot; for a message that threatens to switch supplier).</>}</p>
          <p className="small muted">{be.note}</p></>}
        <h3>Briefs generated in this organization</h3>
        {d.briefs.length ? <>
          <table><tbody>{d.briefs.map((b: any) => <tr key={b.status}><td><Chip cls={b.status} /></td><td className="num">{b.n} briefs</td><td className="num">avg {b.avg_s?.toFixed(1)}s</td></tr>)}</tbody></table>
          <p className="small muted">{d.brief_bullets_rejected} AI points were dropped by the code checks (unknown source, number not in source, or an email address).</p>
        </> : <Empty>No briefs generated yet.</Empty>}
      </div>
      <div className="card"><h2>Negative message themes (90 days)</h2><ThemeBars t={d.negative_themes_90d} />
        <details className="small"><summary>Keyword rules</summary>{Object.entries<string>(d.theme_rules).map(([k, v]) => <div key={k}><b>{k}</b>: <code>{v}</code></div>)}</details>
        <h2 style={{ marginTop: 14 }}>Flags from users</h2>
        {d.flags.length ? <table><tbody>{d.flags.map((f: any, i: number) => <tr key={i}><td>{f.kind}</td><td>{f.ref}</td><td className="small muted">{f.user_id} · {f.created_at}</td></tr>)}</tbody></table>
          : <Empty>No flags yet. People can flag a wrong label or estimate on the customer page.</Empty>}
      </div>
    </div>
  </>;
}
