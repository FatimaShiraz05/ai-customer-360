import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def demo_db(tmp_path_factory):
    import build_demo
    p = tmp_path_factory.mktemp("demo") / "c360.db"
    build_demo.main(p)
    return p


@pytest.fixture(scope="session")
def client(demo_db):
    os.environ["C360_DB"] = str(demo_db)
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
