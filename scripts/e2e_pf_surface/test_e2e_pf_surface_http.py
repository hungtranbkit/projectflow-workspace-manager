"""Cross-repo E2E over real HTTP: PF bridge -> MCP SDK streamable-HTTP client
with a bearer token -> TMCP /pf/mcp (uvicorn on 127.0.0.1:<random>, the real
PfServiceTokenVerifier, no auth injection) -> the same DirectTaskSupervisor
build_mcp() wires -> TerminalService on a suite-private tmux -> git.

Disposable: TMCP tests/conftest.py private tmux socket + XDG_STATE_HOME, tmp
repos, tmp PF DB/ledger, a staging credential store with random tokens minted
by the admin CLI into 0600 files. Nothing production is touched.

Run from a TMCP checkout carrying #174 (copy this file into its tests/):
    PYTHONPATH=<tmcp>:<pf> python -m pytest -q tests/test_e2e_pf_surface_http.py
"""
from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

AUTH = "projectflow-supervisor"
PRINCIPAL = "projectflow-supervisor-staging"
STATUS_ONLY = "projectflow-status-staging"
UNBOUND = "projectflow-unbound-staging"
BRANCH = "agent/claude/e2e-task"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def stack(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "tmcp-state"))
    monkeypatch.setenv("TERMINAL_MCP_PF_FENCE", "1")
    monkeypatch.setenv("TERMINAL_MCP_PF_FENCE_AUTHORITIES", f"{AUTH}={PRINCIPAL}")
    monkeypatch.setenv("TERMINAL_MCP_SUPERVISE_ACCEPT_WAIT", "2")
    import uvicorn

    from terminal_mcp import pf_service_surface as surface
    from terminal_mcp import pf_service_token
    from terminal_mcp.controller import build_default_controller
    from terminal_mcp.core import TerminalService
    from terminal_mcp.direct_task import DirectTaskLoop
    from terminal_mcp.grants import SessionGrantStore
    from terminal_mcp.mcp_app import build_mcp
    from tests.conftest import tmux
    from tests.test_node_agent import _config

    store = surface.ServiceCredentialStore(tmp_path / "svc-staging.db")
    principals = {PRINCIPAL: frozenset({"pf.supervise", "pf.status"}),
                  STATUS_ONLY: frozenset({"pf.status"}),
                  UNBOUND: frozenset({"pf.supervise", "pf.status"})}
    port = _free_port()
    state = {"loops": [], "servers": [], "port": port}

    def mint(principal):
        out = tmp_path / f"{principal}-{time.time_ns()}.secret"
        cmd = "rotate" if [c for c in store.list_for(principal) if c.status == "ACTIVE"] else "mint"
        assert pf_service_token.main([cmd, principal, "--out", str(out), "--db", str(store.path)]) == 0
        return out.read_text()

    def stop():
        for loop in state["loops"]:
            loop.stop()
        for uv, thread in state["servers"]:
            uv.should_exit = True
            thread.join(10)
        state["loops"].clear()
        state["servers"].clear()

    def build():
        """A (re)started TMCP over the same state: service, MCP app, loop and
        the /pf/mcp listener (same port)."""
        stop()
        terminal = TerminalService(_config(tmp_path), grants=SessionGrantStore(tmp_path / "grants.db"))
        controller = build_default_controller(terminal)
        server = build_mcp(terminal, controller=controller)
        supervisor = server.direct_task_supervisor

        class Ticker:
            def tick(self):
                controller.refresh_local_heartbeat(tmux_session_count=1, agent_counts={},
                                                   agent_types=("shell",), agent_version=None)
                return supervisor.tick()

        Ticker().tick()
        loop = DirectTaskLoop(Ticker(), interval=0.5)
        loop.start()
        state["loops"].append(loop)
        app = surface.build_pf_app(server.compact_tools, store=store, principals=principals,
                                   allowed_cidrs=surface.LOOPBACK_CIDRS, port=port)
        uv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           log_config=None, lifespan="on"))
        thread = threading.Thread(target=uv.run, daemon=True)
        thread.start()
        deadline = time.time() + 15
        while not uv.started and time.time() < deadline:
            time.sleep(0.05)
        assert uv.started
        state["servers"].append((uv, thread))
        return server

    created = []

    def session(name, cwd):
        tmux("new-session", "-d", "-s", name, "-x", "220", "-y", "50", "-c", str(cwd), "-e", "PS1=$ ",
             "bash", "--norc", "--noprofile")
        created.append(name)
        time.sleep(0.4)
        return name

    yield {"build": build, "session": session, "tmp": tmp_path, "mint": mint, "store": store,
           "url": f"http://127.0.0.1:{port}{surface.PATH}"}
    stop()
    for name in created:
        tmux("kill-session", "-t", name, check=False)


