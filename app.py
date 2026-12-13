"""AI Customer 360 API (FastAPI). Run: uvicorn app:app --port 8810

Every /api route except dev sign-in needs:  Authorization: Bearer <token>  and  X-Org-Id: <org>.
The server checks the token, the active membership in that org, and the role's permission, and
filters every query by org_id. Allowed and denied actions are written to the append-only audit log.
"""
import base64
import copy
import csv
import hashlib
import io
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from c360 import ask, brief, crm_sync, db, firebase_auth, security, synthetic, themes
from c360.mock_dataverse import FakeDataverse
from c360.versions import CHURN_MODEL_VERSION
from c360.warehouse import SnowflakeWarehouse, SqliteWarehouse, WarehouseError
from c360.security import AuthError, audit, can

ROOT = Path(__file__).resolve().parent
# C360_DATABASE_URL (postgresql://..., e.g. Supabase) wins over the SQLite file in C360_DB.
DB_PATH = os.environ.get("C360_DATABASE_URL") or os.environ.get("C360_DB", str(ROOT / "data" / "c360.db"))
ENV = os.environ.get("C360_ENV", "demo")
SECRET = os.environ.get("C360_TOKEN_SECRET") or security.new_secret()   # random per start unless configured
AUTH_MODE = os.environ.get("C360_AUTH", "dev")            # "dev" (demo users, no password) or "firebase"
FIREBASE = {"apiKey": os.environ.get("FIREBASE_API_KEY", ""), "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", ""),
            "projectId": os.environ.get("FIREBASE_PROJECT_ID", "")}     # web config: public by design, not a secret
_fb_file = ROOT / "config" / "firebase.web.json"               # optional local file instead of env vars
if _fb_file.exists() and not FIREBASE["projectId"]:
    FIREBASE.update({k: v for k, v in json.loads(_fb_file.read_text()).items() if k in FIREBASE})
FIREBASE_KEYS = firebase_auth.KeyCache()
if ENV in ("staging", "production") and AUTH_MODE != "firebase":
    raise RuntimeError(f"{ENV} needs C360_AUTH=firebase")
# public-demo: a hosted copy anyone may open with the fictional demo users (no password). Fictional data only, no invites,
# and the hosting resets the database every 30 minutes (lambda_handler.py).
if ENV == "public-demo" and AUTH_MODE != "dev":
    raise RuntimeError("public-demo uses the demo users: C360_AUTH=dev")
if ENV in ("staging", "production", "public-demo") and len(os.environ.get("C360_TOKEN_SECRET", "")) < 32:
    raise RuntimeError(f"{ENV} needs a configured C360_TOKEN_SECRET (Secrets Manager), not a random one per instance")
AS_OF = synthetic.AS_OF

app = FastAPI(title="AI Customer 360 (demo)", version="1.0")
con = db.PerThreadConnection(DB_PATH)


def make_warehouse():
    """C360_WAREHOUSE=sqlite (default, local views) or snowflake (config/snowflake.json or SNOWFLAKE_* env vars)."""
    if os.environ.get("C360_WAREHOUSE", "sqlite") != "snowflake":
        return SqliteWarehouse(con)
    f = ROOT / "config" / "snowflake.json"
    cfg = json.loads(f.read_text()) if f.exists() else {}
    for k in ("account", "user", "private_key_file", "role", "warehouse", "database"):
        if os.environ.get(f"SNOWFLAKE_{k.upper()}"):
            cfg[k] = os.environ[f"SNOWFLAKE_{k.upper()}"]
    cfg.setdefault("user", "C360_APP_SVC")
    cfg.setdefault("private_key_file", str(ROOT / "config" / "snowflake_reader.p8"))
    if not cfg.get("account"):
        raise RuntimeError("C360_WAREHOUSE=snowflake needs an account (config/snowflake.json or SNOWFLAKE_ACCOUNT)")
    return SnowflakeWarehouse(cfg)


WAREHOUSE = make_warehouse()


@app.exception_handler(WarehouseError)
def _warehouse_error(request: Request, e: WarehouseError):
    return JSONResponse({"detail": f"analytics warehouse unavailable: {e}"}, status_code=503)


@app.exception_handler(AuthError)
def _auth_error(request: Request, e: AuthError):
    return JSONResponse({"detail": e.message}, status_code=e.status)


# Sent on every response (pages and API). HSTS: browsers only ever use HTTPS for this host for 2 years (ignored on
# plain-http localhost). COOP keeps other windows away from ours but still lets the Firebase Google sign-in popup
# report back. Permissions-Policy switches off browser features this app never uses.
SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), "
                          "magnetometer=(), gyroscope=(), accelerometer=(), browsing-topics=()",
    "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
}


