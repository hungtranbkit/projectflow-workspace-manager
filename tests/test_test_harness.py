from __future__ import annotations

import json
import pytest

from app.launchers import AgentLauncher
from app.services.planner_service import PlannerAgentError, PlannerAgentInvoker
from tests.pfs_test_helpers import cleanup_test_agent_sessions, cleanup_test_client, install_fake_invoker_runner
from tests.conftest import build_client
from app.config import Settings


def test_planner_invoker_fails_closed_when_cli_is_missing(tmp_path):
    calls = []

    def runner(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("runner must not execute when provider CLI discovery fails")

    invoker = PlannerAgentInvoker(runner=runner, which=lambda _name: None)
    with pytest.raises(PlannerAgentError, match="claude CLI not found in PATH"):
        invoker.invoke("claude", "test prompt", {"type": "object"}, tmp_path)
    assert calls == []


def test_fake_invoker_runner_is_deterministic_without_native_cli(tmp_path):
    payload = {"is_error": False, "subtype": "success", "result": json.dumps({"ok": True})}
    calls = []

    def runner(argv, cwd, timeout):
        calls.append((argv, cwd, timeout))
        class Result:
            returncode = 0
            stdout = json.dumps(payload)
            stderr = ""
        return Result()

    invoker = PlannerAgentInvoker(which=lambda _name: None)
    install_fake_invoker_runner(invoker, runner)
    assert invoker.invoke("claude", "test prompt", {"type": "object"}, tmp_path) == json.dumps({"ok": True})
    assert len(calls) == 1
    assert calls[0][0][0] == "/projectflow-test/fake-claude"


def test_build_client_cleanup_joins_its_cleanup_worker(tmp_path):
    settings = Settings(tmp_path, "127.0.0.1", 8765, tmp_path / "test.db", 30,
                        configured_state_dir=tmp_path / "state")
    test_client = build_client(settings)
    worker = test_client.app.state.cleanup_worker
    worker_thread = worker._thread
    assert worker_thread is not None and worker_thread.is_alive()

    # This is the teardown contract for test-created apps: stopping a client
    # must leave no periodic CleanupWorker thread behind.
    cleanup_test_client(test_client)
    assert not worker_thread.is_alive()


def test_test_client_cleanup_stops_only_its_owned_agent_session(client, git_repo):
    _root, repo = git_repo
    response = client.post("/api/repositories", data={"repo_path": str(repo), "repo_name": "demo", "default_branch": "main"})
    assert response.status_code in (200, 303), response.text
    rid = client.get("/api/repositories").json()[0]["id"]
    task_response = client.post("/api/tasks", data={"title": "cleanup fixture task"}, follow_redirects=False)
    assert task_response.status_code == 303, task_response.text
    tid = int(task_response.headers["location"].split("/")[-1])
    client.post(f"/api/tasks/{tid}/select")
    workspace_response = client.post(
        f"/api/tasks/{tid}/workspaces",
        data={"repository_id": rid, "agent": "codex", "role": "Backend", "base_branch": "main", "sandbox_profile": "NONE"},
        follow_redirects=False,
    )
    assert workspace_response.status_code == 303, workspace_response.text
    workspace = client.get(f"/api/tasks/{tid}").json()["workspaces"][0]

    manager = client.app.state.agent_sessions
    manager.launchers = {"codex": AgentLauncher("Test Bash", "bash", ("-c", "sleep 60"))}
    sid = manager.start(task_id=tid, workspace_id=workspace["id"], agent="codex", worktree_path=workspace["worktree_path"])
    session = manager.get(sid)
    assert session is not None

    # Other tests intentionally insert synthetic RUNNING rows to validate
    # projections. They are not live PTYs and teardown must leave them alone.
    synthetic_sid = client.app.state.db.execute(
        "INSERT INTO agent_sessions(task_id,workspace_id,agent,command_profile,cwd,status) "
        "VALUES(?,?,?,?,?,?)",
        (tid, workspace["id"], "codex", "synthetic", str(repo), "RUNNING"),
    )

    cleanup_test_agent_sessions(client)

    row = client.app.state.db.one("SELECT status FROM agent_sessions WHERE id=?", (sid,))
    assert row["status"] == "EXITED"
    assert manager.get(sid) is None
    assert not session._thread.is_alive()
    synthetic = client.app.state.db.one("SELECT status FROM agent_sessions WHERE id=?", (synthetic_sid,))
    assert synthetic["status"] == "RUNNING"
