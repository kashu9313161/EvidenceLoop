"""Optional sign-in: GitHub OAuth and email magic links, cookie sessions with a CSRF token.

Everything in EvidenceLoop works without an account. Signing in only adds private repositories
(GitHub, with "include private repositories" ticked), the user's own GitHub rate limit, and
settings kept with the account. All of it is off unless AUTH_ENABLED is set; then the endpoints
below exist and the web app shows sign-in.

Secrets at rest: session ids and magic-link tokens are stored as SHA-256 hashes; GitHub tokens are
encrypted (Fernet, key from EL_SECRET_KEY, or a key generated once into the data folder). A GitHub
token never leaves the server: /api/me says only whether one exists.

Environment:
    AUTH_ENABLED=1                     turn sign-in on
    GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET   a GitHub OAuth app, with the callback URL
                                       <public url>/api/auth/github/callback
    EL_SECRET_KEY                      encrypts tokens and the OAuth state cookie
    EL_PUBLIC_URL                      the address people open (default: the request's own)
    EL_SMTP_HOST, EL_SMTP_PORT, EL_SMTP_USER, EL_SMTP_PASSWORD, EL_MAIL_FROM   send links by
                                       email; without EL_SMTP_HOST they're printed to the console
    EL_COOKIE_SECURE=0                 only for plain-http hosts other than localhost
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import sys
import time
import uuid
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from core import config, demo
from storage.database import get_connection, initialize_database

SESSION_COOKIE = "el_session"
OAUTH_COOKIE = "el_oauth"
CSRF_HEADER = "x-csrf-token"
SESSION_DAYS = 30
MAGIC_MINUTES = 15
MAGIC_PER_EMAIL = 3   # links per address per 15 minutes
MAGIC_PER_IP = 10     # links per IP address per 15 minutes
OAUTH_STATE_SECONDS = 600

GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API = "https://api.github.com"

# Paths a browser reaches from another site (GitHub's redirect, a link in an email). They check
# their own state or token, so the "started by another page" refusal doesn't apply to them.
CROSS_SITE_GET_PATHS = {"/api/auth/github/callback", "/api/auth/magic/verify"}

# Tests replace these: the clock, the transport GitHub requests go through, and the mailer.
now = time.time
github_transport: httpx.BaseTransport | None = None

# The signed-in user for this request (set by the middleware in api.main), read by checks that
# have no request at hand, such as whether a private snapshot may be shown.
current_user_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_user_id", default=None)

router = APIRouter(prefix="/api/auth")


# --------------------------------------------------------------------------- configuration


def auth_enabled() -> bool:
    """AUTH_ENABLED turns sign-in on; the public demo (EL_DEMO) keeps it off."""
    if demo.demo_enabled():
        return False
    return os.environ.get("AUTH_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def github_configured() -> bool:
    return bool(os.environ.get("GITHUB_CLIENT_ID", "").strip()
                and os.environ.get("GITHUB_CLIENT_SECRET", "").strip())


def cookie_secure() -> bool:
    return os.environ.get("EL_COOKIE_SECURE", "1").strip() not in {"0", "false", "no"}


def public_url(request: Request) -> str:
    return (os.environ.get("EL_PUBLIC_URL", "").strip() or str(request.base_url)).rstrip("/")


def _require_enabled() -> None:
    if not auth_enabled():
        raise HTTPException(404, "Sign-in is turned off.")


# --------------------------------------------------------------------------- secrets


def _fernet():
    from cryptography.fernet import Fernet  # only needed with sign-in on (`pip install .[auth]`)

    secret = os.environ.get("EL_SECRET_KEY", "").strip()
    if not secret:
        key_file = Path(config.DATA_DIR) / ".secret_key"
        if not key_file.exists():
            key_file.parent.mkdir(parents=True, exist_ok=True)
            key_file.write_text(secrets.token_urlsafe(48), encoding="utf-8")
            try:
                os.chmod(key_file, 0o600)
            except OSError:  # pragma: no cover - Windows ignores most modes
                pass
            print(f"EvidenceLoop: generated a secret key in {key_file}. Set EL_SECRET_KEY to "
                  "keep sign-in working if the data folder moves.", file=sys.stderr)
        secret = key_file.read_text(encoding="utf-8").strip()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def encrypt(text: str) -> bytes:
    return _fernet().encrypt(text.encode())


def decrypt(blob: bytes, max_age: int | None = None) -> str:
    return _fernet().decrypt(blob, ttl=max_age).decode()


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def safe_return(path: str | None) -> str:
    """Only a path on this site (`/r/...`), never `//other.site` or `https://...`."""
    path = (path or "/").strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path or "\n" in path:
        return "/"
    return path[:500]


def mask_email(email: str) -> str:
    """"keshav@example.com" -> "k****v@example.com"."""
    local, _, domain = email.partition("@")
    if len(local) <= 2:
        return f"{local[:1]}***@{domain}"
    return f"{local[0]}{'*' * min(len(local) - 2, 6)}{local[-1]}@{domain}"


# --------------------------------------------------------------------------- mail


class Mailer(Protocol):
    def send(self, to: str, subject: str, text: str) -> None: ...


class ConsoleMailer:
    """Local use: the sign-in link is printed where the server runs."""

    def send(self, to: str, subject: str, text: str) -> None:
        print(f"\n--- email to {to}: {subject}\n{text}\n---\n", file=sys.stderr, flush=True)


class SmtpMailer:
    def send(self, to: str, subject: str, text: str) -> None:
        message = EmailMessage()
        message["From"] = os.environ.get("EL_MAIL_FROM", "EvidenceLoop <no-reply@localhost>")
        message["To"] = to
        message["Subject"] = subject
        message.set_content(text)
        host = os.environ["EL_SMTP_HOST"]
        port = int(os.environ.get("EL_SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls()
            user = os.environ.get("EL_SMTP_USER")
            if user:
                smtp.login(user, os.environ.get("EL_SMTP_PASSWORD", ""))
            smtp.send_message(message)


mailer: Mailer | None = None  # tests set a fake


def get_mailer() -> Mailer:
    if mailer is not None:
        return mailer
    return SmtpMailer() if os.environ.get("EL_SMTP_HOST") else ConsoleMailer()


# --------------------------------------------------------------------------- users & sessions


def _find_or_create_user(connection, *, email: str | None = None, name: str | None = None,
                         avatar_url: str | None = None) -> str:
    if email:
        row = connection.execute("SELECT user_id FROM users WHERE email = ?", (email,)).fetchone()
        if row:
            return row["user_id"]
    user_id = uuid.uuid4().hex
    connection.execute("INSERT INTO users (user_id, email, name, avatar_url) VALUES (?, ?, ?, ?)",
                       (user_id, email, name, avatar_url))
    return user_id


def _start_session(response, user_id: str) -> None:
    session_id = secrets.token_urlsafe(32)
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO sessions (session_hash, user_id, csrf_token, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (sha256(session_id), user_id, secrets.token_urlsafe(24),
             now() + SESSION_DAYS * 86400))
    response.set_cookie(SESSION_COOKIE, session_id, max_age=SESSION_DAYS * 86400, path="/",
                        httponly=True, secure=cookie_secure(), samesite="lax")


def session_for(request: Request) -> dict | None:
    """The signed-in user and their CSRF token, or None. Cached on the request."""
    if not auth_enabled():
        return None
    if hasattr(request.state, "el_session"):
        return request.state.el_session
    found = None
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        initialize_database()
        with get_connection() as connection:
            row = connection.execute(
                "SELECT s.user_id, s.csrf_token, s.expires_at, u.email, u.name, u.avatar_url, "
                "u.settings FROM sessions s JOIN users u ON u.user_id = s.user_id "
                "WHERE s.session_hash = ?", (sha256(cookie),)).fetchone()
            if row and row["expires_at"] > now():
                github = connection.execute(
                    "SELECT login, scope, token_encrypted IS NOT NULL AS has_token "
                    "FROM oauth_accounts WHERE provider = 'github' AND user_id = ?",
                    (row["user_id"],)).fetchone()
                found = {**dict(row), "github": dict(github) if github else None}
    request.state.el_session = found
    return found


def github_token_for(user_id: str | None) -> str | None:
    """The user's GitHub token, decrypted for a request to GitHub (never for a response)."""
    if not user_id:
        return None
    with get_connection() as connection:
        row = connection.execute(
            "SELECT token_encrypted FROM oauth_accounts WHERE provider = 'github' AND user_id = ?",
            (user_id,)).fetchone()
    if not row or not row["token_encrypted"]:
        return None
    try:
        return decrypt(row["token_encrypted"])
    except Exception:  # noqa: BLE001 - a changed key: treat as signed out of GitHub
        return None


