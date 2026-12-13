"""Answer a plain-English question about the customer data.

Who does what (same rule as the rest of the app: the AI reads and writes, code does the maths and the checks):
  * the AI only reads the question and picks WHICH of a fixed list of questions it is (the "intent");
  * code pulls the exact filters out of the text (segment, risk level, period, how many), validates
    everything, runs the SQL and writes the answer sentence from a template. No number comes from the AI;
  * if the AI is down or answers something not on the list, keyword rules pick the intent instead,
    and the answer says so.
"""
import json
import os
import re
from datetime import timedelta

import requests

from c360 import themes

MODEL = os.environ.get("C360_ASK_MODEL", "qwen2.5-coder:1.5b")
VERSION = f"{MODEL}-ask-v2"

INTENTS = {
    "sales_total": "total sales (revenue) in a period",
    "top_customers": "the customers who bought the most",
    "sales_by_segment": "sales split by customer segment",
    "churn_customers": "customers at risk of leaving (churn)",
    "customer_count": "how many customers there are",
    "sentiment": "how customers feel in support messages (negative, neutral, positive) and what they complain about",
    "open_cases": "support cases that are still open",
}
EXAMPLES = [
    "What were total sales in the last 90 days?",
    "Who are our top 5 customers this year?",
    "Which segment brings in the most revenue?",
    "Which cafe customers might leave us?",
    "How many restaurant customers do we have?",
    "What are customers complaining about lately?",
    "Which cases have been open for more than 14 days?",
]
BANDS = ("high", "medium", "low", "inactive")

PROMPT = """Classify a question about a company's customers. Pick exactly one category.

Categories and an example of each:
{cats}

Question: "{q}"
Answer with JSON only: {{"intent": "<category>"}}"""


# ------------------------------------------------------------------ reading the question
def _days(q):
    """Period in days from words in the question (default 90)."""
    m = re.search(r"(\d{1,3})\s*(day|week|month|year)s?", q)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return max(1, min(730, n * {"day": 1, "week": 7, "month": 30, "year": 365}[unit]))
    for words, d in ((r"\btoday\b", 1), (r"\b(this|last|past) week\b", 7), (r"\b(this|last|past) month\b", 30),
                     (r"\bquarter\b", 90), (r"\bhalf[- ]year\b", 180), (r"\b(this|last|past) year\b|\bannual", 365)):
        if re.search(words, q):
            return d
    return None


def filters(question, segments):
    """Exact filters taken from the text by code (never by the AI)."""
    q = question.lower()
    seg = next((s for s in segments if re.search(rf"\b{re.escape(s.lower())}s?\b", q)), None)
    band = next((b for b in BANDS if re.search(rf"\b{b}\b", q)), None)
    lim = re.search(r"\btop\s+(\d{1,2})\b|\b(\d{1,2})\s+(?:biggest|largest|best|top)\b", q)
    return {"segment": seg, "band": band, "days": _days(q), "limit": max(1, min(20, int(next(g for g in lim.groups() if g)))) if lim else None}


RULES = [  # keyword fallback, first match wins
    ("sales_by_segment", r"\b(by|per|each|which|compare\w*|across)\b.*\bsegments?\b|\bsegments?\b.*\b(sales|revenue|most|best)\b"),
    ("top_customers", r"\btop\b|\b(best|biggest|largest)\b.*\bcustomers?\b|\bwho\b.*\b(buy|bought|spend|spent)s?\b.*\bmost\b"),
    ("customer_count", r"\bhow many\b.*\bcustomers?\b|\bnumber of customers\b|\bcount\b.*\bcustomers?\b"),
    ("open_cases", r"\bopen\b.*\b(cases?|tickets?)\b|\b(cases?|tickets?)\b.*\b(open|unresolved|pending)\b|\bunresolved\b"),
    ("churn_customers", r"\bchurn|\bleav(e|ing)\b|\b(at )?risk\b|\blos(e|ing)\b|\bstop(ped)? (buying|ordering)\b|\binactive\b"),
    ("sentiment", r"\bsentiment|\bcomplain|\bnegative\b|\bpositive\b|\bunhappy\b|\bhappy\b|\bfeel\b|\bfeedback\b|\bangry\b"),
    ("sales_total", r"\bsales\b|\brevenue\b|\bsold\b|\bturnover\b|\bhow much\b|\bearn"),
]


def keyword_intent(question):
    q = question.lower()
    return next((name for name, rx in RULES if re.search(rx, q)), None)


