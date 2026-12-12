"use client";
// Page frame: header, role-aware navigation, organization switcher, sign-out, tooltip, and the access guard.
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { api, store } from "@/lib/api";
import { NAV, useSession } from "@/lib/session";
import { label, Loading } from "./ui";

function Tooltip() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const move = (e: MouseEvent) => {
      const tip = ref.current; if (!tip) return;
      const t = (e.target as HTMLElement)?.closest?.("[data-tip]") as HTMLElement | null;
      if (!t) { tip.style.display = "none"; return; }
      tip.textContent = t.dataset.tip || ""; tip.style.display = "block";
      tip.style.left = Math.min(e.clientX + 12, innerWidth - 290) + "px"; tip.style.top = e.clientY + 14 + "px";
    };
    document.addEventListener("mousemove", move);
    return () => document.removeEventListener("mousemove", move);
  }, []);
  return <div className="tip" ref={ref} role="tooltip" />;
}

const ICONS: Record<string, string> = {
  overview: "M3 13h8V3H3zM13 21h8V11h-8zM3 21h8v-6H3zM13 3v6h8V3z",
  customers: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8",
  activity: "M22 12h-4l-3 9L9 3l-3 9H2",
  sales: "M3 3v18h18M7 15l4-4 3 3 5-6",
  reports: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M8 13h8M8 17h5",
  insights: "M12 3l1.9 5.8L20 10l-6.1 1.2L12 17l-1.9-5.8L4 10l6.1-1.2zM19 17l.8 2.2L22 20l-2.2.8L19 23l-.8-2.2L16 20l2.2-.8z",
  feedback: "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2zM8 10h.01M12 10h.01M16 10h.01",
  recommendations: "M9 11l3 3L22 4M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11",
  integrations: "M8 7h8M8 17h8M4 7a1 1 0 1 0 0 .1M20 7a1 1 0 1 0 0 .1M4 17a1 1 0 1 0 0 .1M20 17a1 1 0 1 0 0 .1M12 7v10",
  audit: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z",
};
export const Icon = ({ k }: { k: string }) => <svg viewBox="0 0 24 24" aria-hidden="true"><path d={ICONS[k] || ICONS.overview} /></svg>;

/** Plain header for the sign-in page (no navigation yet). */
export function Header() {
  return (
    <header>
      <span className="logo" style={{ padding: 0, color: "var(--ink)" }}><span className="mark">N</span>
        <span><b>Nexus 360</b><small style={{ color: "var(--muted)" }}>AI Customer Intelligence</small></span></span>
      <span className="demo">Demo · fictional data · Dynamics 365 simulated</span>
    </header>
  );
}

function TopBar({ onMenu }: { onMenu: () => void }) {
  const s = useSession();
  const router = useRouter();
  const [q, setQ] = useState("");
  const name = s.me?.name || "";
  return (
    <header>
      <button className="menubtn" aria-label="Open menu" onClick={onMenu}>☰</button>
      {s.can("view_customers") ? (
        <form className="topsearch" role="search" onSubmit={e => { e.preventDefault(); router.push("/customers/?q=" + encodeURIComponent(q.trim())); }}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M21 21l-4.3-4.3" /></svg>
          <input type="search" aria-label="Search customers" placeholder="Search customers by name or account number" value={q} onChange={e => setQ(e.target.value)} />
        </form>
      ) : <span className="grow" />}
      <span className="grow" />
      <span className="demo">Demo · fictional data</span>
      {s.me && <Bell />}
      {s.me && s.me.orgs.length > 1 && (
        <label className="orgpick small">Organization{" "}
          <select value={s.org || ""} onChange={e => s.switchOrg(e.target.value)}>
            {s.me.orgs.map(o => <option key={o.org_id} value={o.org_id}>{o.name}</option>)}
          </select>
        </label>
      )}
      {s.me && <span className="who"><span className="avatar" aria-hidden="true">{name.slice(0, 1).toUpperCase()}</span>
        <span><span className="n">{name.replace(/ \(.*\)$/, "")}</span><br /><span className="r">{label(s.role() || "no access")}</span></span></span>}
      {s.me && <button className="ghost" onClick={() => s.signOut()}>Sign out</button>}
    </header>
  );
}

