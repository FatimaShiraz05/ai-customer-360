"""Sentiment and intent for support messages.

Two approaches are evaluated on the SAME held-out messages (templates never seen in training):
1. Baseline: TF-IDF + logistic regression (scikit-learn), trained on the training templates.
   Fast, gives a probability we can show as confidence.
2. Local LLM (gemma3:1b via Ollama), zero-shot, JSON answer checked by code.
Scores: precision, recall and F1 per class (sklearn.metrics). The model actually used in the app is
recorded with its version on every stored result.
"""
import json
import time

import requests
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.pipeline import make_pipeline

from . import synthetic

BASELINE_VERSION = "char-tfidf-logreg-v2"
LLM_MODEL = "gemma3:1b"
LLM_VERSION = f"{LLM_MODEL}-zero-shot-v1"
INTENTS = list(synthetic.TEMPLATES)
SENTIMENTS = ["negative", "neutral", "positive"]


def make_model(features="char"):
    """Character 2-5 grams were chosen over word 1-2 grams by leave-one-template-out cross-validation
    on the TRAINING templates only (see eval_nlp.py), never by looking at the test set."""
    vec = (TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True) if features == "char"
           else TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True))
    return make_pipeline(vec, LogisticRegression(max_iter=3000, class_weight="balanced"))


class Baseline:
    version = BASELINE_VERSION

    def __init__(self, train=None):
        train = train or synthetic.labelled_examples("train")
        texts = [x["text"] for x in train]
        self.sent, self.intent = make_model(), make_model()
        self.sent.fit(texts, [x["sentiment"] for x in train])
        self.intent.fit(texts, [x["intent"] for x in train])
        self.n_train = len(train)

    def predict(self, texts):
        out = []
        sp, ip = self.sent.predict_proba(texts), self.intent.predict_proba(texts)
        for s, i in zip(sp, ip):
            si, ii = s.argmax(), i.argmax()
            out.append({"sentiment": self.sent.classes_[si], "sentiment_conf": round(float(s[si]), 3),
                        "intent": self.intent.classes_[ii], "intent_conf": round(float(i[ii]), 3)})
        return out


LLM_PROMPT = """A business customer sent this message to their supplier.
Classify it.
intent: one of complaint, cancel_threat, question, change_request, praise
  - complaint: reports a problem (late, wrong, damaged, missing, overcharged, poor quality, no answer)
  - cancel_threat: says they may leave, switch supplier, stop or cancel buying
  - question: asks for information
  - change_request: asks to change an order, delivery, contact, payment or document
  - praise: thanks or compliments
sentiment: one of negative, neutral, positive
Answer only JSON: {{"intent": "...", "sentiment": "..."}}

Message: {text}"""


def check_llm(raw):
    try:
        d = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None, None, "not JSON"
    intent = str(d.get("intent", "")).strip().lower().replace(" ", "_")
    sent = str(d.get("sentiment", "")).strip().lower()
    if intent not in INTENTS or sent not in SENTIMENTS:
        return (intent if intent in INTENTS else None), (sent if sent in SENTIMENTS else None), "label not allowed"
    return intent, sent, "ok"


def llm_predict(text, url="http://127.0.0.1:11434/api/generate", timeout=120):
    t0 = time.perf_counter()
    r = requests.post(url, json={"model": LLM_MODEL, "prompt": LLM_PROMPT.format(text=text), "stream": False,
                                 "format": "json", "options": {"temperature": 0, "seed": 1}}, timeout=timeout)
    r.raise_for_status()
    intent, sent, status = check_llm(r.json()["response"])
    return {"intent": intent, "sentiment": sent, "status": status, "seconds": round(time.perf_counter() - t0, 2)}


def scores(y_true, y_pred, labels):
    y_pred = [p if p is not None else "(no answer)" for p in y_pred]
    rep = classification_report(y_true, y_pred, labels=labels, output_dict=True, zero_division=0)
    return {
        "per_class": {k: {m: round(v[m], 3) for m in ("precision", "recall", "f1-score", "support")} for k, v in rep.items() if k in labels},
        "macro_f1": round(rep["macro avg"]["f1-score"], 3),
        "accuracy": round(sum(a == b for a, b in zip(y_true, y_pred)) / len(y_true), 3),
        "confusion": {"labels": labels, "matrix": confusion_matrix(y_true, y_pred, labels=labels).tolist()},
    }
