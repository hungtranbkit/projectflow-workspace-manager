"""Native Shell sessions (third mode beside Codex/Claude).

Everything here runs a REAL bash on a REAL PTY as the test user; no
process, signal or PTY is faked. Only the policy inputs that cannot be
produced honestly on a dev box (running as root, low memory) are injected.
"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.services.shell_sessions import (ExitMarkerParser, ShellError, ShellPolicy, ShellSessionService,
                                         build_rcfile, sanitized_env, strip_markers)
from conftest import build_client
from tests.pfs_test_helpers import cleanup_test_client
from tests.workspace_contract import workspace_contract

LOOPBACK = ("127.0.0.1", 50000)
SAME_ORIGIN = {"origin": "http://127.0.0.1", "host": "127.0.0.1"}  # WS TestClient ignores base_url


# ---------------------------------------------------------------- helpers
@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


def _make_client(git_repo, tmp_path, monkeypatch, *, enabled=True, client_addr=LOOPBACK, host="127.0.0.1", env=None):
    if enabled:
        monkeypatch.setenv("PROJECTFLOW_SHELL_SESSIONS", "1")
    else:
        monkeypatch.delenv("PROJECTFLOW_SHELL_SESSIONS", raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    root, _ = git_repo
    settings = Settings(root, host, 8765, tmp_path / "test.db", 30, configured_state_dir=tmp_path / "state")
    base = build_client(settings)
    # Single-user mode requires a loopback Host header (DNS-rebinding guard).
    return base, TestClient(base.app, client=client_addr, base_url="http://127.0.0.1")


@pytest.fixture
def shell_client(git_repo, tmp_path, monkeypatch):
    base, c = _make_client(git_repo, tmp_path, monkeypatch)
    try:
        yield c
    finally:
        c.app.state.shell_sessions.shutdown()
        _wait_all_closed(c.app.state.shell_sessions)
        cleanup_test_client(base)


def _wait_all_closed(svc, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline and any(not s.closed for s in list(svc._live.values())):
        time.sleep(0.05)


def _workspace(client, git_repo, title="Shell mode"):
    _, repo = git_repo
    r = client.post("/api/repositories", data={"repo_path": str(repo), "repo_name": "demo", "default_branch": "main"})
    assert r.status_code in (200, 303), r.text
    rid = [x for x in client.get("/api/repositories").json() if x["repo_name"] == "demo"][0]["id"]
    # New Tasks are V2: TaskDispatchGate needs a FeatureSpec link and the
    # seven-section contract, same fixture as the other dispatch tests.
    r = client.post("/api/tasks/create", data={"title": title, "repository_id": rid, "agent": "codex",
                                               "sandbox_profile": "NONE", "risk_profile": "LOW",
                                               **workspace_contract(title)}, follow_redirects=False)
    assert r.status_code == 303, r.text
    tid = int(r.headers["location"].split("/")[-1])
    return client.get(f"/api/tasks/{tid}").json()["workspaces"][0]


def _start(client, wid, **extra):
    r = client.post(f"/api/workspaces/{wid}/shell", data=extra, headers={**SAME_ORIGIN, "accept": "application/json"})
    return r


class Probe:
    """Subscribes to a live shell and exposes output + exit-status events."""

    def __init__(self, live):
        self.out = bytearray()
        self.events: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        live.subscribe(self._on_bytes, self.events.put)
        self.live = live

    def _on_bytes(self, b):
        with self._lock:
            self.out.extend(b)

    def text(self) -> str:
        with self._lock:
            return bytes(self.out).decode("utf-8", "replace")

    def run(self, line: str, timeout=10) -> int:
        self.live.write(line.encode() + b"\r")
        while True:
            ev = self.events.get(timeout=timeout)
            if ev["type"] == "exit_status":
                return ev["rc"]


def _service(tmp_path, **policy):
    import secrets
    from app.db import Database
    db = Database(tmp_path / f"svc-{secrets.token_hex(4)}.db")
    db.init()
    rid = db.execute("INSERT INTO repositories(repo_name,repo_path) VALUES('x',?)", (str(tmp_path),))
    wid = db.execute("INSERT INTO agent_workspaces(repository_id,agent,task_name,branch,worktree_path,base_branch,base_commit) "
                     "VALUES(?,?,?,?,?,?,?)", (rid, "codex", "t", "b", str(tmp_path), "main", "0" * 40))
    svc = ShellSessionService(db, ShellPolicy(enabled=True, stop_grace_seconds=0.5, **policy), reap_interval=3600)
    return svc, wid


@pytest.fixture
def svc(tmp_path):
    services = []

    def make(**policy):
        s, wid = _service(tmp_path, **policy)
        services.append(s)
        return s, wid
    yield make
    for s in services:
        s.shutdown()
        _wait_all_closed(s)


def _gone(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().split()[2]
        return state in ("Z", "X")
    except FileNotFoundError:
        return True


def _wait(pred, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


# ---------------------------------------------------------------- pure units
def test_marker_parser_counts_only_this_session_nonce_across_chunk_splits():
    nonce = "a" * 32
    other = "b" * 32
    p = ExitMarkerParser(nonce)
    first = f"\x1b]6973;pf;{nonce};rc=0\x07".encode()
    assert p.feed(first) == []  # rcfile's own first prompt is not a command
    m = f"out\x1b]6973;pf;{nonce};rc=42\x07".encode()
    assert p.feed(m[:9]) == [] and p.feed(m[9:]) == [42]
    forged = f"\x1b]6973;pf;{other};rc=0\x07".encode()
    assert p.feed(forged) == []
    assert strip_markers(m + forged) == b"out"


def test_rcfile_hides_nonce_from_children_and_keeps_user_prompt_command():
    rc = build_rcfile("c" * 32)
    assert "export" not in rc
    assert ". \"$HOME/.bashrc\"" in rc
    assert "${PROMPT_COMMAND:+; $PROMPT_COMMAND}" in rc


def test_sanitized_env_drops_projectflow_and_provider_secrets():
    env = sanitized_env({"PATH": "/bin", "HOME": "/h", "LC_ALL": "C.UTF-8",
                         "WORKSPACE_MANAGER_SESSION_SECRET": "s", "GITHUB_TOKEN": "t",
                         "WORKSPACE_MANAGER_SECRET_ENCRYPTION_KEYS": "k", "ANTHROPIC_API_KEY": "a",
                         "SSH_AUTH_SOCK": "/tmp/agent", "SUDO_ASKPASS": "/x"}, session_id=3, node_id="n")
    assert set(env) == {"PATH", "HOME", "LC_ALL", "TERM", "COLORTERM", "PROJECTFLOW_SHELL_SESSION", "PROJECTFLOW_NODE"}


def test_policy_is_off_by_default_and_only_literal_1_enables():
    assert ShellPolicy.from_env({}).enabled is False
    for value in ("true", "yes", "0", " 2"):
        assert ShellPolicy.from_env({"PROJECTFLOW_SHELL_SESSIONS": value}).enabled is False
    assert ShellPolicy.from_env({"PROJECTFLOW_SHELL_SESSIONS": "1"}).enabled is True


# ---------------------------------------------------------------- service: real bash
def test_native_bash_io_exit_status_and_secret_free_env(svc, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_must_not_leak")
    monkeypatch.setenv("WORKSPACE_MANAGER_SESSION_SECRET", "must_not_leak")
    s, wid = svc()
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    probe = Probe(s.get(sid))
    assert probe.run("true") == 0
    assert probe.run("false") == 1
    assert probe.run("(exit 7)") == 7
    assert probe.run("echo T=${GITHUB_TOKEN:-unset} S=${WORKSPACE_MANAGER_SESSION_SECRET:-unset} "
                     "N=$(bash -c 'echo ${__pf_nonce:-hidden}') U=$(id -u)") == 0
    assert re.search(rf"T=unset S=unset N=hidden U={os.geteuid()}", probe.text())
    assert probe.run("pwd") == 0 and str(tmp_path) in probe.text()
    row = s.row(sid)
    assert row["command_count"] == 5 and row["last_command_exit"] == 0 and row["uid"] == os.geteuid()
    assert not list(Path(os.environ.get("TMPDIR", "/tmp")).glob(f"pf-shell-*{sid}*.rc"))


def test_forged_status_from_program_output_is_not_counted(svc, tmp_path):
    s, wid = svc()
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    probe = Probe(s.get(sid))
    rc = probe.run("printf '\\033]6973;pf;%s;rc=99\\007' 0123456789abcdef0123456789abcdef; (exit 3)")
    assert rc == 3
    assert s.row(sid)["command_count"] == 1


def test_cancel_interrupts_foreground_job_with_sigint(svc, tmp_path):
    s, wid = svc()
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    live = s.get(sid)
    probe = Probe(live)
    assert probe.run("true") == 0
    live.write(b"sleep 30\r")
    assert _wait(lambda: live.foreground_pgrp() not in (None, live.pid))
    assert s.cancel(sid, "t") == "SIGINT_FOREGROUND"
    ev = probe.events.get(timeout=5)
    assert ev == {"type": "exit_status", "rc": 130}
    assert s.row(sid)["cancel_count"] == 1
    assert live.closed is False  # cancel never kills the shell itself


def test_cancel_at_idle_prompt_sends_ctrl_c_not_a_signal_to_the_shell(svc, tmp_path):
    s, wid = svc()
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    probe = Probe(s.get(sid))
    assert probe.run("true") == 0
    assert s.cancel(sid, "t") == "CTRL_C_PROMPT"
    # bash's own behavior: ^C at the prompt redraws it with $?=130
    assert probe.events.get(timeout=5) == {"type": "exit_status", "rc": 130}
    assert probe.run("echo still-alive") == 0 and "still-alive" in probe.text()


def test_stop_terminates_shell_and_background_jobs(svc, tmp_path):
    s, wid = svc()
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    live = s.get(sid)
    probe = Probe(live)
    assert probe.run("sleep 1000 & echo BG=$!") == 0
    bg = int(re.findall(r"BG=(\d+)", probe.text())[-1])
    assert s.stop(sid, "t") is True
    assert _wait(lambda: live.closed)
    assert _wait(lambda: _gone(bg))
    row = s.row(sid)
    assert row["status"] == "EXITED" and row["stop_reason"] == "STOPPED_BY_USER"
    actions = [e["action"] for e in s.db.all("SELECT action FROM workspace_events WHERE entity_type='shell' AND entity_id=?", (sid,))]
    assert actions[:1] == ["SHELL_STARTED"] and "SHELL_STOP_REQUESTED" in actions and actions[-1] == "SHELL_EXITED"


def test_exit_with_nohup_job_still_cleans_up_session_processes(svc, tmp_path):
    s, wid = svc()
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    live = s.get(sid)
    probe = Probe(live)
    assert probe.run("nohup sleep 1000 >/dev/null 2>&1 & echo BG=$!") == 0
    bg = int(re.findall(r"BG=(\d+)", probe.text())[-1])
    live.write(b"exit\r")
    if not _wait(lambda: live.closed, 3):
        s.reap_once()  # the nohup job may still hold the PTY open
    assert _wait(lambda: live.closed)
    assert _wait(lambda: _gone(bg))
    assert s.row(sid)["status"] == "EXITED"


def test_capacity_cap_and_low_memory_refuse_before_spawning(svc, tmp_path):
    s, wid = svc(max_sessions=1)
    s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    with pytest.raises(ShellError) as e:
        s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    assert e.value.code == "SHELL_CAPACITY_EXCEEDED" and e.value.http_status == 429
    s2, wid2 = svc()
    s2.mem_probe = lambda: 64
    with pytest.raises(ShellError) as e:
        s2.start(workspace_id=wid2, task_id=None, cwd=tmp_path, actor="t")
    assert e.value.code == "NODE_CAPACITY_LOW"
    assert s2.db.one("SELECT COUNT(*) n FROM shell_sessions")["n"] == 0  # refused before any row/spawn


def test_refuses_to_run_as_root_and_refuses_other_nodes(svc, tmp_path):
    s, wid = svc()
    s.geteuid = lambda: 0
    with pytest.raises(ShellError) as e:
        s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    assert e.value.code == "SHELL_REFUSED_ROOT"
    s.geteuid = os.geteuid
    with pytest.raises(ShellError) as e:
        s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t", node_id="some-other-node")
    assert e.value.code == "NODE_NOT_AVAILABLE"


def test_disabled_policy_refuses(tmp_path):
    s, wid = _service(tmp_path)
    s.policy = ShellPolicy(enabled=False)
    with pytest.raises(ShellError) as e:
        s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    assert e.value.code == "SHELL_DISABLED"


def test_viewer_disconnect_keeps_shell_then_detached_timeout_reaps(svc, tmp_path):
    s, wid = svc(detached_timeout_seconds=1)
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    live = s.get(sid)
    send, ev = (lambda b: None), (lambda e: None)
    live.subscribe(send, ev)
    live.unsubscribe(send, ev)  # browser went away
    assert s.reap_once() == [] and not live.closed
    live.detached_since -= 2
    assert s.reap_once() == [(sid, "DETACHED_TIMEOUT")]
    assert _wait(lambda: live.closed)
    assert s.row(sid)["stop_reason"] == "DETACHED_TIMEOUT"


def test_idle_and_lifetime_limits(svc, tmp_path):
    s, wid = svc(idle_timeout_seconds=1, max_lifetime_seconds=3600)
    sid = s.start(workspace_id=wid, task_id=None, cwd=tmp_path, actor="t")
    live = s.get(sid)
    live.subscribe(lambda b: None, lambda e: None)
    _wait(lambda: s.row(sid)["last_activity_at"] is not None)
    live.last_activity -= 5
    assert s.reap_once() == [(sid, "IDLE_TIMEOUT")]
    s2, wid2 = svc(max_lifetime_seconds=1)
    sid2 = s2.start(workspace_id=wid2, task_id=None, cwd=tmp_path, actor="t")
    s2.get(sid2).subscribe(lambda b: None, lambda e: None)
    s2.get(sid2).started_monotonic -= 5
    assert s2.reap_once() == [(sid2, "MAX_LIFETIME")]


def test_restart_marks_running_rows_lost_never_running(svc, tmp_path):
    s, wid = svc()
    s.db.execute("INSERT INTO shell_sessions(workspace_id,node_id,shell,launcher_sha256,cwd,uid,status,started_by,"
                 "started_surface,attach_token_sha256,started_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (wid, "n", "/bin/bash", "x", str(tmp_path), 1000, "RUNNING", "t", "web", "x", "now"))
    s.reconcile_on_startup()
    assert {r["status"] for r in s.db.all("SELECT status FROM shell_sessions")} == {"LOST"}


# ---------------------------------------------------------------- HTTP + WebSocket
def _attach_token(client, wid, sid):
    page = client.get(f"/workspaces/{wid}/shell/{sid}")
    assert page.status_code == 200, page.text
    assert page.headers["cache-control"] == "no-store"
    assert "?token=" not in page.text
    return re.search(r"'pf-token\.' \+ \"([^\"]+)\"", page.text).group(1)


def _proto(token):
    return ["pf-shell.v1", f"pf-token.{token}"]


def _recv_until(ws, pred, limit=400):
    for _ in range(limit):
        msg = ws.receive()
        if msg.get("type") == "websocket.close":
            raise AssertionError("closed")
        if pred(msg):
            return msg
    raise AssertionError("expected frame not seen")


def test_end_to_end_web_shell_roundtrip_status_cancel_and_detach(shell_client, git_repo):
    w = _workspace(shell_client, git_repo)
    page = shell_client.get(f"/workspaces/{w['id']}")
    assert "Open Shell" in page.text and "Native Shell" in page.text
    r = _start(shell_client, w["id"])
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    token = _attach_token(shell_client, w["id"], sid)
    with shell_client.websocket_connect(f"/ws/shell/{sid}", subprotocols=_proto(token), headers=SAME_ORIGIN) as ws:
        assert ws.accepted_subprotocol == "pf-shell.v1"
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["session_id"] == sid
        ws.send_bytes(b"echo pf-$((6*7))\r")
        _recv_until(ws, lambda m: m.get("bytes") and b"pf-42" in m["bytes"])
        st = _recv_until(ws, lambda m: m.get("text") and '"exit_status"' in m["text"])
        assert '"rc": 0' in st["text"]
        ws.send_text('{"type":"input","id":1,"data":"(exit 5)\\r"}')
        _recv_until(ws, lambda m: m.get("text") and '"ack"' in m["text"])
        st = _recv_until(ws, lambda m: m.get("text") and '"exit_status"' in m["text"])
        assert '"rc": 5' in st["text"]
        ws.send_bytes(b"sleep 30\r")
        live = shell_client.app.state.shell_sessions.get(sid)
        assert _wait(lambda: live.foreground_pgrp() not in (None, live.pid))
        ws.send_text('{"type":"cancel"}')
        _recv_until(ws, lambda m: m.get("text") and "SIGINT_FOREGROUND" in m["text"])
        st = _recv_until(ws, lambda m: m.get("text") and '"exit_status"' in m["text"])
        assert '"rc": 130' in st["text"]
    # disconnect: the shell survives, a new viewer can reattach
    assert not live.closed and live.viewer_count() == 0
    info = shell_client.get(f"/api/workspaces/{w['id']}/shell/{sid}").json()["session"]
    assert info["command_count"] == 3 and info["last_command_exit"] == 130 and "attach_token_sha256" not in info
    r = shell_client.post(f"/api/workspaces/{w['id']}/shell/{sid}/stop", headers={**SAME_ORIGIN, "accept": "application/json"})
    assert r.json()["stopping"] is True and r.json()["status"] == "EXITED" and r.json()["stop_reason"] == "STOPPED_BY_USER"
    assert live.closed
    ended = shell_client.get(f"/workspaces/{w['id']}/shell/{sid}")
    assert "pf-token." not in ended.text and "STOPPED_BY_USER" in ended.text
    events = [e["action"] for e in shell_client.app.state.db.all(
        "SELECT action FROM workspace_events WHERE entity_type='shell' AND entity_id=? ORDER BY id", (sid,))]
    for expected in ("SHELL_STARTED", "SHELL_ATTACHED", "SHELL_CANCEL", "SHELL_DETACHED", "SHELL_STOP_REQUESTED", "SHELL_EXITED"):
        assert expected in events


def test_websocket_refuses_wrong_token_and_cross_origin(shell_client, git_repo):
    w = _workspace(shell_client, git_repo)
    sid = _start(shell_client, w["id"]).json()["session_id"]
    token = _attach_token(shell_client, w["id"], sid)
    for protos, headers in ((_proto("wrong"), SAME_ORIGIN),
                            (["pf-shell.v1"], SAME_ORIGIN),
                            (_proto(token), {"origin": "http://evil.example"}),
                            (_proto(token), {"origin": "null"})):
        with pytest.raises(WebSocketDisconnect) as e:
            with shell_client.websocket_connect(f"/ws/shell/{sid}", subprotocols=protos, headers=headers) as ws:
                ws.receive()
        assert e.value.code == 4403
    # the old query-string transport is not accepted either
    with pytest.raises(WebSocketDisconnect):
        with shell_client.websocket_connect(f"/ws/shell/{sid}?token={token}", headers=SAME_ORIGIN) as ws:
            ws.receive()
    refused = shell_client.app.state.db.one(
        "SELECT COUNT(*) n FROM workspace_events WHERE entity_type='shell' AND entity_id=? AND action='SHELL_ATTACH_REFUSED'", (sid,))
    assert refused["n"] == 5


def test_http_refusals_disabled_cross_origin_capacity_and_unknown_node(git_repo, tmp_path, monkeypatch):
    base, c = _make_client(git_repo, tmp_path, monkeypatch, env={"PROJECTFLOW_SHELL_MAX_SESSIONS": "1"})
    try:
        w = _workspace(c, git_repo)
        r = c.post(f"/api/workspaces/{w['id']}/shell", headers={"origin": "http://evil.example"})
        assert r.status_code == 403 and r.json()["code"] == "CROSS_ORIGIN_REFUSED"
        r = c.post(f"/api/workspaces/{w['id']}/shell", headers={"sec-fetch-site": "cross-site"})
        assert r.status_code == 403
        r = _start(c, w["id"], node="nec-not-here")
        assert r.status_code == 400 and r.json()["code"] == "NODE_NOT_AVAILABLE"
        assert _start(c, w["id"]).status_code == 200
        r = _start(c, w["id"])
        assert r.status_code == 429 and r.json()["code"] == "SHELL_CAPACITY_EXCEEDED"
        assert c.app.state.db.one("SELECT COUNT(*) n FROM shell_sessions")["n"] == 1
    finally:
        c.app.state.shell_sessions.shutdown()
        _wait_all_closed(c.app.state.shell_sessions)
        cleanup_test_client(base)


def test_disabled_by_default_hides_button_and_refuses(git_repo, tmp_path, monkeypatch):
    base, c = _make_client(git_repo, tmp_path, monkeypatch, enabled=False)
    try:
        w = _workspace(c, git_repo)
        assert "Open Shell" not in c.get(f"/workspaces/{w['id']}").text
        r = _start(c, w["id"])
        assert r.status_code == 404 and r.json()["code"] == "SHELL_DISABLED"
    finally:
        cleanup_test_client(base)


def test_no_auth_mode_refuses_non_loopback_client_or_bind(git_repo, tmp_path, monkeypatch):
    base, c = _make_client(git_repo, tmp_path, monkeypatch, client_addr=("100.64.0.9", 4000))
    try:
        w = _workspace(c, git_repo)
        r = _start(c, w["id"])
        assert r.status_code == 403 and r.json()["code"] == "SHELL_REQUIRES_AUTH"
    finally:
        cleanup_test_client(base)
    base, c = _make_client(git_repo, tmp_path / "b", monkeypatch, host="0.0.0.0")
    try:
        w = _workspace(c, git_repo, title="Shell mode bind")
        assert _start(c, w["id"]).json()["code"] == "SHELL_REQUIRES_AUTH"
    finally:
        cleanup_test_client(base)


def test_codex_builder_sessions_never_see_shell_rows(shell_client, git_repo):
    """Mode separation: a shell must not become the workspace's Builder
    session (latest_session / agent status / prompt delivery)."""
    w = _workspace(shell_client, git_repo)
    assert _start(shell_client, w["id"]).status_code == 200
    assert shell_client.app.state.db.one("SELECT COUNT(*) n FROM agent_sessions")["n"] == 0
    assert shell_client.app.state.decision.latest_session(w["id"]) is None


def test_dns_rebinding_foreign_host_is_refused_even_when_origin_matches(shell_client, git_repo):
    """A page on evil.example re-resolved to 127.0.0.1: the browser is on
    loopback and sends Origin == Host == evil.example. Every shell surface,
    including the read that carries the attach token, must refuse."""
    w = _workspace(shell_client, git_repo)
    rebound = {"host": "evil.example:8765", "origin": "http://evil.example:8765", "accept": "application/json"}
    r = shell_client.post(f"/api/workspaces/{w['id']}/shell", headers=rebound)
    assert r.status_code == 403 and r.json()["code"] == "HOST_NOT_LOOPBACK", r.text
    sid = _start(shell_client, w["id"]).json()["session_id"]
    page = shell_client.get(f"/workspaces/{w['id']}/shell/{sid}", headers=rebound)
    assert page.status_code == 403 and "pf-token" not in page.text
    assert shell_client.get(f"/api/workspaces/{w['id']}/shell/{sid}", headers=rebound).status_code == 403
    token = _attach_token(shell_client, w["id"], sid)
    with pytest.raises(WebSocketDisconnect) as e:
        with shell_client.websocket_connect(f"/ws/shell/{sid}", subprotocols=_proto(token),
                                            headers={"host": "evil.example:8765",
                                                     "origin": "http://evil.example:8765"}) as ws:
            ws.receive()
    assert e.value.code == 4403


@pytest.mark.parametrize("host", ["localhost:8765", "127.0.0.1:8765", "[::1]:8765"])
def test_loopback_host_names_are_accepted(shell_client, git_repo, host):
    w = _workspace(shell_client, git_repo)
    r = shell_client.get(f"/api/workspaces/{w['id']}/shell/status", headers={"host": host})
    assert r.status_code == 200, r.text
