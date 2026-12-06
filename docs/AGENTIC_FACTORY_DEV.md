# Agentic Factory DEV (Dell, private access only)

Tasks: `dt_4d16eac64831410d` (first preview, which recovered `dt_348828ae405b48c2`) and
`dt_75495c7cbd63494a` (daily-use hardening: iPhone access, boot persistence, real Claude/Codex lane).

**DEV only.** Nothing here is merged or deployed. No production service was restarted, no Dell reboot
was done, and no public exposure was added.

## Units (persistent systemd user units, enabled; linger already = yes)

### `af-dev-tmux`
- **What:** the private tmux server on socket `af-dev-agentic-factory`. It owns the agent sessions, so they survive a restart of `af-dev-pf`.
- **Listens:** none.
- **Source:** `/usr/bin/tmux`.

### `af-dev-tmcp`
- **What:** the TMCP `/pf/mcp` DEV receiver.
- **Listens:** `127.0.0.1:18871` only. It is never exposed.
- **Source:** TMCP #174 head `03031d17c0daf7123edb696dbd594e2d908599d6`, worktree `~/worktrees/tmcp-pf-surface-dev-20261206`, started by `tmcp_dev_surface.py`.

### `af-dev-pf`
- **What:** the ProjectFlow DEV dashboard, with `AUTH_MODE=required`.
- **Listens:** `127.0.0.1:18872`, plus the tailnet IP `100.81.85.120:18872`.
- **Source:** this branch, `pf_dev_serve.py`, and the DEV venv `~/.local/share/agentic-factory-dev/pf-venv`.

### Unit behaviour
- **Ordering:** `af-dev-tmcp` and `af-dev-pf` Require/After `af-dev-tmux`; `af-dev-pf` Wants/After `af-dev-tmcp`.
- **Restart:** every unit has `Restart=on-failure`.
- **Health gate:** an `ExecStartPost` probe on the receiver and on `/auth/login`. A failed probe fails the start, so systemd retries.
- **Install:** all units are `WantedBy=default.target`.

## Access from the iPhone (least change: the existing tailnet)
- The iPhone `iphone-13-pro-max` (100.81.106.44) is already on the same tailnet as Dell (100.81.85.120). Nothing new was granted.
  - No `tailscale serve` or funnel.
  - No tunnel or Access/firewall change.
  - No 0.0.0.0 bind.
- URL: **`http://100.81.85.120:18872/agentic-factory`**. Plain HTTP inside WireGuard. The cookie is HttpOnly and SameSite=Lax; it is not `Secure`, because the page is served without TLS.
- **Sign-in** uses PF's own magic-link mechanism; there is no auth bypass.
  1. Run `scripts/agentic_factory_dev/dev.sh login-link`.
  2. The link is written **only** to `~/.local/share/agentic-factory-dev/runtime/secrets/login-link.url` (0600, single use, 15 min).
  3. Open it on the iPhone and press confirm. That confirm is a POST that needs the session's CSRF token.
  4. The session then lasts 30 days.
- **Sign-in links never reach the journal.** In DEV the link email is suppressed, and `?token=`, `nonce=` and `csrf_token=` are redacted from access logs.
  - Before the redaction filter existed, 7 tokens did appear in the journal. All of them were already consumed, so all are dead.
- **Server-side guards:**
  - The extra bind must be a 100.64.0.0/10 address that this host owns.
  - `AUTH_MODE` must be `required`.
  - Ports 8765–8768 are refused.
- **What was verified:**
  - From HP over the tailnet: `/agentic-factory` gives 303 to `/auth/login`, `.json` gives 401, and 18871 is unreachable.
  - Playwright Chromium, desktop at 1400×1000 and **iPhone 13 Pro Max emulation** at 428×746: sign-in → dashboard works, and a POST with a wrong CSRF token gets 403. There is no horizontal overflow (`scrollWidth` = viewport).
- **Not verified on a real iPhone.** That needs the admin to open the URL on the phone.

## Execution lanes (all go through the same bridge: `TmcpDispatchBridge` → `pf_surface_turn` → `/pf/mcp` with a scoped bearer)

### `DEV_REAL_AGENT`, `claude`
- **Session:** `claude --permission-mode acceptEdits --allowedTools "Bash(git add:*)" "Bash(git commit:*)" "Bash(git rev-parse:*)" "Bash(git status:*)"`
- **Sandbox / permissions:** edits are limited to cwd. Bash is git-only. Anything else stops at Claude's own approval prompt, which shows as **BLOCKED / WAITING_INPUT**; nothing approves it automatically.

### `DEV_REAL_AGENT`, `codex`
- **Session:** `codex -a never -s workspace-write -c check_for_update_on_startup=false -c sandbox_workspace_write.writable_roots=[<gitdir>]`
- **Sandbox / permissions:** the sandbox stays **ON**; there is no bypass. The repo uses `--separate-git-dir`, because Codex keeps `<repo>/.git` read-only, and only that git dir is added as a writable root.

