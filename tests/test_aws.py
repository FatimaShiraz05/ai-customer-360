"""AWS staging without an AWS account: the template is linted and checked for least privilege, the secrets loader is
driven through a fake Secrets Manager, and the Lambda handler is invoked with API Gateway HTTP API events."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from c360 import aws_secrets
import rawdb  # noqa: E402

pytestmark = rawdb.skip_on_pg("Lambda package and public demo run on the bundled SQLite seed")

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "aws" / "template.yaml"


def load_template():
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    def tag(loader, suffix, node):                     # keep CloudFormation short tags (!Ref, !Sub, ...) as plain data
        if isinstance(node, yaml.ScalarNode):
            return {suffix: loader.construct_scalar(node)}
        if isinstance(node, yaml.SequenceNode):
            return {suffix: loader.construct_sequence(node, deep=True)}
        return {suffix: loader.construct_mapping(node, deep=True)}
    Loader.add_multi_constructor("!", tag)
    return yaml.load(TEMPLATE.read_text(), Loader=Loader)


def test_template_passes_cfn_lint():
    exe = shutil.which("cfn-lint") or str(Path(sys.executable).parent / ("cfn-lint.exe" if os.name == "nt" else "cfn-lint"))
    if not Path(exe).exists() and not shutil.which("cfn-lint"):
        pytest.skip("cfn-lint not installed")
    r = subprocess.run([exe, str(TEMPLATE)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_lambda_role_is_least_privilege():
    t = load_template()["Resources"]
    stmts = [s for p in t["FunctionRole"]["Properties"]["Policies"] for s in p["PolicyDocument"]["Statement"]]
    actions = {a for s in stmts for a in ([s["Action"]] if isinstance(s["Action"], str) else s["Action"])}
    assert actions == {"logs:CreateLogStream", "logs:PutLogEvents", "secretsmanager:GetSecretValue"}
    assert all(s["Resource"] != "*" for s in stmts)                          # scoped to its own log group and secret
    secret = next(s for s in stmts if s["Action"] == "secretsmanager:GetSecretValue")
    assert secret["Resource"] == {"Ref": "AppSecret"}


def test_staging_settings_are_safe():
    t = load_template()["Resources"]
    env = t["Function"]["Properties"]["Environment"]["Variables"]
    params = load_template()["Parameters"]
    assert env["C360_ENV"] == {"Ref": "Mode"} and params["Mode"]["Default"] == "staging"
    assert env["C360_AUTH"] == {"If": ["PublicDemo", "dev", "firebase"]}          # Firebase unless the public demo
    assert env["C360_INVITES"] == {"If": ["PublicDemo", "", {"Ref": "InviteEmails"}]}   # no real emails in the public demo
    assert set(params["Mode"]["AllowedValues"]) == {"staging", "public-demo"}
    assert "C360_TOKEN_SECRET" not in env                                     # comes from Secrets Manager, never plain env
    assert t["AppSecret"]["Properties"]["GenerateSecretString"]["GenerateStringKey"] == "token_secret"
    assert t["LogGroup"]["Properties"]["RetentionInDays"] == 30
    assert t["Stage"]["Properties"]["DefaultRouteSettings"]["ThrottlingRateLimit"] <= 10
    rule = t["RetentionSchedule"]["Properties"]
    assert rule["ScheduleExpression"].startswith("cron(") and json.loads(rule["Targets"][0]["Input"]) == {"c360_task": "retention"}
    assert t["ErrorAlarm"]["Properties"]["AlarmActions"] and t["Budget"]["Type"] == "AWS::Budgets::Budget"


class FakeSM:
    def __init__(self, payload=None, error=None):
        self.payload, self.error, self.asked = payload, error, []

    def get_secret_value(self, SecretId):
        self.asked.append(SecretId)
        if self.error:
            raise self.error
        return {"SecretString": json.dumps(self.payload)}


def test_secrets_loader_reads_token_and_writes_key_privately(tmp_path):
    sm = FakeSM({"token_secret": "t" * 64, "snowflake_private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"})
    s = aws_secrets.load("arn:aws:secretsmanager:ap-southeast-1:111122223333:secret:c360/app", client=sm, key_dir=tmp_path)
    assert s["token_secret"] == "t" * 64 and sm.asked == ["arn:aws:secretsmanager:ap-southeast-1:111122223333:secret:c360/app"]
    key = Path(s["snowflake_key_file"])
    assert key.read_text().startswith("-----BEGIN PRIVATE KEY-----")
    if os.name != "nt":
        assert oct(key.stat().st_mode & 0o777) == "0o600"


def test_secrets_loader_fails_closed_without_leaking(tmp_path):
    with pytest.raises(aws_secrets.SecretsError) as e:
        aws_secrets.load("arn", client=FakeSM(error=RuntimeError("AccessDenied: token=abc123")), key_dir=tmp_path)
    assert "abc123" not in str(e.value) and "RuntimeError" in str(e.value)
    with pytest.raises(aws_secrets.SecretsError):
        aws_secrets.load("arn", client=FakeSM({"token_secret": "short"}), key_dir=tmp_path)
    assert aws_secrets.load("arn", client=FakeSM({"token_secret": "x" * 40}), key_dir=tmp_path)["snowflake_key_file"] is None


HANDLER_SCRIPT = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import lambda_handler

def event(path, method="GET", headers=None, body=None):
    return {"version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
            "headers": {"host": "abc123.execute-api.ap-southeast-1.amazonaws.com", **(headers or {})},
            "requestContext": {"http": {"method": method, "path": path, "sourceIp": "203.0.113.9", "protocol": "HTTP/1.1"},
                               "domainName": "abc123.execute-api.ap-southeast-1.amazonaws.com", "stage": "$default",
                               "requestId": "r1", "accountId": "111122223333", "apiId": "abc123", "timeEpoch": 0},
            "isBase64Encoded": False, "body": body}

out = {}
r = lambda_handler.handler(event("/api/health"), None)
out["health"] = [r["statusCode"], json.loads(r["body"])]
r = lambda_handler.handler(event("/api/auth/config"), None)
out["config"] = json.loads(r["body"])
r = lambda_handler.handler(event("/api/dev/login", "POST", {"content-type": "application/json"}, '{"user_id": "u-ben"}'), None)
out["dev_login"] = r["statusCode"]
r = lambda_handler.handler(event("/api/customers"), None)
out["no_token"] = r["statusCode"]
r = lambda_handler.handler(event("/overview/"), None)
out["page"] = [r["statusCode"], r["headers"].get("content-security-policy", ""), "<html" in (r.get("body") or "")]
out["db"] = os.path.exists(os.environ["C360_DB"])
out["retention"] = lambda_handler.handler({"c360_task": "retention"}, None)
import sqlite3
out["invited"] = sqlite3.connect(os.environ["C360_DB"]).execute(
    "SELECT u.email, m.org_id, m.role FROM users u JOIN memberships m USING (user_id) WHERE u.user_id LIKE 'u-invite%'").fetchall()
print(json.dumps(out))
"""


