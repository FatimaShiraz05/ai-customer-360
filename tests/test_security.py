"""The security tests listed in the project guide, run against the real API (TestClient)."""
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

from c360 import security


def test_no_token_is_rejected(client):
    assert client.get("/api/overview", headers={"X-Org-Id": "org-a"}).status_code == 401


def test_forged_token_is_rejected(client):
    bad = security.issue_token("some-other-secret-0123456789abcdef", "u-ben", "ben@x")
    r = client.get("/api/overview", headers={"Authorization": f"Bearer {bad}", "X-Org-Id": "org-a"})
    assert r.status_code == 401 and r.json()["detail"] == "invalid token"


def test_expired_token_is_rejected(client):
    import app as m
    old = security.issue_token(m.SECRET, "u-ben", "ben@x", minutes=5, issued=datetime.now(timezone.utc) - timedelta(hours=1))
    r = client.get("/api/overview", headers={"Authorization": f"Bearer {old}", "X-Org-Id": "org-a"})
    assert r.status_code == 401 and r.json()["detail"] == "token expired"


def test_revoked_token_is_rejected(client, login):
    h = login("u-ben", "org-a")
    assert client.get("/api/overview", headers=h).status_code == 200
    assert client.post("/api/logout", headers=h).status_code == 200
    r = client.get("/api/overview", headers=h)
    assert r.status_code == 401 and r.json()["detail"] == "token revoked"


def test_inactive_user_cannot_sign_in(client):
    assert client.post("/api/dev/login", json={"user_id": "u-ivan"}).status_code == 401


def test_org_a_user_cannot_use_org_b(client, login):
    h = login("u-ben", "org-b")
    assert client.get("/api/overview", headers=h).status_code == 403
    assert client.get("/api/customers/B0001", headers=h).status_code == 403


def test_org_a_user_cannot_open_org_b_customer_id(client, login):
    h = login("u-ben", "org-a")
    assert client.get("/api/customers/A0001", headers=h).status_code == 200
    r = client.get("/api/customers/B0001", headers=h)          # an org-b account number, asked inside org-a
    assert r.status_code == 404
    assert client.post("/api/customers/B0001/brief", headers=h).status_code == 404


def test_user_in_two_orgs_sees_only_the_org_in_header(client, login):
    a = client.get("/api/overview", headers=login("u-zara", "org-a")).json()
    b = client.get("/api/overview", headers=login("u-zara", "org-b")).json()
    assert a["org"]["org_id"] == "org-a" and b["org"]["org_id"] == "org-b"
    assert a["kpis"][0]["value"] != b["kpis"][0]["value"]


def test_support_agent_sees_only_assigned_customers(client, login, demo_db):
    h = login("u-chen", "org-a")
    con = sqlite3.connect(demo_db)
    mine = {r[0] for r in con.execute("SELECT account_number FROM assignments WHERE user_id='u-chen'")}
    lst = client.get("/api/customers?size=100", headers=h).json()
    assert lst["scope"] == "assigned" and {i["account_number"] for i in lst["items"]} == mine
    other = next(n for (n,) in con.execute("SELECT account_number FROM accounts WHERE org_id='org-a'") if n not in mine)
    assert client.get(f"/api/customers/{other}", headers=h).status_code == 404
    assert client.get(f"/api/customers/{sorted(mine)[0]}", headers=h).status_code == 200
    assert client.get("/api/overview", headers=h).status_code == 403


@pytest.mark.parametrize("user,method,path,body", [
    ("u-evan", "post", "/api/integrations/sync", {"simulate": "none"}),     # executive viewer
    ("u-evan", "put", "/api/settings", {"churn_threshold": 0.3}),
    ("u-evan", "get", "/api/customers", None),                             # executives see aggregates only
    ("u-evan", "get", "/api/audit", None),
    ("u-devi", "post", "/api/integrations/sync", {"simulate": "none"}),     # analyst
    ("u-devi", "get", "/api/customers/A0001", None),
    ("u-aisha", "post", "/api/integrations/sync", {"simulate": "none"}),    # org admin can view but not run sync
    ("u-aisha", "put", "/api/settings", {"churn_threshold": 0.3}),
    ("u-ben", "get", "/api/integrations", None),                           # sales manager: no admin pages
    ("u-chen", "get", "/api/export/segments.csv", None),                   # support agent: no export
])
def test_role_limits(client, login, user, method, path, body):
    h = login(user, "org-a")
    r = getattr(client, method)(path, headers=h, **({"json": body} if body is not None else {}))
    assert r.status_code == 403


def test_denials_are_audited(client, login, demo_db):
    client.post("/api/integrations/sync", headers=login("u-evan", "org-a"), json={"simulate": "none"})
    con = sqlite3.connect(demo_db)
    row = con.execute("SELECT actor, action, outcome FROM audit_events WHERE actor='u-evan' ORDER BY event_id DESC LIMIT 1").fetchone()
    assert row == ("u-evan", "run_sync", "denied")


