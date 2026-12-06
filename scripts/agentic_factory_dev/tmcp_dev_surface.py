"""DEV-only Terminal MCP `/pf/mcp` receiver for the Agentic Factory preview.

Runs from a TMCP checkout carrying #174 (python + PYTHONPATH of that checkout).
It composes exactly what the cross-repo E2E (`scripts/e2e_pf_surface`) proves,
as one long-lived process instead of a pytest fixture:

    TerminalService (private tmux socket) -> build_mcp() DirectTaskSupervisor
    + DirectTaskLoop -> pf_service_surface.build_from_env() (real
    PfServiceTokenVerifier over a DEV ServiceCredentialStore) -> uvicorn on
    127.0.0.1:<port>.

Isolation is enforced, not assumed: it refuses to start unless
XDG_STATE_HOME, TERMINAL_MCP_TMUX_SOCKET and the credential DB all point at the
DEV root, and the port is not one of the production ports (8766/8768).
No production state, socket, token or tunnel is touched.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path

PRODUCTION_PORTS = {8765, 8766, 8767, 8768}


def _refuse(msg: str) -> None:
    print(f"REFUSED: {msg}", file=sys.stderr)
    sys.exit(2)


def main() -> int:
    root = Path(os.environ.get("AF_DEV_ROOT", "")).expanduser()
    if not root.is_absolute() or not root.is_dir():
        _refuse("AF_DEV_ROOT must be an existing absolute DEV directory")
    state = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not str(state).startswith(str(root)):
        _refuse("XDG_STATE_HOME must live under AF_DEV_ROOT (never ~/.local/state)")
    if not os.environ.get("TERMINAL_MCP_TMUX_SOCKET", "").startswith("af-dev-"):
        _refuse("TERMINAL_MCP_TMUX_SOCKET must be a private af-dev-* socket")
    creds = os.environ.get("TERMINAL_MCP_PF_SERVICE_CREDENTIALS_DB", "")
    if not creds.startswith(str(root)):
        _refuse("TERMINAL_MCP_PF_SERVICE_CREDENTIALS_DB must live under AF_DEV_ROOT")
    port = int(os.environ.get("TERMINAL_MCP_PF_SURFACE_PORT", "0"))
    if port in PRODUCTION_PORTS or not 1024 <= port <= 65535:
        _refuse("TERMINAL_MCP_PF_SURFACE_PORT must be a non-production port")
    if os.environ.get("TERMINAL_MCP_PF_SURFACE_BIND"):
        _refuse("DEV surface is loopback only; unset TERMINAL_MCP_PF_SURFACE_BIND")
    os.environ["TERMINAL_MCP_PF_SURFACE"] = "1"

    import uvicorn

    from terminal_mcp import pf_service_surface as surface
    from terminal_mcp.config import (AppConfig, InputPolicyConfig, PermissionsConfig, SessionAccessConfig,
                                     SessionLifecycleConfig)
    from terminal_mcp.controller import build_default_controller
    from terminal_mcp.core import TerminalService
    from terminal_mcp.direct_task import DirectTaskLoop
    from terminal_mcp.grants import SessionGrantStore
    from terminal_mcp.mcp_app import build_mcp

    work = root / "work"
    work.mkdir(exist_ok=True)
    # Same shape as the E2E's AppConfig; access is open only because the
    # private af-dev-* tmux socket holds nothing but DEV sessions.
    config = AppConfig(
        permissions=PermissionsConfig(True, True),
        allowed_session_patterns=("agent-af-*",),
        max_capture_lines=200,
        default_tail_lines=50,
        input_policy=InputPolicyConfig(allowed_session_patterns=("agent-af-*",)),
        session_lifecycle=SessionLifecycleConfig(enabled=True, allowed_cwd_roots=(str(work),),
                                                 protected_sessions=()),
        session_access=SessionAccessConfig(default_read=True, default_input=True),
    )
    terminal = TerminalService(config, grants=SessionGrantStore(state / "terminal-mcp" / "grants.db"))
    controller = build_default_controller(terminal)
    server = build_mcp(terminal, controller=controller)
    supervisor = server.direct_task_supervisor

    class Ticker:
        def tick(self):
            controller.refresh_local_heartbeat(tmux_session_count=1, agent_counts={},
                                               agent_types=("shell",), agent_version=None)
            return supervisor.tick()

    Ticker().tick()
    loop = DirectTaskLoop(Ticker(), interval=float(os.environ.get("AF_DEV_TICK_SECONDS", "1.0")))
    loop.start()
    built = surface.build_from_env(server.compact_tools)
    if built is None:
        _refuse("pf surface did not build")
    app, port, _binds = built
    uv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", lifespan="on"))

    def _stop(*_):
        uv.should_exit = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"AF_DEV_TMCP_READY http://127.0.0.1:{port}{surface.PATH} socket={os.environ['TERMINAL_MCP_TMUX_SOCKET']}",
          flush=True)
    try:
        uv.run()
    finally:
        loop.stop()
    return 0


if __name__ == "__main__":
    threading.current_thread().name = "af-dev-tmcp"
    raise SystemExit(main())