def test_lambda_handler_serves_api_and_pages(tmp_path, demo_db):
    if not (ROOT / "frontend" / "out" / "index.html").exists():
        pytest.skip("frontend not built")
    pytest.importorskip("mangum")
    seed = tmp_path / "seed.db"
    shutil.copyfile(demo_db, seed)
    env = {**os.environ, "C360_SEED_DB": str(seed), "C360_DB": str(tmp_path / "run" / "c360.db"), "C360_ENV": "staging",
           "C360_AUTH": "firebase", "C360_TOKEN_SECRET": "s" * 48, "FIREBASE_PROJECT_ID": "ai-customer-360-demo",
           "FIREBASE_API_KEY": "public-web-key", "FIREBASE_AUTH_DOMAIN": "ai-customer-360-demo.firebaseapp.com",
           "C360_INVITES": "Tester@Example.com:analyst, second@example.com"}
    env.pop("C360_SECRET_ARN", None)
    r = subprocess.run([sys.executable, "-c", HANDLER_SCRIPT, str(ROOT)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["health"][0] == 200 and out["health"][1]["env"] == "staging"
    assert out["config"]["mode"] == "firebase" and out["config"]["firebase"]["projectId"] == "ai-customer-360-demo"
    assert out["dev_login"] == 404 and out["no_token"] == 401                 # no passwordless login on AWS
    assert out["page"][0] == 200 and "frame-ancestors 'none'" in out["page"][1] and out["page"][2]
    assert out["db"]                                                         # seed copied to the writable path
    assert out["retention"]["ok"] and "org-a" in out["retention"]["purged"]  # the daily schedule's event
    assert sorted(out["invited"]) == [["second@example.com", "org-a", "sales_manager"],   # deploy-time invites
                                      ["tester@example.com", "org-a", "analyst"]]


def test_invite_parsing_rejects_bad_input_and_skips_duplicates(demo_db, tmp_path):
    import sqlite3

    from c360 import invites
    assert invites.parse("") == []
    for bad in ("no-at-sign", "a@b.com:platform_admin", "a@b.com:owner"):   # platform_admin can't be granted this way
        with pytest.raises(ValueError):
            invites.parse(bad)
    db = tmp_path / "x.db"
    shutil.copyfile(demo_db, db)
    con = sqlite3.connect(db)
    assert invites.add(con, invites.parse("new@example.com")) == 1
    assert invites.add(con, invites.parse("NEW@example.com:analyst")) == 0  # already there: not added twice


def test_staging_refuses_to_start_without_firebase_or_shared_secret(tmp_path, demo_db):
    base = {**os.environ, "C360_DB": str(demo_db), "C360_ENV": "staging"}
    for extra, msg in (({"C360_AUTH": "dev", "C360_TOKEN_SECRET": "s" * 48}, "needs C360_AUTH=firebase"),
                       ({"C360_AUTH": "firebase", "C360_TOKEN_SECRET": ""}, "needs a configured C360_TOKEN_SECRET")):
        r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import app"],
                           capture_output=True, text=True, env={**base, **extra}, cwd=tmp_path)
        assert r.returncode != 0 and msg in r.stderr


def test_api_does_not_load_scikit_learn(tmp_path, demo_db):
    """Keeps the Lambda package small: models are trained offline, the API only reads their outputs."""
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); import app; print('sklearn' in sys.modules)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "C360_DB": str(demo_db)}, cwd=tmp_path)
    assert r.stdout.strip().endswith("False"), r.stderr[-500:]


