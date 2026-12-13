"""Postgres/Supabase backend: seeding from the bundled fictional database, no overwrite on later starts, the append-only
audit log, and the SQLite-dialect translations. Runs on a throwaway local Postgres (pgserver); skipped if not installed."""
import sqlite3
import tempfile

import pytest

from c360 import aws_secrets, db, pg

pgserver = pytest.importorskip("pgserver")


@pytest.fixture(scope="module")
def seed_file():
    import build_demo
    path = tempfile.mkdtemp(prefix="c360-seed-") + "/seed.db"
    build_demo.main(path)
    return path


@pytest.fixture()
def url():
    srv = pgserver.get_server(tempfile.mkdtemp(prefix="c360-pg-"), cleanup_mode="stop")
    yield srv.get_uri()


TABLES = ("organizations", "users", "memberships", "assignments", "accounts", "orders", "cases", "case_nlp",
          "churn_scores", "recommendations", "settings", "audit_events", "sync_runs")


def test_first_start_copies_the_whole_seed_and_later_starts_change_nothing(url, seed_file):
    assert pg.seed_if_empty(url, db.SCHEMA, seed_file) is True
    src = sqlite3.connect(seed_file)
    con = pg.PgConnection(url)
    for t in TABLES:
        assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], t
    assert src.execute("SELECT SUM(amount_sen) FROM orders").fetchone()[0] == con.execute("SELECT SUM(amount_sen) FROM orders").fetchone()[0]
    assert con.execute("SELECT COUNT(*) FROM users WHERE email NOT LIKE '%example%'").fetchone()[0] == 0   # fictional only
    con.execute("UPDATE accounts SET name='kept' WHERE account_number='A0001'")
    con.commit()
    assert pg.seed_if_empty(url, db.SCHEMA, seed_file) is False           # second cold start: no copy, no reset
    assert con.execute("SELECT name FROM accounts WHERE account_number='A0001' AND org_id='org-a'").fetchone()[0] == "kept"


def test_new_rows_get_fresh_ids_after_the_copy(url, seed_file):
    pg.seed_if_empty(url, db.SCHEMA, seed_file)
    con = db.connect(url)
    top = con.execute("SELECT MAX(event_id) FROM audit_events").fetchone()[0] or 0
    con.execute("INSERT INTO audit_events (ts, actor, org_id, action, outcome) VALUES ('2026-12-14T00:00:00Z','t','org-a','x','ok')")
    run = con.execute("INSERT INTO sync_runs (org_id, started, status) VALUES ('org-a','2026-12-14','running') RETURNING run_id").fetchone()[0]
    con.commit()
    assert con.execute("SELECT MAX(event_id) FROM audit_events").fetchone()[0] == top + 1
    assert run > 0


def test_audit_log_is_append_only_in_postgres_too(url):
    con = db.connect(url)
    con.execute("INSERT INTO audit_events (ts, action, outcome) VALUES ('2099-01-01T00:00:00Z', 'young', 'ok')")
    con.execute("INSERT INTO audit_events (ts, action, outcome) VALUES ('2020-01-01T00:00:00Z', 'old', 'ok')")
    con.commit()
    with pytest.raises(Exception, match="append-only"):
        con.execute("UPDATE audit_events SET outcome='denied'")
    with pytest.raises(Exception, match="append-only"):
        con.execute("DELETE FROM audit_events WHERE action='young'")
    con.execute("DELETE FROM audit_events WHERE action='old'")             # past retention: the purge job may remove it
    con.commit()
    assert [r["action"] for r in con.execute("SELECT action FROM audit_events")] == ["young"]


