import copy

import pytest

from c360 import crm_sync, db, synthetic
from c360.mock_dataverse import FakeDataverse


@pytest.fixture(scope="module")
def org_b():
    return synthetic.generate_org("org-b")


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "app.db")
    c.execute("INSERT INTO organizations VALUES ('org-b','Lumen','x','active',NULL)")
    return c


def reader(fake, secret="demo-secret", **kw):
    return crm_sync.DataverseReader(fake.url, fake.token_url, "app-id", secret, page_size=40, sleep=lambda s: None, **kw)


def count(con, table):
    return con.execute(f"SELECT COUNT(*) FROM {table} WHERE org_id='org-b'").fetchone()[0]


def test_full_sync_pages_and_maps(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        run = crm_sync.run_sync(con, "org-b", reader(fake))
        pages = sum(1 for t, _ in fake.calls if t == "incidents")
    assert run["status"] == "success"
    assert count(con, "accounts") == 70 and count(con, "cases") == len(org_b["crm"]["incidents"])
    assert pages == -(-len(org_b["crm"]["incidents"]) // 40)       # ceil: every page was followed
    acc = con.execute("SELECT * FROM accounts WHERE org_id='org-b' AND account_number='B0001'").fetchone()
    assert acc["owner_name"].startswith("Sales rep") and acc["crm_status"] in ("active", "inactive")
    # hidden evaluation labels never reach the app
    assert "label" not in " ".join(con.execute("SELECT description FROM cases").fetchone().keys())


def test_second_run_is_incremental_and_creates_no_duplicates(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        crm_sync.run_sync(con, "org-b", reader(fake))
        before = count(con, "cases")
        fake.tables["incidents"].append({**fake.tables["incidents"][0], "incidentid": "new-1", "ticketnumber": "CAS-NEW",
                                         "modifiedon": "2026-12-11T09:00:00Z"})
        fake.tables["accounts"][0] = {**fake.tables["accounts"][0], "name": "Renamed Example", "modifiedon": "2026-12-11T09:00:00Z"}
        fake.calls.clear()
        run = crm_sync.run_sync(con, "org-b", reader(fake))
        filters = [q for t, q in fake.calls if t == "incidents"]
    assert run["status"] == "success"
    assert count(con, "cases") == before + 1
    assert json_counts(run)["incidents"] == 1 and json_counts(run)["accounts"] == 1
    assert all("modifiedon%20gt" in q or "modifiedon gt" in q for q in filters)
    assert con.execute("SELECT name FROM accounts WHERE crm_id=?", (org_b["crm"]["accounts"][0]["accountid"],)).fetchone()[0] == "Renamed Example"


def json_counts(run):
    import json
    return json.loads(run["counts"])


def test_throttling_is_retried(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        fake.fault_plan = [("incidents", 429), ("incidents", 503), ("contacts", 429)]
        r = reader(fake)
        run = crm_sync.run_sync(con, "org-b", r)
    assert run["status"] == "success" and run["retries"] == 3


def test_broken_table_gives_partial_and_keeps_checkpoint(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        fake.broken_tables = {"activitypointers"}
        run = crm_sync.run_sync(con, "org-b", reader(fake))
        assert run["status"] == "partial" and "activitypointers" in run["errors"]
        assert count(con, "accounts") == 70 and count(con, "activities") == 0
        cps = {r[0] for r in con.execute("SELECT table_name FROM sync_checkpoints")}
        assert "activitypointers" not in cps and "incidents" in cps
        fake.broken_tables = set()
        run2 = crm_sync.run_sync(con, "org-b", reader(fake))
    assert run2["status"] == "success" and count(con, "activities") == len(org_b["crm"]["activitypointers"])


def test_wrong_secret_fails_cleanly(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        run = crm_sync.run_sync(con, "org-b", reader(fake, secret="wrong"))
    assert run["status"] == "failed" and "token request failed (401)" in run["errors"]
    assert "wrong" not in run["errors"]                     # the secret is never written to the log
    assert count(con, "accounts") == 0


def test_crm_unreachable_fails_gracefully(con):
    r = crm_sync.DataverseReader("http://127.0.0.1:9", "http://127.0.0.1:9/token", "a", "b", timeout=1, sleep=lambda s: None)
    run = crm_sync.run_sync(con, "org-b", r)
    assert run["status"] == "failed"


def test_reader_has_no_write_methods():
    assert not [m for m in dir(crm_sync.DataverseReader) if m.startswith(("post", "patch", "delete", "create", "update", "write"))]


def test_fake_api_refuses_writes(org_b):
    import requests
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        assert requests.patch(fake.url + "/api/data/v9.2/accounts").status_code == 405
