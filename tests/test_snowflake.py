"""Snowflake layer without an account: the curated view SQL is run on the demo data, the adapter is driven through a
fake connector, and the role grants in the setup script are checked for least privilege."""
import re
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

import snowflake_load
from c360.warehouse import SnowflakeWarehouse, SqliteWarehouse, WarehouseError
import rawdb  # noqa: E402

SF = Path(__file__).resolve().parents[1] / "snowflake"


def statements(name):
    text = "\n".join(l for l in (SF / name).read_text().splitlines() if not l.strip().startswith("--"))
    return [s.strip() for s in text.split(";") if s.strip()]


def snowflake_views_on_sqlite(demo_db):
    """Build the RAW tables from the demo data exactly as snowflake_load sends them, then create the Snowflake
    CURATED views on top (dialect swaps only: TO_CHAR -> substr, schema names dropped, SECURE dropped)."""
    src = rawdb.connect(demo_db)
    sf = sqlite3.connect(":memory:")
    for stmt in statements("02_raw_tables.sql"):
        stmt = re.sub(r"C360\.RAW\.", "", stmt)
        stmt = re.sub(r"\b(STRING|TIMESTAMP_NTZ|DATE|FLOAT|NUMBER\(\d+,\d+\))", "TEXT", stmt).replace("IF NOT EXISTS ", "")
        sf.execute(stmt)
    for org in ("org-a", "org-b"):
        for table, (cols, query) in snowflake_load.TABLES.items():
            rows = [tuple(r) + ("2026-12-10T00:00:00",) for r in src.execute(query, (org,))]
            sf.executemany(f"INSERT INTO {table} ({cols}, LOADED_AT) VALUES ({', '.join('?' * (cols.count(',') + 2))})", rows)
    for stmt in statements("03_curated_views.sql"):
        if stmt.startswith("GRANT"):
            continue
        stmt = re.sub(r"TO_CHAR\(([\w.]+), 'YYYY-MM'\)", r"substr(\1, 1, 7)", stmt)
        stmt = re.sub(r"C360\.(RAW|CURATED)\.", "", stmt).replace("CREATE OR REPLACE SECURE VIEW", "CREATE VIEW")
        sf.execute(stmt)
    sf.row_factory = sqlite3.Row
    return SqliteWarehouse(sf)


@pytest.mark.parametrize("segment", ["", "Cafe", "Retail"])
def test_snowflake_views_match_the_app_and_raw_data(demo_db, segment):
    local = SqliteWarehouse(_row_con(demo_db))
    snow = snowflake_views_on_sqlite(demo_db)
    for org in ("org-a", "org-b"):        # rounded to 6 decimals: Postgres sums money exactly, SQLite in floating point
        assert _r(snow.monthly_sales(org, "2025-12", segment)) == _r(local.monthly_sales(org, "2025-12", segment))
        assert _r(snow.case_sentiment(org, "2025-12", segment)) == _r(local.case_sentiment(org, "2025-12", segment))
        assert _r(snow.segment_health(org)) == _r(local.segment_health(org))
    # and against the raw tables, no views at all
    con = rawdb.connect(demo_db)
    seg = " AND account_number IN (SELECT account_number FROM accounts WHERE org_id='org-a' AND segment=?)" if segment else ""
    raw = con.execute(f"SELECT substr(order_date,1,7), COUNT(*), SUM(amount_sen) FROM orders WHERE org_id='org-a' "
                      f"AND order_date >= '2025-12'{seg} GROUP BY 1 ORDER BY 1", [segment] if segment else []).fetchall()
    got = snow.monthly_sales("org-a", "2025-12", segment)
    assert [(m["month"], m["orders"], round(m["sales_rm"] * 100)) for m in got] == [(a, b, c) for a, b, c in raw]


def _r(rows):
    return [{k: round(v, 6) if isinstance(v, float) else v for k, v in r.items()} for r in rows]


def _row_con(path):
    c = rawdb.connect(path)
    if isinstance(c, sqlite3.Connection):
        c.row_factory = sqlite3.Row
    return c


def test_views_never_mix_organizations(demo_db):
    snow = snowflake_views_on_sqlite(demo_db)
    con = rawdb.connect(demo_db)
    for org in ("org-a", "org-b"):
        own = con.execute("SELECT COUNT(*) FROM accounts WHERE org_id=?", (org,)).fetchone()[0]
        assert sum(r["accounts"] for r in snow.segment_health(org)) == own
        own_orders = con.execute("SELECT COUNT(*) FROM orders WHERE org_id=?", (org,)).fetchone()[0]
        assert sum(m["orders"] for m in snow.monthly_sales(org, "0000")) == own_orders


def test_loader_sends_no_personal_data():
    for cols, query in snowflake_load.TABLES.values():
        for banned in ("name", "email", "phone", "description", "title", "owner"):
            assert banned not in cols.lower() and banned not in query.lower().split("from")[0]