def test_sqlite_dialect_is_translated(url):
    con = db.connect(url)
    con.execute("INSERT INTO organizations VALUES ('o1','Org','',  'active', NULL)")
    con.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", ("o1", "k", "1"))
    con.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", ("o1", "k", "2"))        # upsert, not a duplicate
    con.execute("INSERT OR IGNORE INTO revoked_tokens VALUES (?,?)", ("j1", "t"))
    con.execute("INSERT OR IGNORE INTO revoked_tokens VALUES (?,?)", ("j1", "t"))
    con.execute("INSERT INTO settings VALUES (:org, :key, :value)", {"org": "o1", "key": "pct", "value": "50%"})
    con.commit()
    assert con.execute("SELECT value FROM settings WHERE org_id=? AND key=?", ("o1", "k")).fetchone()["value"] == "2"
    assert con.execute("SELECT COUNT(*) FROM revoked_tokens").fetchone()[0] == 1
    assert con.execute("SELECT name FROM organizations WHERE name LIKE ?", ("org",)).fetchone()[0] == "Org"   # LIKE ignores case
    assert con.execute("SELECT printf('%,.2f', 1234567 / 100.0)").fetchone()[0] == "12,345.67"
    row = con.execute("SELECT value, key FROM settings WHERE key='pct'").fetchone()
    assert row[0] == row["value"] == "50%" and dict(row) == {"value": "50%", "key": "pct"}
    assert con.execute("SELECT SUM(x) FROM (VALUES (1), (2)) v(x)").fetchone()[0] == 3        # int, not Decimal
    assert isinstance(con.execute("SELECT SUM(x) / 2.0 FROM (VALUES (1), (2)) v(x)").fetchone()[0], float)


def test_a_failed_statement_does_not_poison_the_connection(url):
    con = db.connect(url)
    with pytest.raises(Exception):
        con.execute("SELECT * FROM no_such_table")
    assert con.execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 0


class _Fake:
    def __init__(self, data):
        self.data = data

    def get_secret_value(self, SecretId):
        import json
        return {"SecretString": json.dumps(self.data)}


def test_secret_database_url_is_checked(tmp_path):
    good = aws_secrets.load("arn", _Fake({"token_secret": "x" * 40, "database_url": "postgresql://u@h:5432/postgres"}), tmp_path)
    assert good["database_url"].startswith("postgresql://")
    assert aws_secrets.load("arn", _Fake({"token_secret": "x" * 40}), tmp_path)["database_url"] is None
    with pytest.raises(aws_secrets.SecretsError, match="postgresql://"):
        aws_secrets.load("arn", _Fake({"token_secret": "x" * 40, "database_url": "mysql://nope"}), tmp_path)


PG_HANDLER_SCRIPT = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import lambda_handler
from c360 import pg

def event(path, method="GET", headers=None, body=None):
    return {"version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
            "headers": {"host": "abc123.execute-api.ap-southeast-1.amazonaws.com", **(headers or {})},
            "requestContext": {"http": {"method": method, "path": path, "sourceIp": "203.0.113.9", "protocol": "HTTP/1.1"},
                               "domainName": "abc123.execute-api.ap-southeast-1.amazonaws.com", "stage": "$default",
                               "requestId": "r1", "accountId": "111122223333", "apiId": "abc123", "timeEpoch": 0},
            "isBase64Encoded": False, "body": body}

r = lambda_handler.handler(event("/api/health"), None)
con = pg.PgConnection(os.environ["C360_DATABASE_URL"])
print(json.dumps({"health": r["statusCode"], "tmp_db": os.path.exists(os.environ["C360_DB"]),
                  "orgs": con.execute("SELECT COUNT(*) FROM organizations").fetchone()[0],
                  "invited": con.execute("SELECT u.email, m.role FROM users u JOIN memberships m USING (user_id) "
                                         "WHERE u.user_id LIKE 'u-invite%' ORDER BY 1").fetchall()}))
"""


def test_lambda_on_postgres_seeds_once_and_adds_invites(url, seed_file, tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path
    pytest.importorskip("mangum")
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "C360_DATABASE_URL": url, "C360_SEED_DB": seed_file, "C360_DB": str(tmp_path / "unused.db"),
           "C360_ENV": "staging", "C360_AUTH": "firebase", "C360_TOKEN_SECRET": "s" * 48, "FIREBASE_PROJECT_ID": "p",
           "C360_INVITES": "tester@example.com:analyst"}
    env.pop("C360_SECRET_ARN", None)
    for _ in range(2):                                    # two cold starts: seeded once, invite not duplicated
        r = subprocess.run([sys.executable, "-c", PG_HANDLER_SCRIPT, str(root)], capture_output=True, text=True, env=env, cwd=tmp_path)
        assert r.returncode == 0, r.stderr[-2000:]
        out = json.loads(r.stdout.strip().splitlines()[-1])
        assert out["health"] == 200 and out["orgs"] == 2 and out["tmp_db"] is False
        assert out["invited"] == [["tester@example.com", "analyst"]]
