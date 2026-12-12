"use client";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Avatar, Chip, ErrorBox, label, Loading, useLoad } from "@/components/ui";
import { api, put } from "@/lib/api";

export default function Page() {
  return <Shell page="settings">{() => <Settings />}</Shell>;
}

const ABOUT: Record<string, string> = {
  churn_threshold: "Churn estimate at which a customer is marked high risk (medium starts at half of it).",
  stale_after_hours: "Hours without a successful CRM sync before the app warns that data may be out of date.",
};

function Settings() {
  const { data: d, error, reload } = useLoad<any>(() => api("/api/settings"), []);
  const [saved, setSaved] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<any>(null);
  const head = <div className="hello"><h1>Settings</h1><p className="muted">Model thresholds, data rules, and who can do what in this organization.</p></div>;
  if (error) return <>{head}<ErrorBox error={error} /></>;
  if (!d) return <>{head}<Loading n={2} /></>;
  const perms = Array.from(new Set(Object.values<string[]>(d.roles).flat())).sort();
  const roles = Object.keys(d.roles);
  return (
    <>
      {head}
      <div className="grid half">
        <div className="card">
          <div className="chead"><h2>AI, data and retention</h2></div>
          {Object.entries<string>(d.settings).map(([k, v]) => (
            <div key={k} className="segrow" style={{ cursor: "default", gridTemplateColumns: "1fr auto" }}>
              <span><b>{label(k)}</b>{ABOUT[k] && <div className="small muted">{ABOUT[k]}</div>}</span><span className="pill">{v}</span></div>))}
          {d.can_change ? <>
            <form className="row" style={{ marginTop: 12 }} onSubmit={async e => {
              e.preventDefault(); setSaveErr(null); setSaved(null);
              try { const r: any = await put("/api/settings", { churn_threshold: +String(new FormData(e.currentTarget).get("t")) }); setSaved(String(r.churn_threshold)); reload(); }
              catch (err) { setSaveErr(err); }
            }}>
              <label>Churn alert threshold <input type="number" name="t" min="0.05" max="0.95" step="0.01" defaultValue={d.settings.churn_threshold} /></label>
              <button>Save</button>
            </form>
            <p className="small muted">Lower = more customers flagged (more caught, more false alarms). The change is logged.</p>
            {saved && <p className="small">Saved: {saved}</p>}<ErrorBox error={saveErr} />
          </> : <p className="small muted" style={{ marginTop: 10 }}>Only the platform admin can change these.</p>}
        </div>
        <div className="card">
          <div className="chead"><h2>Members</h2><span className="small muted">{d.members.length} people</span></div>
          {d.members.map((m: any) => (
            <div key={m.user_id || m.name} className="row" style={{ flexWrap: "nowrap", padding: "8px 0", borderBottom: "1px solid var(--line)" }}>
              <Avatar name={m.name} size={32} />
              <span style={{ flex: 1 }}><b>{m.name.replace(/ \(.*\)$/, "")}</b><div className="small muted">{label(m.role)}</div></span>
              <Chip cls={m.status === "active" ? "ok" : "inactive"}>{m.status}</Chip></div>))}
        </div>
      </div>
      <div className="card" style={{ marginTop: 14 }}>
        <div className="chead"><h2>What each role can do</h2><span className="small muted">checked by the server on every request</span></div>
        <div className="scroll"><table className="perm">
          <thead><tr><th>Permission</th>{roles.map(r => <th key={r}>{label(r)}</th>)}</tr></thead>
          <tbody>{perms.map(p => <tr key={p}><td>{label(p)}</td>
            {roles.map(r => <td key={r}>{d.roles[r].includes(p) ? <span aria-label="yes" className="up">✓</span> : <span aria-label="no" className="muted">·</span>}</td>)}</tr>)}</tbody>
        </table></div>
      </div>
    </>
  );
}
