"""/ws/sessions/{sid} admission: Origin, DNS rebinding, login, org role.

Before this, the handler accepted every handshake and forwarded stdin to an
INTERACTIVE agent PTY with no Origin, login or membership check -- any page
the browser visited (cross-site WebSocket hijacking) or any user of another
org could type into an agent session.
"""
from __future__ import annotations

import threading

import pytest
from starlette.websockets import WebSocketDisconnect

from app.services import ws_guard
from tests.test_b03_authz import two_org_fixture, captured_logs  # noqa: F401  (fixtures)


class FakeLive:
    def __init__(self, db=None, sid=None):
        self._db, self._sid = db, sid
        self.mode = "INTERACTIVE"
        self.closed = False
        self.written: list[bytes] = []
        self.resized: list[tuple[int, int]] = []
        # tests/pfs_test_helpers joins every live session's reader at teardown.
        self._thread = threading.Thread(target=lambda: None)
        self._thread.start()

    def subscribe(self, _cb):
        return b"tail"

    def unsubscribe(self, _cb):
        pass

    def write(self, data):
        self.written.append(data)

    def resize(self, rows, cols):
        self.resized.append((rows, cols))

    def stop(self):
        self.closed = True
        if self._db is not None:
            self._db.execute("UPDATE agent_sessions SET status='EXITED' WHERE id=?", (self._sid,))


def _register_session(app, repository_id, worktree):
    db = app.state.db
    wid = db.execute(
        "INSERT INTO agent_workspaces(repository_id,agent,task_name,branch,worktree_path,base_branch,base_commit) "
        "VALUES(?,?,?,?,?,?,?)",
        (repository_id, "codex", "t", f"b-{worktree}", str(worktree), "main", "0" * 40))
    sid = db.execute(
        "INSERT INTO agent_sessions(workspace_id,agent,command_profile,cwd,status) VALUES(?,?,?,?,?)",
        (wid, "codex", "default", str(worktree), "RUNNING"))
    live = FakeLive(db, sid)
    app.state.agent_sessions._live[sid] = live
    return sid, live


def _type(client, sid, headers=None):
    with client.websocket_connect(f"/ws/sessions/{sid}", headers=headers or {}) as ws:
        assert ws.receive_bytes() == b"tail"
        ws.send_text('{"type":"resize","rows":40,"cols":100}')
        ws.send_bytes(b"echo hi\n")


def _refused(client, sid, headers=None):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/ws/sessions/{sid}", headers=headers or {}) as ws:
            first = ws.receive_json()
            assert first["type"] == "refused", first
            ws.send_bytes(b"rm -rf /\n")
            ws.receive_bytes()
    return exc.value.code


@pytest.fixture(autouse=True)
def _fresh_audit_throttle():
    ws_guard._last_audit.clear()


def _events(db, sid):
    return [r["details"] for r in db.all(
        "SELECT details FROM workspace_events WHERE entity_type='agent_session' AND entity_id=? "
        "AND action='SESSION_WS_REFUSED'", (sid,))]


# ---------------------------------------------------------------- pure checks
@pytest.mark.parametrize("origin, host, verdict", [
    (None, "127.0.0.1:8765", None),
    ("http://127.0.0.1:8765", "127.0.0.1:8765", None),
    ("https://pf.example.com", "pf.example.com", None),
    ("http://evil.example", "127.0.0.1:8765", "CROSS_ORIGIN_REFUSED"),
    ("http://127.0.0.1:9999", "127.0.0.1:8765", "CROSS_ORIGIN_REFUSED"),
    ("null", "127.0.0.1:8765", "CROSS_ORIGIN_REFUSED"),
    ("file://", "127.0.0.1:8765", "CROSS_ORIGIN_REFUSED"),
    ("http://127.0.0.1:8765", None, "HOST_MISSING"),
])
def test_origin_verdict(origin, host, verdict):
    assert ws_guard.origin_verdict(origin, host) == verdict


@pytest.mark.parametrize("host, ok", [
    ("127.0.0.1:8765", True), ("localhost:8765", True), ("[::1]:8765", True),
    ("100.81.85.120:8765", True), ("192.168.1.5", True),
    ("dell:8765", True), ("dell.tail1234.ts.net", True), ("localhost.:8765", True),
    ("evil.example:8765", False), ("localhost.evil.example", False), ("ts.net.evil.example", False),
    ("", False),
])
def test_host_without_login(host, ok, monkeypatch):
    monkeypatch.delenv("PROJECTFLOW_WS_ALLOWED_HOSTS", raising=False)
    assert (ws_guard.host_verdict_without_login(host) is None) is ok


