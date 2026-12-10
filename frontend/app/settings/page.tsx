"use client";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Chip, ErrorBox, Loading, useLoad } from "@/components/ui";
import { api, put } from "@/lib/api";

export default function Page() {
  return <Shell page="settings">{() => <Settings />}</Shell>;
}

function Settings() {
  const { data: d, error, reload } = useLoad<any>(() => api("/api/settings"), []);
  const [saved, setSaved] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<any>(null);
  if (error) return <><h1>Settings</h1><ErrorBox error={error} /></>;
  if (!d) return <><h1>Settings</h1><Loading n={2} /></>;
  return (
    <>
      <h1>Settings</h1>
      <div className="grid half">
        <div className="card"><h2>AI, data and retention settings</h2>
          <table><tbody>{Object.entries<string>(d.settings).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
          {d.can_change ? <>
            <form className="row" style={{ marginTop: 10 }} onSubmit={async e => {
              e.preventDefault(); setSaveErr(null); setSaved(null);
              try { const r: any = await put("/api/settings", { churn_threshold: +String(new FormData(e.currentTarget).get("t")) }); setSaved(String(r.churn_threshold)); reload(); }
              catch (err) { setSaveErr(err); }
            }}>
              <label>Churn alert threshold <input type="number" name="t" min="0.05" max="0.95" step="0.01" defaultValue={d.settings.churn_threshold} /></label>
              <button>Save</button>
            </form>
            <p className="small muted">Lower = more customers flagged (more recall, more false alarms). The change is logged.</p>
            {saved && <p className="small">Saved: {saved}</p>}<ErrorBox error={saveErr} />
          </> : <p className="small muted">Only the platform admin can change these.</p>}
        </div>
        <div className="card"><h2>Members &amp; roles</h2>
          <table><tbody>{d.members.map((m: any) => <tr key={m.user_id || m.name}><td>{m.name}</td><td>{m.role}</td>
            <td><Chip cls={m.status === "active" ? "ok" : "inactive"}>{m.status}</Chip></td></tr>)}</tbody></table>
          <details style={{ marginTop: 10 }}><summary>What each role can do</summary>
            {Object.entries<string[]>(d.roles).map(([r, p]) => <div key={r} className="small"><b>{r}</b>: <span className="muted">{p.join(", ")}</span></div>)}</details>
        </div>
      </div>
    </>
  );
}
