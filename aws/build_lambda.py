"""Build dist/lambda.zip for AWS Lambda (python3.12, x86_64, Linux) on any OS, without Docker.

Usage: python aws/build_lambda.py [--invite EMAIL[:ROLE]] ...
  1. pip downloads Linux wheels for aws/requirements-lambda.txt into a clean folder
  2. a fresh demo database is built (fictional data); --invite adds an extra member to org-a (default role
     sales_manager) so a real Firebase account can sign in to staging. The zip is not committed.
  3. app code, the built Next.js pages (frontend/out) and the database are added
Run `npm run build` in frontend/ first.
"""
import argparse
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "lambda"
DIST = ROOT / "dist"
CODE = ["app.py", "lambda_handler.py", "c360", "static", "frontend/out", "reports"]
SKIP = {"__pycache__", ".pytest_cache", "*.log"}


def deps():
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--target", str(BUILD), "--platform", "manylinux2014_x86_64",
                    "--implementation", "cp", "--python-version", "3.12", "--only-binary=:all:", "--upgrade",
                    "--timeout", "120", "--retries", "5", "-r", str(ROOT / "aws" / "requirements-lambda.txt")], check=True)


def seed(invites):
    sys.path.insert(0, str(ROOT))
    import build_demo
    db = BUILD / "seed" / "c360.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    build_demo.main(db)
    con = sqlite3.connect(db)
    for i, inv in enumerate(invites):
        email, _, role = inv.partition(":")
        uid = f"u-invite{i + 1}"
        con.execute("INSERT INTO users (user_id, email, name, status) VALUES (?,?,?, 'active')", (uid, email.lower(), "Invited tester"))
        con.execute("INSERT INTO memberships VALUES (?, 'org-a', ?, 'active')", (uid, role or "sales_manager"))
    con.commit()
    con.close()


def copy_code():
    for item in CODE:
        src = ROOT / item
        if not src.exists():
            if item == "frontend/out":
                sys.exit("frontend/out is missing: run `npm run build` in frontend/ first")
            continue
        dst = BUILD / item
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*SKIP), dirs_exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


def zip_it():
    DIST.mkdir(exist_ok=True)
    out = DIST / "lambda.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(BUILD.rglob("*")):
            if f.is_file() and not SKIP.intersection(f.parts):
                z.write(f, f.relative_to(BUILD).as_posix())
    unzipped = sum(f.stat().st_size for f in BUILD.rglob("*") if f.is_file())
    print(f"{out}: {out.stat().st_size / 1e6:.1f} MB zipped, {unzipped / 1e6:.1f} MB unzipped (Lambda limit 250 MB)")
    if unzipped > 250e6:
        sys.exit("too big for a Lambda zip")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--invite", action="append", default=[], help="EMAIL[:ROLE] added to org-a in the bundled database")
    a = ap.parse_args()
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir(parents=True)
    deps()
    seed(a.invite)
    copy_code()
    zip_it()


if __name__ == "__main__":
    main()
