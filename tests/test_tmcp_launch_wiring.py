"""Slice 2: AutonomousExecutionService._launch routes through the TMCP bridge
only with PROJECTFLOW_TMCP_BRIDGE=1, and never falls back to the local PTY.

The service is built with stub collaborators so the REAL `_launch` /
`_launch_via_tmcp` code runs; the bridge is a recording fake here (the real
bridge + real Terminal MCP run in the combined-tree E2E).
"""
from __future__ import annotations

import asyncio

import pytest

from app.services import autonomous_execution_service as aes
from app.services.autonomous_execution_service import AutonomousExecutionService, _SUPERVISOR_LEASE_OWNER
from app.services.tmcp_dispatch_bridge import receiver_capabilities_via

WS = {"id": 3, "base_commit": "a" * 40, "branch": "agent/claude/task-7", "worktree_path": "/w/task-7",
      "status": "CREATED"}


class DB:
    def __init__(self):
        self.events = []

    def one(self, sql, params=()):
        if "FROM repositories" in sql:
            return {"id": 1, "default_branch": "main", "repo_path": "/r"}
        return None

    def all(self, sql, params=()):
        return [dict(WS)] if "FROM agent_workspaces" in sql else []

    def execute(self, *a, **k):
        return None

    def event(self, kind, ident, name, detail=""):
        self.events.append((name, detail))


class Bridge:
    def __init__(self, outcome="DISPATCHED", code="RUNNING", enabled=True):
        self.enabled = enabled
        self.calls = []
        self.reply = {"outcome": outcome, "code": code, "request_key": "pf:7:3:0", "tmcp_task_id": "dt_1"}

    async def dispatch(self, **kwargs):
        self.calls.append(kwargs)
        return dict(self.reply)


@pytest.fixture
def svc(monkeypatch):
    service = object.__new__(AutonomousExecutionService)
    service.db = DB()
    service.dispatch_gate = None
    service.changes = type("C", (), {"get": staticmethod(lambda _id: {"id": 1})})()
    service.worktree_manager = None
    service.pty_starts = []
    service._start_builder_session = lambda ws, **k: service.pty_starts.append(ws["id"]) or "sess-1"
    service._task = lambda task_id: {"id": task_id, "status": "ACTIVE", "change_id": 1, "task_type": None}
    service._supervisor_lease_is_current = lambda owner_id=None: True
    service.tmcp_bridge = None
    service.tmcp_target_for = None
    service.tmcp_prompt_for = None
    return service


def test_flag_off_keeps_the_local_pty_path(svc, monkeypatch):
    monkeypatch.delenv("PROJECTFLOW_TMCP_BRIDGE", raising=False)
    svc.tmcp_bridge = Bridge()
    result = svc._launch(7, 1, "claude")
    assert result["outcome"] == "LAUNCHED" and result["session_id"] == "sess-1"
    assert svc.pty_starts == [3] and svc.tmcp_bridge.calls == []


@pytest.mark.parametrize("setup,code", [
    (lambda s: None, "TMCP_BRIDGE_NOT_CONFIGURED"),
    (lambda s: setattr(s, "tmcp_bridge", Bridge(enabled=False)), "TMCP_BRIDGE_NOT_CONFIGURED"),
    (lambda s: setattr(s, "tmcp_bridge", Bridge()), "TMCP_ROUTING_NOT_CONFIGURED"),
    (lambda s: (setattr(s, "tmcp_bridge", Bridge()), setattr(s, "tmcp_target_for", lambda *a: None),
                setattr(s, "tmcp_prompt_for", lambda *a: "p")), "TMCP_TARGET_UNAVAILABLE"),
    (lambda s: (setattr(s, "tmcp_bridge", Bridge()), setattr(s, "tmcp_target_for", lambda *a: "t"),
                setattr(s, "tmcp_prompt_for", lambda *a: " ")), "TMCP_PROMPT_UNAVAILABLE"),
])
def test_flag_on_without_configuration_blocks_and_never_starts_a_pty(svc, monkeypatch, setup, code):
    monkeypatch.setenv("PROJECTFLOW_TMCP_BRIDGE", "1")
    setup(svc)
    result = svc._launch(7, 1, "claude")
    assert (result["outcome"], result["code"]) == ("BLOCKED", code)
    assert svc.pty_starts == []
    assert ("AUTO_EXECUTION_BLOCKED", code) in svc.db.events


def _configure(svc, bridge):
    svc.tmcp_bridge = bridge
    svc.tmcp_target_for = lambda ws, t, provider: f"dell-linux/harness-pf-{t['id']}"
    svc.tmcp_prompt_for = lambda ws, t: f"implement {t['id']}"


