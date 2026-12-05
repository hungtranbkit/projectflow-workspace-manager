# Combined-tree E2E: PF bridge -> real Terminal MCP -> real tmux (disposable)

This file is not collected by PF's own suite (`testpaths = ["tests"]`). It runs from a Terminal MCP
checkout because it uses TMCP's `tests/conftest.py`. That conftest provides a private tmux socket and
a temp `XDG_STATE_HOME`, and each test also gets its own state dir.

## Trees used for the recorded run (2026-12-05)

| Tree | Head | Contents |
|---|---|---|
| PF | this branch | #141 (on #138) + `Merge PR #140` (D1) + slice-2 `_launch` wiring |
| TMCP (local only, not pushed) | `08891f4` | #172 `2eab3b4` (on #154 `a2830c7`) + `main` `5af5c0a` + #164 `5453468` |

## How to run

```
cp scripts/e2e_combined/test_e2e_pf_bridge_combined.py <tmcp>/tests/
cd <tmcp>
PYTHONPATH=<tmcp>:<pf> python -m pytest -q tests/test_e2e_pf_bridge_combined.py
```

## What is real

- TMCP: the `build_mcp()` `terminal_turn` tool, DirectTaskSupervisor and DirectTaskLoop, pf-fence-v1,
  session-pin-v1, and TerminalService on tmux.
- PF: D1 leases on the real `Database`, `TmcpDispatchBridge`, the ledger, git evidence, and
  `AutonomousExecutionService._launch`.

## What is simulated

- The authenticated transport. The test sets the SDK's `auth_context_var` with an `AccessToken(client_id=...)`;
  in production, the auth middleware does this after validating a bearer token. No HTTP or OAuth server runs.
- Response loss and timeouts are injected in the client `turn`.
- `_launch`'s repository and workspace lookups and its PTY starter are stubbed.
