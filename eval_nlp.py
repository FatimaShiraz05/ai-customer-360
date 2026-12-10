"""Evaluate sentiment + intent on held-out messages and write reports/nlp_eval.json.

python eval_nlp.py            baseline + local LLM (needs Ollama with gemma3:1b, ~15 min on a laptop CPU)
python eval_nlp.py --no-llm   baseline only
"""
import json
import sys
import time
from pathlib import Path

from c360 import nlp, synthetic

ROOT = Path(__file__).resolve().parent


def main(use_llm=True):
    train, test = synthetic.labelled_examples("train"), synthetic.labelled_examples("test")
    y_int, y_sent = [x["intent"] for x in test], [x["sentiment"] for x in test]
    # feature choice: leave-one-template-out CV on training data only
    from sklearn.model_selection import GroupKFold, cross_val_score
    groups = [x["template"].split("-")[1] for x in train]
    cv = {f: {lab: round(float(cross_val_score(nlp.make_model(f), [x["text"] for x in train], [x[lab] for x in train], groups=groups,
                                               cv=GroupKFold(7), scoring="f1_macro").mean()), 3) for lab in ("intent", "sentiment")}
          for f in ("word", "char")}
    print("CV on train (macro F1):", cv)
    t0 = time.perf_counter()
    base = nlp.Baseline(train)
    bp = base.predict([x["text"] for x in test])
    report = {
        "held_out": "templates 7-9 of every intent; the baseline was trained only on templates 0-6",
        "n_train": len(train), "n_test": len(test), "feature_selection_cv_on_train": cv,
        "baseline": {"version": nlp.BASELINE_VERSION, "seconds_total": round(time.perf_counter() - t0, 2),
                     "intent": nlp.scores(y_int, [p["intent"] for p in bp], nlp.INTENTS),
                     "sentiment": nlp.scores(y_sent, [p["sentiment"] for p in bp], nlp.SENTIMENTS),
                     "errors": [{"text": x["text"], "true": f"{x['intent']}/{x['sentiment']}",
                                 "pred": f"{p['intent']}/{p['sentiment']}", "conf": p["intent_conf"]}
                                for x, p in zip(test, bp) if (p["intent"], p["sentiment"]) != (x["intent"], x["sentiment"])]},
    }
    if use_llm:
        preds, t1 = [], time.perf_counter()
        for i, x in enumerate(test, 1):
            p = nlp.llm_predict(x["text"])
            preds.append(p)
            print(f"{i}/{len(test)} {p['intent']}/{p['sentiment']} ({p['status']}, {p['seconds']}s)", flush=True)
        report["llm"] = {"version": nlp.LLM_VERSION, "seconds_total": round(time.perf_counter() - t1, 1),
                         "seconds_per_message": round((time.perf_counter() - t1) / len(test), 2),
                         "answers_rejected_by_code": sum(1 for p in preds if p["status"] != "ok"),
                         "intent": nlp.scores(y_int, [p["intent"] for p in preds], nlp.INTENTS),
                         "sentiment": nlp.scores(y_sent, [p["sentiment"] for p in preds], nlp.SENTIMENTS),
                         "errors": [{"text": x["text"], "true": f"{x['intent']}/{x['sentiment']}",
                                     "pred": f"{p['intent']}/{p['sentiment']}", "status": p["status"]}
                                    for x, p in zip(test, preds) if (p["intent"], p["sentiment"]) != (x["intent"], x["sentiment"])]}
    old = ROOT / "reports" / "nlp_eval.json"
    if not use_llm and old.exists() and "llm" in json.loads(old.read_text(encoding="utf-8")):
        report["llm"] = json.loads(old.read_text(encoding="utf-8"))["llm"]      # keep the last (slow) LLM run
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "nlp_eval.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for k in ("baseline", "llm"):
        if k in report:
            print(k, "intent macro-F1", report[k]["intent"]["macro_f1"], "sentiment macro-F1", report[k]["sentiment"]["macro_f1"])


if __name__ == "__main__":
    main("--no-llm" not in sys.argv)
