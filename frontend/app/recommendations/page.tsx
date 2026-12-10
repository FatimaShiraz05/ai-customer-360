"use client";
import Link from "next/link";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Chip, Empty, ErrorBox, Loading, pct, useLoad } from "@/components/ui";
import { api, post } from "@/lib/api";
import { useSession } from "@/lib/session";

export default function Page() {
  return <Shell page="recommendations">{() => <Recs />}</Shell>;
}

function Recs() {
  const s = useSession();
  const { data: recs, error, reload } = useLoad<any[]>(() => api("/api/recommendations"), [s.org]);
  const [actErr, setActErr] = useState<any>(null);
  const decide = async (id: string, action: string) => {
    setActErr(null);
    const body: any = { action };
    if (action === "route") body.assignee = s.org === "org-a" ? "u-chen" : "u-hana";      // the org's demo support agent
    try { await post("/api/recommendations/" + encodeURIComponent(id), body); reload(); } catch (e) { setActErr(e); }
  };
  return (
    <>
      <h1>Recommendations</h1>
      <p className="muted small">Suggested next steps for customers with medium or high churn estimates. Made by plain rules from the signals; each shows its evidence.
        Nothing is sent to customers. Accept or route creates a follow-up task; every decision is logged.</p>
      <ErrorBox error={actErr} />
      {error ? <ErrorBox error={error} /> : !recs ? <Loading n={2} /> : !recs.length ? <Empty>No open recommendations. Good news, or nothing is assigned to you.</Empty> : (
        <div className="card scroll"><table>
          <thead><tr><th>Customer</th><th>Suggestion</th><th>Evidence</th><th /></tr></thead>
          <tbody>{recs.map(r => (
            <tr key={r.rec_id}>
              <td><Link href={`/customer/?n=${encodeURIComponent(r.account_number)}`}>{r.name}</Link><div><Chip cls={r.band}>{`${r.band} · ${pct(r.probability)}`}</Chip></div></td>
              <td>{r.text}<div className="small muted">{r.rationale}</div></td>
              <td>{r.evidence.map((e: string) => <span key={e} className="src">{e}</span>)}</td>
              <td style={{ whiteSpace: "nowrap" }}>
                <button onClick={() => decide(r.rec_id, "accept")}>Accept</button>{" "}
                <button className="ghost" onClick={() => decide(r.rec_id, "dismiss")}>Dismiss</button>{" "}
                {s.role() === "sales_manager" && <button className="ghost" onClick={() => decide(r.rec_id, "route")}>Route to support</button>}
              </td>
            </tr>))}</tbody>
        </table></div>
      )}
    </>
  );
}
