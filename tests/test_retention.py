"""Retention purge: removes only what is past each org's retention, never young audit rows, and records itself."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from c360 import db, retention

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def iso(days_ago):
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "r.db")
    for org in ("org-a", "org-b"):
        c.execute("INSERT INTO organizations VALUES (?, ?, '', 'active', NULL)", (org, org))
    c.execute("INSERT INTO settings VALUES ('org-b', 'retention_days_briefs', '30')")
    c.execute("INSERT INTO settings VALUES ('org-b', 'retention_days_audit', '100')")     # below the floor: 365 still applies
    for org in ("org-a", "org-b"):
        for i, age in enumerate((10, 45, 120)):
            c.execute("INSERT INTO briefs (brief_id, org_id, account_number, created_at) VALUES (?,?,?,?)",
                      (f"{org}-b{i}", org, "A1", iso(age)))
        for age in (5, 200, 400, 800):
            c.execute("INSERT INTO audit_events (ts, actor, org_id, action, outcome) VALUES (?,?,?,?,?)",
                      (iso(age), "u", org, "view", "allowed"))
    c.execute("INSERT INTO revoked_tokens VALUES ('old', ?)", (iso(3),))
    c.execute("INSERT INTO revoked_tokens VALUES ('new', ?)", (iso(0),))
    c.commit()
    return c


def ages(c, table, col, org):
    return sorted(round((NOW - datetime.strptime(r[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).days)
                  for r in c.execute(f"SELECT {col} FROM {table} WHERE org_id=? AND action IS NOT 'retention_purge'"
                                     if table == "audit_events" else f"SELECT {col} FROM {table} WHERE org_id=?", (org,)))


def test_purge_follows_each_orgs_settings(con):
    out = retention.purge(con, now=NOW)
    assert out["org-a"] == {"briefs": 1, "audit_events": 2}          # default 90 / 365 days
    assert out["org-b"] == {"briefs": 2, "audit_events": 2}          # 30 days for briefs; audit floor 365 wins over 100
    assert ages(con, "briefs", "created_at", "org-a") == [10, 45]
    assert ages(con, "briefs", "created_at", "org-b") == [10]
    assert ages(con, "audit_events", "ts", "org-b") == [5, 200]
    assert [r[0] for r in con.execute("SELECT jti FROM revoked_tokens")] == ["new"]


def test_purge_is_audited_and_repeatable(con):
    retention.purge(con, now=NOW)
    logged = con.execute("SELECT org_id, detail FROM audit_events WHERE action='retention_purge' ORDER BY org_id").fetchall()
    assert [o for o, _ in logged] == ["org-a", "org-b"] and '"briefs": 1' in logged[0][1]
    again = retention.purge(con, now=NOW)
    assert again["org-a"] == {"briefs": 0, "audit_events": 0}


def test_database_refuses_to_delete_young_audit_rows(con):
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM audit_events WHERE ts > ?", (iso(30),))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE audit_events SET outcome='denied'")
