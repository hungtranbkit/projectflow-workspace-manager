"""Builder execution UX with Task Title fallback: implementation_prompt is
optional everywhere a Task/Builder is created or started -- the Task title
(mandatory at creation) is always sufficient intent. These tests exercise
the real HTTP API + real git worktrees, deliberately using
sandbox_profile=NONE everywhere so they need no Docker at all (same
no-docker discipline as test_task_lifecycle_engine.py / test_prompt_ux.py).

Covers: title-fallback Start Builder, detailed prompt overrides title,
whitespace-only prompt falls back, empty title rejected, prompt-version
increments and stales old review evidence, multi-Builder role context,
Start All Builders with title fallback, and workspace READY + no session
-> START_BUILDER.

PR #110 (TaskDispatchGate / ORCH-STD): title-only, empty and whitespace-only
prompts are no longer sufficient to create a coding Task with a repository
or to start a Builder. The title-fallback tests now assert the refusal, and
every other behaviour is exercised with a compliant seven-section contract
(tests/workspace_contract.py)."""
from __future__ import annotations
import subprocess

import pytest

from app.launchers import AgentLauncher

from tests.workspace_contract import workspace_contract


def run(path, *args):
    return subprocess.run(list(args), cwd=path, text=True, capture_output=True, check=True)


def register(client, repo, name):
    r = client.post("/api/repositories", data={"repo_path": str(repo), "repo_name": name, "default_branch": "main"})
    assert r.status_code in (200, 303), r.text


def decision(client, tid):
    return client.get(f"/api/tasks/{tid}/decision").json()


def task(client, tid):
    return client.get(f"/api/tasks/{tid}").json()


def contract_prompt(title, extra=""):
    """A valid seven-section prompt for `title`, optionally carrying the
    test's own intent text inside the OBJECTIVE section."""
    prompt = workspace_contract(title)["implementation_prompt"]
    if extra:
        prompt = prompt.replace("\n\n## BASELINE", f"\n{extra}\n\n## BASELINE", 1)
    return prompt


def create_and_start(client, title, rid, agent="claude", prompt="", role=""):
    data = {**workspace_contract(title), "title": title, "repository_id": rid, "agent": agent, "sandbox_profile": "NONE"}
    if prompt:
        data["implementation_prompt"] = prompt
    if role:
        data["ws_role"] = role
    r = client.post("/api/tasks/create", data=data, follow_redirects=False)
    assert r.status_code == 303, r.text
    return int(r.headers["location"].split("/")[-1])


def test_title_only_task_is_refused_and_contract_task_starts_builder(client, git_repo):
    """Title-only dispatch now contradicts ORCH-STD: an empty prompt (with or
    without a spec trace) is refused before any Task or Workspace exists. A
    compliant Task is still START_BUILDER-ready and its Start Builder is
    never refused over the prompt."""
    root, repo = git_repo
    register(client, repo, "demo")
    rid = client.get("/api/repositories").json()[0]["id"]

    bare = client.post("/api/tasks/create", data={"title": "Update default password", "repository_id": rid, "agent": "claude", "sandbox_profile": "NONE"}, follow_redirects=False)
    assert bare.status_code == 409
    assert bare.json()["code"] == "SPEC_REQUIRED"
    traced_empty = client.post("/api/tasks/create", data={**workspace_contract("Update default password"), "implementation_prompt": "", "title": "Update default password", "repository_id": rid, "agent": "claude", "sandbox_profile": "NONE"}, follow_redirects=False)
    assert traced_empty.status_code == 409
    assert traced_empty.json()["code"] == "TASK_CONTRACT_INCOMPLETE"
    assert client.get("/api/tasks").json() == []
    assert client.get("/api/workspaces").json() == []

    tid = create_and_start(client, "Update default password", rid, agent="claude")
    t = task(client, tid)
    assert t["implementation_prompt"] == contract_prompt("Update default password").strip()
    w = t["workspaces"][0]

    d = decision(client, tid)
    assert d["prompt_source"] == "IMPLEMENTATION_PROMPT"
    assert d["effective_task_prompt"] == contract_prompt("Update default password").strip()
    assert d["next_action"]["action"] == "START_BUILDER"

    # Start Builder (web PTY path) is genuinely not blocked -- no launcher
    # registered for these agents in the test settings, but the request
    # reaches the trusted-agent-registry check (never a prompt check).
    r = client.post(f"/api/workspaces/{w['id']}/sessions", data={"mode": "INTERACTIVE"}, follow_redirects=False)
    assert r.status_code in (303, 409)  # 409 only if launcher unavailable, never over a missing prompt
    if r.status_code == 409:
        assert "prompt" not in r.text.lower()
        assert "SPEC_REQUIRED" not in r.text and "TASK_CONTRACT_INCOMPLETE" not in r.text


