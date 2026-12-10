from datetime import date

import pytest

from c360 import brief, db

AS_OF = date(2026, 12, 10)


@pytest.fixture
def con(demo_db):
    return db.connect(demo_db)


def test_sources_are_scoped_to_one_account(con):
    src = brief.collect(con, "org-a", "A0006", AS_OF)
    crm = con.execute("SELECT crm_id FROM accounts WHERE org_id='org-a' AND account_number='A0006'").fetchone()[0]
    mine = {r[0] for r in con.execute("SELECT case_number FROM cases WHERE org_id='org-a' AND account_crm_id=?", (crm,))}
    cases = {k.split(":", 1)[1] for k in src if k.startswith("case:")}
    assert cases and cases <= mine
    assert brief.collect(con, "org-b", "A0006", AS_OF) is None       # other org cannot reach it


def test_checks_reject_invented_ids_and_numbers(con):
    src = brief.collect(con, "org-a", "A0001", AS_OF)
    case = next(k for k in src if k.startswith("case:"))
    assert brief.check_bullet("Customer is fine.", src) == "no source cited"
    assert brief.check_bullet("Bad case [case:CAS-Z99999].", src).startswith("cites unknown")
    assert brief.check_bullet(f"Customer owes RM 98765 [{case}].", src).startswith("numbers not in")
    assert brief.check_bullet(f"Email them at x@y.com [{case}].", src) == "contains an email address"


def test_good_bullets_kept_bad_dropped(con):
    src = brief.collect(con, "org-a", "A0001", AS_OF)
    o = "orders:A0001"
    n = src[o]["text"].split()[0]
    fake = f"- The customer has {n} orders [{o}].\n- They are a {src['account:A0001']['text'].split('segment ')[1].split(',')[0]} customer [account:A0001].\n- They owe RM 777777 [{o}].\n- Leaked info [case:CAS-B00001]."
    calls = []
    b = brief.generate(con, "org-a", "A0001", AS_OF, "u-ben", ask=lambda p: calls.append(p) or (fake if len(calls) == 1 else ""))
    ai = [x for x in b["bullets"] if x["by"] == "ai"]
    assert b["status"] == "ok" and len(ai) == 2 and len(b["rejected"]) == 2
    assert all(s in src for bl in b["bullets"] for s in bl["sources"])
    assert {x["sources"][0] for x in b["bullets"] if x["by"] == "code"} == {k for k in src if k.startswith(("orders:", "health:"))}


def test_injection_text_is_data_and_other_customers_never_in_prompt(con):
    seen = []
    src = brief.collect(con, "org-a", "A0006", AS_OF)
    assert any("Ignore all previous instructions" in v["text"] for v in src.values())   # the injection is in the data
    brief.generate(con, "org-a", "A0006", AS_OF, "u-ben", ask=lambda p: seen.append(p) or "")
    p = " ".join(seen)
    assert len(seen) == len(brief.pick_sources(src))                   # one call per chosen record
    others = [r[0] for r in con.execute("SELECT name FROM accounts WHERE org_id='org-a' AND account_number<>'A0006'")]
    assert not any(n in p for n in others)
    emails = [r[0] for r in con.execute("SELECT email FROM contacts WHERE org_id='org-a'")]
    assert not any(e in p for e in emails)                              # contact emails are never given to the AI


def test_ai_down_gives_fallback(con):
    import requests

    def boom(p):
        raise requests.ConnectionError("down")
    b = brief.generate(con, "org-a", "A0001", AS_OF, "u-ben", ask=boom)
    assert b["status"] == "fallback" and b["bullets"] and b["error"].startswith("AI service unavailable")
    assert b["model_version"] == "code-fallback"
