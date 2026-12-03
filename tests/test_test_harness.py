from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from types import SimpleNamespace
from pathlib import Path
import pytest

from app.launchers import AgentLauncher
from app.services.planner_service import PlannerAgentError, PlannerAgentInvoker
from tests.pfs_test_helpers import cleanup_test_agent_sessions, cleanup_test_client, install_fake_invoker_runner
from tests.conftest import build_client, native_acceptance_block_reason
from tests.workspace_contract import configure_backlog_task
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


def test_direct_native_acceptance_selection_blocks_before_fixtures_without_opt_in(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    probe = Path(__file__).parent / f"test_pfs_native_gate_probe_{uuid.uuid4().hex}.py"
    marker = tmp_path / "native-fixture-ran"
    probe.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "import pytest\n"
        "pytestmark = pytest.mark.native_acceptance\n"
        "@pytest.fixture(autouse=True)\n"
        "def record_fixture():\n"
        "    Path(os.environ['PFS_NATIVE_GATE_PROBE']).write_text('fixture ran')\n"
        "def test_probe():\n"
        "    pass\n"
    )
    env = os.environ.copy()
    env.pop("PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE", None)
    env["PFS_NATIVE_GATE_PROBE"] = str(marker)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(probe)],
            cwd=repo_root,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )
    finally:
        probe.unlink(missing_ok=True)

    assert result.returncode == 4, result.stdout + result.stderr
    assert "BLOCKED native acceptance" in result.stderr, result.stdout + result.stderr
    assert not marker.exists(), "a native-marked fixture ran before authorization was checked"


def test_native_acceptance_preflight_requires_opt_in_and_discovered_cli():
    assert "PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1" in native_acceptance_block_reason(None, "/synthetic/claude")
    assert "genuine claude CLI" in native_acceptance_block_reason("1", None)
    # Pure gate-policy input only: this path is never executed and does not
    # stand in for native provider success.
    assert native_acceptance_block_reason("1", "/synthetic/claude") is None


def test_native_acceptance_opt_in_allows_safe_synthetic_fixture(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    probe = Path(__file__).parent / f"test_pfs_native_opt_in_probe_{uuid.uuid4().hex}.py"
    marker = tmp_path / "synthetic-native-fixture-ran"
    cli_calls = tmp_path / "synthetic-cli-was-invoked"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    cli_stub = bin_dir / "claude"
    cli_stub.write_text(f"#!/bin/sh\nprintf called > {cli_calls}\nexit 99\n")
    cli_stub.chmod(0o755)
    probe.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "import pytest\n"
        "pytestmark = pytest.mark.native_acceptance\n"
        "@pytest.fixture(autouse=True)\n"
        "def record_fixture():\n"
        "    Path(os.environ['PFS_NATIVE_GATE_PROBE']).write_text('fixture ran')\n"
        "def test_probe():\n"
        "    Path(os.environ['PFS_NATIVE_GATE_PROBE']).write_text('synthetic probe passed')\n"
    )
    env = os.environ.copy()
    env["PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE"] = "1"
    env["PFS_NATIVE_GATE_PROBE"] = str(marker)
    # This synthetic executable only satisfies discovery. The synthetic test
    # does not invoke it, and the assertion below proves that it stayed idle.
    env["PATH"] = f"{bin_dir}:{os.defpath}"
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(probe)],
            cwd=repo_root,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )
    finally:
        probe.unlink(missing_ok=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.read_text() == "synthetic probe passed"
    assert not cli_calls.exists(), "the synthetic provider discovery shim was invoked"


def test_direct_native_acceptance_selection_blocks_when_cli_is_missing(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    probe = Path(__file__).parent / f"test_pfs_native_cli_probe_{uuid.uuid4().hex}.py"
    marker = tmp_path / "native-fixture-ran-without-cli"
    probe.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "import pytest\n"
        "pytestmark = pytest.mark.native_acceptance\n"
        "@pytest.fixture(autouse=True)\n"
        "def record_fixture():\n"
        "    Path(os.environ['PFS_NATIVE_GATE_PROBE']).write_text('fixture ran')\n"
        "def test_probe():\n"
        "    pass\n"
    )
    empty_path = tmp_path / "empty-path"
    empty_path.mkdir()
    env = os.environ.copy()
    env["PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE"] = "1"
    env["PFS_NATIVE_GATE_PROBE"] = str(marker)
    env["PATH"] = str(empty_path)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(probe)],
            cwd=repo_root,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )
    finally:
        probe.unlink(missing_ok=True)

    assert result.returncode == 4, result.stdout + result.stderr
    assert "genuine claude CLI was not found" in result.stderr, result.stdout + result.stderr
    assert not marker.exists(), "a native-marked fixture ran without the genuine CLI"