def can_read_private(session: dict | None) -> bool:
    github = (session or {}).get("github") or {}
    return bool(github.get("has_token")) and "repo" in (github.get("scope") or "").split(",")


def csrf_ok(request: Request, session: dict) -> bool:
    sent = request.headers.get(CSRF_HEADER, "")
    return bool(sent) and hmac.compare_digest(sent, session["csrf_token"])


def me_payload(request: Request) -> dict:
    if not auth_enabled():
        return {"auth_enabled": False, "github_enabled": False, "user": None, "csrf": None,
                "demo": demo.demo_enabled()}
    session = session_for(request)
    user = None
    if session:
        github = session["github"] or {}
        try:
            settings = json.loads(session["settings"] or "{}")
        except ValueError:
            settings = {}
        user = {
            "id": session["user_id"], "email": session["email"], "name": session["name"],
            "avatar_url": session["avatar_url"], "github_login": github.get("login"),
            "private_repos": can_read_private(session), "settings": settings,
        }
    return {"auth_enabled": True, "github_enabled": github_configured(), "user": user,
            "csrf": session["csrf_token"] if session else None, "demo": False}


def _signin_redirect(error: str, return_to: str = "/") -> RedirectResponse:
    query = {"error": error}
    if return_to != "/":
        query["next"] = return_to
    return RedirectResponse(f"/signin?{urlencode(query)}", status_code=303)


