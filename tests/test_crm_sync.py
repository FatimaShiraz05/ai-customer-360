import copy

import pytest

from c360 import crm_sync, db, synthetic
from c360.mock_dataverse import FakeDataverse
import rawdb  # noqa: E402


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
        pages = sum(1 for t, q in fake.calls if t == "incidents" and "title" in q)   # data reads, not change tracking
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
        filters = [q for t, q in fake.calls if t == "incidents" and "deltatoken" not in q]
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


def test_crm_deletions_are_removed_with_what_was_derived(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        crm_sync.run_sync(con, "org-b", reader(fake))
        acc = con.execute("SELECT account_number, crm_id FROM accounts WHERE org_id='org-b' ORDER BY account_number").fetchone()
        num, acc_id = acc
        con.execute("INSERT INTO churn_scores (org_id, account_number, probability, band) VALUES ('org-b', ?, 0.9, 'high')", (num,))
        con.execute("INSERT INTO recommendations (rec_id, org_id, account_number, text, status) VALUES ('r1','org-b',?,'x','open')", (num,))
        case_id = fake.tables["incidents"][0]["incidentid"]
        con.execute("INSERT OR REPLACE INTO case_nlp (org_id, case_crm_id, sentiment) VALUES ('org-b', ?, 'negative')", (case_id,))
        con.commit()
        accounts, cases = count(con, "accounts"), count(con, "cases")
        fake.delete("accounts", acc_id)
        fake.delete("incidents", case_id)
        fake.delete("incidents", "no-such-id")                       # unknown ids are ignored
        run = crm_sync.run_sync(con, "org-b", reader(fake))
        again = crm_sync.run_sync(con, "org-b", reader(fake))           # the token moved on: nothing deleted twice
    assert run["status"] == "success"
    c = json_counts(run)
    assert c["accounts_deleted"] == 1 and c["incidents_deleted"] == 1
    assert count(con, "accounts") == accounts - 1 and count(con, "cases") == cases - 1
    for t in ("churn_scores", "recommendations"):
        assert con.execute(f"SELECT COUNT(*) FROM {t} WHERE org_id='org-b' AND account_number=?", (num,)).fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM case_nlp WHERE case_crm_id=?", (case_id,)).fetchone()[0] == 0
    assert "accounts_deleted" not in json_counts(again)


def test_full_sync_removes_records_missing_from_the_crm(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        crm_sync.run_sync(con, "org-b", reader(fake))
        gone = fake.tables["contacts"].pop()["contactid"]               # vanished without a change-tracking entry
        run = crm_sync.run_sync(con, "org-b", reader(fake), full=True)
    assert json_counts(run)["contacts_deleted"] == 1
    assert con.execute("SELECT COUNT(*) FROM contacts WHERE crm_id=?", (gone,)).fetchone()[0] == 0


def test_change_tracking_failure_is_partial_not_silent(con, org_b):
    with FakeDataverse(copy.deepcopy(org_b["crm"])) as fake:
        crm_sync.run_sync(con, "org-b", reader(fake))
        r = reader(fake)
        real = r.deletions

        def broken(table, token=None):
            if table == "contacts":
                raise crm_sync.SyncError("change tracking is not enabled for this table")
            return real(table, token)
        r.deletions = broken
        tok = con.execute("SELECT last_modified FROM sync_checkpoints WHERE table_name='contacts#delta'").fetchone()[0]
        run = crm_sync.run_sync(con, "org-b", r)
    assert run["status"] == "partial" and "contacts deletions" in run["errors"]
    assert con.execute("SELECT last_modified FROM sync_checkpoints WHERE table_name='contacts#delta'").fetchone()[0] == tok


def test_demo_crm_delete_removes_the_customer_once(client, login, demo_db):
    h = login("u-farid", "org-a")
    db = rawdb.connect(demo_db)
    newest = db.execute("SELECT account_number FROM accounts WHERE org_id='org-a' ORDER BY account_number DESC").fetchone()[0]
    r = client.post("/api/integrations/sync", headers=h, json={"simulate": "crm_delete"}).json()
    assert r["status"] == "success" and r["counts"]["accounts_deleted"] == 1
    assert db.execute("SELECT COUNT(*) FROM accounts WHERE org_id='org-a' AND account_number=?", (newest,)).fetchone()[0] == 0
    r2 = client.post("/api/integrations/sync", headers=h, json={"simulate": "none"}).json()
    assert "accounts_deleted" not in r2["counts"]                                     # stays deleted, not re-added
    assert db.execute("SELECT COUNT(*) FROM accounts WHERE org_id='org-a' AND account_number=?", (newest,)).fetchone()[0] == 0
    cps = client.get("/api/integrations", headers=h).json()["checkpoints"]
    assert cps and not any("#delta" in c["table_name"] for c in cps)