@app.middleware("http")
async def _headers(request: Request, call_next):
    r = await call_next(request)
    api = request.url.path.startswith("/api")
    r.headers["Cache-Control"] = "no-store" if api else r.headers.get("Cache-Control", "no-cache")
    if "Content-Security-Policy" not in r.headers:
        # API answers are data, never pages: nothing may load from them or frame them.
        r.headers["Content-Security-Policy"] = ("default-src 'none'; frame-ancestors 'none'" if api else
                                                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                                "object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
    r.headers.update(SECURITY_HEADERS)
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


@app.get("/api/auth/config")
def auth_config():
    """What the sign-in page should show. The Firebase web config is public (it identifies the project only)."""
    return {"mode": AUTH_MODE, "firebase": FIREBASE if AUTH_MODE == "firebase" else None, "public_demo": ENV == "public-demo"}


class FirebaseLogin(BaseModel):
    id_token: str = Field(min_length=20, max_length=4096)


@app.post("/api/auth/firebase")
def firebase_login(body: FirebaseLogin):
    """Exchange a verified Firebase ID token for a short app session token.

    Firebase proves who the person is; access comes only from our users/memberships tables. The first
    sign-in binds the Firebase uid to the invited email, so a later account with the same email
    (for example after deletion and re-creation) cannot take over the membership."""
    if AUTH_MODE != "firebase":
        raise HTTPException(404)
    try:
        claims = firebase_auth.verify_id_token(body.id_token, FIREBASE["projectId"], FIREBASE_KEYS)
    except firebase_auth.FirebaseTokenError as e:
        audit(con, None, None, "sign_in", "firebase", "denied", {"reason": str(e)})
        raise HTTPException(401, "sign-in failed: " + str(e))
    email, uid = claims["email"].strip().lower(), claims["sub"]
    u = con.execute("SELECT * FROM users WHERE lower(email)=?", (email,)).fetchone()
    if not u or u["status"] != "active":
        audit(con, None, None, "sign_in", "firebase", "denied", {"reason": "email not invited or inactive"})
        raise HTTPException(403, "this account has no access. Ask your organization admin for an invitation.")
    if u["firebase_uid"] and u["firebase_uid"] != uid:
        audit(con, u["user_id"], None, "sign_in", "firebase", "denied", {"reason": "different Firebase account for this email"})
        raise HTTPException(403, "this email is linked to a different sign-in account")
    if not u["firebase_uid"]:
        with con:
            con.execute("UPDATE users SET firebase_uid=? WHERE user_id=?", (uid, u["user_id"]))
    audit(con, u["user_id"], None, "sign_in", "firebase", "allowed", {"provider": claims.get("firebase", {}).get("sign_in_provider")})
    return {"token": security.issue_token(SECRET, u["user_id"], u["email"]), "expires_in_minutes": security.TOKEN_MINUTES}


@app.get("/api/dev/users")
def dev_users():
    if ENV == "production" or AUTH_MODE != "dev":
        raise HTTPException(404)
    out = []
    for u in rows("SELECT user_id, name, status FROM users ORDER BY user_id"):
        u["orgs"] = rows("SELECT org_id, role, status FROM memberships WHERE user_id=?", u["user_id"])
        out.append(u)
    return out


@app.post("/api/dev/login")
def dev_login(body: Login):
    """DEV ONLY sign-in (no password; fictional demo users). Off in production and in Firebase mode."""
    if ENV == "production" or AUTH_MODE != "dev":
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
def freshness(org_id):
    """Last successful CRM sync, failed runs in the last 30 days, and whether the data is stale."""
    last_ok = con.execute("SELECT finished FROM sync_runs WHERE org_id=? AND status='success' ORDER BY run_id DESC LIMIT 1", (org_id,)).fetchone()
    last_any = rows("SELECT run_id, started, finished, status, counts, errors FROM sync_runs WHERE org_id=? ORDER BY run_id DESC LIMIT 1", org_id)
    since = security.iso(security.now() - timedelta(days=30))
    failed = con.execute("SELECT COUNT(*) FROM sync_runs WHERE org_id=? AND status IN ('failed','partial') AND started >= ?",
                         (org_id, since)).fetchone()[0]
    stale_hours = float(setting(org_id, "stale_after_hours", 24))
    age = None
    if last_ok:
        age = (security.now() - datetime.fromisoformat(last_ok[0].replace("Z", "+00:00"))).total_seconds() / 3600
    return {"last_success": last_ok[0] if last_ok else None, "last_run": last_any[0] if last_any else None,
            "failed_or_partial_30d": failed, "hours_since_success": round(age, 1) if age is not None else None,
            "stale": age is None or age > stale_hours, "stale_after_hours": stale_hours}


def seg_filter(org_id, segment, col="account_number"):
    """SQL fragment limiting rows to one segment of THIS org (empty when no segment chosen)."""
    if not segment:
        return "", []
    return f" AND {col} IN (SELECT account_number FROM accounts WHERE org_id=? AND segment=?)", [org_id, segment]


def kpi_catalog(org_id, segment=""):
    synced = freshness(org_id)["last_success"]
    nlp_t = con.execute("SELECT MAX(created_at) FROM case_nlp WHERE org_id=?", (org_id,)).fetchone()[0]
    score_t = con.execute("SELECT MAX(as_of) FROM churn_scores WHERE org_id=?", (org_id,)).fetchone()[0]
    start90, end = (AS_OF - timedelta(days=89)).isoformat(), AS_OF.isoformat()
    prev = ((AS_OF - timedelta(days=179)).isoformat(), (AS_OF - timedelta(days=90)).isoformat())
    so, so_a = seg_filter(org_id, segment)                                   # orders / churn_scores by account_number
    sc, sc_a = "", []                                                       # cases by crm id
    if segment:
        sc, sc_a = " AND c.account_crm_id IN (SELECT crm_id FROM accounts WHERE org_id=? AND segment=?)", [org_id, segment]

    def q(sql, *a):
        return con.execute(sql, (org_id, *a)).fetchone()[0]
    sales90 = q(f"SELECT COALESCE(SUM(amount_sen),0)/100.0 FROM orders WHERE org_id=? AND order_date BETWEEN ? AND ?{so}", start90, end, *so_a)
    salesprev = q(f"SELECT COALESCE(SUM(amount_sen),0)/100.0 FROM orders WHERE org_id=? AND order_date BETWEEN ? AND ?{so}", *prev, *so_a)
    active = q(f"SELECT COUNT(DISTINCT account_number) FROM orders WHERE org_id=? AND order_date BETWEEN ? AND ?{so}", start90, end, *so_a)
    customers = q(f"SELECT COUNT(*) FROM accounts WHERE org_id=?{so}", *so_a)
    high = q(f"SELECT COUNT(*) FROM churn_scores WHERE org_id=? AND band='high'{so}", *so_a)
    scored = q(f"SELECT COUNT(*) FROM churn_scores WHERE org_id=? AND probability IS NOT NULL{so}", *so_a)
    neg = q(f"""SELECT COUNT(*) FROM cases c JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
               WHERE c.org_id=? AND n.sentiment='negative' AND c.opened BETWEEN ? AND ?{sc}""", start90, end, *sc_a)
    cases90 = q(f"SELECT COUNT(*) FROM cases c WHERE c.org_id=? AND c.opened BETWEEN ? AND ?{sc}", start90, end, *sc_a)
    open7 = q(f"SELECT COUNT(*) FROM cases c WHERE c.org_id=? AND c.status='open' AND c.opened < ?{sc}", (AS_OF - timedelta(days=7)).isoformat(), *sc_a)
    scope = f" (segment: {segment})" if segment else ""
    return [
        {"id": "sales_90d", "label": "Sales, last 90 days", "value": round(sales90), "unit": "RM",
         "compare": {"label": "previous 90 days", "value": round(salesprev)},
         "definition": "Sum of order amounts with order date in the window" + scope, "source": "ERP orders (CSV import) -> kpi view",
         "window": f"{start90} to {end}", "updated": end},
        {"id": "active_accounts", "label": "Buying customers, 90 days", "value": active, "unit": f"of {customers} customers",
         "definition": "Distinct customers with at least one order in the window" + scope, "source": "ERP orders; customer count from Dynamics accounts",
         "window": f"{start90} to {end}", "updated": end},
        {"id": "high_risk", "label": "High churn-risk customers", "value": high, "unit": f"of {scored} scored",
         "definition": f"Churn estimate at or above the alert threshold ({setting(org_id, 'churn_threshold')}); an estimate, not a fact" + scope,
         "source": f"model {setting(org_id, 'churn_model')}", "window": "next 90 days", "updated": score_t},
        {"id": "negative_cases", "label": "Negative messages, 90 days", "value": neg, "unit": f"of {cases90} cases",
         "definition": "Support cases classified negative by the sentiment model" + scope, "source": "Dynamics cases + NLP model",
         "window": f"{start90} to {end}", "updated": nlp_t},
        {"id": "open_cases_7d", "label": "Cases open > 7 days", "value": open7, "unit": "cases",
         "definition": "Cases not resolved and opened more than 7 days ago" + scope, "source": "Dynamics cases (synced)",
         "window": f"as of {end}", "updated": synced},
    ]


RANGES = (3, 6, 12, 24)                                                     # months offered by the date filter


def month_start(months):
    """First month of a window of `months` calendar months ending with the AS_OF month."""
    y, m = AS_OF.year, AS_OF.month - (months - 1)
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def customer_growth(org_id, start, segment=""):
    """Per month: customers whose first-ever order is in that month (new) and the other buyers (returning)."""
    so, so_a = seg_filter(org_id, segment, "o.account_number")
    rows_ = con.execute(f"""
        WITH firsts AS (SELECT account_number, substr(MIN(order_date), 1, 7) AS first_month
                        FROM orders WHERE org_id=? GROUP BY account_number),
             buyers AS (SELECT DISTINCT substr(o.order_date, 1, 7) AS month, o.account_number
                        FROM orders o WHERE o.org_id=? AND substr(o.order_date, 1, 7) >= ?{so})
        SELECT b.month, SUM(CASE WHEN b.month = f.first_month THEN 1 ELSE 0 END) AS new, SUM(CASE WHEN b.month > f.first_month THEN 1 ELSE 0 END) AS repeat_buyers
        FROM buyers b JOIN firsts f USING (account_number) GROUP BY b.month ORDER BY b.month""",
                        (org_id, org_id, start, *so_a)).fetchall()
    return [{"month": r[0], "new": r[1], "returning": r[2], "partial": r[0] == AS_OF.strftime("%Y-%m")} for r in rows_]


def churn_distribution(org_id, segment=""):
    so, so_a = seg_filter(org_id, segment)
    got = dict(con.execute(f"SELECT band, COUNT(*) FROM churn_scores WHERE org_id=?{so} GROUP BY band", (org_id, *so_a)).fetchall())
    return [{"band": b, "customers": got.get(b, 0)} for b in ("low", "medium", "high", "inactive")]


@app.get("/api/overview")
def overview(c: Ctx = Depends(ctx), segment: str = "", months: int = 12):
    c.require("view_overview")
    segs = [r[0] for r in con.execute("SELECT DISTINCT segment FROM accounts WHERE org_id=? ORDER BY 1", (c.org_id,))]
    if segment and segment not in segs:
        raise HTTPException(400, "unknown segment")
    if months not in RANGES:
        raise HTTPException(400, f"months must be one of {RANGES}")
    start = month_start(months)
    sales = WAREHOUSE.monthly_sales(c.org_id, start, segment)               # curated view (SQLite or Snowflake)
    for m in sales:
        m["partial"] = m["month"] == AS_OF.strftime("%Y-%m")
    sc = " AND c.account_crm_id IN (SELECT crm_id FROM accounts WHERE org_id=? AND segment=?)" if segment else ""
    sc_a = [c.org_id, segment] if segment else []
    sentiment = WAREHOUSE.case_sentiment(c.org_id, start, segment)
    theme_rows = con.execute(f"""SELECT c.description FROM cases c JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
                                 WHERE c.org_id=? AND n.sentiment='negative' AND c.opened >= ?{sc}""",
                             (c.org_id, (AS_OF - timedelta(days=89)).isoformat(), *sc_a)).fetchall()
    return {
        "org": dict(con.execute("SELECT org_id, name, about FROM organizations WHERE org_id=?", (c.org_id,)).fetchone()),
        "as_of": AS_OF.isoformat(), "segment": segment, "segment_options": segs,
        "months": months, "range_options": list(RANGES), "range_start": start,
        "kpis": kpi_catalog(c.org_id, segment), "monthly_sales": sales, "case_sentiment": sentiment,
        "customer_growth": customer_growth(c.org_id, start, segment), "churn_distribution": churn_distribution(c.org_id, segment),
        "negative_themes_90d": themes.count([r[0] for r in theme_rows]),
        "segments": WAREHOUSE.segment_health(c.org_id), "warehouse": WAREHOUSE.info(),
        "sync": freshness(c.org_id)["last_run"], "freshness": freshness(c.org_id),
        "can_open_customers": can(c.role, "view_customers"),
    }



@app.get("/api/export/segments.csv")
def export_segments(c: Ctx = Depends(ctx)):
    """Aggregate-only export (no customer rows). Audited."""
    c.require("export_aggregate", "kpi_segment_health")
    data = WAREHOUSE.segment_health(c.org_id)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["segment", "accounts", "high_risk", "medium_risk", "inactive", "avg_churn_estimate"])
    w.writeheader()
    w.writerows(data)
    audit(con, c.user_id, c.org_id, "export_aggregate", "kpi_segment_health", "allowed", {"rows": len(data)})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="segment_health_{c.org_id}_{AS_OF}.csv"'})


