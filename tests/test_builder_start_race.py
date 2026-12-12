"""Concurrent Start/Resume requests for one Builder Workspace must never
launch two agent processes (state invariant: at most one live session per
workspace). Tasks without a Change goal used to skip every lock."""
from __future__ import annotations

import threading

from app.launchers import AgentLauncher
from tests.workspace_contract import workspace_contract


def test_concurrent_setup_and_start_launches_exactly_one_session(client, git_repo):
    root, repo = git_repo
    r = client.post("/api/repositories", data={"repo_path": str(repo), "repo_name": "demo", "default_branch": "main"})
    assert r.status_code in (200, 303), r.text
    rid = client.get("/api/repositories").json()[0]["id"]
    manager = client.app.state.agent_sessions
    # Slow to become ready, so both requests overlap inside Start.
    manager.launchers = {"claude": AgentLauncher("Claude", "bash", ("-c", "sleep 0.6; echo READY; cat"))}
    manager.prompt_ready_timeout = 3.0
    manager.prompt_quiet_window = 0.1
    title = "Concurrent start"
    r = client.post("/api/tasks/create", data={"title": title, "repository_id": rid, "agent": "claude",
                                               "sandbox_profile": "NONE", "risk_profile": "LOW", **workspace_contract(title)},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    w = client.get(f"/api/tasks/{tid}").json()["workspaces"][0]
    assert client.app.state.db.one("SELECT task_id FROM agent_workspaces WHERE id=?", (w["id"],))["task_id"] == tid

    barrier = threading.Barrier(2)
    codes = []

    def press_start():
        barrier.wait()
        resp = client.post(f"/api/tasks/{tid}/setup-and-start",
                           data={"repository_id": w["repository_id"], "agent": "claude"}, follow_redirects=False)
        codes.append(resp.status_code)

    threads = [threading.Thread(target=press_start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert len(codes) == 2 and all(c in (303, 409) for c in codes), codes
    rows = client.app.state.db.all("SELECT id,status FROM agent_sessions WHERE workspace_id=?", (w["id"],))
    assert len(rows) == 1, f"two Start requests launched {len(rows)} sessions: {rows}"


def test_unconfirmed_stored_session_blocks_a_second_start(client, git_repo):
    """A stored RUNNING row this process cannot confirm (another worker,
    restart, long silence) must not lead to a second agent."""
    root, repo = git_repo
    client.post("/api/repositories", data={"repo_path": str(repo), "repo_name": "demo", "default_branch": "main"})
    rid = client.get("/api/repositories").json()[0]["id"]
    manager = client.app.state.agent_sessions
    manager.launchers = {"claude": AgentLauncher("Claude", "bash", ("-c", "echo READY; cat"))}
    title = "Unconfirmed session guard"
    r = client.post("/api/tasks/create", data={"title": title, "repository_id": rid, "agent": "claude",
                                               "sandbox_profile": "NONE", "risk_profile": "LOW", **workspace_contract(title)},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    tid = int(r.headers["location"].rsplit("/", 1)[1])
    w = client.get(f"/api/tasks/{tid}").json()["workspaces"][0]
    db = client.app.state.db
    stale = db.execute("INSERT INTO agent_sessions(task_id,workspace_id,agent,command_profile,cwd,status,mode) VALUES(?,?,?,?,?,?,?)",
                       (tid, w["id"], "claude", "Claude", w["worktree_path"], "RUNNING", "INTERACTIVE"))
    refused = client.post(f"/api/workspaces/{w['id']}/sessions", data={"mode": "VIEW_ONLY"}, follow_redirects=False)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "SESSION_LIVENESS_UNKNOWN"
    assert [row["id"] for row in db.all("SELECT id FROM agent_sessions WHERE workspace_id=?", (w["id"],))] == [stale]
