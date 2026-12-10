"""Analytics warehouse: where the dashboard's curated aggregate views live.

Two backends run the SAME queries against views of the same shape:
  * SqliteWarehouse   - the demo's local views (c360/db.py)
  * SnowflakeWarehouse - C360.CURATED views in Snowflake (snowflake/03_curated_views.sql), read with the
    least-privilege role C360_APP_READER using key-pair sign-in.

Every query is scoped by a bound ORG_ID parameter; _query refuses SQL that does not filter on it.
"""
import time
from pathlib import Path

MONTHLY_SALES = """SELECT month, SUM(orders) AS orders, SUM(sales_rm) AS sales_rm, SUM(buying_accounts) AS buying_accounts
FROM kpi_monthly_sales WHERE org_id = ? AND month >= ?{seg} GROUP BY month ORDER BY month"""
CASE_SENTIMENT = """SELECT month, SUM(cases) AS cases, SUM(negative) AS negative, SUM(neutral) AS neutral, SUM(positive) AS positive
FROM kpi_case_monthly WHERE org_id = ? AND month >= ?{seg} GROUP BY month ORDER BY month"""
SEGMENT_HEALTH = """SELECT segment, accounts, high_risk, medium_risk, inactive, avg_churn_estimate
FROM kpi_segment_health WHERE org_id = ? ORDER BY segment"""


class WarehouseError(Exception):
    pass


def _num(v):
    """Snowflake returns Decimal for sums; the API sends plain numbers."""
    if v is None or isinstance(v, (int, float, str)):
        return v
    f = float(v)
    return int(f) if f.is_integer() else f


class Warehouse:
    kind = "base"

    def __init__(self):
        self.last_ms = None

    def _execute(self, sql, params):                      # -> list of dicts with lowercase keys
        raise NotImplementedError

    def _query(self, sql, params):
        if "org_id = ?" not in sql.lower():
            raise WarehouseError("refused: query is not scoped to one organization")
        t = time.perf_counter()
        out = [{k.lower(): _num(v) for k, v in r.items()} for r in self._execute(sql, params)]
        self.last_ms = round((time.perf_counter() - t) * 1000)
        return out

    def monthly_sales(self, org_id, start_month, segment=""):
        seg = " AND segment = ?" if segment else ""
        return self._query(MONTHLY_SALES.format(seg=seg), [org_id, start_month] + ([segment] if segment else []))

    def case_sentiment(self, org_id, start_month, segment=""):
        seg = " AND segment = ?" if segment else ""
        return self._query(CASE_SENTIMENT.format(seg=seg), [org_id, start_month] + ([segment] if segment else []))

    def segment_health(self, org_id):
        return self._query(SEGMENT_HEALTH, [org_id])

    def info(self):
        return {"type": self.kind, "last_query_ms": self.last_ms}


class SqliteWarehouse(Warehouse):
    kind = "sqlite (local demo views)"

    def __init__(self, con):
        super().__init__()
        self.con = con

    def _execute(self, sql, params):
        return [dict(r) for r in self.con.execute(sql, params)]


def load_private_key(path):
    """PKCS#8 PEM private key file -> DER bytes, the form the Snowflake connector takes."""
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    return key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


class SnowflakeWarehouse(Warehouse):
    """Reads C360.CURATED as C360_APP_READER. `connect` is injectable so tests can run without an account."""
    kind = "snowflake"

    def __init__(self, cfg, connect=None):
        super().__init__()
        self.cfg = cfg
        self._connect = connect
        self._con = None

    def _connection(self):
        if self._con is None:
            if self._connect is None:
                import snowflake.connector
                self._connect = snowflake.connector.connect
            self._con = self._connect(
                account=self.cfg["account"], user=self.cfg["user"], private_key=load_private_key(self.cfg["private_key_file"]),
                role=self.cfg.get("role", "C360_APP_READER"), warehouse=self.cfg.get("warehouse", "C360_WH"),
                database=self.cfg.get("database", "C360"), schema="CURATED", paramstyle="qmark",
                session_parameters={"QUERY_TAG": "c360-api", "STATEMENT_TIMEOUT_IN_SECONDS": 30},
                login_timeout=20, network_timeout=30, application="ai-customer-360")
        return self._con

    def _execute(self, sql, params):
        for attempt in (1, 2):                             # one reconnect if the session expired
            try:
                cur = self._connection().cursor()
                try:
                    cur.execute(sql, params)
                    names = [d[0] for d in cur.description]
                    return [dict(zip(names, r)) for r in cur.fetchall()]
                finally:
                    cur.close()
            except Exception as e:                         # connector errors vary; report a short, safe message
                self._con = None
                if attempt == 2:
                    raise WarehouseError(f"Snowflake query failed ({type(e).__name__})") from e

    def credits_by_day(self):
        """Daily credits on C360_WH for the last ~35 days (C360.MONITOR view; ACCOUNT_USAGE lags a few hours)."""
        rows = self._execute("SELECT day, credits FROM C360.MONITOR.WAREHOUSE_CREDITS_DAILY ORDER BY day", [])
        return [{"day": str(r.get("DAY", r.get("day"))), "credits": _num(r.get("CREDITS", r.get("credits")))} for r in rows]

    def info(self):
        return {"type": self.kind, "account": self.cfg["account"], "role": self.cfg.get("role", "C360_APP_READER"),
                "warehouse": self.cfg.get("warehouse", "C360_WH"), "database": f'{self.cfg.get("database", "C360")}.CURATED',
                "last_query_ms": self.last_ms}