def ai_intent(question, ask=None):
    """Returns (intent or None, error or None). The model only picks a label; anything off the list is rejected."""
    cats = "\n".join(f'- {k}: {v}. Example: "{e}"' for (k, v), e in zip(INTENTS.items(), EXAMPLES))
    try:
        raw = (ask or _ask)(PROMPT.format(cats=cats, q=question.replace('"', "'")))
    except requests.RequestException as e:
        return None, f"AI service unavailable ({type(e).__name__})"
    try:
        got = json.loads(raw).get("intent")
    except (ValueError, AttributeError):
        return None, "AI reply was not valid JSON"
    if got not in INTENTS:
        return None, f"AI picked an unknown category ({str(got)[:40]})"
    return got, None


def _ask(prompt):
    r = requests.post("http://127.0.0.1:11434/api/generate", timeout=30,
                      json={"model": MODEL, "prompt": prompt, "stream": False, "format": "json",
                            "options": {"temperature": 0, "seed": 1}})
    r.raise_for_status()
    return r.json()["response"]


# ------------------------------------------------------------------ answering (code only)
def _scope(allowed, col="a.account_number"):
    if allowed is None:
        return "", []
    return f" AND {col} IN ({','.join('?' * len(allowed))})", sorted(allowed)


def _rm(sen):
    return f"RM {round(sen / 100):,}"


