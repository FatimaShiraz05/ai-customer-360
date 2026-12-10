"""AI Customer 360 API (FastAPI). Run: uvicorn app:app --port 8810

Every /api route except dev sign-in needs:  Authorization: Bearer <token>  and  X-Org-Id: <org>.
The server checks the token, the active membership in that org, and the role's permission, and
filters every query by org_id. Allowed and denied actions are written to the append-only audit log.
"""
import copy
import csv
import io
import json
import os
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from c360 import brief, churn, crm_sync, db, security, synthetic
from c360.mock_dataverse import FakeDataverse
from c360.security import AuthError, audit, can

ROOT = Path(__file__).resolve().parent
DB_PATH = os.environ.get("C360_DB", str(ROOT / "data" / "c360.db"))
ENV = os.environ.get("C360_ENV", "demo")
SECRET = os.environ.get("C360_TOKEN_SECRET") or security.new_secret()   # random per start unless configured
AS_OF = synthetic.AS_OF

app = FastAPI(title="AI Customer 360 (demo)", version="1.0")
con = db.connect(DB_PATH)


@app.exception_handler(AuthError)
def _auth_error(request: Request, e: AuthError):
    return JSONResponse({"detail": e.message}, status_code=e.status)


@app.middleware("http")
async def _headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else r.headers.get("Cache-Control", "no-cache")
    r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
    return r


# ------------------------------------------------------------------ context
class Ctx:
    def __init__(self, user, org_id, role):
        self.user, self.org_id, self.role = user, org_id, role
        self.user_id = user["user_id"]

    def require(self, permission, resource=""):
        if not can(self.role, permission):
            audit(con, self.user_id, self.org_id, permission, resource, "denied", {"role": self.role})
            raise HTTPException(403, f"your role ({self.role}) cannot do this")

    def accounts(self):
        return security.allowed_accounts(con, self.org_id, self.user_id, self.role)

    def check_account(self, num, action):
        allowed = self.accounts()
        exists = con.execute("SELECT 1 FROM accounts WHERE org_id=? AND account_number=?", (self.org_id, num)).fetchone()
        if not exists or (allowed is not None and num not in allowed):
            audit(con, self.user_id, self.org_id, action, f"account:{num}", "denied", {"reason": "not found or not assigned"})
            raise HTTPException(404, "customer not found")       # same answer for "other org" and "not yours"


def ctx(authorization: str = Header(""), x_org_id: str = Header("")):
    token = authorization[7:] if authorization.startswith("Bearer ") else ""
    user = security.verify_token(con, SECRET, token)
    if not x_org_id:
        raise AuthError(400, "missing X-Org-Id")
    try:
        role = security.membership(con, user["user_id"], x_org_id)
    except AuthError:
        audit(con, user["user_id"], x_org_id, "org_access", f"org:{x_org_id}", "denied", {"reason": "no membership"})
        raise
    return Ctx(user, x_org_id, role)


def rows(sql, *args):
    return [dict(r) for r in con.execute(sql, args)]


def setting(org_id, key, default=None):
    r = con.execute("SELECT value FROM settings WHERE org_id=? AND key=?", (org_id, key)).fetchone()
    return r[0] if r else default


# ------------------------------------------------------------------ identity
class Login(BaseModel):
    user_id: str


@app.get("/api/dev/users")
def dev_users():
    if ENV == "production":
        raise HTTPException(404)
    out = []
    for u in rows("SELECT user_id, name, status FROM users ORDER BY user_id"):
        u["orgs"] = rows("SELECT org_id, role, status FROM memberships WHERE user_id=?", u["user_id"])
        out.append(u)
    return out


