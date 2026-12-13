"""Every response carries the browser security headers; API answers can never be framed or run as a page."""
import pytest

EXPECTED = {
    "strict-transport-security": "max-age=63072000; includeSubDomains",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin-allow-popups",   # Firebase Google popup must still report back
    "cross-origin-resource-policy": "same-origin",
    "x-permitted-cross-domain-policies": "none",
}


@pytest.mark.parametrize("path", ["/api/health", "/api/auth/config", "/api/customers", "/api/does-not-exist", "/"])
def test_security_headers_on_every_response(client, path):
    r = client.get(path)
    for name, value in EXPECTED.items():
        assert r.headers.get(name) == value, (path, name)
    pp = r.headers["permissions-policy"]
    for feature in ("camera=()", "microphone=()", "geolocation=()", "payment=()"):
        assert feature in pp


def test_api_answers_cannot_load_or_be_framed(client):
    for path in ["/api/health", "/api/customers"]:          # 200 and 401
        r = client.get(path)
        assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
        assert r.headers["cache-control"] == "no-store"


def test_pages_block_plugins_and_framing(client):
    r = client.get("/")
    csp = r.headers["content-security-policy"]
    assert "object-src 'none'" in csp and "frame-ancestors 'none'" in csp and "base-uri 'self'" in csp


def test_head_request_on_a_page_is_allowed(client):
    r = client.head("/")
    assert r.status_code == 200 and r.headers["x-frame-options"] == "DENY"
