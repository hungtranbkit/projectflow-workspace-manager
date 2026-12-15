# Native Shell mode (third session mode) and the privileged-operation gate

Status: candidate on branch `agent/claude/native-shell-mode-20261203`. Not merged, not deployed. Both features are **off by default**.

## What it is

ProjectFlow already starts two kinds of live PTY session in an Agent Workspace: Codex and Claude (`app/launchers.py`, `AgentSessionManager`). Native Shell is a third mode: a real interactive `bash` on a PTY in the workspace worktree, opened from the workspace page (**Open Shell**) and used through the same xterm.js web terminal.

| | Codex / Claude (unchanged) | Native Shell (new) |
|---|---|---|
| Process | provider CLI from `AGENT_LAUNCHERS` | `bash --rcfile <generated> -i` |
| Storage | `agent_sessions` | `shell_sessions` (own table, created by the service) |
| Builder semantics | prompt delivery, review readiness, decision engine | none; never seen by `latest_session`, Start All Builders, etc. |
| Routes | `/api/workspaces/{wid}/sessions`, `/ws/sessions/{sid}` | `/api/workspaces/{wid}/shell…`, `/ws/shell/{sid}` |
| Min role (hosted) | MEMBER | **ADMIN** |

## Behavior

- **I/O.** Raw bytes in both directions over the WebSocket. Binary frames go to stdin. JSON control frames are `resize`, `cancel`, and `input` (acked, for the mobile bar). Frames are capped at 64 KiB.
- **Exit status.** The generated rcfile sources `~/.bashrc` (so this is your normal shell), then adds a `PROMPT_COMMAND` hook. The hook prints a private OSC sequence `ESC ] 6973;pf;<nonce>;rc=<n> BEL`. The nonce is a non-exported shell variable: child programs do not inherit it, so printed output cannot forge a status. The server counts commands and keeps `last_command_exit`. The UI shows a live exit-status chip. A ^C at a bare prompt reports 130, exactly as bash sets `$?`.
- **Cancel.** **Cancel (Ctrl-C)**, or `{"type":"cancel"}`, sends SIGINT to the PTY's foreground process group. It does this only after checking `getsid(pgrp) == shell pid`, i.e. never to a process outside this shell. At a bare prompt it sends `^C`.
- **Stop.** SIGHUP to the shell's process group, then, after `stop_grace_seconds`, SIGKILL to every process still in the shell's Unix session (background and `nohup` jobs included). The route waits (bounded, non-blocking) and returns the final `status/exit_code/stop_reason`.
- **Lifecycle cleanup.** A reaper stops shells on `IDLE_TIMEOUT` (default 30 min without I/O), `DETACHED_TIMEOUT` (15 min with no viewer), and `MAX_LIFETIME` (8 h). If bash exits while a job still holds the PTY, the leftovers are killed so the session can close. Closing the browser only detaches: the shell keeps running and the page can reattach. A ProjectFlow restart cannot keep an in-process PTY alive, so `reconcile_on_startup()` marks old live rows `LOST`, never `RUNNING`. Server shutdown closes the PTY masters, so the shells get SIGHUP.
- **Cleanup boundary (not a containment boundary).** Stop and the reaper kill every process left in the shell's own Unix session. A process that deliberately leaves the session (`setsid`, `systemd-run --user`, `at`, a crontab entry) is **not** tracked and outlives the shell. That is inherent to a shell that runs as the node user's own uid, which can always schedule persistent work. Containing it would need a per-shell cgroup or a dedicated uid, which this mode does not provide. Enable shell mode only for operators who are already trusted with that uid.
- **Capacity and node.** Per-host cap (`PROJECTFLOW_SHELL_MAX_SESSIONS`, default 4, 429 `SHELL_CAPACITY_EXCEEDED`). A `MemAvailable` floor applies (`PROJECTFLOW_SHELL_MIN_MEM_MB`, default 256, 503 `NODE_CAPACITY_LOW`). Shells run only on this ProjectFlow host (`PROJECTFLOW_NODE_ID`, default hostname). A request for any other node fails closed with `NODE_NOT_AVAILABLE`. Fleet nodes (Dell, M910, NEC, …) are reached through Terminal MCP's node picker, which already supports Shell/Claude/Codex per node.
- **Environment.** Allowlist only: `PATH HOME USER LOGNAME LANG LANGUAGE TZ TMPDIR LC_*`, plus `TERM`, `COLORTERM`, `PROJECTFLOW_SHELL_SESSION`, `PROJECTFLOW_NODE`. No `WORKSPACE_MANAGER_*` setting (session secret, encryption keys, GitHub App key, SMTP password), provider token, `SSH_AUTH_SOCK` or `SUDO_ASKPASS` is inherited.
- **Identity.** The shell runs as the ProjectFlow service user. It refuses to start at all (`SHELL_REFUSED_ROOT`) if ProjectFlow runs as root. No code path calls sudo.
- **Clipboard / mobile.** **Copy selection** uses `navigator.clipboard.writeText`. **Paste** goes into the draft box, never straight into the PTY, so a multi-line clipboard cannot start running line by line. The draft bar matches Terminal MCP's mobile contract: **Gửi** (no Enter; multi-line only as a bracketed paste when bash enabled `?2004h`; any embedded `ESC[201~` is stripped) and **Gửi + Enter** (newline→CR plus a final CR). It has 44 px touch targets and a 16 px input font (no iOS zoom). Tab/Esc/↑/↓ keys are included.
- **Labels.** "Native Shell" badges on the workspace page, the shell page and Live Agents. A row reads `Shell · bash · <node> · N lệnh · rc X`.