@app.post("/api/dev/login")
def dev_login(body: Login):
    """DEV ONLY sign-in (no password; fictional demo users). Disabled when C360_ENV=production."""
    if ENV == "production":
        raise HTTPException(404)
    u = con.execute("SELECT * FROM users WHERE user_id=?", (body.user_id,)).fetchone()
    if not u or u["status"] != "active":
        audit(con, body.user_id, None, "sign_in", "dev", "denied", {"reason": "unknown or inactive user"})
        raise HTTPException(401, "user not active")
    audit(con, u["user_id"], None, "sign_in", "dev", "allowed")
    return {"token": security.issue_token(SECRET, u["user_id"], u["email"]), "expires_in_minutes": security.TOKEN_MINUTES}


@app.get("/api/me")
def me(authorization: str = Header("")):
    user = security.verify_token(con, SECRET, authorization[7:] if authorization.startswith("Bearer ") else "")
    orgs = rows("""SELECT m.org_id, o.name, m.role FROM memberships m JOIN organizations o USING (org_id)
                   WHERE m.user_id=? AND m.status='active' AND o.status='active'""", user["user_id"])
    for o in orgs:
        o["permissions"] = sorted(p for p, roles in security.PERMISSIONS.items() if o["role"] in roles)
    return {"user_id": user["user_id"], "name": user["name"], "email": user["email"], "orgs": orgs}


@app.post("/api/logout")
def logout(authorization: str = Header("")):
    user = security.verify_token(con, SECRET, authorization[7:] if authorization.startswith("Bearer ") else "")
    security.revoke(con, user["jti"])
    audit(con, user["user_id"], None, "sign_out", "token", "allowed")
    return {"ok": True}


# ------------------------------------------------------------------ KPIs
def kpi_catalog(org_id):
    last_sync = con.execute("SELECT finished FROM sync_runs WHERE org_id=? AND status IN ('success','partial') ORDER BY run_id DESC LIMIT 1",
                            (org_id,)).fetchone()
    synced = last_sync[0] if last_sync else None
    nlp_t = con.execute("SELECT MAX(created_at) FROM case_nlp WHERE org_id=?", (org_id,)).fetchone()[0]
    score_t = con.execute("SELECT MAX(as_of) FROM churn_scores WHERE org_id=?", (org_id,)).fetchone()[0]
    start90 = (AS_OF - timedelta(days=89)).isoformat()
    prev = ((AS_OF - timedelta(days=179)).isoformat(), (AS_OF - timedelta(days=90)).isoformat())
    q = lambda sql, *a: con.execute(sql, (org_id, *a)).fetchone()[0]   # noqa: E731
    sales90 = q("SELECT COALESCE(SUM(amount_sen),0)/100.0 FROM orders WHERE org_id=? AND order_date BETWEEN ? AND ?", start90, AS_OF.isoformat())
    salesprev = q("SELECT COALESCE(SUM(amount_sen),0)/100.0 FROM orders WHERE org_id=? AND order_date BETWEEN ? AND ?", *prev)
    active = q("SELECT COUNT(DISTINCT account_number) FROM orders WHERE org_id=? AND order_date BETWEEN ? AND ?", start90, AS_OF.isoformat())
    high = q("SELECT COUNT(*) FROM churn_scores WHERE org_id=? AND band='high'")
    scored = q("SELECT COUNT(*) FROM churn_scores WHERE org_id=? AND probability IS NOT NULL")
    neg = q("""SELECT COUNT(*) FROM cases c JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
               WHERE c.org_id=? AND n.sentiment='negative' AND c.opened BETWEEN ? AND ?""", start90, AS_OF.isoformat())
    cases90 = q("SELECT COUNT(*) FROM cases WHERE org_id=? AND opened BETWEEN ? AND ?", start90, AS_OF.isoformat())
    open7 = q("SELECT COUNT(*) FROM cases WHERE org_id=? AND status='open' AND opened < ?", (AS_OF - timedelta(days=7)).isoformat())
    return [
        {"id": "sales_90d", "label": "Sales, last 90 days", "value": round(sales90), "unit": "RM",
         "compare": {"label": "previous 90 days", "value": round(salesprev)},
         "definition": "Sum of order amounts with order date in the window", "source": "ERP orders (CSV import) -> kpi view",
         "window": f"{start90} to {AS_OF}", "updated": AS_OF.isoformat()},
        {"id": "active_accounts", "label": "Buying customers, 90 days", "value": active, "unit": "accounts",
         "definition": "Distinct customers with at least one order in the window", "source": "ERP orders",
         "window": f"{start90} to {AS_OF}", "updated": AS_OF.isoformat()},
        {"id": "high_risk", "label": "High churn-risk customers", "value": high, "unit": f"of {scored} scored",
         "definition": f"Churn estimate at or above the alert threshold ({setting(org_id, 'churn_threshold')}); an estimate, not a fact",
         "source": f"model {setting(org_id, 'churn_model')}", "window": "next 90 days", "updated": score_t},
        {"id": "negative_cases", "label": "Negative messages, 90 days", "value": neg, "unit": f"of {cases90} cases",
         "definition": "Support cases classified negative by the sentiment model", "source": "Dynamics cases + NLP model",
         "window": f"{start90} to {AS_OF}", "updated": nlp_t},
        {"id": "open_cases_7d", "label": "Cases open > 7 days", "value": open7, "unit": "cases",
         "definition": "Cases not resolved and opened more than 7 days ago", "source": "Dynamics cases (synced)",
         "window": f"as of {AS_OF}", "updated": synced},
    ]


