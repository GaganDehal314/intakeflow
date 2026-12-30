"""Who may use the review screen and the API.

- People sign in with a password (scrypt) or with single sign-on (any OpenID
  Connect provider). A session is a random token in an HttpOnly cookie; the
  database holds only its hash.
- Programs use API keys (`Authorization: Bearer ifk_...`), also stored hashed.
- Roles: viewer reads; reviewer also uploads, corrects, approves and rejects;
  admin also manages people, keys, reference data and connections.
- An install with no accounts answers only on this computer. Once it is
  reachable from elsewhere, the first administrator is created with a one-time
  setup code printed in the server log.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException, Request, Response

from .config import AuthConfig, OIDCConfig
from .models import utcnow
from .store import JobStore

log = logging.getLogger(__name__)

ROLES = ["viewer", "reviewer", "admin"]
COOKIE = "intakeflow_session"
SSO_COOKIE = "intakeflow_sso"
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
MIN_PASSWORD = 12


class AuthError(ValueError):
    """Shown to the person as is."""


@dataclass
class Principal:
    name: str  # written in the audit history
    role: str
    kind: str  # user | key | local
    id: str = ""

    def can(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)


# ------------------------------------------------------------------ secrets


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2**15, 8, 1
    key = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=2**26)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"


def check_password(password: str, stored: str | None) -> bool:
    kind, n, r, p, salt, key = (stored or _DUMMY).split("$")
    got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), maxmem=2**26)
    return hmac.compare_digest(got, base64.b64decode(key)) and stored is not None


_DUMMY = hash_password(secrets.token_hex())  # unknown addresses take as long as wrong passwords


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()  # tokens are random, so no slow hash is needed


def check_new_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters")
    if len(password) > 200:
        raise AuthError("Use at most 200 characters")


class Throttle:
    """Slows down password guessing: limits failures per address and account, then per address."""

    def __init__(self, window: float = 900):
        self.window = window
        self._fails: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def _recent(self, key: str) -> int:
        now = time.monotonic()
        rows = [t for t in self._fails.get(key, []) if now - t < self.window]
        if rows:
            self._fails[key] = rows
        else:
            self._fails.pop(key, None)
        return len(rows)

    def check(self, ip: str, account: str) -> None:
        with self._lock:
            if self._recent(f"{ip}|{account}") >= 8 or self._recent(ip) >= 40 or self._recent(f"|{account}") >= 60:
                raise HTTPException(429, "Too many attempts. Wait 15 minutes and try again.")

    def failed(self, ip: str, account: str) -> None:
        with self._lock:
            for k in (f"{ip}|{account}", ip, f"|{account}"):
                self._fails[k].append(time.monotonic())

    def passed(self, ip: str, account: str) -> None:
        with self._lock:
            self._fails.pop(f"{ip}|{account}", None)


# ------------------------------------------------------------------ single sign-on


class OIDC:
    """OpenID Connect authorization code flow with PKCE."""

    ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]

    def __init__(self, cfg: OIDCConfig, redirect_uri: str, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.redirect_uri = redirect_uri
        self.http = httpx.Client(timeout=20, transport=transport)
        self._meta: dict[str, Any] = {}
        self._keys: Any = None

    def metadata(self) -> dict[str, Any]:
        if not self._meta:
            r = self.http.get(self.cfg.issuer.rstrip("/") + "/.well-known/openid-configuration")
            r.raise_for_status()
            d = r.json()
            if d.get("issuer", "").rstrip("/") != self.cfg.issuer.rstrip("/"):
                raise AuthError("The sign-in provider's issuer does not match auth.oidc.issuer")
            self._meta = d
        return self._meta

    def start(self) -> tuple[str, str]:
        """(address to send the person to, value for the short-lived cookie)"""
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        url = self.metadata()["authorization_endpoint"]
        q = urlencode({"response_type": "code", "client_id": self.cfg.client_id, "redirect_uri": self.redirect_uri,
                       "scope": "openid email profile", "state": state, "nonce": nonce,
                       "code_challenge": challenge, "code_challenge_method": "S256"})
        return f"{url}{'&' if '?' in url else '?'}{q}", f"{state}.{nonce}.{verifier}"

    def _signing_key(self, token: str) -> Any:
        import jwt

        kid = jwt.get_unverified_header(token).get("kid")
        for fresh in (False, True):  # providers rotate keys: look again once
            if self._keys is None or fresh:
                self._keys = jwt.PyJWKSet.from_dict(self.http.get(self.metadata()["jwks_uri"]).raise_for_status().json())
            for k in self._keys.keys:
                if k.key_id == kid or (kid is None and len(self._keys.keys) == 1):
                    return k
        raise AuthError("The sign-in answer was signed with an unknown key")

    def finish(self, code: str, state: str, cookie: str) -> tuple[str, str]:
        """(email, name) of the person who signed in."""
        import jwt

        want, _, rest = cookie.partition(".")
        nonce, _, verifier = rest.partition(".")
        if not (want and nonce and verifier and hmac.compare_digest(want, state)):
            raise AuthError("This sign-in has expired. Start again.")
        try:
            r = self.http.post(self.metadata()["token_endpoint"], data={
                "grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
                "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret, "code_verifier": verifier})
            r.raise_for_status()
            token = r.json()["id_token"]
            key = self._signing_key(token)
            c = jwt.decode(token, key, algorithms=self.ALGORITHMS, audience=self.cfg.client_id,
                           issuer=self.metadata()["issuer"], leeway=60, options={"require": ["exp", "iat", "aud", "iss", "sub"]})
        except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError) as e:
            if isinstance(e, AuthError):
                raise
            log.warning("single sign-on failed: %s", e)
            raise AuthError("The sign-in provider's answer could not be verified") from e
        if not hmac.compare_digest(str(c.get("nonce", "")), nonce):
            raise AuthError("This sign-in has expired. Start again.")
        email = str(c.get("email") or c.get("preferred_username") or "").strip().lower()
        if "@" not in email or c.get("email_verified") is False:
            raise AuthError("Your sign-in provider did not send a verified email address")
        domains = [d.lower().lstrip("@") for d in self.cfg.allowed_domains]
        people = [e.lower() for e in self.cfg.allowed_emails]
        if (domains or people) and email not in people and email.rsplit("@", 1)[1] not in domains:
            log.warning("single sign-on: %s is not on the list", email)
            raise AuthError("Your email domain is not allowed to use this app" if not people else f"{email} is not allowed to use this app")
        return email, str(c.get("name") or email)


# ------------------------------------------------------------------ requests


class Auth:
    def __init__(self, store: JobStore, cfg: AuthConfig, local_only: bool = True,
                 transport: httpx.BaseTransport | None = None):
        self.store = store
        self.cfg = cfg
        self.local_only = local_only  # the server answers only on this computer
        self.throttle = Throttle()
        self.oidc = None
        if cfg.oidc:
            if not cfg.public_url:
                raise ValueError("auth.public_url is needed for single sign-on")
            self.oidc = OIDC(cfg.oidc, cfg.public_url.rstrip("/") + "/auth/callback", transport)
        self._bootstrap()
        self.setup_code = ""
        if self.unclaimed and not self.open:
            self.setup_code = secrets.token_urlsafe(18)
            log.warning("No accounts yet. Open the app and create the first administrator with this setup code: %s", self.setup_code)

    def _bootstrap(self) -> None:
        email, password = os.environ.get("INTAKEFLOW_ADMIN_EMAIL"), os.environ.get("INTAKEFLOW_ADMIN_PASSWORD")
        if email and password and not self.store.users():
            check_new_password(password)
            self.store.add_user(email, email.split("@")[0], "admin", hash_password(password))
            log.info("created the first administrator from INTAKEFLOW_ADMIN_EMAIL")

    @property
    def unclaimed(self) -> bool:
        return not self.oidc and not self.store.users()

    @property
    def open(self) -> bool:
        """No accounts and only reachable from this computer: nobody needs to sign in."""
        return self.local_only and self.unclaimed and not os.environ.get("INTAKEFLOW_API_TOKEN")

    # -------------------------------------------------------------- who is asking

    def identify(self, request: Request) -> Principal | None:
        h = request.headers.get("authorization", "")
        if h.startswith("Bearer "):
            token = h[7:].strip()
            env = os.environ.get("INTAKEFLOW_API_TOKEN")
            if env and hmac.compare_digest(token.encode(), env.encode()):
                return Principal("api token", "reviewer", "key")
            k = self.store.api_key(hash_token(token))
            return Principal(f"api: {k['name']}", k["role"], "key", k["id"]) if k else None
        cookie = request.cookies.get(COOKIE)
        if cookie and (u := self.store.session_user(hash_token(cookie))):
            return Principal(u["email"], u["role"], "user", u["id"])
        # The host check stops other websites reaching a local install through DNS tricks; the
        # forwarding headers mean a proxy is passing on requests from elsewhere.
        proxied = any(h in request.headers for h in ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded"))
        if self.open and not proxied and (request.url.hostname or "") in LOOPBACK:
            return Principal("local", "admin", "local")
        return None

    def require(self, request: Request, role: str = "viewer") -> Principal:
        who = self.identify(request)
        if who is None:
            raise HTTPException(401, "Sign in first")
        if not who.can(role):
            raise HTTPException(403, f"This needs the {role} role")
        if who.kind != "key" and request.method not in ("GET", "HEAD", "OPTIONS"):
            self.same_site(request)
        return who

    def same_site(self, request: Request) -> None:
        """Refuse changes that another website makes a signed-in browser send."""
        if request.headers.get("x-requested-with") != "intakeflow":
            raise HTTPException(403, "Missing X-Requested-With header")
        origin = request.headers.get("origin")
        if origin and origin != "null":
            allowed = {request.headers.get("host", "")}
            if self.cfg.public_url:
                allowed.add(urlsplit(self.cfg.public_url).netloc)
            if urlsplit(origin).netloc not in allowed:
                raise HTTPException(403, "Request from another website refused")

    # -------------------------------------------------------------- signing in and out

    def _secure(self, request: Request) -> bool:
        return request.url.scheme == "https" or (self.cfg.public_url or "").startswith("https://")

    def _start_session(self, request: Request, response: Response, uid: str) -> None:
        token = secrets.token_urlsafe(32)
        self.store.add_session(hash_token(token), uid, utcnow() + timedelta(hours=self.cfg.session_hours))
        response.set_cookie(COOKIE, token, max_age=self.cfg.session_hours * 3600, httponly=True, samesite="lax",
                            secure=self._secure(request), path="/")

    def login(self, request: Request, response: Response, email: str, password: str) -> dict[str, Any]:
        self.same_site(request)
        if not self.cfg.password_login:
            raise HTTPException(403, "Password sign-in is turned off")
        ip, account = request.client.host if request.client else "", email.strip().lower()
        self.throttle.check(ip, account)
        u = self.store.user_by_email(account)
        ok = check_password(password[:200], u["password_hash"] if u else None)
        if not (u and ok and u["active"]):
            self.throttle.failed(ip, account)
            raise HTTPException(401, "Wrong email or password")
        self.throttle.passed(ip, account)
        self._start_session(request, response, u["id"])
        return u

    def logout(self, request: Request, response: Response) -> None:
        self.same_site(request)
        if cookie := request.cookies.get(COOKIE):
            self.store.drop_session(hash_token(cookie))
        response.delete_cookie(COOKIE, path="/")

    def setup(self, request: Request, response: Response, code: str, email: str, name: str, password: str) -> None:
        """Create the first administrator."""
        self.same_site(request)
        ip = request.client.host if request.client else ""
        self.throttle.check(ip, "setup")
        if not self.unclaimed:
            raise HTTPException(409, "This install already has an administrator")
        if not self.open and not (self.setup_code and hmac.compare_digest(code.strip().encode(), self.setup_code.encode())):
            self.throttle.failed(ip, "setup")
            raise HTTPException(403, "Wrong setup code. It is printed in the server log.")
        u = self.create_user(email, name, "admin", password)
        self.setup_code = ""
        self._start_session(request, response, u["id"])

    def sso_login(self, request: Request, response: Response, email: str, name: str) -> None:
        assert self.oidc is not None
        admin = email in {a.strip().lower() for a in self.oidc.cfg.admin_emails}
        u = self.store.user_by_email(email)
        if u is None:
            u = self.store.add_user(email, name, "admin" if admin else self.oidc.cfg.default_role, None)
        if not u["active"]:
            raise AuthError("Your account has been turned off")
        self._start_session(request, response, u["id"])

    # -------------------------------------------------------------- accounts

    def create_user(self, email: str, name: str, role: str, password: str | None) -> dict[str, Any]:
        email = email.strip().lower()
        if "@" not in email or " " in email or len(email) > 200:
            raise AuthError("Enter an email address")
        if role not in ROLES:
            raise AuthError(f"Role must be one of: {', '.join(ROLES)}")
        if self.store.user_by_email(email):
            raise AuthError("There is already an account for this address")
        if password:
            check_new_password(password)
        elif not self.oidc:
            raise AuthError("Set a password")
        return self.store.add_user(email, name.strip() or email.split("@")[0], role, hash_password(password) if password else None)

    def update_user(self, uid: str, role: str | None = None, active: bool | None = None, password: str | None = None) -> None:
        u = self.store.user(uid)
        if u is None:
            raise KeyError(uid)
        if role is not None and role not in ROLES:
            raise AuthError(f"Role must be one of: {', '.join(ROLES)}")
        loses_admin = u["role"] == "admin" and u["active"] and ((role or "admin") != "admin" or active is False)
        if loses_admin and sum(x["role"] == "admin" and bool(x["active"]) for x in self.store.users()) == 1:
            raise AuthError("This is the only administrator. Make someone else an administrator first.")
        values: dict[str, Any] = {}
        if role is not None:
            values["role"] = role
        if active is not None:
            values["active"] = int(active)
        if password:
            check_new_password(password)
            values["password_hash"] = hash_password(password)
        if values:
            self.store.update_user(uid, **values)

    def create_key(self, name: str, role: str, by: str) -> tuple[str, str]:
        if not name.strip():
            raise AuthError("Give the key a name, such as the system that will use it")
        if role not in ("viewer", "reviewer"):
            raise AuthError("A key can be viewer or reviewer")
        key = "ifk_" + secrets.token_urlsafe(32)
        return self.store.add_api_key(name.strip()[:80], hash_token(key), role, by), key
