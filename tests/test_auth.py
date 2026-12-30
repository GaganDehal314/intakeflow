"""Who gets in, and what they may do."""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from conftest import make_pipeline
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from intakeflow import api
from intakeflow.api import create_app
from intakeflow.auth import check_password, hash_password
from intakeflow.config import AuthConfig

H = {"X-Requested-With": "intakeflow"}
PW = "correct horse battery"


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    for k in ("INTAKEFLOW_API_TOKEN", "INTAKEFLOW_ADMIN_EMAIL", "INTAKEFLOW_ADMIN_PASSWORD"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def p(tmp_path, script):
    return make_pipeline(tmp_path, "purchase_order", script)


def web(app, host="http://localhost", headers=H) -> TestClient:
    return TestClient(app, base_url=host, headers=headers, follow_redirects=False)


def signed_in(app, email, password=PW) -> TestClient:
    c = web(app)
    r = c.post("/api/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def team(p):
    app = create_app(p, start_workers=False)
    admin = web(app)
    assert admin.post("/api/users", json={"email": "Boss@Acme.com", "role": "admin", "password": PW}).status_code == 201
    for who in ("viewer", "reviewer"):
        assert admin.post("/api/users", json={"email": f"{who}@acme.com", "role": who, "password": PW}).status_code == 201
    app.state.boss = admin
    return app


def test_passwords_are_hashed_with_their_own_salt():
    a, b = hash_password(PW), hash_password(PW)
    assert a != b and PW not in a and check_password(PW, a) and not check_password("x", a) and not check_password(PW, None)


def test_a_local_install_needs_no_sign_in_but_only_locally(p):
    app = create_app(p, start_workers=False)
    assert web(app).get("/api/session").json()["role"] == "admin"
    assert web(app, "http://evil.example").get("/api/jobs").status_code == 401  # DNS rebinding
    assert web(app).get("/api/jobs", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 401
    assert web(app, headers={}).post("/api/poll").status_code == 403  # another website posting a form


def test_a_reachable_install_is_claimed_with_the_code_from_the_log(p, caplog):
    app = create_app(p, local_only=False, start_workers=False)
    code = app.state.auth.setup_code
    assert code in caplog.text
    c = web(app)
    assert c.get("/api/session").json()["setup_needed"] and c.get("/api/jobs").status_code == 401
    body = {"email": "a@acme.com", "password": PW, "name": "A"}
    assert c.post("/api/setup", json={**body, "code": "guess"}).status_code == 403
    assert c.post("/api/setup", json={**body, "code": code, "password": "short"}).status_code == 400
    assert c.post("/api/setup", json={**body, "code": code}).status_code == 200
    assert c.get("/api/users").status_code == 200
    assert web(app).post("/api/setup", json={**body, "email": "b@acme.com", "code": code}).status_code == 409


def test_first_admin_from_the_environment(p, monkeypatch):
    monkeypatch.setenv("INTAKEFLOW_ADMIN_EMAIL", "ops@acme.com")
    monkeypatch.setenv("INTAKEFLOW_ADMIN_PASSWORD", PW)
    app = create_app(p, local_only=False, start_workers=False)
    assert app.state.auth.setup_code == "" and signed_in(app, "OPS@acme.com").get("/api/users").status_code == 200


def test_roles(team):
    v, r, a = (signed_in(team, f"{x}@acme.com") for x in ("viewer", "reviewer", "boss"))
    got = {}
    for name, c in (("viewer", v), ("reviewer", r), ("admin", a)):
        got[name] = [c.get("/api/jobs").status_code, c.post("/api/jobs/x/approve").status_code, c.get("/api/users").status_code,
                     c.put("/api/reference/items", files={"file": ("a.csv", "")}).status_code]
    assert got == {"viewer": [200, 403, 403, 403], "reviewer": [200, 404, 403, 403], "admin": [200, 404, 200, 400]}
    assert "password_hash" not in a.get("/api/users").text


def test_only_a_reviewer_teaches_layout_rules(team):
    codes = {}
    for x in ("viewer", "reviewer"):
        c = signed_in(team, f"{x}@acme.com")
        got = c.get("/api/layouts").json()
        codes[x] = (got["can_edit"], c.put(f"/api/layouts/{got['type']}", json=got["state"]).status_code)
    assert codes == {"viewer": (False, 403), "reviewer": (True, 200)}


def test_every_route_needs_a_sign_in(team):
    public = {"/health", "/api/session", "/api/login", "/api/logout", "/api/setup", "/auth/sso", "/auth/callback", "/ui/{name}", "/layouts", "/{path:path}", "/api/{rest:path}"}
    c = web(team)
    assert c.get("/layouts").text == (Path(api.__file__).parent / "ui" / "layouts.html").read_text(encoding="utf-8")  # an empty page, like "/": what it shows comes from /api/layouts
    checked = 0
    for route in team.routes:
        if route.path in public or not hasattr(route, "methods"):
            continue
        path = route.path
        for part in ("job_id", "upload_id", "lid", "uid", "kid", "name", "table"):
            path = path.replace("{" + part + "}", "x")
        path = path.replace("{number}", "1")
        for m in route.methods - {"HEAD"}:
            files = {"files": ("a.pdf", b"%PDF")} if path == "/api/upload" else {"file": ("a", b"a")} if "reference/x" in path else None
            assert c.request(m, path, files=files, json=None if files else {}).status_code == 401, (m, path)
            checked += 1
    assert checked > 25


def test_other_websites_cannot_use_a_session(team):
    c = signed_in(team, "boss@acme.com")
    assert c.post("/api/keys", json={"name": "x"}, headers={"X-Requested-With": ""}).status_code == 403
    assert c.post("/api/keys", json={"name": "x"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/keys", json={"name": "x"}, headers={"Origin": "http://localhost"}).status_code == 201


def test_guessing_is_slowed_down(team):
    c = web(team)
    codes = [c.post("/api/login", json={"email": "boss@acme.com", "password": f"guess {i}"}).status_code for i in range(9)]
    assert codes == [401] * 8 + [429]
    assert c.post("/api/login", json={"email": "boss@acme.com", "password": PW}).status_code == 429
    assert c.post("/api/login", json={"email": "viewer@acme.com", "password": PW}).status_code == 200


def test_sign_out_and_password_change_end_sessions(team):
    a, b = signed_in(team, "viewer@acme.com"), signed_in(team, "viewer@acme.com")
    cookie = a.cookies["intakeflow_session"]
    assert "HttpOnly" in str(web(team).post("/api/login", json={"email": "viewer@acme.com", "password": PW}).headers["set-cookie"])
    assert a.post("/api/password", json={"current": "wrong", "new": PW * 2}).status_code == 400
    assert a.post("/api/password", json={"current": PW, "new": PW * 2}).status_code == 200
    assert a.get("/api/jobs").status_code == 200 and b.get("/api/jobs").status_code == 401
    assert web(team).get("/api/jobs", headers={"Cookie": f"intakeflow_session={cookie}"}).status_code == 401
    now = a.cookies["intakeflow_session"]
    a.post("/api/logout")
    assert web(team).get("/api/jobs", headers={"Cookie": f"intakeflow_session={now}"}).status_code == 401


def test_turning_off_an_account_and_the_last_admin(team):
    a, v = signed_in(team, "boss@acme.com"), signed_in(team, "viewer@acme.com")
    ids = {u["email"]: u["id"] for u in a.get("/api/users").json()}
    assert a.patch(f"/api/users/{ids['viewer@acme.com']}", json={"active": False}).status_code == 200
    assert v.get("/api/jobs").status_code == 401
    assert web(team).post("/api/login", json={"email": "viewer@acme.com", "password": PW}).status_code == 401
    for change in ({"active": False}, {"role": "viewer"}):
        r = a.patch(f"/api/users/{ids['boss@acme.com']}", json=change)
        assert r.status_code == 400 and "only administrator" in r.json()["detail"]


def test_api_keys(team, monkeypatch):
    a = signed_in(team, "boss@acme.com")
    made = a.post("/api/keys", json={"name": "ERP sync", "role": "viewer"}).json()
    assert made["key"] not in a.get("/api/keys").text
    prog = web(team, headers={"Authorization": f"Bearer {made['key']}"})
    assert prog.get("/api/jobs").status_code == 200 and prog.post("/api/poll").status_code == 403
    a.delete(f"/api/keys/{made['id']}")
    assert prog.get("/api/jobs").status_code == 401
    monkeypatch.setenv("INTAKEFLOW_API_TOKEN", "envtoken")
    env = web(team, headers={"Authorization": "Bearer envtoken"})
    assert env.post("/api/jobs/x/approve").status_code == 404 and env.get("/api/users").status_code == 403


# ------------------------------------------------------------------ single sign-on

KEY, OTHER = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
ISS = "https://login.example/tenant"


class Provider:
    def __init__(self):
        self.claims: dict = {}
        self.key, self.challenge = KEY, ""

    def __call__(self, r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"issuer": ISS, "authorization_endpoint": f"{ISS}/authorize", "token_endpoint": f"{ISS}/token", "jwks_uri": f"{ISS}/keys"})
        if r.url.path.endswith("/keys"):
            return httpx.Response(200, json={"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())), "kid": "k1"}]})
        import base64
        import hashlib

        f = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
        got = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        assert got == self.challenge and f["client_secret"] == "s" and f["code"] == "c0de"
        now = int(time.time())
        c = {"iss": ISS, "aud": "app", "sub": "1", "iat": now, "exp": now + 300, "email": "ana@acme.com", "name": "Ana", **self.claims}
        return httpx.Response(200, json={"id_token": jwt.encode({k: v for k, v in c.items() if v is not None}, self.key, "RS256", headers={"kid": "k1"})})


@pytest.fixture
def sso(tmp_path, script):
    idp = Provider()
    p = make_pipeline(tmp_path, "purchase_order", script, lambda c: c.update(auth={
        "public_url": "https://intake.acme.com", "password_login": False,
        "oidc": {"issuer": ISS, "client_id": "app", "client_secret": "s", "allowed_domains": ["acme.com"], "admin_emails": ["Boss@acme.com"], "default_role": "viewer"}}))
    app = create_app(p, local_only=False, start_workers=False, auth_transport=httpx.MockTransport(idp))

    def sign_in(state=None, **claims):
        c = web(app, "https://intake.acme.com")
        r = c.get("/auth/sso")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        assert q["redirect_uri"] == "https://intake.acme.com/auth/callback" and q["code_challenge_method"] == "S256"
        idp.challenge, idp.claims = q["code_challenge"], {"nonce": q["nonce"], **claims}
        r = c.get("/auth/callback", params={"code": "c0de", "state": state or q["state"]})
        return c, r

    sign_in.idp, sign_in.oidc = idp, app.state.auth.oidc
    return sign_in


def test_sso_creates_the_account_with_the_right_role(sso):
    c, r = sso()
    assert r.headers["location"] == "/" and "Secure" in r.headers["set-cookie"]
    s = c.get("/api/session").json()
    assert (s["user"], s["role"]) == ("ana@acme.com", "viewer")
    assert sso(email="boss@acme.com")[0].get("/api/session").json()["role"] == "admin"
    assert c.post("/api/login", json={"email": "ana@acme.com", "password": "x"}).status_code == 403


@pytest.mark.parametrize("claims, problem", [
    ({"nonce": "other"}, "expired"), ({"aud": "someone-else"}, "verified"), ({"iss": "https://evil"}, "verified"),
    ({"exp": 1000}, "verified"), ({"email": "x@gmail.com"}, "domain"), ({"email": "x@evilacme.com"}, "domain"),
    ({"email_verified": False}, "verified"), ({"email": None}, "verified")])
def test_sso_refuses_bad_answers(sso, claims, problem):
    c, r = sso(**claims)
    assert problem in r.headers["location"] and c.get("/api/jobs").status_code == 401


def test_sso_for_named_people_only(sso):
    sso.oidc.cfg.allowed_domains, sso.oidc.cfg.allowed_emails = [], ["Boss@acme.com", "guest@gmail.com"]
    for email, inside in (("boss@acme.com", True), ("guest@gmail.com", True), ("ana@acme.com", False), ("xguest@gmail.com", False)):
        c, r = sso(email=email)
        assert c.get("/api/jobs").status_code == (200 if inside else 401), email
    assert "not%20allowed" in r.headers["location"] or "not+allowed" in r.headers["location"]


def test_a_sign_in_open_to_everybody_or_nobody_is_refused():
    google = {"issuer": "https://accounts.google.com", "client_id": "x", "client_secret": "y"}
    with pytest.raises(ValueError, match="anyone with a Google account"):
        AuthConfig(oidc={**google, "allowed_emails": ""})
    assert AuthConfig(oidc={**google, "allowed_emails": "a@x.com, b@x.com"}).oidc.allowed_emails == ["a@x.com", "b@x.com"]
    assert AuthConfig(oidc={**google, "client_id": ""}).oidc is None
    with pytest.raises(ValueError, match="nobody could sign in"):
        AuthConfig(password_login=False, oidc={**google, "client_id": ""})


def test_sso_refuses_a_wrong_state_or_signature(sso):
    c, r = sso(state="forged")
    assert "expired" in r.headers["location"]
    sso.idp.key = OTHER
    c, r = sso()
    assert "verified" in r.headers["location"] and c.get("/api/jobs").status_code == 401