# ------------------------------------------------------------------ sales analytics, reports, notifications
def _sales_rows(org_id, start_day, end_day, segment=""):
    so, so_a = seg_filter(org_id, segment, "o.account_number")
    # LEFT JOIN like the kpi_monthly_sales view: orders of a customer later deleted in the CRM still count, as "(none)"
    return con.execute(f"""SELECT o.order_date, o.amount_sen, o.account_number, COALESCE(a.segment, '(none)'),
               COALESCE(a.region, '(unknown)'), a.name
        FROM orders o LEFT JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
        WHERE o.org_id=? AND o.order_date BETWEEN ? AND ?{so}""", (org_id, start_day, end_day, *so_a)).fetchall()


def _shift_month(ym, k):
    y, m = int(ym[:4]), int(ym[5:7]) + k
    while m <= 0:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return f"{y:04d}-{m:02d}"


@app.get("/api/sales")
def sales_analytics(c: Ctx = Depends(ctx), months: int = 12, segment: str = ""):
    """Sales by month and segment, by region, order size, and the same window one period earlier. Amounts in RM."""
    c.require("view_overview")
    if months not in RANGES:
        raise HTTPException(400, f"months must be one of {RANGES}")
    segs = [r[0] for r in con.execute("SELECT DISTINCT segment FROM accounts WHERE org_id=? ORDER BY 1", (c.org_id,))]
    if segment and segment not in segs:
        raise HTTPException(400, "unknown segment")
    start = month_start(months)
    # like for like: the window `months` months earlier, ending on the same day of the month as the data date
    prev_start = _shift_month(start, -months)
    prev_end = f"{_shift_month(AS_OF.strftime('%Y-%m'), -months)}-{min(AS_OF.day, 28):02d}"
    cur = _sales_rows(c.org_id, start + "-01", AS_OF.isoformat(), segment)
    prev = _sales_rows(c.org_id, prev_start + "-01", prev_end, segment)
    tot = lambda rs: round(sum(r[1] for r in rs) / 100)  # noqa: E731
    by_month = {}
    for d, sen, _n, seg, _r, _nm in cur:
        m = by_month.setdefault(d[:7], {"month": d[:7], "orders": 0, "total": 0, "partial": d[:7] == AS_OF.strftime("%Y-%m")})
        m[seg] = m.get(seg, 0) + sen / 100
        m["total"] += sen / 100
        m["orders"] += 1
    monthly = []
    for k in sorted(by_month):
        m = by_month[k]
        monthly.append({**{x: round(v) if isinstance(v, float) else v for x, v in m.items()}, "avg_order": round(m["total"] / m["orders"])})
    region, seg_tot, cust = {}, {}, {}
    for _d, sen, n, seg, reg, nm in cur:
        region[reg] = region.get(reg, 0) + sen
        seg_tot[seg] = seg_tot.get(seg, 0) + sen
        cust.setdefault(n, {"account_number": n, "name": nm, "segment": seg, "sales_rm": 0, "orders": 0})
        cust[n]["sales_rm"] += sen
        cust[n]["orders"] += 1
    top = sorted((x for x in cust.values() if x["name"]), key=lambda x: -x["sales_rm"])[:10]   # removed customers have no name
    for t in top:
        t["sales_rm"] = round(t["sales_rm"] / 100)
    cur_total, prev_total = tot(cur), tot(prev)
    return {"months": months, "range_options": list(RANGES), "range_start": start, "segment": segment, "segment_options": segs,
            "as_of": AS_OF.isoformat(), "series": ([x for x in segs if x in seg_tot] + (["(none)"] if "(none)" in seg_tot else [])) if not segment else [segment],
            "totals": {"sales_rm": cur_total, "orders": len(cur), "customers": len(cust),
                       "avg_order_rm": round(cur_total / len(cur)) if cur else 0,
                       "previous": {"sales_rm": prev_total, "orders": len(prev), "from": prev_start + "-01", "to": prev_end},
                       "change": round((cur_total - prev_total) / prev_total, 3) if prev_total else None},
            "monthly": monthly,
            "by_segment": sorted(({"name": k, "sales_rm": round(v / 100)} for k, v in seg_tot.items()), key=lambda x: -x["sales_rm"]),
            "by_region": sorted(({"name": k, "sales_rm": round(v / 100)} for k, v in region.items()), key=lambda x: -x["sales_rm"]),
            "top_customers": top if can(c.role, "view_customers") and c.accounts() is None else None,
            "definitions": {"sales": "Sum of order amounts by order date (orders table, synced from the ERP/CRM). Orders of customers "
                                     "since deleted in the CRM still count, under (none).",
                            "previous": "Compared with the same number of days just before the window (so a half-finished month is matched by the same days a period earlier).",
                            "partial": "The current month is not finished, so it is shown lighter."}}


