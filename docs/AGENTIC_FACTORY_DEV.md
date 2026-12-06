# Agentic Factory DEV preview (Dell, loopback only)

Task `dt_4d16eac64831410d` (recovery of `dt_348828ae405b48c2`, which failed with
`EXECUTION_ACCEPTANCE_TIMEOUT` after Codex parked it with no running service).
**DEV only. Not merged, not deployed, no production service restarted.**

## What runs
| Unit (user, transient) | Listens | Source |
|---|---|---|
| `af-dev-tmcp` | `127.0.0.1:18871/pf/mcp` | TMCP #174 head `03031d17c0daf7123edb696dbd594e2d908599d6` (detached worktree `~/worktrees/tmcp-pf-surface-dev-20261206`), run by `scripts/agentic_factory_dev/tmcp_dev_surface.py` |
| `af-dev-pf` | `127.0.0.1:18872` | this branch (base PF #150 head `686befb5e638e84a21c4df799825444313c61cf6`), DEV venv `~/.local/share/agentic-factory-dev/pf-venv` (PF deps + `mcp==2.2.0`) |

Data flow, all existing code (no new engine):
`/agentic-factory` "Run test task" → PF `tasks` row (DEV DB) → D1 lease `projectflow-supervisor`
(holder `pf-af-dev-holder`, waits while the PF supervisor tick holds it, released after the run) →
`TmcpDispatchBridge` (ledger, pf-fence-v1, exact base) → `pf_surface_turn` over the MCP SDK
streamable-HTTP client with `Authorization: Bearer <scoped staging token>` → TMCP `/pf/mcp` (real
`PfServiceTokenVerifier`, principal `projectflow-supervisor-dev`, scopes `pf.supervise+pf.status`,
fence authority bound) → `DirectTaskSupervisor` → bash pane on private tmux socket
`af-dev-agentic-factory` → git commit with trailer `ProjectFlow-Dispatch: <key>` → bridge verifies
report + commit → DONE → same-key re-dispatch must answer DONE with no second send (1 attributed commit).

**Execution mode: `DEV_SHELL_EXECUTOR`.** The dispatched prompt is a shell command; no LLM agent is
started, so context/usage shows "not reported". `PROJECTFLOW_TMCP_BRIDGE` (autonomous Builder path,
`_launch_via_tmcp`) stays **OFF**: `app/main.py` still injects no bridge into
`AutonomousExecutionService`. fence v2 stays OFF.

## Isolation (refused if wrong)
- Everything under `AF_DEV_ROOT=~/.local/share/agentic-factory-dev/runtime`: TMCP `XDG_STATE_HOME`
  (`tmcp-state/`), PF DB `pf/projectflow-dev.db`, bridge ledger `pf/bridge-ledger.db`, repos `work/task-N`,
  token `secrets/pf-dev.token` (0600, minted by `python -m terminal_mcp.pf_service_token mint`; the secret
  is never printed, rendered or logged), credential DB `tmcp-state/terminal-mcp/pf-service-credentials.db`.
- tmux: private socket `af-dev-agentic-factory` only; sessions `agent-af-<task>`.
- Ports 8765–8768 refused; loopback URL and `/pf/mcp` path enforced; `TERMINAL_MCP_PF_SURFACE_BIND` refused.
- "Run test task" POST needs a per-process nonce (403 otherwise). The route and nav item are 404/hidden
  unless `PROJECTFLOW_AGENTIC_FACTORY_DEV=1`.
- No tunnel, Access policy, production token or production TMCP/PF process touched (PF 8765 and
  terminal-mcp-http 8766 left running untouched).

## Start / stop / access
```sh
scripts/agentic_factory_dev/dev.sh start    # mints the staging token once, starts both units
scripts/agentic_factory_dev/dev.sh status
scripts/agentic_factory_dev/dev.sh logs 100
scripts/agentic_factory_dev/dev.sh stop     # stops units + kills only the private tmux server; state kept
```
From another machine: `ssh -N -L 18872:127.0.0.1:18872 dell@<dell-host>` then open
`http://127.0.0.1:18872/agentic-factory`. No public URL exists.

## Evidence (2026-12-06)
- Task #1 `pf:1:1:0` → TMCP `dt_a609b54f612747bb` DONE, base `5907c96caa02eef475fed239c745616a2383930b`,
  completed `4e2a8020e709e9606c0d11258fb104786ec08cc2`, evidence CURRENT, re-dispatch DONE `reconciled=false`,
  attributed commits 1.
- Task #2 (after restarting `af-dev-pf`) `pf:2:2:0` → `dt_abca7f652d5b4414` DONE, base
  `ffe3011768e3b9dbe0a8816eac380bb75921f8ee`, completed `b207e971990f7194525d43d9391eb1194167d171`, attributed commits 1.
- Bad nonce POST → 403. Receiver health from the dashboard: OK, capabilities `pf-fence-v1, session-pin-v1`.
- Browser (Playwright chromium in `mfra-playwright` image, `--network host`): nav item present,
  title "Agentic Factory (DEV)", health OK, DONE badges rendered.
- Tests (DEV venv): `tests/test_agentic_factory_dev.py` 11 passed; scoped suite (new + pf_surface_turn,
  sidebar_nav, b17_finite_lease, lease_fence_generation, lease_takeover_external,
  supervisor_stable_holder, tmcp_bridge_adoption, tmcp_bridge_fence_v2, tmcp_dispatch_bridge,
  tmcp_launch_wiring): 210 passed, 0 failed.

## Not done / next
- Wire `_launch_via_tmcp` in `app/main.py` (real Change→Plan→Task→Workspace Builder path) — needs admin
  review of #150 stack first.
- Real LLM agent lane (claude/codex) with context/usage: needs a launch command in the DEV TMCP config
  and agent usage reporting; not in this MVP.
- Merge order of the dependencies is unchanged: #140 → #143 → #148 → (#138 → #141 → #144) → #150.