PUBLIC_SCRIPT = HANDLER_SCRIPT.split("out = {}")[0] + """
import sqlite3
out = {}
out["config"] = json.loads(lambda_handler.handler(event("/api/auth/config"), None)["body"])
r = lambda_handler.handler(event("/api/dev/login", "POST", {"content-type": "application/json"}, '{"user_id": "u-ben"}'), None)
out["dev_login"] = r["statusCode"]
db = os.environ["C360_DB"]
out["invited"] = sqlite3.connect(db).execute("SELECT COUNT(*) FROM users WHERE user_id LIKE 'u-invite%'").fetchone()[0]
c = sqlite3.connect(db); c.execute("UPDATE accounts SET name='changed by a visitor' WHERE account_number='A0001'"); c.commit(); c.close()
out["early"] = lambda_handler.reset_if_due(lambda_handler._last_reset + 60)          # 1 minute later: nothing happens
out["due"] = lambda_handler.reset_if_due(lambda_handler._last_reset + 31 * 60)       # after 30 minutes: reset
out["name"] = sqlite3.connect(db).execute("SELECT name FROM accounts WHERE account_number='A0001'").fetchone()[0]
print(json.dumps(out))
"""


def test_public_demo_lets_demo_users_in_ignores_invites_and_resets(tmp_path, demo_db):
    if not (ROOT / "frontend" / "out" / "index.html").exists():
        pytest.skip("frontend not built")
    pytest.importorskip("mangum")
    seed = tmp_path / "seed.db"
    shutil.copyfile(demo_db, seed)
    env = {**os.environ, "C360_SEED_DB": str(seed), "C360_DB": str(tmp_path / "run" / "c360.db"), "C360_ENV": "public-demo",
           "C360_AUTH": "dev", "C360_TOKEN_SECRET": "s" * 48, "C360_INVITES": "real.person@example.com"}
    env.pop("C360_SECRET_ARN", None)
    r = subprocess.run([sys.executable, "-c", PUBLIC_SCRIPT, str(ROOT)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["config"]["mode"] == "dev" and out["config"]["public_demo"] is True
    assert out["dev_login"] == 200
    assert out["invited"] == 0                                    # invites are ignored: no real email in the public copy
    assert out["early"] is False and out["due"] is True
    assert out["name"] != "changed by a visitor"                 # the seed came back


def test_public_demo_refuses_firebase_mode_and_random_secret(tmp_path, demo_db):
    base = {**os.environ, "C360_DB": str(demo_db), "C360_ENV": "public-demo"}
    for extra, msg in (({"C360_AUTH": "firebase", "C360_TOKEN_SECRET": "s" * 48}, "public-demo uses the demo users"),
                       ({"C360_AUTH": "dev", "C360_TOKEN_SECRET": ""}, "needs a configured C360_TOKEN_SECRET")):
        r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import app"],
                           capture_output=True, text=True, env={**base, **extra}, cwd=tmp_path)
        assert r.returncode != 0 and msg in r.stderr
