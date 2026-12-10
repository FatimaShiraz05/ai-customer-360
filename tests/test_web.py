"""The Next.js build is served with a strict Content-Security-Policy and no path tricks."""
import base64
import hashlib
import re
from pathlib import Path

import pytest

OUT = Path(__file__).resolve().parents[1] / "frontend" / "out"
pytestmark = pytest.mark.skipif(not (OUT / "index.html").exists(), reason="run `npm run build` in frontend/ first")


def test_pages_are_served_with_hash_based_csp(client):
    for path in ["/", "/overview/", "/customer/", "/audit/"]:
        r = client.get(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        csp = r.headers["content-security-policy"]
        assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]          # no blanket inline scripts
        for body in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", r.text, re.S):
            digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            assert f"'sha256-{digest}'" in csp                                             # each inline script allowed by hash
        assert "frame-ancestors 'none'" in csp


def test_no_path_traversal_and_api_404_stays_json(client):
    assert client.get("/..%2f..%2fapp.py").status_code == 404
    assert client.get("/%2e%2e/requirements.txt").status_code == 404
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


def test_missing_trailing_slash_redirects(client):
    r = client.get("/overview", follow_redirects=False)
    assert r.status_code in (301, 302, 307) and r.headers["location"] == "/overview/"
