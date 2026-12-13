"""Build the demo end to end:
1. app database with 2 organizations, users, roles and support assignments
2. ERP orders imported from sample/orders_<org>.csv
3. CRM data synced from a FAKE Dataverse API (one per organization) through the read-only adapter
4. sentiment + intent for every case (NLP model recorded with its version)
5. churn model trained and evaluated per organization (time-based split), current estimates stored
6. suggested next steps
Run: python build_demo.py     -> data/c360.db, reports/churn_eval_<org>.json
"""
import csv
import json
import sys
from pathlib import Path

from c360 import churn, crm_sync, db, nlp, recommend, security, synthetic
from c360.mock_dataverse import FakeDataverse

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "c360.db"


def write_orders_csv(org_id, orders):
    p = ROOT / "sample" / f"orders_{org_id}.csv"
    p.parent.mkdir(exist_ok=True)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["order_id", "accountnumber", "order_date", "amount_sen"])
        w.writeheader()
        w.writerows(orders)
    return p


def import_orders(con, org_id, path):
    with path.open(encoding="utf-8") as f, con:
        rows = [(org_id, r["order_id"], r["accountnumber"], r["order_date"], int(r["amount_sen"]), "ERP CSV (synthetic)")
                for r in csv.DictReader(f)]
        con.executemany("INSERT OR REPLACE INTO orders VALUES (?,?,?,?,?,?)", rows)
    return len(rows)


def run_nlp(con, org_id, model):
    cases = con.execute("SELECT crm_id, description FROM cases WHERE org_id=?", (org_id,)).fetchall()
    preds = model.predict([c["description"] or "" for c in cases])
    stamp = security.iso()
    with con:
        con.executemany("INSERT OR REPLACE INTO case_nlp VALUES (?,?,?,?,?,?,?,?)",
                        [(org_id, c["crm_id"], p["sentiment"], p["sentiment_conf"], p["intent"], p["intent_conf"], model.version, stamp)
                         for c, p in zip(cases, preds)])
    return len(cases)


def main(path=DB):
    if db.pg.is_url(path):
        db.pg.reset(str(path), db.SCHEMA)          # fresh fictional data: drop only the app's own tables
    elif Path(path).exists():
        Path(path).unlink()
    con = db.connect(path)
    with con:
        for org_id, cfg in synthetic.ORGS.items():
            con.execute("INSERT INTO organizations VALUES (?,?,?,?,?)", (org_id, cfg["name"], cfg["about"], "active", None))
        con.executemany("INSERT INTO users (user_id, email, name, status) VALUES (?,?,?,?)", synthetic.USERS)
        con.executemany("INSERT INTO memberships VALUES (?,?,?,?)", synthetic.MEMBERSHIPS)
        for org_id in synthetic.ORGS:
            con.executemany("INSERT INTO settings VALUES (?,?,?)", [
                (org_id, "nlp_model", nlp.BASELINE_VERSION), (org_id, "stale_after_hours", "24"),
                (org_id, "retention_days_briefs", "90"), (org_id, "retention_days_audit", "365"),
                (org_id, "retention_days_crm_copy", "removed at the next sync after deletion in the CRM")])
    model = nlp.Baseline()
    (ROOT / "reports").mkdir(exist_ok=True)
    for org_id in synthetic.ORGS:
        g = synthetic.generate_org(org_id)
        with con:
            con.executemany("INSERT INTO assignments VALUES (?,?,?)", [(org_id, u, n) for u, n in g["assignments"]])
            con.execute("UPDATE organizations SET crm_env_url=? WHERE org_id=?", (g["env_url"], org_id))
        n_orders = import_orders(con, org_id, write_orders_csv(org_id, g["orders"]))
        with FakeDataverse(g["crm"], page_size=100) as fake:
            reader = crm_sync.DataverseReader(fake.url, fake.token_url, "c360-demo-app", fake.secret, page_size=100)
            run = crm_sync.run_sync(con, org_id, reader, triggered_by="build_demo")
        security.audit(con, "build_demo", org_id, "crm_sync", "dataverse", run["status"], json.loads(run["counts"]))
        n_cases = run_nlp(con, org_id, model)
        m, thr, rep = churn.train_and_evaluate(con, org_id)
        n_scores = churn.score_current(con, org_id, m, thr, synthetic.AS_OF)
        n_recs = recommend.build(con, org_id, synthetic.AS_OF)
        (ROOT / "reports" / f"churn_eval_{org_id}.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
        with con:
            con.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", (org_id, "churn_threshold", str(thr)))
            con.execute("INSERT OR REPLACE INTO settings VALUES (?,?,?)", (org_id, "churn_model", churn.MODEL_VERSION))
        t = rep["test"]
        print(f"{org_id}: orders {n_orders}, sync {run['status']} {run['counts']}, cases classified {n_cases}, "
              f"scores {n_scores}, recommendations {n_recs}")
        print(f"   churn test rows {rep['rows']['test']} (base rate {rep['base_rate']['test']}): "
              f"rule PR-AUC {t['rule_baseline']['pr_auc']} P {t['rule_baseline']['precision']} R {t['rule_baseline']['recall']} | "
              f"tree PR-AUC {t['tree_model']['pr_auc']} P {t['tree_model']['precision']} R {t['tree_model']['recall']} thr {t['tree_model']['threshold']}")
    con.close()


if __name__ == "__main__":
    main(*(sys.argv[1:2] or [DB]))
