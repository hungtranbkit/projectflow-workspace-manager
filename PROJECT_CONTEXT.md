## 2026-12-15: parallel closure, lane A (task dt_ea53628c14ac4d64, Dell session `pf-fast-147-handoff-claude-20261212`). No deploy.

- **Lanes:** lane A (this session) is the only merge/close point on main, via `scripts/pr_governance.py reconcile --apply-merge`. Lane B (dt_1d83d6820b11471b, session `pf-owner-driven-v1-claude-20261209`) owns bridge/fence/Agentic Factory #137/#138/#140/#141/#143/#144/#145/#148/#150/#151/#153.
  - Lane B hands off by PR comment with exact head SHA, tree SHA, local-ci/verify on that head, dependency order, a non-claude-family reviewer, and receipt sha256.
  - Lane A then re-checks main and head, records the review in the ledger, and merges. Each merged lane B PR has such a handoff comment (IDs below).
- **Baseline (delta only):** main ad384dba, 39 open / 29 draft. No head changed since phase 2, so phase-2 hold reasons stand unchanged.
- **Tree-level parity**, new check: `git merge-tree --write-tree main head`, then compare the result to main's tree, for all 28 lane-A PRs.
  - No PR yields main's tree. 18 conflict, and 10 merge cleanly but change 1–24 files.
  - With git cherry (phase 2) also negative, **0 closures are provable.**
- **#147:** the stop above applies. Unpushed WIP 9a0fb9d3 (tree c6399069, 1 commit ahead of PR head 3decaeb) is left in `~/workspace/.worktrees/pf-active-supervisor`. It is also saved as a verified git bundle in Dell `~/workspace/task-artifacts/pf-parallel-closure-20261215/pr147-wip-9a0fb9d3.bundle`. Nothing was pushed.
- **Resolved this run: 8 PRs.** 7 were merged to main by lane A via `reconcile --apply-merge`. #145 was resolved by GitHub, not by a governance action (see below).
  - Lane A: docs #156 (bb043979 → 158dd243).
  - Lane B, handed off with PR comments #138 7726543691, #140 7727578732, #143 7728887283, #141 7730099749, #148 7733181772, #144 7734661924: #138 (→ 4ff653b5), #140 (→ bcab31bc), #143 (→ e3115cd5), #141 (→ 0597ab7e), #148 (→ 995215a2), #144 (→ 0c5c30a7).
  - #145 resolved into #143: GitHub auto-marked it MERGED into #143's base branch when its head became an ancestor, and its branch is kept.
  - Lane A closed nothing.
- **Lane A merge protocol for each handoff:**
  1. Check that the head diff's patch-id equals the patch-id of the diff Codex reviewed.
  2. Record the ledger review (codex@dell/codex-exec-inline-laneB-20261215 with the comment URL).
  3. Dry-run the queue on a scratch ledger copy.
  4. Re-check main and head.
  5. Run `reconcile --apply-merge`.
  Merges went one at a time because strict protection makes every other PR BEHIND, so lane B merged main in and CI re-ran each time.
