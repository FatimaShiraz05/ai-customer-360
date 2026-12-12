"use client";
// Small building blocks shared by the pages. Text is always rendered by React (escaped), never as raw HTML.
import { useEffect, useState } from "react";
import { ApiError } from "@/lib/api";

export const rm = (n: number) => "RM " + Number(n).toLocaleString("en-MY", { maximumFractionDigits: 0 });
export const pct = (p?: number | null) => (p == null ? "–" : Math.round(p * 100) + "%");
export const mon = (m: string) =>
  new Date(m + "-01T00:00:00").toLocaleString("en", { month: "short" }) + (m.endsWith("-01") ? " " + m.slice(2, 4) : "");
export const label = (s?: string) => (s || "").replace(/_/g, " ");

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

const niceTop = (max: number) => {
  if (max <= 0) return 1;
  const step = Math.pow(10, Math.floor(Math.log10(max)));
  const m = max / step;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * step;
};
const short = (v: number) => (v >= 1e6 ? (v / 1e6).toLocaleString(undefined, { maximumFractionDigits: 1 }) + "M"
  : v >= 1000 ? (v / 1000).toLocaleString(undefined, { maximumFractionDigits: 0 }) + "k" : String(Math.round(v)));

/** Line + soft area with a crosshair tooltip. The unfinished current month is drawn dashed. */
export function LineChart({ points, valueKey, xLabel, tip, h = 230 }: {
  points: any[]; valueKey: string; xLabel: (p: any) => string; tip: (p: any) => string; h?: number;
}) {
  const [hi, setHi] = useState<number | null>(null);
  if (!points.length) return <Empty>No data in this period.</Empty>;
  const w = 680, pad = { l: 48, r: 14, t: 14, b: 26 }, iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
  const top = niceTop(Math.max(...points.map(p => p[valueKey])));
  const X = (i: number) => pad.l + (points.length === 1 ? iw / 2 : (iw * i) / (points.length - 1));
  const Y = (v: number) => pad.t + ih * (1 - v / top);
  const done = points.filter(p => !p.partial), last = points.length - 1;
  const path = (ps: any[], off = 0) => ps.map((p, i) => `${i ? "L" : "M"}${X(i + off)},${Y(p[valueKey])}`).join(" ");
  const area = done.length > 1 ? `${path(done)} L${X(done.length - 1)},${pad.t + ih} L${X(0)},${pad.t + ih} Z` : "";
  const every = Math.ceil(points.length / 12);
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" role="img" aria-label="Line chart"
      onMouseLeave={() => setHi(null)}
      onMouseMove={e => { const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
        const x = ((e.clientX - r.left) / r.width) * w; setHi(Math.max(0, Math.min(last, Math.round(((x - pad.l) / iw) * last)))); }}>
      <defs><linearGradient id="lgA" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="var(--s1)" stopOpacity=".22" /><stop offset="1" stopColor="var(--s1)" stopOpacity="0" /></linearGradient></defs>
      {[0, 1, 2, 3, 4].map(i => <g key={i}><line x1={pad.l} x2={w - pad.r} y1={Y((top * i) / 4)} y2={Y((top * i) / 4)} stroke="var(--line)" />
        <text x={pad.l - 6} y={Y((top * i) / 4) + 4} textAnchor="end">{short((top * i) / 4)}</text></g>)}
      {area && <path d={area} fill="url(#lgA)" />}
      <path d={path(done)} fill="none" stroke="var(--s1)" strokeWidth="2" strokeLinejoin="round" />
      {points[last].partial && done.length > 0 &&
        <path d={`M${X(last - 1)},${Y(points[last - 1][valueKey])} L${X(last)},${Y(points[last][valueKey])}`} fill="none" stroke="var(--s1)" strokeWidth="2" strokeDasharray="4 4" />}
      {points.map((p, i) => (i % every === 0 || i === last) && <text key={i} x={X(i)} y={h - 8} textAnchor="middle">{xLabel(p)}</text>)}
      {hi != null && <g data-tip={tip(points[hi])}>
        <line x1={X(hi)} x2={X(hi)} y1={pad.t} y2={pad.t + ih} stroke="var(--muted)" strokeDasharray="3 3" />
        <circle cx={X(hi)} cy={Y(points[hi][valueKey])} r="5" fill="var(--s1)" stroke="var(--card)" strokeWidth="2" />
        <rect x={pad.l} y={pad.t} width={iw} height={ih} fill="transparent" />
      </g>}
      <rect x={pad.l} y={pad.t} width={iw} height={ih} fill="transparent" data-tip={hi != null ? tip(points[hi]) : ""} />
    </svg>
  );
}