def test_detailed_prompt_overrides_title_as_primary_intent(client, git_repo):
    root, repo = git_repo
    register(client, repo, "demo")
    rid = client.get("/api/repositories").json()[0]["id"]
    prompt = contract_prompt("Update default password", "Change the seeded admin password to a new value.")
    tid = create_and_start(client, "Update default password", rid, prompt=prompt)
    d = decision(client, tid)
    assert d["prompt_source"] == "IMPLEMENTATION_PROMPT"
    assert d["effective_task_prompt"] == prompt.strip()
    assert d["effective_task_prompt"] != "Update default password"
    t = task(client, tid)
    assert "Change the seeded admin password" in t["agent_prompt"]


def test_blank_whitespace_prompt_falls_back_to_title(client, git_repo):
    """A whitespace-only prompt no longer falls back to the title: even with
    an approved spec trace it is refused as an incomplete contract, and no
    Task or Workspace is created."""
    root, repo = git_repo
    register(client, repo, "demo")
    rid = client.get("/api/repositories").json()[0]["id"]
    r = client.post("/api/tasks/create", data={**workspace_contract("Fix kiosk login"), "implementation_prompt": "   \n\t  ", "title": "Fix kiosk login", "repository_id": rid, "agent": "claude", "sandbox_profile": "NONE"}, follow_redirects=False)
    assert r.status_code == 409
    body = r.json()
    assert body["code"] == "TASK_CONTRACT_INCOMPLETE"
    assert body["contract"]["missing_sections"] == ["OBJECTIVE", "BASELINE", "SCOPE", "EXECUTION_PLAN", "CONSTRAINTS", "ACCEPTANCE_DOD", "EVIDENCE"]
    assert client.get("/api/tasks").json() == []
    assert client.get("/api/workspaces").json() == []


def test_empty_title_rejected(client, git_repo):
    root, repo = git_repo
    register(client, repo, "demo")
    rid = client.get("/api/repositories").json()[0]["id"]
    r = client.post("/api/tasks/create", data={"title": "", "repository_id": rid, "agent": "claude"}, follow_redirects=False)
    assert r.status_code == 409
    r2 = client.post("/api/tasks", data={"title": "   "}, follow_redirects=False)
    assert r2.status_code == 409


def test_adding_detailed_prompt_after_review_increments_version_and_stales_evidence(client, git_repo):
    root, repo = git_repo
    register(client, repo, "demo")
    rid = client.get("/api/repositories").json()[0]["id"]
    tid = create_and_start(client, "Update default password", rid, agent="claude")
    v1 = task(client, tid)["brief_version"]
    w = task(client, tid)["workspaces"][0]

    client.post(f"/api/workspaces/{w['id']}/verification-report", data={"work_status": "READY"})
    client.post(f"/api/workspaces/{w['id']}/start-review", data={"reviewer_agent": "claude"})
    r = client.post(f"/api/workspaces/{w['id']}/submit-review", data={"result": "PASS"}, follow_redirects=False)
    assert r.status_code == 303
    assert decision(client, tid)["builders"][0]["review_status"] == "PASS"

    client.post(f"/api/tasks/{tid}/prompt", data={"implementation_prompt": contract_prompt("Update default password", "New password must be X and old password must stop working.")})
    v2 = task(client, tid)["brief_version"]
    assert v2 == v1 + 1  # never silently treated as the same version as the reviewed prompt

    d = decision(client, tid)
    assert d["prompt_source"] == "IMPLEMENTATION_PROMPT"
    assert d["builders"][0]["review_status"] == "STALE"
    assert d["next_action"]["action"] == "START_REVIEW"


