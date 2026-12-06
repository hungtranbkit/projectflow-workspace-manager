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