# --------------------------------------------------------------------------- GitHub OAuth


@router.get("/github/start")
def github_start(request: Request, private: bool = False, next: str = "/"):
    """Send the browser to GitHub. The state and the PKCE verifier travel in an encrypted,
    HttpOnly cookie, so the callback can check the answer belongs to this browser."""
    _require_enabled()
    if not github_configured():
        return _signin_redirect("github_unavailable", safe_return(next))
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()) \
        .decode().rstrip("=")
    params = {
        "client_id": os.environ["GITHUB_CLIENT_ID"].strip(),
        "redirect_uri": f"{public_url(request)}/api/auth/github/callback",
        # No scope reads public data only. Private repositories need GitHub's `repo` scope, the
        # only one that covers them; EvidenceLoop uses it to read and never writes.
        "scope": "repo" if private else "",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "allow_signup": "true",
    }
    response = RedirectResponse(f"{GITHUB_AUTHORIZE}?{urlencode(params)}", status_code=303)
    cookie = encrypt(json.dumps({"state": state, "verifier": verifier, "private": private,
                                 "next": safe_return(next)})).decode()
    response.set_cookie(OAUTH_COOKIE, cookie, max_age=OAUTH_STATE_SECONDS,
                        path="/api/auth/github", httponly=True, secure=cookie_secure(),
                        samesite="lax")
    return response


def _read_oauth_cookie(request: Request) -> dict | None:
    raw = request.cookies.get(OAUTH_COOKIE)
    if not raw:
        return None
    try:
        return json.loads(decrypt(raw.encode(), max_age=OAUTH_STATE_SECONDS))
    except Exception:  # noqa: BLE001 - tampered, expired or from another key
        return None


@router.get("/github/callback")
def github_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    _require_enabled()
    saved = _read_oauth_cookie(request)
    return_to = (saved or {}).get("next", "/")

    def finish(response):
        response.delete_cookie(OAUTH_COOKIE, path="/api/auth/github")
        return response

    if error:  # the person pressed "Cancel" on GitHub
        return finish(_signin_redirect("github_denied", return_to))
    if not saved or not state or not hmac.compare_digest(state, saved.get("state", "")):
        return finish(_signin_redirect("github_state", return_to))
    if not code:
        return finish(_signin_redirect("server", return_to))
    try:
        with httpx.Client(timeout=20, transport=github_transport,
                          headers={"Accept": "application/json",
                                   "User-Agent": "EvidenceLoop-Local"}) as client:
            answer = client.post(GITHUB_TOKEN_URL, data={
                "client_id": os.environ["GITHUB_CLIENT_ID"].strip(),
                "client_secret": os.environ["GITHUB_CLIENT_SECRET"].strip(),
                "code": code,
                "redirect_uri": f"{public_url(request)}/api/auth/github/callback",
                "code_verifier": saved["verifier"],
            }).json()
            token = answer.get("access_token")
            if not token:
                return finish(_signin_redirect("github_denied" if answer.get("error")
                                               == "access_denied" else "server", return_to))
            profile = client.get(f"{GITHUB_API}/user",
                                 headers={"Authorization": f"Bearer {token}"})
            profile.raise_for_status()
            person = profile.json()
    except (httpx.HTTPError, ValueError, KeyError):
        return finish(_signin_redirect("server", return_to))

    initialize_database()
    signed_in = session_for(request)
    with get_connection() as connection:
        account = connection.execute(
            "SELECT user_id FROM oauth_accounts WHERE provider = 'github' "
            "AND provider_user_id = ?", (str(person["id"]),)).fetchone()
        if account:
            user_id = account["user_id"]
        elif signed_in:  # already signed in by email: add GitHub to the same account
            user_id = signed_in["user_id"]
        else:
            user_id = _find_or_create_user(connection, email=person.get("email"),
                                           name=person.get("name") or person.get("login"),
                                           avatar_url=person.get("avatar_url"))
        connection.execute(
            "INSERT INTO oauth_accounts (provider, provider_user_id, user_id, login, scope, "
            "token_encrypted) VALUES ('github', ?, ?, ?, ?, ?) "
            "ON CONFLICT(provider, provider_user_id) DO UPDATE SET user_id = excluded.user_id, "
            "login = excluded.login, scope = excluded.scope, "
            "token_encrypted = excluded.token_encrypted, updated_at = CURRENT_TIMESTAMP",
            (str(person["id"]), user_id, person.get("login"), answer.get("scope", ""),
             encrypt(token)))
        connection.execute(
            "UPDATE users SET avatar_url = COALESCE(avatar_url, ?), name = COALESCE(name, ?) "
            "WHERE user_id = ?", (person.get("avatar_url"), person.get("login"), user_id))
    response = finish(RedirectResponse(return_to, status_code=303))
    _start_session(response, user_id)
    return response


