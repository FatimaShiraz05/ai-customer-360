"""Raw access to the test database for checks that compare the app with the tables: SQLite file or Postgres URL."""
import sqlite3

from c360 import pg

DB_ERRORS = (sqlite3.DatabaseError,)
try:
    import psycopg
    DB_ERRORS += (psycopg.Error,)
except ImportError:
    pass


def connect(target):
    return pg.PgConnection(str(target)) if pg.is_url(target) else sqlite3.connect(target)


def skip_on_pg(reason):
    import pytest
    return pytest.mark.skipif(pg.is_url(__import__("os").environ.get("C360_DATABASE_URL", "")), reason=reason)
