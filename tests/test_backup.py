"""Backups are consistent, verified, rotated, and a restore refuses a broken file and keeps the old database."""
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import backup
import rawdb  # noqa: E402

pytestmark = rawdb.skip_on_pg("file backups are for the SQLite database; Supabase has its own backups")


def test_backup_restore_round_trip(tmp_path, demo_db):
    live = tmp_path / "live.db"
    shutil.copyfile(demo_db, live)
    path, counts = backup.backup(live, tmp_path / "b")
    assert counts["accounts"] == sqlite3.connect(live).execute("SELECT COUNT(*) FROM accounts").fetchone()[0] > 0
    con = sqlite3.connect(live)
    con.execute("DELETE FROM orders")                                   # disaster: someone wipes a table
    con.commit()
    con.close()
    assert backup.restore(live, path)["orders"] > 0
    assert sqlite3.connect(live).execute("SELECT COUNT(*) FROM orders").fetchone()[0] == counts["orders"]
    assert list(tmp_path.glob("live.before-restore-*.db"))             # the damaged copy is kept, not overwritten


def test_backups_rotate(tmp_path, demo_db):
    t = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for i in range(5):
        backup.backup(demo_db, tmp_path / "b", keep=3, now=t + timedelta(days=i))
    assert len(list((tmp_path / "b").glob("c360-*.db"))) == 3


def test_restore_refuses_a_broken_file(tmp_path, demo_db):
    live = tmp_path / "live.db"
    shutil.copyfile(demo_db, live)
    before = sqlite3.connect(live).execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database at all" * 100)
    with pytest.raises(ValueError):
        backup.restore(live, bad)
    assert sqlite3.connect(live).execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == before
