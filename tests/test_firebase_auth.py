"""Firebase ID-token sign-in: Google's checks, invite-only access, uid binding.

Uses a locally generated RSA key in place of Google's, so the exact same verification code runs
without a network call or a real Firebase project."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from c360 import firebase_auth

PROJECT = "c360-test-project"
KID = "test-kid-1"
_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUB = _key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def make_token(email="ben@bekalan.example.com", uid="firebase-uid-ben", key=_key, kid=KID, **over):
    now = int(time.time())
    claims = {"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT, "sub": uid, "email": email,
              "iat": now, "exp": now + 3600, "auth_time": now, "firebase": {"sign_in_provider": "password"}}
    claims.update(over)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture()
def firebase_mode(client, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "AUTH_MODE", "firebase")
    monkeypatch.setitem(app_module.FIREBASE, "projectId", PROJECT)
    monkeypatch.setattr(app_module, "FIREBASE_KEYS", firebase_auth.KeyCache(fetch=lambda: ({KID: PUB}, 3600)))
    yield app_module


def test_good_token_gives_session_and_access(client, firebase_mode):
    r = client.post("/api/auth/firebase", json={"id_token": make_token()})
    assert r.status_code == 200
    h = {"Authorization": "Bearer " + r.json()["token"], "X-Org-Id": "org-a"}
    assert client.get("/api/overview", headers=h).status_code == 200            # role still from memberships
    assert client.get("/api/me", headers=h).json()["user_id"] == "u-ben"
    assert client.get("/api/auth/config").json() == {"mode": "firebase", "firebase": firebase_mode.FIREBASE, "public_demo": False}


@pytest.mark.parametrize("token,reason", [
    (lambda: make_token(key=_other), "invalid"),                                  # signed by someone else
    (lambda: make_token(kid="unknown"), "unknown signing key"),
    (lambda: make_token(aud="another-project"), "invalid"),
    (lambda: make_token(iss="https://securetoken.google.com/another-project"), "invalid"),
    (lambda: make_token(exp=int(time.time()) - 600, iat=int(time.time()) - 4000), "expired"),
    (lambda: make_token(sub=""), "missing user id"),
    (lambda: make_token(auth_time=int(time.time()) + 3600), "future"),
    (lambda: jwt.encode({"sub": "x", "aud": PROJECT}, "k" * 32, algorithm="HS256", headers={"kid": KID}), "algorithm"),
    (lambda: "not-a-token-at-all-really", "malformed"),
])
def test_bad_tokens_are_rejected(client, firebase_mode, token, reason):
    r = client.post("/api/auth/firebase", json={"id_token": token()})
    assert r.status_code == 401 and reason in r.json()["detail"]


def test_uninvited_or_inactive_email_gets_nothing(client, firebase_mode):
    r = client.post("/api/auth/firebase", json={"id_token": make_token(email="stranger@gmail.com", uid="u-x")})
    assert r.status_code == 403
    r = client.post("/api/auth/firebase", json={"id_token": make_token(email="ivan@bekalan.example.com", uid="u-ivan-fb")})
    assert r.status_code == 403                                                    # deactivated demo user


def test_email_is_bound_to_first_firebase_account(client, firebase_mode):
    ok = client.post("/api/auth/firebase", json={"id_token": make_token(email="CHEN@bekalan.example.com", uid="fb-chen-1")})
    assert ok.status_code == 200                                                   # email match ignores case
    other = client.post("/api/auth/firebase", json={"id_token": make_token(email="chen@bekalan.example.com", uid="fb-chen-2")})
    assert other.status_code == 403 and "different" in other.json()["detail"]


def test_dev_login_is_off_in_firebase_mode(client, firebase_mode):
    assert client.post("/api/dev/login", json={"user_id": "u-ben"}).status_code == 404
    assert client.get("/api/dev/users").status_code == 404


def test_firebase_endpoint_is_off_in_dev_mode(client):
    assert client.post("/api/auth/firebase", json={"id_token": make_token()}).status_code == 404