REPORTS = {
    "segments": ("Segment health", "Customers, risk and churn estimate per segment. Aggregates only.", "export_aggregate"),
    "sales": ("Monthly sales by segment", "Sales and orders per month and segment for the last 24 months. Aggregates only.", "export_aggregate"),
    "sentiment": ("Support sentiment by month", "Negative, neutral and positive message counts per month. Aggregates only.", "export_aggregate"),
    "churn_customers": ("Customers at risk (customer level)", "One row per customer with segment, owner and churn estimate. "
                        "Contains customer names: handle with care.", "view_customers"),
}


@app.get("/api/reports")
def list_reports(c: Ctx = Depends(ctx)):
    return {"reports": [{"id": k, "title": t, "about": a, "allowed": can(c.role, perm) and (k != "churn_customers" or can(c.role, "export_aggregate")),
                         "customer_level": k == "churn_customers"} for k, (t, a, perm) in REPORTS.items()], "as_of": AS_OF.isoformat()}


def _csv(name, header, data, c, detail=None):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(data)
    audit(con, c.user_id, c.org_id, "export_report", f"report:{name}", "allowed", {"rows": len(data), **(detail or {})})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}_{c.org_id}_{AS_OF}.csv"'})


@app.get("/api/export/report/{name}.csv")
def export_report(name: str, c: Ctx = Depends(ctx)):
    """Downloads for the Reports page. Every download is audited; customer-level data needs both permissions."""
    if name not in REPORTS:
        raise HTTPException(404, "unknown report")
    c.require("export_aggregate", f"report:{name}")
    if name == "segments":
        d = WAREHOUSE.segment_health(c.org_id)
        return _csv(name, ["segment", "accounts", "high_risk", "medium_risk", "inactive", "avg_churn_estimate"],
                    [[x["segment"], x["accounts"], x["high_risk"], x["medium_risk"], x["inactive"], x["avg_churn_estimate"]] for x in d], c)
    if name == "sales":
        r = con.execute("""SELECT substr(o.order_date,1,7), COALESCE(a.segment, '(none)'), COUNT(*), ROUND(SUM(o.amount_sen)/100.0)
            FROM orders o LEFT JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
            WHERE o.org_id=? AND substr(o.order_date,1,7) >= ? GROUP BY 1, 2 ORDER BY 1, 2""", (c.org_id, month_start(24))).fetchall()
        return _csv(name, ["month", "segment", "orders", "sales_rm"], [[m, s, n, int(v)] for m, s, n, v in r], c)
    if name == "sentiment":
        r = con.execute("""SELECT substr(k.opened,1,7), SUM(CASE WHEN n.sentiment='negative' THEN 1 ELSE 0 END), SUM(CASE WHEN n.sentiment='neutral' THEN 1 ELSE 0 END), SUM(CASE WHEN n.sentiment='positive' THEN 1 ELSE 0 END)
            FROM cases k JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id WHERE k.org_id=? GROUP BY 1 ORDER BY 1""",
                        (c.org_id,)).fetchall()
        return _csv(name, ["month", "negative", "neutral", "positive"], [list(x) for x in r], c)
    c.require("view_customers", f"report:{name}")
    allowed = c.accounts()
    r = [x for x in con.execute("""SELECT a.account_number, a.name, a.segment, a.region, a.owner_name, s.band, s.probability
            FROM accounts a LEFT JOIN churn_scores s ON s.org_id=a.org_id AND s.account_number=a.account_number
            WHERE a.org_id=? ORDER BY COALESCE(s.probability,-1) DESC""", (c.org_id,)).fetchall()
         if allowed is None or x[0] in allowed]
    return _csv(name, ["account_number", "name", "segment", "region", "owner", "churn_band", "churn_estimate"],
                [[*x[:6], round(x[6], 3) if x[6] is not None else ""] for x in r], c, {"customer_level": True})