# --------------------------------------------------------------------------- magic links

EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


class MagicRequest(BaseModel):
    email: str
    next: str = "/"


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


@router.post("/magic")
def magic_link(body: MagicRequest, request: Request):
    """Email a single-use sign-in link (15 minutes). The answer is the same whether or not the
    address has an account, so it can't be used to find out who uses EvidenceLoop."""
    _require_enabled()
    email = body.email.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise HTTPException(422, "That doesn't look like an email address.")
    initialize_database()
    ip = client_ip(request)
    since = now() - MAGIC_MINUTES * 60
    with get_connection() as connection:
        by_email = connection.execute(
            "SELECT COUNT(*) FROM magic_links WHERE email = ? AND created_at > ?",
            (email, since)).fetchone()[0]
        by_ip = connection.execute(
            "SELECT COUNT(*) FROM magic_links WHERE ip = ? AND created_at > ?",
            (ip, since)).fetchone()[0]
        if by_email >= MAGIC_PER_EMAIL or by_ip >= MAGIC_PER_IP:
            raise HTTPException(429, "Too many sign-in links were asked for. Use the newest one "
                                     "in your inbox, or try again in 15 minutes.")
        token = secrets.token_urlsafe(32)
        connection.execute(
            "INSERT INTO magic_links (token_hash, email, ip, return_to, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sha256(token), email, ip, safe_return(body.next), now(),
             now() + MAGIC_MINUTES * 60))
    link = f"{public_url(request)}/api/auth/magic/verify?{urlencode({'token': token})}"
    get_mailer().send(email, "Your EvidenceLoop sign-in link",
                      f"Sign in to EvidenceLoop:\n\n{link}\n\nThe link works once, for "
                      f"{MAGIC_MINUTES} minutes. If you didn't ask for it, ignore this email.")
    return {"sent": True, "email": mask_email(email)}


@router.get("/magic/verify")
def magic_verify(token: str = ""):
    _require_enabled()
    initialize_database()
    hashed = sha256(token)
    with get_connection() as connection:
        row = connection.execute("SELECT email, return_to FROM magic_links WHERE token_hash = ?",
                                 (hashed,)).fetchone()
        # Single use: only the first request marks it used; a second one finds it taken.
        claimed = connection.execute(
            "UPDATE magic_links SET used_at = ? WHERE token_hash = ? AND used_at IS NULL "
            "AND expires_at > ?", (now(), hashed, now())).rowcount
        if not row or claimed != 1:
            return _signin_redirect("expired", row["return_to"] if row else "/")
        user_id = _find_or_create_user(connection, email=row["email"])
    response = RedirectResponse(safe_return(row["return_to"]), status_code=303)
    _start_session(response, user_id)
    return response


# --------------------------------------------------------------------------- session


@router.post("/signout")
def sign_out(request: Request):
    _require_enabled()
    session = session_for(request)
    response = JSONResponse({"signed_out": True})
    if session:
        if not csrf_ok(request, session):
            raise HTTPException(403, "Missing or wrong CSRF token.")
        with get_connection() as connection:
            connection.execute("DELETE FROM sessions WHERE session_hash = ?",
                               (sha256(request.cookies[SESSION_COOKIE]),))
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


class SettingsRequest(BaseModel):
    theme: str | None = None


me_router = APIRouter()


@me_router.get("/api/me")
def me(request: Request) -> dict:
    return me_payload(request)


@me_router.put("/api/me/settings")
def save_settings(body: SettingsRequest, request: Request) -> dict:
    """Settings kept with the account (for now the theme), so they follow the person."""
    _require_enabled()
    session = session_for(request)
    if not session:
        raise HTTPException(401, "Sign in to keep settings with your account.")
    if body.theme not in (None, "dark", "light"):
        raise HTTPException(422, "Theme is dark or light.")
    try:
        settings = json.loads(session["settings"] or "{}")
    except ValueError:
        settings = {}
    if body.theme:
        settings["theme"] = body.theme
    with get_connection() as connection:
        connection.execute("UPDATE users SET settings = ? WHERE user_id = ?",
                           (json.dumps(settings), session["user_id"]))
    return {"settings": settings}
