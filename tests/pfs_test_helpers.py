"""Explicit deterministic test helpers for subprocess-backed services.

These helpers install fake invokers only in tests that provide a fake
runner. Native acceptance tests keep their production ``which`` and runner
dependencies unchanged.
"""
from __future__ import annotations

import os
import signal
import time

from app.launchers import AgentLauncher


def install_fake_invoker_runner(invoker, runner) -> None:
    """Install a deterministic process boundary without requiring a CLI.

    The fake executable path is a discovery result only; no file is created
    or executed. The supplied runner is the sole source of its response.
    """
    invoker.runner = runner
    invoker.which = lambda name: f"/projectflow-test/fake-{name}" if name == "claude" else None


def install_fake_agent_launchers(manager, names=("codex", "claude")) -> None:
    """Install disposable bash PTYs for deterministic session tests only."""
    manager.launchers = {
        **manager.launchers,
        **{name: AgentLauncher(name.title(), "bash", ("-c", "echo READY; cat")) for name in names},
    }
    manager.prompt_ready_timeout = 5.0
    manager.prompt_quiet_window = 0.2


def cleanup_test_agent_sessions(client, timeout: float = 2.0) -> None:
    """Stop and reap PTYs tracked by this test client's in-memory manager.

    DB-only RUNNING rows may be synthetic fixtures used to test projections;
    only manager-tracked PTYs represent processes this client can own and stop.
    This never scans host processes or other apps' test state.
    """
    manager = client.app.state.agent_sessions
    db = client.app.state.db
    sessions = []
    for sid in tuple(manager._live):
        row = db.one("SELECT status FROM agent_sessions WHERE id=?", (sid,))
        if row and row["status"] in ("STARTING", "RUNNING", "WAITING_FOR_INPUT"):
            sessions.append((sid, manager.get(sid)))

    for sid, session in sessions:
        if session is not None:
            manager.stop(sid)

    for sid, session in sessions:
        if session is None:
            continue
        session._thread.join(timeout)
        if session._thread.is_alive():
            # The reader thread may have completed the session concurrently
            # with the join timeout. Escalate only while this exact session
            # is still live and owned by this manager; never use a stale PID
            # after on_exit removed it from _live.
            row = db.one("SELECT status FROM agent_sessions WHERE id=?", (sid,))
            if (
                not session.closed
                and manager.get(sid) is session
                and row
                and row["status"] in ("STARTING", "RUNNING", "WAITING_FOR_INPUT")
            ):
                try:
                    process_group = os.getpgid(session.pid)
                    if process_group == session.pid:
                        os.killpg(process_group, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            session._thread.join(timeout)
        if session._thread.is_alive():
            raise AssertionError(f"test-owned PTY session {sid} did not stop after owned cleanup")

    deadline = time.monotonic() + timeout
    for sid, _session in sessions:
        while time.monotonic() < deadline:
            row = db.one("SELECT status FROM agent_sessions WHERE id=?", (sid,))
            if not row or row["status"] not in ("STARTING", "RUNNING", "WAITING_FOR_INPUT"):
                break
            time.sleep(0.01)
        else:
            raise AssertionError(f"test-owned agent session {sid} remained active after cleanup: {row}")


def cleanup_test_cleanup_worker(worker, timeout: float = 2.0) -> None:
    """Stop and join the CleanupWorker created by one test app."""
    worker.stop()
    thread = worker._thread
    if thread is not None:
        thread.join(timeout)
        if thread.is_alive():
            raise AssertionError("test-owned CleanupWorker thread did not stop")


def cleanup_test_client(client, timeout: float = 2.0) -> None:
    """Close resources owned by a TestClient and its isolated app."""
    try:
        cleanup_test_cleanup_worker(client.app.state.cleanup_worker, timeout)
        cleanup_test_agent_sessions(client, timeout)
    finally:
        client.close()
