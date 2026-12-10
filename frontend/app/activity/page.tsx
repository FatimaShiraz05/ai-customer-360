"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { Chip, Empty, ErrorBox, label, Loading, Pager, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";

const KIND: Record<string, string> = { order: "Orders", case: "Support cases", phonecall: "Calls", email: "Emails", appointment: "Meetings" };

export default function Page() {
  return <Shell page="activity">{q => <Activity q={q} />}</Shell>;
}

function Activity({ q }: { q: URLSearchParams }) {
  const router = useRouter();
  const f = { type: q.get("type") || "", days: q.get("days") || "30", q: q.get("q") || "" };
  const page = +(q.get("page") || 1);
  const { data: d, error } = useLoad<any>(() => api("/api/activity?" + qs({ ...f, page, size: 50 })), [q.toString()]);
  const go = (form: Record<string, string>, p: number) => router.push("/activity/?" + qs({ ...form, page: p > 1 ? p : undefined }));

  return (
    <>
      <h1>Customer activity</h1>
      <p className="muted small">Orders (ERP), support cases and sales activities (CRM), newest first. Only customers you may open.</p>
      {error ? <ErrorBox error={error} /> : !d ? <Loading n={1} /> : <>
        {d.scope === "assigned" && <div className="banner info">Showing activity for your assigned customers only.</div>}
        <form className="filters" key={q.toString()} onSubmit={e => { e.preventDefault(); go(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>, 1); }}>
          <input type="search" name="q" defaultValue={f.q} placeholder="Customer name or number" aria-label="Customer" />
          <select name="type" aria-label="Activity type" defaultValue={f.type}><option value="">All types</option>
            {d.types.map((t: string) => <option key={t} value={t}>{KIND[t] || t}</option>)}</select>
          <select name="days" aria-label="Period" defaultValue={f.days}>
            {[7, 30, 90, 365].map(n => <option key={n} value={n}>Last {n} days</option>)}</select>
          <button>Apply</button>
        </form>
        {!d.items.length ? <Empty>No activity for these filters.</Empty> : (
          <div className="card scroll">
            <table>
              <thead><tr><th>Date</th><th>Type</th><th>Customer</th><th>What happened</th><th>Source</th></tr></thead>
              <tbody>{d.items.map((e: any, i: number) => (
                <tr key={i}>
                  <td className="small" style={{ whiteSpace: "nowrap" }}>{e.day}</td>
                  <td><Chip cls={e.kind === "case" ? "medium" : "neutral"}>{KIND[e.kind] ? KIND[e.kind].replace(/s$/, "") : e.kind}</Chip></td>
                  <td><Link href={`/customer/?n=${encodeURIComponent(e.account_number)}`}>{e.name}</Link></td>
                  <td className="small">{e.text}{e.sentiment && <> <Chip cls={e.sentiment} /> <Chip cls={e.intent}>{label(e.intent)}</Chip></>}</td>
                  <td className="small" style={{ whiteSpace: "nowrap" }}>{e.crm_link
                    ? <a href={e.crm_link} rel="noopener" data-tip="Opens the record in Dynamics 365 (simulated environment, so it will not load)">CRM record</a>
                    : e.ref || "ERP"}</td>
                </tr>))}</tbody>
            </table>
            <Pager total={d.total} page={d.page} size={d.size} noun={`events since ${d.since}`} prev="Newer" next="Older" onPage={p => go(f, p)} />
          </div>
        )}
      </>}
    </>
  );
}