def answer(con, org_id, allowed, as_of, intent, f):
    seg, band = f["segment"], f["band"]
    days = f["days"] or (7 if intent == "open_cases" else 90)
    limit = f["limit"] or (5 if intent == "top_customers" else 10)
    since = (as_of - timedelta(days=days - 1)).isoformat()
    sc, sa = _scope(allowed)
    so, soa = _scope(allowed, "o.account_number")          # orders: keep orders of customers since deleted in the CRM
    segq, sega = (" AND a.segment=?", [seg]) if seg else ("", [])
    who = f"{seg} customers" if seg else "customers"
    window = f"{since} to {as_of.isoformat()}"
    q = lambda sql, *a: [list(r) for r in con.execute(sql, a)]  # noqa: E731

    if intent == "sales_total":
        (sen, n_ord, n_cust), = q(f"""SELECT COALESCE(SUM(o.amount_sen),0), COUNT(*), COUNT(DISTINCT o.account_number)
            FROM orders o LEFT JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
            WHERE o.org_id=? AND o.order_date BETWEEN ? AND ?{segq}{so}""", org_id, since, as_of.isoformat(), *sega, *soa)
        return {"text": f"Sales from {who} in the last {days} days: {_rm(sen)} from {n_ord} orders by {n_cust} customers.",
                "head": ["Sales", "Orders", "Buying customers"], "rows": [[_rm(sen), n_ord, n_cust]], "window": window,
                "definition": "Sum of order amounts with an order date in the window."}
    if intent == "top_customers":
        r = q(f"""SELECT a.account_number, a.name, a.segment, SUM(o.amount_sen), COUNT(*)
            FROM orders o JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
            WHERE o.org_id=? AND o.order_date BETWEEN ? AND ?{segq}{sc}
            GROUP BY a.account_number, a.name, a.segment ORDER BY 4 DESC LIMIT ?""", org_id, since, as_of.isoformat(), *sega, *sa, limit)
        text = (f"Top {len(r)} {who} by sales in the last {days} days: " + ", ".join(f"{x[1]} ({_rm(x[3])})" for x in r[:3])
                + ("…" if len(r) > 3 else ".")) if r else f"No {who} ordered in the last {days} days."
        return {"text": text, "head": ["Customer", "Segment", "Sales", "Orders"],
                "rows": [[{"name": x[1], "n": x[0]}, x[2], _rm(x[3]), x[4]] for x in r], "window": window,
                "definition": "Customers ranked by the sum of their order amounts in the window."}
    if intent == "sales_by_segment":
        r = q(f"""SELECT COALESCE(a.segment, '(none)'), SUM(o.amount_sen), COUNT(DISTINCT o.account_number)
            FROM orders o LEFT JOIN accounts a ON a.org_id=o.org_id AND a.account_number=o.account_number
            WHERE o.org_id=? AND o.order_date BETWEEN ? AND ?{so} GROUP BY 1 ORDER BY 2 DESC""",
              org_id, since, as_of.isoformat(), *soa)
        total = sum(x[1] for x in r) or 1
        text = (f"In the last {days} days {r[0][0]} brought in the most: {_rm(r[0][1])} ({r[0][1] / total:.0%} of sales)."
                if r else f"No sales in the last {days} days.")
        return {"text": text, "head": ["Segment", "Sales", "Share", "Buying customers"],
                "rows": [[x[0], _rm(x[1]), f"{x[1] / total:.0%}", x[2]] for x in r], "window": window,
                "definition": "Order amounts in the window, grouped by the customer's segment."}
    if intent in ("churn_customers", "customer_count"):
        b = band or ("high" if intent == "churn_customers" else None)
        bq, ba = (" AND s.band=?", [b]) if b else ("", [])
        r = q(f"""SELECT a.account_number, a.name, a.segment, s.band, s.probability FROM accounts a
            LEFT JOIN churn_scores s ON s.org_id=a.org_id AND s.account_number=a.account_number
            WHERE a.org_id=?{segq}{bq}{sc} ORDER BY COALESCE(s.probability,-1) DESC""", org_id, *sega, *ba, *sa)
        label = f"{b}-risk {who}" if b and b != "inactive" else (f"inactive {who}" if b else who)
        if intent == "customer_count":
            text = f"There are {len(r)} {label}."
        else:
            text = ((f"{len(r)} {label}" if r else f"No {label} right now") + (": " + ", ".join(x[1] for x in r[:3]) + ("…" if len(r) > 3 else ".") if r else ".")
                    + " The risk is a model estimate of no order in the next 90 days, not a certainty.")
        return {"text": text, "head": ["Customer", "Segment", "Churn band", "Estimate"],
                "rows": [[{"name": x[1], "n": x[0]}, x[2], x[3] or "–", f"{x[4]:.0%}" if x[4] is not None else "–"] for x in r[:limit]],
                "more": max(0, len(r) - limit), "window": f"churn scores as of {as_of.isoformat()}",
                "definition": "Customers counted from the account list; band from the latest churn model run."}
    if intent == "sentiment":
        r = q(f"""SELECT n.sentiment, k.description FROM cases k JOIN case_nlp n ON n.org_id=k.org_id AND n.case_crm_id=k.crm_id
            JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
            WHERE k.org_id=? AND k.opened BETWEEN ? AND ?{segq}{sc}""", org_id, since, as_of.isoformat(), *sega, *sa)
        counts = {s: sum(1 for x in r if x[0] == s) for s in ("negative", "neutral", "positive")}
        th = themes.count([x[1] for x in r if x[0] == "negative"])
        top = ", ".join(f"{k} ({v})" for k, v in list(th.items())[:3])
        text = (f"{len(r)} support messages from {who} in the last {days} days: {counts['negative']} negative, "
                f"{counts['neutral']} neutral, {counts['positive']} positive."
                + (f" Negative messages are mostly about {top}." if top else ""))
        return {"text": text, "head": ["Sentiment / theme", "Messages"],
                "rows": [[k, v] for k, v in counts.items()] + [[f"theme: {k}", v] for k, v in th.items()], "window": window,
                "definition": "Sentiment from the classification model; themes from keyword rules (code)."}
    if intent == "open_cases":
        before = (as_of - timedelta(days=days)).isoformat()
        r = q(f"""SELECT k.case_number, a.account_number, a.name, k.opened, k.title FROM cases k
            JOIN accounts a ON a.org_id=k.org_id AND a.crm_id=k.account_crm_id
            WHERE k.org_id=? AND k.status='open' AND k.opened <= ?{segq}{sc} ORDER BY k.opened""", org_id, before, *sega, *sa)
        text = f"{len(r)} support cases from {who} have been open for more than {days} days." + (
            f" The oldest is {r[0][0]} ({r[0][2]}, opened {r[0][3]})." if r else "")
        return {"text": text, "head": ["Case", "Customer", "Opened", "Title"],
                "rows": [[x[0], {"name": x[2], "n": x[1]}, x[3], x[4]] for x in r[:limit]], "more": max(0, len(r) - limit),
                "window": f"opened on or before {before}", "definition": "Cases not resolved, opened more than N days before the data date."}
    raise ValueError(intent)


def run(con, org_id, allowed, as_of, question, segments, ask=None, use_ai=True, intent=None):
    """intent given = the user corrected how the question was read (it must be on the list)."""
    question = " ".join(question.split())[:300]
    f = filters(question, segments)
    if intent is not None and intent not in INTENTS:
        raise ValueError("unknown intent")
    how, err = ("you" if intent else None), None
    if use_ai and not intent:
        intent, err = ai_intent(question, ask)
        how = "ai" if intent else None
    if not intent and how != "you":
        intent = keyword_intent(question)
        how = "keywords" if intent else None
    base = {"question": question, "filters": f, "read_by": how, "ai_error": err,
            "model_version": VERSION if how == "ai" else "keyword-rules", "intents": INTENTS, "examples": EXAMPLES}
    if not intent:
        return {**base, "intent": None, "text": "I could not tell what you are asking. Try one of the example questions."}
    return {**base, "intent": intent, "intent_label": INTENTS[intent], **answer(con, org_id, allowed, as_of, intent, f)}