type Note = { id: string; level: string; title: string; detail: string; href: string; count: number };

/** Bell with alerts worked out by the server from the current data. "Seen" is remembered in this browser only. */
function Bell() {
  const s = useSession();
  const [items, setItems] = useState<Note[] | null>(null);
  const [open, setOpen] = useState(false);
  const key = `c360_seen_${s.me?.user_id}_${s.org}`;
  const [seen, setSeen] = useState<string[]>([]);
  useEffect(() => {
    if (!s.me || !s.org) return;
    let live = true;
    api<{ items: Note[] }>("/api/notifications").then(r => live && setItems(r.items)).catch(() => live && setItems([]));
    try { setSeen(JSON.parse(localStorage.getItem(key) || "[]")); } catch { setSeen([]); }
    return () => { live = false; };
  }, [s.me, s.org, key]);
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open]);
  if (!items) return null;
  const sig = (n: Note) => `${n.id}:${n.count}`;
  const unread = items.filter(n => !seen.includes(sig(n))).length;
  const toggle = () => {
    if (!open) { const all = items.map(sig); setSeen(all); localStorage.setItem(key, JSON.stringify(all)); }
    setOpen(!open);
  };
  return (
    <span style={{ position: "relative" }}>
      <button className="bell" aria-label={`Notifications${unread ? `, ${unread} new` : ""}`} aria-expanded={open} onClick={toggle}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0" /></svg>
        {unread > 0 && <span className="dot">{unread}</span>}
      </button>
      {open && <div className="notes" role="dialog" aria-label="Notifications">
        <div className="small muted" style={{ padding: "4px 10px" }}>Worked out from the current data · shown in the app only, nothing is sent</div>
        {!items.length ? <p className="small muted" style={{ padding: 10 }}>Nothing needs your attention.</p> :
          items.map(n => <Link key={n.id} href={n.href} onClick={() => setOpen(false)}>
            <div className="t"><span className={"lvl " + n.level} />{n.title}</div><div className="d">{n.detail}</div></Link>)}
      </div>}
    </span>
  );
}

/** Wraps every signed-in page. `page` is the NAV key that must be allowed for this role. */
export default function Shell({ page, children }: { page: string; children: (q: URLSearchParams) => React.ReactNode }) {
  const s = useSession();
  const router = useRouter();
  const path = usePathname();
  const cur = path.split("/")[1] || "";
  const entry = NAV.find(n => n[0] === page);
  const allowed = !entry || s.can(entry[2]);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!s.ready) return;
    if (!store.token || !s.me) { router.replace("/"); return; }
    if (!allowed) router.replace("/" + s.firstPage() + "/");
  }, [s.ready, s.me, allowed, router, s]);
  useEffect(() => setOpen(false), [path]);

  return (
    <div className="frame">
      <a className="skip" href="#main">Skip to content</a>
      <nav className={"side" + (open ? " open" : "")} aria-label="Main" onClick={e => { if (e.target === e.currentTarget) setOpen(false); }}>
        <div className="logo"><span className="mark">N</span><span><b>Nexus 360</b><small>AI Customer Intelligence</small></span></div>
        {s.me && NAV.filter(n => s.can(n[2])).map(n => (
          <Link key={n[0]} href={`/${n[0]}/`} aria-current={cur === n[0] ? "page" : undefined}
            className={cur === n[0] || (cur === "customer" && n[0] === "customers") ? "on" : ""}><Icon k={n[0]} />{n[1]}</Link>
        ))}
        <div className="foot">Fictional demo data. Dynamics 365 is simulated.</div>
      </nav>
      <div className="work">
        <TopBar onMenu={() => setOpen(true)} />
        <main id="main" tabIndex={-1}>
          {!s.ready || !s.me ? <Loading n={3} />
            : !s.org ? <div className="banner bad">You have no active membership in any organization.</div>
            : !allowed ? <Loading n={1} />
            : <Suspense fallback={<Loading n={3} />}><WithQuery>{children}</WithQuery></Suspense>}
        </main>
      </div>
      <Tooltip />
    </div>
  );
}

function WithQuery({ children }: { children: (q: URLSearchParams) => React.ReactNode }) {
  const q = useSearchParams();
  return <>{children(new URLSearchParams(q.toString()))}</>;
}
