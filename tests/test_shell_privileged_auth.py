"""Hosted-mode (AUTH_MODE=required) authorization for native Shell sessions,
and the privileged-operation gate (default off, fail closed, separate
approver, short-lived single-use approval, audit).

No test here invokes real sudo. The privileged gate's runner and
ownership check are injected; the real check_root_owned() and
parse_catalog() are tested directly against real files.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.websockets import WebSocketDisconnect

from app.services.privileged_ops import (PrivilegedConfig, PrivilegedError, PrivilegedOpsService, check_root_owned,
                                         parse_catalog)
from test_b03_authz import (_accept, _bind_csrf, _bootstrap, _create_org, _csrf, _invite, _link_repo, _second_repo,
                            auth_client, captured_logs)  # noqa: F401  (fixture re-export)

BROKER = "/usr/local/libexec/projectflow-priv-broker"
CATALOG_JSON = {"operations": {"restart-unit": {"description": "Restart an approved unit",
                                                "params": {"unit": ["nginx.service"]}}}}


@pytest.fixture(autouse=True)
def _enable(monkeypatch, tmp_path):
    monkeypatch.setenv("PROJECTFLOW_SHELL_SESSIONS", "1")
    monkeypatch.setenv("PROJECTFLOW_SHELL_HOSTED", "1")
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def org(git_repo, tmp_path, captured_logs):
    root, repo_a = git_repo
    owner = auth_client(root, tmp_path)
    _bootstrap(owner, captured_logs, "owner@example.com")
    org_a = _create_org(owner, "Org A")
    rid_a = _link_repo(owner, org_a, repo_a, "repo-a")
    users = {"owner": owner}
    for name, role in (("admin", "ADMIN"), ("admin2", "ADMIN"), ("member", "MEMBER"), ("viewer", "VIEWER"),
                       ("owner2", "OWNER")):
        users[name] = _accept(owner.app, _invite(owner, org_a, f"{name}@example.com", role, captured_logs))
    org_b = _create_org(owner, "Org B")
    rid_b = _link_repo(owner, org_b, _second_repo(root, "repo-b"), "repo-b")
    users["outsider"] = _accept(owner.app, _invite(owner, org_b, "outsider@example.com", "OWNER", captured_logs))
    db = owner.app.state.db
    def workspace(rid):
        wt = tmp_path / f"wt-{rid}"
        wt.mkdir()
        return db.execute("INSERT INTO agent_workspaces(repository_id,agent,task_name,branch,worktree_path,base_branch,base_commit) "
                          "VALUES(?,?,?,?,?,?,?)", (rid, "codex", "t", f"agent/t/{rid}", str(wt), "main", "0" * 40))
    ctx = dict(users=users, db=db, app=owner.app, wid=workspace(rid_a), wid_b=workspace(rid_b))
    yield ctx
    owner.app.state.shell_sessions.shutdown()
    deadline = time.time() + 5
    while time.time() < deadline and any(not s.closed for s in owner.app.state.shell_sessions._live.values()):
        time.sleep(0.05)


def _post(client, path, data=None):
    return client.post(path, data=data or {}, headers={"X-CSRF-Token": _bind_csrf(client), "accept": "application/json"})


def _uid(db, email):
    return db.one("SELECT id FROM users WHERE email=?", (email,))["id"]


# ---------------------------------------------------------------- shell authz
def test_shell_requires_admin_in_the_owning_org(org):
    u, wid = org["users"], org["wid"]
    for name, expected in (("viewer", 403), ("member", 403), ("outsider", 404)):
        r = _post(u[name], f"/api/workspaces/{wid}/shell")
        assert r.status_code == expected, (name, r.text)
    assert org["db"].one("SELECT COUNT(*) n FROM shell_sessions")["n"] == 0
    r = _post(u["admin"], f"/api/workspaces/{wid}/shell")
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    row = org["db"].one("SELECT started_by FROM shell_sessions WHERE id=?", (sid,))
    assert row["started_by"] == f"user:{_uid(org['db'], 'admin@example.com')}"
    # read surfaces are ADMIN-only too: a MEMBER cannot even see the page/token
    assert u["member"].get(f"/workspaces/{wid}/shell/{sid}").status_code == 403
    assert u["outsider"].get(f"/api/workspaces/{wid}/shell/{sid}").status_code == 404
    # a shell id under the wrong workspace path is not found, never cross-served
    assert u["outsider"].get(f"/api/workspaces/{org['wid_b']}/shell/{sid}").status_code == 404


def test_shell_mutation_without_csrf_is_refused(org):
    r = org["users"]["admin"].post(f"/api/workspaces/{org['wid']}/shell")
    assert r.status_code == 403
    assert org["db"].one("SELECT COUNT(*) n FROM shell_sessions")["n"] == 0


def test_shell_websocket_rejects_unauthenticated_and_lower_roles(org):
    u, wid = org["users"], org["wid"]
    sid = _post(u["admin"], f"/api/workspaces/{wid}/shell").json()["session_id"]
    page = u["admin"].get(f"/workspaces/{wid}/shell/{sid}").text
    token = page.split("'pf-token.' + \"", 1)[1].split('"', 1)[0]
    protos = ["pf-shell.v1", f"pf-token.{token}"]
    from fastapi.testclient import TestClient
    anon = TestClient(org["app"])
    for client in (anon, u["member"], u["outsider"]):
        with pytest.raises(WebSocketDisconnect) as e:
            with client.websocket_connect(f"/ws/shell/{sid}", subprotocols=protos, headers={"origin": "http://testserver"}) as ws:
                ws.receive()
        assert e.value.code == 4403
    # hosted mode: a cross-site page riding the ADMIN's cookies is refused even with the token
    with pytest.raises(WebSocketDisconnect) as e:
        with u["admin"].websocket_connect(f"/ws/shell/{sid}", subprotocols=protos, headers={"origin": "http://evil.example"}) as ws:
            ws.receive()
    assert e.value.code == 4403
    with u["admin"].websocket_connect(f"/ws/shell/{sid}", subprotocols=protos, headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "hello"


def test_shell_belongs_to_its_starter_other_admins_get_no_token_input_or_cancel(org):
    u, wid, db = org["users"], org["wid"], org["db"]
    sid = _post(u["admin"], f"/api/workspaces/{wid}/shell").json()["session_id"]
    page = u["admin"].get(f"/workspaces/{wid}/shell/{sid}").text
    token = page.split("'pf-token.' + \"", 1)[1].split('"', 1)[0]
    # Another ADMIN of the same org can see the row but not the attach token.
    other = u["admin2"].get(f"/workspaces/{wid}/shell/{sid}")
    assert other.status_code == 200 and token not in other.text and "'pf-token.' + \"" not in other.text
    # ...and cannot attach even with the starter's token.
    with pytest.raises(WebSocketDisconnect) as e:
        with u["admin2"].websocket_connect(f"/ws/shell/{sid}", subprotocols=["pf-shell.v1", f"pf-token.{token}"],
                                           headers={"origin": "http://testserver"}) as ws:
            ws.receive()
    assert e.value.code == 4403
    refused = db.all("SELECT details FROM workspace_events WHERE entity_type='shell' AND entity_id=? "
                     "AND action='SHELL_ATTACH_REFUSED'", (sid,))
    assert any("SHELL_NOT_OWNER" in r["details"] for r in refused)
    for path in ("cancel", "stop"):
        r = _post(u["admin2"], f"/api/workspaces/{wid}/shell/{sid}/{path}")
        assert r.status_code == 403 and r.json()["code"] == "SHELL_NOT_OWNER", (path, r.text)
    assert db.one("SELECT status FROM shell_sessions WHERE id=?", (sid,))["status"] == "RUNNING"
    # An organization OWNER may end a runaway shell, but still gets no token.
    assert "'pf-token.' + \"" not in u["owner2"].get(f"/workspaces/{wid}/shell/{sid}").text
    r = _post(u["owner2"], f"/api/workspaces/{wid}/shell/{sid}/stop")
    assert r.status_code == 200 and r.json()["status"] == "EXITED", r.text
    # The finished transcript is private to the starter (and org OWNERs).
    db.execute("UPDATE shell_sessions SET transcript_tail=? WHERE id=?", ("SECRET-CANARY-TRANSCRIPT", sid))
    assert "SECRET-CANARY-TRANSCRIPT" not in u["admin2"].get(f"/workspaces/{wid}/shell/{sid}").text
    assert "SECRET-CANARY-TRANSCRIPT" in u["admin"].get(f"/workspaces/{wid}/shell/{sid}").text
    assert "SECRET-CANARY-TRANSCRIPT" in u["owner2"].get(f"/workspaces/{wid}/shell/{sid}").text


def test_live_agents_overview_does_not_list_shells_in_hosted_mode(org):
    u = org["users"]
    assert _post(u["admin"], f"/api/workspaces/{org['wid']}/shell").status_code == 200
    assert "Shell Sessions" not in u["outsider"].get("/agents/live").text


# ---------------------------------------------------------------- privileged: units on real files
def test_check_root_owned_refuses_user_owned_writable_and_symlinked_files(tmp_path):
    f = tmp_path / "broker"
    f.write_text("#!/bin/sh\n")
    expected = "NOT_ROOT_OWNED" if os.geteuid() != 0 else None
    assert check_root_owned(f) == expected
    link = tmp_path / "link"
    link.symlink_to(f)
    assert check_root_owned(link) == "SYMLINK_REFUSED"
    assert check_root_owned(tmp_path / "missing") == "MISSING"
    assert check_root_owned(Path("/etc/passwd")) is None  # a genuinely root-owned regular file passes


@pytest.mark.parametrize("ops", [
    {"root-shell": {"params": {}}},
    {"run": {"params": {"cmd": ["bash"]}}},
    {"restart": {"params": {"unit": ["sudo"]}}},
    {"restart": {"params": {"unit": ["x; rm -rf /"]}}},
    {"restart": {"params": {"unit": []}}},
    {"Bad Id": {"params": {}}},
])
def test_catalog_refuses_shells_escalation_and_free_text(ops):
    with pytest.raises(PrivilegedError):
        parse_catalog(json.dumps({"operations": ops}))


def test_catalog_accepts_closed_enumerated_operation():
    assert parse_catalog(json.dumps(CATALOG_JSON))["restart-unit"]["params"] == {"unit": ["nginx.service"]}


# ---------------------------------------------------------------- privileged: gate + approval flow
class FakeSudo:
    def __init__(self, listing="    (root) NOPASSWD: " + BROKER + "\n", permit=True, out="restarted"):
        self.listing, self.permit, self.out, self.calls = listing, permit, out, []

    def __call__(self, argv, **kw):
        assert kw.get("shell") is False and "env" in kw
        self.calls.append(list(argv))
        if argv[:3] == ["sudo", "-n", "-l"] and len(argv) == 3:
            return subprocess.CompletedProcess(argv, 0, self.listing, "")
        if argv[:4] == ["sudo", "-n", "-l", "--"]:
            return subprocess.CompletedProcess(argv, 0 if self.permit else 1, "", "")
        return subprocess.CompletedProcess(argv, 0, self.out, "")


def _arm(app, tmp_path, sudo: FakeSudo):
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(CATALOG_JSON))
    svc: PrivilegedOpsService = app.state.privileged_ops
    svc.config = PrivilegedConfig(enabled=True, broker=BROKER, catalog=str(catalog), approval_ttl_seconds=600)
    svc.check_owner = lambda p: None  # stands in for a root-owned install; the real check is tested above
    svc.run = sudo
    return svc


def _request(client, wid, unit="nginx.service"):
    return _post(client, f"/api/workspaces/{wid}/privileged-requests",
                 {"operation": "restart-unit", "params": json.dumps({"unit": unit}), "reason": "deploy hotfix 159"})


def test_privileged_is_disabled_by_default_and_without_auth(org, client):
    r = org["users"]["owner"].get(f"/api/workspaces/{org['wid']}/privileged/status")
    assert r.json()["available"] is False and r.json()["code"] == "PRIVILEGED_DISABLED"
    r = _request(org["users"]["admin"], org["wid"])
    assert r.status_code == 404 and r.json()["code"] == "PRIVILEGED_DISABLED"
    # single-user AUTH_MODE=none: no separate approver can exist
    r = client.post("/api/workspaces/1/privileged-requests", data={"operation": "restart-unit"})
    assert r.status_code == 403 and r.json()["code"] == "PRIVILEGED_REQUIRES_AUTH"


def test_privileged_flow_separate_owner_approval_single_use_and_redacted_audit(org, tmp_path):
    u, wid, db = org["users"], org["wid"], org["db"]
    sudo = FakeSudo(out="ok token=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n")
    _arm(org["app"], tmp_path, sudo)
    assert _request(u["member"], wid).status_code == 403
    r = _request(u["admin"], wid)
    assert r.status_code == 200, r.text
    rid = r.json()["request_id"]
    # executing before approval, approving as ADMIN, approving own request
    assert _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute").json()["code"] == "NOT_APPROVED"
    assert _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/approve").status_code == 403
    assert _post(u["outsider"], f"/api/workspaces/{wid}/privileged-requests/{rid}/approve").status_code == 404
    r = _post(u["owner"], f"/api/workspaces/{wid}/privileged-requests/{rid}/approve")
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    # only the requester runs it
    r = _post(u["owner2"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute")
    assert r.json()["code"] == "NOT_REQUESTER"
    r = _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute")
    assert r.status_code == 200 and r.json()["status"] == "EXECUTED", r.text
    assert "ghp_abcdefghij" not in r.json()["output"]
    assert sudo.calls[-1] == ["sudo", "-n", "--", BROKER, "restart-unit", "nginx.service"]
    # single use
    assert _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute").json()["code"] == "NOT_APPROVED"
    actions = [e["action"] for e in db.all("SELECT action FROM workspace_events WHERE entity_type='privileged' AND entity_id=? ORDER BY id", (rid,))]
    assert actions == ["PRIVILEGED_REQUESTED", "PRIVILEGED_APPROVED", "PRIVILEGED_EXECUTING", "PRIVILEGED_EXECUTED"]


def test_owner_cannot_self_approve_and_values_outside_catalog_are_refused(org, tmp_path):
    u, wid = org["users"], org["wid"]
    _arm(org["app"], tmp_path, FakeSudo())
    r = _request(u["admin"], wid, unit="sshd.service")
    assert r.status_code == 400 and r.json()["code"] == "PARAM_VALUE_NOT_ALLOWED"
    rid = _request(u["owner"], wid).json()["request_id"]
    r = _post(u["owner"], f"/api/workspaces/{wid}/privileged-requests/{rid}/approve")
    assert r.status_code == 403 and r.json()["code"] == "SELF_APPROVAL_REFUSED"


def test_approval_expires(org, tmp_path):
    u, wid = org["users"], org["wid"]
    svc = _arm(org["app"], tmp_path, FakeSudo())
    rid = _request(u["admin"], wid).json()["request_id"]
    assert _post(u["owner"], f"/api/workspaces/{wid}/privileged-requests/{rid}/approve").json()["status"] == "APPROVED"
    real = svc.clock
    svc.clock = lambda: real() + timedelta(seconds=601)
    r = _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute")
    assert r.json()["code"] == "APPROVAL_EXPIRED"
    assert org["db"].one("SELECT status FROM privileged_requests WHERE id=?", (rid,))["status"] == "EXPIRED"


@pytest.mark.parametrize("sudo,code", [
    (FakeSudo(listing="    (ALL : ALL) NOPASSWD: ALL\n"), "UNRESTRICTED_SUDO_DETECTED"),
    (FakeSudo(listing="    (ALL) NOPASSWD: ALL\n"), "UNRESTRICTED_SUDO_DETECTED"),
    (FakeSudo(listing="    (root) NOPASSWD: ALL\n"), "UNRESTRICTED_SUDO_DETECTED"),
    (FakeSudo(listing="    (root) SETENV: NOPASSWD: ALL\n"), "UNRESTRICTED_SUDO_DETECTED"),
    (FakeSudo(permit=False), "BROKER_NOT_PERMITTED"),
])
def test_unsafe_or_missing_sudo_policy_fails_closed(org, tmp_path, sudo, code):
    _arm(org["app"], tmp_path, sudo)
    r = _request(org["users"]["admin"], org["wid"])
    assert r.json()["code"] == code
    assert org["db"].one("SELECT COUNT(*) n FROM privileged_requests")["n"] == 0
    assert not any(c[:3] == ["sudo", "-n", "--"] for c in sudo.calls)


def test_policy_change_after_approval_blocks_execution(org, tmp_path):
    u, wid = org["users"], org["wid"]
    svc = _arm(org["app"], tmp_path, FakeSudo())
    rid = _request(u["admin"], wid).json()["request_id"]
    _post(u["owner"], f"/api/workspaces/{wid}/privileged-requests/{rid}/approve")
    svc.run = FakeSudo(listing="    (ALL) NOPASSWD: ALL\n")
    r = _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute")
    assert r.json()["code"] == "UNRESTRICTED_SUDO_DETECTED"
    svc.config = PrivilegedConfig(enabled=False)
    assert _post(u["admin"], f"/api/workspaces/{wid}/privileged-requests/{rid}/execute").json()["code"] == "PRIVILEGED_DISABLED"


def test_real_unconfigured_broker_fails_closed(org):
    svc: PrivilegedOpsService = org["app"].state.privileged_ops
    svc.config = PrivilegedConfig(enabled=True, broker=None, catalog=None)
    r = _request(org["users"]["admin"], org["wid"])
    assert r.json()["code"] == "BROKER_NOT_CONFIGURED"


def test_hosted_mode_refuses_shells_without_the_separate_operator_opt_in(org):
    """Codex review P1 (#130): PROJECTFLOW_SHELL_SESSIONS=1 alone must not
    hand a tenant ADMIN a shell running as the service account."""
    import dataclasses
    u, wid, svc = org["users"], org["wid"], org["app"].state.shell_sessions
    sid = _post(u["admin"], f"/api/workspaces/{wid}/shell").json()["session_id"]
    page = u["admin"].get(f"/workspaces/{wid}/shell/{sid}").text
    token = page.split("'pf-token.' + \"", 1)[1].split('"', 1)[0]
    svc.policy = dataclasses.replace(svc.policy, hosted_enabled=False)
    before = org["db"].one("SELECT COUNT(*) n FROM shell_sessions")["n"]
    r = _post(u["admin"], f"/api/workspaces/{wid}/shell")
    assert r.status_code == 403 and "SHELL_HOSTED_DISABLED" in r.text
    assert org["db"].one("SELECT COUNT(*) n FROM shell_sessions")["n"] == before
    assert u["owner2"].get(f"/api/workspaces/{wid}/shell/{sid}").status_code == 403
    with pytest.raises(WebSocketDisconnect) as e:
        with u["admin"].websocket_connect(f"/ws/shell/{sid}", subprotocols=["pf-shell.v1", f"pf-token.{token}"],
                                          headers={"origin": "http://testserver"}) as ws:
            ws.receive()
    assert e.value.code == 4403


def test_hosted_opt_in_is_off_by_default_and_only_literal_1_enables():
    from app.services.shell_sessions import ShellPolicy
    assert not ShellPolicy.from_env({"PROJECTFLOW_SHELL_SESSIONS": "1"}).hosted_enabled
    for value in ("0", "true", "yes", " 2", ""):
        assert not ShellPolicy.from_env({"PROJECTFLOW_SHELL_SESSIONS": "1", "PROJECTFLOW_SHELL_HOSTED": value}).hosted_enabled
    assert ShellPolicy.from_env({"PROJECTFLOW_SHELL_SESSIONS": "1", "PROJECTFLOW_SHELL_HOSTED": "1"}).hosted_enabled


def test_privileged_ops_also_need_the_hosted_opt_in(org, tmp_path):
    """Codex review round 3 (#130): even with PROJECTFLOW_PRIVILEGED_OPS armed,
    privileged endpoints stay closed without PROJECTFLOW_SHELL_HOSTED=1."""
    import dataclasses
    _arm(org["app"], tmp_path, FakeSudo())
    svc = org["app"].state.shell_sessions
    svc.policy = dataclasses.replace(svc.policy, hosted_enabled=False)
    u, wid = org["users"], org["wid"]
    r = _request(u["admin"], wid)
    assert r.status_code == 403 and r.json()["code"] == "SHELL_HOSTED_DISABLED"
    assert org["db"].one("SELECT COUNT(*) n FROM privileged_requests")["n"] == 0
    r = u["owner"].get(f"/api/workspaces/{wid}/privileged/status")
    assert r.status_code == 403 and r.json()["code"] == "SHELL_HOSTED_DISABLED"


@pytest.mark.parametrize("listing,unsafe", [
    ("    (ALL : ALL) NOPASSWD: ALL\n", True),
    ("    (ALL) NOPASSWD: ALL\n", True),
    ("    (root) NOPASSWD: ALL\n", True),
    ("    (root : root) NOPASSWD: ALL\n", True),
    ("    (root) SETENV: NOPASSWD: ALL\n", True),
    ("    (root) NOPASSWD: /usr/bin/true, ALL\n", True),
    ("    (ALL : ALL) ALL\n", False),  # password still required
    ("    (root) NOPASSWD: " + BROKER + "\n", False),
    ("    (root) NOPASSWD: /usr/bin/ALLOWED\n", False),
    ("", False),
])
def test_unrestricted_nopasswd_detection(listing, unsafe):
    from app.services.privileged_ops import unrestricted_nopasswd
    assert unrestricted_nopasswd(listing) is unsafe