def test_deselected_native_acceptance_does_not_require_opt_in(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    probe = Path(__file__).parent / f"test_pfs_native_deselected_probe_{uuid.uuid4().hex}.py"
    marker = tmp_path / "deselected-native-fixture-ran"
    probe.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "import pytest\n"
        "pytestmark = pytest.mark.native_acceptance\n"
        "@pytest.fixture(autouse=True)\n"
        "def record_fixture():\n"
        "    Path(os.environ['PFS_NATIVE_GATE_PROBE']).write_text('fixture ran')\n"
        "def test_probe():\n"
        "    pass\n"
    )
    env = os.environ.copy()
    env.pop("PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE", None)
    env["PFS_NATIVE_GATE_PROBE"] = str(marker)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-m", "not native_acceptance", str(probe)],
            cwd=repo_root,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )
    finally:
        probe.unlink(missing_ok=True)

    assert result.returncode == 5, result.stdout + result.stderr
    assert "BLOCKED native acceptance" not in result.stderr, result.stdout + result.stderr
    assert not marker.exists(), "a deselected native-marked fixture ran"


def test_pty_cleanup_never_signals_recycled_pid_after_leader_reap(monkeypatch):
    release_reader = threading.Event()
    reader = threading.Thread(target=release_reader.wait, daemon=True)
    session = SimpleNamespace(_thread=reader, closed=False, pid=12345)
    live = {7: session}

    class Manager:
        _live = live
        leader_reaped = False

        def get(self, sid):
            return self._live.get(sid)

        def stop(self, sid):
            # Model _finish's waitpid succeeding before it publishes closed
            # or removes this session. The numeric PID is already recycled
            # into a different process group with the same leader ID.
            self.leader_reaped = True

    class Database:
        def one(self, _query, _args):
            return {"status": "RUNNING"}

    client = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(agent_sessions=Manager(), db=Database())
        )
    )
    reader.start()
    manager = client.app.state.agent_sessions
    getpgid_calls = []
    killpg_calls = []
    monkeypatch.setattr(
        os,
        "getpgid",
        lambda pid: getpgid_calls.append(pid) or pid,
    )
    monkeypatch.setattr(
        os,
        "killpg",
        lambda pgid, sig: killpg_calls.append((pgid, sig)),
    )
    try:
        with pytest.raises(AssertionError, match="did not stop"):
            cleanup_test_agent_sessions(client, timeout=0.01)
    finally:
        release_reader.set()
        reader.join(1)
    assert manager.leader_reaped
    assert getpgid_calls == []
    assert killpg_calls == []
    assert not reader.is_alive()


def test_test_client_cleanup_stops_only_its_owned_agent_session(client, git_repo):
    _root, repo = git_repo
    response = client.post("/api/repositories", data={"repo_path": str(repo), "repo_name": "demo", "default_branch": "main"})
    assert response.status_code in (200, 303), response.text
    rid = client.get("/api/repositories").json()[0]["id"]
    task_response = client.post("/api/tasks", data={"title": "cleanup fixture task"}, follow_redirects=False)
    assert task_response.status_code == 303, task_response.text
    tid = int(task_response.headers["location"].split("/")[-1])
    configure_backlog_task(client, tid, "cleanup fixture task")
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
