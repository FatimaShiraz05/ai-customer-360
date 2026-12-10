"""Copy the app's synced data into Snowflake RAW tables (role C360_LOADER), one organization at a time.

Usage: python snowflake_load.py [org_id ...]        (default: every active organization)
Reads config/snowflake.json for the account; signs in as C360_LOADER_SVC with config/snowflake_loader.p8.
Each org is a full refresh inside one transaction: delete that org's rows, insert the current rows, commit.
Only the columns the curated views need are sent: no names, emails, phone numbers or case text.
"""
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from c360.warehouse import load_private_key

ROOT = Path(__file__).resolve().parent

# RAW table -> (SQLite query selecting exactly the RAW columns except LOADED_AT, in order)
TABLES = {
    "ACCOUNTS": ("ORG_ID, ACCOUNT_NUMBER, CRM_ID, SEGMENT, REGION",
                 "SELECT org_id, account_number, crm_id, segment, region FROM accounts WHERE org_id=?"),
    "ORDERS": ("ORG_ID, ORDER_ID, ACCOUNT_NUMBER, ORDER_DATE, AMOUNT_SEN",
               "SELECT org_id, order_id, account_number, substr(order_date,1,10), amount_sen FROM orders WHERE org_id=?"),
    "CASES": ("ORG_ID, CRM_ID, ACCOUNT_CRM_ID, STATUS, OPENED, CSAT",
              "SELECT org_id, crm_id, account_crm_id, status, substr(opened,1,10), csat FROM cases WHERE org_id=?"),
    "CASE_NLP": ("ORG_ID, CASE_CRM_ID, SENTIMENT, MODEL_VERSION",
                 "SELECT org_id, case_crm_id, sentiment, model_version FROM case_nlp WHERE org_id=?"),
    "CHURN_SCORES": ("ORG_ID, ACCOUNT_NUMBER, PROBABILITY, BAND, MODEL_VERSION",
                     "SELECT org_id, account_number, probability, band, model_version FROM churn_scores WHERE org_id=?"),
}


def load_org(src, sf, org_id, now=None):
    """Full refresh of one org's rows. Returns {table: rows}. `sf` is a DB-API connection using qmark params."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    counts = {}
    cur = sf.cursor()
    try:
        cur.execute("BEGIN")
        for table, (cols, query) in TABLES.items():
            data = [tuple(r) + (now,) for r in src.execute(query, (org_id,))]
            cur.execute(f"DELETE FROM C360.RAW.{table} WHERE ORG_ID = ?", [org_id])
            if data:
                marks = ", ".join("?" * (cols.count(",") + 2))
                cur.executemany(f"INSERT INTO C360.RAW.{table} ({cols}, LOADED_AT) VALUES ({marks})", data)
            counts[table] = len(data)
        cur.execute("COMMIT")
    except Exception:
        cur.execute("ROLLBACK")
        raise
    finally:
        cur.close()
    return counts


def connect_loader():
    import snowflake.connector
    cfg = json.loads((ROOT / "config" / "snowflake.json").read_text())
    return snowflake.connector.connect(
        account=os.environ.get("SNOWFLAKE_ACCOUNT", cfg["account"]), user=cfg.get("loader_user", "C360_LOADER_SVC"),
        private_key=load_private_key(cfg.get("loader_key_file", ROOT / "config" / "snowflake_loader.p8")),
        role="C360_LOADER", warehouse=cfg.get("warehouse", "C360_WH"), database="C360", schema="RAW",
        paramstyle="qmark", session_parameters={"QUERY_TAG": "c360-loader"}, application="ai-customer-360")


def main(argv):
    src = sqlite3.connect(os.environ.get("C360_DB", str(ROOT / "data" / "c360.db")))
    orgs = argv or [r[0] for r in src.execute("SELECT org_id FROM organizations WHERE status='active' ORDER BY org_id")]
    sf = connect_loader()
    try:
        cur = sf.cursor()
        for stmt in (ROOT / "snowflake" / "02_raw_tables.sql").read_text().split(";"):
            body = "\n".join(line for line in stmt.splitlines() if not line.strip().startswith("--")).strip()
            if body:
                cur.execute(body)
        cur.close()
        for org in orgs:
            print(org, load_org(src, sf, org))
    finally:
        sf.close()


if __name__ == "__main__":
    main(sys.argv[1:])
