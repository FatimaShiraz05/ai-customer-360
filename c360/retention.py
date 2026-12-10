"""Retention purge: removes data older than each organization's retention settings. Run daily.

- briefs (AI customer briefs): older than retention_days_briefs (default 90)
- audit events: older than retention_days_audit (default 365; the database refuses anything younger than 365 days)
- revoked session tokens: after 1 day (sessions last 30 minutes, so the list is no longer needed)
CRM copies are removed by the sync itself when Dynamics 365 reports a deletion (c360/crm_sync.py).
Every run is itself recorded in the audit log.
"""
import json
from datetime import datetime, timedelta, timezone

from .security import audit

AUDIT_FLOOR_DAYS = 365


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _days(con, org_id, key, default):
    r = con.execute("SELECT value FROM settings WHERE org_id=? AND key=?", (org_id, key)).fetchone()
    try:
        return int(r[0]) if r else default
    except ValueError:
        return default


def purge(con, now=None, actor="retention-job"):
    """Purge every organization. Returns {org_id: {table: rows_removed}}."""
    now = now or datetime.now(timezone.utc)
    out = {}
    orgs = [r[0] for r in con.execute("SELECT org_id FROM organizations ORDER BY org_id")]
    with con:
        for org in orgs:
            brief_days = max(1, _days(con, org, "retention_days_briefs", 90))
            audit_days = max(AUDIT_FLOOR_DAYS, _days(con, org, "retention_days_audit", AUDIT_FLOOR_DAYS))
            n = {
                "briefs": con.execute("DELETE FROM briefs WHERE org_id=? AND created_at < ?",
                                      (org, _iso(now - timedelta(days=brief_days)))).rowcount,
                "audit_events": con.execute("DELETE FROM audit_events WHERE org_id=? AND ts < ?",
                                            (org, _iso(now - timedelta(days=audit_days)))).rowcount,
            }
            out[org] = n
        out["_global"] = {"revoked_tokens": con.execute("DELETE FROM revoked_tokens WHERE revoked_at < ?",
                                                        (_iso(now - timedelta(days=1)),)).rowcount}
    for org in orgs:
        audit(con, actor, org, "retention_purge", "briefs,audit_events", "allowed", out[org])
    return out


if __name__ == "__main__":
    import os
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from c360 import db
    print(json.dumps(purge(db.connect(os.environ.get("C360_DB", "data/c360.db")))))