@app.get("/api/overview")
def overview(c: Ctx = Depends(ctx)):
    c.require("view_overview")
    months = rows("SELECT month, orders, sales_rm, buying_accounts FROM kpi_monthly_sales WHERE org_id=? AND month >= ? ORDER BY month",
                  c.org_id, (AS_OF - timedelta(days=365)).strftime("%Y-%m"))
    for m in months:
        m["partial"] = m["month"] == AS_OF.strftime("%Y-%m")
    sync = rows("SELECT run_id, started, finished, status, counts, errors FROM sync_runs WHERE org_id=? ORDER BY run_id DESC LIMIT 1", c.org_id)
    return {
        "org": dict(con.execute("SELECT org_id, name, about FROM organizations WHERE org_id=?", (c.org_id,)).fetchone()),
        "as_of": AS_OF.isoformat(), "kpis": kpi_catalog(c.org_id), "monthly_sales": months,
        "case_sentiment": rows("SELECT month, cases, negative, neutral, positive, csat_avg FROM kpi_case_monthly WHERE org_id=? AND month >= ? ORDER BY month",
                               c.org_id, (AS_OF - timedelta(days=365)).strftime("%Y-%m")),
        "segments": rows("SELECT segment, accounts, high_risk, medium_risk, inactive, avg_churn_estimate FROM kpi_segment_health WHERE org_id=? ORDER BY segment", c.org_id),
        "sync": sync[0] if sync else None,
        "can_open_customers": can(c.role, "view_customers"),
    }


@app.get("/api/export/segments.csv")
def export_segments(c: Ctx = Depends(ctx)):
    """Aggregate-only export (no customer rows). Audited."""
    c.require("export_aggregate", "kpi_segment_health")
    data = rows("SELECT segment, accounts, high_risk, medium_risk, inactive, avg_churn_estimate FROM kpi_segment_health WHERE org_id=? ORDER BY segment", c.org_id)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["segment", "accounts", "high_risk", "medium_risk", "inactive", "avg_churn_estimate"])
    w.writeheader()
    w.writerows(data)
    audit(con, c.user_id, c.org_id, "export_aggregate", "kpi_segment_health", "allowed", {"rows": len(data)})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="segment_health_{c.org_id}_{AS_OF}.csv"'})


