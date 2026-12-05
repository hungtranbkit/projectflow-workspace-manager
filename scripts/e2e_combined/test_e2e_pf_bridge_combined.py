"""Combined-tree E2E: ProjectFlow bridge (#138 + #141 + #140 D1 + slice-2 wiring)
-> Terminal MCP terminal_turn tool (#154 + #172 + main + #164) -> real tmux.

Disposable everything:
- the private tmux socket and XDG_STATE_HOME come from TMCP's tests/conftest.py;
- tmp git repos and tmp PF DB and ledger.

Nothing production is touched.

Real components:
- `build_mcp()` MCP server and its `terminal_turn` tool (MCPServer.call_tool);
- the DirectTaskSupervisor with session pinning and pf-fence-v1;
- TerminalService on real tmux;
- PF `Database` D1 leases;
- PF `TmcpDispatchBridge` and PF `decode_tool_response`;
- git.

Simulated: the authenticated MCP transport. The SDK's auth middleware sets
`auth_context_var` after validating a bearer token. Here the test sets the same
context var with an AccessToken for a client_id (no HTTP/OAuth server).

Run from the TMCP combined worktree:
    PYTHONPATH=<tmcpcomb>:<pfcomb> python -m pytest -q tests/test_e2e_pf_bridge_combined.py
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

PF_CLIENT = "pf-e2e-client"
AUTH = "projectflow-supervisor"
BRANCH = "agent/claude/e2e-task"


@pytest.fixture
def stack(tmp_path, monkeypatch):
    # Per-test TMCP state (direct_tasks.db incl. the fence high-water table);
    # a restart inside one test reuses it, exactly like a service restart.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "tmcp-state"))
    monkeypatch.setenv("TERMINAL_MCP_PF_FENCE", "1")
    monkeypatch.setenv("TERMINAL_MCP_PF_FENCE_AUTHORITIES", f"{AUTH}={PF_CLIENT}")
    monkeypatch.setenv("TERMINAL_MCP_SUPERVISE_ACCEPT_WAIT", "2")
    from terminal_mcp.core import TerminalService
    from terminal_mcp.grants import SessionGrantStore
    from terminal_mcp.mcp_app import build_mcp
    from tests.conftest import tmux
    from tests.test_node_agent import _config

    from terminal_mcp.controller import build_default_controller
    from terminal_mcp.direct_task import DirectTaskLoop
    loops = []

    def build():
        """A (re)started TMCP: new service + MCP app over the same state dir.
        Like production, a DirectTaskLoop ticks the supervisor; on restart the
        previous loop is stopped first."""
        for loop in loops:
            loop.stop()
        terminal = TerminalService(_config(tmp_path), grants=SessionGrantStore(tmp_path / "grants.db"))
        controller = build_default_controller(terminal)
        server = build_mcp(terminal, controller=controller)
        supervisor = server.direct_task_supervisor

        class Ticker:  # production server_http refreshes the local heartbeat on its own loop
            def tick(self):
                controller.refresh_local_heartbeat(tmux_session_count=1, agent_counts={},
                                                   agent_types=("shell",), agent_version=None)
                return supervisor.tick()

        Ticker().tick()
        loop = DirectTaskLoop(Ticker(), interval=0.5)
        loop.start()
        loops.append(loop)
        return server

    created = []

    def session(name, cwd):
        tmux("new-session", "-d", "-s", name, "-x", "220", "-y", "50", "-c", str(cwd), "-e", "PS1=$ ",
             "bash", "--norc", "--noprofile")
        created.append(name)
        time.sleep(0.4)
        return name

    yield {"build": build, "session": session, "tmp": tmp_path}
    for loop in loops:
        loop.stop()
    for name in created:
        tmux("kill-session", "-t", name, check=False)


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(root: Path, name: str):
    repo = root / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "e2e@example.invalid")
    git(repo, "config", "user.name", "e2e")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", BRANCH)
    return repo, base


def turn_for(server, client_id=PF_CLIENT, *, drop_supervise_reply=False, timeout_before_receiver=False):
    """terminal_turn over the real MCP tool layer, as an authenticated client."""
    from mcp.server.auth.middleware.auth_context import AuthenticatedUser, auth_context_var
    from mcp.server.auth.provider import AccessToken

    from app.services.agent_harness_terminal import decode_tool_response
    state = {"drop": drop_supervise_reply, "timeout": timeout_before_receiver, "supervise_calls": 0}

    async def turn(args):
        if args.get("action") == "supervise":
            if state["timeout"]:
                state["timeout"] = False
                raise TimeoutError("transport timed out before the receiver")
            state["supervise_calls"] += 1
        token = auth_context_var.set(AuthenticatedUser(AccessToken(
            token="opaque", client_id=client_id, scopes=["terminal"]))) if client_id else None
        try:
            result = await server.call_tool("terminal_turn", dict(args))
        finally:
            if token is not None:
                auth_context_var.reset(token)
        decoded = decode_tool_response(result)
        if args.get("action") == "supervise" and state["drop"]:
            state["drop"] = False
            raise TimeoutError("response lost after the receiver acted")
        return decoded

    turn.state = state
    return turn


def shell_prompt(repo, key, report, *, sleep=0):
    payload = (f'{{"request_key":"{key}","pf_task_id":%s,"attempt":0,"tmcp_task_id":"{{TMCP_TASK_ID}}",'
               f'"branch":"{BRANCH}","worktree":"{repo}","commit":"%s"}}')
    return (f"{'sleep ' + str(sleep) + ' && ' if sleep else ''}cd {repo} && "
            f"git commit -q --allow-empty -m 'e2e {key}' -m 'ProjectFlow-Dispatch: {key}' && "
            f"printf '{payload}\\n' {key.split(':')[1]} \"$(git rev-parse HEAD)\" > {report} && "
            f"printf 'TMCP-%s:%s\\n' DONE {{TMCP_TASK_ID}}")


def make_bridge(env, turn, repo, fence_authority, lease_is_current, report, ledger_name="ledger.db"):
    from app.services.git_workspace import GitWorkspaceService
    from app.services.tmcp_dispatch_bridge import (DispatchLedger, RepoGitEvidence, TmcpDispatchBridge,
                                                   receiver_capabilities_via)

    def report_of(row):
        path = Path(report)
        return json.loads(path.read_text()) if path.exists() else None

    return TmcpDispatchBridge(
        DispatchLedger(env["tmp"] / ledger_name), turn, enabled=True,
        git=RepoGitEvidence(GitWorkspaceService(env["tmp"]), repo),
        fence_authority=fence_authority, receiver_capabilities=receiver_capabilities_via(turn),
        report_of=report_of, lease_is_current=lease_is_current)


def pf_db(env):
    from app.db import Database
    db = Database(env["tmp"] / "pf.db")
    db.init()
    return db


def wait_done(bridge, key, seconds=40):
    deadline = time.time() + seconds
    last = None
    while time.time() < deadline:
        last = asyncio.run(bridge.observe(key))
        if last.get("outcome") == "DONE":
            return last
        time.sleep(0.5)
    return last


def trailer_commits(repo, key):
    return int(git(repo, "rev-list", "--count", f"--grep=ProjectFlow-Dispatch: {key}", BRANCH))


def dispatch(bridge, repo, base, key_parts, target, prompt):
    task_id, ws = key_parts
    return asyncio.run(bridge.dispatch(task_id=task_id, workspace_id=ws, attempt=0, target=target, prompt=prompt,
                                       base_commit=base, branch=BRANCH, worktree=str(repo)))


# ---------------------------------------------------------------------------

def test_authenticated_dispatch_done_with_exact_commit_evidence(stack):
    server = stack["build"]()
    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 60) == 1
    repo, base = make_repo(stack["tmp"], "repo1")
    target = stack["session"]("agent-e2e-one", repo)
    key = "pf:11:1:0"
    report = stack["tmp"] / "report-11.json"
    turn = turn_for(server)
    bridge = make_bridge(stack, turn, repo, lambda: db.lease_fence(AUTH, "owner-1"),
                         lambda: db.lease_fence(AUTH, "owner-1") is not None, report)
    assert asyncio.run(bridge.receiver_capabilities()) == {"pf-fence-v1", "session-pin-v1"}
    first = dispatch(bridge, repo, base, (11, 1), target, shell_prompt(repo, key, report))
    assert first["outcome"] == "DISPATCHED", first
    done = wait_done(bridge, key)
    assert done["outcome"] == "DONE" and done["evidence"] == "CURRENT", done
    commit = git(repo, "rev-parse", BRANCH)
    assert done["completed_commit"] == commit and done["base_commit"] == base
    assert trailer_commits(repo, key) == 1
    # Same key again: no second execution.
    again = dispatch(bridge, repo, base, (11, 1), target, shell_prompt(repo, key, report))
    assert again["outcome"] == "DONE" and trailer_commits(repo, key) == 1
    assert turn.state["supervise_calls"] == 1
    # A later commit makes the evidence STALE (live, never stored).
    git(repo, "commit", "-q", "--allow-empty", "-m", "later")
    assert bridge.evidence(key)["evidence"] == "STALE"


@pytest.mark.parametrize("client_id,code", [(None, "FENCE_PRINCIPAL_REQUIRED"),
                                            ("some-other-client", "FENCE_PRINCIPAL_NOT_AUTHORIZED")])
def test_unauthenticated_or_unbound_service_never_reaches_the_pane(stack, client_id, code):
    server = stack["build"]()
    db = pf_db(stack)
    db.acquire_lease_generation(AUTH, "owner-1", 60)
    repo, base = make_repo(stack["tmp"], "repo2")
    target = stack["session"]("agent-e2e-unauth", repo)
    key = "pf:12:1:0"
    bridge = make_bridge(stack, turn_for(server, client_id), repo, lambda: db.lease_fence(AUTH, "owner-1"),
                         lambda: True, stack["tmp"] / "r12.json")
    reply = dispatch(bridge, repo, base, (12, 1), target, shell_prompt(repo, key, stack["tmp"] / "r12.json"))
    assert (reply["outcome"], reply["code"]) == ("BLOCKED", code)
    assert bridge.ledger.get(key)["state"] == "PREPARED"
    time.sleep(1.5)
    assert trailer_commits(repo, key) == 0


def test_lost_ack_timeout_and_restart_never_duplicate(stack):
    server = stack["build"]()
    db = pf_db(stack)
    db.acquire_lease_generation(AUTH, "owner-1", 60)
    fence = lambda: db.lease_fence(AUTH, "owner-1")  # noqa: E731
    # (a) Response lost after the receiver acted.
    repo, base = make_repo(stack["tmp"], "repo3")
    target = stack["session"]("agent-e2e-lostack", repo)
    key, report = "pf:13:1:0", stack["tmp"] / "r13.json"
    lossy = turn_for(server, drop_supervise_reply=True)
    bridge = make_bridge(stack, lossy, repo, fence, lambda: True, report)
    assert dispatch(bridge, repo, base, (13, 1), target, shell_prompt(repo, key, report))["outcome"] == "UNCERTAIN"
    # PF restart: new ledger handle, new bridge, the TMCP server is rebuilt (restart) too.
    server2 = stack["build"]()
    restarted = make_bridge(stack, turn_for(server2), repo, fence, lambda: True, report)
    rec = asyncio.run(restarted.reconcile(key, prompt=shell_prompt(repo, key, report)))
    assert rec["outcome"] == "DISPATCHED", rec
    assert wait_done(restarted, key)["outcome"] == "DONE"
    assert trailer_commits(repo, key) == 1
    # (b) Transport timeout before the receiver: unknown key -> one same-key send.
    repo4, base4 = make_repo(stack["tmp"], "repo4")
    target4 = stack["session"]("agent-e2e-timeout", repo4)
    key4, report4 = "pf:14:1:0", stack["tmp"] / "r14.json"
    slow = turn_for(server2, timeout_before_receiver=True)
    b4 = make_bridge(stack, slow, repo4, fence, lambda: True, report4, ledger_name="ledger4.db")
    assert dispatch(b4, repo4, base4, (14, 1), target4, shell_prompt(repo4, key4, report4))["outcome"] == "UNCERTAIN"
    rec4 = asyncio.run(b4.reconcile(key4, prompt=shell_prompt(repo4, key4, report4)))
    assert rec4["outcome"] == "DISPATCHED", rec4
    assert wait_done(b4, key4)["outcome"] == "DONE"
    assert trailer_commits(repo4, key4) == 1 and slow.state["supervise_calls"] == 1


def test_supervisor_takeover_supersedes_then_adopts_without_resend(stack):
    server = stack["build"]()
    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 2) == 1
    repo, base = make_repo(stack["tmp"], "repo5")
    target = stack["session"]("agent-e2e-takeover", repo)
    key, report = "pf:15:1:0", stack["tmp"] / "r15.json"
    prompt = shell_prompt(repo, key, report, sleep=6)
    old = make_bridge(stack, turn_for(server), repo, lambda: db.lease_fence(AUTH, "owner-1"),
                      lambda: db.lease_fence(AUTH, "owner-1") is not None, report)
    assert dispatch(old, repo, base, (15, 1), target, prompt)["outcome"] == "DISPATCHED"
    # owner-1's lease expires; owner-2 takes over (D1: generation 2).
    time.sleep(2.2)
    assert db.lease_fence(AUTH, "owner-1") is None
    assert db.acquire_lease_generation(AUTH, "owner-2", 120) == 2
    # owner-2 dispatches other work: the receiver's high-water mark becomes 2.
    repo6, base6 = make_repo(stack["tmp"], "repo6")
    target6 = stack["session"]("agent-e2e-other", repo6)
    new = make_bridge(stack, turn_for(server), repo, lambda: db.lease_fence(AUTH, "owner-2"),
                      lambda: db.lease_fence(AUTH, "owner-2") is not None, report)
    other = make_bridge(stack, turn_for(server), repo6, lambda: db.lease_fence(AUTH, "owner-2"),
                        lambda: True, stack["tmp"] / "r16.json", ledger_name="ledger6.db")
    assert dispatch(other, repo6, base6, (16, 1), target6,
                    shell_prompt(repo6, "pf:16:1:0", stack["tmp"] / "r16.json"))["outcome"] == "DISPATCHED"
    # The deposed holder: no D1 fence -> no call at all.
    deposed = dispatch(old, repo, base, (17, 1), target, "echo never")
    assert deposed["code"] == "FENCE_AUTHORITY_UNAVAILABLE"
    # The in-flight task of owner-1 is superseded: typed BLOCKED, never DONE.
    seen = asyncio.run(new.observe(key))
    assert seen["code"] == "FENCE_SUPERSEDED", seen
    # TMCP restart keeps the high-water mark; then owner-2 adopts (same key + same request).
    server2 = stack["build"]()
    new = make_bridge(stack, turn_for(server2), repo, lambda: db.lease_fence(AUTH, "owner-2"),
                      lambda: db.lease_fence(AUTH, "owner-2") is not None, report)
    adopted = dispatch(new, repo, base, (15, 1), target, prompt)
    assert adopted.get("adopted") is True, adopted
    done = wait_done(new, key)
    assert done["outcome"] == "DONE", done
    assert trailer_commits(repo, key) == 1, "the takeover duplicated the dispatch"
    assert new.ledger.get(key)["fence_generation"] == 2
    # A replay with owner-1's old generation is refused by the receiver itself.
    stale = make_bridge(stack, turn_for(server2), repo6, lambda: {"authority": AUTH, "generation": 1,
                                                                   "holder": "owner-1"},
                        lambda: True, stack["tmp"] / "r18.json", ledger_name="ledger18.db")
    reply = dispatch(stale, repo6, base6, (18, 1), target6, "echo stale")
    assert (reply["outcome"], reply["code"]) == ("BLOCKED", "FENCE_STALE")


def test_launch_flag_on_dispatches_via_real_bridge_inside_a_leased_tick(stack, monkeypatch):
    """`AutonomousExecutionService._launch` (real code) -> real bridge -> real TMCP.

    The fence comes from `supervisor_fence()` (D1 on the real PF DB), and the
    lease check is the strict `tmcp_lease_is_current()`. Only the
    repository/workspace lookups and the PTY starter are stubbed.
    """
    from app.services.autonomous_execution_service import (AutonomousExecutionService,
                                                           _SUPERVISOR_LEASE_OWNER)
    server = stack["build"]()
    db = pf_db(stack)
    repo, base = make_repo(stack["tmp"], "repo7")
    target = stack["session"]("agent-e2e-launch", repo)
    key, report = "pf:21:4:0", stack["tmp"] / "r21.json"
    ws = {"id": 4, "base_commit": base, "branch": BRANCH, "worktree_path": str(repo), "status": "CREATED"}

    class DbView:
        """Real PF Database; only the two lookups _launch makes for its workspace are answered here."""
        events = []

        def __getattr__(self, name):
            return getattr(db, name)

        def one(self, sql, params=()):
            return {"id": 1, "default_branch": "main", "repo_path": str(repo)} if "FROM repositories" in sql \
                else db.one(sql, params)

        def all(self, sql, params=()):
            return [dict(ws)] if "FROM agent_workspaces" in sql else db.all(sql, params)

        def event(self, kind, ident, name, detail=""):
            self.events.append((name, detail))

    svc = object.__new__(AutonomousExecutionService)
    svc.db = DbView()
    svc.dispatch_gate = None
    svc.worktree_manager = None
    svc.changes = type("C", (), {"get": staticmethod(lambda _id: {"id": 1})})()
    svc._task = lambda task_id: {"id": task_id, "status": "ACTIVE", "change_id": 1, "task_type": None}
    pty = []
    svc._start_builder_session = lambda w, **k: pty.append(w["id"]) or "local-pty"
    turn = turn_for(server)
    svc.tmcp_bridge = make_bridge(stack, turn, repo, svc.supervisor_fence, svc.tmcp_lease_is_current, report,
                                  ledger_name="ledger21.db")
    svc.tmcp_target_for = lambda w, t, provider: target
    svc.tmcp_prompt_for = lambda w, t: shell_prompt(repo, key, report)

    # Flag OFF (default): legacy local PTY path, TMCP untouched.
    monkeypatch.delenv("PROJECTFLOW_TMCP_BRIDGE", raising=False)
    assert svc._launch(21, 1, "claude")["session_id"] == "local-pty" and turn.state["supervise_calls"] == 0
    pty.clear()

    monkeypatch.setenv("PROJECTFLOW_TMCP_BRIDGE", "1")
    # Flag ON outside a leased tick: no fence authority -> typed BLOCKED, nothing sent.
    out = svc._launch(21, 1, "claude")
    assert (out["outcome"], out["code"]) == ("BLOCKED", "TMCP_BLOCKED:FENCE_AUTHORITY_UNAVAILABLE"), out
    assert turn.state["supervise_calls"] == 0
    # Inside a leased supervisor tick.
    assert db.acquire_lease_generation(AUTH, "owner-L", 60) == 1
    token = _SUPERVISOR_LEASE_OWNER.set("owner-L")
    try:
        launched = svc._launch(21, 1, "claude")
        assert launched["outcome"] == "LAUNCHED" and launched["via"] == "tmcp", launched
        assert launched["request_key"] == key
        done = wait_done(svc.tmcp_bridge, key)
        assert done["outcome"] == "DONE" and done["completed_commit"] == git(repo, "rev-parse", BRANCH), done
        # A second launch of the same task/workspace reuses the key: no second execution.
        again = svc._launch(21, 1, "claude")
        # The bridge answers the finished key from its ledger; _launch reports it typed, never relaunches.
        assert (again["outcome"], again["code"], again["request_key"]) == ("BLOCKED", "TMCP_DONE", key), again
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)
    assert trailer_commits(repo, key) == 1 and turn.state["supervise_calls"] == 1
    assert pty == []
    assert ("AUTO_BUILDER_DISPATCHED_TMCP" in [e[0] for e in DbView.events])
