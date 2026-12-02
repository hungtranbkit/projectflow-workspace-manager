"""Explicit deterministic helpers for tests that already provide fake runners."""
from __future__ import annotations

from app.launchers import AgentLauncher


def mark_task_legacy_v1(client, task_id: int) -> None:
    """Make compatibility fixtures explicit historical tasks, not incomplete V2 tasks."""
    client.app.state.db.execute("UPDATE tasks SET task_contract_version='V1' WHERE id=?", (task_id,))


def install_fake_invoker_runner(invoker, runner) -> None:
    """Use synthetic discovery only alongside the supplied fake runner.

    The sentinel path is never executed: ``runner`` is the entire process
    boundary. Real-provider tests must not call this helper.
    """
    invoker.runner = runner
    invoker.which = lambda name: f"/projectflow-test/fake-{name}" if name == "claude" else None


def install_fake_agent_launchers(manager, names=("codex", "claude")) -> None:
    """Install disposable shell PTYs for tests that explicitly need a session."""
    manager.launchers = {
        **manager.launchers,
        **{name: AgentLauncher(name.title(), "bash", ("-c", "echo READY; cat")) for name in names},
    }
    manager.prompt_ready_timeout = 5.0
    manager.prompt_quiet_window = 0.2