@app.get("/api/notifications")
def notifications(c: Ctx = Depends(ctx)):
    """Alerts worked out by code from the current data, filtered by what the role may see. Nothing is sent anywhere."""
    out = []
    f = freshness(c.org_id)
    if f["stale"] and (can(c.role, "view_overview") or can(c.role, "view_integrations")):
        out.append({"id": "stale_sync", "level": "bad", "title": "CRM data may be out of date",
                    "detail": f"No successful sync in the last {int(f['stale_after_hours'])} hours (last: {f['last_success'] or 'never'}).",
                    "href": "/integrations/" if can(c.role, "view_integrations") else "/overview/", "count": 1})
    if can(c.role, "view_customers"):
        allowed = c.accounts()
        sc, sa = ("", []) if allowed is None else (f" AND a.account_number IN ({','.join('?' * len(allowed))})", sorted(allowed))
        high = con.execute(f"""SELECT COUNT(*) FROM churn_scores s JOIN accounts a ON a.org_id=s.org_id AND a.account_number=s.account_number
                               WHERE s.org_id=? AND s.band='high'{sc}""", (c.org_id, *sa)).fetchone()[0]
        if high:
            out.append({"id": "high_risk", "level": "bad", "title": f"{high} customers at high churn risk",
                        "detail": "Model estimate of no order in the next 90 days.", "href": "/customers/?band=high", "count": high})
        since = (AS_OF - timedelta(days=13)).isoformat()
        threats = con.execute(f"""SELECT COUNT(*) FROM cases k JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
            JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
            WHERE k.org_id=? AND n.intent='cancel_threat' AND k.opened >= ?{sc}""", (c.org_id, since, *sa)).fetchone()[0]
        if threats:
            out.append({"id": "cancel_threats", "level": "bad", "title": f"{threats} messages threatening to leave (14 days)",
                        "detail": "Labelled by the intent model; open each one to check.", "href": "/insights/?kind=attention", "count": threats})
        old = con.execute(f"""SELECT COUNT(*) FROM cases k JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
            WHERE k.org_id=? AND k.status='open' AND k.opened <= ?{sc}""", (c.org_id, (AS_OF - timedelta(days=7)).isoformat(), *sa)).fetchone()[0]
        if old:
            out.append({"id": "old_cases", "level": "warn", "title": f"{old} support cases open for more than 7 days",
                        "detail": "Long-open cases are one of the churn warning signs.", "href": "/activity/?type=case&days=365", "count": old})
    if can(c.role, "decide_recommendation"):
        allowed = c.accounts()
        recs = sum(1 for (n,) in con.execute("SELECT account_number FROM recommendations WHERE org_id=? AND status='open'", (c.org_id,))
                   if allowed is None or n in allowed)
        if recs:
            out.append({"id": "open_recs", "level": "info", "title": f"{recs} suggested next steps waiting",
                        "detail": "Accept to create a task, or dismiss.", "href": "/recommendations/", "count": recs})
    if can(c.role, "view_ai_quality"):
        low = con.execute("SELECT COUNT(*) FROM case_nlp WHERE org_id=? AND (intent_conf < 0.5 OR sentiment_conf < 0.5)", (c.org_id,)).fetchone()[0]
        if low:
            out.append({"id": "low_conf", "level": "info", "title": f"{low} AI labels with low confidence (all messages)",
                        "detail": "Worth a human check before acting on them.", "href": "/insights/?kind=low_confidence", "count": low})
    return {"items": out, "as_of": AS_OF.isoformat()}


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
                    COALESCE((SELECT MAX(d) FROM (
                        SELECT MAX(order_date) AS d FROM orders o WHERE o.org_id=a.org_id AND o.account_number=a.account_number
                        UNION ALL SELECT MAX(day) FROM activities x WHERE x.org_id=a.org_id AND x.account_crm_id=a.crm_id
                        UNION ALL SELECT MAX(opened) FROM cases k WHERE k.org_id=a.org_id AND k.account_crm_id=a.crm_id) t), '') AS last_activity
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
    neg = [r[0] for r in con.execute("""SELECT c.description FROM cases c JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
                                         WHERE c.org_id=? AND n.sentiment='negative' AND c.opened >= ?""",
                                      (c.org_id, (AS_OF - timedelta(days=89)).isoformat()))]
    return {"nlp": nlp_rep, "churn": churn_rep, "briefs": briefs, "brief_bullets_rejected": rejected,
            "negative_themes_90d": themes.count(neg), "theme_rules": themes.RULES,
            "brief_eval": _brief_eval(),
            "flags": rows("SELECT kind, ref, reason, user_id, created_at FROM insight_flags WHERE org_id=? ORDER BY flag_id DESC LIMIT 50", c.org_id),
            "low_confidence_cases": con.execute("SELECT COUNT(*) FROM case_nlp WHERE org_id=? AND intent_conf < 0.5", (c.org_id,)).fetchone()[0],
            "cases_classified": con.execute("SELECT COUNT(*) FROM case_nlp WHERE org_id=?", (c.org_id,)).fetchone()[0]}