def test_multiple_builders_with_empty_prompt_each_get_title_and_own_role(client, git_repo):
    root, repo = git_repo
    other = root / "second"; other.mkdir()
    run(other, "git", "init", "-b", "main"); run(other, "git", "config", "user.email", "t@t"); run(other, "git", "config", "user.name", "t")
    (other / "PROJECT.yaml").write_text("schema_version: 1\nproject: {code: second}\nsource: {root: .}\ncommands:\n  preflight: {command: 'true'}\n  test: {command: 'true'}\nci: {required: [preflight, test]}\n")
    (other / "README.md").write_text("x\n"); run(other, "git", "add", "."); run(other, "git", "commit", "-m", "base")
    register(client, repo, "demo"); register(client, other, "second")
    repos = {r["repo_name"]: r["id"] for r in client.get("/api/repositories").json()}

    r = client.post("/api/tasks/create", data={
        **workspace_contract("Fix kiosk login"), "title": "Fix kiosk login",
        "repository_id": repos["demo"], "agent": "claude", "sandbox_profile": "NONE", "primary_role": "Backend",
        "ws_repository_id": [str(repos["second"])], "ws_agent": ["codex"], "ws_role": ["Firmware"],
        "ws_base_branch": ["main"], "ws_sandbox_profile": ["NONE"],
    }, follow_redirects=False)
    assert r.status_code == 303
    tid = int(r.headers["location"].split("/")[-1])
    t = task(client, tid)
    assert t["implementation_prompt"] == contract_prompt("Fix kiosk login").strip()
    ws = {w["role"]: w for w in t["workspaces"]}
    assert set(ws) == {"Backend", "Firmware"}

    page = client.get(f"/tasks/{tid}").text
    # both Builders' live-generated prompts carry the same Task intent
    # (one shared contract naming the title) plus their own distinct ROLE
    # context, with no separate user-written prompt required per Builder.
    assert page.count("Fix kiosk login") >= 2
    assert "## ROLE\nBackend" in page
    assert "## ROLE\nFirmware" in page


def test_start_all_builders_works_with_title_fallback_and_skips_running(client, git_repo):
    root, repo = git_repo
    other = root / "second"; other.mkdir()
    run(other, "git", "init", "-b", "main"); run(other, "git", "config", "user.email", "t@t"); run(other, "git", "config", "user.name", "t")
    (other / "PROJECT.yaml").write_text("schema_version: 1\nproject: {code: second}\nsource: {root: .}\ncommands:\n  preflight: {command: 'true'}\n  test: {command: 'true'}\nci: {required: [preflight, test]}\n")
    (other / "README.md").write_text("x\n"); run(other, "git", "add", "."); run(other, "git", "commit", "-m", "base")
    register(client, repo, "demo"); register(client, other, "second")
    repos = {r["repo_name"]: r["id"] for r in client.get("/api/repositories").json()}

    r = client.post("/api/tasks/create", data={
        **workspace_contract("Fix kiosk login"), "title": "Fix kiosk login",
        "repository_id": repos["demo"], "agent": "claude", "sandbox_profile": "NONE",
        "ws_repository_id": [str(repos["second"])], "ws_agent": ["codex"], "ws_role": ["Firmware"],
        "ws_base_branch": ["main"], "ws_sandbox_profile": ["NONE"],
    }, follow_redirects=False)
    tid = int(r.headers["location"].split("/")[-1])
    assert all(b["agent_status"] == "NOT_STARTED" for b in decision(client, tid)["builders"])
    # Fake CLIs: the result must not depend on which agent CLIs the host has.
    manager = client.app.state.agent_sessions
    manager.launchers = {name: AgentLauncher(name.title(), "bash", ("-c", "echo READY; cat")) for name in ("claude", "codex")}
    manager.prompt_ready_timeout = 3.0
    manager.prompt_quiet_window = 0.1

    r2 = client.post(f"/api/tasks/{tid}/start-all-builders", follow_redirects=False)
    assert r2.status_code == 303
    # PR #110: one Task goal owns one live coding executor, so Start All
    # Builders starts the first startable Builder and stops there; it is
    # never blocked once the Task contract is complete.
    events = client.app.state.db.all("SELECT * FROM workspace_events WHERE action IN ('SESSION_STARTED','SESSION_START_FAILED')")
    assert [e["action"] for e in events] == ["SESSION_STARTED"]
    sessions = client.app.state.db.all("SELECT workspace_id FROM agent_sessions WHERE task_id=?", (tid,))
    assert len(sessions) == 1


def test_workspace_ready_no_session_next_action_is_start_builder(client, git_repo):
    root, repo = git_repo
    register(client, repo, "demo")
    rid = client.get("/api/repositories").json()[0]["id"]
    tid = create_and_start(client, "Ready but not started", rid, agent="codex")
    d = decision(client, tid)
    b = d["builders"][0]
    assert b["status"] == "CREATED"
    assert b["agent_status"] == "NOT_STARTED"
    assert d["next_action"]["action"] == "START_BUILDER"
