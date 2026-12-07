import pytest

from core import config
from ingestion import service


@pytest.fixture
def isolated_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATABASE_PATH", tmp_path / "test.db")
    monkeypatch.setattr(config, "TEMP_DIR", tmp_path / "tmp")
    monkeypatch.setattr(service, "REPOSITORIES_DIR", tmp_path / "repositories")
    return tmp_path


@pytest.fixture(autouse=True)
def not_a_demo(monkeypatch):
    """A machine with EL_DEMO set (a demo deployment's shell) must not change other tests; the
    demo tests switch it on themselves. The demo's shared counters start empty in every test."""
    from core import demo

    monkeypatch.delenv("EL_DEMO", raising=False)
    monkeypatch.delenv("EL_DEMO_DAILY_USD", raising=False)
    monkeypatch.delenv("EL_TRUSTED_PROXY_HOPS", raising=False)
    monkeypatch.delenv("EL_CLIENT_IP_HEADER", raising=False)
    demo.ledger.reset()
    demo.analyses.reset()
    demo.seed_status.clear()
    yield
    demo.ledger.reset()
    demo.analyses.reset()
