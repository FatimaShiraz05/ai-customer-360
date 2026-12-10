"""App database (SQLite in this demo). Every customer table carries org_id (the tenant boundary).

Audit events are append-only: SQLite triggers refuse UPDATE and DELETE on audit_events.
"""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations (org_id TEXT PRIMARY KEY, name TEXT NOT NULL, about TEXT, status TEXT NOT NULL,
    crm_env_url TEXT);
CREATE TABLE IF NOT EXISTS users (user_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memberships (user_id TEXT NOT NULL REFERENCES users(user_id), org_id TEXT NOT NULL REFERENCES organizations(org_id),
    role TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY (user_id, org_id));
CREATE TABLE IF NOT EXISTS assignments (org_id TEXT NOT NULL, user_id TEXT NOT NULL, account_number TEXT NOT NULL,
    PRIMARY KEY (org_id, user_id, account_number));
CREATE TABLE IF NOT EXISTS revoked_tokens (jti TEXT PRIMARY KEY, revoked_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS accounts (org_id TEXT NOT NULL, account_number TEXT NOT NULL, crm_id TEXT NOT NULL, name TEXT NOT NULL,
    segment TEXT, region TEXT, owner_name TEXT, phone TEXT, crm_status TEXT, crm_modified TEXT, synced_at TEXT,
    PRIMARY KEY (org_id, account_number), UNIQUE (org_id, crm_id));
CREATE TABLE IF NOT EXISTS contacts (org_id TEXT NOT NULL, crm_id TEXT NOT NULL, account_crm_id TEXT, full_name TEXT, email TEXT,
    job_title TEXT, crm_modified TEXT, synced_at TEXT, PRIMARY KEY (org_id, crm_id));
CREATE TABLE IF NOT EXISTS opportunities (org_id TEXT NOT NULL, crm_id TEXT NOT NULL, account_crm_id TEXT, name TEXT, stage TEXT,
    value_rm REAL, close_date TEXT, state TEXT, crm_modified TEXT, synced_at TEXT, PRIMARY KEY (org_id, crm_id));
CREATE TABLE IF NOT EXISTS cases (org_id TEXT NOT NULL, crm_id TEXT NOT NULL, case_number TEXT, account_crm_id TEXT, title TEXT,
    description TEXT, priority TEXT, status TEXT, opened TEXT, resolved TEXT, csat INTEGER, crm_modified TEXT, synced_at TEXT,
    PRIMARY KEY (org_id, crm_id));
CREATE TABLE IF NOT EXISTS activities (org_id TEXT NOT NULL, crm_id TEXT NOT NULL, account_crm_id TEXT, type TEXT, subject TEXT,
    day TEXT, crm_modified TEXT, synced_at TEXT, PRIMARY KEY (org_id, crm_id));
CREATE TABLE IF NOT EXISTS orders (org_id TEXT NOT NULL, order_id TEXT NOT NULL, account_number TEXT NOT NULL, order_date TEXT NOT NULL,
    amount_sen INTEGER NOT NULL, source TEXT, PRIMARY KEY (org_id, order_id));

CREATE TABLE IF NOT EXISTS case_nlp (org_id TEXT NOT NULL, case_crm_id TEXT NOT NULL, sentiment TEXT, sentiment_conf REAL,
    intent TEXT, intent_conf REAL, model_version TEXT, created_at TEXT, PRIMARY KEY (org_id, case_crm_id));
CREATE TABLE IF NOT EXISTS churn_scores (org_id TEXT NOT NULL, account_number TEXT NOT NULL, probability REAL, band TEXT,
    rule_score INTEGER, signals TEXT, model_version TEXT, as_of TEXT, PRIMARY KEY (org_id, account_number));
CREATE TABLE IF NOT EXISTS briefs (brief_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, account_number TEXT NOT NULL, bullets TEXT,
    rejected TEXT, status TEXT, model_version TEXT, retrieved_at TEXT, created_by TEXT, created_at TEXT, seconds REAL);
CREATE TABLE IF NOT EXISTS insight_flags (flag_id INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT NOT NULL, kind TEXT, ref TEXT,
    reason TEXT, user_id TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS recommendations (rec_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, account_number TEXT NOT NULL, text TEXT,
    rationale TEXT, evidence TEXT, status TEXT NOT NULL, decided_by TEXT, decided_at TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sync_runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT NOT NULL, started TEXT, finished TEXT,
    status TEXT, mode TEXT, counts TEXT, errors TEXT, triggered_by TEXT);
CREATE TABLE IF NOT EXISTS sync_checkpoints (org_id TEXT NOT NULL, table_name TEXT NOT NULL, last_modified TEXT,
    PRIMARY KEY (org_id, table_name));
CREATE TABLE IF NOT EXISTS tasks (task_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, account_number TEXT NOT NULL, title TEXT NOT NULL,
    assignee TEXT, due TEXT, status TEXT NOT NULL, source TEXT, created_by TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings (org_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY (org_id, key));

CREATE TABLE IF NOT EXISTS audit_events (event_id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT, org_id TEXT,
    action TEXT NOT NULL, resource TEXT, outcome TEXT NOT NULL, detail TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;

-- Curated KPI views (the Snowflake layer in production): aggregates only, always grouped by org_id.
CREATE VIEW IF NOT EXISTS kpi_monthly_sales AS
    SELECT org_id, substr(order_date, 1, 7) AS month, COUNT(*) AS orders, SUM(amount_sen) / 100.0 AS sales_rm,
           COUNT(DISTINCT account_number) AS buying_accounts
    FROM orders GROUP BY org_id, month;
CREATE VIEW IF NOT EXISTS kpi_case_monthly AS
    SELECT c.org_id, substr(c.opened, 1, 7) AS month, COUNT(*) AS cases,
           SUM(n.sentiment = 'negative') AS negative, SUM(n.sentiment = 'neutral') AS neutral, SUM(n.sentiment = 'positive') AS positive,
           AVG(c.csat) AS csat_avg
    FROM cases c LEFT JOIN case_nlp n ON n.org_id = c.org_id AND n.case_crm_id = c.crm_id GROUP BY c.org_id, month;
CREATE VIEW IF NOT EXISTS kpi_segment_health AS
    SELECT a.org_id, a.segment, COUNT(*) AS accounts, SUM(s.band = 'high') AS high_risk, SUM(s.band = 'medium') AS medium_risk,
           SUM(s.band = 'inactive') AS inactive, ROUND(AVG(s.probability), 3) AS avg_churn_estimate
    FROM accounts a LEFT JOIN churn_scores s ON s.org_id = a.org_id AND s.account_number = a.account_number
    GROUP BY a.org_id, a.segment;
"""


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    if "firebase_uid" not in {r[1] for r in con.execute("PRAGMA table_info(users)")}:
        con.execute("ALTER TABLE users ADD COLUMN firebase_uid TEXT")      # bound on first Firebase sign-in
    return con
