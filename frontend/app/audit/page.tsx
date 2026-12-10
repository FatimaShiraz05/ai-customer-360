"use client";
import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Chip, Empty, ErrorBox, Loading, useLoad } from "@/components/ui";
import { api, put, qs } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function Page() {
  return <Shell page="audit">{q => <Audit outcome={q.get("outcome") || ""} page={+(q.get("page") || 1)} />}</Shell>;
}

function Audit({ outcome, page }: { outcome: string; page: number }) {
  const s = useSession();
  const log = useLoad<any>(() => api("/api/audit?" + qs({ outcome, page, size: 50 })), [outcome, page]);
  const sec = useLoad<any>(() => api("/api/security"), []);
  const [memErr, setMemErr] = useState<any>(null);
  const change = async (uid: string, body: object) => {
    setMemErr(null);
    try { await put("/api/members/" + encodeURIComponent(uid), body); sec.reload(); log.reload(); } catch (e) { setMemErr(e); }
  };
  const S = sec.data, d = log.data;
  const editable = (m: any) => S?.can_manage && m.role !== "platform_admin" && m.user_id !== s.me?.user_id;

  return (
    <>
      <h1>Security &amp; audit</h1>
      {sec.error ? <ErrorBox error={sec.error} /> : !S ? <Loading n={2} /> : <>
        {S.alerts.length ? S.alerts.map((a: any, i: number) => <div key={i} className="banner warn" role="status">⚠ {a.text}</div>)
          : <div className="banner info">No alerts in the last 24 hours.</div>}
        <div className="grid half">
          <div className="card"><h2>Access failures, last 24 hours</h2>
            {S.denied.length ? <table><thead><tr><th>Who</th><th>Tried to</th><th className="num">Times</th></tr></thead>
              <tbody>{S.denied.map((x: any, i: number) => <tr key={i}><td>{x.actor}</td><td>{x.action}</td><td className="num">{x.n}</td></tr>)}</tbody></table>
              : <Empty>No denied requests.</Empty>}
            <h3>Exports, last 24 hours</h3>
            {S.exports.length ? S.exports.map((x: any) => <div key={x.actor} className="small">{x.actor}: {x.n}</div>) : <Empty>No exports.</Empty>}
            <details className="small" style={{ marginTop: 8 }}><summary>Alert rules</summary>
              <ul className="plain">{S.alert_rules.map((r: string) => <li key={r}>{r}</li>)}</ul></details>
          </div>
          <div className="card"><h2>Users and roles</h2>
            <div className="scroll"><table>
              <thead><tr><th>User</th><th>Role</th><th>Status</th>{S.can_manage && <th />}</tr></thead>
              <tbody>{S.members.map((m: any) => (
                <tr key={m.user_id}>
                  <td>{m.name}<div className="small muted">{m.user_id}</div></td>
                  <td>{editable(m)
                    ? <select aria-label={`Role of ${m.name}`} value={m.role} onChange={e => change(m.user_id, { role: e.target.value })}>
                        {S.assignable_roles.map((r: string) => <option key={r}>{r}</option>)}</select>
                    : m.role}</td>
                  <td><Chip cls={m.status === "active" ? "ok" : "inactive"}>{m.status}</Chip></td>
                  {S.can_manage && <td>{editable(m) && <button className="ghost" onClick={() => change(m.user_id, { status: m.status === "active" ? "inactive" : "active" })}>
                    {m.status === "active" ? "Deactivate" : "Reactivate"}</button>}</td>}
                </tr>))}</tbody>
            </table></div>
            <p className="small muted">{S.can_manage ? "Changes take effect on the user's next request and are written to the audit log." : "Only the organization admin can change roles."}</p>
            <ErrorBox error={memErr} />
          </div>
        </div>
      </>}
      <h2 style={{ marginTop: 14 }}>Audit log</h2>
      <p className="muted small">Append-only: the database refuses edits and deletes. No tokens, secrets or message text are stored here.</p>
      <div className="filters"><Link href="/audit/">All</Link> · <Link href="/audit/?outcome=denied">Denied only</Link> · <Link href="/audit/?outcome=allowed">Allowed only</Link></div>
      {log.error ? <ErrorBox error={log.error} /> : !d ? <Loading n={1} /> : (
        <div className="card scroll"><table>
          <thead><tr><th>Time (UTC)</th><th>Who</th><th>Action</th><th>Resource</th><th>Result</th><th>Detail</th></tr></thead>
          <tbody>{d.items.map((e: any, i: number) => (
            <tr key={i}><td className="small">{e.ts}</td><td>{e.actor}</td><td>{e.action}</td><td className="small">{e.resource}</td>
              <td><Chip cls={e.outcome} /></td><td className="small muted">{e.detail || ""}</td></tr>))}</tbody>
        </table>
          <div className="pager"><span className="small muted">{d.total} events</span>
            {page > 1 && <Link href={"/audit/?" + qs({ outcome, page: page - 1 })}>Newer</Link>}
            {page * 50 < d.total && <Link href={"/audit/?" + qs({ outcome, page: page + 1 })}>Older</Link>}</div>
        </div>
      )}
    </>
  );
}
