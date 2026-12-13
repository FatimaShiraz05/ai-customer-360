"""Activity feed, AI insights list, member admin, security alerts, freshness, and KPIs reconciled by hand."""
from datetime import date, timedelta

from c360 import themes
import rawdb  # noqa: E402

AS_OF = date(2026, 12, 10)


def test_kpis_reconcile_with_raw_data(client, login, demo_db):
    """Manager KPIs must equal numbers recomputed straight from the raw tables (no views, no app code)."""
    con = rawdb.connect(demo_db)
    start, prev_start, prev_end = (AS_OF - timedelta(days=89)).isoformat(), (AS_OF - timedelta(days=179)).isoformat(), (AS_OF - timedelta(days=90)).isoformat()
    orders = con.execute("SELECT account_number, order_date, amount_sen FROM orders WHERE org_id='org-a'").fetchall()
    sales = round(sum(a for _, d, a in orders if start <= d <= AS_OF.isoformat()) / 100)
    prev = round(sum(a for _, d, a in orders if prev_start <= d <= prev_end) / 100)
    buyers = len({n for n, d, _ in orders if start <= d <= AS_OF.isoformat()})
    high = con.execute("SELECT COUNT(*) FROM churn_scores WHERE org_id='org-a' AND band='high'").fetchone()[0]
    k = {x["id"]: x for x in client.get("/api/overview", headers=login("u-ben", "org-a")).json()["kpis"]}
    assert k["sales_90d"]["value"] == sales and k["sales_90d"]["compare"]["value"] == prev
    assert k["active_accounts"]["value"] == buyers and k["high_risk"]["value"] == high
    for x in k.values():                                   # every KPI carries its definition, source, window, updated time
        assert x["definition"] and x["source"] and x["window"] and "updated" in x


def test_segment_filter_only_counts_that_segment(client, login, demo_db):
    con = rawdb.connect(demo_db)
    start = (AS_OF - timedelta(days=89)).isoformat()
    exp = round(con.execute("""SELECT SUM(o.amount_sen) FROM orders o JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
                               WHERE o.org_id='org-a' AND a.segment='Cafe' AND o.order_date BETWEEN ? AND ?""",
                            (start, AS_OF.isoformat())).fetchone()[0] / 100)
    h = login("u-ben", "org-a")
    d = client.get("/api/overview?segment=Cafe", headers=h).json()
    assert d["kpis"][0]["value"] == exp
    assert client.get("/api/overview?segment=Factory", headers=h).status_code == 400     # org-b's segment is unknown here


def test_activity_feed_is_scoped(client, login, demo_db):
    con = rawdb.connect(demo_db)
    mine = {r[0] for r in con.execute("SELECT account_number FROM assignments WHERE user_id='u-chen'")}
    d = client.get("/api/activity?days=365&size=100", headers=login("u-chen", "org-a")).json()
    assert d["scope"] == "assigned" and d["items"] and {i["account_number"] for i in d["items"]} <= mine
    d = client.get("/api/activity?type=case&days=90", headers=login("u-ben", "org-a")).json()
    assert d["items"] and all(i["kind"] == "case" and i["day"] >= d["since"] for i in d["items"])
    assert all(i["day"] >= j["day"] for i, j in zip(d["items"], d["items"][1:]))          # newest first
    assert client.get("/api/activity", headers=login("u-devi", "org-a")).status_code == 403   # analyst: aggregates only
    assert client.get("/api/activity?type=hack", headers=login("u-ben", "org-a")).status_code == 400


def test_insights_list_has_evidence_and_versions(client, login):
    d = client.get("/api/insights", headers=login("u-ben", "org-a")).json()
    assert d["items"]
    for i in d["items"]:
        assert i["description"] and i["model_version"] and i["intent_conf"] is not None
        assert i["sentiment"] == "negative" or i["intent"] == "cancel_threat"
    agent = client.get("/api/insights?kind=all", headers=login("u-hana", "org-b")).json()
    assert all(i["account_number"].startswith("B") for i in agent["items"])


def test_themes_rules():
    assert themes.of("The driver left the boxes outside in the rain") == ["Delivery"]
    assert "Leaving / cancelling" in themes.of("We will move to another supplier next month")
    assert themes.of("Thank you!") == []


