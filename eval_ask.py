"""Measure how well the question reader picks the right question type, and write reports/ask_eval.json.

python eval_ask.py   keyword rules + local model (needs Ollama with gemma3:1b)

The questions below were written by hand to be phrased differently from the example questions in the app,
so this is not a test of memorised wording. Each has one expected type. Filters and numbers are not
measured here because code produces them (tests/test_ask.py checks those against the raw tables).
"""
import json
import time
from pathlib import Path

from c360 import ask

ROOT = Path(__file__).resolve().parent
DEV = [  # used while choosing the prompt and the model (so its score is optimistic)
    ("How much did we sell last month?", "sales_total"),
    ("What's our revenue for the past 30 days?", "sales_total"),
    ("Total turnover this year please", "sales_total"),
    ("How much money came in from retail shops this quarter?", "sales_total"),
    ("Give me the sales figure for office clients", "sales_total"),
    ("Which clients spend the most with us?", "top_customers"),
    ("List our 10 biggest accounts", "top_customers"),
    ("Who bought the most in the last 6 months?", "top_customers"),
    ("Best customers in the cafe segment", "top_customers"),
    ("Who are the largest restaurant buyers?", "top_customers"),
    ("Break down revenue by segment", "sales_by_segment"),
    ("Which kind of customer is worth the most to us?", "sales_by_segment"),
    ("Compare sales across segments for this year", "sales_by_segment"),
    ("What share of sales does each segment have?", "sales_by_segment"),
    ("Sales per segment last quarter", "sales_by_segment"),
    ("Who is likely to stop ordering?", "churn_customers"),
    ("Show customers we might lose", "churn_customers"),
    ("Which office customers are at risk?", "churn_customers"),
    ("List the high churn accounts", "churn_customers"),
    ("Which clients have gone quiet and stopped buying?", "churn_customers"),
    ("How many clients do we have in total?", "customer_count"),
    ("Number of cafe customers", "customer_count"),
    ("Count the inactive customers", "customer_count"),
    ("How many retail accounts are there?", "customer_count"),
    ("How big is our customer base?", "customer_count"),
    ("Are customers happy with us?", "sentiment"),
    ("What do people grumble about in support tickets?", "sentiment"),
    ("How is customer mood in restaurant messages?", "sentiment"),
    ("Main reasons for negative feedback this month", "sentiment"),
    ("Is sentiment getting worse?", "sentiment"),
    ("Which tickets are still unresolved?", "open_cases"),
    ("Show support cases waiting more than a week", "open_cases"),
    ("Any open complaints older than 30 days?", "open_cases"),
    ("What cases has nobody closed yet?", "open_cases"),
    ("Pending support requests from cafes", "open_cases"),
]
HOLDOUT = [  # written after the prompt and model were fixed, run once: this is the honest number
    ("What did we invoice in total over the last two months?", "sales_total"),
    ("Revenue from workshops this year", "sales_total"),
    ("How much have cafes paid us since January?", "sales_total"),
    ("Who are our three most valuable clients?", "top_customers"),
    ("Rank the office customers by how much they ordered", "top_customers"),
    ("Name the customer with the highest spend", "top_customers"),
    ("Which segment generates the least sales?", "sales_by_segment"),
    ("Show me revenue for each customer type", "sales_by_segment"),
    ("Which segment grew the most?", "sales_by_segment"),
    ("Which accounts are in danger of churning?", "churn_customers"),
    ("Customers that may not reorder soon", "churn_customers"),
    ("Who are the risky restaurant accounts?", "churn_customers"),
    ("How many customers are in the office segment?", "customer_count"),
    ("Total number of accounts we serve", "customer_count"),
    ("What is the general tone of customer messages?", "sentiment"),
    ("Top complaint topics in the last 90 days", "sentiment"),
    ("Are retail customers unhappy?", "sentiment"),
    ("How many cases are still waiting for an answer?", "open_cases"),
    ("Old support tickets that are not resolved", "open_cases"),
    ("Show unresolved issues for cafe customers", "open_cases"),
]


def score(cases):
    res = []
    for q, exp in cases:
        ai, err = ask.ai_intent(q)
        kw = ask.keyword_intent(q)
        res.append({"question": q, "expected": exp, "ai": ai, "ai_error": err, "keywords": kw, "app": ai or kw})
    acc = {f"{k}_accuracy": round(sum(r[k] == r["expected"] for r in res) / len(res), 3) for k in ("ai", "keywords", "app")}
    return {"n": len(res), **acc, "ai_failures": sum(r["ai"] is None for r in res), "results": res}


def main():
    t0 = time.perf_counter()
    out = {"model": ask.VERSION, "dev": score(DEV), "holdout": score(HOLDOUT)}
    out["seconds_per_question"] = round((time.perf_counter() - t0) / (len(DEV) + len(HOLDOUT)), 2)
    (ROOT / "reports" / "ask_eval.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    for part in ("dev", "holdout"):
        print(part, {k: v for k, v in out[part].items() if k != "results"})
        for r in out[part]["results"]:
            if r["app"] != r["expected"]:
                print("  WRONG:", r["question"], "| expected", r["expected"], "| ai", r["ai"], "| keywords", r["keywords"])
    print("seconds per question", out["seconds_per_question"])

if __name__ == "__main__":
    main()
