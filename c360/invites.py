"""Let named people into the demo org (org-a) of a staging database.

Used by aws/build_lambda.py (--invite) and, at Lambda cold start, by lambda_handler.py from the C360_INVITES
environment variable ("email[:role],email[:role]"), so the public package can ship without anyone's email.
"""
ROLES = {"org_admin", "sales_manager", "support_agent", "analyst", "executive"}


def parse(text):
    """'a@x.com:analyst, b@y.com' -> [('a@x.com', 'analyst'), ('b@y.com', 'sales_manager')]"""
    out = []
    for item in (text or "").split(","):
        email, _, role = item.strip().partition(":")
        if not email:
            continue
        role = role.strip() or "sales_manager"
        if "@" not in email or role not in ROLES:
            raise ValueError(f"bad invite: {item.strip()!r}")
        out.append((email.strip().lower(), role))
    return out


def add(con, invites):
    """Insert each (email, role) as an active member of org-a, skipping emails already present. Returns count added."""
    added = 0
    for email, role in invites:
        if con.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            continue
        n = con.execute("SELECT COUNT(*) FROM users WHERE user_id LIKE 'u-invite%'").fetchone()[0]
        uid = f"u-invite{n + 1}"
        con.execute("INSERT INTO users (user_id, email, name, status) VALUES (?,?,?, 'active')", (uid, email, "Invited tester"))
        con.execute("INSERT INTO memberships VALUES (?, 'org-a', ?, 'active')", (uid, role))
        added += 1
    con.commit()
    return added