def _brief_eval():
    p = ROOT / "reports" / "brief_eval.json"
    if not p.exists():
        return None
    r = json.loads(p.read_text(encoding="utf-8"))
    return {k: r.get(k) for k in ("model", "customers", "ok", "fallback", "points_kept", "points_rejected", "avg_seconds", "manual_review", "note")}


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
            "warehouse": warehouse_status(),
            "checkpoints": rows("SELECT table_name, last_modified FROM sync_checkpoints WHERE org_id=? AND table_name NOT LIKE '%#delta'", c.org_id),
            "runs": runs, "can_run": can(c.role, "run_sync"), "freshness": freshness(c.org_id)}


def warehouse_status():
    info = WAREHOUSE.info()
    if isinstance(WAREHOUSE, SnowflakeWarehouse):
        try:
            days = WAREHOUSE.credits_by_day()
            month = datetime.now(timezone.utc).strftime("%Y-%m")
            info["credits_this_month"] = round(sum(d["credits"] or 0 for d in days if d["day"].startswith(month)), 3)
            info["credits_by_day"] = days[-14:]
        except WarehouseError as e:
            info["cost_error"] = str(e)
        info["monthly_cap_credits"] = 5
    return info


class SyncReq(BaseModel):
    simulate: str = Field("none", pattern="^(none|throttle|table_down|bad_secret|crm_delete)$")


_CRM_CACHE = {}


@app.post("/api/integrations/sync")
def sync_now(body: SyncReq, c: Ctx = Depends(ctx)):
    """Runs an incremental sync against this org's FAKE Dataverse. 'simulate' injects a failure for the demo."""
    c.require("run_sync", "dataverse")
    if c.org_id not in _CRM_CACHE:                       # the fake CRM's state, kept across syncs (deletions persist)
        _CRM_CACHE[c.org_id] = {"tables": synthetic.generate_org(c.org_id)["crm"], "version": 0, "deleted": {}}
    state = _CRM_CACHE[c.org_id]
    with FakeDataverse(copy.deepcopy(state["tables"]), page_size=100) as fake:
        fake.version, fake.deleted = state["version"], copy.deepcopy(state["deleted"])
        if body.simulate == "crm_delete":                 # a CRM user deletes the newest customer record
            victim = max(fake.tables["accounts"], key=lambda r: r.get("accountnumber") or "")
            fake.delete("accounts", victim["accountid"])
        if body.simulate == "throttle":
            fake.fault_plan = [("incidents", 429), ("incidents", 429), ("contacts", 503)]
        if body.simulate == "table_down":
            fake.broken_tables = {"activitypointers"}
        reader = crm_sync.DataverseReader(fake.url, fake.token_url, "c360-demo-app",
                                          "not-the-secret" if body.simulate == "bad_secret" else fake.secret, page_size=100)
        run = crm_sync.run_sync(con, c.org_id, reader, triggered_by=c.user_id)
        state.update(tables=fake.tables, version=fake.version, deleted=fake.deleted)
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


# ------------------------------------------------------------------ customer activity (org-wide feed)
ACTIVITY_TYPES = ("order", "case", "phonecall", "email", "appointment")


