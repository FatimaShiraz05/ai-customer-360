"""Sales analytics, report downloads and notifications, checked against the raw tables."""
import csv
import io
from datetime import date, timedelta
import rawdb  # noqa: E402

AS_OF = date(2026, 12, 10)


def test_sales_numbers_match_raw_orders(client, login, demo_db):
    con = rawdb.connect(demo_db)
    h = login("u-ben", "org-a")
    d = client.get("/api/sales?months=6", headers=h).json()
    rows = con.execute("""SELECT o.order_date, o.amount_sen, o.account_number, COALESCE(a.segment, '(none)'), COALESCE(a.region, '(unknown)')
        FROM orders o LEFT JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number WHERE o.org_id='org-a'""").fetchall()
    assert len(rows) == con.execute("SELECT COUNT(*) FROM orders WHERE org_id='org-a'").fetchone()[0]   # no order dropped
    cur = [r for r in rows if "2026-07-01" <= r[0] <= AS_OF.isoformat()]
    prev = [r for r in rows if "2026-01-01" <= r[0] <= "2026-06-10"]          # same 162 days, one period earlier
    assert d["range_start"] == "2026-07" and d["totals"]["previous"]["from"] == "2026-01-01" and d["totals"]["previous"]["to"] == "2026-06-10"
    assert d["totals"]["sales_rm"] == round(sum(r[1] for r in cur) / 100) and d["totals"]["orders"] == len(cur)
    assert d["totals"]["previous"]["sales_rm"] == round(sum(r[1] for r in prev) / 100)
    assert d["totals"]["customers"] == len({r[2] for r in cur})
    for m in d["monthly"]:
        mine = [r for r in cur if r[0][:7] == m["month"]]
        assert m["orders"] == len(mine) and abs(m["total"] - sum(r[1] for r in mine) / 100) <= 1
    reg = {}
    for r in cur:
        reg[r[4]] = reg.get(r[4], 0) + r[1]
    assert {x["name"]: x["sales_rm"] for x in d["by_region"]} == {k: round(v / 100) for k, v in reg.items()}
    assert d["top_customers"][0]["sales_rm"] >= d["top_customers"][-1]["sales_rm"]
    cafe = client.get("/api/sales?months=6&segment=Cafe", headers=h).json()
    assert cafe["series"] == ["Cafe"] and cafe["totals"]["sales_rm"] == round(sum(r[1] for r in cur if r[3] == "Cafe") / 100)


def test_sales_access(client, login):
    ex = client.get("/api/sales", headers=login("u-evan", "org-a")).json()
    assert ex["top_customers"] is None                          # executives see totals, not customer names
    assert client.get("/api/sales", headers=login("u-chen", "org-a")).status_code == 403
    assert client.get("/api/sales?months=7", headers=login("u-ben", "org-a")).status_code == 400


def test_report_downloads_are_permissioned_and_audited(client, login, demo_db):
    con = rawdb.connect(demo_db)
    h = login("u-ben", "org-a")
    r = client.get("/api/export/report/sales.csv", headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["month", "segment", "orders", "sales_rm"]
    exp = con.execute("SELECT COUNT(*) FROM orders WHERE org_id='org-a' AND substr(order_date,1,7) >= '2025-01'").fetchone()[0]
    assert sum(int(x[2]) for x in rows[1:]) == exp
    churn = list(csv.reader(io.StringIO(client.get("/api/export/report/churn_customers.csv", headers=h).text)))
    assert len(churn) - 1 == con.execute("SELECT COUNT(*) FROM accounts WHERE org_id='org-a'").fetchone()[0]
    devi = login("u-devi", "org-a")                                     # analyst: aggregates yes, customer rows no
    assert client.get("/api/export/report/sentiment.csv", headers=devi).status_code == 200
    assert client.get("/api/export/report/churn_customers.csv", headers=devi).status_code == 403
    assert client.get("/api/export/report/nope.csv", headers=h).status_code == 404
    n = con.execute("SELECT COUNT(*) FROM audit_events WHERE action='export_report' AND actor='u-ben'").fetchone()[0]
    assert n >= 2
    sec = client.get("/api/security", headers=login("u-aisha", "org-a")).json()      # admins see report downloads too
    assert any(e["actor"] == "u-ben" and e["n"] >= 2 for e in sec["exports"])
    listed = {x["id"]: x["allowed"] for x in client.get("/api/reports", headers=devi).json()["reports"]}
    assert listed == {"segments": True, "sales": True, "sentiment": True, "churn_customers": False}


def test_notifications_follow_role_and_data(client, login, demo_db):
    con = rawdb.connect(demo_db)
    ben = {x["id"]: x for x in client.get("/api/notifications", headers=login("u-ben", "org-a")).json()["items"]}
    high = con.execute("SELECT COUNT(*) FROM churn_scores WHERE org_id='org-a' AND band='high'").fetchone()[0]
    assert ben["high_risk"]["count"] == high
    old = con.execute("SELECT COUNT(*) FROM cases WHERE org_id='org-a' AND status='open' AND opened <= ?",
                      ((AS_OF - timedelta(days=7)).isoformat(),)).fetchone()[0]
    assert ben["old_cases"]["count"] == old
    evan = {x["id"] for x in client.get("/api/notifications", headers=login("u-evan", "org-a")).json()["items"]}
    assert not evan & {"high_risk", "cancel_threats", "old_cases", "open_recs"}      # no customer-level alerts
    mine = {r[0] for r in con.execute("SELECT account_number FROM assignments WHERE user_id='u-chen'")}
    chen = {x["id"]: x for x in client.get("/api/notifications", headers=login("u-chen", "org-a")).json()["items"]}
    recs = sum(1 for (n,) in con.execute("SELECT account_number FROM recommendations WHERE org_id='org-a' AND status='open'") if n in mine)
    assert chen.get("open_recs", {"count": 0})["count"] == recs