def http_turn(url, token, *, drop_supervise_reply=False):
    """The PF side exactly as production would run it: an SDK ClientSession
    over streamable HTTP with `Authorization: Bearer`, wrapped by PF's
    pf_surface_turn. Nothing sets an auth context in-process."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    from app.services.tmcp_dispatch_bridge import pf_surface_turn
    state = {"drop": drop_supervise_reply, "supervise_calls": 0}

    async def turn(args):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with create_mcp_http_client(headers=headers) as http, \
                streamable_http_client(url, http_client=http) as streams:
            async with ClientSession(streams[0], streams[1]) as client:
                await client.initialize()
                if args.get("action") == "supervise":
                    state["supervise_calls"] += 1
                reply = await pf_surface_turn(client)(args)
        if args.get("action") == "supervise" and state["drop"]:
            state["drop"] = False
            raise TimeoutError("response lost after the receiver acted")
        return reply

    turn.state = state
    return turn


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(root: Path, name: str):
    repo = root / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", BRANCH)
    git(repo, "config", "user.email", "e2e@example.invalid")
    git(repo, "config", "user.name", "e2e")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    return repo, git(repo, "rev-parse", "HEAD")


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
    deadline, last = time.time() + seconds, None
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

def test_http_authenticated_dispatch_done_once_with_commit_evidence(stack):
    stack["build"]()
    token = stack["mint"](PRINCIPAL)
    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 60) == 1
    repo, base = make_repo(stack["tmp"], "repo1")
    target = stack["session"]("agent-pfs-one", repo)
    key, report = "pf:21:1:0", stack["tmp"] / "r21.json"
    turn = http_turn(stack["url"], token)
    bridge = make_bridge(stack, turn, repo, lambda: db.lease_fence(AUTH, "owner-1"),
                         lambda: db.lease_fence(AUTH, "owner-1") is not None, report)
    assert "pf-fence-v1" in asyncio.run(bridge.receiver_capabilities())
    assert dispatch(bridge, repo, base, (21, 1), target, shell_prompt(repo, key, report))["outcome"] == "DISPATCHED"
    done = wait_done(bridge, key)
    assert done["outcome"] == "DONE" and done["evidence"] == "CURRENT", done
    assert done["completed_commit"] == git(repo, "rev-parse", BRANCH) and done["base_commit"] == base
    again = dispatch(bridge, repo, base, (21, 1), target, shell_prompt(repo, key, report))
    assert again["outcome"] == "DONE" and trailer_commits(repo, key) == 1
    assert turn.state["supervise_calls"] == 1


@pytest.mark.parametrize("who", ["missing", "wrong", "revoked", "status_only", "unbound"])
def test_http_unauthorized_callers_never_reach_the_pane(stack, who):
    stack["build"]()
    good = stack["mint"](PRINCIPAL)
    token = {"missing": None, "wrong": "f" * 64, "revoked": good,
             "status_only": stack["mint"](STATUS_ONLY), "unbound": stack["mint"](UNBOUND)}[who]
    if who == "revoked":
        stack["store"].revoke(PRINCIPAL, reason="e2e")
    db = pf_db(stack)
    db.acquire_lease_generation(AUTH, "owner-1", 60)
    repo, base = make_repo(stack["tmp"], f"repo-{who}")
    target = stack["session"](f"agent-pfs-{who.replace('_', '-')}", repo)
    key, report = "pf:22:1:0", stack["tmp"] / f"r22-{who}.json"
    bridge = make_bridge(stack, http_turn(stack["url"], token), repo, lambda: db.lease_fence(AUTH, "owner-1"),
                         lambda: True, report)
    try:
        reply = dispatch(bridge, repo, base, (22, 1), target, shell_prompt(repo, key, report))
    except Exception as exc:  # noqa: BLE001 -- a 401 may surface as a transport error
        reply = {"outcome": "TRANSPORT_REFUSED", "code": type(exc).__name__}
    assert reply["outcome"] != "DISPATCHED", reply
    if who == "status_only":
        # The surface answers PF_SCOPE_DENIED; this bridge reads a supervise
        # reply with no fence acknowledgement as UNCERTAIN (fail closed: no send,
        # and a reconcile is refused the same way).
        assert reply.get("code") in ("PF_SCOPE_DENIED", "FENCE_NOT_ACKNOWLEDGED"), reply
    if who == "unbound":
        assert reply.get("code") == "FENCE_PRINCIPAL_NOT_AUTHORIZED", reply
    time.sleep(1.5)
    assert trailer_commits(repo, key) == 0


def test_http_lost_ack_then_tmcp_restart_never_duplicates(stack):
    stack["build"]()
    token = stack["mint"](PRINCIPAL)
    db = pf_db(stack)
    db.acquire_lease_generation(AUTH, "owner-1", 60)
    fence = lambda: db.lease_fence(AUTH, "owner-1")  # noqa: E731
    repo, base = make_repo(stack["tmp"], "repo3")
    target = stack["session"]("agent-pfs-lostack", repo)
    key, report = "pf:23:1:0", stack["tmp"] / "r23.json"
    lossy = http_turn(stack["url"], token, drop_supervise_reply=True)
    bridge = make_bridge(stack, lossy, repo, fence, lambda: True, report)
    assert dispatch(bridge, repo, base, (23, 1), target, shell_prompt(repo, key, report))["outcome"] == "UNCERTAIN"
    stack["build"]()  # TMCP + /pf/mcp restart over the same state and credential store
    restarted = make_bridge(stack, http_turn(stack["url"], token), repo, fence, lambda: True, report)
    rec = asyncio.run(restarted.reconcile(key, prompt=shell_prompt(repo, key, report)))
    assert rec["outcome"] == "DISPATCHED", rec
    assert wait_done(restarted, key)["outcome"] == "DONE"
    assert trailer_commits(repo, key) == 1


def test_http_takeover_supersedes_and_the_deposed_generation_is_stale(stack):
    stack["build"]()
    token = stack["mint"](PRINCIPAL)
    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 2) == 1
    repo, base = make_repo(stack["tmp"], "repo5")
    target = stack["session"]("agent-pfs-takeover", repo)
    key, report = "pf:25:1:0", stack["tmp"] / "r25.json"
    prompt = shell_prompt(repo, key, report, sleep=6)
    old = make_bridge(stack, http_turn(stack["url"], token), repo, lambda: db.lease_fence(AUTH, "owner-1"),
                      lambda: db.lease_fence(AUTH, "owner-1") is not None, report)
    assert dispatch(old, repo, base, (25, 1), target, prompt)["outcome"] == "DISPATCHED"
    time.sleep(2.2)
    assert db.lease_fence(AUTH, "owner-1") is None
    assert db.acquire_lease_generation(AUTH, "owner-2", 120) == 2
    repo6, base6 = make_repo(stack["tmp"], "repo6")
    target6 = stack["session"]("agent-pfs-other", repo6)
    other = make_bridge(stack, http_turn(stack["url"], token), repo6, lambda: db.lease_fence(AUTH, "owner-2"),
                        lambda: True, stack["tmp"] / "r26.json", ledger_name="ledger6.db")
    assert dispatch(other, repo6, base6, (26, 1), target6,
                    shell_prompt(repo6, "pf:26:1:0", stack["tmp"] / "r26.json"))["outcome"] == "DISPATCHED"
    assert dispatch(old, repo, base, (27, 1), target, "echo never")["code"] == "FENCE_AUTHORITY_UNAVAILABLE"
    new = make_bridge(stack, http_turn(stack["url"], token), repo, lambda: db.lease_fence(AUTH, "owner-2"),
                      lambda: db.lease_fence(AUTH, "owner-2") is not None, report)
    assert asyncio.run(new.observe(key))["code"] == "FENCE_SUPERSEDED"
    stale = make_bridge(stack, http_turn(stack["url"], token), repo6,
                        lambda: {"authority": AUTH, "generation": 1, "holder": "owner-1"},
                        lambda: True, stack["tmp"] / "r28.json", ledger_name="ledger28.db")
    reply = dispatch(stale, repo6, base6, (28, 1), target6, "echo stale")
    assert (reply["outcome"], reply["code"]) == ("BLOCKED", "FENCE_STALE")