@app.get("/api/activity")
def activity(c: Ctx = Depends(ctx), type: str = "", days: int = Query(30, ge=1, le=365), q: str = "",
             page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    """Chronological CRM, support and order events for the customers this user may open."""
    c.require("view_customers")
    if type and type not in ACTIVITY_TYPES:
        raise HTTPException(400, "unknown activity type")
    allowed = c.accounts()
    since = (AS_OF - timedelta(days=days - 1)).isoformat()
    env = con.execute("SELECT crm_env_url FROM organizations WHERE org_id=?", (c.org_id,)).fetchone()[0]
    acc_where, acc_args = "", []
    if allowed is not None:
        if not allowed:
            return {"total": 0, "items": [], "scope": "assigned", "types": ACTIVITY_TYPES}
        acc_where = f" AND a.account_number IN ({','.join('?' * len(allowed))})"
        acc_args = sorted(allowed)
    if q:
        acc_where += " AND (a.name LIKE ? OR a.account_number LIKE ?)"
        acc_args += [f"%{q}%", f"%{q}%"]
    parts, args = [], []
    if type in ("", "order"):
        parts.append(f"""SELECT o.order_date AS day, 'order' AS kind, a.account_number, a.name,
                         'Order ' || o.order_id || ': RM ' || printf('%,.2f', o.amount_sen / 100.0) AS text,
                         'order:' || o.order_id AS ref, NULL AS crm_link, NULL AS sentiment, NULL AS intent
                         FROM orders o JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
                         WHERE o.org_id=? AND o.order_date >= ?{acc_where}""")
        args += [c.org_id, since, *acc_args]
    if type in ("", "case"):
        parts.append(f"""SELECT k.opened AS day, 'case' AS kind, a.account_number, a.name,
                         'Case ' || k.case_number || ' (' || k.status || '): ' || k.title AS text, 'case:' || k.case_number AS ref,
                         ? || '/main.aspx?pagetype=entityrecord&etn=incident&id=' || k.crm_id AS crm_link, n.sentiment, n.intent
                         FROM cases k JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
                         LEFT JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
                         WHERE k.org_id=? AND k.opened >= ?{acc_where}""")
        args += [env, c.org_id, since, *acc_args]
    if type in ("", "phonecall", "email", "appointment"):
        t_where = " AND x.type=?" if type else ""
        parts.append(f"""SELECT x.day AS day, x.type AS kind, a.account_number, a.name, x.subject AS text, NULL AS ref,
                         ? || '/main.aspx?pagetype=entityrecord&etn=' || x.type || '&id=' || x.crm_id AS crm_link, NULL AS sentiment, NULL AS intent
                         FROM activities x JOIN accounts a ON a.org_id=x.org_id AND a.crm_id=x.account_crm_id
                         WHERE x.org_id=? AND x.day >= ?{t_where}{acc_where}""")
        args += [env, c.org_id, since, *([type] if type else []), *acc_args]
    union = " UNION ALL ".join(parts)
    total = con.execute(f"SELECT COUNT(*) FROM ({union})", args).fetchone()[0]
    items = rows(f"SELECT * FROM ({union}) ORDER BY day DESC, kind LIMIT ? OFFSET ?", *args, size, (page - 1) * size)
    return {"total": total, "page": page, "size": size, "items": items, "since": since,
            "scope": "all" if allowed is None else "assigned", "types": ACTIVITY_TYPES}


# ------------------------------------------------------------------ AI insights (customer level, with evidence)
@app.get("/api/insights")
def insights(c: Ctx = Depends(ctx), kind: str = "attention", days: int = Query(90, ge=7, le=365)):
    """Model outputs on cases the user may open, with confidence, model version, theme and evidence link.
    kind: attention (negative or cancel threat) | low_confidence | all"""
    c.require("view_customers")
    allowed = c.accounts()
    since = (AS_OF - timedelta(days=days - 1)).isoformat()
    cond = {"attention": " AND (n.sentiment='negative' OR n.intent='cancel_threat')",
            "low_confidence": " AND (n.intent_conf < 0.5 OR n.sentiment_conf < 0.5)", "all": ""}.get(kind)
    if cond is None:
        raise HTTPException(400, "unknown kind")
    items = rows(f"""SELECT a.account_number, a.name, k.case_number, k.opened, k.status, k.description, n.sentiment, n.sentiment_conf,
                     n.intent, n.intent_conf, n.model_version, s.probability, s.band,
                     (SELECT COUNT(*) FROM insight_flags f WHERE f.org_id=k.org_id AND f.ref='case:' || k.case_number) AS flags
                     FROM cases k JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
                     JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
                     LEFT JOIN churn_scores s ON s.org_id=a.org_id AND s.account_number=a.account_number
                     WHERE k.org_id=? AND k.opened >= ?{cond} ORDER BY k.opened DESC""", c.org_id, since)
    items = [dict(i, themes=themes.of(i["description"])) for i in items if allowed is None or i["account_number"] in allowed]
    return {"items": items[:200], "total": len(items), "since": since, "kind": kind,
            "themes": themes.count([i["description"] for i in items]), "theme_rules": themes.RULES}


# The local model runs through Ollama on the same machine. AWS Lambda has none, so there the keyword rules read questions
# (the answer says so). C360_ASK_AI=0/1 overrides.
ASK_AI = os.environ.get("C360_ASK_AI", "0" if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else "1") == "1"


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    intent: str | None = None                       # set when the user corrects how the question was read


@app.post("/api/ask")
def ask_question(body: Question, c: Ctx = Depends(ctx)):
    """Plain-English question. The AI only picks which question it is; code reads filters and computes the answer."""
    c.require("view_customers")
    segs = [r[0] for r in con.execute("SELECT DISTINCT segment FROM accounts WHERE org_id=? ORDER BY 1", (c.org_id,))]
    if body.intent is not None and body.intent not in ask.INTENTS:
        raise HTTPException(400, "unknown question type")
    out = ask.run(con, c.org_id, c.accounts(), AS_OF, body.question, segs, use_ai=ASK_AI,
                  intent=body.intent)
    audit(con, c.user_id, c.org_id, "ask_question", "ask", "allowed",
          {"intent": out["intent"], "read_by": out["read_by"], "filters": out["filters"]})
    return {**out, "as_of": AS_OF.isoformat(), "scope": "all" if c.accounts() is None else "assigned"}


@app.get("/api/feedback")
def feedback(c: Ctx = Depends(ctx), months: int = 12, segment: str = ""):
    """Support-message sentiment over time, by segment and by theme (customers the user may open)."""
    c.require("view_customers")
    if months not in RANGES:
        raise HTTPException(400, f"months must be one of {RANGES}")
    segs = [r[0] for r in con.execute("SELECT DISTINCT segment FROM accounts WHERE org_id=? ORDER BY 1", (c.org_id,))]
    if segment and segment not in segs:
        raise HTTPException(400, "unknown segment")
    allowed = c.accounts()
    start = month_start(months) + "-01"
    items = rows("""SELECT a.account_number, a.name, a.segment, k.case_number, k.opened, k.status, k.description,
                    n.sentiment, n.sentiment_conf, n.intent, n.intent_conf
                    FROM cases k JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
                    JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
                    WHERE k.org_id=? AND k.opened >= ? AND k.opened <= ? ORDER BY k.opened DESC""",
                 c.org_id, start, AS_OF.isoformat())
    items = [i for i in items if allowed is None or i["account_number"] in allowed]
    by_seg = {}
    for i in items:
        d = by_seg.setdefault(i["segment"], {"segment": i["segment"], "negative": 0, "neutral": 0, "positive": 0})
        d[i["sentiment"]] += 1
    if segment:
        items = [i for i in items if i["segment"] == segment]
    monthly = {}
    for i in items:
        d = monthly.setdefault(i["opened"][:7], {"month": i["opened"][:7], "negative": 0, "neutral": 0, "positive": 0})
        d[i["sentiment"]] += 1
    for m in monthly.values():
        m["partial"] = m["month"] == AS_OF.strftime("%Y-%m")
    intents = {}
    for i in items:
        intents[i["intent"]] = intents.get(i["intent"], 0) + 1
    neg = [i for i in items if i["sentiment"] == "negative"]
    return {"months": months, "range_options": list(RANGES), "range_start": start[:7], "segment": segment, "segment_options": segs,
            "as_of": AS_OF.isoformat(), "total": len(items),
            "sentiment": {s: sum(1 for i in items if i["sentiment"] == s) for s in ("negative", "neutral", "positive")},
            "monthly": [monthly[k] for k in sorted(monthly)], "by_segment": sorted(by_seg.values(), key=lambda d: d["segment"]),
            "themes": themes.count([i["description"] for i in neg]), "intents": dict(sorted(intents.items(), key=lambda kv: -kv[1])),
            "low_confidence": sum(1 for i in items if i["sentiment_conf"] < 0.5 or i["intent_conf"] < 0.5),
            "recent_negative": [dict(i, themes=themes.of(i["description"])) for i in neg[:12]],
            "scope": "all" if allowed is None else "assigned"}


# ------------------------------------------------------------------ organization admin: members
ASSIGNABLE = ("sales_manager", "support_agent", "analyst", "executive", "org_admin")


class MemberChange(BaseModel):
    role: str | None = None
    status: str | None = Field(None, pattern="^(active|inactive)$")


@app.put("/api/members/{user_id}")
def change_member(user_id: str, body: MemberChange, c: Ctx = Depends(ctx)):
    """Org admin changes a member's role or deactivates them. Platform admins are managed outside the org."""
    c.require("manage_users", f"user:{user_id}")
    m = con.execute("SELECT * FROM memberships WHERE user_id=? AND org_id=?", (user_id, c.org_id)).fetchone()
    if not m:
        raise HTTPException(404, "member not found")
    if user_id == c.user_id:
        raise HTTPException(400, "you cannot change your own access")
    if m["role"] == "platform_admin":
        audit(con, c.user_id, c.org_id, "manage_users", f"user:{user_id}", "denied", {"reason": "platform admin"})
        raise HTTPException(403, "platform admins are managed by the platform owner")
    if body.role and body.role not in ASSIGNABLE:
        raise HTTPException(400, f"role must be one of {', '.join(ASSIGNABLE)}")
    new = {"role": body.role or m["role"], "status": body.status or m["status"]}
    with con:
        con.execute("UPDATE memberships SET role=?, status=? WHERE user_id=? AND org_id=?", (new["role"], new["status"], user_id, c.org_id))
    audit(con, c.user_id, c.org_id, "admin_change_member", f"user:{user_id}", "allowed",
          {"old": {"role": m["role"], "status": m["status"]}, "new": new})
    return {"user_id": user_id, **new}


# ------------------------------------------------------------------ security summary & alerts (admin)
@app.get("/api/security")
def security_summary(c: Ctx = Depends(ctx)):
    c.require("view_audit")
    day = security.iso(security.now() - timedelta(hours=24))
    denied = rows("""SELECT actor, action, COUNT(*) n FROM audit_events WHERE org_id=? AND outcome='denied' AND ts >= ?
                     GROUP BY actor, action ORDER BY n DESC""", c.org_id, day)
    exports = rows("""SELECT actor, COUNT(*) n FROM audit_events WHERE org_id=? AND action IN ('export_aggregate', 'export_report') AND ts >= ?
                      GROUP BY actor ORDER BY n DESC""", c.org_id, day)
    fr = freshness(c.org_id)
    alerts = []
    for actor in {d["actor"] for d in denied}:
        n = sum(d["n"] for d in denied if d["actor"] == actor)
        if n >= 3:
            alerts.append({"level": "warning", "text": f"{actor}: {n} denied requests in 24 hours (possible probing or a wrong role)"})
    for e in exports:
        if e["n"] > 3:
            alerts.append({"level": "warning", "text": f"{e['actor']}: {e['n']} exports in 24 hours (unusual export volume)"})
    if fr["last_run"] and fr["last_run"]["status"] != "success":
        alerts.append({"level": "warning", "text": f"Last CRM sync was {fr['last_run']['status']}"})
    if fr["stale"]:
        alerts.append({"level": "warning", "text": f"No successful CRM sync in the last {fr['stale_after_hours']:g} hours: data may be stale"})
    return {"window": "last 24 hours", "denied": denied, "exports": exports, "alerts": alerts,
            "members": rows("""SELECT m.user_id, u.name, m.role, m.status FROM memberships m JOIN users u USING (user_id)
                               WHERE m.org_id=? ORDER BY m.role, u.name""", c.org_id),
            "can_manage": can(c.role, "manage_users"), "assignable_roles": ASSIGNABLE,
            "alert_rules": ["3 or more denied requests by one user in 24 hours", "more than 3 exports by one user in 24 hours",
                            "last CRM sync not successful", f"no successful sync for {fr['stale_after_hours']:g} hours"]}


@app.get("/api/health")
def health():
    return {"ok": True, "env": ENV, "as_of": AS_OF.isoformat(), "churn_model": CHURN_MODEL_VERSION}


# ------------------------------------------------------------------ web app
# The Next.js build (frontend/out, a static export) is served here for local runs. On AWS the same files
# are served from S3 + CloudFront. Next.js puts small inline scripts in each page, so the Content-Security-
# Policy allows exactly those scripts by their SHA-256 hash instead of allowing all inline scripts.
WEB = ROOT / "frontend" / "out"
_INLINE = re.compile(rb"<script(?![^>]*src=)[^>]*>(.*?)</script>", re.S)
_csp_cache = {}


def page_csp(html_path):
    if html_path not in _csp_cache:
        hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(m).digest()).decode() + "'"
                          for m in _INLINE.findall(html_path.read_bytes()))
        fb = f" https://{FIREBASE['authDomain']}" if AUTH_MODE == "firebase" and FIREBASE["authDomain"] else ""
        _csp_cache[html_path] = (
            f"default-src 'self'; script-src 'self' {hashes}" + (" https://apis.google.com" if fb else "") +
            "; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
            "; connect-src 'self'" + (" https://identitytoolkit.googleapis.com https://securetoken.googleapis.com" if fb else "") +
            ("; frame-src" + fb if fb else ""))
    return _csp_cache[html_path]


if (ROOT / "static").exists():
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")      # old plain-JS UI, kept for reference


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def web(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    if not WEB.exists():
        return FileResponse(ROOT / "static" / "index.html")
    target = (WEB / path).resolve()
    if not target.is_relative_to(WEB.resolve()):
        raise HTTPException(404)
    if target.is_dir():
        if path and not path.endswith("/"):
            return RedirectResponse("/" + path + "/")
        target = target / "index.html"
    if not target.is_file():
        if (WEB / (path.rstrip("/") + "/index.html")).is_file():
            return RedirectResponse("/" + path.rstrip("/") + "/")
        target, status = WEB / "404.html", 404
    else:
        status = 200
    if target.suffix == ".html":
        return FileResponse(target, status_code=status, headers={"Content-Security-Policy": page_csp(target), "Cache-Control": "no-cache"})
    cache = "public, max-age=31536000, immutable" if "/_next/static/" in target.as_posix() else "no-cache"
    return FileResponse(target, headers={"Cache-Control": cache})