def test_audit_log_is_append_only(demo_db):
    con = sqlite3.connect(demo_db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE audit_events SET outcome='allowed'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM audit_events")
    con.rollback()
    con.close()


def test_export_is_aggregate_only_and_audited(client, login, demo_db):
    r = client.get("/api/export/segments.csv", headers=login("u-devi", "org-a"))
    assert r.status_code == 200
    body = r.text
    assert body.splitlines()[0] == "segment,accounts,high_risk,medium_risk,inactive,avg_churn_estimate"
    con = sqlite3.connect(demo_db)
    names = [n for (n,) in con.execute("SELECT name FROM accounts")]
    assert not any(n in body for n in names)                     # no customer rows
    assert "Factory" not in body                                 # no other-org segments
    assert con.execute("SELECT COUNT(*) FROM audit_events WHERE action='export_aggregate' AND outcome='allowed'").fetchone()[0] >= 1


def test_crm_partial_failure_and_throttling_fail_safely(client, login):
    h = login("u-farid", "org-a")
    r = client.post("/api/integrations/sync", headers=h, json={"simulate": "throttle"}).json()
    assert r["status"] == "success" and r["retries"] == 3
    r = client.post("/api/integrations/sync", headers=h, json={"simulate": "table_down"}).json()
    assert r["status"] == "partial" and list(r["errors"]) == ["activitypointers"]
    r = client.post("/api/integrations/sync", headers=h, json={"simulate": "bad_secret"}).json()
    assert r["status"] == "failed"
    assert client.get("/api/overview", headers=login("u-ben", "org-a")).status_code == 200   # app still works


def test_logs_and_audit_contain_no_secrets(client, login, demo_db):
    import app as m
    h = login("u-ben", "org-a")
    token = h["Authorization"][7:]
    client.get("/api/customers/A0001", headers=h)
    con = sqlite3.connect(demo_db)
    dump = " ".join(str(x) for row in con.execute("SELECT * FROM audit_events") for x in row)
    dump += " ".join(str(x) for row in con.execute("SELECT * FROM sync_runs") for x in row)
    for secret in (token, m.SECRET, "demo-secret", "not-the-secret"):
        assert secret not in dump


def test_bad_input_is_rejected(client, login):
    h = login("u-ben", "org-a")
    assert client.get("/api/customers?size=5000", headers=h).status_code == 422
    assert client.post("/api/insights/flag", headers=h, json={"kind": "x", "ref": "a"}).status_code == 422
    r = client.get("/api/customers?q=%27%20OR%201%3D1%20--", headers=h)     # SQL injection attempt is just a search
    assert r.status_code == 200 and r.json()["total"] == 0


def test_end_to_end_employee_journey(client, login, demo_db):
    """Sign in -> search -> open profile -> brief -> see sentiment/intent/risk -> create task -> audited."""
    h = login("u-ben", "org-a")
    found = client.get("/api/customers?q=A0006", headers=h).json()["items"]
    assert found and found[0]["account_number"] == "A0006"
    p = client.get("/api/customers/A0006", headers=h).json()
    assert p["health"]["model_version"] and p["cases"][0]["model_version"] and p["cases"][0]["intent_conf"] is not None
    import app as m
    m.brief._ask = lambda prompt: "- Not useful [case:FAKE-1]."               # AI that cites a fake record
    b = client.post("/api/customers/A0006/brief", headers=h).json()
    assert b["status"] == "fallback" and b["rejected"][0]["reason"].startswith("cites unknown")
    assert all(s.split(":")[0] in ("orders", "health", "case") for bl in b["bullets"] for s in bl["sources"])
    t = client.post("/api/customers/A0006/tasks", headers=h, json={"title": "Call about late delivery", "due_days": 2}).json()
    assert t["assignee"] == "u-ben"
    con = sqlite3.connect(demo_db)
    acts = {r[0] for r in con.execute("SELECT action FROM audit_events WHERE actor='u-ben' AND resource='account:A0006'")}
    assert {"view_customer", "generate_brief", "create_task"} <= acts


def test_recommendation_route_to_other_org_user_is_refused(client, login):
    h = login("u-ben", "org-a")
    recs = client.get("/api/recommendations", headers=h).json()
    assert recs
    r = client.post(f"/api/recommendations/{recs[0]['rec_id']}", headers=h, json={"action": "route", "assignee": "u-gina"})
    assert r.status_code == 400
    ok = client.post(f"/api/recommendations/{recs[0]['rec_id']}", headers=h, json={"action": "route", "assignee": "u-chen"}).json()
    assert ok["status"] == "routed" and ok["task"]["assignee"] == "u-chen"
    assert client.post(f"/api/recommendations/{recs[0]['rec_id']}", headers=h, json={"action": "accept"}).status_code == 409


def test_token_lifetime_is_short():
    tok = security.issue_token("k" * 40, "u", "e")
    import jwt
    c = jwt.decode(tok, "k" * 40, algorithms=["HS256"])
    assert c["exp"] - c["iat"] == security.TOKEN_MINUTES * 60 and security.TOKEN_MINUTES <= 60
    assert time.time() < c["exp"]


def test_parallel_requests_do_not_share_a_connection(client, login):
    """Many requests at once (as a browser loads a page) must all succeed: no 500s, no spurious 401s."""
    from concurrent.futures import ThreadPoolExecutor
    h = login("u-ben", "org-a")
    paths = ["/api/customers/A0099", "/api/customers/A0099/timeline", "/api/overview", "/api/customers"] * 15
    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(lambda p: client.get(p, headers=h).status_code, paths))
    assert codes == [200] * len(paths)
