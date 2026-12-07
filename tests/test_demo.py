"""Public demo mode (EL_DEMO=1) and /api/health. Offline: no GitHub, no real model."""

import time

import pytest
from fastapi.testclient import TestClient

from api import main as api_main
from core import demo
from ingestion.preflight import Entry, NeedsScope, build_plan
from ingestion.service import IngestionError, ingest_github_repository, ingest_zip_bytes
from intelligence import providers
from intelligence.budget import Budget, BudgetExceeded, DemoBudget, cost_usd
from intelligence.providers.fake import FakeProvider
from intelligence.sendlog import Metered, Send, record_sends
from storage.database import get_snapshot
from tests.test_ingestion import github_transport, make_zip
from tests.test_understanding import SAMPLE

PRICED = "claude-haiku-5-5"  # a model in PRICES_PER_MTOK


@pytest.fixture
def client(isolated_storage):
    return TestClient(api_main.app, base_url="http://127.0.0.1:8000")


@pytest.fixture
def demo_on(monkeypatch):
    monkeypatch.setenv("EL_DEMO", "1")
    monkeypatch.setenv("EL_DEMO_DAILY_USD", "1.00")


@pytest.fixture
def fake_github(monkeypatch):
    """The API's GitHub ingestion, replaced: it records what it was asked and fails at once, so
    a job finishes without any network."""
    calls = []

    def ingest(url, **kwargs):
        calls.append({"url": url, **kwargs})
        raise IngestionError("offline test")

    monkeypatch.setattr(api_main, "ingest_github_repository", ingest)
    return calls


def wait_for(client, job_id: str) -> dict:
    for _ in range(200):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["stage"] in {"done", "error", "needs_scope"}:
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def analyze(client, url="owner/repo", ip=None, **body):
    headers = {"X-Forwarded-For": ip} if ip else {}
    response = client.post("/api/analyze", json={"url": url, **body}, headers=headers)
    if response.status_code == 200:
        wait_for(client, response.json()["id"])
    return response


# --------------------------------------------------------------------------- health


def test_health_reports_version_commit_and_ai(client, monkeypatch):
    monkeypatch.setenv("EL_GIT_SHA", "0123456789abcdef0123456789abcdef01234567")
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "EL_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    body = client.get("/api/health").json()
    assert body["status"] == "healthy"
    assert body["version"] == api_main.app.version
    assert body["git_sha"] == "0123456789abcdef0123456789abcdef01234567"
    assert body["ai"]["available"] is False and "API_KEY" in body["ai"]["reason"]
    assert body["demo"] == {"enabled": False}


