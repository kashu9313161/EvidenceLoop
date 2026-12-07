"""Command line: serve's start-up checks."""

import socket

import pytest

from cli import main as cli_main


def test_a_busy_port_gives_a_clear_message(monkeypatch):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert cli_main.port_in_use("127.0.0.1", port)
        monkeypatch.setattr("uvicorn.run", lambda *a, **k: pytest.fail("should not start"))
        with pytest.raises(SystemExit) as exit_info:
            cli_main.main(["serve", "--port", str(port)])
    assert "already in use" in str(exit_info.value)
    assert f"--port {port + 1}" in str(exit_info.value)


def test_serving_on_a_named_host_allows_that_name(monkeypatch, capsys):
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, host, port: started.update(host=host))
    monkeypatch.setattr(cli_main, "port_in_use", lambda host, port: False)
    monkeypatch.delenv("EVIDENCELOOP_ALLOWED_HOSTS", raising=False)
    cli_main.main(["serve", "--host", "192.168.1.20", "--port", "8123"])
    assert started == {"host": "192.168.1.20"}
    import os
    assert os.environ.pop("EVIDENCELOOP_ALLOWED_HOSTS") == "192.168.1.20"
    output = capsys.readouterr()
    assert "no login" in output.err
    assert "http://192.168.1.20:8123" in output.out


# ---------------------------------------------------------------------------- analyze

SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(("argv", "url", "commit"), [
    (["owner/repo"], "https://github.com/owner/repo", None),
    (["owner/repo", "--commit", SHA], "https://github.com/owner/repo", SHA),
    ([f"https://github.com/owner/repo/commit/{SHA}"],
     f"https://github.com/owner/repo/commit/{SHA}", None),
    ([f"github:owner/repo@{SHA}"], "https://github.com/owner/repo", SHA),
    ([f"github:owner/repo@{SHA}", "--commit", SHA], "https://github.com/owner/repo", SHA),
])
def test_analyze_can_pin_a_commit(isolated_storage, monkeypatch, capsys, argv, url, commit):
    seen = {}

    def fake_ingest(source, scope=None, commit=None):
        seen.update(url=source, commit=commit)
        return {"snapshot_id": "github:owner/repo@" + (commit or "f" * 40)}

    monkeypatch.setattr(cli_main, "ingest_github_repository", fake_ingest)
    monkeypatch.setattr(cli_main, "run_full_analysis", lambda snapshot_id, progress=None: {})
    cli_main.main(["analyze", *argv, "--json"])
    assert seen == {"url": url, "commit": commit}


@pytest.mark.parametrize("argv", [
    [f"github:owner/repo@{SHA}", "--commit", "f" * 40],  # two different commits
    [f"github:owner/repo@{SHA}#src"],                     # a scoped snapshot id
    ["github:owner/repo@abc1234"],                        # a short SHA
    ["upload.zip", "--commit", SHA],
])
def test_analyze_refuses_a_pin_it_cannot_honour(isolated_storage, monkeypatch, argv):
    monkeypatch.setattr(cli_main, "ingest_github_repository",
                        lambda *a, **k: pytest.fail("should not ingest"))
    monkeypatch.setattr(cli_main, "ingest_zip_file", lambda *a, **k: pytest.fail("no zip"))
    with pytest.raises(SystemExit) as exit_info:
        cli_main.main(["analyze", *argv])
    assert exit_info.value.code not in (0, None)