def test_flag_on_dispatches_through_the_bridge_with_exact_workspace_identity(svc, monkeypatch):
    monkeypatch.setenv("PROJECTFLOW_TMCP_BRIDGE", "1")
    bridge = Bridge()
    _configure(svc, bridge)
    result = svc._launch(7, 1, "claude")
    assert result == {"outcome": "LAUNCHED", "task_id": 7, "workspace_id": 3, "session_id": None, "via": "tmcp",
                      "request_key": "pf:7:3:0", "tmcp_task_id": "dt_1"}
    assert bridge.calls == [{"task_id": 7, "workspace_id": 3, "attempt": 0, "target": "dell-linux/harness-pf-7",
                             "prompt": "implement 7", "base_commit": "a" * 40, "branch": "agent/claude/task-7",
                             "worktree": "/w/task-7"}]
    assert svc.pty_starts == []
    assert svc.db.events[-1][0] == "AUTO_BUILDER_DISPATCHED_TMCP"


@pytest.mark.parametrize("outcome,code,expected", [
    ("BLOCKED", "RECEIVER_FENCING_UNSUPPORTED", "TMCP_BLOCKED:RECEIVER_FENCING_UNSUPPORTED"),
    ("BLOCKED", "FENCE_AUTHORITY_UNAVAILABLE", "TMCP_BLOCKED:FENCE_AUTHORITY_UNAVAILABLE"),
    ("UNCERTAIN", "DISPATCH_UNCERTAIN", "TMCP_UNCERTAIN:DISPATCH_UNCERTAIN"),
    ("BLOCKED", "FENCE_SUPERSEDED", "TMCP_BLOCKED:FENCE_SUPERSEDED"),
])
def test_bridge_refusals_are_typed_and_never_fall_back(svc, monkeypatch, outcome, code, expected):
    monkeypatch.setenv("PROJECTFLOW_TMCP_BRIDGE", "1")
    _configure(svc, Bridge(outcome, code))
    result = svc._launch(7, 1, "claude")
    assert (result["outcome"], result["code"]) == ("BLOCKED", expected)
    assert svc.pty_starts == []


def test_lease_lost_before_dispatch_makes_no_bridge_call(svc, monkeypatch):
    monkeypatch.setenv("PROJECTFLOW_TMCP_BRIDGE", "1")
    bridge = Bridge()
    _configure(svc, bridge)
    svc._supervisor_lease_is_current = lambda owner_id=None: False
    assert svc._launch(7, 1, "claude")["code"] == "SUPERVISOR_LEASE_LOST"
    assert bridge.calls == [] and svc.pty_starts == []


def test_strict_bridge_lease_requires_a_leased_tick(svc):
    assert svc.tmcp_lease_is_current() is False  # no owner in context: never authorizes
    token = _SUPERVISOR_LEASE_OWNER.set("owner-1")
    try:
        assert svc.tmcp_lease_is_current() is True
        svc._supervisor_lease_is_current = lambda owner_id=None: False
        assert svc.tmcp_lease_is_current() is False
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)


def test_launch_works_from_inside_a_running_event_loop(svc, monkeypatch):
    monkeypatch.setenv("PROJECTFLOW_TMCP_BRIDGE", "1")
    _configure(svc, Bridge())

    async def inside():
        return svc._launch(7, 1, "claude")

    assert asyncio.run(inside())["outcome"] == "LAUNCHED"


def test_receiver_capabilities_come_from_the_receiver():
    async def turn(args):
        assert args == {"action": "supervise_capabilities"}
        return {"status": "OK", "capabilities": ["pf-fence-v1", "session-pin-v1", 7]}

    async def failing(args):
        return {"status": "FAILED", "error": "UNKNOWN_ACTION"}

    assert asyncio.run(receiver_capabilities_via(turn)()) == {"pf-fence-v1", "session-pin-v1"}
    assert asyncio.run(receiver_capabilities_via(failing)()) == frozenset()


def test_coroutine_worker_keeps_the_callers_lease_context():
    """Codex review of #150 (P2): on a thread that already runs an event loop,
    the bridge coroutine still sees the supervisor lease owner."""
    import asyncio

    from app.services.autonomous_execution_service import _run_coroutine

    async def owner():
        return _SUPERVISOR_LEASE_OWNER.get()

    async def inside_a_loop():
        token = _SUPERVISOR_LEASE_OWNER.set("owner-ctx")
        try:
            return _run_coroutine(owner())
        finally:
            _SUPERVISOR_LEASE_OWNER.reset(token)

    assert asyncio.run(inside_a_loop()) == "owner-ctx"