- **Open PRs:** 39 open / 29 draft at the start; **32 open / 22 draft** at the end, excluding this docs PR: 39 − 7 resolved (#138/#140/#141/#143/#144/#148 merged, #145 folded into #143), all of which were drafts at the start. #156 was opened and merged during the run, so it is not in the 39. Main is 0c5c30a7. Lane-A PRs still need the owner or author decisions listed above.
- **Not done:** no deploy, no restart. Every new flag defaults OFF.

### Lane B Group C detail (dt_1d83d6820b11471b; delta sha256 8dd83da3…, folded in)

#### Landed on main (merged by lane A, in order)
| PR | Head | Merge commit | What it is |
|---|---|---|---|
| #138 | 02b86964 | 4ff653b5 | PF→TMCP dispatch ledger, slice 1 |
| #140 | 0c4214d0 | bcab31bc | D1 lease fence |
| #143 | d5d82bc1 | e3115cd5 | pf-fence-v2 (includes #145) |
| #141 | 17bca320 | 0597ab7e | bridge adopt/takeover |
| #148 | e401dccb | 995215a2 | stable supervisor holder |
| #144 | d2300dea | 0c5c30a7 | bridge fence v2 |

- **#138:** app/services/tmcp_dispatch_bridge.py. Unwired, flag PROJECTFLOW_TMCP_BRIDGE OFF.
- **#140:** `orchestration_leases.fence_generation`, migration V44. The supervisor release is bound to the acquired generation, and TTL ≤ MAX_LEASE_TTL_SECONDS=10**9.
- **#143:** migration V45 adds fence_not_after and fence_grace_seconds. A timed fence needs takeover grace ≥ 2·skew + send_budget (default 35 s). #145's guard tests are kept in tests/test_d1_v2_owner_guards.py.
- **#141:** bridge adopt and takeover of an existing dispatch, with no blind resend.
- **#148:** flag PROJECTFLOW_SUPERVISOR_STABLE_HOLDER defaults OFF. ON means one generation per process, heartbeat renew, and release on shutdown.
- **#144:** the bridge consumes the timed fence `not_after`. The receiver bound is a high-water mark, and `_fence` refuses near-expiry bounds.
- **#145:** resolved into #143. Its head is an ancestor of #143, GitHub auto-marked it MERGED, and its branch is kept.

#### Invariants to preserve
- Lease release expires the row (`expires_at=0`) and never deletes it; the generation is monotonic.
- The supervisor tick owner is a fresh uuid4 per tick, unless the stable holder is ON.
- No bridge send without a fence authority AND receiver capabilities pf-fence-v1 + session-pin-v1.
- Never auto-resend after a possibly-dispatched outcome (RESEND_REFUSED_POSSIBLY_DISPATCHED).
- Every bridge and holder flag defaults OFF. Nothing dispatches PF→TMCP in production yet.

#### HOLD (final reasons)
- **#150 (wiring slice 2):** needs the TMCP receiver contract, which is not on TMCP main cfd58fdf: #154, #172, #173 and #174 (/pf/mcp) are open drafts, and the e2e imports terminal_mcp.pf_service_surface (#174 only). The wiring needs explicit admin approval (#148/#150 bodies). Needs a re-stack onto the new main (all its parents have now landed).
- **#151 / #153:** they sit on an old #150 head and lack the #138 no-resend guard. They have the same TMCP dependency plus a base.html conflict. Re-stack only after #150 is actionable.
- **#137 (12-04 audit snapshot):** its PROJECT_CONTEXT sections are stale (e.g. "D1 not implemented"). The owner decides whether to keep it as a draft or land it as a refreshed, dated record.

#### Residual follow-ups
- #148 P2: the 30 s shutdown worker join timeout is not surfaced (flag-ON only).
- #138 P2: no test against a real fenced TMCP receiver. Add one once TMCP #154 and #172–#174 land.

#### Evidence
- ~/workspace/task-artifacts/pf-laneB-groupC-20261215/: RECEIPT.md, SHA256SUMS, review-*/, per-PR junit XML.
- Reviewer for every PR: codex@dell/codex-exec-inline-laneB-20261215.

## 2026-12-14/15: PR consolidation, phases 1 and 2 (Claude, Dell session `pf-fast-147-handoff-claude-20261212`). No deploy.

- **Merged** (all by `scripts/pr_governance.py reconcile --apply-merge`, `--match-head-commit`, no admin):
  - **#154** docs: head f59fe0d, merge commit 59a428a. Gates: local CI success, Codex PASS.
  - **#123** QM Agent link: head c464c4b (update-branch via the API with `expected_head_sha`), merge commit 4e4d95b.
    - Gates: local CI 326 tests passed, hosted CI success, non-Codex review by a fresh Claude agent, PASS (comment 7704181093).
    - P2 follow-ups: the health lock is held during the probe; public DNS names that resolve to loopback are accepted; cache tests are thin.
  - **#130** Native Shell: head 4c2ed06, merge commit 6f21595.
    - Main was merged into the branch (startup reconcilers and the QM block both kept).
    - Codex review took 5 rounds (comment 7708459645). Fixed on the branch:
      - `BoundedSender` caps sends per WebSocket viewer (P1).
      - Hosted mode needs a separate host-operator opt-in, `PROJECTFLOW_SHELL_HOSTED=1`, for shells **and** privileged ops (P1).
      - The unrestricted-sudo check now catches `(root) NOPASSWD: ALL` and tagged variants (P1).
      - The `setsid` cleanup boundary is documented in docs/NATIVE_SHELL_MODE.md.
    - Gates: local CI 326 tests passed, hosted CI success. Targeted suites: 173 passed.
    - Flags are still OFF. The per-host canary and enablement follow the PR's own plan and need owner approval.
- **Open PRs:** 42/29 draft, then 40/29 after phase 1, then **39/29** after the #130 merge. That count excludes this docs PR #155; with it, 40.
  - **Closed: none.** No PR has parity with main (every one has `git cherry` + commits). No head is contained in another PR except deliberate stacks.
- **Holds, with owner and evidence** (sealed in Dell `~/workspace/task-artifacts/pf-phase2-20261215/DAG-triage.md`):
  - **#47 → #113:** owner's CI direction. The live Dell local-ci controller is byte-identical to #47's first commit 7e349e9. #47's head retires the hosted Actions workflow and conflicts in 14 files.
  - **#66 / #58 (Woodpecker):** the same direction call.
  - **#98:** the author's draft. Remote dispatch is not implemented.
  - **#147:** owner **ADMIN STOP 2026-12-05** (recorded in the branch's own PROJECT_CONTEXT at WIP 9a0fb9d3): Active Supervisor development is cancelled. Do not resume, merge, deploy or enable it unless the owner explicitly asks. WIP preserved, see the 2026-12-15 section.
  - **Bridge/fence/Agentic Factory drafts:** superseded by the 2026-12-15 entry. #138/#140/#141/#143/#144/#148 have merged and #145 is folded. #150/#151/#153 are still HOLD on TMCP #154/#172/#173/#174.
  - **#137:** draft.
  - **#85 / #87 / #88:** synthetic Task 83 canary payloads. The owner closes or keeps them; do not merge.
  - **#84:** about 490 conflict lines; needs its owner lane.
  - **#71:** its own gates (a TMCP data PR, a Dell node canary, public mobile tests).
  - **#108:** semantic conflict (`## OBJECTIVE` vs `## AUTONOMY_FIRST v1`); not merge-authorized.
  - **#99 → #102 → #107:** drafts.
  - **Older drafts:** not closed, because no parity.
- **Ledger:** sealed after phase 1 at sha256 5e58cb5b…. Phase 2 added the #130 review receipt and the reconcile merge. Receipts: Dell `~/workspace/task-artifacts/pf-consolidated-closure-20261214/` and `pf-phase2-20261215/`.

## 2026-12-12: PR backlog delivery (Claude, Dell session `pf-fast-147-handoff-claude-20261212`). No deploy.

- **Merged** (each with `--match-head-commit`, local-ci/verify SUCCESS on the exact head, independent Codex PASS):
  - #152 docs: head 32ada46, merge 2d525ff.
  - #51 Monitor Loop V5: head 00d6eed, merge a8fb934.
    - Branch updated to main through the API.
    - Three Codex rounds. The P1 fix: only three monitors are enabled and Zalo Hub is paused. The two P2s were fixed too.
- **Process deviation:** #152 and #51 were merged with `gh pr merge` directly, not `scripts/pr_governance.py reconcile --apply-merge` (AGENTS.md rule). Review receipts were then posted as PR comments and recorded in the ledger (`review`), and a reconcile synced the ledger. From now on, use only `reconcile --apply-merge`.
- **#123 (QM Agent link):**
  - Main a8fb934 was merged into the branch, giving head ebbd393. Conflicts: `import subprocess` and PROJECT_CONTEXT, both sides kept.
  - Targeted tests: 83 passed. Codex PASS, with 2 P2s in comment 7652947143.
  - The ledger refused the receipt with **SELF_REVIEW**: the branch is `agent/codex/*`, so a Codex reviewer counts as the same family. It needs a non-Codex independent reviewer.
- **Holds:**
  - PF #147: the local worktree `~/workspace/.worktrees/pf-active-supervisor` has an **unpushed WIP 9a0fb9d3 "ADMIN STOP"** that is ahead of PR head 3decaeb. Owner decision; do not touch.
  - #130 needs owner review and an M910 canary (its own notes).
  - #85/#87/#88 are Task 83 canary payloads: owner to close or keep. No superseded proof.
  - #66 Woodpecker vs local-ci direction is an owner call.
  - #47/#71/#84/#108 conflict with main (14/5/5/3 files) and are unowned; codex-branch PRs need a non-Codex reviewer.
  - Drafts and stacked PRs are untouched.
- **Capacity:**
  - Dell `/` is about 10.0% free, at the edge of the controller's 10% gate.
  - HP `/` is 3.5% free (8.85 GB). The runner `*.2.338.2` dirs are the **current** versions, not reclaimable.
  - No cleanup was done.
- **Receipts:** Dell `~/workspace/task-artifacts/pf-delivery-20261212/`.

## 2026-12-06: Home Repo merged (bundle 1.1.0 on main); Dell-only canary deployed; other nodes NOT deployed

- **#146** was merged by `pr_governance.py reconcile --apply-merge` at exact head `0f9e275`. Merge commit `9a0c9391ccb121e84b327d42d27f092fffd4066a`; hosted CI 1997 passed; r7 PASS.
- **#149** (UNICODE-001) was retargeted to `main`, synced, re-reviewed and merged the same way at exact head `1bbf9a0`. Merge commit `1a1a03da415019dbab7ca2d4b93830cd3d34cb99`; hosted CI 2015 passed; receipt PASS.
- **Bundle on main:** 1.1.0, digest `a14aa096e57a6975026e95d5421def44e86c1b284578efaf5241049c2d6dab53`. The stable pin matches.
- **Read-only smoke at `1a1a03d`** passed on dell-linux, hp-linux, m910, macbook and nec1: real Claude/Codex discovery ok, Codex hides `wayfinder` by policy, real state untouched.
- **Deployment (owner scope: dell-linux ONLY):** 1.1.0 installed on dell-linux 2026-12-06 11:02Z, after main push CI run 47638704091 succeeded (2015 passed). Release `1.1.0-a14aa096e57a`, verified. Real Claude discovery 7/7; Codex 6/7 + `wayfinder` hidden by policy. Existing skills preserved. Backup in `~/.local/share/projectflow-home-backups/20261206T110225Z`. Pre-install restore: remove the `pfhome-*` links that point into the state, then the state dir (rehearsed). Receipt in PR #149, issuecomment-7456306764.
  - hp-linux, m910, macbook and nec1 are NOT deployed and are out of the approved scope; each needs a new explicit owner approval.
  - Flags OFF, Memanto ACL unchanged, no PF restart.
- **Rollback caveat:** rolling back an upgrade leaves dangling `pfhome-*` links for skills the older release lacks. Remove them, then re-run `discover`.
- **Open follow-up (r7, product, predates this work):** `app/services/test_runner.py:61`. The worker's final write can clear `ready_for_main` after Mark Ready succeeded.

## 2026-12-06: UNICODE-001 integrated into the Home bundle 1.1.0 (branch `agent/claude/unicode-001-audit-20261206`, pushed to PR #149 `docs/home-unicode-audit-20261206`)

- **What:**
  - New home skill `unicode-audit` (`.agents/skills/unicode-audit/SKILL.md` + `.claude/skills` alias + `projectflow-ops` catalog entry + `agent_skill_center.KNOWN`).
  - Base rule 8 in `home/AGENTS.base.md`; the Builder hook renders it for both Claude and Codex.
  - `home/HOME.json` 1.1.0; `home.lock.json` and the `pins.json` stable digest regenerated with the tool.
  - RED/GREEN reference fixture in `tests/fixtures/unicode_audit/` (`.txt` so repo pytest does not collect it).
  - `tests/test_unicode_audit_rule.py`, added to the `ci-test.sh fast` tier.
  - `docs/HOME_UNICODE_AUDIT.md` marked integrated, with the full evidence table.
- **Base:** PR #149 `2b29dc7`, with PR #146 heads `45e914d` (`ae8f470`), `4a77402` (r2–r4) and `0f9e275` (r5–r6, bundle 1.0.3) merged in. No rebase, no force push. The original #146 session/worktree `pf-home-repo-20261205` was never touched.
- **Preserve:**
  - Render truncates the base at 4000 chars, and rule 8 must stay whole (a test enforces this).
  - The fixture's RED and GREEN `scanner.py` must differ only in `decode_payload`.
  - Any `home/` change needs `lock --write` plus a pin bump in the same PR.
  - The plugin catalog version stays 1.0.0 (Builder routing pins it).
- **Verified at `ae8f470`:**
  - validate ok; focused 18/18; fast 233 passed; regression set 262 passed (base `45e914d` 244 + 18).
  - Temp-dir canary passed: 1.0.0→1.1.0, tamper refused, rollback, and refusal of a corrupt previous release.
  - `discover`: Claude sees `pfhome-unicode-audit`, Codex sees `unicode-audit`.
  - Blind native audits: RED blocked and GREEN ok for both providers, citing the rule.
  - The no-rule controls also block RED, so the canary shows the rule is applied, not that it is necessary.
  - Codex shell sandbox is killed on Dell (exit 159), so its fixture files and pytest output were inlined.
- **Not done:**
  - No node sync, deploy or merge. Activation requires owner-approved `sync --apply` per node, and #146 lands first.
  - Kiosk hardware, firmware and the MESFlow DB/UI paths were NOT RUN.
  - Independent Codex review of the exact head is recorded on PR #149.
  - Re-merged #146 `4a77402` at `2340355`; re-verified (see `docs/HOME_UNICODE_AUDIT.md`). Codex blind + review of the new head waited on the shared Codex usage limit (12-06 14:37 +07).

## 2026-12-05/06: Home Repo pattern — PR #146 (branch `agent/claude/home-repo-pattern-20261205`) — read `docs/HOME_REPO_PATTERN.md`

- **What:** one versioned shared bundle for every registered repo/node: `home/HOME.json` (v1.0.3) + `home/home.lock.json` (per-file sha256 + bundle digest), `home/AGENTS.base.md`, deny-only `home/policies/agent-baseline.json`, skills referenced in place from `.agents/skills`, registry `config/home_repo/repos.json` (public repos only, must agree with `config/governance/policy.json`; private repos only in the local overlay `~/.config/projectflow-home/repos.local.json`), pins `config/home_repo/pins.json` (stable; nodes dell-linux, hp-linux, m910, macbook, nec1). Library `app/services/home_repo.py`, CLI `scripts/home_repo.py` (lock/validate/context/canary/sync/rollback/link-skills/discover/checkpoint/status). Read-only Home panel on `/skills` (single-user only). Flags `PROJECTFLOW_HOME_CONTEXT` (Builder hook) and `PROJECTFLOW_HOME_MEMANTO` both default OFF. No route, migration or service change.
- **Preserve:** repo instructions/permissions win; home policy is deny-only, grants empty; overlay only adds restrictions and may not alias an already-registered GitHub repo; bundle/lock paths must be normalised relative paths with no symlink component; sync installs only the pinned version + FULL digest, an existing release must match the pin, history records the full digest and rollback/status trust only that (no prefix fallback); rollback decides under the state lock; `link-skills` owns only `pfhome-*` links pointing into `current/.agents/skills`; checkpoint is written locally before any Memanto mirror; Memanto URL = https or exact loopback, no redirects. Any change to `home/`, a home skill or the home tool files needs `scripts/home_repo.py lock --write` + pins bump in the same PR.
- **Native discovery (`discover`):** runs the real CLI read-only: allowlisted env + temporary HOME/XDG/TMPDIR/config/cwd, Claude prompt `/cost` (local command: 0 turns, 0 tokens, 0 ms API even with real credentials), `--setting-sources user --strict-mcp-config`, refuses when managed Claude policy exists (`/etc/claude-code`, macOS ClaudeCode dir/MDM profile), requires `current` = recorded verified release, probes that one resolved release (re-checked after the probe) through a probe view built at validation time (the CLI never reads the provider home directly, so a link swapped mid-probe cannot be certified) and counts a skill only via a `pfhome-<id>` link resolving into it; refused on macOS (keychain credentials cannot be proven isolated; no node is macOS today). Facts: both CLIs follow `pfhome-<id>` symlinks; Claude names by dir (`pfhome-fix-blocker`), Codex by frontmatter (`fix-blocker`, so a repo with its own copy shows it twice; base rule: use the repo copy); Codex hides `wayfinder` (`allow_implicit_invocation: false`, by design). Provider homes: `~/.claude/skills`, `~/.codex/skills`.
- **Independent review (Codex on hp-linux, separate read-only folder per exact SHA, posted verbatim on the PR):** r1@214e44d FAIL 3 P1/7 P2 → fixed 45e914d; r2 FAIL (discovery isolation, digest prefix, parsing) → 46e36ae; r3 FAIL (managed Claude settings) → cd9ad19; r4 FAIL (macOS MDM, verified path) → 64a85b7; r5 ran on 4a77402 (docs-only head); hosted CI run 47609162783 on 4a77402 then failed one test, `test_action_feedback::test_create_pr_success_records_pr_number_in_result` (409 != 303): a test race (waited for integration status TESTING while required stages were still QUEUED/RUNNING), reproduced RED with a slowed TestRunner, fixed in 98bbe52 (wait on terminal `test_runs`), then hardened after r6: the worker's last write still clears `ready_for_main` after those rows, so the tests now wait for the TestRunner worker itself to return (`track_test_worker`); deterministic regressions for a slow runner and for a held final write (each RED on the previous wait). Then bundle 1.0.2 tightened discovery (macOS fail-closed, verified-target links, swap re-check). r5 PASS (+P2 links unbound) and r6@c089bae PASS (+P2 mid-probe link swap, +P2 worker-finalization race), both fixed in bundle 1.0.3; r7@0f9e275 PASS (no P0/P1; ledger receipt `codex@hp/pf146-r7`).
- **Verified:** `tests/test_home_repo.py` + Skills Center 68 passed; `ci-test.sh fast` 219/0 and `remaining` 81/0 at 46e36ae; required `local-ci/verify` SUCCESS at 64a85b7. Full deterministic suite (`pytest -m 'not native_acceptance'`) on main fe93ffa: 1959 tests, 33 failures + 16 errors, all Docker-sandbox/Chromium UI tests (pre-existing, environment); PR-head comparison in the PR thread. Fence-stack compatibility (PR146 merged with each tip #148/#145/#144/#142/#147, required tiers + each stack's own tests): all 0 failures (451/412/441/514/421 at cd9ad19-era heads); only conflict is PROJECT_CONTEXT.md. Read-only node smoke at 45e914d (temp install + link + native discovery with the real CLIs; real `~/.claude/skills`, `~/.codex/skills` and Home state proven untouched): dell-linux, hp-linux, m910 (SSH), macbook, nec1 (temporary Terminal MCP shell session, deleted after) all ok. Ledger: item 116 claimed by `claude@dell/workspace-29`.
- **Not done / blockers:** merge needs r5 PASS on the exact head, then `pr_governance.py review` + `reconcile --apply-merge`. Node install is NOT done on any node: it needs a governance `APPROVE DEPLOY <merge-sha>` on PR #146; runbook = backup provider skill dirs + state, `sync --apply` from a `git archive` of the merge SHA, `link-skills --apply` for both providers, `discover` must pass or the run undoes only its own links/state; one node at a time, Dell first. Flags stay OFF (enabling `PROJECTFLOW_HOME_CONTEXT` needs a PF restart, which drops in-process PTY sessions). Memanto ACL unchanged (real repo ids get 403). macbook is memory-starved (RAM 88%, swap 100%) and nec1 disk is 96% full. No checkpoint auto-hook in dispatch yet.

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

## 2026-12-04: Memory Dashboard (memanto-pilot), branch `feat/memory-dashboard-20261204`, flag OFF, dev only
- New: `app/services/memory_dashboard.py`, `app/templates/memory.html`, and routes `/memory`, `/api/memory/overview`, `POST /memory/conflicts/{id}/resolve`, `POST /memory/quarantine/{id}/{release|reject}` in `app/main.py`.
- Flag `PROJECTFLOW_MEMORY_DASHBOARD` must be exactly `on`; otherwise every route returns 404 (that is also the rollback). It is single-user only, like Wayfinder (404 when `_visible_repo_ids` is restricted).
- Access (QA probe 20a8e8b resolved, secure by default): with `AUTH_MODE=none`, it is the single-user view (like Wayfinder). With `AUTH_MODE=required`, the user must be logged in AND listed in `PROJECTFLOW_MEMORY_DASHBOARD_USERS` (comma-separated emails, case-insensitive). Unset means nobody gets in; everyone else gets 404. Memory is cross-org, so repo/org visibility is deliberately not used. Review forms render only when the client is eligible (fixes QA P3).
- Admin review (QA G6 fix): enabled only with `AUTH_MODE=required`, or with the dev override `PROJECTFLOW_MEMORY_ADMIN_NOAUTH_DEV=loopback`, which also requires a loopback client. POSTs need a same-origin Origin or Referer header. The typed-id confirmation is not access control.
- Env: `PROJECTFLOW_MEMORY_GATEWAY_URL`, `PROJECTFLOW_MEMORY_READ_TOKEN_FILE` (read principal), optional `PROJECTFLOW_MEMORY_ADMIN_TOKEN_FILE`. Review forms appear only when that file is set; mutations need `_mutating_csrf` plus typed-id confirmation, and the gateway re-checks the admin role.
- Shows health, project filter, current decisions, history (superseded/rejected/expired), conflicts, quarantine, checkpoints with handoff, provenance and source evidence, task/PR link (GitHub https only) and audit. Responsive on PC and mobile. 3 s timeout with a degraded banner.
- Verified: `tests/test_memory_dashboard.py` 7 + `tests/test_qa_memory_auth_probe.py` 3 + `tests/test_wayfinder.py` 23 + `tests/test_b01_authn.py` 24 = 57 passed. A live dev instance (memanto-pilot `scripts/pf-dev.sh`, 127.0.0.1:18865) rendered against the real gateway; PC and iPhone screenshots are in memanto-pilot `evidence/item6/`. Not deployed and the flag is not set on any service.
- 2026-12-04 baseline fix: GitHub CI `verify` on PR #135 (run 47344096043) failed 2/1874. The B0.3/B1 route-completeness sweeps (`tests/test_b03_authz.py`, `tests/test_b1_read_isolation.py`) did not account for the 4 memory routes, which are guarded inline (`_memory_guard`/`_memory_admin_ok`), not via Depends. Added them to the manual/list allowlists with the reason. Local: sweeps + memory tests 41 passed. Use `../projectflow-workspace-manager/.venv/bin/python -m pytest` (this worktree has no .venv).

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

## Native Shell mode, PR #130 (2026-12-03)

- Branch `agent/claude/native-shell-mode-20261203` (Dell worktree `~/workspace/pf-native-shell-dell-20261203`). It adds a third session mode, Native Shell, plus a fail-closed privileged-op gate. Both are off by default (`PROJECTFLOW_SHELL_SESSIONS`, `PROJECTFLOW_PRIVILEGED_OPS`). Design and rollout: `docs/NATIVE_SHELL_MODE.md`. Code: `app/services/shell_sessions.py`, `app/services/privileged_ops.py`, `app/shell_routes.py`.
- 2026-12-03 on Dell: merged main `541370f` into the branch. The only conflict was in `app/main.py`: kept main's `AgentSessionManager(final_output_root=…)` plus the shell hooks. Main's V2 TaskDispatchGate made bare task creation return 409; the shell tests and canary now use `tests/workspace_contract.py`. The canary port can be overridden with `PF_SHELL_CANARY_PORT`, because Dell's tailnet IP already serves 18765.
- Verified: shell tests 43/43. Dell canary `scripts/shell_mode_canary.py` 22/22 at `e8ad51a`, uid 1000, loopback :18795. Full deterministic suite: see the PR comment (the earlier NEC1 run had 28 pre-existing failures).
- Audit fixes (2026-12-03, second pass), in `app/shell_routes.py`:
  - Single-user mode now requires a loopback Host header, which blocks DNS rebinding.
  - A shell belongs to its starter: only that user gets the token, attaches or cancels. An org OWNER may also stop it.
  - The stop route waits (bounded) for the exit row.
  - Tests: shell suites 48/48. The new rebinding and ownership tests fail on `5f479fe`.
- Not merged, not deployed. No sudo or privileged access was used or enabled. Next: M910 canary from an approved session, owner review and merge, then per-host enablement. The privileged gate needs a separate owner approval.
- Terminal MCP side: docs PR hungtranbkit/terminal-mcp#161 (audit). Fix PR hungtranbkit/terminal-mcp#163: a queued `execution_mode=shell` task that exits non-zero now ends FAILED with `SHELL_EXIT_NONZERO: rc=N` instead of timing out.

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

## QM Agent link (PR #123, branch `agent/codex/qm-agent-link`)

### Claude integration pass (2026-12-03)

- Merged `origin/main` `475114d` into the PR branch. Conflicts resolved, keeping both sides: `base.html` keeps main's Plugins & Skills link followed by the conditional QM link; `tests/__init__.py` takes main's version (main already carries the same pythonpath fix); both PROJECT_CONTEXT sections are kept.
- Security hardening in `app/main.py`:
  - QM is never served under `AUTH_MODE=required`. Hosted mode has no instance-operator role, so any tenant member, including a self-registered org owner, would otherwise see this Dell's QM origin. This follows main's Wayfinder precedent; in hosted mode the routes return 404 and the nav link is hidden.
  - Unauthenticated requests in required mode still get 401 (API) or 303 (page).
  - The loopback health probe is cached for 5s behind a lock, so floods cannot tie up worker threads on a stalled listener.
  - The routes are classified in `tests/test_b1_read_isolation.py` `EXCLUDED_PREFIXES` and listed under "Not swept" in `docs/B1_HOSTED_SERVICE_READ_ISOLATION.md`.
  - New tests: `test_hosted_mode_never_serves_qm_even_to_signed_in_users` and `test_status_probe_is_cached_so_floods_do_not_multiply_loopback_probes`.
- Defaults: disabled unless `WORKSPACE_MANAGER_QM_AUTHORIZED_URL` is a public HTTPS DNS origin (port 443, root path, no credentials, query or fragment). The probe is fixed at `127.0.0.1:28082/healthz`: no redirects, no body read, nothing proxied, no secrets returned.
- Auth boundary: under `AUTH_MODE=none` the QM page is as public as ProjectFlow itself. `workspace.mesflow.net` returned 200 for unauthenticated `/tasks`, so ProjectFlow is NOT a proven boundary. QM's own origin must carry Cloudflare Access plus QM sign-in before the URL is set.
- Verification on the merge:
  - Targeted `test_qm_agent`, `test_sidebar_nav`, `test_b01_authn`, `test_b1_read_isolation` and `test_b03_authz`: 82 passed.
  - Spot-check of files that failed in the old Actions run 46890946056 (`test_test_design`, `test_engineering_lifecycle_ui`, `test_incidents`, `test_productization_audit`): 100 passed. That run's 212 failures came from the pre-#118 harness.
  - `tests/test_action_feedback.py::test_sandbox_provision_runs_in_background_and_is_visible_as_provisioning` fails identically on exact main `475114d` (baseline worktree; `assert settled` after real Docker provisioning). It is pre-existing on Dell and unrelated to this PR.
  - The full suite was NOT re-run.
- Browser QA: Dell's own Chrome is broken, so the `mesflow-opidqr-20261130-playwright` image was run with `--network host` against a throwaway app on :18930 (temp DB, fake origin `https://qm-qa.mesflow.net`, never opened). Desktop 1366 and mobile 390 widths: status "QM is responding on this Dell." (live QM health 200), link `target=_blank rel="noopener noreferrer"`, nav active, zero off-origin requests, zero console errors. The app was stopped afterwards.
- Remaining blockers:
  - The GitHub Actions `verify` check must pass on the new head.
  - An independent review is needed.
  - Remote use needs an admin-approved dedicated QM host with Access policy and loopback ingress to 28082 only, QM `publicUrl`/OIDC callback aligned, and the env var then set. That is owned by the gateway lane (Codex), not this PR.
  - Do not merge without required checks and review.

### Snapshot

- Repository: `hungtranbkit/projectflow-workspace-manager`; QM Agent integration is isolated in branch `agent/codex/qm-agent-link` at `/home/dell/workspace/.worktrees/projectflow-qm-agent-link`.
- Implementation commit: `812f0f1b6d606a8e92fc154f865c3ac1054b5780`; PR #123 is open against `main`, not merged or deployed.
- Canonical specifications live under `specs/`; feature changes require a FeatureSpec and traceable Task linkage per `AGENTS.md`.
- ProjectFlow listens on loopback port 8765. An installed Cloudflare config maps `workspace.mesflow.net` to it; no dedicated QM hostname/access route was found.
- QM v0.1.20 responds HTTP 200 on Dell loopback ports 28080 and 28082. Both listeners are `127.0.0.1`.
- QM's current `publicUrl` is `http://localhost:28082`; remote login is not ready. Official QM docs derive portal/OIDC callback URLs from `publicUrl`; do not claim remote readiness until gateway origin, access policy, QM `publicUrl`, and callback match.

### Current handoff

- Building an opt-in ProjectFlow menu/page and loopback health status only; no gateway, QM config, credentials, or production service changes.
- No `PROJECT_CONTEXT.md` existed in the source checkout; this file was created in the isolated branch as required.
- Implementation adds `app/services/qm_agent.py`, `Settings.qm_authorized_url`, `/qm-agent`, `/api/qm-agent/status`, conditional sidebar navigation, and a standalone-origin link with `noopener noreferrer` and `no-referrer`. `WORKSPACE_MANAGER_QM_AUTHORIZED_URL` fails closed unless it is a public HTTPS DNS origin at port 443/root; health probes only `127.0.0.1:28082/healthz` without following redirects or reading the body.
- Approved feature contract: `specs/features/qm-agent-link.yaml` (`FEAT-QM-AGENT-LINK`); no ProjectFlow Task ID was supplied/created, so there is no persisted Task-to-spec trace pointer.
- Verification: `scripts/preflight.sh` and `scripts/build.sh` passed; `SpecRegistry(Path('specs')).load()` loads the QM feature. `tests/test_qm_agent.py`, `tests/test_sidebar_nav.py`, and `tests/test_b01_authn.py` passed together (49 tests; existing pytest/slowapi deprecation warnings and tmp cleanup warnings only).
- `tests/__init__.py` plus `pyproject.toml`'s pytest `pythonpath=[".", "tests"]` are included because this checkout's tests mix `tests.*` imports with bare `conftest`/test-module imports, and an unrelated installed top-level `tests` package otherwise prevented collection.
- Full `scripts/test.sh` was stopped after ~45 minutes at ~63% due sustained resource load; seven failures had appeared. The first failure was reproduced alone: `tests/test_action_feedback.py::test_sandbox_provision_runs_in_background_and_is_visible_as_provisioning` (asserts `settled`, got `None`). No changes were made to that sandbox code/test. Full-suite result is incomplete; do not claim pass.
- A temporary ProjectFlow app using a fresh `/tmp` DB returned 200 for `/qm-agent`, `/api/qm-agent/status`, and live loopback QM health; it was stopped and its temporary DB/state removed. Chrome Harness/DevTools MCP timed out, and standalone Chromium crashed its GPU process, so browser QA is not verified. No remote endpoint/link was set or opened.
- The existing `workspace.mesflow.net` tunnel maps to ProjectFlow port 8765; an unauthenticated `curl` to `/tasks` returned 200, so this was not accepted as proof of a protected gateway. No QM-specific route or access policy was found. QM source config still has `publicUrl=http://localhost:28082`.
- Remote acceptance requires an admin-approved dedicated HTTPS host and Access allow policy, loopback ingress to port 28082 only, aligning QM `publicUrl` and derived OIDC callback with that host, then setting `WORKSPACE_MANAGER_QM_AUTHORIZED_URL`. Remote auth/cookies, SSE/WebSocket, forwarded host/proto, and agent reply remain unverified. Rollback: unset the ProjectFlow URL to hide the feature; disable only the dedicated gateway route if one is later created.