class FakeCursor:
    def __init__(self, log, fail):
        self.log, self.fail, self.description = log, fail, None

    def execute(self, sql, params=None):
        if self.fail:
            self.fail.pop()
            raise ConnectionError("session expired")
        self.log.append((sql, list(params or [])))
        self.description = [("MONTH",), ("ORDERS",), ("SALES_RM",), ("BUYING_ACCOUNTS",)]

    def fetchall(self):
        return [("2026-11", Decimal("40"), Decimal("12345.50"), Decimal("30"))]

    def close(self):
        pass


@pytest.fixture
def fake_snowflake(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = tmp_path / "reader.p8"
    key.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    calls, log, fail = [], [], []

    class Con:
        def cursor(self):
            return FakeCursor(log, fail)

    def connect(**kw):
        calls.append(kw)
        return Con()
    wh = SnowflakeWarehouse({"account": "xy12345.ap-southeast-1", "user": "C360_APP_SVC", "private_key_file": str(key)},
                            connect=connect)
    return wh, calls, log, fail


def test_adapter_signs_in_with_reader_role_and_binds_org(fake_snowflake):
    wh, calls, log, _ = fake_snowflake
    out = wh.monthly_sales("org-a", "2026-01", "Cafe")
    kw = calls[0]
    assert kw["role"] == "C360_APP_READER" and kw["schema"] == "CURATED" and kw["paramstyle"] == "qmark"
    assert kw["session_parameters"]["QUERY_TAG"] == "c360-api" and isinstance(kw["private_key"], bytes)
    assert "password" not in kw
    sql, params = log[0]
    assert params == ["org-a", "2026-01", "Cafe"] and "org-a" not in sql             # values bound, never pasted into SQL
    assert out == [{"month": "2026-11", "orders": 40, "sales_rm": 12345.5, "buying_accounts": 30}]
    assert wh.info()["type"] == "snowflake" and wh.info()["last_query_ms"] is not None


def test_adapter_reconnects_once_then_reports_a_short_error(fake_snowflake):
    wh, calls, log, fail = fake_snowflake
    fail.append(1)
    assert wh.segment_health("org-a")                       # first try fails, reconnect succeeds
    assert len(calls) == 2
    fail.extend([1, 1])
    with pytest.raises(WarehouseError) as e:
        wh.segment_health("org-a")
    assert "ConnectionError" in str(e.value) and "expired" not in str(e.value)


def test_adapter_refuses_a_query_without_org_scope(fake_snowflake):
    wh, _, log, _ = fake_snowflake
    with pytest.raises(WarehouseError):
        wh._query("SELECT * FROM kpi_segment_health", [])
    assert log == []


def test_setup_script_is_least_privilege():
    grants = [s for s in statements("01_setup.sql") if s.startswith("GRANT")]
    reader = [g for g in grants if g.endswith("ROLE C360_APP_READER")]
    loader = [g for g in grants if g.endswith("ROLE C360_LOADER")]
    assert reader and loader
    assert not any("RAW" in g for g in reader)                                      # reader never sees raw rows
    assert all(g.startswith(("GRANT USAGE", "GRANT SELECT")) for g in reader)       # and can only read
    assert not any("CURATED" in g or "MONITOR" in g for g in loader)                # loader cannot read the views
    assert not any("ACCOUNTADMIN" in g or "ALL PRIVILEGES" in g for g in grants)
    setup = (SF / "01_setup.sql").read_text()
    assert "CREDIT_QUOTA" in setup and "DO SUSPEND" in setup and "AUTO_SUSPEND = 60" in setup
    assert "TYPE = SERVICE" in setup and "PASSWORD" not in setup.upper().replace("NO PASSWORD", "")


def test_overview_reports_which_warehouse_answered(client, login):
    d = client.get("/api/overview", headers=login("u-ben", "org-a")).json()
    assert d["warehouse"]["type"].startswith("sqlite") and d["monthly_sales"] and d["segments"]


class LoaderCursor:
    def __init__(self, log, fail_on=None):
        self.log, self.fail_on = log, fail_on

    def execute(self, sql, params=None):
        self.log.append((sql, params))

    def executemany(self, sql, rows):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("insert failed")
        self.log.append((sql, len(rows)))

    def close(self):
        pass


def test_loader_refreshes_one_org_in_one_transaction(demo_db):
    log = []
    sf = type("C", (), {"cursor": lambda self: LoaderCursor(log)})()
    counts = snowflake_load.load_org(rawdb.connect(demo_db), sf, "org-b", now="2026-12-10T00:00:00")
    assert log[0][0] == "BEGIN" and log[-1][0] == "COMMIT"
    deletes = [p for s, p in log if s.startswith("DELETE")]
    assert len(deletes) == 5 and all(p == ["org-b"] for p in deletes)             # never touches another org
    assert counts["ACCOUNTS"] == 70 and counts["ORDERS"] > 0


def test_loader_rolls_back_on_failure(demo_db):
    log = []
    sf = type("C", (), {"cursor": lambda self: LoaderCursor(log, fail_on="CASES")})()
    with pytest.raises(RuntimeError):
        snowflake_load.load_org(rawdb.connect(demo_db), sf, "org-a")
    assert log[-1][0] == "ROLLBACK" and not any(s == "COMMIT" for s, _ in log)
