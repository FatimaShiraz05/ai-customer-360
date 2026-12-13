"use client";
// Sign-in. Firebase mode: email + password or Google; the Firebase ID token is verified by the API.
// Dev mode (local demo only): pick a fictional user, no password. The API turns dev mode off in production.
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Header } from "@/components/Shell";
import { ErrorBox, Loading } from "@/components/ui";
import { api, post, store } from "@/lib/api";
import { friendlyFirebaseError, resetPassword, signInWithGoogle, signInWithPassword, type FirebaseWebConfig } from "@/lib/firebase";
import { useSession } from "@/lib/session";

const REPO = "https://github.com/FatimaShiraz05/ai-customer-360";
const VIDEO = REPO + "/releases/download/v1.1-demo/ai-customer-360-demo.mp4";
const FEATURES = [
  { i: "◎", t: "One customer, one screen", d: "Orders, support cases and CRM data together, with the source of every number." },
  { i: "▲", t: "Churn risk with reasons", d: "An evaluated model flags who may stop ordering and says why." },
  { i: "☺", t: "Feeling in support messages", d: "Sentiment and topic of each message, with the measured accuracy shown." },
  { i: "?", t: "Ask in plain English", d: "AI only reads the question; code runs the query, so the numbers come from the data." },
];
const STEPS = [
  { t: "Sync", d: "Accounts, contacts and cases come in from the CRM (Dynamics 365, simulated here) and every sync is checked and logged." },
  { t: "Score", d: "Code counts sales and orders; tested models estimate churn risk and read the tone and topic of support messages." },
  { t: "Act", d: "Each customer page shows the reasons and a suggested next step; managers see trends, exports are logged." },
];
const TRUST = ["HTTPS only, strict security headers", "Firebase sign-in, roles from the app", "Roles decide who sees which customers",
  "Every export logged", "125 automated tests", "Runs on AWS Lambda (Singapore)"];

type AuthConfig = { mode: "dev" | "firebase"; firebase: FirebaseWebConfig | null; public_demo?: boolean };