### `DEV_SHELL_EXECUTOR`, shell fallback
- **Session:** a bash pane.
- **Sandbox / permissions:** a fixed shell command; this is the original lane, kept separate.

### Rules shared by every lane
- **Prompts are fixed templates.** Ids, keys and paths are generated; no operator text reaches the agent.
- **No fake DONE.** The literal completion marker never appears in a prompt, so an echoed prompt cannot be read as a completion. DONE needs TMCP DONE plus a matching report plus a commit that exists, comes after the base, is on the branch and carries the `ProjectFlow-Dispatch: <key>` trailer.
- **Folder trust.** For a repo it has just created under the DEV work root, the driver answers that repo's folder-trust prompt and nothing else.
- **Context/usage** is shown only when the agent's own status line printed it. Claude shows context and 5h usage used; Codex shows 5h left. Otherwise the page says "not observed".
- **One run at a time.** The D1 lease `projectflow-supervisor` is acquired, renewed every 30 s while an agent works, and then released, so a later run cannot supersede an agent that is still working.
- **Cancel** is not offered, because `/pf/mcp` has no cancel contract.
- **Reconcile** re-runs the same key through the bridge: reconcile or observe only, never a blind resend.

### Fencing (checked with the #150 stack)
- These real agents need **neither** `PROJECTFLOW_SUPERVISOR_STABLE_HOLDER` **nor** fence v2. They use the receiver's pf-fence-v1 plus a held, renewed D1 lease.
- All Harness flags stay OFF: `PROJECTFLOW_TMCP_BRIDGE`, the stable holder, and fence v2.
- No fencing or auth was weakened.

## Commands / rollback
```sh
scripts/agentic_factory_dev/dev.sh install      # first time: secrets (0600), DEV admin user, write+enable units, start
scripts/agentic_factory_dev/dev.sh status       # enabled/active + linger + URLs
scripts/agentic_factory_dev/dev.sh restart|stop|start|logs 100
scripts/agentic_factory_dev/dev.sh login-link   # one-time sign-in link -> secrets/login-link.url (0600)
scripts/agentic_factory_dev/dev.sh uninstall    # rollback: disable+remove the 3 units; state kept
```
- **Full rollback:** run `uninstall`, then delete `~/.local/share/agentic-factory-dev`.
- **Local alternative:** `ssh -N -L 18872:127.0.0.1:18872 dell@<dell>`, then open `http://127.0.0.1:18872/agentic-factory`.

## Evidence (2026-12-06)

### Real agent tasks

**Claude, task #4**
- Key `pf:4:4:0`, TMCP task `dt_f6b4b15665694cfb`.
- Base `a9de453cbcc804a7fd6ae32f50d302a466252a4d` → commit `5d3ba455733d6c3caadf1c4b06eba1996e0d6c39`.
- Author `af-dev-claude`; one file, `af_test_4.txt`.
- Observed: context 9%, 5h usage 14%.

**Codex, task #5**
- Key `pf:5:5:0`, TMCP task `dt_efa963ab519640a2`.
- Base `4098166857db0d8c5ffd0b55edfb5f95bb89b649` → commit `2835f75d3b01221dce7311cf4c4c08f8fa2858c5`.
- Author `af-dev-codex`; one file, `af_test_5.txt`.
- Observed: 5h left 26%.

Both tasks:
- The same-key re-dispatch answered DONE with `reconciled=false`.
- After a simulated boot, a replay through the Reconcile button again answered DONE with no resend.
- The attributed commit count stayed at **1**.

### Claude task #3 (honest blocker)
- Claude combined commands with shell redirection, which is not allowlisted, so it waited at its own approval prompt. The dashboard showed **BLOCKED / WAITING_INPUT (`SESSION_INPUT`)**.
- The prompt was then tightened: use the file tool, and run each git command on its own.
- Task #3 was left BLOCKED and was not approved.

### Shell tasks
- Tasks #1 and #2 are from the earlier task and are preserved.

### Lifecycle (`evidence/lifecycle.log`)
- `dev.sh restart` worked, and the agent sessions survived it.
- `kill -9` of the PF main process: systemd restarted it (`NRestarts=1`).
- Simulated boot: all 3 units were stopped, then `systemctl --user start default.target` brought all 3 back active.
  - The DB, ledger, evidence and token were retained.
  - The tmux sessions were gone, as they would be after a real boot.

### Tests
- `tests/test_agentic_factory_dev.py`: 22 passed.
- Regression: see the PR handoff for counts.

## Limitations / next
- Not tested on a real iPhone. Sign-in uses a CLI-minted link, because there is no SMTP in DEV.
- `_launch_via_tmcp` (the Builder path in `app/main.py`) is still not wired. That needs admin review of the #150 stack.
- The units run code from the worktree paths above, so keep those worktrees. Upgrade with `git pull` in the worktree, then `dev.sh restart`.
- Agent quota: when a 5h limit runs out, the agent session stops and the task shows BLOCKED or not-ready. The UI keeps working.
