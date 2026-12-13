"""Postgres (Supabase) backend with the same small interface the app uses from sqlite3.

The app's SQL is written for SQLite. This module lets the same queries run on Postgres:
  * `?` placeholders become `%s` (and a literal `%` becomes `%%` when parameters are passed)
  * `INSERT OR IGNORE` becomes `ON CONFLICT DO NOTHING`
  * `INSERT OR REPLACE` becomes `ON CONFLICT (primary key) DO UPDATE SET ...` (column lists read from the catalog)
  * `LIKE` becomes `ILIKE` (SQLite's LIKE ignores case for ASCII; Postgres' does not)
  * the one `printf('%,.2f', ...)` becomes `to_char(...)`
  * rows can be read by position or by column name, like sqlite3.Row
  * numeric results come back as float, like SQLite
The schema is generated from db.SCHEMA so both databases keep the same tables; triggers and views are written for
Postgres below.
"""
import re

_INSERT_OR = re.compile(r"^\s*INSERT\s+OR\s+(REPLACE|IGNORE)\s+INTO\s+(\w+)", re.I)
_PRINTF = re.compile(r"printf\('%,\.2f',\s*([^)]*?)\)")
_LIKE = re.compile(r"(?<![A-Za-z_])LIKE(?=\s)")


class Row(tuple):
    """A result row readable as row[0] or row["name"], and convertible with dict(row) (like sqlite3.Row)."""

    def __new__(cls, values, names):
        r = super().__new__(cls, values)
        r._names = names
        return r

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._names.index(key))
            except ValueError:
                raise IndexError(f"No item with that key: {key}") from None
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


def _numeric_loader():
    """NUMERIC (e.g. SUM of integers) -> int when whole, float otherwise; SQLite gives int/float, never Decimal."""
    from psycopg.adapt import Loader

    class NumericLoader(Loader):
        def load(self, data):
            text = bytes(data).decode()
            return float(text) if any(c in text for c in ".eEN") else int(text)
    return NumericLoader


def _row_factory(cursor):
    names = [d.name for d in cursor.description] if cursor.description else []
    return lambda values: Row(values, names)


def _placeholders(sql, named=False):
    """`?` -> `%s` (or `:name` -> `%(name)s` when named) outside quoted strings, and `%` -> `%%` everywhere
    (psycopg's rule when parameters are passed)."""
    out, quote, i = [], None, 0
    while i < len(sql):
        ch = sql[i]
        i += 1
        if named and not quote and ch == ":" and i < len(sql) and (sql[i].isalpha() or sql[i] == "_") \
                and (i < 2 or sql[i - 2] != ":"):
            j = i
            while j < len(sql) and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            out.append(f"%({sql[i:j]})s")
            i = j
            continue
        if quote:
            out.append("%%" if ch == "%" else ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
    return "".join(out)


class PgConnection:
    def __init__(self, url):
        import psycopg                                   # only needed in Postgres mode
        self._con = psycopg.connect(url, row_factory=_row_factory, prepare_threshold=None, connect_timeout=10)
        self._con.adapters.register_loader("numeric", _numeric_loader())
        self._tables = {}

    # --- sqlite3-like interface -------------------------------------------------------------------------------
    def execute(self, sql, params=()):
        sql = self._translate(sql)
        named = isinstance(params, dict)
        if params:
            sql = _placeholders(sql, named)
            params = params if named else tuple(params)
        try:
            return self._con.execute(sql, params or None)
        except Exception:
            self._con.rollback()
            raise

    def executemany(self, sql, seq):
        seq = list(seq)
        named = bool(seq) and isinstance(seq[0], dict)
        sql = _placeholders(self._translate(sql), named)
        try:
            with self._con.cursor() as cur:
                cur.executemany(sql, seq if named else [tuple(p) for p in seq])
        except Exception:
            self._con.rollback()
            raise

    def executescript(self, script):
        self._con.execute(script)
        self._con.commit()

    def commit(self):
        self._con.commit()

    def rollback(self):
        self._con.rollback()

    def close(self):
        self._con.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._con.commit()
        else:
            self._con.rollback()
        return False

    # --- SQL translation --------------------------------------------------------------------------------------
    def _translate(self, sql):
        sql = _PRINTF.sub(r"to_char(\1, 'FM999,999,999,990.00')", sql)
        sql = _LIKE.sub("ILIKE", sql)
        m = _INSERT_OR.match(sql)
        if not m:
            return sql
        kind, table = m.group(1).upper(), m.group(2)
        sql = sql[:m.start()] + f"INSERT INTO {table}" + sql[m.end():]
        if kind == "IGNORE":
            return sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        cols, pk = self._table_info(table)
        sets = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols if c not in pk)
        action = f"DO UPDATE SET {sets}" if sets else "DO NOTHING"
        return sql.rstrip().rstrip(";") + f" ON CONFLICT ({', '.join(pk)}) {action}"

    def _table_info(self, table):
        if table not in self._tables:
            cols = [r[0] for r in self._con.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = %s "
                "ORDER BY ordinal_position", (table,))]
            pk = [r[0] for r in self._con.execute(
                "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
                "WHERE i.indrelid = %s::regclass AND i.indisprimary ORDER BY array_position(i.indkey, a.attnum)", (table,))]
            self._tables[table] = (cols, pk)
        return self._tables[table]


