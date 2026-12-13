"""Read-only Dynamics 365 / Dataverse adapter and sync.

- OAuth client credentials (in production: a Microsoft Entra app registration with a least-privilege
  Dataverse application user). Secrets come from the caller (env / secret store), never from the browser.
- Only the agreed columns are requested ($select), page by page (Prefer: odata.maxpagesize, @odata.nextLink).
- 429 and 5xx are retried with exponential backoff, honouring Retry-After.
- Incremental: a checkpoint (last modifiedon seen) is stored per table and only moved when that table
  finished. If one table fails, the others still sync and the run is marked "partial".
- Upsert by CRM id, so running it twice never creates duplicates. The adapter has no write methods.
- Deletions: Dataverse change tracking (Prefer: odata.track-changes -> @odata.deltaLink). The delta token is stored per
  table; each run asks what was deleted since, and removes those records and what the app derived from them.
  Change tracking must be switched on for each table in the real environment.
Tested only against the fake API in mock_dataverse.py.
"""
import json
import time
from datetime import datetime, timezone

from urllib.parse import parse_qs, quote, urlparse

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
PK = {t: cols[0] for t, cols in TABLES.items()}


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

    def _get(self, url, track=False):
        prefer = f"odata.maxpagesize={self.page_size}" + (",odata.track-changes" if track else "")
        for attempt in range(1, self.max_tries + 1):
            r = requests.get(url, timeout=self.timeout, headers={
                "Authorization": f"Bearer {self.token()}", "Accept": "application/json", "OData-Version": "4.0",
                "OData-MaxVersion": "4.0", "Prefer": prefer})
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


    def deletions(self, table, delta_token=None):
        """Ids deleted since delta_token, and the token to use next time. With no token, starts change tracking
        (reads ids only) and returns no deletions."""
        url = f"{self.env_url}{API}{table}?$select={PK[table]}"
        if delta_token:
            url += f"&$deltatoken={quote(delta_token)}"
        gone, delta_link = [], None
        while url:
            body = self._get(url, track=True)
            if delta_token:
                gone += [r["id"] for r in body["value"] if str(r.get("@odata.context", "")).endswith("$deletedEntity")]
            url = body.get("@odata.nextLink")
            delta_link = body.get("@odata.deltaLink") or delta_link
        if not delta_link:
            raise SyncError("change tracking is not enabled for this table")
        token = parse_qs(urlparse(delta_link).query).get("$deltatoken", [None])[0]
        return gone, token


# local rows removed when the CRM deletes a record; account deletions also drop what the app derived for that customer
def _remove(con, org_id, table, ids):
    n = 0
    for i in ids:
        if table == "accounts":
            row = con.execute("SELECT account_number FROM accounts WHERE org_id=? AND crm_id=?", (org_id, i)).fetchone()
            if not row:
                continue
            num = row[0]
            for t in ("churn_scores", "recommendations", "briefs", "tasks", "assignments"):
                con.execute(f"DELETE FROM {t} WHERE org_id=? AND account_number=?", (org_id, num))
            n += con.execute("DELETE FROM accounts WHERE org_id=? AND crm_id=?", (org_id, i)).rowcount
        elif table == "incidents":
            con.execute("DELETE FROM case_nlp WHERE org_id=? AND case_crm_id=?", (org_id, i))
            n += con.execute("DELETE FROM cases WHERE org_id=? AND crm_id=?", (org_id, i)).rowcount
        else:
            local = {"contacts": "contacts", "opportunities": "opportunities", "activitypointers": "activities"}[table]
            n += con.execute(f"DELETE FROM {local} WHERE org_id=? AND crm_id=?", (org_id, i)).rowcount
    return n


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
    run_id = con.execute("INSERT INTO sync_runs (org_id, started, status, mode, triggered_by) VALUES (?,?,?,?,?) RETURNING run_id",
                         (org_id, started, "running", "full" if full else "incremental", triggered_by)).fetchone()[0]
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
            key = f"{table}#delta"                                   # change-tracking token, kept beside the checkpoint
            tok = con.execute("SELECT last_modified FROM sync_checkpoints WHERE org_id=? AND table_name=?", (org_id, key)).fetchone()
            try:
                gone, new_tok = reader.deletions(table, None if full or not tok else tok[0])
            except (SyncError, requests.RequestException) as e:
                errors[f"{table} deletions"] = str(e)
                continue
            if full:                                         # a full read is the whole truth: anything else is gone
                local = {"accounts": "accounts", "incidents": "cases", "contacts": "contacts",
                         "opportunities": "opportunities", "activitypointers": "activities"}[table]
                seen = {r[PK[table]] for r in rows}
                gone = [i for (i,) in con.execute(f"SELECT crm_id FROM {local} WHERE org_id=?", (org_id,)) if i not in seen]
            with con:
                if gone:
                    counts[f"{table}_deleted"] = _remove(con, org_id, table, gone)
                con.execute("INSERT OR REPLACE INTO sync_checkpoints VALUES (?,?,?)", (org_id, key, new_tok))
    status = "failed" if "auth" in errors or len(errors) == len(ORDER) else "partial" if errors else "success"
    with con:
        con.execute("UPDATE sync_runs SET finished=?, status=?, counts=?, errors=? WHERE run_id=?",
                    (now_iso(), status, json.dumps(counts), json.dumps(errors), run_id))
    return dict(con.execute("SELECT * FROM sync_runs WHERE run_id=?", (run_id,)).fetchone()) | {"retries": reader.retries}
