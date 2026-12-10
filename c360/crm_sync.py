"""Read-only Dynamics 365 / Dataverse adapter and sync.

- OAuth client credentials (in production: a Microsoft Entra app registration with a least-privilege
  Dataverse application user). Secrets come from the caller (env / secret store), never from the browser.
- Only the agreed columns are requested ($select), page by page (Prefer: odata.maxpagesize, @odata.nextLink).
- 429 and 5xx are retried with exponential backoff, honouring Retry-After.
- Incremental: a checkpoint (last modifiedon seen) is stored per table and only moved when that table
  finished. If one table fails, the others still sync and the run is marked "partial".
- Upsert by CRM id, so running it twice never creates duplicates. The adapter has no write methods.
Tested only against the fake API in mock_dataverse.py.
"""
import json
import time
from datetime import datetime, timezone

import requests

API = "/api/data/v9.2/"
TABLES = {  # table -> agreed columns (data minimisation)
    "systemusers": ["systemuserid", "fullname", "modifiedon"],
    "accounts": ["accountid", "accountnumber", "name", "address1_city", "c360_segment", "_ownerid_value", "statecode",
                 "telephone1", "modifiedon"],
    "contacts": ["contactid", "_parentcustomerid_value", "fullname", "emailaddress1", "jobtitle", "modifiedon"],
    "opportunities": ["opportunityid", "_parentaccountid_value", "name", "stepname", "estimatedvalue", "estimatedclosedate",
                      "statecode", "modifiedon"],
    "incidents": ["incidentid", "ticketnumber", "_customerid_value", "title", "description", "prioritycode", "statecode",
                  "createdon", "c360_resolvedon", "c360_csat", "modifiedon"],
    "activitypointers": ["activityid", "_regardingobjectid_value", "activitytypecode", "subject", "actualend", "modifiedon"],
}
ORDER = list(TABLES)


class SyncError(Exception):
    pass


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class DataverseReader:
    """Read-only client. There are deliberately no create/update/delete methods."""

    def __init__(self, env_url, token_url, client_id, client_secret, page_size=100, max_tries=4, backoff=0.5,
                 timeout=20, sleep=time.sleep):
        self.env_url, self.token_url = env_url.rstrip("/"), token_url
        self.client_id, self.client_secret = client_id, client_secret
        self.page_size, self.max_tries, self.backoff, self.timeout, self.sleep = page_size, max_tries, backoff, timeout, sleep
        self._token = None
        self.retries = 0

    def token(self):
        if self._token is None:
            r = requests.post(self.token_url, data={"grant_type": "client_credentials", "client_id": self.client_id,
                                                    "client_secret": self.client_secret,
                                                    "scope": f"{self.env_url}/.default"}, timeout=self.timeout)
            if r.status_code != 200:
                raise SyncError(f"token request failed ({r.status_code})")
            self._token = r.json()["access_token"]
        return self._token

    def _get(self, url):
        for attempt in range(1, self.max_tries + 1):
            r = requests.get(url, timeout=self.timeout, headers={
                "Authorization": f"Bearer {self.token()}", "Accept": "application/json", "OData-Version": "4.0",
                "OData-MaxVersion": "4.0", "Prefer": f"odata.maxpagesize={self.page_size}"})
            if r.status_code == 200:
                return r.json()
            if r.status_code == 401 and attempt == 1:
                self._token = None          # token expired: get a new one once
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < self.max_tries:
                    self.retries += 1
                    wait = r.headers.get("Retry-After")
                    self.sleep(float(wait) if wait else self.backoff * 2 ** (attempt - 1))
                    continue
            raise SyncError(f"GET failed ({r.status_code})")
        raise SyncError("GET failed after retries")

    def read(self, table, since=None):
        url = f"{self.env_url}{API}{table}?$select={','.join(TABLES[table])}"
        if since:
            url += f"&$filter=modifiedon gt {since}"
        while url:
            body = self._get(url)
            yield from body["value"]
            url = body.get("@odata.nextLink")


def _day(v):
    return v[:10] if v else None


