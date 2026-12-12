"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { Avatar, Chip, Empty, ErrorBox, Loading, Pager, pct, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";

export default function Page() {
  return <Shell page="customers">{q => <Customers q={q} />}</Shell>;
}

const BANDS = [["", "All"], ["high", "High risk"], ["medium", "Medium"], ["low", "Low"], ["inactive", "Inactive"]];
const SORTS: Record<string, string> = { risk: "Highest risk first", name: "Name A–Z", activity: "Most recent activity" };

function Customers({ q }: { q: URLSearchParams }) {
  const router = useRouter();
  const f = { q: q.get("q") || "", band: q.get("band") || "", segment: q.get("segment") || "", owner: q.get("owner") || "", sort: q.get("sort") || "" };
  const page = +(q.get("page") || 1);
  const { data: d, error } = useLoad<any>(() => api("/api/customers?" + qs({ ...f, page, size: 25 })), [q.toString()]);
  const go = (next: Partial<typeof f>, p = 1) => router.push("/customers/?" + qs({ ...f, ...next, page: p > 1 ? p : undefined }));
  const open = (n: string) => router.push(`/customer/?n=${encodeURIComponent(n)}`);

  return (
    <>
      <div className="hello"><h1>Customer 360</h1>
        <p className="muted">Every customer in one place. Click a row to open the full profile: purchases, support, AI brief and next step.</p></div>
      {error ? <ErrorBox error={error} /> : !d ? <Loading n={1} /> : <>
        {d.scope === "assigned" && <div className="banner info">You see only the customers assigned to you ({d.total}).</div>}
        <div className="bar-filters">
          <span className="seg" role="group" aria-label="Churn risk">
            {BANDS.map(([v, l]) => <button key={v} className={f.band === v ? "on" : ""} aria-pressed={f.band === v} onClick={() => go({ band: v })}>{l}</button>)}
          </span>
          <form className="topsearch" role="search" key={f.q} onSubmit={e => { e.preventDefault(); go({ q: String(new FormData(e.currentTarget).get("q") || "").trim() }); }}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M21 21l-4.3-4.3" /></svg>
            <input type="search" name="q" defaultValue={f.q} placeholder="Name or account number, then Enter" aria-label="Search customers" />
          </form>
          <select aria-label="Segment" value={f.segment} onChange={e => go({ segment: e.target.value })}><option value="">All segments</option>
            {(d.segments || []).map((x: string) => <option key={x}>{x}</option>)}</select>
          <select aria-label="Owner" value={f.owner} onChange={e => go({ owner: e.target.value })}><option value="">All owners</option>
            {(d.owners || []).map((x: string) => <option key={x}>{x}</option>)}</select>
          <select aria-label="Sort" value={f.sort || "risk"} onChange={e => go({ sort: e.target.value === "risk" ? "" : e.target.value })}>
            {Object.entries(SORTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
          {(f.q || f.band || f.segment || f.owner) && <button className="ghost" onClick={() => router.push("/customers/")}>Clear filters</button>}
        </div>
        {!d.items.length ? <div className="card"><Empty>No customers match these filters.</Empty></div> : (
          <div className="card scroll" style={{ padding: 0 }}>
            <table className="list">
              <thead><tr><th>Customer</th><th>Segment</th><th>Owner</th><th>Last activity</th><th>Churn estimate</th></tr></thead>
              <tbody>{d.items.map((c: any) => (
                <tr key={c.account_number} className="clickrow" onClick={() => open(c.account_number)}>
                  <td><div className="row" style={{ flexWrap: "nowrap" }}><Avatar name={c.name} />
                    <div><Link href={`/customer/?n=${encodeURIComponent(c.account_number)}`} onClick={e => e.stopPropagation()}><b>{c.name}</b></Link>
                      <div className="small muted">{c.account_number} · {c.region}{c.crm_status === "inactive" ? " · CRM: inactive" : ""}</div></div></div></td>
                  <td><span className="pill">{c.segment}</span></td><td>{c.owner_name}</td><td className="small">{c.last_activity || "–"}</td>
                  <td>{c.band ? <Chip cls={c.band}>{c.band === "inactive" ? "inactive" : `${c.band} · ${pct(c.probability)}`}</Chip> : "–"}</td>
                </tr>))}</tbody>
            </table>
            <div style={{ padding: "0 16px 12px" }}><Pager total={d.total} page={d.page} size={d.size} noun="customers" onPage={p => go({}, p)} /></div>
          </div>
        )}
        <p className="small muted">Churn estimate = the model&apos;s chance of no order in the next 90 days. An estimate, not a fact.</p>
      </>}
    </>
  );
}
