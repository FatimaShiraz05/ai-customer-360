"""Customer health: an explainable rule score and a churn estimate from a small tree model.

Outcome (what we predict): the customer places NO order in the 90 days after a cutoff date.
Features use only information dated BEFORE the cutoff (no future leakage).
Time-based split with gaps so no label window overlaps the next period:
  train cutoffs  2025-04-01 .. 2025-12-01   (label windows end by 2026-03-01)
  validation     2026-03-01, 2026-04-01     (end by 2026-07-01)  -> picks the alert threshold
  test           2026-07-01 .. 2026-09-01   (end by 2026-11-30)  -> reported once
Models compared on the same test rows: rule score (baseline) vs HistGradientBoosting (tree).
Each organization gets its own model (tenant data is never pooled).
"""
import json
from datetime import date, timedelta
from statistics import median

from .versions import CHURN_MODEL_VERSION
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, brier_score_loss, precision_score, recall_score

HORIZON = 90
TRAIN = [date(2025, m, 1) for m in range(4, 13)]
VALID = [date(2026, 3, 1), date(2026, 4, 1)]
TEST = [date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1)]
FEATURES = ["days_since_last", "quiet_ratio", "orders_90", "spend_ratio", "neg_cases_90", "cancel_threats_90",
            "open_cases_7d", "csat_avg_180", "activities_90"]
MODEL_VERSION = CHURN_MODEL_VERSION


def load(con, org_id):
    """Everything the features need, read once (all scoped to one org)."""
    orders, cases, acts = {}, {}, {}
    for r in con.execute("SELECT account_number, order_date, amount_sen FROM orders WHERE org_id=? ORDER BY order_date", (org_id,)):
        orders.setdefault(r[0], []).append((date.fromisoformat(r[1]), r[2]))
    acc_by_crm = {r[0]: r[1] for r in con.execute("SELECT crm_id, account_number FROM accounts WHERE org_id=?", (org_id,))}
    for r in con.execute("""SELECT c.account_crm_id, c.opened, c.resolved, c.csat, n.sentiment, n.intent, c.case_number
                            FROM cases c LEFT JOIN case_nlp n ON n.org_id=c.org_id AND n.case_crm_id=c.crm_id
                            WHERE c.org_id=?""", (org_id,)):
        num = acc_by_crm.get(r[0])
        if num:
            cases.setdefault(num, []).append({"opened": date.fromisoformat(r[1]), "resolved": date.fromisoformat(r[2]) if r[2] else None,
                                              "csat": r[3], "sentiment": r[4], "intent": r[5], "case_number": r[6]})
    for r in con.execute("SELECT account_crm_id, day FROM activities WHERE org_id=?", (org_id,)):
        num = acc_by_crm.get(r[0])
        if num and r[1]:
            acts.setdefault(num, []).append(date.fromisoformat(r[1]))
    return {"orders": orders, "cases": cases, "acts": acts, "accounts": sorted(acc_by_crm.values())}


def features_at(data, num, t):
    """Feature dict for one account at cutoff t, or None if not an active customer at t."""
    o = [(d, a) for d, a in data["orders"].get(num, []) if d < t]
    if len(o) < 3:
        return None
    last = o[-1][0]
    days_since = (t - last).days
    if days_since > 120:
        return None                                    # already gone before t: not a churn candidate
    year = [d for d, _ in o if (t - d).days <= 365]
    gaps = [(b - a).days for a, b in zip(year, year[1:])] or [30]
    usual = max(median(gaps), 1)
    last90 = sum(a for d, a in o if (t - d).days <= 90)
    prev90 = sum(a for d, a in o if 90 < (t - d).days <= 180)
    cs = [c for c in data["cases"].get(num, []) if c["opened"] < t]
    recent = [c for c in cs if (t - c["opened"]).days <= 90]
    csats = [c["csat"] for c in cs if c["csat"] and c["resolved"] and c["resolved"] < t and (t - c["resolved"]).days <= 180]
    return {
        "days_since_last": days_since,
        "usual_gap": usual,
        "quiet_ratio": round(days_since / usual, 3),
        "orders_90": sum(1 for d, _ in o if (t - d).days <= 90),
        "spend_ratio": round(min(last90 / prev90, 3.0), 3) if prev90 else 1.0,
        "neg_cases_90": sum(1 for c in recent if c["sentiment"] == "negative"),
        "cancel_threats_90": sum(1 for c in recent if c["intent"] == "cancel_threat"),
        "open_cases_7d": sum(1 for c in cs if (t - c["opened"]).days > 7 and (c["resolved"] is None or c["resolved"] >= t)),
        "csat_avg_180": round(sum(csats) / len(csats), 2) if csats else 4.0,
        "activities_90": sum(1 for d in data["acts"].get(num, []) if d < t and (t - d).days <= 90),
    }


def label_at(data, num, t):
    return int(not any(t <= d < t + timedelta(days=HORIZON) for d, _ in data["orders"].get(num, [])))