export default function SignIn() {
  const s = useSession();
  const router = useRouter();
  const [cfg, setCfg] = useState<AuthConfig | null>(null);
  const [users, setUsers] = useState<any[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadErr, setLoadErr] = useState<any>(null);

  useEffect(() => { setNote(store.note); }, []);
  useEffect(() => {
    if (s.ready && s.me) router.replace("/" + s.firstPage() + "/");
  }, [s.ready, s.me, router, s]);
  useEffect(() => {
    api<AuthConfig>("/api/auth/config").then(async c => {
      setCfg(c);
      if (c.mode === "dev") setUsers(await api("/api/dev/users"));
    }).catch(setLoadErr);
  }, []);

  const finish = async (token: string) => router.replace(await s.signedIn(token));
  const run = async (f: () => Promise<void>) => {
    setBusy(true); setErr(null);
    try { await f(); } catch (e: any) { setErr(e?.code ? friendlyFirebaseError(e) : "Sign-in refused: " + (e?.message || e)); }
    setBusy(false);
  };
  const exchange = async (idToken: string) => finish((await post<{ token: string }>("/api/auth/firebase", { id_token: idToken })).token);

  return (
    <>
      <Header />
      <main id="main" className="landing">
        <section className="pitch" aria-labelledby="pitch-h">
          <span className="eyebrow">Customer 360 for B2B sales and support teams</span>
          <h1 id="pitch-h">See every business customer on one screen, and who is about to stop ordering.</h1>
          <p className="lead">Nexus 360 joins CRM records, orders and support messages for each customer: sales, churn risk with its
            reasons, how customers feel in their messages, and a suggested next step.</p>
          <ul className="feats">
            {FEATURES.map(f => <li key={f.t}><span className="fi" aria-hidden="true">{f.i}</span><span><b>{f.t}</b><br /><span className="muted small">{f.d}</span></span></li>)}
          </ul>
          <div className="row" style={{ marginTop: 18 }}>
            <a className="btnlink" href="#signin-h">{cfg?.public_demo ? "Try the live demo" : "Sign in"}</a>
            <a className="btnlink ghostlink" href={VIDEO}>Watch the 3.5-min video</a>
            <a className="btnlink ghostlink" href={REPO}>Code and test results on GitHub</a>
          </div>
          <ul className="trust" aria-label="How it is built">
            {TRUST.map(t => <li key={t}>{t}</li>)}
          </ul>
        </section>

        <section className="signbox" aria-labelledby="signin-h">
        <h2 id="signin-h" className="sh">{cfg?.public_demo ? "Try the live demo" : "Sign in"}</h2>
        {note && <div className="banner warn">{note}</div>}
        {err && <div className="banner bad" role="alert">{err}</div>}
        <ErrorBox error={loadErr} />
        {!cfg && !loadErr && <Loading n={1} />}

        {cfg?.mode === "firebase" && cfg.firebase && (
          <div className="card signin">
            <p className="small muted">Sign in with the account your organization invited. Access and roles are decided by this
              app&apos;s own membership records, not by the sign-in provider.</p>
            <form onSubmit={e => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              run(async () => exchange(await signInWithPassword(cfg.firebase!, String(f.get("email")), String(f.get("password")))));
            }}>
              <label>Email <input type="email" name="email" required autoComplete="username" /></label>
              <label>Password <input type="password" name="password" required autoComplete="current-password" /></label>
              <button disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
            </form>
            <button className="ghost small" style={{ marginTop: 8 }} disabled={busy} onClick={() => {
              const email = (document.querySelector("input[name=email]") as HTMLInputElement)?.value;
              if (!email) { setErr("Type your email first, then click \"Forgot password\"."); return; }
              run(async () => { await resetPassword(cfg.firebase!, email); setNote("If that account exists, a reset email is on its way."); });
            }}>Forgot password</button>
            <div className="or">or</div>
            <button className="google" disabled={busy} onClick={() => run(async () => exchange(await signInWithGoogle(cfg.firebase!)))}>
              Continue with Google
            </button>
          </div>
        )}

        {cfg?.mode === "dev" && (
          <>
            {cfg.public_demo
              ? <p className="muted"><b>Public demo.</b> Pick a fictional demo user to look around; there are no passwords here.
                  Every company, customer and message is made up, and the data resets every 30 minutes. The private version
                  uses Firebase Authentication. Roles always come from the app&apos;s own membership records.</p>
              : <p className="muted">Development sign-in: pick a fictional demo user. There are no passwords in this mode; it exists only
                  on a local machine. The deployed version uses Firebase Authentication, and the server verifies the ID token.
                  Roles always come from the app&apos;s own membership records.</p>}
            <div className="users">
              {users.map(u => (
                <button key={u.user_id} disabled={busy} onClick={() => run(async () =>
                  finish((await post<{ token: string }>("/api/dev/login", { user_id: u.user_id })).token))}>
                  <strong>{u.name}</strong><br />
                  <span className="small muted">{u.orgs.map((o: any) => `${o.org_id}: ${o.role}${o.status !== "active" ? " (inactive)" : ""}`).join(", ")}</span>
                </button>
              ))}
            </div>
            <p className="small muted">Ivan is deactivated: signing in as Ivan is refused (try it).</p>
          </>
        )}
        </section>

        <section className="how" aria-labelledby="how-h">
          <h2 id="how-h">How it works</h2>
          <ol>
            {STEPS.map((x, i) => <li key={x.t}><span className="n">{i + 1}</span><b>{x.t}</b><p className="small muted">{x.d}</p></li>)}
          </ol>
        </section>
      </main>
      <footer className="lfoot small muted">Demo project with fictional data. Built by Fatima Shiraz, Kuala Lumpur. Not a commercial product.</footer>
    </>
  );
}
