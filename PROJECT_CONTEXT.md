## 2026-12-08 (latest): Agentic Factory DEV "New Project Task", P0-P2 local slice (task dt_ea4a60ba643d46a7)

- **Branch** `agent/claude/af-dev-project-dispatch-20261208`, stacked on #151 `afa480f`, worktree `~/worktrees/pf-af-project-dispatch-20261208`.
  - The DEV units (`af-dev-tmux/tmcp/pf`) now run from this worktree.
  - **Rollback:** run the old worktree's `dev.sh update-units` (afa480f).
  - The #150 (`9f769b9`), #151 and TMCP #174 (`03031d1`) heads are unchanged. #151 was NOT restacked onto #150's newer head: it is the owner's lane, and GitHub shows #151 CONFLICTING only on PROJECT_CONTEXT.md.
- **Added:**
  - `app/services/agentic_factory_projects.py`: preview/confirm, RBAC per project, pinned sessions, trusted envelope, read-only receipt contract;
  - routes in `app/main.py` under `/agentic-factory/projects/*`, registered only with the DEV flag;
  - the form and task list in `agentic_factory.html`;
  - `dev.sh register-project | update-units`;
  - `tests/test_agentic_factory_projects.py` (36 tests).
  - Docs: `docs/AGENTIC_FACTORY_DEV.md` § New Project Task.
- **Preserve these invariants:**
  - The request text is data. It goes to a request file and never to the terminal or an argv.
  - Permissions come from the intent profile.
  - The spec is immutable (trigger).
  - One key per confirmed task.
  - An uncertain ACK is resolved only via `bridge.reconcile(key)` without a prompt.
  - A session is reused only with a matching owner/node/agent/project/workspace/intent and tmux identity, and only when idle.
  - The bridge module is untouched. Read-only completion uses the AF contract `AF_DEV_READ_ONLY_RECEIPT_V1`, because the bridge has no commit-less contract.
- **New state:** `runtime/pf/af-projects.db` (0600), `runtime/projects/projectflow-dev-copy` (repo id 1, shallow copy of main `8cf138c`, no remote), `runtime/work/proj/`.
  - No PF schema migration.
  - No production config or credential was touched.
- **Live E2E:**
  - Claude read-only #6 and #14 (session reuse, iPhone emulation), Codex code change #8 (`cb2f8d1`), Claude code change #11 (`33a5183`) and Codex read-only #13 reached DONE.
  - #7, #9 and #10 are honest BLOCKED tasks that led to fixes.
  - All live negative checks pass (see doc).
- **Tests:** a superset of the old 308 scoped files.
  - On afa480f: 372/372.
  - On this head: 408/408, exit 0.
  - `git diff --check` is clean.
- **Blockers / next:**
  - Remote nodes need a separately reviewed scoped `/pf/mcp` inventory/session capability (`REMOTE_DEV_SURFACE_ABSENT`).
  - A real iPhone test needs the admin.
  - There is no cancel contract.
  - The Dell Claude CLI sign-in expires 2026-12-10..13: run `claude auth login`.

## 2026-12-06 (latest): Agentic Factory DEV hardened for daily use (task dt_75495c7cbd63494a, PR #151)

- **Persistent user units**, enabled, linger=yes: `af-dev-tmux` (private tmux server), `af-dev-tmcp` (127.0.0.1:18871 /pf/mcp), `af-dev-pf` (127.0.0.1 + tailnet 100.81.85.120 :18872, `AUTH_MODE=required`). They are written and managed by `scripts/agentic_factory_dev/dev.sh install|status|restart|uninstall|login-link`. State and 0600 secrets live under `~/.local/share/agentic-factory-dev/runtime`.
- **iPhone access** reuses the existing tailnet; nothing new was opened. Sign-in is PF's magic-link, minted by `pf_login_link.py` into a 0600 file. Access logs redact `token=`. Not yet tested on a real iPhone (emulation only).
- **Real agent lane `DEV_REAL_AGENT`.**
  - Claude: acceptEdits plus a git-only Bash allowlist.
  - Codex: `-a never -s workspace-write`, with a separate git dir as the only extra writable root. No sandbox bypass.
  - Prompts are fixed templates. Shell stays a separate fallback lane.
  - Runs are serialized, and the D1 lease is renewed while an agent works. Stable holder and fence v2 are NOT required and stay OFF.
- **Evidence:** Claude task #4 `dt_f6b4b15665694cfb` → `5d3ba45`; Codex task #5 `dt_efa963ab519640a2` → `2835f75`. Each has 1 attributed commit, including after a simulated boot and a replay. Claude task #3 is honestly BLOCKED (approval prompt). Details are in `docs/AGENTIC_FACTORY_DEV.md`.
- **Next:** test on a real iPhone; wire `_launch_via_tmcp` after the #150 stack review.

## 2026-12-06 (latest): Agentic Factory DEV preview running on Dell (task dt_4d16eac64831410d, recovers dt_348828ae405b48c2)

- **Branch** `agent/claude/agentic-factory-dev-20261206`, based on PF #150 head `686befb` (stack #148/#144 + `/pf/mcp` client). Receiver: TMCP #174 head `03031d1` (detached worktree `~/worktrees/tmcp-pf-surface-dev-20261206`). Codex's earlier worktrees `~/worktrees/{pf,tmcp}-dev-preview-dt-348828ae` (clean, local commits 2cc68e5 / 6f2e3e8, unpushed) were left untouched.
- **Added:** `app/services/agentic_factory_dev.py` (DEV driver over the existing `TmcpDispatchBridge` + `pf_surface_turn`), `/agentic-factory` page + JSON + nonce-protected "Run test task" in `app/main.py`, nav item in `base.html`, template `agentic_factory.html`, `scripts/agentic_factory_dev/{dev.sh,tmcp_dev_surface.py}`, tests `tests/test_agentic_factory_dev.py`, doc `docs/AGENTIC_FACTORY_DEV.md` (evidence, start/stop, SSH forward).
- **Flags:** new `PROJECTFLOW_AGENTIC_FACTORY_DEV=1` gates everything (404 + hidden nav otherwise). `PROJECTFLOW_TMCP_BRIDGE`, stable holder and fence v2 remain OFF; `main.py` still injects no bridge into `AutonomousExecutionService`.
- **Running (DEV, user transient units):** `af-dev-tmcp` 127.0.0.1:18871/pf/mcp, `af-dev-pf` 127.0.0.1:18872/agentic-factory. State under `~/.local/share/agentic-factory-dev/runtime` (DB, ledger, repos, 0600 staging token, private tmux socket `af-dev-agentic-factory`). Units do not survive reboot: rerun `dev.sh start`.
- **Mode:** `DEV_SHELL_EXECUTOR` (shell command in a bash pane, no LLM, so no context/usage). Two disposable tasks reached DONE with exact attributed commits and a no-resend same-key re-dispatch (see doc).
- **Tests:** scoped suite 210 passed / 0 failed in the DEV venv. Browser verified via Playwright container.
- **Next:** admin review of the #150 stack, then wire `_launch_via_tmcp`; add a real agent lane with usage reporting.

