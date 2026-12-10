"""Back up or restore the app database (SQLite online backup: safe while the app is running).

Usage:
  python backup.py                  -> backups/c360-YYYYMMDD-HHMMSS.db, keeps the newest 14
  python backup.py --restore FILE   -> checks FILE, keeps a copy of the current database, then restores
Each backup is verified (integrity check, row counts) before it is kept.
"""
import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TABLES = ("organizations", "users", "memberships", "accounts", "orders", "cases", "audit_events")


def check(path):
    """Integrity check plus row counts of the main tables. Raises ValueError if the file is not a usable backup."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError(f"{path}: integrity check failed")
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    except sqlite3.DatabaseError as e:
        raise ValueError(f"{path}: not a usable backup ({e})") from None
    finally:
        con.close()


def backup(db, folder, keep=14, now=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"c360-{(now or datetime.now(timezone.utc)).strftime('%Y%m%d-%H%M%S')}.db"
    src, dst = sqlite3.connect(db), sqlite3.connect(out)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    counts = check(out)
    for old in sorted(folder.glob("c360-*.db"))[:-keep]:
        old.unlink()
    return out, counts


def restore(db, file):
    counts = check(file)                                  # refuse a broken file before touching anything
    db = Path(db)
    if db.exists():
        safety = db.with_name(db.stem + f".before-restore-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.db")
        shutil.copyfile(db, safety)
    src, dst = sqlite3.connect(file), sqlite3.connect(db)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    return counts


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--restore")
    ap.add_argument("--keep", type=int, default=14)
    a = ap.parse_args()
    db = os.environ.get("C360_DB", str(ROOT / "data" / "c360.db"))
    if a.restore:
        print("restored", restore(db, a.restore), "- restart the API")
    else:
        path, counts = backup(db, ROOT / "backups", a.keep)
        print(path, counts)
    sys.exit(0)
