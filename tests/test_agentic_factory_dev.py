"""Agentic Factory DEV preview: OFF by default, isolation refused-if-wrong,
token never rendered. The live dispatch path is the cross-repo composition
already covered by scripts/e2e_pf_surface; it is exercised for real by
scripts/agentic_factory_dev/dev.sh (evidence in docs/AGENTIC_FACTORY_DEV.md)."""
from __future__ import annotations

import os

import pytest

from app.db import Database
from app.services import agentic_factory_dev as af


def _env(root, **over):
    tok = root / "secrets" / "t.token"
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text("s3cr3t-token-value\n")
    os.chmod(tok, 0o600)
    env = {"AF_DEV_ROOT": str(root), "AF_DEV_TMCP_URL": "http://127.0.0.1:18871/pf/mcp",
           "AF_DEV_TOKEN_FILE": str(tok), "AF_DEV_TMUX_SOCKET": "af-dev-test"}
    env.update(over)
    return env


def _db(tmp_path):
    db = Database(tmp_path / "pf.db")
    db.init()
    return db


def test_off_by_default():
    assert af.enabled({}) is False
    assert af.enabled({af.ENV_FLAG: "1"}) is True


@pytest.mark.parametrize("over", [
    {"AF_DEV_TMCP_URL": "http://127.0.0.1:8768/pf/mcp"},       # production surface port
    {"AF_DEV_TMCP_URL": "http://100.81.85.120:18871/pf/mcp"},  # not loopback
    {"AF_DEV_TMCP_URL": "http://127.0.0.1:18871/mcp"},         # not the scoped surface
    {"AF_DEV_TMUX_SOCKET": ""},                                 # default (production) tmux server
    {"AF_DEV_TMUX_SOCKET": "default"},
])
def test_isolation_refused_if_wrong(tmp_path, over):
    with pytest.raises(af.AgenticFactoryConfigError):
        af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path, **over))


def test_token_outside_root_refused(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside.token"
    outside.write_text("x")
    with pytest.raises(af.AgenticFactoryConfigError):
        af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path, AF_DEV_TOKEN_FILE=str(outside)))


def test_token_must_be_0600(tmp_path):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    os.chmod(svc.token_file, 0o644)
    with pytest.raises(af.AgenticFactoryConfigError):
        svc._token()


def test_task_creation_and_snapshot_without_receiver(tmp_path):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    tid = svc.create_test_task()
    snap = svc.snapshot()
    assert snap["mode"] == af.EXECUTION_MODE and snap["items"][0]["task"]["id"] == tid
    assert snap["items"][0]["ledger"] is None and snap["items"][0]["live"] is None
    assert "s3cr3t" not in repr(snap)
    # Receiver down -> typed health failure, never a fake OK.
    health = svc.receiver_health()
    assert health["ok"] is False and "s3cr3t" not in repr(health)


def test_prompt_carries_attribution_and_no_token(tmp_path):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    prompt = svc._prompt(7, "pf:7:7:0")
    assert "ProjectFlow-Dispatch: pf:7:7:0" in prompt and "{TMCP_TASK_ID}" in prompt
    assert "s3cr3t" not in prompt


def test_route_hidden_when_off(client):
    assert client.get("/agentic-factory").status_code == 404
    assert client.post("/agentic-factory/run-test", data={"nonce": "x"}).status_code == 404
    assert "Agentic Factory" not in client.get("/").text


# ---- real-agent lane (DEV_REAL_AGENT) ---------------------------------------

@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_agent_task_prompt_is_fixed_and_cannot_fake_done(tmp_path, kind):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    tid = svc.create_test_task(kind)
    assert svc.kind_of(tid) == kind
    prompt = svc._prompt(tid, f"pf:{tid}:{tid}:0")
    assert f"ProjectFlow-Dispatch: pf:{tid}:{tid}:0" in prompt and "{TMCP_TASK_ID}" in prompt
    # The literal completion marker never appears in the prompt itself, so the
    # echoed prompt cannot be read as the agent's completion.
    assert "TMCP-DONE:" not in prompt
    assert svc._report_path(tid) == svc._repo(tid) / af.REPORT_NAME