def test_health_in_the_demo_shows_the_budget_left(client, demo_on, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    demo.ledger.add(0.25)
    body = client.get("/api/health").json()
    assert body["ai"] == {"available": True, "reason": None}
    state = body["demo"]
    assert state["enabled"] is True
    assert state["banner"] == ("Public demo: AI answers share a small daily budget. "
                               "Run it locally for full use.")
    assert state["daily_budget_usd"] == 1.0
    assert state["spent_today_usd"] == 0.25 and state["budget_left_usd"] == 0.75
    assert state["ai_paused"] is False
    assert state["resets_at"].endswith("T00:00:00Z")
    assert state["limits"]["max_source_files"] == 500
    assert state["limits"]["analyses_per_hour_per_ip"] == 3


def test_health_answers_a_platform_check_on_any_host_name(client):
    # Render's health check may not use the public name; the rest of the API still refuses it.
    assert client.get("/api/health", headers={"Host": "10.0.0.7:8000"}).status_code == 200
    assert client.get("/api/repos", headers={"Host": "10.0.0.7:8000"}).status_code == 421


# --------------------------------------------------------------------------- analysis limits


def test_demo_analyses_are_limited_to_500_source_files(client, demo_on, fake_github):
    assert analyze(client).status_code == 200
    assert fake_github[0]["max_files"] == 500
    config = client.get("/api/config").json()
    assert config["demo"] is True and config["limits"]["source_files"] == 500


def test_outside_the_demo_the_normal_limits_apply(client, fake_github):
    assert analyze(client).status_code == 200
    assert fake_github[0]["max_files"] is None


def test_the_file_limit_reaches_the_preflight(isolated_storage):
    files = {f"pkg/m{i}.py": b"x = 1\n" for i in range(3)}
    archive = make_zip(files)
    with pytest.raises(NeedsScope):
        ingest_github_repository("https://github.com/owner/repo",
                                 transport=github_transport(archive), git=False, max_files=2)
    plan = build_plan([Entry(f"m{i}.py", 10) for i in range(501)], max_files=500)
    assert plan.status == "needs_scope"


def test_the_demo_refuses_scope_all(client, demo_on, fake_github):
    response = analyze(client, scope="*")
    assert response.status_code == 403
    assert "500 source files" in response.json()["detail"]
    assert fake_github == []
    assert analyze(client, scope="src").status_code == 200  # a folder is fine


def test_the_demo_refuses_uploads(client, demo_on):
    zipped = client.post("/api/analyze/upload",
                         files={"file": ("shop.zip", make_zip(SAMPLE), "application/zip")})
    assert zipped.status_code == 403 and "Uploads are turned off" in zipped.json()["detail"]
    folder = client.post("/api/analyze/folder", data={"path": "a.py"},
                         files={"file": ("a.py", b"x = 1\n")})
    assert folder.status_code == 403


# --------------------------------------------------------------------------- rate limit


def test_three_analyses_an_hour_per_ip(client, demo_on, fake_github, monkeypatch):
    monkeypatch.setenv("EL_TRUSTED_PROXY_HOPS", "1")
    for _ in range(3):
        assert analyze(client, ip="203.0.113.5").status_code == 200
    refused = analyze(client, ip="203.0.113.5")
    assert refused.status_code == 429
    assert "3 analyses an hour" in refused.json()["detail"]
    assert 0 < int(refused.headers["Retry-After"]) <= 3600
    # A forged address to the left of what the proxy added doesn't help.
    assert analyze(client, ip="198.51.100.1, 203.0.113.5").status_code == 429
    # Another visitor still can.
    assert analyze(client, ip="198.51.100.9").status_code == 200
    assert len(fake_github) == 4


def test_the_rate_limit_is_off_outside_the_demo(client, fake_github):
    for _ in range(5):
        assert analyze(client).status_code == 200


def test_the_rate_limit_window_slides():
    limiter = demo.RateLimiter(3, window=3600)
    assert all(limiter.allow("a", now=t) is None for t in (0, 10, 20))
    assert limiter.allow("a", now=30) == pytest.approx(3570)
    assert limiter.allow("a", now=3600) is None  # the first one has left the window


def test_client_ip_trusts_only_the_proxy_hops(monkeypatch):
    assert demo.client_ip("10.1.1.1", "1.2.3.4") == "10.1.1.1"  # no proxy configured
    monkeypatch.setenv("EL_TRUSTED_PROXY_HOPS", "1")
    assert demo.client_ip("10.1.1.1", "6.6.6.6, 1.2.3.4") == "1.2.3.4"
    assert demo.client_ip("10.1.1.1", None) == "10.1.1.1"
    monkeypatch.setenv("EL_CLIENT_IP_HEADER", "True-Client-IP")
    assert demo.client_ip("10.1.1.1", "6.6.6.6", {"true-client-ip": "9.9.9.9"}) == "9.9.9.9"
    assert demo.client_ip("10.1.1.1", "6.6.6.6, 1.2.3.4", {}) == "1.2.3.4"


# --------------------------------------------------------------------------- daily budget


def test_the_demo_budget_is_shared_and_cuts_off(isolated_storage, demo_on, monkeypatch):
    first_cost = cost_usd(PRICED, 1000, 500)
    monkeypatch.setenv("EL_DEMO_DAILY_USD", str(first_cost * 1.5))
    provider = FakeProvider(model=PRICED)
    budget = Budget.from_env()
    assert isinstance(budget, DemoBudget)
    budget.record(PRICED, 1000, 500)  # a first question spent most of today's budget
    assert demo.ledger.spent() == pytest.approx(first_cost)

    other = Metered(Budget.from_env())  # another visitor's question, same day
    with pytest.raises(BudgetExceeded, match="budget for today is spent"):
        other.call(provider, "answer", "system", "x" * 3000, {}, 500)
    assert provider.calls == []  # nothing was sent


def test_once_spent_ai_is_off_until_midnight(client, demo_on, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.delenv("EL_PROVIDER", raising=False)
    assert providers.ai_status()[0] is True
    demo.ledger.add(1.00)
    available, reason = providers.ai_status()
    assert available is False and "midnight UTC" in reason
    assert providers.provider_for("ask") is None
    info = client.get("/api/ai").json()
    assert info["available"] is False and "budget for today is spent" in info["reason"]
    assert client.get("/api/health").json()["demo"]["ai_paused"] is True

    snapshot_id = ingest_zip_bytes(make_zip(SAMPLE), "shop")["snapshot_id"]
    explained = client.post("/api/explain", json={"snapshot": snapshot_id,
                                                  "path": "shop/orders.py"}).json()
    assert explained["available"] is False and "midnight UTC" in explained["reason"]


def test_the_budget_survives_a_restart(isolated_storage, demo_on):
    record_sends("s", None, [Send("answer", "fake", PRICED, "p", cost_usd=0.4)])
    demo.ledger.reset()  # a new process
    assert demo.ledger.spent() == pytest.approx(0.4)
    assert demo.ledger.remaining() == pytest.approx(0.6)


def test_the_demo_refuses_models_without_a_price(demo_on):
    with pytest.raises(BudgetExceeded, match="known price"):
        Budget.from_env().check("some-unpriced-model", 100, 100)


def test_explanations_use_the_daily_budget_only_in_the_demo(monkeypatch):
    assert type(Budget.unlimited()) is Budget
    monkeypatch.setenv("EL_DEMO", "1")
    assert isinstance(Budget.unlimited(), DemoBudget)


def test_outside_the_demo_there_is_no_daily_limit(isolated_storage):
    budget = Budget.from_env()
    assert type(budget) is Budget
    budget.record(PRICED, 10**6, 10**6)
    assert demo.ledger.spent() == 0.0


# --------------------------------------------------------------------------- remove, sign-in


def test_remove_is_refused_in_the_demo(client, demo_on):
    snapshot_id = ingest_zip_bytes(make_zip(SAMPLE), "shop")["snapshot_id"]
    response = client.post("/api/repos/remove", json={"snapshot": snapshot_id})
    assert response.status_code == 403
    assert response.json()["detail"] == demo.REMOVE_OFF
    assert get_snapshot(snapshot_id) is not None


def test_remove_still_works_outside_the_demo(client):
    snapshot_id = ingest_zip_bytes(make_zip(SAMPLE), "shop")["snapshot_id"]
    assert client.post("/api/repos/remove", json={"snapshot": snapshot_id}).status_code == 200


def test_sign_in_is_off_in_the_demo(client, demo_on, monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "1")
    me = client.get("/api/me").json()
    assert me["auth_enabled"] is False and me["demo"] is True
    assert client.post("/api/auth/magic", json={"email": "a@b.co"}).status_code == 404


# --------------------------------------------------------------------------- seeding


def test_seeding_analyses_only_what_is_missing(isolated_storage, monkeypatch):
    ingested, analysed = [], []
    present = {demo.seed_snapshot_id(*demo.SEEDS[0])}

    def ingest(url, commit):
        ingested.append((url, commit))
        if "fastapi" in url:
            raise IngestionError("GitHub's rate limit")

    monkeypatch.setattr("storage.database.get_snapshot",
                        lambda sid: {"snapshot_id": sid} if sid in present else None)
    monkeypatch.setattr("analysis.understanding.report.load_report",
                        lambda sid: {} if sid in present else None)
    demo.seed(ingest=ingest, analyse=analysed.append)

    assert ingested == [("https://github.com/karpathy/minbpe", demo.SEEDS[1][2]),
                        ("https://github.com/fastapi/fastapi", demo.SEEDS[2][2])]
    assert analysed == [demo.seed_snapshot_id(*demo.SEEDS[1])]
    states = list(demo.seed_status.values())
    assert states[:2] == ["ready", "ready"] and states[2].startswith("error: IngestionError")


def test_the_seeds_are_the_benchmark_snapshots():
    import yaml

    from core.config import PROJECT_ROOT

    questions = yaml.safe_load(
        (PROJECT_ROOT / "evaluation/benchmark/questions.yaml").read_text(encoding="utf-8"))
    text = str(questions)
    for seed in demo.SEEDS:
        assert demo.seed_snapshot_id(*seed) in text