def test_org_admin_manages_members_and_it_takes_effect(client, login, demo_db):
    admin = login("u-aisha", "org-a")
    devi = login("u-devi", "org-a")
    assert client.get("/api/overview", headers=devi).status_code == 200
    r = client.put("/api/members/u-devi", headers=admin, json={"status": "inactive"})
    assert r.status_code == 200
    assert client.get("/api/overview", headers=devi).status_code == 403                  # immediately, same token
    client.put("/api/members/u-devi", headers=admin, json={"status": "active"})
    assert client.get("/api/overview", headers=devi).status_code == 200
    assert client.put("/api/members/u-farid", headers=admin, json={"status": "inactive"}).status_code == 403
    assert client.put("/api/members/u-aisha", headers=admin, json={"role": "analyst"}).status_code == 400
    assert client.put("/api/members/u-devi", headers=admin, json={"role": "platform_admin"}).status_code == 400
    assert client.put("/api/members/u-gina", headers=admin, json={"status": "inactive"}).status_code == 404   # other org's user
    assert client.put("/api/members/u-devi", headers=login("u-ben", "org-a"), json={"role": "org_admin"}).status_code == 403
    con = rawdb.connect(demo_db)
    assert con.execute("SELECT COUNT(*) FROM audit_events WHERE action='admin_change_member'").fetchone()[0] >= 2


def test_security_alerts_fire(client, login):
    ev = login("u-evan", "org-a")
    for _ in range(3):
        client.get("/api/audit", headers=ev)
    d = client.get("/api/security", headers=login("u-aisha", "org-a")).json()
    assert any("u-evan" in a["text"] and "denied" in a["text"] for a in d["alerts"])
    assert any(x["actor"] == "u-evan" for x in d["denied"])


def test_freshness_reports_last_success_and_failures(client, login):
    h = login("u-farid", "org-a")
    client.post("/api/integrations/sync", headers=h, json={"simulate": "bad_secret"})
    f = client.get("/api/integrations", headers=h).json()["freshness"]
    assert f["last_run"]["status"] == "failed" and f["failed_or_partial_30d"] >= 1
    assert f["last_success"] and f["stale"] is False                                     # an earlier sync succeeded
    o = client.get("/api/overview", headers=login("u-ben", "org-a")).json()["freshness"]
    assert o["last_run"]["status"] == "failed"


def test_overview_charts_reconcile_with_raw_data(client, login, demo_db):
    """Date range, new vs returning customers and churn bands, recomputed in plain Python from the raw tables."""
    con = rawdb.connect(demo_db)
    h = login("u-ben", "org-a")
    orders = con.execute("SELECT account_number, order_date FROM orders WHERE org_id='org-a'").fetchall()
    first = {}
    for n, d in orders:
        first[n] = min(first.get(n, d), d)
    for months, start in ((3, "2026-10"), (6, "2026-07"), (12, "2026-01"), (24, "2025-01")):
        d = client.get(f"/api/overview?months={months}", headers=h).json()
        assert d["range_start"] == start and d["months"] == months
        assert d["monthly_sales"][0]["month"] >= start and len(d["monthly_sales"]) <= months
        growth = {g["month"]: g for g in d["customer_growth"]}
        for m in {o[1][:7] for o in orders if o[1][:7] >= start}:
            buyers = {n for n, dt in orders if dt[:7] == m}
            new = sum(1 for n in buyers if first[n][:7] == m)
            assert (growth[m]["new"], growth[m]["returning"]) == (new, len(buyers) - new), m
    bands = dict(con.execute("SELECT band, COUNT(*) FROM churn_scores WHERE org_id='org-a' GROUP BY band").fetchall())
    dist = {x["band"]: x["customers"] for x in d["churn_distribution"]}
    assert dist == {b: bands.get(b, 0) for b in ("low", "medium", "high", "inactive")}
    cafe = client.get("/api/overview?months=6&segment=Cafe", headers=h).json()
    cafe_accts = {r[0] for r in con.execute("SELECT account_number FROM accounts WHERE org_id='org-a' AND segment='Cafe'")}
    assert sum(g["new"] + g["returning"] for g in cafe["customer_growth"]) == len(
        {(n, dt[:7]) for n, dt in orders if n in cafe_accts and dt[:7] >= "2026-07"})
    assert sum(x["customers"] for x in cafe["churn_distribution"]) == con.execute(
        "SELECT COUNT(*) FROM churn_scores WHERE org_id='org-a' AND account_number IN (SELECT account_number FROM accounts "
        "WHERE org_id='org-a' AND segment='Cafe')").fetchone()[0]
    assert client.get("/api/overview?months=5", headers=h).status_code == 400
