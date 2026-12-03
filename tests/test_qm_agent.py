from __future__ import annotations

import pytest

from app.config import Settings
from app.main import create_app
from app.services.qm_agent import normalize_authorized_qm_origin
from tests.conftest import build_client
from tests.test_b03_authz import captured_logs  # noqa: F401  (fixture)


@pytest.mark.parametrize("value", [
    "http://qm.example.com",
    "https://localhost",
    "https://127.0.0.1",
    "https://user:pass@qm.example.com",
    "https://qm.example.com/path",
    "https://qm.example.com?token=x",
    "https://qm.example.com#fragment",
    "https://qm.example.com:8443",
    "https://qm.example.com:",
    "https://qm.\nexample.com",
])
def test_authorized_origin_rejects_unsafe_or_non_origin_urls(value):
    assert normalize_authorized_qm_origin(value) is None


def test_authorized_origin_normalizes_https_host():
    assert normalize_authorized_qm_origin("https://QM.MesFlow.net:443/") == "https://qm.mesflow.net"


def test_settings_enable_only_a_valid_authorized_origin(monkeypatch):
    from app.config import load_settings

    monkeypatch.setenv("WORKSPACE_MANAGER_QM_AUTHORIZED_URL", "https://QM.MesFlow.net:443/")
    assert load_settings().qm_authorized_url == "https://qm.mesflow.net"
    monkeypatch.setenv("WORKSPACE_MANAGER_QM_AUTHORIZED_URL", "http://qm.mesflow.net")
    assert load_settings().qm_authorized_url is None


def test_local_health_probe_does_not_follow_redirect_or_read_body(monkeypatch):
    from app.services import qm_agent

    calls = {}

    class Response:
        status = 302

        def read(self):
            raise AssertionError("health body must not be read")

    class Connection:
        def __init__(self, host, port, timeout):
            calls.update(host=host, port=port, timeout=timeout)
        def request(self, method, path, headers):
            calls.update(method=method, path=path, headers=headers)
        def getresponse(self):
            return Response()
        def close(self):
            calls["closed"] = True

    monkeypatch.setattr(qm_agent.http.client, "HTTPConnection", Connection)
    assert qm_agent.qm_local_health_ok() is False
    assert calls["host"] == "127.0.0.1" and calls["port"] == 28082
    assert calls["method"] == "GET" and calls["path"] == "/healthz"
    assert calls["closed"] is True


def test_qm_menu_is_hidden_and_page_rejects_when_unconfigured(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "qm_local_health_ok", lambda: pytest.fail("must not probe when disabled"))
    assert 'href="/qm-agent"' not in client.get("/tasks").text
    assert client.get("/qm-agent").status_code == 404
    assert client.get("/api/qm-agent/status").status_code == 404


def test_invalid_configured_origin_keeps_integration_disabled(git_repo, tmp_path):
    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "invalid.db", 30,
                        configured_state_dir=tmp_path / "state",
                        qm_authorized_url="http://qm.mesflow.net")
    client = build_client(settings)
    assert 'href="/qm-agent"' not in client.get("/tasks").text
    assert client.get("/qm-agent").status_code == 404


def test_qm_menu_and_status_report_unavailable_without_proxying(monkeypatch, git_repo, tmp_path):
    from app import main

    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "qm.db", 30,
                        configured_state_dir=tmp_path / "state",
                        qm_authorized_url="https://qm.mesflow.net")
    monkeypatch.setattr(main, "qm_local_health_ok", lambda: False)
    client = build_client(settings)
    html = client.get("/tasks").text
    assert 'href="/qm-agent"' in html
    assert 'href="https://qm.mesflow.net"' not in html
    page = client.get("/qm-agent")
    assert page.status_code == 200
    assert 'href="https://qm.mesflow.net"' in page.text
    assert 'target="_blank"' in page.text
    assert 'rel="noopener noreferrer"' in page.text
    assert 'referrerpolicy="no-referrer"' in page.text
    status = client.get("/api/qm-agent/status")
    assert status.status_code == 200
    assert status.json() == {"configured": True, "healthy": False}


def test_qm_status_reports_healthy_when_loopback_health_succeeds(monkeypatch, git_repo, tmp_path):
    from app import main

    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "healthy.db", 30,
                        configured_state_dir=tmp_path / "state",
                        qm_authorized_url="https://qm.mesflow.net")
    monkeypatch.setattr(main, "qm_local_health_ok", lambda: True)
    client = build_client(settings)
    assert client.get("/api/qm-agent/status").json() == {"configured": True, "healthy": True}


def test_qm_api_rejects_unauthenticated_required_mode(git_repo, tmp_path):
    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "auth.db", 30,
                        configured_state_dir=tmp_path / "state", auth_mode="required",
                        session_secret="test-only-secret-never-a-default",
                        secret_encryption_keys=("M2RXNV3dhIR-lc1WoE8DGxt-kowfK-34xGTIcF1t8m4=",),
                        qm_authorized_url="https://qm.mesflow.net")
    client = build_client(settings)
    assert client.get("/api/qm-agent/status").status_code == 401
    page = client.get("/qm-agent", follow_redirects=False)
    assert page.status_code == 303
    assert page.headers["location"] == "/auth/login"


def test_hosted_mode_never_serves_qm_even_to_signed_in_users(monkeypatch, git_repo, tmp_path, captured_logs):
    """Hosted mode has no instance-operator role, so any tenant member
    (including a fresh self-registered org owner) must not learn this
    machine's QM origin or trigger its loopback probe."""
    from app import main
    from tests.test_b03_authz import _bootstrap, auth_client

    monkeypatch.setattr(main, "qm_local_health_ok", lambda: pytest.fail("must not probe in hosted mode"))
    root, _ = git_repo
    client = auth_client(root, tmp_path, qm_authorized_url="https://qm.mesflow.net")
    _bootstrap(client, captured_logs)
    assert client.get("/api/whoami").status_code == 200
    assert 'href="/qm-agent"' not in client.get("/tasks").text
    assert client.get("/qm-agent", follow_redirects=False).status_code == 404
    assert client.get("/api/qm-agent/status").status_code == 404
    assert "qm.mesflow.net" not in client.get("/tasks").text


def test_status_probe_is_cached_so_floods_do_not_multiply_loopback_probes(monkeypatch, git_repo, tmp_path):
    from app import main

    calls = []
    monkeypatch.setattr(main, "qm_local_health_ok", lambda: calls.append(1) or True)
    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "cache.db", 30,
                        configured_state_dir=tmp_path / "state",
                        qm_authorized_url="https://qm.mesflow.net")
    client = build_client(settings)
    for _ in range(5):
        assert client.get("/api/qm-agent/status").json() == {"configured": True, "healthy": True}
    assert len(calls) == 1