def test_unknown_agent_kind_refused(tmp_path):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    with pytest.raises(af.AgenticFactoryConfigError):
        svc.create_test_task("bash -c rm")


def test_agent_argv_is_bounded(tmp_path):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    claude = svc._agent_argv(1, "claude")
    codex = svc._agent_argv(2, "codex")
    joined = " ".join(claude + codex)
    assert "dangerously" not in joined and "bypass" not in joined
    assert claude[:3] == ["claude", "--permission-mode", "acceptEdits"]
    assert all(t.startswith("Bash(git ") for t in claude[4:])
    assert codex[:5] == ["codex", "-a", "never", "-s", "workspace-write"]


def test_agent_repo_uses_separate_gitdir(tmp_path):
    svc = af.AgenticFactoryDev(_db(tmp_path), _env(tmp_path))
    tid = svc.create_test_task("codex")
    repo = svc._init_repo(tid, "codex")
    assert (repo / ".git").is_file() and svc._gitdir(tid).is_dir()
    assert af.REPORT_NAME in (svc._gitdir(tid) / "info" / "exclude").read_text()


def test_observed_usage_only_when_printed():
    assert af.observed_usage("shell", "Context 50%") is None
    assert af.observed_usage("claude", "nothing here") is None
    pane = "  Context ░░░░░░░░░░ 3% │ Usage █░░░░░░░░░ 10% (resets in 4h 39m)"
    assert af.observed_usage("claude", pane) == {"context_used": "3%", "usage_5h_used": "10% (resets in 4h 39m)"}
    assert af.observed_usage("codex", "⚠ 5h limit: 27% left · resets at 7:38 PM") == {"usage_5h_left": "27%"}


# ---- access: sign-in + CSRF when served beyond loopback --------------------------

def test_routes_require_sign_in_under_auth_required(git_repo, tmp_path, monkeypatch):
    from tests.conftest import build_client, cleanup_test_client
    from cryptography.fernet import Fernet
    from app.config import Settings
    root, _ = git_repo
    monkeypatch.setenv(af.ENV_FLAG, "1")
    for k, v in _env(tmp_path).items():
        monkeypatch.setenv(k, v)
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "auth.db", 30, configured_state_dir=tmp_path / "state",
                        auth_mode="required", session_secret="x" * 48,
                        secret_encryption_keys=(Fernet.generate_key().decode(),))
    c = build_client(settings)
    try:
        r = c.get("/agentic-factory", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/auth/login"
        assert c.get("/agentic-factory.json").status_code == 401
        assert c.post("/agentic-factory/run-test", data={"nonce": "x", "agent": "claude"}).status_code == 401
    finally:
        cleanup_test_client(c)


@pytest.mark.parametrize("bind,auth", [("0.0.0.0", "required"), ("192.168.1.10", "required"),
                                       ("100.81.85.120", "none")])
def test_serve_refuses_non_tailnet_or_unauthenticated_bind(monkeypatch, bind, auth):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "pf_dev_serve", Path(__file__).parents[1] / "scripts/agentic_factory_dev/pf_dev_serve.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("WORKSPACE_MANAGER_PORT", "18872")
    monkeypatch.setenv("AF_DEV_TAILNET_BIND", bind)
    monkeypatch.setenv("WORKSPACE_MANAGER_AUTH_MODE", auth)
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 2


def test_access_log_redacts_query_tokens():
    import importlib.util
    import logging
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "pf_dev_serve", Path(__file__).parents[1] / "scripts/agentic_factory_dev/pf_dev_serve.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "GET", "/auth/verify?token=abcDEF_123-x&x=1", "1.1", 200), None)
    mod.RedactQuerySecrets().filter(rec)
    assert "abcDEF" not in rec.getMessage() and "token=<redacted>&x=1" in rec.getMessage()
