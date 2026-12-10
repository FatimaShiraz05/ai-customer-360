"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import Shell from "@/components/Shell";
import { Chip, Empty, ErrorBox, Loading, Pager, pct, useLoad } from "@/components/ui";
import { api, qs } from "@/lib/api";

export default function Page() {
  return <Shell page="customers">{q => <Customers q={q} />}</Shell>;
}

function Customers({ q }: { q: URLSearchParams }) {
  const router = useRouter();
  const f = { q: q.get("q") || "", band: q.get("band") || "", segment: q.get("segment") || "", owner: q.get("owner") || "" };
  const page = +(q.get("page") || 1);
  const { data: d, error } = useLoad<any>(() => api("/api/customers?" + qs({ ...f, page, size: 25 })), [q.toString()]);
  const go = (form: Record<string, string>, p: number) => router.push("/customers/?" + qs({ ...form, page: p > 1 ? p : undefined }));

  return (
    <>
      <h1>Customers</h1>
      {error ? <ErrorBox error={error} /> : !d ? <Loading n={1} /> : <>
        {d.scope === "assigned" && <div className="banner info">You see only the customers assigned to you ({d.total}).</div>}
        <form className="filters" role="search" key={q.toString()} onSubmit={e => {
          e.preventDefault();
          go(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>, 1);
        }}>
          <input type="search" name="q" defaultValue={f.q} placeholder="Search name or account number" aria-label="Search customers" />
          <select name="band" aria-label="Risk band" defaultValue={f.band}><option value="">All risk levels</option>
            {["high", "medium", "low", "inactive"].map(b => <option key={b}>{b}</option>)}</select>
          <select name="segment" aria-label="Segment" defaultValue={f.segment}><option value="">All segments</option>
            {(d.segments || []).map((x: string) => <option key={x}>{x}</option>)}</select>
          <select name="owner" aria-label="Owner" defaultValue={f.owner}><option value="">All owners</option>
            {(d.owners || []).map((x: string) => <option key={x}>{x}</option>)}</select>
          <button>Apply</button>
        </form>
        {!d.items.length ? <Empty>No customers match these filters.</Empty> : (
          <div className="card scroll">
            <table>
              <thead><tr><th>Customer</th><th>Segment</th><th>Owner</th><th>Last activity</th><th>Churn estimate</th></tr></thead>
              <tbody>{d.items.map((c: any) => (
                <tr key={c.account_number}>
                  <td><Link href={`/customer/?n=${encodeURIComponent(c.account_number)}`}>{c.name}</Link>
                    <div className="small muted">{c.account_number} · {c.region}{c.crm_status === "inactive" ? " · CRM: inactive" : ""}</div></td>
                  <td>{c.segment}</td><td>{c.owner_name}</td><td>{c.last_activity || "–"}</td>
                  <td>{c.band ? <Chip cls={c.band}>{c.band === "inactive" ? "inactive" : `${c.band} · ${pct(c.probability)}`}</Chip> : "–"}</td>
                </tr>))}</tbody>
            </table>
            <Pager total={d.total} page={d.page} size={d.size} noun="customers" onPage={p => go(f, p)} />
          </div>
        )}
      </>}
    </>
  );
}