## 2026-12-04 (latest): bridge fix after Codex review dt_050f969d0b064717 (task dt_d145190a215f4a4f)

- **Fencing.** A local lease re-check cannot fence a distributed send, so the bridge now sends input only with all three of:
  - a fence authority (D1: PF `orchestration_leases.fence_generation`, **not implemented**; the default returns None);
  - receiver-advertised capabilities `pf-fence-v1` + `session-pin-v1` (D2: TMCP receiver work, which **no PR implements**; #154 only pins the session);
  - a receiver acknowledgement of that exact generation.

  Until then every dispatch is BLOCKED before any call. Contracts and acceptance criteria are in PR #137 §5.1.
- **Base.** Lowercase 40-hex, an existing git object, and an ancestor of the task branch head. The new read-only helpers are in `app/services/git_workspace.py`: `commit_exists`, `commit_is_ancestor`, `branch_head`, `commit_trailer_values`.
- **Completion.** Requires TMCP execution evidence plus an identity-matched report (key, task, attempt, tmcp task, branch, worktree) plus a commit that exists, is after base, is on the branch, and is attributed with `ProjectFlow-Dispatch: <key>`. It is never inferred from HEAD. A later HEAD makes the evidence STALE.
- **Tests.** `tests/test_tmcp_dispatch_bridge.py` has 36 tests (disposable git repos). With the harness terminal, B06, git_integration and worktree_manager suites: 77 passed, 0 failed.
- Slice 2 wiring is **not done** (optional; deferred until D1/D2 exist). Real MCP e2e: NOT_RUN.

## 2026-12-04: PF→Terminal MCP dispatch ledger, slice 1 (branch `agent/claude/tmcp-bridge-slice-dt3c-20261204`, task dt_3cb62875007949b8)

- **What.** New module `app/services/tmcp_dispatch_bridge.py` (`DispatchLedger`, `TmcpDispatchBridge`), tested by `tests/test_tmcp_dispatch_bridge.py` (18 tests).
  - It implements the bridge spec from PR #137 §5.
  - It is **not wired**: nothing in `app/` calls it.
- **Flag.** It stays OFF unless constructed with `enabled=True` (`bridge_enabled()` reads `PROJECTFLOW_TMCP_BRIDGE=1` exactly).
  - The ledger lives in its own SQLite file, so there is no PF schema migration.
  - Every dispatch also requires `receiver_pinning=True`, otherwise it returns `FENCING_UNAVAILABLE`. This waits on TMCP #154.
- **Preserve these invariants:**
  - The ledger row is PREPARED before the call.
  - The key is `pf:{task}:{ws}:{attempt}`.
  - Reconcile works by key.
  - A resend happens only after `UNKNOWN_IDEMPOTENCY_KEY`, and only with the same key.
  - A lookup error stays UNCERTAIN.
  - DISPATCH_UNCERTAIN is never resent.
  - The lease is re-checked right before any input is sent.
  - DONE is pinned to the exact HEAD, and STALE is computed live.
  - TMCP BLOCKED/WAITING_INPUT surfaces as BLOCKED.
- **Tests run (Dell, PF venv).** The bridge tests, `test_agent_harness_terminal` and `test_b06_node_routing`: 38 passed.
- **Next.** After #154 lands, do slice 2: wire the bridge into `AutonomousExecutionService._launch` behind the flag, and run an e2e test on a disposable session through a real controller. Retire `TerminalMCPAdapter.dispatch`, which still uses `start`, or port it to supervise.

## 2026-12-03: `/ws/sessions/{sid}` admission (branch `fix/ws-sessions-authz-origin-20261203`, separate from shell PR #130)

- **Bug (on main 541370f):** the agent-session WebSocket accepted every handshake and forwarded stdin and resize to an INTERACTIVE agent PTY. It had no Origin check, no login and no org membership check, so a cross-site page or another org's user could type into an agent.
- **Fix:** `app/services/ws_guard.py` plus `session_ws` in `app/main.py`. Admission runs before anything is subscribed:
  - An Origin, when sent, must equal Host.
  - AUTH_MODE=none with an Origin: the Host must be an IP literal, `localhost`, a single-label name, `*.ts.net`, or listed in **`PROJECTFLOW_WS_ALLOWED_HOSTS`** (comma separated). This blocks DNS rebinding. A tunnel hostname used in none mode must be listed.
  - AUTH_MODE=required: a session cookie or Bearer user who is a member of every org owning the workspace. VIEWER may watch only; MEMBER+ may type or resize. This matches `create_session`'s MEMBER policy, so ownership is not starter-only, unlike shell #130.
  - A refusal sends `{"type":"refused","reason":…}` (shown on the session page), then closes with 1008. It is audited as `workspace_events` `SESSION_WS_REFUSED`, at most once per session and reason per minute.
  - Node scope: only a PTY live in this process is attachable (unchanged).
- **Known limit:** a reverse proxy that rewrites Host while the browser sends the public Origin is refused. Keep the Host intact (Cloudflare tunnels do by default).
- **Tests:** `tests/test_ws_sessions_guard.py`. The six attack cases are RED on main. 46/46 with test_control_plane. Auth suites b01–b07, read isolation, tenant completeness and live terminal routing: 221 passed, 0 failed. Independent review found no bypass; its hostname regression and nits are fixed.

# Project Context

## D1 lease fence generation (2026-12-05, branch `agent/claude/lease-fence-generation-d1-20261205`, task dt_5c6206adf6c24d5d)

- **What:** migration **V44** adds `orchestration_leases.fence_generation INTEGER NOT NULL DEFAULT 0` (additive; legacy rows read 0 = never a fence). In `app/db.py`, `acquire_lease_generation()` bumps it in one `BEGIN IMMEDIATE` transaction on every acquisition (first insert, takeover after expiry, reacquire after release). `renew_lease()` is a CAS on (owner, generation, live) and never changes the generation. `release_lease()` now **expires the row (expires_at=0) instead of deleting it**, so the generation is never reset. `lease_fence()` returns `{authority, generation, holder}` or None. `acquire_lease()` keeps its bool API. In `AutonomousExecutionService`, `supervisor_fence()` is the provider the #138 bridge's `fence_authority` expects; it is **not wired**.
- **Preserve:** all lease readers check `expires_at` (do not reintroduce DELETE). A same-owner acquire while live stays the old no-op (no extension, no new generation). NULL/text/inf/NaN expiries are neither live nor taken over (operator repair), and a corrupt counter is refused. Deleting a row by hand restarts at 1; a D2 receiver then rejects it as FENCE_STALE (fail closed).
- **D2 status (2026-12-05, task dt_8d19120bbb354dd2):** D2 exists as TMCP draft #172 (`a7545457`, stacked on #154, flag `TERMINAL_MCP_PF_FENCE` OFF). It was reviewed, not duplicated: review comment terminal-mcp#172 7431722466 says FIX_REQUIRED before enabling. Findings:
  - F1: the authority is not bound to a principal, so one call with generation 2^63-1 bricks PF;
  - F2: an equal generation from a different holder is admitted;
  - F3: max-seen is not lease validity, so a deposed holder is admitted until the successor reaches that receiver (proposal `pf-fence-v2`: `not_after` plus a D1 takeover grace, a coordinated contract change, NOT done);
  - F4: the linearization point is the claim commit; the send happens after it;
  - F5: Enter-only recovery has no CAS fence.

  The cross-repo contract (#140 + #138 `8a0e3f7` + #172) is 5/5 PASS. It found a #138 bug (a TARGET_HAS_ACTIVE reply adopted the other task's id), fixed in `8a0e3f7`.
- **Not done / blockers:** #172 F1/F2/F5 fixes and the F3 contract decision belong to the #172 owner. TMCP #154 (`session-pin-v1`) is still a draft. The bridge (#138) stays flag OFF and blocks every dispatch until both exist. This PR implements no TMCP change.
- **Tests:** `tests/test_lease_fence_generation.py`. The bridge-integration case is skipped on main (it needs #138) and was run on a combined local tree. See the PR for exact counts.

## #133 PR lifecycle governance (2026-12-04) — read this first for PR/merge/release rules

- Branch `agent/claude/pr-lifecycle-governance-133` (merged; handoff follow-up `agent/claude/governance-133-handoff`), worktree `~/workspace/.worktrees/projectflow-governance-133`, base main `541370f`. Policy context #104 (AUTONOMY_FIRST) and #97 (no second task store / no duplicate dispatch) were read; this adds no dispatcher and does not touch `TaskDecisionService`, `TaskDispatchGate` or Terminal MCP.
- Added `app/services/pr_governance.py` (PR assessment, SQLite ledger with one-open-item-per-PR unique index, leases/attempts/handoffs, review/supersede receipts, task registry, completion gate, release manifest validator), `scripts/pr_governance.py` (only GitHub executor; merge only in policy `merge_scope` with `--match-head-commit`, never `--admin/--auto/force`), `config/governance/policy.json` (ProjectFlow = merge scope; 5 MESFlow repos read-only), `/governance` + `/api/governance/queue` (read-only, single-user only), templates `agent-task-contract.md` / `agent-handoff.md` (+ completion-report rule), `docs/PR_LIFECYCLE_GOVERNANCE.md`, AGENTS.md rule block. Tests `tests/test_pr_governance.py` are in the required fast tier; hosted-mode 404 test in `tests/test_b1_read_isolation.py`.
- MESFlow acceptance fixture `tests/fixtures/governance/mesflow-20261204/` = real read-only `gh pr list` capture 2026-12-04T12:41:38Z (21 open PRs over 5 repos, all branches unprotected), titles/branches/SHAs pseudonymized. Result: 17 actionable, 4 WAIT_DEPENDENCY, 14 aged, 0 auto-mergeable. No MESFlow repo was written.
- PR #134. Independent Codex review of 2e6421a (inline diff; Codex sandbox cannot run shell on Dell) returned CHANGES_REQUESTED with 5 P1s, all fixed in the follow-up commit: required checks must be SUCCESS (not SKIPPED/NEUTRAL); protection re-read before every merge; review receipts must be fetched PR comments naming exact head + `Reviewer:` + `VERDICT:`; post-merge proof only from GitHub (statuses on merge commit or merge tree == tested head tree), envelope receipts ignored; DEPLOY approval/acceptance are fetched comments (`APPROVE DEPLOY <commit>`, `ACCEPTANCE: PASS`) and deployed revision is read from an https readback URL. Known limit: one shared GitHub login (#127) makes comments attested, not authenticated. Second Codex review of 81badc6 confirmed all 5 fixed and raised 2 P1 + 2 P2: approval/acceptance comments now must be on the task's own repo+PR; readback only for policy `readback_hosts` (empty default) and exact JSON `revision`/`commit`; ledger reviews labelled `ATTESTED` (shared-login P1 is an accepted, documented risk, not fixable without per-agent identities). Third review (295d88c) raised one P2 (readback followed redirects); fixed: redirects refused, tested against a real local 302.
- Verified locally (Python 3.14.4, canonical venv, worktree imports confirmed): governance 63 tests + b1 isolation + wayfinder + sidebar = 111 passed; `scripts/ci-test.sh fast` 160 passed; `scripts/preflight.sh` PASS; `git diff --check` clean. Full `scripts/test.sh` was not run locally (it ran in hosted Actions, see below).
- Pre-merge live read-only reconcile (branch code, scratch ledger `~/.local/state/projectflow-governance-133/prerun/`): 56 open PRs over 6 repos, 47 actionable, all unowned; ProjectFlow protection read as `local-ci/verify` strict + enforce_admins; MESFlow unprotected.
- **Merged and runtime-verified (2026-12-04).** PR #134 merged at 15:02Z by `scripts/pr_governance.py reconcile --apply-merge` itself: head `853b16bbfba6c1968940c909f13fde7671a6f07e`, merge commit `f758d8fd0b8f5bdb9d6ca201ae491429b1fd43fc`, `--match-head-commit`, no admin. Gates at that head: `local-ci/verify` SUCCESS, hosted Actions `verify` (full `scripts/test.sh` + smoke) SUCCESS run 47348373273, mergeStateStatus CLEAN, independent Codex review receipts for `84f3e24` and `853b16b` (PR comments 7412453849, 7413552026; 5 review rounds incl. the main-merge delta check, all findings fixed except the accepted shared-login limit #127).
- Live checks from a detached checkout of `f758d8f` (ledger `~/.local/state/projectflow-workspace-manager/governance/ledger.sqlite3`): `task complete` on this task → DONE (post-merge proof `tested-tree-identical`, merge commit on main, review PASS); a DONE claim on open PR #130 (scratch ledger) → FALSE_DONE exit 4; reconcile of all 6 policy repos → #134 item resolved `PR_MERGED`, an immediate second reconcile added 0 items; `/governance` served by the merged code on a temporary local port returned 200 `no-store`, 36 actionable / 36 unowned; `/api/governance/queue` consistent. After #131/#134 moved main, GitHub reported 21 ProjectFlow PRs as conflicting (RESOLVE_CONFLICT); the conflicting files were not analysed.
- Not done / next: no periodic reconcile timer installed and the live `workspace-manager.service` (release worktree `projectflow-qualitygate-release-20261122-strict`) does not serve `/governance` yet — both are deployments needing owner approval (#128 lane). `readback_hosts` is empty, so no DEPLOY task can verify until the owner lists targets. Admin-inbox escalation waits for terminal-mcp #162. Terminal MCP contracts unchanged. A parallel PR-backlog audit session (branch `agent/claude/pr-backlog-audit-20261204`) was told the policy and that #134 was owned here.


## Current remediation snapshot

- Repository: ProjectFlow Workspace Manager. `AGENTS.md`, `PROJECT.yaml`, and `specs/SPEC.yaml` are the contracts. Work follows one agent, one assigned branch/worktree, and PR + CI; no main changes, self-approval, merge, or deployment.
- QA remediation branch: `agent/codex/pfs-ci-harness-remediation-20261201`, based on main `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`; isolated clone `/home/dell/workspace/.worktrees/projectflow-ci-remediation-main-20261201`. Main recheck on 2026-12-02 is unchanged. PR #114/#115/#117 author branches and canonical checkout remain untouched. Draft PR #118 is open; latest pushed SHA `f32ae04b746d3029ba66145199f44953ecc6cba5` passed Actions run `46718954644` (1553 passed, 1 skipped, 9 deselected; preflight and smoke passed).

## CI failure diagnosis and remediation

- Exact prior Actions runs: #114 `46605047334` at `49781a0d9883d4f05135961e9372562cb4159ac1` (1371 passed/191 failed/20 errors/7 skipped); #115 `46605107220` at `0e37fd669e6773e738e57993d7f28eed4ab98810` (1376/193/20/7); #117 `46607712079` at `4e07c9dd004a71fa5b1ac73eaa8459c632829d6d` (1368/202/20/7). All were preflight PASS, `scripts/test.sh` FAIL, smoke skipped. Workflow: public `CI`, one `ubuntu-latest` runner, active; no paid/custom runner or repo visibility change.
- Exact `main` baseline representative test command (Python 3.11.18, no provider auth variables, clean PATH, Docker CLI stubbed to prevent broad Docker cleanup) reproduced 4 failures and 1 setup error among 5 nodes. `PlannerAgentInvoker.invoke()` looked up a genuine `claude` executable before calling an injected fake runner. Downstream “No Requirement Analysis/Architecture Analysis” and HTML JSON parsing errors followed because deterministic fixtures never created their expected work products. The fake tests now explicitly inject a discovery sentinel together with their own runner; a separate regression asserts missing native CLI still fails closed and does not call the runner.
- Native provider cases are visible as `native_acceptance` (9 collected nodeids). `scripts/test.sh` runs deterministic tests and reports the native inventory. `scripts/test-native-acceptance.sh` requires explicit `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1` and a genuine `claude` executable. A previous accidental manual selection ran one real Claude test on a temporary repo and failed scope after adding generated PROJECT_CONTEXT.md; details are below. New pytest collection gate now blocks direct native selection before fixtures unless both the opt-in and Claude executable are present; collection-only inventory remains allowed.
- Resource diagnosis: run `46706521889` ended at 1089 pytest threads, 2 direct children and about 734 MB RSS, starting at 2 threads. Every `create_app()` starts a `CleanupWorker._loop`; many tests did not stop/join those app-owned workers. One-app stop+join returns the worker thread count to baseline. This explains late PTY `ENOMEM`; evidence does not implicate Docker network/IPAM exhaustion. The test-only fix is committed and pushed at `f32ae04`; it tracks workers started per test, stops/joins them in autouse teardown, and includes the worker in `cleanup_test_client()`. Production behavior is unchanged.
- Fake PTY tests had a provider-name mismatch: task workspaces defaulted to Codex while some fixtures registered only Claude. The shared deterministic helper now maps Codex and Claude test sessions to a disposable `bash -c 'echo READY; cat'` PTY. This is not used by native acceptance.
- Golden acceptance tests launched nested pytest with `python3`, which resolved to a system interpreter without pytest on the CI runner. Their temporary PROJECT.yaml and subprocess tests now use the active `sys.executable`.
- `tests/__init__.py` makes local tests imports deterministic; `pyproject.toml` includes both project root and `tests` in pytest `pythonpath`, retaining existing top-level `conftest` imports and `tests.*` imports.

## Verification actually run

Environment: isolated `.venv`, CPython 3.11.18; provider credentials unset; Docker stub in temporary PATH for non-Docker checks.

- Before fix, exact main representative command (five nodeids): exit 1, 4 failed + 1 fixture error.
- Candidate focused fake-provider and harness command: 9 passed, 1 warning, exit 0.
- Candidate representative service group across architecture/spec/test design/planner/review/release/B2/incidents/productization/execution waves: 277 passed, 4 failed, 5 deselected (native marker), exit 1 in 462.75s. All four were deterministic launcher harness mismatches: two fix-loop builders used default Codex without a fake launcher; two wave tests registered Claude while workspaces used Codex.
- Re-ran those exact four failed nodeids after correcting the harness: 4 passed, 1 warning, exit 0 in 8.83s.
- Candidate resource group (`test_workspace_detail_ux.py`, workflow launch regression, worktree autonomous launch and prompt isolation): 13 passed, 1 warning, exit 0 in 65.86s.
- Candidate golden acceptance tests: 2 passed, 2 warnings, exit 0 in 20.52s. Candidate workflow-engine legacy launch node: 1 passed within a combined run whose two golden tests initially exposed a template-format placeholder error; that placeholder was corrected and both golden tests then passed.
- Native inventory: `pytest --collect-only -q -m native_acceptance` collected 9; exit 0. Native gate negative check exited 2 as intended.
- Actions run #118 `46681672804` on exact SHA `54f8dbcf6adbfa4e43792a9de67cb920c9066157` completed failure: preflight PASS; deterministic suite 1551 passed, 1 failed, 1 skipped, 9 deselected, 7 errors; smoke skipped. The 1 failed node was pre-existing `tests/test_baseline_reproduction_duplicate_click.py::test_concurrent_reproduce_clicks_never_race_the_same_probe_worktree`; its 200ms stagger allowed the real synthetic pytest command to finish (~185ms) before click two, so the test asserted de-duplication after completion although service contract guards in-flight runs. Main baseline exact SHA focused node passed once using a temporary import shim needed because that base lacks `tests/__init__.py`; candidate pre-fix passed 5/5 focused iterations. The earlier Git 2.56.1 wording failure and seven DB-fixture teardown errors were fixed and did not recur in this run. Commit `4316ffb` replaces the 200ms sleep with an event barrier around the real runner; the real Git probe and runner execute, while request two arrives during RUNNING. Updated node passed 6/6 consecutive focused runs (1 direct + 5 repeats), exit 0. Exact-head run `46699374192` passed this test but failed 10 late PTY tests with `Errno 12 Cannot allocate memory` and one downstream missing-prompt assertion. Those same resource-class failures appeared in #117 CI; local exact 13-node subset passes. Added `tests/pfs_resource_diagnostics.py` to log pytest RSS/peak RSS, threads, child count and readable cgroup memory/PID counters. Diagnostic CI confirmed threads grew monotonically to 1089. Local lifecycle fix is now in the working tree. Regression was observed RED (client close left `_loop` alive) and GREEN after `cleanup_test_client()` stopped/joined the app worker. Command `.venv/bin/pytest -p tests.pfs_resource_diagnostics -q tests/test_test_harness.py tests/test_b01_authn.py`: 28 passed, 1 warning, exit 0; resource snapshots threads=2 at start and finish. `.venv/bin/python -m py_compile tests/conftest.py tests/pfs_test_helpers.py tests/test_test_harness.py` and `git diff --check` passed.

## Current PR/runtime gates and next actions

- Live repository was rechecked public, default branch `main`, Actions enabled, workflow `CI` active; latest main observed at `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`. No paid runners, budget changes, branch-protection edits, or other repos' Actions settings.
- #114 exact prior failed run: https://github.com/hungtranbkit/projectflow-workspace-manager/actions/runs/46605047334 ; #115: https://github.com/hungtranbkit/projectflow-workspace-manager/actions/runs/46605107220 ; #117: https://github.com/hungtranbkit/projectflow-workspace-manager/actions/runs/46607712079 .
- PR #118 is the separate draft PR from this assigned branch. Commit and push the local worker lifecycle fix, then inspect one exact-head standard CI run. Do not rerun the three author branches or merge around checks.
- Final exact-head receipts are posted on #114/#115/#117/#118. Obtain an independent reviewer (owner will provide identity); do not self-approve. No merge/deploy or production flag changes.
- Native Codex canary: CLI `0.171.0` selected `fix-blocker` v1.0.0 in synthetic repo head `71977dee93e51448c3e0e02d157b1b62d1cb33ac`, skill digest `a2b84c6bce242d9332c860e73cd6b997ce5d0ae5e1d358d2ed84c55389023def`. Both `read-only` and scoped `workspace-write` Codex command attempts exited 159 before even `pwd`, so the synthetic fixture did not run. This is not native skill success or test evidence; do not bypass the sandbox. A manually selected native-acceptance regression did invoke genuine Claude on a synthetic repository; see the latest Dell verification below. The requested native Codex skill invocation remains unverified.
- ProjectFlow #114/#115 skill behavior, Codex CLI native acceptance, platform-specific browser/device checks, independent review, merge and deployment remain unverified. Owner review comment `6144247173` recorded a P1 direct-pytest native gate gap; the local uncommitted fix adds a collection-time authorization/CLI gate plus safe subprocess regressions. Exact-head focused/full verification is pending. Preserve the existing QA clones, checkpoint, and unrelated blockers.


## Latest Dell focused verification (2026-12-02)

- The native-marked `tests/test_worktree_manager_real.py::test_real_worktree_isolation_fixture_end_to_end` was accidentally included in a manually selected local group; `scripts/test.sh` excludes it with `-m 'not native_acceptance'`. Dell has a real Claude CLI, so this test launched genuine Claude against a temporary repository/worktree. It changed `calc.py` correctly but also committed `PROJECT_CONTEXT.md`, failing the scope assertion (`SCOPE_VIOLATION`, changed `PROJECT_CONTEXT.md` and `calc.py`, declared scope `calc.py`). The canonical checkout remained untouched; the fixture cleanup ran. Do not treat this as deterministic CI failure or rerun without explicit native acceptance authorization.
- That manually selected group finished 16 passed, 1 failed (native acceptance), exit 1; worker cleanup left pytest at 2 threads. One separate command with a nonexistent test path exited 4 before collection. No Docker/global cleanup was performed. The earlier direct pytest selection occurred before a collection-level authorization gate existed; #118 review finding 6144247173 now tracks that gap.
- Deterministic rerun with `-m 'not native_acceptance'` passed 16 tests, 1 warning, exit 0; resource snapshots were threads=2 at start and finish, direct_children=0 at finish. Final exact-head CI: run `46718954644`, job `142898751067`, SHA `f32ae04b746d3029ba66145199f44953ecc6cba5`, SUCCESS. `scripts/test.sh`: 1553 passed, 1 skipped, 9 deselected, 3 warnings, 2399.93s; `scripts/smoke.sh`: 1 passed. Resource snapshots at calls 200–1500 stayed at 2–5 threads; final 3 threads / 3 direct children / ~323 MB RSS. Native inventory listed nine tests, collected but not executed. Final run evidence was posted to #114/#115/#117/#118. The worker lifecycle commit is pushed and remains the green PR #118 head; PR stays draft with blank review decision and no review requests.
- Next: independent reviewer and native Codex skill execution/browser acceptance remain external/blocked gates. Do not merge/deploy until these and applicable review are complete. PFS tracker update is committed locally in its documentation worktree; no other PR head or canonical checkout was changed.

## #118 direct native-selection gate follow-up (2026-12-02)

- Assigned isolated branch only: `agent/codex/pfs-ci-harness-remediation-20261201`; local base snapshot `2e788517fb4e98c0b243c14d81a3eafd16880415` is ahead of published `f32ae04b746d3029ba66145199f44953ecc6cba5` by a local handoff commit. Main observed `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`; no other branch was changed.
- In progress: `tests/conftest.py` blocks selected native acceptance at pytest collection unless `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1` and `claude` is discoverable; `--collect-only` remains available for inventory. `tests/test_test_harness.py` adds subprocess regressions proving no fixture runs without opt-in or CLI and a safe synthetic opt-in fixture. The positive test uses a temporary discovery shim that fails and records invocation; it proves only the guard boundary and never calls a provider. `tests/pfs_test_helpers.py` now rechecks manager ownership, live DB state, session openness, and process-group leader before SIGKILL escalation. A race regression confirms a closed/de-registered PTY is never signaled. `docs/testing.md` documents both distinctions.
- Verification: corrected focused harness + B01 AuthN selection with `-m 'not native_acceptance'` passed 34 tests, 1 warning, exit 0; resource diagnostics ended at 2 threads and 0 direct children. Stable native inventory is 9 nodeids / 1566 total collected (`--collect-only` only); gate script without opt-in returned BLOCKED, exit 2. Exact-head CI run `46805176352`, job `143201266009`, passed on `72ed3d4389d88563f460e0c3b70e442a5ab281c1`: preflight PASS; deterministic suite 1559 passed / 1 skipped / 9 deselected in 2372.31s; smoke 1 passed. Resource telemetry stayed at 2–5 threads and ended at 3 threads / 2 direct children / ~315 MB RSS; no memory failure. The earlier `46804508392` run on `32632fe7375cd91b6d26a3cfd96fda0464deff5b` failed before test calls (exit 4) because pytest applied `-m` after the first hook; the post-selection fix is in the green candidate. Review response is at issue comment `7334260473`. Handoff messages were confirmed to master release (correlation `21dfa449954442f485dfe45ca666da36`) and NEC native/browser (correlation `e5c9d0c77f554f50ae4addbd8a11a6f5`). No provider acceptance was run. Remaining gates: distinct independent reviewer, actual native Codex/browser receipts from the NEC lane, integration candidate pin/checks, and ordinary protected merge/deploy authorization.
- Final PR head `6fbe84e0479d40daa8623580b2a4c12da736d7d7` adds only this handoff receipt. Exact-head run `46810204975`, job `143218230126`, also passed: preflight PASS; 1559 passed / 1 skipped / 9 deselected in 2433.78s; smoke 1 passed. Resource snapshots ended at 3 threads / 4 direct children / ~317 MB RSS without allocation failure. Both required check contexts were SUCCESS at readback. PR #118 is open and ready for review, mergeable, with no recorded review decision or review requests. PR body/comment contain the receipts. These latest handoff lines are local and uncommitted so the exact verified PR head remains unchanged while independent review and canary lanes proceed.
- Next: complete focused gate tests after discovery-shim update, inspect and commit only these assigned-branch changes, push fast-forward, run one deterministic exact-head public CI, update #118 with receipts, and coordinate the fix with the master integration lane. Keep draft/review state governed by independent review; no merge or deployment without required review and checks.

## #118 P0 reaped-PTY escalation review follow-up (2026-12-02)

- Ownership recheck: this task uses the assigned #118 worktree `/home/dell/workspace/.worktrees/projectflow-ci-remediation-main-20261201`, branch `agent/codex/pfs-ci-harness-remediation-20261201`, at verified remote head `6fbe84e0479d40daa8623580b2a4c12da736d7d7`. Main remained `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`. The pre-existing dirty context handoff was preserved and appended; no other worktree/branch was modified.
- Reviewer comment `7336055349` identified a real race in `tests/pfs_test_helpers.py`: `_finish()` can reap the child before publishing `closed`/removing `_live`, so checking manager/DB state and `getpgid(pid)==pid` cannot establish process-group identity after PID reuse. This supersedes the preceding note that ownership/PGID checks made SIGKILL fallback safe.
- Replaced the test-only raw SIGKILL/getpgid escalation with the canonical `manager.stop()` followed by one bounded reader-thread join. If the PTY remains alive, teardown raises a bounded diagnostic and explicitly refuses PID/process-group escalation. Native acceptance selection/gating is unchanged. `docs/testing.md` now matches this policy.
- Added regression `test_pty_cleanup_never_signals_recycled_pid_after_leader_reap`: simulates waitpid/reap before lifecycle publication, a recycled process group with the same numeric leader, and asserts neither `os.getpgid` nor `os.killpg` is called. TDD RED observed: the prior implementation called `getpgid(12345)` and failed the no-call assertion. GREEN: race regression + real test-owned PTY cleanup passed 2/2; focused harness+B01 AuthN command passed 34 tests, 1 warning, exit 0, diagnostics ended at 2 threads and 0 direct children.
- At this snapshot the P0 patch, docs correction, and context append are local/uncommitted; the existing PR head remains `6fbe84e`. Next: syntax/diff verification; check remote branch is still at that head; commit/push fast-forward on this assigned branch; run focused verification and one exact-head CI; post receipts to #118 and #75/#119; arrange independent formal re-review. Do not merge/deploy absent ordinary review/check gates. The owner’s #75/#119 lane must integrate only after #118 is accepted.


# ProjectFlow Workspace Manager handoff

## 2026-12-01 — Skills Center tenant-read review (follow-up to draft PR #115)

- Work is isolated at `/home/dell/workspace/.worktrees/projectflow-actions-pr115-20261201`, branch `agent/codex/pf-skills-center-read-isolation-20261201`, based on exact PR #115 head `0e37fd669e6773e738e57993d7f28eed4ab98810`. Canonical checkout `main` remains untouched; its pre-existing dirty `PROJECT.yaml` and downloaded package files were preserved.
- The source `/.github/workflows/ci.yml` remains the existing single `ubuntu-latest` standard runner (`checkout`, Python 3.11, test install, preflight, pytest, smoke). Live repo visibility is PUBLIC. Only `CI` was re-enabled; `pages-build-deployment` and other repo settings were not changed. GitHub reports standard hosted runner usage is free for public repositories. Exact readback: `CI active`, workflow id `344347730`.
- On 2026-12-01, the existing open PRs were safely close/reopened to trigger the workflow's supported `pull_request.reopened` event. Neither PR had a review, review request, assignee, or label; repo webhooks list was empty. Run `46605047334` targets exact PR #114 head `49781a0d9883d4f05135961e9372562cb4159ac1`; run `46605107220` targets exact draft PR #115 head `0e37fd669e6773e738e57993d7f28eed4ab98810`. Both passed preflight and remain in `scripts/test.sh`; no conclusion or logs are available yet. Do not mistake local status context for GitHub Actions evidence.
- PR #114 focused verification: `python scripts/build_agent_skills_plugin.py --check` -> `projectflow-ops 1.0.0: 5 skills validated`; `python -m pytest -q -o addopts='' tests/test_agent_skills_plugin.py tests/test_agent_skill_routing.py tests/test_prompt_delivery.py` -> **35 passed**, exit 0. This covers portable packaging, provider/routing behavior, flag-off default, symlink rejection, and fake-CLI prompt delivery.
- PR #115 focused tests on Python 3.14.4: `tests/test_agent_skill_center.py tests/test_agent_skills_plugin.py tests/test_agent_skill_routing.py tests/test_prompt_delivery.py tests/test_b1_read_isolation.py` -> **58 passed**, exit 0 (216 deprecation warnings). A route audit initially failed because the new `GET /skills` aggregate list was not classified in `KNOWN_LIST_ROUTES`. The scoped receipts function already filters visible repository ids before the limit; the follow-up branch adds `/skills` to the list-route allowlist and adds a two-organization test with hash-valid receipts proving each user sees only their own repository's receipt and anonymous access redirects to login. The new tenant test passed RED/green with the audit correction.
- Local browser limitation: the project's Playwright Chromium UI suite failed before page navigation because headless Chromium's GPU process crashed (`GPU process isn't usable`); a second launch with GPU disabled also crashed. Dell Browser Harness timed out on its shared daemon and the registered DevTools tab call stalled. No app-specific browser failure was observed and no desktop/mobile browser PASS is claimed. Do not touch unrelated tabs or restart the shared browser daemon; retry via a healthy isolated browser/runner.
- The installed Codex CLI reports `codex-cli 0.171.0`; `codex exec --help` confirms `--sandbox read-only`. Synthetic command `codex exec --ephemeral --sandbox read-only -C <PR115 isolated clone> 'Reply exactly: READ_ONLY_CANARY_OK'` returned exactly `READ_ONLY_CANARY_OK`. This was a local Dell CLI run with no file or production actions. Fleet readback reported `dell-linux` online/healthy with 13 sessions; no task was dispatched into an existing session.
- Current branch `agent/codex/pf-skills-center-read-isolation-20261201` is at `2779061466d412c08a60eeb0bcc040574558693b`; test-only change, no product route, pilot flag, production config, Docker resource, or unrelated worktree changed. Draft stacked PR #117 targets PR #115's source branch; exact head `2779061` has CI run `46606880796` in progress. At last read, all three exact-head Actions jobs had passed setup/install/preflight and remained in `scripts/test.sh`, with no conclusion: #114 run `46605047334`, #115 run `46605107220`, #117 run `46606880796`. PR #115 and #117 remain drafts/open as appropriate. Next: re-read these exact-head CI results and logs; obtain the promised independent reviewer; repeat browser desktop/mobile QA on a healthy isolated browser. Keep no global skill flag or production change. No merge or deployment authorized before required checks and independent review pass.


# ProjectFlow Project Context

## Latest handoff — B18 advisory prompt bounds, 2026-11-28

- Exact PR #92 source was `15a94f48d37fdde4b0c5adebd488baefaa0f2439` on base `cbeaffe417765f2778eeb9ad96cd0db21a9acb69`. One real bounded Claude advisory call on that source returned `AI_PROPOSAL_INVALID`; deterministic `VERIFY` remained in force. This is not an accepted model receipt and does not complete B18.
- Candidate fix in `app/services/recovery_decision_service.py` now includes exact validator-allowed `owner` and `target` values in the advisory prompt, while omitting redacted owner values. Validation remains unchanged. `tests/test_recovery_model_policy.py::test_advisory_prompt_discloses_exact_validator_owner_and_target_values` locks this behavior.
- Candidate verification on an isolated checkout: focused B18/policy tests 38 passed, exit 0; preflight PASS, build PASS, smoke 1 passed, `git diff --check` PASS. These are local candidate results only. No new provider call, CI, review, merge or deployment was performed. Production deployment remains disabled.
- Next: publish the scoped candidate only through the existing PR #92 branch if its head and exclusive ownership still match; then require exact-head CI and independent review. A valid real advisory receipt is still outstanding; do not infer it from the prompt test.

## Latest handoff — existing PR #92, 2026-11-27

- Work only in the existing PR `https://github.com/hungtranbkit/projectflow-workspace-manager/pull/92`, branch `agent/codex/orch-std-20261123-release`, base `cbeaffe417765f2778eeb9ad96cd0db21a9acb69`. The existing exact-PR checkout is `/home/dell/.local/state/projectflow-workspace-manager/qa/ORCH-STD-20261123/sidebar-ci-exact-2ul9qtq4/repo`; before B20 edits it was clean at `15e8fed50f2058b8d976f74bd7ec618a7cd867fa`. `local-ci/verify` on that head was verified success (122 tests). B20 base source/test commit is `d73743490ba48ae4f5fce38843b860fcd1551c16`; the actual-merge-gate correction is commit `5b160b06f27517e186ccb6efa5e9e02280bf3285`, normally fast-forward pushed to PR #92. The native owner session reports a busy footer because this is the active continuation; there is no separate dispatch/task ID or competing process in the PR checkout. Preserve one writer and use normal fast-forward only.
- B17/B18 were already integrated at `76aaa6cd6a2cc89c0abd58a0b00a41f419a19e19`; do not reimplement. B17 requires nonempty scheduled owner and finite future expiry while retaining manual `None`. B18 revalidates proposals and requires matching provider/model/requested-effort/tool-less receipt; deterministic VERIFY fallback remains authoritative.
- B20 packet at `~/.local/state/projectflow-workspace-manager/qa/ORCH-STD-20261123/b20-macbook-handoff-20261127/` was delivered from MacBook through the authorized node-agent path. Delivery receipt SHA256 `3a0d467536d987028b90239f1cb49cd52526933a540901f6be5f5c6df11c5fd0`; individual patch/test/receipt hashes matched. Patch source blob `4627c162e307b78e5fc2623b215c853d2b9d430b` matches the autonomous-service blob at the packet's original `b49a217` head, and `git apply --check` succeeded on current PR source with B17 retained. B20 classifies documented terminal blocker outcomes as observations, skips the blocked Change during unrelated DAG tick, and permits independent ready work. Added `CI_FAIL` contract coverage and quiescence/session-count assertion.
- B20 regression is `tests/test_b20_actual_db_starvation.py`; it uses a real merge-record CI_FAIL gate and tests ownerless/unknown/running/backoff/retry-exhausted/CI-failure cases, independent tasks, blocked dependency descendants, and no extra sessions after repeated ticks. CI_FAIL is injected at the reconcile result seam because current `reconcile_change()` does not itself emit that outcome; the actual TaskDecision merge gate is still asserted against SQLite state.
- Verification after B20: focused suites **288 passed, exit 0, 248.14s**; B20 + supervisor slice **12 passed, exit 0**; isolated CleanupWorker callback canary **2 passed, exit 0**, including one actual local shell marker start and exhausted-budget blocker/UI 200. `scripts/preflight.sh`, `scripts/build.sh`, `scripts/smoke.sh` passed (smoke 1 passed). Full `scripts/test.sh` with required import path failed to complete: `PYTHONPATH=.` first produced 11 collection import errors; with `PYTHONPATH=.:tests`, `timeout 900s` exited 124 at about 47% while many tests outside ORCH had failed. Its JUnit path was overwritten by a nested pytest process, so it is not a suite report. No full-suite pass or baseline classification is claimed.
- One authorized B18 real `RecoveryDecisionService.advise()` invocation ran against a disposable SQLite DB with one Claude candidate, requested `claude-opus-5-5/high`, one attempt and a $0.10 cap. Incident `f3c8c66ac871ffe8a5d05ad936e5a9d4f139fa712f77586ca25b64b11de2ebcb`; the CLI returned `PlannerAgentError`, no valid receipt/model/tool attestation was accepted, and service returned deterministic `VERIFY`. No action ran; do not retry this incident blindly. Effective model, effort, tool-use proof and usage remain UNKNOWN. Sanitized receipt is in the private B20 evidence directory, not raw output.
- Private evidence files are under `/home/dell/.local/state/projectflow-workspace-manager/qa/ORCH-STD-20261123/b20-macbook-handoff-20261127/integrated-pr92-20261127/` (mode 0700 directory / 0600 files). No production service, DB, credentials, Docker, or GitHub workflow was changed.
- After the B20 correction, exact PR head `5b160b06f27517e186ccb6efa5e9e02280bf3285` is open on base `cbeaffe417765f2778eeb9ad96cd0db21a9acb69`; at 2026-11-27T05:26:59Z its combined status and PR workflow lists were empty and independent review list was empty. Prior success on `0c773f7` does not transfer; B18 accepted provider receipt is absent; full test suite did not pass. No merge/deploy. `PROJECT.yaml` production deployment remains disabled.

## Architecture constraints

- Keep `TaskDecisionService`, `SpecGate`, existing task/session/evidence tables and independent Review/QA/CI/merge/deploy gates authoritative. The recovery advisor is bounded and advisory only. No duplicate status store, scheduler, retry loop, or second writer.
- Supervisor fencing and retry caps are safety boundaries. Preserve strict auth, task/spec contract and existing V2 dispatch behavior. Production remains untouched under this task.

## Next actions

1. Obtain genuine exact-head `local-ci/verify` and independent review for `5b160b0`; do not treat old-head success as current.
2. Resolve the repository’s required full-suite gate with bounded evidence; the earlier 900-second attempt timed out and is not green.
3. Keep B18 blocked after its one failed provider call; no retry, merge, or production release without fresh authorization and all independent gates.