def test_named_host_allowed_only_when_listed(monkeypatch):
    monkeypatch.setenv("PROJECTFLOW_WS_ALLOWED_HOSTS", "pf.tailnet.ts.net")
    monkeypatch.setenv("PROJECTFLOW_WS_ALLOWED_HOSTS", "pf.example.com")
    assert ws_guard.host_verdict_without_login("pf.example.com.:8765") is None
    assert ws_guard.host_verdict_without_login("evil.example") == "HOST_NOT_ALLOWED"


# ---------------------------------------------------------------- AUTH_MODE=none
def test_none_mode_cross_origin_page_cannot_type(client, git_repo):
    db = client.app.state.db
    rid = db.execute("INSERT INTO repositories(repo_name,repo_path) VALUES(?,?)", ("r", str(git_repo[1])))
    sid, live = _register_session(client.app, rid, git_repo[0] / "wt-none")
    code = _refused(client, sid, {"origin": "http://evil.example", "host": "127.0.0.1:8765"})
    assert code == 1008 and live.written == []
    assert any("CROSS_ORIGIN_REFUSED" in e for e in _events(db, sid))


def test_none_mode_dns_rebinding_cannot_type(client, git_repo):
    db = client.app.state.db
    rid = db.execute("INSERT INTO repositories(repo_name,repo_path) VALUES(?,?)", ("r", str(git_repo[1])))
    sid, live = _register_session(client.app, rid, git_repo[0] / "wt-rebind")
    code = _refused(client, sid, {"origin": "http://evil.example:8765", "host": "evil.example:8765"})
    assert code == 1008 and live.written == []
    assert any("HOST_NOT_ALLOWED" in e for e in _events(db, sid))


def test_none_mode_same_origin_and_non_browser_still_work(client, git_repo):
    db = client.app.state.db
    rid = db.execute("INSERT INTO repositories(repo_name,repo_path) VALUES(?,?)", ("r", str(git_repo[1])))
    sid, live = _register_session(client.app, rid, git_repo[0] / "wt-ok")
    _type(client, sid, {"origin": "http://127.0.0.1:8765", "host": "127.0.0.1:8765"})
    _type(client, sid)  # no Origin: not a browser page; single-user mode unchanged
    assert live.written == [b"echo hi\n", b"echo hi\n"]
    assert live.resized == [(40, 100), (40, 100)]


# ---------------------------------------------------------------- AUTH_MODE=required
@pytest.fixture
def org_session(two_org_fixture, git_repo):
    f = two_org_fixture
    sid, live = _register_session(f["owner"].app, f["rid_a"], git_repo[0] / "wt-org-a")
    return f, sid, live


def test_required_mode_anonymous_is_refused(org_session):
    from fastapi.testclient import TestClient
    f, sid, live = org_session
    anonymous = TestClient(f["owner"].app)
    assert _refused(anonymous, sid) == 1008
    assert live.written == []
    assert any("AUTHENTICATION_REQUIRED" in e for e in _events(f["db"], sid))


def test_required_mode_other_org_owner_is_refused(org_session):
    f, sid, live = org_session
    assert _refused(f["outsider"], sid) == 1008
    assert live.written == [] and live.resized == []
    assert any("NOT_FOUND" in e for e in _events(f["db"], sid))


def test_required_mode_viewer_watches_but_cannot_type_or_resize(org_session):
    f, sid, live = org_session
    _type(f["viewer"], sid)
    assert live.written == [] and live.resized == []


def test_required_mode_member_and_owner_can_type(org_session):
    f, sid, live = org_session
    _type(f["member"], sid)
    _type(f["owner"], sid)
    assert live.written == [b"echo hi\n", b"echo hi\n"]


def test_required_mode_member_from_cross_site_page_is_refused(org_session):
    f, sid, live = org_session
    code = _refused(f["member"], sid, {"origin": "http://evil.example", "host": "testserver"})
    assert code == 1008 and live.written == []


def test_refusal_audit_is_throttled(client, git_repo):
    db = client.app.state.db
    rid = db.execute("INSERT INTO repositories(repo_name,repo_path) VALUES(?,?)", ("r", str(git_repo[1])))
    sid, live = _register_session(client.app, rid, git_repo[0] / "wt-flood")
    for _ in range(5):
        _refused(client, sid, {"origin": "http://evil.example", "host": "127.0.0.1:8765"})
    assert len(_events(db, sid)) == 1 and live.written == []
