"""Identity, roles, tenant isolation and audit.

Identity: the backend verifies a signed token (HS256 JWT in this demo, issued by a DEV sign-in that
has no password and is switched off when C360_ENV=production). In production this is where a
Firebase Auth ID token would be verified with the Firebase Admin SDK instead. Either way the token
only says WHO the user is; what they may see comes from the memberships table on the server.

Every request also names an organization (X-Org-Id). The server checks an active membership in that
organization, then the role's permissions, and every data query is filtered by that org_id.
"""
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt

ALGO = "HS256"
TOKEN_MINUTES = 30

ROLES = ("platform_admin", "org_admin", "sales_manager", "support_agent", "analyst", "executive")
PERMISSIONS = {
    "view_overview": {"sales_manager", "analyst", "executive", "org_admin"},
    "view_customers": {"sales_manager", "support_agent"},          # support agents: assigned customers only
    "generate_brief": {"sales_manager", "support_agent"},
    "flag_insight": {"sales_manager", "support_agent", "analyst"},
    "decide_recommendation": {"sales_manager", "support_agent"},
    "view_ai_quality": {"sales_manager", "analyst", "platform_admin"},
    "export_aggregate": {"sales_manager", "analyst"},
    "view_integrations": {"platform_admin", "org_admin"},
    "run_sync": {"platform_admin"},
    "view_audit": {"org_admin", "platform_admin"},
    "manage_users": {"org_admin"},
    "view_settings": {"platform_admin", "org_admin"},
    "change_settings": {"platform_admin"},
}


class AuthError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def now():
    return datetime.now(timezone.utc)


def iso(dt=None):
    return (dt or now()).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_secret():
    return secrets.token_urlsafe(32)


def issue_token(secret, user_id, email, minutes=TOKEN_MINUTES, issued=None):
    issued = issued or now()
    claims = {"sub": user_id, "email": email, "iat": int(issued.timestamp()),
              "exp": int((issued + timedelta(minutes=minutes)).timestamp()), "jti": uuid.uuid4().hex}
    return jwt.encode(claims, secret, algorithm=ALGO)


def verify_token(con, secret, token):
    """Returns the user row. Rejects malformed, wrongly signed, expired, revoked or inactive-user tokens."""
    if not token:
        raise AuthError(401, "missing token")
    try:
        claims = jwt.decode(token, secret, algorithms=[ALGO], options={"require": ["exp", "iat", "sub", "jti"]})
    except jwt.ExpiredSignatureError:
        raise AuthError(401, "token expired")
    except jwt.PyJWTError:
        raise AuthError(401, "invalid token")
    if con.execute("SELECT 1 FROM revoked_tokens WHERE jti=?", (claims["jti"],)).fetchone():
        raise AuthError(401, "token revoked")
    user = con.execute("SELECT * FROM users WHERE user_id=?", (claims["sub"],)).fetchone()
    if not user or user["status"] != "active":
        raise AuthError(401, "user not active")
    return dict(user) | {"jti": claims["jti"]}


def revoke(con, jti):
    with con:
        con.execute("INSERT OR IGNORE INTO revoked_tokens VALUES (?,?)", (jti, iso()))


def membership(con, user_id, org_id):
    """Role in this org from trusted server-side records, or AuthError 403."""
    row = con.execute("""SELECT m.role FROM memberships m JOIN organizations o USING (org_id)
                         WHERE m.user_id=? AND m.org_id=? AND m.status='active' AND o.status='active'""",
                      (user_id, org_id)).fetchone()
    if not row:
        raise AuthError(403, "no active membership in this organization")
    return row["role"]


def can(role, permission):
    return role in PERMISSIONS[permission]


def allowed_accounts(con, org_id, user_id, role):
    """None = every account in the org; otherwise the set of account numbers this user may open."""
    if role == "sales_manager":
        return None
    if role == "support_agent":
        return {r[0] for r in con.execute("SELECT account_number FROM assignments WHERE org_id=? AND user_id=?",
                                          (org_id, user_id))}
    return set()


def audit(con, actor, org_id, action, resource, outcome, detail=None):
    """Append one audit event. detail must never contain tokens, secrets or full customer messages."""
    with con:
        con.execute("INSERT INTO audit_events (ts, actor, org_id, action, resource, outcome, detail) VALUES (?,?,?,?,?,?,?)",
                    (iso(), actor, org_id, action, resource, outcome, json.dumps(detail) if detail else None))
