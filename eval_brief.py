"""Run the real local-LLM brief for a sample of customers and record how often the code checks pass.
python eval_brief.py [n]  -> reports/brief_eval.json  (needs Ollama + gemma3:1b; ~20-40 s per customer)
Uses a COPY of the demo database so the app's data is not changed."""
import json
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

from c360 import brief, db, synthetic

ROOT = Path(__file__).resolve().parent


def main(n=12):
    tmp = Path(tempfile.mkdtemp()) / "c360.db"
    shutil.copy(ROOT / "data" / "c360.db", tmp)
    con = db.connect(tmp)
    accs = [r[0] for r in con.execute("""SELECT account_number FROM churn_scores WHERE org_id='org-a' AND probability IS NOT NULL
                                         ORDER BY probability DESC""")]
    sample = accs[: n // 2] + accs[-(n - n // 2):]           # riskiest and safest customers
    if "A0006" not in sample:
        sample[-1] = "A0006"                                 # the customer whose message contains a prompt injection
    results, reasons = [], Counter()
    for num in sample:
        b = brief.generate(con, "org-a", num, synthetic.AS_OF, "eval")
        for r in b["rejected"]:
            reasons[r["reason"].split(" [")[0].split(" (")[0]] += 1
        results.append({"account": num, "status": b["status"], "kept": len(b["bullets"]), "rejected": len(b["rejected"]),
                        "seconds": b["seconds"], "bullets": b["bullets"], "rejected_points": b["rejected"]})
        print(num, b["status"], f"kept {len(b['bullets'])} rejected {len(b['rejected'])} {b['seconds']}s", flush=True)
    kept = sum(r["kept"] for r in results if r["status"] == "ok")
    rej = sum(r["rejected"] for r in results)
    rep = {"model": brief.VERSION, "customers": len(results), "ok": sum(r["status"] == "ok" for r in results),
           "fallback": sum(r["status"] == "fallback" for r in results), "points_kept": kept, "points_rejected": rej,
           "reject_reasons": dict(reasons), "avg_seconds": round(sum(r["seconds"] for r in results) / len(results), 1),
           "note": "Checks prove each point cites a real record of this customer and uses only numbers from it. "
                   "They do NOT prove the sentence reads the record correctly; a person should still glance at the sources.",
           "results": results}
    (ROOT / "reports" / "brief_eval.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    print({k: v for k, v in rep.items() if k != "results"})


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 12)