def _upsert(con, org_id, table, rows, owners, synced_at):
    n = 0
    for r in rows:
        if table == "accounts":
            if not r.get("accountnumber") or not r.get("name"):
                continue
            con.execute("""INSERT INTO accounts (org_id, account_number, crm_id, name, segment, region, owner_name, phone,
                           crm_status, crm_modified, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(org_id, account_number) DO UPDATE SET crm_id=excluded.crm_id, name=excluded.name,
                           segment=excluded.segment, region=excluded.region, owner_name=excluded.owner_name, phone=excluded.phone,
                           crm_status=excluded.crm_status, crm_modified=excluded.crm_modified, synced_at=excluded.synced_at""",
                        (org_id, r["accountnumber"], r["accountid"], r["name"], r.get("c360_segment"), r.get("address1_city"),
                         owners.get(r.get("_ownerid_value"), "unknown"), r.get("telephone1"),
                         "inactive" if r.get("statecode") == 1 else "active", r.get("modifiedon"), synced_at))
        elif table == "contacts":
            con.execute("INSERT OR REPLACE INTO contacts VALUES (?,?,?,?,?,?,?,?)",
                        (org_id, r["contactid"], r.get("_parentcustomerid_value"), r.get("fullname"), r.get("emailaddress1"),
                         r.get("jobtitle"), r.get("modifiedon"), synced_at))
        elif table == "opportunities":
            state = {0: "open", 1: "won", 2: "lost"}.get(r.get("statecode"), "unknown")
            con.execute("INSERT OR REPLACE INTO opportunities VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (org_id, r["opportunityid"], r.get("_parentaccountid_value"), r.get("name"), r.get("stepname"),
                         r.get("estimatedvalue"), r.get("estimatedclosedate"), state, r.get("modifiedon"), synced_at))
        elif table == "incidents":
            con.execute("INSERT OR REPLACE INTO cases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (org_id, r["incidentid"], r.get("ticketnumber"), r.get("_customerid_value"), r.get("title"),
                         r.get("description"), {1: "high", 2: "normal", 3: "low"}.get(r.get("prioritycode"), "normal"),
                         "resolved" if r.get("statecode") == 1 else "open", _day(r.get("createdon")),
                         _day(r.get("c360_resolvedon")), r.get("c360_csat"), r.get("modifiedon"), synced_at))
        elif table == "activitypointers":
            con.execute("INSERT OR REPLACE INTO activities VALUES (?,?,?,?,?,?,?,?)",
                        (org_id, r["activityid"], r.get("_regardingobjectid_value"), r.get("activitytypecode"),
                         r.get("subject"), _day(r.get("actualend")), r.get("modifiedon"), synced_at))
        n += 1
    return n


def run_sync(con, org_id, reader, triggered_by="system", full=False):
    """Sync all tables for one organization. Returns the sync_runs row as a dict."""
    started = now_iso()
    cur = con.execute("INSERT INTO sync_runs (org_id, started, status, mode, triggered_by) VALUES (?,?,?,?,?)",
                      (org_id, started, "running", "full" if full else "incremental", triggered_by))
    run_id = cur.lastrowid
    con.commit()
    counts, errors = {}, {}
    owners = {}
    try:
        reader.token()
    except (SyncError, requests.RequestException) as e:
        errors["auth"] = str(e)
    if not errors:
        for table in ORDER:
            # systemusers is tiny and only used to name account owners: always read it in full
            cp = None if (full or table == "systemusers") else con.execute(
                "SELECT last_modified FROM sync_checkpoints WHERE org_id=? AND table_name=?", (org_id, table)).fetchone()
            since = cp[0] if cp else None
            try:
                rows = list(reader.read(table, since))
            except (SyncError, requests.RequestException) as e:
                errors[table] = str(e)
                continue
            if table == "systemusers":
                owners = {r["systemuserid"]: r["fullname"] for r in rows}
                counts[table] = len(rows)
                continue
            with con:
                counts[table] = _upsert(con, org_id, table, rows, owners, started)
            newest = max((r.get("modifiedon") or "" for r in rows), default=None)
            if newest:
                with con:
                    con.execute("INSERT OR REPLACE INTO sync_checkpoints VALUES (?,?,?)",
                                (org_id, table, max(newest, since or "")))
    status = "failed" if "auth" in errors or len(errors) == len(ORDER) else "partial" if errors else "success"
    with con:
        con.execute("UPDATE sync_runs SET finished=?, status=?, counts=?, errors=? WHERE run_id=?",
                    (now_iso(), status, json.dumps(counts), json.dumps(errors), run_id))
    return dict(con.execute("SELECT * FROM sync_runs WHERE run_id=?", (run_id,)).fetchone()) | {"retries": reader.retries}