/** Stacked columns for two series (bottom = first). 2px surface gap between segments. */
export function StackedBars({ points, series, xLabel, tip, h = 230, w = 680 }: {
  points: any[]; series: { key: string; name: string; color: string }[]; xLabel: (p: any) => string; tip: (p: any) => string; h?: number; w?: number;
}) {
  if (!points.length) return <Empty>No data in this period.</Empty>;
  const pad = { l: 40, r: 8, t: 12, b: 26 }, iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
  const top = niceTop(Math.max(...points.map(p => series.reduce((a, s) => a + p[s.key], 0))));
  const bw = iw / points.length, gap = Math.min(10, bw * 0.3), every = Math.ceil(points.length / (w < 500 ? 6 : 12));
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" role="img" aria-label="Stacked bar chart">
      {[0, 1, 2, 3, 4].map(i => { const y = pad.t + ih * (1 - i / 4); return <g key={i}><line x1={pad.l} x2={w - pad.r} y1={y} y2={y} stroke="var(--line)" />
        <text x={pad.l - 6} y={y + 4} textAnchor="end">{short((top * i) / 4)}</text></g>; })}
      {points.map((p, i) => {
        let base = pad.t + ih; const x = pad.l + i * bw + gap / 2, bwi = Math.max(bw - gap, 2);
        return (
          <g key={i} data-tip={tip(p)} opacity={p.partial ? 0.55 : 1}>
            <rect x={pad.l + i * bw} y={pad.t} width={bw} height={ih} fill="transparent" />
            {series.map((s, k) => {
              const hgt = (ih * p[s.key]) / top; if (hgt <= 0) return null;
              const y = base - hgt, isTop = k === series.length - 1 || series.slice(k + 1).every(t => !p[t.key]);
              const el = isTop && hgt > 4
                ? <path key={s.key} d={`M${x},${base} V${y + 4} a4,4 0 0 1 4,-4 H${x + bwi - 4} a4,4 0 0 1 4,4 V${base} Z`} fill={s.color} />
                : <rect key={s.key} x={x} y={y} width={bwi} height={Math.max(hgt - (k < series.length - 1 ? 2 : 0), 1)} fill={s.color} />;
              base = y; return el;
            })}
            {(i % every === 0 || i === points.length - 1) && <text x={pad.l + i * bw + bw / 2} y={h - 8} textAnchor="middle">{xLabel(p)}</text>}
          </g>
        );
      })}
    </svg>
  );
}

/** Donut for a part-to-whole with few parts; total in the middle, legend with counts beside it. */
export function Donut({ parts, center, sub }: { parts: { name: string; value: number; color: string }[]; center: string; sub: string }) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  if (!total) return <Empty>No data in this period.</Empty>;
  const r = 70, c = 2 * Math.PI * r; let off = 0;
  return (
    <div className="donut">
      <svg viewBox="0 0 180 180" width="170" role="img" aria-label={parts.map(p => `${p.name} ${p.value}`).join(", ")}>
        <g transform="rotate(-90 90 90)">
          {parts.map(p => { const len = (p.value / total) * c; const seg = <circle key={p.name} cx="90" cy="90" r={r} fill="none" stroke={p.color} strokeWidth="22"
            strokeDasharray={`${Math.max(len - 2, 0)} ${c}`} strokeDashoffset={-off} data-tip={`${p.name}: ${p.value} (${Math.round((p.value / total) * 100)}%)`} />;
            off += len; return seg; })}
        </g>
        <text x="90" y="88" textAnchor="middle" style={{ fontSize: 26, fontWeight: 700 }}>{center}</text>
        <text x="90" y="108" textAnchor="middle" style={{ fontSize: 11, fill: "var(--muted)" }}>{sub}</text>
      </svg>
      <div className="legend" style={{ flexDirection: "column", gap: 8 }}>
        {parts.map(p => <span key={p.name}><i className="sw" style={{ background: p.color }} />{p.name} <b style={{ color: "var(--ink)" }}>{p.value}</b> ({Math.round((p.value / total) * 100)}%)</span>)}
      </div>
    </div>
  );
}

/** Horizontal bars, optionally split in two (e.g. active + inactive), sorted by the caller. */
export function HBars({ rows, parts, onPick }: {
  rows: { name: string; [k: string]: any }[]; parts: { key: string; name: string; color: string }[]; onPick?: (name: string) => void;
}) {
  if (!rows.length) return <Empty>No data.</Empty>;
  const max = Math.max(...rows.map(r => parts.reduce((a, p) => a + (r[p.key] || 0), 0)), 1);
  return (
    <table className="hbars"><tbody>{rows.map(r => {
      const tot = parts.reduce((a, p) => a + (r[p.key] || 0), 0);
      return (
        <tr key={r.name} data-tip={`${r.name}: ` + parts.map(p => `${p.name} ${r[p.key] || 0}`).join(" · ")}>
          <td style={{ width: "32%" }}>{onPick ? <button className="linkbtn" onClick={() => onPick(r.name)}>{r.name}</button> : r.name}</td>
          <td><div style={{ display: "flex", gap: 2, height: 12, width: `${(tot / max) * 100}%`, minWidth: tot ? 4 : 0 }}>
            {parts.map(p => (r[p.key] || 0) > 0 && <i key={p.key} style={{ flex: r[p.key], background: p.color, borderRadius: 4 }} />)}
          </div></td>
          <td className="num" style={{ width: 48 }}>{tot}</td>
        </tr>);
    })}</tbody></table>
  );
}

/** Initials in a circle (decorative: the name is always written next to it). */
export const Avatar = ({ name, size = 34 }: { name: string; size?: number }) => {
  const ini = (name || "?").replace(/[^A-Za-z0-9 ]/g, "").split(" ").filter(Boolean).slice(0, 2).map(w => w[0]).join("").toUpperCase();
  return <span className="avatar" aria-hidden="true" style={{ width: size, height: size, fontSize: size * 0.38, flex: "none" }}>{ini}</span>;
};

/** "Show the numbers" table under a chart (the accessible view of the same data). */
export function NumbersTable({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <details className="small"><summary className="muted" style={{ cursor: "pointer" }}>Show the numbers</summary>
      <div className="scroll"><table><thead><tr>{head.map((h, i) => <th key={h} className={i ? "num" : ""}>{h}</th>)}</tr></thead>
        <tbody>{rows.map(r => <tr key={String(r[0])}>{r.map((c, i) => <td key={i} className={i ? "num" : ""}>{c}</td>)}</tr>)}</tbody></table></div>
    </details>
  );
}
