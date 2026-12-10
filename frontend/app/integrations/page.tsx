"use client";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Chip, ErrorBox, FreshnessNote, Loading, useLoad } from "@/components/ui";
import { api, post } from "@/lib/api";

export default function Page() {
  return <Shell page="integrations">{() => <Integrations />}</Shell>;
}

const fmt = (o: Record<string, unknown>, sep: string, join: string) => Object.entries(o).map(([k, v]) => k + sep + v).join(join);

function Integrations() {
  const { data: d, error, reload } = useLoad<any>(() => api("/api/integrations"), []);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [syncErr, setSyncErr] = useState<any>(null);
  if (error) return <><h1>Integrations</h1><ErrorBox error={error} /></>;
  if (!d) return <><h1>Integrations</h1><Loading n={2} /></>;
  const f = d.freshness;
  const sync = async (simulate: string) => {
    setBusy(true); setSyncErr(null); setRes(null);
    try { setRes(await post("/api/integrations/sync", { simulate })); setTimeout(reload, 1200); } catch (e) { setSyncErr(e); }
    setBusy(false);
  };
  return (
    <>
      <h1>Integrations</h1>
      <FreshnessNote f={f} />
      <p className="small muted">Last successful sync {f.last_success || "never"}{f.hours_since_success != null ? ` (${f.hours_since_success} h ago)` : ""} ·{" "}
        {f.failed_or_partial_30d} failed or partial run(s) in 30 days · data counts as stale after {f.stale_after_hours} h.</p>
      <div className="grid half">
        <div className="card"><h2>CRM: {d.crm.type}</h2><p className="small">{d.crm.mode} · {d.crm.env_url}</p>
          <h3>Columns read (only these)</h3>
          {Object.entries<string[]>(d.crm.tables).map(([t, c]) => <div key={t} className="small"><b>{t}</b>: <span className="muted">{c.join(", ")}</span></div>)}
          <h3>Checkpoints (incremental sync)</h3>
          {d.checkpoints.map((c: any) => <div key={c.table_name} className="small">{c.table_name}: changes after {c.last_modified}</div>)}
        </div>
        <div className="card"><h2>Run a sync</h2>
          {d.can_run ? <>
            <p className="small muted">Reads changes from the simulated Dataverse API. You can inject a failure to see how it is handled.</p>
            <form className="row" onSubmit={e => { e.preventDefault(); sync(String(new FormData(e.currentTarget).get("simulate"))); }}>
              <select name="simulate" aria-label="Simulate"><option value="none">Normal</option><option value="throttle">CRM throttling (429/503)</option>
                <option value="table_down">One table failing</option><option value="bad_secret">Wrong client secret</option>
                <option value="crm_delete">A customer is deleted in the CRM</option></select>
              <button disabled={busy}>{busy ? "Syncing…" : "Sync now"}</button>
            </form>
            <div aria-live="polite">
              {res && <p><Chip cls={res.status} /> {res.retries} retries. {Object.keys(res.errors).length ? "Errors: " + fmt(res.errors, ": ", "; ") : "No errors."}
                {Object.keys(res.counts || {}).some(k => k.endsWith("_deleted")) &&
                  " Removed because deleted in the CRM: " + Object.entries<any>(res.counts).filter(([k]) => k.endsWith("_deleted")).map(([k, v]) => `${k.replace("_deleted", "")} ${v}`).join(", ") + "."}</p>}
              <ErrorBox error={syncErr} />
            </div>
          </> : <p className="muted">Only the platform admin can start a sync.</p>}
          <h3>ERP</h3><p className="small">{d.erp.type} · {d.erp.rows} order rows</p>
          <h3>Analytics warehouse</h3>
          {d.warehouse && <p className="small">
            {d.warehouse.type === "snowflake"
              ? <>Snowflake · {d.warehouse.database} · role {d.warehouse.role} (read-only) · warehouse {d.warehouse.warehouse}</>
              : <>Local curated views (same SQL as the Snowflake views; Snowflake not connected in this run)</>}
            {d.warehouse.last_query_ms != null && <> · last query {d.warehouse.last_query_ms} ms</>}
            {d.warehouse.credits_this_month != null && <><br />Credits this month: {d.warehouse.credits_this_month} of {d.warehouse.monthly_cap_credits} (warehouse suspends at the cap)</>}
            {d.warehouse.cost_error && <><br /><span className="muted">Cost view unavailable: {d.warehouse.cost_error}</span></>}
          </p>}
        </div>
      </div>
      <div className="card" style={{ marginTop: 14 }}><h2>Sync history</h2>
        <div className="scroll"><table>
          <thead><tr><th>#</th><th>Started</th><th>Status</th><th>By</th><th>Rows read</th><th>Errors</th></tr></thead>
          <tbody>{d.runs.map((r: any) => (
            <tr key={r.run_id}><td>{r.run_id}</td><td className="small">{r.started}</td><td><Chip cls={r.status} /></td><td className="small">{r.triggered_by}</td>
              <td className="small">{fmt(r.counts, " ", ", ")}</td><td className="small">{fmt(r.errors, ": ", "; ") || "–"}</td></tr>))}</tbody>
        </table></div>
      </div>
    </>
  );
}
