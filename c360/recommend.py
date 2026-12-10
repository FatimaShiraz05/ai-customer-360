"""Suggested next steps. Written by plain rules from the signals, each with its evidence records.
They are suggestions only: a person accepts, dismisses or routes them; nothing is sent to customers."""
import json
from datetime import date


def build(con, org_id, as_of):
    rows = []
    for s in con.execute("""SELECT s.account_number, s.band, s.signals, a.crm_id, a.name FROM churn_scores s
                            JOIN accounts a ON a.org_id=s.org_id AND a.account_number=s.account_number
                            WHERE s.org_id=? AND s.band IN ('high','medium') ORDER BY s.probability DESC""", (org_id,)):
        f = json.loads(s["signals"])["features"]
        cases = con.execute("""SELECT c.case_number, c.opened, c.status, n.intent FROM cases c
                               LEFT JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
                               WHERE c.org_id=? AND c.account_crm_id=? ORDER BY c.opened DESC""", (org_id, s["crm_id"])).fetchall()
        last_order = con.execute("SELECT order_id, order_date FROM orders WHERE org_id=? AND account_number=? ORDER BY order_date DESC LIMIT 1",
                                 (org_id, s["account_number"])).fetchone()
        recs = []
        for c in cases:
            age = (as_of - date.fromisoformat(c["opened"])).days
            if c["status"] == "open" and age > 7:
                recs.append((f"Resolve open case {c['case_number']} (open {age} days) and confirm with the customer",
                             "A problem left open for more than a week is one of the churn signals", [f"case:{c['case_number']}"]))
                break
        for c in cases:
            if c["intent"] == "cancel_threat" and (as_of - date.fromisoformat(c["opened"])).days <= 90:
                recs.append((f"Call the customer about case {c['case_number']} ({c['opened']}): the message talks about leaving or cancelling",
                             "Messages about leaving were classified as cancel_threat by the NLP model", [f"case:{c['case_number']}"]))
                break
        if f and f["quiet_ratio"] >= 2 and last_order:
            recs.append((f"Check in with the customer: no order for {f['days_since_last']} days (usually every {f['usual_gap']:g})",
                         "Ordering much later than usual", [f"order:{last_order['order_id']}"]))
        if f and f["spend_ratio"] <= 0.75 and last_order:
            recs.append(("Review prices and offers with the customer: spend has dropped",
                         f"Spend in the last 90 days is {round(f['spend_ratio'] * 100)}% of the 90 days before", [f"order:{last_order['order_id']}"]))
        for i, (text, why, ev) in enumerate(recs[:3]):
            rows.append((f"{org_id}:{s['account_number']}:{i}", org_id, s["account_number"], text, why, json.dumps(ev), "open",
                         None, None, as_of.isoformat()))
    with con:
        con.execute("DELETE FROM recommendations WHERE org_id=? AND status='open'", (org_id,))
        con.executemany("INSERT OR IGNORE INTO recommendations VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    return len(rows)
