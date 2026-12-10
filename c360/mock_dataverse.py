"""A FAKE Dataverse Web API for the demo and tests. Not Microsoft code, not a real Dynamics 365.

It imitates the read-only parts the adapter uses:
- POST /token (client credentials; wrong secret -> 401)
- GET /api/data/v9.2/<table>?$select=a,b&$filter=modifiedon gt <iso>
  with the "Prefer: odata.maxpagesize=N" header and @odata.nextLink paging
- change tracking: "Prefer: odata.track-changes" adds an @odata.deltaLink ($deltatoken) on the last page; a later GET
  with that $deltatoken returns the records deleted since then as {"@odata.context": ".../$deletedEntity", "id": ...}
  (tests and the demo delete records with fake.delete(table, id))
- POST/PATCH/DELETE on tables -> 405 (the adapter never writes)
Faults can be planned for tests: fault_plan = [("incidents", 429), ("contacts", 503), ...]
are used once each, in order, on the next matching GET; broken_tables always return 500.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

LABEL_FIELDS = {"_label_intent", "_label_sentiment"}   # hidden: a real CRM has no such columns


class FakeDataverse:
    def __init__(self, tables, secret="demo-secret", page_size=50):
        self.tables = tables
        self.secret = secret
        self.page_size = page_size
        self.tokens = set()
        self.fault_plan = []
        self.broken_tables = set()
        self.calls = []
        self.version = 0                         # change-tracking version; delta tokens are versions
        self.deleted = {}                        # table -> [(version, id)]
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.token_url = self.url + "/token"

    PK = {"accounts": "accountid", "contacts": "contactid", "opportunities": "opportunityid",
          "incidents": "incidentid", "activitypointers": "activityid", "systemusers": "systemuserid"}

    def delete(self, table, record_id):
        """Delete a record in the fake CRM (as a CRM user would) and log it for change tracking."""
        before = len(self.tables[table])
        self.tables[table] = [r for r in self.tables[table] if r[self.PK[table]] != record_id]
        if len(self.tables[table]) < before:
            self.version += 1
            self.deleted.setdefault(table, []).append((self.version, record_id))

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def _handler(self):
        fake = self
        pk = FakeDataverse.PK

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, headers=None):
                data = json.dumps(body).encode()
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.path == "/token":
                    n = int(self.headers.get("Content-Length", 0))
                    form = parse_qs(self.rfile.read(n).decode())
                    if form.get("client_secret", [""])[0] != fake.secret:
                        return self._send(401, {"error": "invalid_client"})
                    tok = f"tok{len(fake.tokens) + 1}"
                    fake.tokens.add(tok)
                    return self._send(200, {"access_token": tok, "token_type": "Bearer", "expires_in": 3600})
                return self._send(405, {"error": {"message": "read-only demo API"}})

            do_PATCH = do_DELETE = lambda self: self._send(405, {"error": {"message": "read-only demo API"}})

            def do_GET(self):
                u = urlparse(self.path)
                table = u.path.rsplit("/", 1)[-1]
                fake.calls.append((table, u.query))
                auth = self.headers.get("Authorization", "")
                if auth[7:] not in fake.tokens:
                    return self._send(401, {"error": {"message": "unauthorized"}})
                if table not in fake.tables:
                    return self._send(404, {"error": {"message": f"table {table} not found"}})
                for i, (t, code) in enumerate(fake.fault_plan):
                    if t == table:
                        fake.fault_plan.pop(i)
                        return self._send(code, {"error": {"message": "planned fault"}}, {"Retry-After": "0"})
                if table in fake.broken_tables:
                    return self._send(500, {"error": {"message": "server error"}})
                q = parse_qs(u.query)
                if "$deltatoken" in q:
                    since = int(q["$deltatoken"][0])
                    gone = [{"@odata.context": f"{fake.url}/api/data/v9.2/$metadata#{table}/$deletedEntity", "id": i,
                             "reason": "deleted"} for v, i in fake.deleted.get(table, []) if v > since]
                    keep = "&".join(f"{k}={quote(v[0])}" for k, v in q.items() if k != "$deltatoken")
                    return self._send(200, {"value": gone, "@odata.deltaLink": f"{fake.url}{u.path}?{keep}&$deltatoken={fake.version}"})
                rows = sorted(fake.tables[table], key=lambda r: (r.get("modifiedon") or "", r[pk[table]]))
                flt = q.get("$filter", [""])[0]
                if flt.startswith("modifiedon gt "):
                    since = flt[len("modifiedon gt "):]
                    rows = [r for r in rows if (r.get("modifiedon") or "") > since]
                prefer = self.headers.get("Prefer", "")
                size = int(prefer.split("odata.maxpagesize=")[1].split(",")[0]) if "odata.maxpagesize=" in prefer else fake.page_size
                skip = int(q.get("$skiptoken", ["0"])[0])
                page = rows[skip:skip + size]
                fields = q.get("$select", [""])[0].split(",") if q.get("$select") else None
                page = [{k: v for k, v in r.items() if (fields is None or k in fields) and k not in LABEL_FIELDS} for r in page]
                body = {"value": page}
                qs = "&".join(f"{k}={quote(v[0])}" for k, v in q.items() if k != "$skiptoken")
                if skip + size < len(rows):
                    body["@odata.nextLink"] = f"{fake.url}{u.path}?{qs}&$skiptoken={skip + size}"
                elif "odata.track-changes" in prefer:
                    body["@odata.deltaLink"] = f"{fake.url}{u.path}?{qs}&$deltatoken={fake.version}"
                return self._send(200, body)

        return Handler