def rule_score(f):
    """Explainable baseline. Returns (score 0-100, [(points, reason)])."""
    r = []
    q, usual, days = f["quiet_ratio"], f["usual_gap"], f["days_since_last"]
    if q >= 3:
        r.append((40, f"No order for {days} days; usually every {usual:g} days"))
    elif q >= 2:
        r.append((25, f"No order for {days} days; usually every {usual:g} days"))
    elif q >= 1.5:
        r.append((10, f"Next order is late: {days} days since the last (usual {usual:g})"))
    if f["spend_ratio"] <= 0.5:
        r.append((20, f"Spend in the last 90 days is {round(f['spend_ratio'] * 100)}% of the 90 days before"))
    elif f["spend_ratio"] <= 0.75:
        r.append((10, f"Spend in the last 90 days is {round(f['spend_ratio'] * 100)}% of the 90 days before"))
    if f["cancel_threats_90"]:
        r.append((min(30, 15 * f["cancel_threats_90"]), f"{f['cancel_threats_90']} message(s) about leaving or cancelling (90 days)"))
    if f["neg_cases_90"]:
        r.append((min(20, 10 * f["neg_cases_90"]), f"{f['neg_cases_90']} negative message(s) in 90 days"))
    if f["open_cases_7d"]:
        r.append((min(20, 10 * f["open_cases_7d"]), f"{f['open_cases_7d']} case(s) open for more than 7 days"))
    if f["csat_avg_180"] < 3:
        r.append((10, f"Average satisfaction {f['csat_avg_180']} / 5 (180 days)"))
    return min(100, sum(p for p, _ in r)), r


def dataset(data, cutoffs):
    X, y, rule, keys = [], [], [], []
    for t in cutoffs:
        for num in data["accounts"]:
            f = features_at(data, num, t)
            if f is None:
                continue
            X.append([f[k] for k in FEATURES])
            y.append(label_at(data, num, t))
            rule.append(rule_score(f)[0] / 100)
            keys.append((num, t.isoformat()))
    return np.array(X, dtype=float), np.array(y), np.array(rule), keys


def _threshold(y, p, min_recall=0.7):
    """Highest threshold whose recall is still >= min_recall (on validation data)."""
    best = 0.5
    for thr in sorted(set(np.round(p, 3)), reverse=True):
        if recall_score(y, p >= thr, zero_division=0) >= min_recall:
            best = float(thr)
            break
    return best


def _calibration(y, p, bins=5):
    edges = np.quantile(p, np.linspace(0, 1, bins + 1))
    out = []
    for i in range(bins):
        lo, hi = edges[i], edges[i + 1]
        m = (p >= lo) & ((p <= hi) if i == bins - 1 else (p < hi))
        if m.sum():
            out.append({"from": round(float(lo), 3), "to": round(float(hi), 3), "n": int(m.sum()),
                        "mean_predicted": round(float(p[m].mean()), 3), "observed_rate": round(float(y[m].mean()), 3)})
    return out


def _metrics(y, p, thr):
    pred = p >= thr
    return {"pr_auc": round(float(average_precision_score(y, p)), 3), "threshold": round(thr, 3),
            "precision": round(float(precision_score(y, pred, zero_division=0)), 3),
            "recall": round(float(recall_score(y, pred, zero_division=0)), 3),
            "flagged": int(pred.sum()), "brier": round(float(brier_score_loss(y, p)), 4), "calibration": _calibration(y, p)}


def train_and_evaluate(con, org_id):
    data = load(con, org_id)
    Xtr, ytr, _, _ = dataset(data, TRAIN)
    Xva, yva, rva, _ = dataset(data, VALID)
    Xte, yte, rte, _ = dataset(data, TEST)
    model = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.08, max_iter=150, min_samples_leaf=20,
                                           l2_regularization=1.0, random_state=0)
    model.fit(Xtr, ytr)
    pva, pte = model.predict_proba(Xva)[:, 1], model.predict_proba(Xte)[:, 1]
    thr_model, thr_rule = _threshold(yva, pva), _threshold(yva, rva)
    report = {
        "org_id": org_id, "model_version": MODEL_VERSION, "outcome": f"no order in the {HORIZON} days after the cutoff",
        "features": FEATURES,
        "split": {"train": [d.isoformat() for d in TRAIN], "validation": [d.isoformat() for d in VALID], "test": [d.isoformat() for d in TEST]},
        "rows": {"train": len(ytr), "validation": len(yva), "test": len(yte)},
        "base_rate": {"train": round(float(ytr.mean()), 3), "test": round(float(yte.mean()), 3)},
        "threshold_rule": "highest threshold with validation recall >= 0.70",
        "test": {"rule_baseline": _metrics(yte, rte, thr_rule), "tree_model": _metrics(yte, pte, thr_model)},
    }
    return model, thr_model, report


def score_current(con, org_id, model, threshold, as_of):
    data = load(con, org_id)
    rows = []
    for num in data["accounts"]:
        f = features_at(data, num, as_of)
        if f is None:
            o = data["orders"].get(num, [])
            last = o[-1][0].isoformat() if o else None
            sig = [(0, f"No order since {last}" if last else "No orders")]
            rows.append((org_id, num, None, "inactive", None, json.dumps({"signals": sig, "features": None}), MODEL_VERSION, as_of.isoformat()))
            continue
        p = float(model.predict_proba(np.array([[f[k] for k in FEATURES]], dtype=float))[0, 1])
        score, reasons = rule_score(f)
        band = "high" if p >= threshold else "medium" if p >= threshold / 2 else "low"
        rows.append((org_id, num, round(p, 3), band, score, json.dumps({"signals": reasons, "features": f}), MODEL_VERSION, as_of.isoformat()))
    with con:
        con.execute("DELETE FROM churn_scores WHERE org_id=?", (org_id,))
        con.executemany("INSERT INTO churn_scores VALUES (?,?,?,?,?,?,?,?)", rows)
    return len(rows)
