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

## pf-fence-v2 contract (`test_pf_fence_v2_contract.py`)

This contract exercises the following, in process and against the real wall clock: real D1 (#143) → real bridge (`fence_v2`, #144) → real TMCP `DirectTaskSupervisor` (#173). It does not use tmux; the pane is in-process.

It covers:
- the timed fence;
- v1/v2 mismatch refusals;
- expiry freezes the task, then renew resumes it without resend;
- a deposed holder cannot write after its bound before the successor calls (F3), then the successor adopts and the step is sent exactly once;
- release followed by successor waits for the issued bound.

The test is mutation-checked: with the receiver's time floor disabled, the two F3 cases fail.

```
cp scripts/e2e_combined/test_pf_fence_v2_contract.py <tmcp-with-#173>/tests/
cd <tmcp-with-#173> && PYTHONPATH=$PWD:<this PF tree> python -m pytest -q tests/test_pf_fence_v2_contract.py
```

## Real HTTP + OAuth (`test_e2e_http_oauth_fence.py`)

Every call goes over a real loopback socket, through uvicorn and the SDK's bearer middleware.
- **OAuth.** The OAuth flow is real: DCR, then PKCE S256, then the login page against a temporary WebAuth user with a random password, then a single-use code, then `/token`.
- **Principal.** The principal is derived from the validated token in the real `terminal_turn`.
- **Test-only wiring.** Production `/mcp` has no OAuth today, because it is loopback behind a tunnel. The test therefore injects `auth` and `auth_server_provider` (the observer's provider) into `build_mcp()`'s `MCPServer`.

It covers:
- bound, unbound and no-token clients;
- lost ACK, then TMCP restart (tokens persist), then takeover and adoption with no resend;
- a gen-1 replay gets `FENCE_STALE`;
- a task DONE before takeover is verified, not superseded. This regression was found by this test and fixed in #141 `6da1aab`.
