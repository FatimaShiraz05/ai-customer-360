import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Point the app at a throwaway database BEFORE anything can import it, so no test can ever touch data/c360.db
# (13 Dec 2026: a fixture imported `app` early and one full run wrote to the real demo database).
TEST_DB = Path(tempfile.mkdtemp(prefix="c360-test-")) / "c360.db"
os.environ["C360_DB"] = str(TEST_DB)
# C360_TEST_PG=1 runs the suite against a throwaway local Postgres (pgserver) instead of SQLite.
if os.environ.get("C360_TEST_PG") == "1":
    import pgserver
    _PG = pgserver.get_server(tempfile.mkdtemp(prefix="c360-pg-"), cleanup_mode="stop")
    TEST_DB = _PG.get_uri()
    os.environ["C360_DATABASE_URL"] = TEST_DB


@pytest.fixture(scope="session")
def demo_db():
    import build_demo
    build_demo.main(TEST_DB)
    return TEST_DB


@pytest.fixture(scope="session")
def client(demo_db):
    assert str(demo_db) in (os.environ["C360_DB"], os.environ.get("C360_DATABASE_URL"))
    os.environ["C360_TOKEN_SECRET"] = "test-secret-not-used-anywhere-else-0123456789"
    from fastapi.testclient import TestClient
    import app as app_module
    return TestClient(app_module.app)


@pytest.fixture(scope="session")
def login(client):
    def _login(user_id, org=None):
        tok = client.post("/api/dev/login", json={"user_id": user_id}).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        if org:
            h["X-Org-Id"] = org
        return h
    return _login