## Security model

- **Hosted (`AUTH_MODE=required`).** Every route is nested under `/api/workspaces/{wid}/` and carries the existing `require_role()` or `require_read_role()` with `ADMIN`. Mutations carry the existing CSRF check. The B0.3/B1 route-completeness sweeps therefore cover them with no allowlist change. Cross-org access gets 404, a lower role 403. The Live Agents overview does not list shells in hosted mode, because it has no per-tenant filter for them.
- **Single-user (`AUTH_MODE=none`).** Allowed only if ProjectFlow is bound to loopback **and** the request comes from loopback. An Origin/`Sec-Fetch-Site` same-origin check stands in for the CSRF token this mode lacks. Otherwise the request gets `SHELL_REQUIRES_AUTH`.
- **WebSocket.** Same role check inline (WebSockets have no `Depends` guard here). `Origin` must equal `Host` in every auth mode, which blocks cross-site WebSocket hijacking. A per-session attach token (32 random bytes) is embedded only in the authorized, `no-store`, `no-referrer` page. It is sent as a `Sec-WebSocket-Protocol` entry (`pf-token.<t>`; the server selects `pf-shell.v1`), never in the URL, so access logs never record it. Only its SHA-256 is stored. Refusals close with 4403 and are audited.
- **Audit/provenance** (`workspace_events`, `entity_type='shell'`). `SHELL_STARTED` records actor, surface, client, node, uid, pid and launcher SHA-256. Also logged: `SHELL_ATTACHED/DETACHED/ATTACH_REFUSED/CANCEL/STOP_REQUESTED/EXITED`, with the reason. Command text is **never** recorded. The persisted transcript tail has markers stripped and goes through `secret_redaction.redact`.

Pre-existing gap, not changed here: `/ws/sessions/{sid}` (Codex/Claude) has no auth check under `AUTH_MODE=required`. The shell WebSocket does not copy that pattern. Fixing the Builder WebSocket is a separate change, because it touches Codex/Claude behavior.

## Privileged operations: explicit opt-in, fail closed

**Policy finding.** No approved restricted sudo broker exists in ProjectFlow or Terminal MCP. Terminal MCP's existing policy treats `sudo`, `ssh`, `passwd`, `mysql` and `psql` panes as sensitive and denies input to them (`core.SENSITIVE_COMMANDS`). Session names containing `root`, `ssh`, `password`, `secret` or `database` are not creatable (`permissions.SENSITIVE_SESSION_WORDS`). **A root shell is therefore not offered and cannot be enabled by configuration.** Native Shell never elevates.

