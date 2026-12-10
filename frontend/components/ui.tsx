"use client";
// Small building blocks shared by the pages. Text is always rendered by React (escaped), never as raw HTML.
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/api";

export const rm = (n: number) => "RM " + Number(n).toLocaleString("en-MY", { maximumFractionDigits: 0 });
export const pct = (p?: number | null) => (p == null ? "–" : Math.round(p * 100) + "%");
export const mon = (m: string) =>
  new Date(m + "-01T00:00:00").toLocaleString("en", { month: "short" }) + (m.endsWith("-01") ? " " + m.slice(2, 4) : "");
export const label = (s?: string) => (s || "").replace("_", " ");

const ICON: Record<string, string> = {
  high: "▲", negative: "▲", cancel_threat: "▲", failed: "✕", denied: "✕", medium: "●", partial: "●", complaint: "●",
  low: "✓", positive: "✓", success: "✓", praise: "✓", allowed: "✓", ok: "✓",
};
export function Chip({ cls, children }: { cls: string; children?: React.ReactNode }) {
  return <span className={"chip " + cls}>{ICON[cls] ? ICON[cls] + " " : ""}{children ?? cls}</span>;
}

export const Loading = ({ n = 3 }: { n?: number }) => (
  <div className="grid kpis" aria-busy="true">{Array.from({ length: n }, (_, i) => <div key={i} className="skel" />)}</div>
);
export const Empty = ({ children }: { children: React.ReactNode }) => <p className="muted">{children}</p>;

export function ErrorBox({ error }: { error: any }) {
  if (!error || (error instanceof ApiError && error.status === 401)) return null;
  const s = error?.status;
  const msg = s === 403 ? "You do not have permission to see this." : s === 404 ? "Not found (or not available to you)."
    : "Something went wrong: " + (error?.message || String(error));
  return <div className="banner bad" role="alert">{msg}</div>;
}

/** Loads data for a page; reload() fetches again. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<any>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    setError(null);
    fn().then(d => { if (live) setData(d); }).catch(e => { if (live) { setError(e); setData(null); } });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n]);
  return { data, error, reload: () => setN(x => x + 1), setData };
}

export function KpiCard({ k }: { k: any }) {
  const delta = k.compare && k.compare.value ? Math.round(((k.value - k.compare.value) / k.compare.value) * 100) : null;
  return (
    <div className="card kpi">
      <div className="l">{k.label}</div>
      <div className="v">{k.unit === "RM" ? rm(k.value) : k.value} <span className="small muted">{k.unit !== "RM" ? k.unit : ""}</span></div>
      {delta != null && (
        <div className={"small " + (delta < 0 ? "down" : "")}>
          {delta < 0 ? "▼" : "▲"} {Math.abs(delta)}% vs {k.compare.label} ({rm(k.compare.value)})
        </div>
      )}
      <details>
        <summary>Definition &amp; source</summary>
        <dl><dt>Means</dt><dd>{k.definition}</dd><dt>Source</dt><dd>{k.source}</dd>
          <dt>Window</dt><dd>{k.window}</dd><dt>Updated</dt><dd>{k.updated || "never"}</dd></dl>
      </details>
    </div>
  );
}

export function BarChart({ points, valueKey, xLabel, tip, h = 190 }: {
  points: any[]; valueKey: string; xLabel: (p: any) => string; tip: (p: any) => string; h?: number;
}) {
  if (!points.length) return <Empty>No data in this period.</Empty>;
  const w = 640, pad = { l: 52, r: 8, t: 10, b: 26 };
  const max = Math.max(...points.map(p => p[valueKey]), 1);
  const step = Math.pow(10, Math.floor(Math.log10(max))), top = Math.ceil(max / step) * step;
  const bw = (w - pad.l - pad.r) / points.length, ih = h - pad.t - pad.b;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" role="img" aria-label="Bar chart">
      {[0, 1, 2, 3, 4].map(i => {
        const y = pad.t + ih * (1 - i / 4), v = (top * i) / 4;
        return <g key={i}><line x1={pad.l} x2={w - pad.r} y1={y} y2={y} stroke="var(--line)" />
          <text x={pad.l - 6} y={y + 4} textAnchor="end">{v >= 1000 ? (v / 1000).toLocaleString() + "k" : v}</text></g>;
      })}
      {points.map((p, i) => {
        const v = p[valueKey], bh = (ih * v) / top, x = pad.l + i * bw + 2, y = h - pad.b - bh, bwi = Math.max(bw - 4, 2);
        return (
          <g key={i} data-tip={tip(p)}>
            <rect x={pad.l + i * bw} y={pad.t} width={bw} height={ih} fill="transparent" />
            {bh > 4
              ? <path d={`M${x},${h - pad.b} V${y + 4} a4,4 0 0 1 4,-4 H${x + bwi - 4} a4,4 0 0 1 4,4 V${h - pad.b} Z`} fill={p.partial ? "var(--bar2)" : "var(--bar)"} />
              : <rect x={x} y={y} width={bwi} height={bh} fill="var(--bar)" />}
            {(points.length <= 13 || i % 2 === 0) && <text x={pad.l + i * bw + bw / 2} y={h - 8} textAnchor="middle">{xLabel(p)}</text>}
          </g>
        );
      })}
    </svg>
  );
}

export function fillMonths(list: any[], asOf: string) {
  const have = Object.fromEntries(list.map(x => [x.month, x.sales_rm]));
  const end = new Date(asOf + "T00:00:00"), out: any[] = [];
  for (let i = 11; i >= 0; i--) {
    const d = new Date(end.getFullYear(), end.getMonth() - i, 1);
    const k = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0");
    out.push({ month: k, sales_rm: have[k] || 0, partial: i === 0 });
  }
  return out;
}

export function FreshnessNote({ f }: { f: any }) {
  if (!f || !f.last_run) return <div className="banner warn" role="status">CRM has never been synced.</div>;
  let failed = "all";
  try { failed = Object.keys(JSON.parse(f.last_run.errors || "{}")).join(", ") || "all"; } catch { /* keep */ }
  return <>
    {f.stale && <div className="banner bad" role="status">Data may be stale: no successful CRM sync in the last {f.stale_after_hours} hours (last success: {f.last_success || "never"}).</div>}
    {f.last_run.status !== "success" && <div className="banner warn" role="status">Last CRM sync was <b>{f.last_run.status}</b> ({f.last_run.finished}). Records from these tables may be out of date: {failed}.</div>}
  </>;
}

export function ThemeBars({ t }: { t: Record<string, number> }) {
  const e = Object.entries(t || {});
  if (!e.length) return <Empty>No negative messages in this period.</Empty>;
  const max = Math.max(...e.map(x => x[1]));
  return (
    <table><tbody>{e.map(([k, v]) => (
      <tr key={k}><td style={{ width: "45%" }}>{k}</td>
        <td><div className="meter" style={{ margin: "4px 0" }} data-tip={`${k}: ${v}`}><i style={{ width: `${(v / max) * 100}%`, background: "var(--bar)" }} /></div></td>
        <td className="num">{v}</td></tr>
    ))}</tbody></table>
  );
}

export function Pager({ total, page, size, onPage, prev = "Previous", next = "Next", noun }: {
  total: number; page: number; size: number; onPage: (p: number) => void; prev?: string; next?: string; noun: string;
}) {
  const pages = Math.max(1, Math.ceil(total / size));
  return (
    <div className="pager"><span className="small muted">{total} {noun} · page {page} of {pages}</span>
      <button className="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>{prev}</button>
      <button className="ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>{next}</button>
    </div>
  );
}
