"""Themes of support messages, found by plain keyword rules (code, not AI).

A message can have several themes. Rules are deliberately simple and listed here so anyone can check
why a message got a theme. They were written by reading the synthetic templates, so on real messages
they will miss wording they do not know; treat counts as a rough guide.
"""
import re

RULES = {
    "Delivery": r"\b(deliver\w*|late|driver|arriv\w*|rain)\b",
    "Billing & invoices": r"\b(invoice\w*|charged|credit note|statement|payment|pay|bank transfer)\b",
    "Product quality": r"\b(quality|damaged|wrong|worse)\b",
    "Pricing": r"\b(price\w*|discount|cheaper|better price|match it|quotes?)\b",
    "Stock & availability": r"\b(stock|available|availability|missing|out of stock)\b",
    "Leaving / cancelling": r"\b(another supplier|other suppliers?|switch|cancel\w*|closing our account|stop our|new supplier|different supplier|continue buying|mistakes)\b",
    "Responsiveness": r"\b(nobody|no one|answer\w*|called|reply|quick\w*)\b",
}
_COMPILED = {k: re.compile(v, re.I) for k, v in RULES.items()}


def of(text):
    return [k for k, rx in _COMPILED.items() if rx.search(text or "")]


def count(texts):
    out = {}
    for t in texts:
        for k in of(t):
            out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))
