"""AWS Lambda entry point (behind an API Gateway HTTP API). Serves the API and the built Next.js pages.

Cold start: read secrets from Secrets Manager, copy the bundled demo database to /tmp (Lambda's only writable disk),
then import the FastAPI app. Staging limitation: each Lambda instance has its own copy of the database, so changes
(decisions, audit events) last only while that instance is warm. Production would use a managed database.
"""
import os
import shutil
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PUBLIC_DEMO = os.environ.get("C360_ENV") == "public-demo"
RESET_SECONDS = 30 * 60
_last_reset = time.monotonic()


def _prepare():
    os.environ.setdefault("HOME", "/tmp")                 # Snowflake connector writes a cache under HOME
    seed = Path(os.environ.get("C360_SEED_DB", ROOT / "seed" / "c360.db"))
    db = Path(os.environ.setdefault("C360_DB", "/tmp/c360.db"))
    if not db.exists():
        db.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(seed, db)
    if os.environ.get("C360_INVITES") and not PUBLIC_DEMO:   # set at deploy time, so no email is inside the package
        import sqlite3

        from c360 import invites
        con = sqlite3.connect(db)
        invites.add(con, invites.parse(os.environ["C360_INVITES"]))
        con.close()
    arn = os.environ.get("C360_SECRET_ARN")
    if arn:
        from c360 import aws_secrets
        s = aws_secrets.load(arn)
        os.environ["C360_TOKEN_SECRET"] = s["token_secret"]
        if s["snowflake_key_file"]:
            os.environ["SNOWFLAKE_PRIVATE_KEY_FILE"] = s["snowflake_key_file"]


_prepare()

from mangum import Mangum  # noqa: E402

import app as _app  # noqa: E402

_http = Mangum(_app.app, lifespan="off")


def reset_if_due(now=None):
    """Public demo: put the bundled fictional database back every 30 minutes, so changes by visitors do not last.
    SQLite's backup API copies the seed into the open database file safely (other connections see the new content)."""
    global _last_reset
    now = time.monotonic() if now is None else now
    if not PUBLIC_DEMO or now - _last_reset < RESET_SECONDS:
        return False
    src = sqlite3.connect(os.environ.get("C360_SEED_DB", str(ROOT / "seed" / "c360.db")))
    dst = sqlite3.connect(os.environ["C360_DB"])
    src.backup(dst)
    src.close()
    dst.close()
    _last_reset = now
    return True


def handler(event, context):
    """HTTP requests from API Gateway, plus the daily EventBridge schedule {"c360_task": "retention"}."""
    reset_if_due()
    if isinstance(event, dict) and event.get("c360_task") == "retention":
        from c360 import retention
        return {"ok": True, "purged": retention.purge(_app.con)}
    return _http(event, context)