**Per-command alternative** (`app/services/privileged_ops.py`). Every check fails closed:

1. `PROJECTFLOW_PRIVILEGED_OPS=1` (default off; `PRIVILEGED_DISABLED`).
2. `AUTH_MODE=required`, because approval needs two identities (`PRIVILEGED_REQUIRES_AUTH`).
3. `PROJECTFLOW_PRIVILEGED_BROKER`: an absolute path to a regular, non-symlink, root-owned file. Neither the file nor its directory may be writable by group or others (`BROKER_UNSAFE`, `BROKER_NOT_CONFIGURED`).
4. `PROJECTFLOW_PRIVILEGED_CATALOG`: a root-owned JSON file of operation ids, each with an enumerated list of allowed values per parameter. It has no free text and no caller-chosen path. Ids or values naming a shell or an escalation (`sh bash zsh shell su sudo root login passwd visudo sudoers`) are rejected when it loads.
5. `sudo -n -l` must **not** show `(ALL) NOPASSWD: ALL` (`UNRESTRICTED_SUDO_DETECTED`: the gate refuses to operate on an unsafe host policy). `sudo -n -l -- <broker>` must succeed (`BROKER_NOT_PERMITTED`).
6. An ADMIN requests one operation, with a reason of at least 8 characters. A **different** user with OWNER approves (self-approval is refused). The approval lasts `PROJECTFLOW_PRIVILEGED_APPROVAL_TTL` seconds (default 600, capped at 900) and is single use. A compare-and-swap moves the request `APPROVED→EXECUTING`. Only the requester can run it.
7. Preflight runs again before every state change and before execution, so a policy change revokes an approval immediately.
8. Execution is `["sudo","-n","--",broker,op,*values]`, `shell=False`, with a minimal environment and a 120 s timeout. Output is redacted and capped at 8 KiB, and its SHA-256 is audited. Events: `PRIVILEGED_REQUESTED/APPROVED/DENIED/EXPIRED/EXECUTING/EXECUTED/FAILED`.