def schema(sqlite_schema):
    """Postgres DDL from the SQLite schema text: same tables and views; triggers rewritten in PL/pgSQL."""
    tables = sqlite_schema.split("CREATE TRIGGER", 1)[0]
    tables = tables.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    tables = re.sub(r"\bREAL\b", "DOUBLE PRECISION", tables)
    views = sqlite_schema.split("-- Curated KPI views", 1)[1]
    views = "-- Curated KPI views" + views
    views = views.replace("ROUND(AVG(s.probability), 3)", "ROUND(AVG(s.probability)::numeric, 3)")
    return tables + """
ALTER TABLE users ADD COLUMN IF NOT EXISTS firebase_uid TEXT;
CREATE OR REPLACE FUNCTION audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'audit log is append-only';
    END IF;
    IF OLD.ts >= to_char((now() AT TIME ZONE 'UTC') - interval '365 days', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') THEN
        RAISE EXCEPTION 'audit log is append-only (rows younger than 365 days cannot be removed)';
    END IF;
    RETURN OLD;
END $fn$;
DROP TRIGGER IF EXISTS audit_append_only ON audit_events;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON audit_events FOR EACH ROW EXECUTE FUNCTION audit_append_only();
""" + views


def is_url(target):
    return str(target).startswith(("postgres://", "postgresql://"))


def connect(url, sqlite_schema):
    con = PgConnection(url)
    con.executescript(schema(sqlite_schema))
    return con


def reset(url, sqlite_schema):
    """Drop the app's own tables and views (to build a fresh fictional demo database). Nothing else in the database."""
    views = re.findall(r"CREATE VIEW (\w+)", sqlite_schema)
    tables = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sqlite_schema)
    con = PgConnection(url)
    con.executescript(f"DROP VIEW IF EXISTS {', '.join(views)}; DROP TABLE IF EXISTS {', '.join(tables)} CASCADE;")
    con.close()


def seed_if_empty(url, sqlite_schema, seed_path):
    """First start on an empty Postgres: create the tables and copy the bundled fictional seed database into them.
    Does nothing when the database already has organizations, so real changes are never overwritten."""
    import sqlite3
    con = connect(url, sqlite_schema)
    try:
        if con.execute("SELECT COUNT(*) FROM organizations").fetchone()[0]:
            return False
        src = sqlite3.connect(seed_path)
        tables = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", sqlite_schema)
        for t in tables:
            cols = [r[1] for r in src.execute(f"PRAGMA table_info({t})")]
            rows = src.execute(f"SELECT {', '.join(cols)} FROM {t}").fetchall()
            if rows:
                con.executemany(f"INSERT INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", rows)
        for t, idc in (("insight_flags", "flag_id"), ("sync_runs", "run_id"), ("audit_events", "event_id")):
            con.execute(f"SELECT setval(pg_get_serial_sequence('{t}', '{idc}'), COALESCE((SELECT MAX({idc}) FROM {t}), 0) + 1, false)")
        con.commit()
        src.close()
        return True
    finally:
        con.close()
