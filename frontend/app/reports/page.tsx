"use client";
import { useState } from "react";
import Shell from "@/components/Shell";
import { Chip, ErrorBox, Loading, useLoad } from "@/components/ui";
import { API_BASE, api, headers, store } from "@/lib/api";

export default function Page() {
  return <Shell page="reports">{() => <Reports />}</Shell>;
}

function Reports() {
  const { data: d, error } = useLoad<any>(() => api("/api/reports"), []);
  const [msg, setMsg] = useState<Record<string, string>>({});
  const download = async (id: string) => {
    setMsg(m => ({ ...m, [id]: "Preparing…" }));
    try {
      const r = await fetch(`${API_BASE}/api/export/report/${id}.csv`, { headers: headers() });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob()); a.download = `${id}_${store.org}_${d.as_of}.csv`; a.click();
      setMsg(m => ({ ...m, [id]: "Downloaded. This download is recorded in the audit log." }));
    } catch (e: any) { setMsg(m => ({ ...m, [id]: "Could not download: " + e.message })); }
  };
  return (
    <>
      <div className="hello"><h1>Reports</h1>
        <p className="muted">Ready-made CSV files that open in Excel or Google Sheets. Every download is logged.</p></div>
      {error ? <ErrorBox error={error} /> : !d ? <Loading n={2} /> : <>
        <div className="grid half">
          {d.reports.map((r: any) => (
            <div key={r.id} className="card rep">
              <span className="ic"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M8 13h8M8 17h5" /></svg></span>
              <div style={{ flex: 1 }}>
                <div className="row"><h2 style={{ margin: 0 }}>{r.title}</h2>
                  {r.customer_level ? <Chip cls="medium">customer level</Chip> : <Chip cls="neutral">aggregates</Chip>}</div>
                <p className="small muted" style={{ margin: "6px 0 10px" }}>{r.about}</p>
                {r.allowed ? <button onClick={() => download(r.id)}>Download CSV</button>
                  : <p className="small muted">Your role cannot download this report.</p>}
                {msg[r.id] && <p className="small" aria-live="polite">{msg[r.id]}</p>}
              </div>
            </div>))}
        </div>
        <p className="small muted" style={{ marginTop: 10 }}>Data as of {d.as_of}. Customer-level files contain names: share them only inside your team.</p>
      </>}
    </>
  );
}