# ------------------------------------------------------------------ customers
@app.get("/api/customers")
def customers(c: Ctx = Depends(ctx), q: str = "", band: str = "", segment: str = "", owner: str = "",
              page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100), sort: str = "risk"):
    c.require("view_customers")
    allowed = c.accounts()
    where, args = ["a.org_id=?"], [c.org_id]
    if allowed is not None:
        if not allowed:
            return {"total": 0, "page": page, "size": size, "items": [], "scope": "assigned"}
        where.append(f"a.account_number IN ({','.join('?' * len(allowed))})")
        args += sorted(allowed)
    if q:
        where.append("(a.name LIKE ? OR a.account_number LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    if band:
        where.append("s.band=?")
        args.append(band)
    if segment:
        where.append("a.segment=?")
        args.append(segment)
    if owner:
        where.append("a.owner_name=?")
        args.append(owner)
    order = {"risk": "COALESCE(s.probability,-1) DESC", "name": "a.name", "activity": "last_activity DESC"}.get(sort, "COALESCE(s.probability,-1) DESC")
    base = f"""FROM accounts a LEFT JOIN churn_scores s ON s.org_id=a.org_id AND s.account_number=a.account_number
               WHERE {' AND '.join(where)}"""
    total = con.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
    items = rows(f"""SELECT a.account_number, a.name, a.segment, a.region, a.owner_name, a.crm_status, s.probability, s.band,
                    MAX(COALESCE((SELECT MAX(order_date) FROM orders o WHERE o.org_id=a.org_id AND o.account_number=a.account_number),''),
                        COALESCE((SELECT MAX(day) FROM activities x WHERE x.org_id=a.org_id AND x.account_crm_id=a.crm_id),''),
                        COALESCE((SELECT MAX(opened) FROM cases k WHERE k.org_id=a.org_id AND k.account_crm_id=a.crm_id),'')) AS last_activity
                    {base} ORDER BY {order} LIMIT ? OFFSET ?""", *args, size, (page - 1) * size)
    return {"total": total, "page": page, "size": size, "items": items, "scope": "all" if allowed is None else "assigned",
            "segments": [r[0] for r in con.execute("SELECT DISTINCT segment FROM accounts WHERE org_id=? ORDER BY 1", (c.org_id,))],
            "owners": [r[0] for r in con.execute("SELECT DISTINCT owner_name FROM accounts WHERE org_id=? ORDER BY 1", (c.org_id,))]}


@app.get("/api/customers/{num}")
def customer(num: str, c: Ctx = Depends(ctx)):
    c.require("view_customers", f"account:{num}")
    c.check_account(num, "view_customer")
    a = dict(con.execute("SELECT * FROM accounts WHERE org_id=? AND account_number=?", (c.org_id, num)).fetchone())
    env = con.execute("SELECT crm_env_url FROM organizations WHERE org_id=?", (c.org_id,)).fetchone()[0]
    a["crm_link"] = f"{env}/main.aspx?pagetype=entityrecord&etn=account&id={a['crm_id']}"
    orders = rows("SELECT order_id, order_date, amount_sen FROM orders WHERE org_id=? AND account_number=? ORDER BY order_date DESC", c.org_id, num)
    monthly = {}
    for o in orders:
        if o["order_date"] >= (AS_OF - timedelta(days=365)).isoformat():
            monthly[o["order_date"][:7]] = monthly.get(o["order_date"][:7], 0) + o["amount_sen"]
    cases = rows("""SELECT c.crm_id, c.case_number, c.title, c.description, c.priority, c.status, c.opened, c.resolved, c.csat,
                    n.sentiment, n.sentiment_conf, n.intent, n.intent_conf, n.model_version
                    FROM cases c LEFT JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
                    WHERE c.org_id=? AND c.account_crm_id=? ORDER BY c.opened DESC""", c.org_id, a["crm_id"])
    for k in cases:
        k["crm_link"] = f"{env}/main.aspx?pagetype=entityrecord&etn=incident&id={k['crm_id']}"
    h = con.execute("SELECT * FROM churn_scores WHERE org_id=? AND account_number=?", (c.org_id, num)).fetchone()
    health = None
    if h:
        sig = json.loads(h["signals"])
        health = {"probability": h["probability"], "band": h["band"], "rule_score": h["rule_score"], "signals": sig["signals"],
                  "features": sig["features"], "model_version": h["model_version"], "as_of": h["as_of"],
                  "threshold": float(setting(c.org_id, "churn_threshold", 0.5)),
                  "note": "Estimate of the chance of no order in the next 90 days. Not a certainty."}
    last = rows("SELECT * FROM briefs WHERE org_id=? AND account_number=? ORDER BY created_at DESC LIMIT 1", c.org_id, num)
    audit(con, c.user_id, c.org_id, "view_customer", f"account:{num}", "allowed")
    return {
        "account": a, "as_of": AS_OF.isoformat(),
        "contacts": rows("SELECT full_name, job_title, email FROM contacts WHERE org_id=? AND account_crm_id=?", c.org_id, a["crm_id"]),
        "orders": {"count": len(orders), "total_rm": round(sum(o["amount_sen"] for o in orders) / 100),
                   "last": orders[0]["order_date"] if orders else None, "recent": orders[:10],
                   "monthly_12m": [{"month": k, "sales_rm": round(v / 100)} for k, v in sorted(monthly.items())]},
        "opportunities": rows("SELECT crm_id, name, stage, value_rm, close_date, state FROM opportunities WHERE org_id=? AND account_crm_id=? ORDER BY close_date DESC",
                              c.org_id, a["crm_id"]),
        "cases": cases,
        "activities": rows("SELECT type, subject, day FROM activities WHERE org_id=? AND account_crm_id=? ORDER BY day DESC LIMIT 15", c.org_id, a["crm_id"]),
        "health": health,
        "recommendations": rows("SELECT * FROM recommendations WHERE org_id=? AND account_number=? ORDER BY rec_id", c.org_id, num),
        "tasks": rows("SELECT * FROM tasks WHERE org_id=? AND account_number=? ORDER BY created_at DESC", c.org_id, num),
        "last_brief": ({**last[0], "bullets": json.loads(last[0]["bullets"]), "rejected": json.loads(last[0]["rejected"])} if last else None),
        "permissions": {"brief": can(c.role, "generate_brief"), "decide": can(c.role, "decide_recommendation"), "flag": can(c.role, "flag_insight")},
    }


@app.post("/api/customers/{num}/brief")
def make_brief(num: str, c: Ctx = Depends(ctx)):
    c.require("generate_brief", f"account:{num}")
    c.check_account(num, "generate_brief")
    b = brief.generate(con, c.org_id, num, AS_OF, c.user_id)
    audit(con, c.user_id, c.org_id, "generate_brief", f"account:{num}", "allowed",
          {"brief_id": b["brief_id"], "status": b["status"], "kept": len(b["bullets"]), "rejected": len(b["rejected"])})
    return b


@app.get("/api/customers/{num}/timeline")
def timeline(num: str, c: Ctx = Depends(ctx)):
    c.require("view_customers", f"account:{num}")
    c.check_account(num, "view_timeline")
    crm = con.execute("SELECT crm_id FROM accounts WHERE org_id=? AND account_number=?", (c.org_id, num)).fetchone()[0]
    ev = [{"day": r["order_date"], "kind": "order", "text": f"Order {r['order_id']}: RM {r['amount_sen'] / 100:,.2f}", "ref": f"order:{r['order_id']}"}
          for r in con.execute("SELECT * FROM orders WHERE org_id=? AND account_number=?", (c.org_id, num))]
    ev += [{"day": r["opened"], "kind": "case", "text": f"Case {r['case_number']} opened: {r['title']}", "ref": f"case:{r['case_number']}"}
           for r in con.execute("SELECT * FROM cases WHERE org_id=? AND account_crm_id=?", (c.org_id, crm))]
    ev += [{"day": r["day"], "kind": r["type"], "text": r["subject"], "ref": None}
           for r in con.execute("SELECT * FROM activities WHERE org_id=? AND account_crm_id=?", (c.org_id, crm))]
    return sorted(ev, key=lambda e: e["day"] or "", reverse=True)[:80]


class Flag(BaseModel):
    kind: str = Field(pattern="^(sentiment|intent|churn|brief)$")
    ref: str = Field(max_length=80)
    reason: str = Field("", max_length=300)


@app.post("/api/insights/flag")
def flag(body: Flag, c: Ctx = Depends(ctx)):
    c.require("flag_insight", body.ref)
    with con:
        con.execute("INSERT INTO insight_flags (org_id, kind, ref, reason, user_id, created_at) VALUES (?,?,?,?,?,?)",
                    (c.org_id, body.kind, body.ref, body.reason, c.user_id, security.iso()))
    audit(con, c.user_id, c.org_id, "flag_insight", body.ref, "allowed", {"kind": body.kind})
    return {"ok": True}


# ------------------------------------------------------------------ recommendations & tasks
@app.get("/api/recommendations")
def recommendations(c: Ctx = Depends(ctx), status: str = "open"):
    c.require("decide_recommendation")
    allowed = c.accounts()
    items = rows("""SELECT r.*, a.name, s.probability, s.band FROM recommendations r
                    JOIN accounts a ON a.org_id=r.org_id AND a.account_number=r.account_number
                    LEFT JOIN churn_scores s ON s.org_id=r.org_id AND s.account_number=r.account_number
                    WHERE r.org_id=? AND r.status=? ORDER BY s.probability DESC, r.rec_id""", c.org_id, status)
    return [dict(i, evidence=json.loads(i["evidence"])) for i in items if allowed is None or i["account_number"] in allowed]


class Decision(BaseModel):
    action: str = Field(pattern="^(accept|dismiss|route)$")
    assignee: str | None = None
    note: str = Field("", max_length=300)


@app.post("/api/recommendations/{rec_id}")
def decide(rec_id: str, body: Decision, c: Ctx = Depends(ctx)):
    c.require("decide_recommendation", f"rec:{rec_id}")
    r = con.execute("SELECT * FROM recommendations WHERE org_id=? AND rec_id=?", (c.org_id, rec_id)).fetchone()
    if not r:
        raise HTTPException(404, "recommendation not found")
    c.check_account(r["account_number"], "decide_recommendation")
    if r["status"] != "open":
        raise HTTPException(409, f"already {r['status']}")
    assignee = c.user_id
    if body.action == "route":
        if not body.assignee or not con.execute("SELECT 1 FROM memberships WHERE user_id=? AND org_id=? AND status='active'",
                                                (body.assignee, c.org_id)).fetchone():
            raise HTTPException(400, "assignee must be an active member of this organization")
        assignee = body.assignee
    status = {"accept": "accepted", "dismiss": "dismissed", "route": "routed"}[body.action]
    with con:
        con.execute("UPDATE recommendations SET status=?, decided_by=?, decided_at=? WHERE rec_id=?", (status, c.user_id, security.iso(), rec_id))
    task = None
    if body.action != "dismiss":
        task = make_task(c, r["account_number"], r["text"], assignee, f"recommendation:{rec_id}")
    audit(con, c.user_id, c.org_id, f"recommendation_{body.action}", f"rec:{rec_id}", "allowed", {"assignee": assignee if task else None})
    return {"status": status, "task": task}


class NewTask(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    due_days: int = Field(3, ge=0, le=90)


def make_task(c, num, title, assignee, source, due_days=3):
    t = {"task_id": uuid.uuid4().hex[:10], "org_id": c.org_id, "account_number": num, "title": title, "assignee": assignee,
         "due": (AS_OF + timedelta(days=due_days)).isoformat(), "status": "open", "source": source, "created_by": c.user_id,
         "created_at": security.iso()}
    with con:
        con.execute("INSERT INTO tasks VALUES (:task_id,:org_id,:account_number,:title,:assignee,:due,:status,:source,:created_by,:created_at)", t)
    return t


@app.post("/api/customers/{num}/tasks")
def create_task(num: str, body: NewTask, c: Ctx = Depends(ctx)):
    """Follow-up task stored in this app only (writes back to Dynamics are disabled in this phase)."""
    c.require("decide_recommendation", f"account:{num}")
    c.check_account(num, "create_task")
    t = make_task(c, num, body.title, c.user_id, "manual", body.due_days)
    audit(con, c.user_id, c.org_id, "create_task", f"account:{num}", "allowed", {"task_id": t["task_id"]})
    return t


# ------------------------------------------------------------------ AI quality
@app.get("/api/ai-quality")
def ai_quality(c: Ctx = Depends(ctx)):
    c.require("view_ai_quality")
    rep = ROOT / "reports"
    nlp_rep = json.loads((rep / "nlp_eval.json").read_text()) if (rep / "nlp_eval.json").exists() else None
    churn_rep = json.loads((rep / f"churn_eval_{c.org_id}.json").read_text()) if (rep / f"churn_eval_{c.org_id}.json").exists() else None
    if nlp_rep:
        for k in ("baseline", "llm"):
            if k in nlp_rep:
                nlp_rep[k].pop("errors", None)
    briefs = rows("SELECT status, COUNT(*) n, AVG(seconds) avg_s FROM briefs WHERE org_id=? GROUP BY status", c.org_id)
    rejected = sum(len(json.loads(r[0])) for r in con.execute("SELECT rejected FROM briefs WHERE org_id=?", (c.org_id,)))
    return {"nlp": nlp_rep, "churn": churn_rep, "briefs": briefs, "brief_bullets_rejected": rejected,
            "flags": rows("SELECT kind, ref, reason, user_id, created_at FROM insight_flags WHERE org_id=? ORDER BY flag_id DESC LIMIT 50", c.org_id),
            "low_confidence_cases": con.execute("SELECT COUNT(*) FROM case_nlp WHERE org_id=? AND intent_conf < 0.5", (c.org_id,)).fetchone()[0],
            "cases_classified": con.execute("SELECT COUNT(*) FROM case_nlp WHERE org_id=?", (c.org_id,)).fetchone()[0]}


# ------------------------------------------------------------------ integrations (admin)
@app.get("/api/integrations")
def integrations(c: Ctx = Depends(ctx)):
    c.require("view_integrations")
    runs = rows("SELECT * FROM sync_runs WHERE org_id=? ORDER BY run_id DESC LIMIT 20", c.org_id)
    for r in runs:
        r["counts"], r["errors"] = json.loads(r["counts"] or "{}"), json.loads(r["errors"] or "{}")
    return {"crm": {"type": "Dynamics 365 / Dataverse (SIMULATED in this demo)", "mode": "read-only, writes disabled",
                    "env_url": con.execute("SELECT crm_env_url FROM organizations WHERE org_id=?", (c.org_id,)).fetchone()[0],
                    "tables": {t: cols for t, cols in crm_sync.TABLES.items()}},
            "erp": {"type": "CSV order import (synthetic)", "rows": con.execute("SELECT COUNT(*) FROM orders WHERE org_id=?", (c.org_id,)).fetchone()[0]},
            "checkpoints": rows("SELECT table_name, last_modified FROM sync_checkpoints WHERE org_id=?", c.org_id),
            "runs": runs, "can_run": can(c.role, "run_sync")}


class SyncReq(BaseModel):
    simulate: str = Field("none", pattern="^(none|throttle|table_down|bad_secret)$")


_CRM_CACHE = {}


@app.post("/api/integrations/sync")
def sync_now(body: SyncReq, c: Ctx = Depends(ctx)):
    """Runs an incremental sync against this org's FAKE Dataverse. 'simulate' injects a failure for the demo."""
    c.require("run_sync", "dataverse")
    if c.org_id not in _CRM_CACHE:
        _CRM_CACHE[c.org_id] = synthetic.generate_org(c.org_id)["crm"]
    with FakeDataverse(copy.deepcopy(_CRM_CACHE[c.org_id]), page_size=100) as fake:
        if body.simulate == "throttle":
            fake.fault_plan = [("incidents", 429), ("incidents", 429), ("contacts", 503)]
        if body.simulate == "table_down":
            fake.broken_tables = {"activitypointers"}
        reader = crm_sync.DataverseReader(fake.url, fake.token_url, "c360-demo-app",
                                          "not-the-secret" if body.simulate == "bad_secret" else fake.secret, page_size=100)
        run = crm_sync.run_sync(con, c.org_id, reader, triggered_by=c.user_id)
    audit(con, c.user_id, c.org_id, "run_sync", "dataverse", run["status"], {"simulate": body.simulate, "retries": run["retries"]})
    run["counts"], run["errors"] = json.loads(run["counts"] or "{}"), json.loads(run["errors"] or "{}")
    return run


# ------------------------------------------------------------------ audit & settings (admin)
@app.get("/api/audit")
def audit_log(c: Ctx = Depends(ctx), page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200), action: str = "", outcome: str = ""):
    c.require("view_audit")
    where, args = ["org_id=?"], [c.org_id]
    if action:
        where.append("action=?")
        args.append(action)
    if outcome:
        where.append("outcome=?")
        args.append(outcome)
    total = con.execute(f"SELECT COUNT(*) FROM audit_events WHERE {' AND '.join(where)}", args).fetchone()[0]
    items = rows(f"SELECT * FROM audit_events WHERE {' AND '.join(where)} ORDER BY event_id DESC LIMIT ? OFFSET ?", *args, size, (page - 1) * size)
    audit(con, c.user_id, c.org_id, "view_audit", "audit_events", "allowed")
    return {"total": total, "items": items}


@app.get("/api/settings")
def get_settings(c: Ctx = Depends(ctx)):
    c.require("view_settings")
    return {"settings": {r[0]: r[1] for r in con.execute("SELECT key, value FROM settings WHERE org_id=?", (c.org_id,))},
            "members": rows("SELECT m.user_id, u.name, m.role, m.status FROM memberships m JOIN users u USING (user_id) WHERE m.org_id=?", c.org_id),
            "roles": {r: sorted(p for p, rs in security.PERMISSIONS.items() if r in rs) for r in security.ROLES},
            "can_change": can(c.role, "change_settings")}


class SettingChange(BaseModel):
    churn_threshold: float = Field(ge=0.05, le=0.95)


@app.put("/api/settings")
def put_settings(body: SettingChange, c: Ctx = Depends(ctx)):
    c.require("change_settings", "settings")
    old = setting(c.org_id, "churn_threshold")
    with con:
        con.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", (c.org_id, "churn_threshold", str(body.churn_threshold)))
        t = body.churn_threshold
        con.execute("""UPDATE churn_scores SET band = CASE WHEN probability >= ? THEN 'high' WHEN probability >= ? THEN 'medium' ELSE 'low' END
                       WHERE org_id=? AND probability IS NOT NULL""", (t, t / 2, c.org_id))
    audit(con, c.user_id, c.org_id, "change_settings", "churn_threshold", "allowed", {"old": old, "new": body.churn_threshold})
    return {"churn_threshold": body.churn_threshold}


@app.get("/api/health")
def health():
    return {"ok": True, "env": ENV, "as_of": AS_OF.isoformat(), "churn_model": churn.MODEL_VERSION}


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")