ProjectFlow never installs, edits or creates a broker, a catalog or a sudoers rule. A broker is the owner's own artifact. For example, a root-owned `/usr/local/libexec/projectflow-priv-broker` re-validates its own allowlist and runs `systemctl restart <unit>`. It would be granted by a single sudoers line limited to that path, never `NOPASSWD: ALL`. **Enabling it on any production host requires separate explicit owner approval. This change does not enable it anywhere.**

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PROJECTFLOW_SHELL_SESSIONS` | unset (off) | `1` enables Native Shell |
| `PROJECTFLOW_SHELL_HOSTED` | unset (off) | `AUTH_MODE=required` only: `1` lets workspace ADMINs start shells. A shell runs as the ProjectFlow service account, so this is the host operator's trust decision. Without it, hosted mode refuses every shell route and every privileged-operation route (`SHELL_HOSTED_DISABLED`). |
| `PROJECTFLOW_SHELL_MAX_SESSIONS` | 4 | live shells per host |
| `PROJECTFLOW_SHELL_MIN_MEM_MB` | 256 | MemAvailable floor |
| `PROJECTFLOW_SHELL_IDLE_TIMEOUT` | 1800 | seconds without I/O |
| `PROJECTFLOW_SHELL_DETACHED_TIMEOUT` | 900 | seconds with no viewer |
| `PROJECTFLOW_SHELL_MAX_LIFETIME` | 28800 | seconds |
| `PROJECTFLOW_NODE_ID` | hostname | node label shown and audited |
| `PROJECTFLOW_PRIVILEGED_OPS` | unset (off) | `1` enables the gate (still needs everything above) |
| `PROJECTFLOW_PRIVILEGED_BROKER` / `_CATALOG` / `_APPROVAL_TTL` | unset / unset / 600 | see above |

### Hardening from the 2026-12-03 audit

- **DNS rebinding (AUTH_MODE=none).** `Origin == Host` alone accepted a page on a rebound name (evil.example → 127.0.0.1), because the browser sends a matching Origin and Host. Every shell route and the WebSocket now also require a loopback Host header (`127.0.0.1`, `::1` or `localhost`, any port), otherwise 403 `HOST_NOT_LOOPBACK`. Reads are included, because the shell page carries the attach token.
- **Ownership (AUTH_MODE=required).** A shell belongs to the actor that started it (`started_by`). Other ADMINs of the organization can see the row, but they get no attach token, cannot attach (4403, audited `SHELL_ATTACH_REFUSED reason=SHELL_NOT_OWNER`) and cannot cancel or stop it (403 `SHELL_NOT_OWNER`). An organization OWNER may stop a runaway shell, but cannot attach.
- **Finished transcripts** are shown only to the starter or an organization OWNER (a closed shell's tail can hold typed or printed secrets).
- **Stop outcome race.** The stop route now waits (bounded, 2 s) for the PTY thread's exit update, so it no longer answers `RUNNING` under load.

## Rollout

1. Merge through PR + CI. With the flags unset the release does nothing new (verified by `test_disabled_by_default_hides_button_and_refuses`).
2. Staging/canary: set `PROJECTFLOW_SHELL_SESSIONS=1` and `PROJECTFLOW_SHELL_MAX_SESSIONS=2` on one loopback-bound instance (or an `AUTH_MODE=required` instance that also sets `PROJECTFLOW_SHELL_HOSTED=1`). Run `scripts/shell_mode_canary.py <checkout> <python> <evidence.json>`: it starts its own isolated instance on 127.0.0.1:18765 (override with `PF_SHELL_CANARY_PORT`), never uses sudo, and only touches processes it started.
3. Dell canary done (22/22, see Evidence). M910: run the same script there as the normal user from an approved session (Terminal MCP Shell session on m910, or `ssh` from Dell), then enable per host.
4. Privileged gate: only after the owner installs and reviews a broker plus catalog, and separately approves enabling it on a named host.

## Rollback

- Fast: unset `PROJECTFLOW_SHELL_SESSIONS` (and `PROJECTFLOW_PRIVILEGED_OPS`) and restart. The routes then refuse and the button disappears. A restart also ends every live shell (SIGHUP), and the next start marks those rows `LOST`.
- Full: revert the merge. The `shell_sessions` and `privileged_requests` tables are additive (`CREATE TABLE IF NOT EXISTS`, outside the numbered migrations). Leaving them in place is harmless; they can be dropped once no audit is needed.

## Evidence (this branch)

- `tests/test_shell_sessions.py` (22) and `tests/test_shell_privileged_auth.py` (21): real bash/PTY, signals and processes. Only "running as root", "low memory" and the sudo runner/ownership check are injected; the real ownership check and catalog parser are tested against real files.
- NEC1 (`rag-PC-VKL24XZG3`, uid 1000) loopback E2E canary at `69fb10b`: 22/22 checks passed. Covered: I/O, exit statuses 0/3/1/130, mobile input frame, cancel, disconnect/reattach, token and Origin refusals, cap-2 → 429, other-node refusal, stop final outcome, background-job cleanup, no shell left behind on server shutdown, restart → `LOST`, attach token absent from the access log. The full audit trail is in the PR.
- Dell (`dell-Latitude-5511`, uid 1000, non-root, no sudo used) loopback E2E canary at `e8ad51a` (branch merged with main `541370f`): 22/22 checks passed on 127.0.0.1:18795 with its own DB/state under the user's home. Exit statuses 0/3/1/130 confirmed over the WebSocket; audit rows recorded.
- After merging main, `/api/tasks/create` requires a V2 task contract (TaskDispatchGate, #110). The shell tests and the canary now use `tests/workspace_contract.py`, the same fixture as other dispatch tests; the gate itself is unchanged.
- Found and fixed through the canary or self-review on this branch: stop now reports the final outcome (a client could briefly read `RUNNING` after the processes were gone); the attach token moved out of the URL/access log; the WebSocket Origin check now applies in hosted mode too.
