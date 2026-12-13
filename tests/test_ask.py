"""Plain-English questions: the AI only picks the question type; filters and every number come from code."""
import json
from datetime import date, timedelta

import pytest
import requests

from c360 import ask
import rawdb  # noqa: E402

AS_OF = date(2026, 12, 10)
SEGS = ["Cafe", "Office", "Restaurant", "Retail"]


@pytest.fixture(autouse=True)
def no_ai(monkeypatch, client):
    # depends on `client` so the app is imported only after conftest points it at the throwaway test database
    import app
    monkeypatch.setattr(app, "ASK_AI", False)              # tests never need the local model


def test_filters_come_from_the_text():
    f = ask.filters("Who are the top 3 cafe customers in the last 6 months?", SEGS)
    assert f == {"segment": "Cafe", "band": None, "days": 180, "limit": 3}
    assert ask.filters("high risk restaurants this year", SEGS)["band"] == "high"
    assert ask.filters("high risk restaurants this year", SEGS)["segment"] == "Restaurant"
    assert ask.filters("sales last quarter", SEGS)["days"] == 90
    assert ask.filters("sales", SEGS) == {"segment": None, "band": None, "days": None, "limit": None}


def test_ai_label_is_checked_and_bad_replies_fall_back_to_keywords():
    assert ask.ai_intent("q", ask=lambda p: json.dumps({"intent": "top_customers"})) == ("top_customers", None)
    assert ask.ai_intent("q", ask=lambda p: '{"intent": "delete_everything"}')[0] is None
    assert ask.ai_intent("q", ask=lambda p: "not json")[0] is None

    def down(p):
        raise requests.ConnectionError()
    assert ask.ai_intent("q", ask=down) == (None, "AI service unavailable (ConnectionError)")


@pytest.mark.parametrize("q,intent", [
    ("What were total sales in the last 90 days?", "sales_total"),
    ("Who are our top 5 customers this year?", "top_customers"),
    ("Which segment brings in the most revenue?", "sales_by_segment"),
    ("Which cafe customers might leave us?", "churn_customers"),
    ("How many restaurant customers do we have?", "customer_count"),
    ("What are customers complaining about lately?", "sentiment"),
    ("Which cases have been open for more than 14 days?", "open_cases"),
])
def test_keyword_rules_cover_the_examples(q, intent):
    assert ask.keyword_intent(q) == intent


def test_answers_match_raw_tables(client, login, demo_db):
    con = rawdb.connect(demo_db)
    h = login("u-ben", "org-a")
    since = (AS_OF - timedelta(days=89)).isoformat()
    go = lambda q: client.post("/api/ask", json={"question": q}, headers=h).json()  # noqa: E731

    d = go("What were total sales from cafe customers in the last 90 days?")
    assert d["intent"] == "sales_total" and d["read_by"] == "keywords" and d["filters"]["segment"] == "Cafe"
    sen, n = con.execute("""SELECT SUM(o.amount_sen), COUNT(*) FROM orders o JOIN accounts a ON a.org_id=o.org_id
        AND a.account_number=o.account_number WHERE o.org_id='org-a' AND a.segment='Cafe' AND o.order_date BETWEEN ? AND ?""",
                         (since, AS_OF.isoformat())).fetchone()
    assert f"RM {round(sen / 100):,}" in d["text"] and f"{n} orders" in d["text"]

    d = go("top 3 customers in the last 365 days")
    exp = con.execute("""SELECT account_number FROM orders WHERE org_id='org-a' AND order_date BETWEEN ? AND ?
        GROUP BY account_number ORDER BY SUM(amount_sen) DESC LIMIT 3""", ((AS_OF - timedelta(days=364)).isoformat(), AS_OF.isoformat())).fetchall()
    assert [r[0]["n"] for r in d["rows"]] == [e[0] for e in exp]

    d = go("How many high risk customers are there?")
    high = con.execute("SELECT COUNT(*) FROM churn_scores WHERE org_id='org-a' AND band='high'").fetchone()[0]
    assert d["intent"] == "customer_count" and d["text"] == f"There are {high} high-risk customers."

    d = go("What are customers complaining about?")
    neg = con.execute("""SELECT COUNT(*) FROM cases k JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
        WHERE k.org_id='org-a' AND n.sentiment='negative' AND k.opened BETWEEN ? AND ?""", (since, AS_OF.isoformat())).fetchone()[0]
    assert f"{neg} negative" in d["text"]

    d = go("open cases older than 14 days")
    n = con.execute("SELECT COUNT(*) FROM cases WHERE org_id='org-a' AND status='open' AND opened <= ?",
                    ((AS_OF - timedelta(days=14)).isoformat(),)).fetchone()[0]
    assert d["text"].startswith(f"{n} support cases")

    fixed = client.post("/api/ask", json={"question": "Which kind of customer is worth the most?", "intent": "sales_by_segment"},
                        headers=h).json()
    assert fixed["read_by"] == "you" and fixed["intent"] == "sales_by_segment"
    assert client.post("/api/ask", json={"question": "sales", "intent": "drop_table"}, headers=h).status_code == 400

    d = go("tell me a joke")
    assert d["intent"] is None and d["examples"]


def test_ask_respects_access(client, login, demo_db):
    con = rawdb.connect(demo_db)
    mine = {r[0] for r in con.execute("SELECT account_number FROM assignments WHERE user_id='u-chen'")}
    d = client.post("/api/ask", json={"question": "top 20 customers this year"}, headers=login("u-chen", "org-a")).json()
    assert d["scope"] == "assigned" and {r[0]["n"] for r in d["rows"]} <= mine
    assert client.post("/api/ask", json={"question": "total sales"}, headers=login("u-devi", "org-a")).status_code == 403
    assert client.post("/api/ask", json={"question": "x" * 301}, headers=login("u-ben", "org-a")).status_code == 422


def test_feedback_counts_match_raw_tables(client, login, demo_db):
    con = rawdb.connect(demo_db)
    d = client.get("/api/feedback?months=12", headers=login("u-ben", "org-a")).json()
    raw = dict(con.execute("""SELECT n.sentiment, COUNT(*) FROM cases k JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
        WHERE k.org_id='org-a' AND k.opened BETWEEN '2026-01-01' AND ? GROUP BY 1""", (AS_OF.isoformat(),)).fetchall())
    assert d["sentiment"] == {s: raw.get(s, 0) for s in ("negative", "neutral", "positive")}
    assert sum(m["negative"] + m["neutral"] + m["positive"] for m in d["monthly"]) == d["total"]
    assert sum(s["negative"] for s in d["by_segment"]) == d["sentiment"]["negative"]
    cafe = client.get("/api/feedback?months=12&segment=Cafe", headers=login("u-ben", "org-a")).json()
    cafe_row = next(s for s in d["by_segment"] if s["segment"] == "Cafe")
    assert cafe["total"] == cafe_row["negative"] + cafe_row["neutral"] + cafe_row["positive"]
    assert client.get("/api/feedback?months=5", headers=login("u-ben", "org-a")).status_code == 400
