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
    """Stop and reap PTYs owned by this test client's in-memory manager.

    Scope is limited to session ids in this client's isolated test database;
    this never scans host processes or other apps' test state.
    """
    manager = client.app.state.agent_sessions
    db = client.app.state.db
    active = db.all(
        "SELECT id FROM agent_sessions WHERE status IN ('STARTING','RUNNING','WAITING_FOR_INPUT')"
    )
    sessions = [(row["id"], manager.get(row["id"])) for row in active]

    for sid, session in sessions:
        if session is not None:
            manager.stop(sid)

    for sid, session in sessions:
        if session is None:
            continue
        session._thread.join(timeout)
        if session._thread.is_alive():
            try:
                os.killpg(os.getpgid(session.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
            session._thread.join(timeout)
        if session._thread.is_alive():
            raise AssertionError(f"test-owned PTY session {sid} did not stop after SIGTERM/SIGKILL")

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        remaining = db.all(
            "SELECT id,status FROM agent_sessions WHERE status IN ('STARTING','RUNNING','WAITING_FOR_INPUT')"
        )
        if not remaining:
            break
        time.sleep(0.01)
    else:
        raise AssertionError(f"test-owned agent sessions remained active after cleanup: {remaining}")
