"""Disposable REAL-HTTP OAuth E2E for the fenced dispatch path (PF bridge -> TMCP #172).

Unlike test_e2e_pf_bridge_combined (which sets `auth_context_var` directly),
here every call crosses a real socket:
- uvicorn on 127.0.0.1:<random port>, the SDK's streamable-HTTP app with its
  real bearer-auth middleware;
- a real OAuth authorization server: the SDK routes + TMCP's
  ObserverOAuthProvider over a tmp ObserverOAuthStore, Dynamic Client
  Registration, PKCE S256, login page backed by a tmp WebAuthStore user with
  a random password, single-use code, /token;
- the principal comes from the SDK-validated token (`get_access_token()`),
  i.e. DispatchPrincipal.from_authenticated_mcp in the real terminal_turn;
- the real PF TmcpDispatchBridge drives it, the receiver is the real
  DirectTaskSupervisor on a private tmux socket (tests/conftest.py).

TEST-ONLY WIRING (stated, not hidden): production `/mcp` (server_http.py,
port 8766) has NO OAuth today: it is loopback-only behind a tunnel, and the
only OAuth provider in TMCP belongs to the read-only observer app. To get a
real token-derived principal on the write surface, this test constructs
build_mcp()'s MCPServer with `auth`/`auth_server_provider` injected (a
monkeypatch of the constructor name), and mounts the observer login page.
No production credential, port, state dir or config is used.

Run from a TMCP checkout that has #172 (copy this file and
test_e2e_pf_bridge_combined.py into its tests/):
    PYTHONPATH=<tmcp>:<pf #142 tree> python -m pytest -q tests/test_e2e_http_oauth_fence.py
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import socket
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from tests.test_e2e_pf_bridge_combined import (AUTH, dispatch, make_bridge, make_repo, pf_db, shell_prompt,
                                               stack, trailer_commits, wait_done)  # noqa: F401

REDIRECT = "http://127.0.0.1:9/callback"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def oauth(stack, monkeypatch, tmp_path):  # noqa: F811
    import uvicorn

    import terminal_mcp.mcp_app as mcp_app
    from terminal_mcp.observer_app import observer_transport_security
    from terminal_mcp.observer_auth import (ObserverOAuthProvider, ObserverOAuthStore, observer_auth_settings,
                                            register_observer_login)
    from terminal_mcp.webauth import WebAuthStore

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    store = ObserverOAuthStore(tmp_path / "oauth.db")  # survives restarts, like the real store
    webauth = WebAuthStore(tmp_path / "webauth.db")
    password = secrets.token_urlsafe(18)  # disposable, never printed
    webauth.create_or_replace_user("e2e-operator", password)
    real_ctor = mcp_app.MCPServer
    servers = []

    def serve(authorities: str):
        for old in servers:
            old["uv"].should_exit = True
            old["thread"].join(10)
        servers.clear()
        monkeypatch.setenv("TERMINAL_MCP_PF_FENCE_AUTHORITIES", authorities)
        provider = ObserverOAuthProvider(store, public_base_url=base)
        monkeypatch.setattr(mcp_app, "MCPServer", lambda *a, **kw: real_ctor(
            *a, **kw, auth=observer_auth_settings(base), auth_server_provider=provider))
        server = stack["build"]()
        monkeypatch.setattr(mcp_app, "MCPServer", real_ctor)
        register_observer_login(server, provider=provider, webauth=webauth)
        app = server.streamable_http_app(json_response=True, stateless_http=True,
                                         transport_security=observer_transport_security(base, port))
        uv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           log_config=None, lifespan="on"))
        thread = threading.Thread(target=uv.run, daemon=True)
        thread.start()
        deadline = time.time() + 15
        while not uv.started and time.time() < deadline:
            time.sleep(0.05)
        assert uv.started, "disposable server did not start"
        servers.append({"uv": uv, "thread": thread})
        return server

    def token_for(client_name: str) -> tuple[str, str]:
        """Full OAuth: DCR -> /authorize -> login page -> code -> /token (PKCE)."""
        with httpx.Client(base_url=base, timeout=10) as http:
            reg = http.post("/register", json={
                "client_name": client_name, "redirect_uris": [REDIRECT],
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "none"})
            assert reg.status_code in (200, 201), reg.text
            client_id = reg.json()["client_id"]
            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            auth = http.get("/authorize", params={
                "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
                "code_challenge": challenge, "code_challenge_method": "S256", "state": "s",
                "scope": "observe"}, follow_redirects=False)
            assert auth.status_code in (302, 303, 307), auth.text
            req = parse_qs(urlparse(auth.headers["location"]).query)["req"][0]
            login = http.post("/observer/login", data={"req": req, "username": "e2e-operator",
                                                       "password": password}, follow_redirects=False)
            assert login.status_code == 303, login.text
            code = parse_qs(urlparse(login.headers["location"]).query)["code"][0]
            tok = http.post("/token", data={"grant_type": "authorization_code", "code": code,
                                            "client_id": client_id, "redirect_uri": REDIRECT,
                                            "code_verifier": verifier})
            assert tok.status_code == 200, tok.text
            return client_id, tok.json()["access_token"]

    yield SimpleNamespace(serve=serve, token_for=token_for, base=base, store=store)
    for old in servers:
        old["uv"].should_exit = True
        old["thread"].join(10)


def http_call(base, token, args, *, raw=False):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
               "MCP-Protocol-Version": "2025-06-18"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": secrets.randbelow(10**9), "method": "tools/call",
            "params": {"name": "terminal_turn", "arguments": dict(args)}}
    response = httpx.post(f"{base}/mcp", headers=headers, json=body, timeout=60)
    if raw:
        return response
    assert response.status_code == 200, (response.status_code, response.text[:300])
    result = response.json()["result"]
    return SimpleNamespace(is_error=result.get("isError", False),
                           structured_content=result.get("structuredContent"),
                           content=[SimpleNamespace(text=c.get("text")) for c in result.get("content", [])])


def http_turn(base, token, *, drop_supervise_reply=False):
    from app.services.agent_harness_terminal import decode_tool_response
    state = {"drop": drop_supervise_reply, "supervise_calls": 0}

    async def turn(args):
        if args.get("action") == "supervise":
            state["supervise_calls"] += 1
        result = await asyncio.to_thread(http_call, base, token, args)
        decoded = decode_tool_response(result)
        if args.get("action") == "supervise" and state["drop"]:
            state["drop"] = False  # the receiver acted; the reply never reaches PF
            raise TimeoutError("response lost after the receiver acted")
        return decoded

    turn.state = state
    return turn


def test_bound_unbound_and_no_token_over_real_http_oauth(stack, oauth):  # noqa: F811
    oauth.serve("projectflow-supervisor=placeholder-not-yet-registered")
    bound_id, bound_tok = oauth.token_for("pf-supervisor-e2e")
    other_id, other_tok = oauth.token_for("some-other-client")
    assert bound_id != other_id
    server = oauth.serve(f"{AUTH}={bound_id}")  # restart: tokens persist, binding now known

    # no token / garbage token: the SDK middleware refuses before any tool runs
    for token in (None, "not-a-real-token"):
        r = http_call(oauth.base, token, {"action": "supervise_capabilities"}, raw=True)
        assert r.status_code == 401, (token, r.status_code)

    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 120) == 1
    repo, base = make_repo(stack["tmp"], "repo-http")
    target = stack["session"]("agent-http-one", repo)
    report = stack["tmp"] / "report-21.json"
    fence = lambda: db.lease_fence(AUTH, "owner-1")  # noqa: E731
    live = lambda: db.lease_fence(AUTH, "owner-1") is not None  # noqa: E731

    # unbound: a valid token for another client is refused before persist
    unbound = make_bridge(stack, http_turn(oauth.base, other_tok), repo, fence, live, report,
                          ledger_name="ledger-unbound.db")
    refused = dispatch(unbound, repo, base, (21, 1), target, shell_prompt(repo, "pf:21:1:0", report))
    assert refused["outcome"] == "BLOCKED" and "FENCE_PRINCIPAL" in str(refused.get("code")), refused
    assert server.direct_task_supervisor.store.by_idempotency_key("pf:21:1:0") is None
    assert trailer_commits(repo, "pf:21:1:0") == 0

    # bound: dispatched and DONE with exact-commit evidence
    bridge = make_bridge(stack, http_turn(oauth.base, bound_tok), repo, fence, live, report)
    first = dispatch(bridge, repo, base, (21, 1), target, shell_prompt(repo, "pf:21:1:0", report))
    assert first["outcome"] == "DISPATCHED", first
    done = wait_done(bridge, "pf:21:1:0")
    assert done["outcome"] == "DONE" and done["evidence"] == "CURRENT", done
    assert trailer_commits(repo, "pf:21:1:0") == 1


def test_lost_ack_restart_and_takeover_never_resend_over_real_http(stack, oauth):  # noqa: F811
    oauth.serve("projectflow-supervisor=placeholder")
    bound_id, tok = oauth.token_for("pf-supervisor-e2e")
    oauth.serve(f"{AUTH}={bound_id}")
    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 2) == 1
    repo, base = make_repo(stack["tmp"], "repo-http2")
    target = stack["session"]("agent-http-two", repo)
    key, report = "pf:22:1:0", stack["tmp"] / "report-22.json"

    # lost ACK: the receiver persisted and sent; PF never saw the reply
    lossy = http_turn(oauth.base, tok, drop_supervise_reply=True)
    b1 = make_bridge(stack, lossy, repo, lambda: db.lease_fence(AUTH, "owner-1"),
                     lambda: db.lease_fence(AUTH, "owner-1") is not None, report)
    prompt = shell_prompt(repo, key, report, sleep=12)  # still running at the takeover
    lost = dispatch(b1, repo, base, (22, 1), target, prompt)
    assert lost["outcome"] == "UNCERTAIN", lost

    # TMCP restart (same state + OAuth store; the token still works), and the
    # PF lease expires -> owner-2 takes over at generation 2
    server = oauth.serve(f"{AUTH}={bound_id}")
    time.sleep(2.1)
    assert db.acquire_lease_generation(AUTH, "owner-2", 120) == 2
    turn2 = http_turn(oauth.base, tok)
    b2 = make_bridge(stack, turn2, repo, lambda: db.lease_fence(AUTH, "owner-2"),
                     lambda: db.lease_fence(AUTH, "owner-2") is not None, report)
    again = dispatch(b2, repo, base, (22, 1), target, prompt)
    assert again["outcome"] == "DISPATCHED" and again.get("adopted") is True, again
    assert b2.ledger.get(key)["fence_generation"] == 2
    done = wait_done(b2, key, seconds=60)
    assert done["outcome"] == "DONE", done
    assert trailer_commits(repo, key) == 1, "a lost ACK + restart + takeover must never resend"
    assert server.direct_task_supervisor.store.fence_generation(AUTH) == 2

    # the deposed generation replays over HTTP with a valid token: stale
    stale = asyncio.run(turn2({"action": "supervise", "target": target, "text": "echo stale",
                               "idempotency_key": "pf:99:1:0",
                               "args": {"fence": {"authority": AUTH, "generation": 1, "holder": "owner-1"}}}))
    assert stale.get("error") == "FENCE_STALE", stale


def test_task_done_before_takeover_is_verified_not_superseded_over_real_http(stack, oauth):  # noqa: F811
    """Regression found by this E2E (fixed in PF #141 6da1aab): the task
    settles DONE under generation 1, then owner-2 reconciles the lost ACK."""
    oauth.serve("projectflow-supervisor=placeholder")
    bound_id, tok = oauth.token_for("pf-supervisor-e2e")
    oauth.serve(f"{AUTH}={bound_id}")
    db = pf_db(stack)
    assert db.acquire_lease_generation(AUTH, "owner-1", 2) == 1
    repo, base = make_repo(stack["tmp"], "repo-http3")
    target = stack["session"]("agent-http-three", repo)
    key, report = "pf:23:1:0", stack["tmp"] / "report-23.json"
    prompt = shell_prompt(repo, key, report)
    b1 = make_bridge(stack, http_turn(oauth.base, tok, drop_supervise_reply=True), repo,
                     lambda: db.lease_fence(AUTH, "owner-1"), lambda: db.lease_fence(AUTH, "owner-1") is not None,
                     report)
    assert dispatch(b1, repo, base, (23, 1), target, prompt)["outcome"] == "UNCERTAIN"
    time.sleep(3)  # done under generation 1, and the lease expired
    assert db.acquire_lease_generation(AUTH, "owner-2", 120) == 2
    b2 = make_bridge(stack, http_turn(oauth.base, tok), repo, lambda: db.lease_fence(AUTH, "owner-2"),
                     lambda: db.lease_fence(AUTH, "owner-2") is not None, report)
    out = dispatch(b2, repo, base, (23, 1), target, prompt)
    assert out["outcome"] == "DISPATCHED" and out["code"] == "DONE", out
    assert wait_done(b2, key)["outcome"] == "DONE"
    assert trailer_commits(repo, key) == 1
