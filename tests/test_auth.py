"""Optional sign-in: GitHub OAuth (state + PKCE), magic links, sessions, CSRF, and private repos.

All offline: GitHub is an httpx.MockTransport and the mailer is a list.
"""

import base64
import hashlib
import io
import re
import zipfile
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from api import auth
from api import main as api_main
from ingestion import fetch, service
from storage.database import get_connection, get_snapshot
from tests.test_ingestion import COMMIT_SHA

TOKEN = "gho_super_secret_value"


class Mailbox:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def send(self, to, subject, text):
        self.sent.append((to, text))

    def last_link(self) -> str:
        return re.search(r"https?://\S+", self.sent[-1][1]).group(0)


def fake_github(seen: list, scope: str = "repo"):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/login/oauth/access_token":
            return httpx.Response(200, json={"access_token": TOKEN, "scope": scope,
                                             "token_type": "bearer"})
        if request.url.path == "/user":
            return httpx.Response(200, json={"id": 42, "login": "octo", "name": "Octo Cat",
                                             "avatar_url": "https://avatars.githubusercontent.com/u/42",
                                             "email": None})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


@pytest.fixture
def mailbox(monkeypatch):
    box = Mailbox()
    monkeypatch.setattr(auth, "mailer", box)
    return box


@pytest.fixture
def signin(isolated_storage, monkeypatch, mailbox):
    monkeypatch.setenv("AUTH_ENABLED", "1")
    monkeypatch.setenv("GITHUB_CLIENT_ID", "client-id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("EL_SECRET_KEY", "test-secret-key")
    seen: list[httpx.Request] = []
    monkeypatch.setattr(auth, "github_transport", fake_github(seen))
    # https, so the client keeps and sends the Secure cookies the way a browser would.
    client = TestClient(api_main.app, base_url="https://127.0.0.1", follow_redirects=False)
    client.github_requests = seen
    return client


def cookie_header(response, name: str) -> str:
    return next(v for k, v in response.headers.multi_items()
                if k == "set-cookie" and v.startswith(f"{name}="))


def github_sign_in(client, private: bool = True, next_path: str = "/r/x"):
    start = client.get("/api/auth/github/start",
                       params={"private": str(private).lower(), "next": next_path})
    query = parse_qs(urlsplit(start.headers["location"]).query)
    return start, query, client.get("/api/auth/github/callback",
                                    params={"code": "abc", "state": query["state"][0]})


# --------------------------------------------------------------------------- switched off


def test_with_sign_in_off_nothing_changes(isolated_storage, monkeypatch):
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    client = TestClient(api_main.app, base_url="http://127.0.0.1:8000")
    assert client.get("/api/me").json() == {"auth_enabled": False, "github_enabled": False,
                                             "user": None, "csrf": None, "demo": False}
    assert client.get("/api/auth/github/start", follow_redirects=False).status_code == 404
    assert client.post("/api/auth/magic", json={"email": "a@b.co"}).status_code == 404
    assert client.get("/api/repos").status_code == 200


# --------------------------------------------------------------------------- GitHub


def test_github_sign_in_uses_state_and_pkce_and_keeps_the_token_secret(signin):
    start, query, done = github_sign_in(signin, private=True)

    assert start.status_code == 303
    assert start.headers["location"].startswith(auth.GITHUB_AUTHORIZE)
    assert query["scope"] == ["repo"] and query["code_challenge_method"] == ["S256"]
    state_cookie = cookie_header(start, auth.OAUTH_COOKIE)
    assert "HttpOnly" in state_cookie and "Secure" in state_cookie
    assert query["state"][0] not in state_cookie  # encrypted, not readable

    assert done.status_code == 303 and done.headers["location"] == "/r/x"
    exchange = next(r for r in signin.github_requests if r.url.path.endswith("access_token"))
    verifier = parse_qs(exchange.content.decode())["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()) \
        .decode().rstrip("=")
    assert challenge == query["code_challenge"][0]

    me = signin.get("/api/me")
    user = me.json()["user"]
    assert user["github_login"] == "octo" and user["private_repos"] is True
    assert TOKEN not in me.text  # the token never reaches the browser
    with get_connection() as connection:
        stored = connection.execute("SELECT token_encrypted FROM oauth_accounts").fetchone()[0]
    assert TOKEN.encode() not in stored and auth.decrypt(stored) == TOKEN


def test_public_sign_in_asks_github_for_no_scope(signin):
    start = signin.get("/api/auth/github/start")
    assert parse_qs(urlsplit(start.headers["location"]).query, keep_blank_values=True)[
        "scope"] == [""]


def test_an_oauth_state_mismatch_is_rejected(signin):
    signin.get("/api/auth/github/start")
    done = signin.get("/api/auth/github/callback", params={"code": "abc", "state": "forged"})
    assert done.status_code == 303 and "error=github_state" in done.headers["location"]
    assert auth.SESSION_COOKIE not in done.headers.get("set-cookie", "")
    assert not any(r.url.path.endswith("access_token") for r in signin.github_requests)
    assert signin.get("/api/me").json()["user"] is None


def test_a_callback_without_the_state_cookie_is_rejected(signin):
    done = signin.get("/api/auth/github/callback", params={"code": "abc", "state": "x"})
    assert "error=github_state" in done.headers["location"]


def test_cancelling_on_github_says_so(signin):
    signin.get("/api/auth/github/start")
    done = signin.get("/api/auth/github/callback", params={"error": "access_denied"})
    assert "error=github_denied" in done.headers["location"]


def test_the_github_callback_is_allowed_to_arrive_from_github(signin):
    _, query, _ = github_sign_in(signin)
    signin.cookies.clear()
    arriving = signin.get("/api/auth/github/callback", params={"state": "x"},
                          headers={"Sec-Fetch-Site": "cross-site"})
    assert arriving.status_code == 303  # not the 403 other cross-site API requests get
    other = signin.get("/api/repos", headers={"Sec-Fetch-Site": "cross-site"})
    assert other.status_code == 403


# --------------------------------------------------------------------------- magic links


def test_a_magic_link_works_once_and_is_stored_hashed(signin, mailbox):
    sent = signin.post("/api/auth/magic", json={"email": "Keshav@Example.com", "next": "/r/y"})
    assert sent.json() == {"sent": True, "email": "k****v@example.com"}
    link = mailbox.last_link()
    token = parse_qs(urlsplit(link).query)["token"][0]
    with get_connection() as connection:
        stored = connection.execute("SELECT token_hash FROM magic_links").fetchone()[0]
    assert stored != token and stored == hashlib.sha256(token.encode()).hexdigest()

    first = signin.get(urlsplit(link).path, params={"token": token})
    assert first.status_code == 303 and first.headers["location"] == "/r/y"
    assert signin.get("/api/me").json()["user"]["email"] == "keshav@example.com"

    signin.cookies.clear()
    again = signin.get(urlsplit(link).path, params={"token": token})
    assert "error=expired" in again.headers["location"]
    assert signin.get("/api/me").json()["user"] is None


def test_a_magic_link_expires_after_15_minutes(signin, mailbox, monkeypatch):
    signin.post("/api/auth/magic", json={"email": "a@example.com"})
    token = parse_qs(urlsplit(mailbox.last_link()).query)["token"][0]
    later = auth.now() + 15 * 60 + 1
    monkeypatch.setattr(auth, "now", lambda: later)
    late = signin.get("/api/auth/magic/verify", params={"token": token})
    assert "error=expired" in late.headers["location"]


def test_magic_links_are_rate_limited_per_email_and_per_ip(signin):
    for _ in range(auth.MAGIC_PER_EMAIL):
        assert signin.post("/api/auth/magic", json={"email": "a@example.com"}).status_code == 200
    blocked = signin.post("/api/auth/magic", json={"email": "a@example.com"})
    assert blocked.status_code == 429 and "15 minutes" in blocked.json()["detail"]

    for i in range(auth.MAGIC_PER_IP - auth.MAGIC_PER_EMAIL):
        assert signin.post("/api/auth/magic", json={"email": f"u{i}@example.com"}).status_code \
            == 200
    assert signin.post("/api/auth/magic", json={"email": "new@example.com"}).status_code == 429


def test_a_bad_email_is_refused(signin):
    assert signin.post("/api/auth/magic", json={"email": "not-an-email"}).status_code == 422


# --------------------------------------------------------------------------- sessions


def test_the_session_cookie_is_httponly_secure_and_lax(signin):
    _, _, done = github_sign_in(signin)
    cookie = cookie_header(done, auth.SESSION_COOKIE)
    assert "HttpOnly" in cookie and "Secure" in cookie
    assert "samesite=lax" in cookie.lower() and "Path=/" in cookie
    with get_connection() as connection:
        stored = connection.execute("SELECT session_hash FROM sessions").fetchone()[0]
    session_id = cookie.split(";")[0].split("=", 1)[1]
    assert stored == hashlib.sha256(session_id.encode()).hexdigest()


def test_changes_from_a_signed_in_browser_need_the_csrf_token(signin):
    github_sign_in(signin)
    csrf = signin.get("/api/me").json()["csrf"]
    assert signin.post("/api/auth/signout").status_code == 403
    assert signin.post("/api/analyze", json={"url": "o/r"}).status_code == 403
    out = signin.post("/api/auth/signout", headers={"X-CSRF-Token": csrf})
    assert out.status_code == 200
    assert signin.get("/api/me").json()["user"] is None


def test_settings_are_kept_with_the_account(signin):
    github_sign_in(signin)
    csrf = signin.get("/api/me").json()["csrf"]
    saved = signin.put("/api/me/settings", json={"theme": "light"},
                       headers={"X-CSRF-Token": csrf})
    assert saved.json() == {"settings": {"theme": "light"}}
    assert signin.get("/api/me").json()["user"]["settings"] == {"theme": "light"}


def test_return_paths_stay_on_this_site():
    assert auth.safe_return("//evil.example/x") == "/"
    assert auth.safe_return("https://evil.example") == "/"
    assert auth.safe_return("/r/abc?x=1") == "/r/abc?x=1"


# --------------------------------------------------------------------------- ingestion


def test_analyse_passes_the_signed_in_users_token(signin, monkeypatch):
    github_sign_in(signin)
    csrf = signin.get("/api/me").json()["csrf"]
    seen = {}

    def fake_ingest(url, **kwargs):
        seen.update(kwargs)
        raise api_main.IngestionError("stop here")

    monkeypatch.setattr(api_main, "ingest_github_repository", fake_ingest)
    job = signin.post("/api/analyze", json={"url": "o/r"}, headers={"X-CSRF-Token": csrf})
    assert job.status_code == 200
    for _ in range(100):
        if seen:
            break
        __import__("time").sleep(0.02)
    assert seen["token"] == TOKEN and seen["user_id"]


def private_repo_transport(seen: list):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("o-r-aaa/app.py", "print(1)\n")
    data = archive.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/repos/owner/repo":
            return httpx.Response(200, json={"private": True, "default_branch": "main"})
        if path == "/repos/owner/repo/commits/main":
            return httpx.Response(200, json={"sha": COMMIT_SHA})
        if path == f"/repos/owner/repo/git/trees/{COMMIT_SHA}":
            return httpx.Response(200, json={"tree": [{"path": "app.py", "type": "blob",
                                                       "mode": "100644", "size": 9}]})
        if path == f"/repos/owner/repo/zipball/{COMMIT_SHA}":
            return httpx.Response(200, content=data)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_ingestion_uses_the_users_token_for_a_private_repository(isolated_storage, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    seen: list[httpx.Request] = []
    with pytest.raises(service.PrivateRepository):  # signed out: refused, as before
        service.ingest_github_repository("https://github.com/owner/repo",
                                         transport=private_repo_transport(seen), git=None)
    assert all("authorization" not in r.headers for r in seen)

    seen.clear()
    result = service.ingest_github_repository(
        "https://github.com/owner/repo", transport=private_repo_transport(seen), git=None,
        token=TOKEN, user_id="u1")
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in seen)
    assert result["snapshot_id"].endswith("!u1")
    assert get_snapshot(result["snapshot_id"])["owner_user_id"] == "u1"


def test_a_private_snapshot_is_only_shown_to_its_owner(isolated_storage, monkeypatch):
    result = service.ingest_github_repository(
        "https://github.com/owner/repo", transport=private_repo_transport([]), git=None,
        token=TOKEN, user_id="u1")
    client = TestClient(api_main.app, base_url="http://127.0.0.1:8000")
    assert client.get("/api/report", params={"snapshot": result["snapshot_id"]}).status_code \
        == 404
    assert all(r["snapshot_id"] != result["snapshot_id"] for r in client.get("/api/repos").json())


def test_git_gets_the_token_through_the_environment_not_the_command_line(tmp_path):
    env = fetch.git_env(TOKEN)
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert base64.b64decode(env["GIT_CONFIG_VALUE_0"].split()[-1]).decode() \
        == f"x-access-token:{TOKEN}"
    commands = fetch.sparse_checkout_commands("o", "r", COMMIT_SHA, tmp_path)
    assert all(TOKEN not in " ".join(c) for c in commands)
    assert "GIT_CONFIG_COUNT" not in fetch.git_env(None)
