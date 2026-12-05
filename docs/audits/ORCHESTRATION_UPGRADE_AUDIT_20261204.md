# ProjectFlow + Terminal MCP orchestration upgrade audit (2026-12-04)

Task: Terminal MCP supervised task `dt_130bfb6885624c56`. The admin approved the upgrade audit.
This is audit and spec only. ProjectFlow code is unchanged in this PR. The one canary, flag OFF,
is in terminal-mcp (companion draft PR).

## 1. Baselines audited

| Repo | `main` SHA audited | Audit branch / worktree |
|---|---|---|
| hungtranbkit/projectflow-workspace-manager | `b1436f93980eacb13e7dbfdcf585f588649d08ae` (merge of #131) | `agent/claude/orchestration-audit-dt130-20261204` @ `~/workspace/pf-orch-audit-dt130` |
| hungtranbkit/terminal-mcp | `5af5c0ab978c69a69cd8cb5776330d545eab7238` (merge of #158) | `agent/claude/orchestration-audit-dt130-20261204` @ `~/workspace/tmcp-orch-audit-dt130` |

Read first: `AGENTS.md` and `PROJECT.yaml` (PF), `PROJECT.yaml` (TMCP), and `specs/` (PF:
`SPEC.yaml`, `features/`, `policies/`, `architecture/`).

Existing work that overlaps this audit. It was **not** duplicated, and every branch was left untouched:

- TMCP **#164**: STATUS_PROBE_TIMEOUT root fix (persist before probe, own-reader retry, bounded
  owner health). Open, MERGEABLE, stacked on #158. #158 is now merged. **Not deployed.**
- TMCP **#154** (draft, Codex): fence supervised task dispatch to the receiving tmux instance.
  This is the fencing gap.
- TMCP **#145** (draft): confirmed pre-dispatch target loss. **#139**: bounded direct Codex dispatch
  and receipt truth.
- TMCP **#97** (draft): resource-fabric node leases. **#121 / #122**: headless worker. **#120**:
  IDLE_GUARD_UNSUPPORTED.
- PF **#134**: PR lifecycle, merge ownership and release DoD (#133). **#119** (draft): fleet task
  provenance spec. **#54 / #53** (draft): durable monitor dispatch and Meta-Monitor. **#84**: trusted
  dispatch and HP Git delivery.

## 2. Runtime evidence collected (all read-only)

The HP controller (`ssh hp-net`) runs packet 591b411 according to #164. It was **not** restarted
or changed. The queries opened `file:…?mode=ro`, and the temporary query script was removed.

- `direct_tasks.db` (supervised `dt_*` tasks, the live path) had 284 DONE, 140 BLOCKED, 57 FAILED,
  39 CANCELLED and 4 RUNNING (this task is one of the 4). No active row was older than 6 h.
  - Reasons containing `STATUS_PROBE_TIMEOUT`: 1 FAILED and 1 BLOCKED.
  - Reasons containing `NODE_UNREACHABLE`: 4 FAILED.
  - #164 already showed that a start failing with `STATUS_PROBE_TIMEOUT dispatched=false` writes
    **no row**, so these counts are a lower bound.
- `audit.db` on HP had 0 `STATUS_PROBE_TIMEOUT` hits in `input_audit` and `idempotent_sends`.
  This matches #164's "no durable trace".
- `queue.db` (the queue path behind the fast-agent follower) has no task row updated after
  **2026-10-08**. In total it holds 49 fast-agent rows and 240 legacy rows, all terminal or
  BLOCKED. **The queue and its follower are dormant in production.** `direct_task.py` documents
  the queue as "retired".

## 3. Twelve-criterion matrix

Legend:
- PASS: code, a test that passed in this audit, and runtime or config evidence all agree.
- FAIL: an evidenced gap.
- NOT_VERIFIED: the code exists but has no runtime evidence in this audit.

Owner: PF means the control plane (ProjectFlow), TMCP means the execution plane (Terminal MCP).

| # | Criterion | Code evidence | Test evidence (run 2026-12-04, Dell) | Runtime / config evidence | Verdict | Owner | Gap |
|---|---|---|---|---|---|---|---|
| 1 | Spec / plan | PF `spec_gate.py`, `task_dispatch_gate.py`, `spec_registry.py`, `planner_service.py`. `_launch()` refuses when `dispatch_gate` is not ready | `test_spec_gate.py`, `test_orchestration_v2_dispatch.py` pass | PF `specs/SPEC.yaml` + features present; no live PF dispatch observed | NOT_VERIFIED (code+test PASS) | PF | No runtime run of SpecGate-blocked auto dispatch in this audit |
| 2 | DAG | PF `execution_wave_service.py` (plan/run waves, parallel safety), `task_dependencies`; TMCP `harness_scheduler.py` (pure topological plan) | `test_execution_waves.py`, `test_execution_wave_reservation_stuck_after_restart.py` pass | — | NOT_VERIFIED | PF | **Two DAG planners** (PF waves + TMCP harness_scheduler). They do not dispatch twice today (TMCP harness is a separate pipeline), but the single-owner rule needs PF waves to be canonical (§4) |
| 3 | Node routing | PF `node_router.select_node` (fail-closed: online, capacity, tool, disk, evidence age); TMCP `worker_registry`, `harness_affinity`, controller routing | `test_b06_node_routing.py`, `test_agent_harness_terminal.py` pass | TMCP fleet live (HP controller + Dell/m910 nodes); PF router has **no production caller** | FAIL (wiring) | PF→TMCP | `TerminalMCPAdapter.create()` uses `select_node`, but nothing in `app/` calls the adapter. PF autonomous launches use the local PTY `_start_builder_session` |
| 4 | Dedup / idempotency | TMCP `DirectTaskStore.idempotency_key UNIQUE`, `idempotent_sends`, the `:send` key; PF adapter requires `request_key`; PF `harness_tasks` unique active goal | TMCP direct dispatch suites (per #164: 29/29); new follower test `test_dedup_second_follow…` pass | HP `idempotent_sends` table present | PASS (TMCP) / NOT_VERIFIED (PF→TMCP) | TMCP | PF has no rule that derives `request_key` from (task_id, workspace, attempt). Define it in the bridge spec (§5) |
| 5 | Context handoff | TMCP `context_pack.py`, `context_compiler.py`, `harness_context.py`, `orchestrator_checkpoint.py`, fast-agent checkpoint; PF `TaskExecutionContextBuilder.render_lines` | `test_fast_agent_checkpoint.py` pass | Repos keep `PROJECT_CONTEXT.md`; this audit updates both | NOT_VERIFIED | both | No contract that PF hands the TMCP task a context pack and receives a checkpoint back |
| 6 | Provider fallback | PF `_default_provider()` = first launchable in `settings.agents`; `recovery_decision_service` model policy; TMCP `skill_provider.py`, `agent_availability.py`, `rescue_gateway.py` | `test_recovery_model_policy.py` pass | HP BLOCKED reasons include provider quota/credential (e.g. "thiếu OpenAI API credential") → BLOCKED, not fallback | FAIL | PF | No automatic provider fallback on quota or usage limit. Recovery BLOCKs with a reason instead (safe, but not fallback) |
| 7 | Restart recovery | PF `reconcile_on_startup`, `reconcile_exited_goals`, `orchestration_leases`; TMCP `DirectTaskLoop` (DB-driven, unconditional), `restore_active_tasks`, `recovery_engine`, `session_reconciler` | `test_exited_no_report_recovery.py`, `test_execution_wave_reservation_stuck_after_restart.py`, new `test_evidence_survives_restart…` pass | HP: no orphan active dt_ row > 6 h | PASS (TMCP direct) / NOT_VERIFIED (PF) | TMCP | Queue follower: TTL expiry left no durable trace (canary §6) |
| 8 | Independent review | PF `review_service`, `code_review_service`, `security_review_service`; READ_ONLY reviewer; `review_runs` pinned to `reviewed_commit` | `test_review_fix_loop.py` pass | Codex review on Dell is via stdin diff (memory note) | NOT_VERIFIED | PF | Reviewer identity independence (a different provider/session than the builder) is not enforced in code |
| 9 | Bounded fix loop | PF `review_fix_orchestrator.MAX_ROUNDS = 3`; TMCP `direct_task` `max_continuations`, `CONTINUATION_LIMIT_REACHED` | `test_review_fix_loop.py` pass | HP: `CONTINUATION_LIMIT_REACHED` FAILED rows exist, so the bound fires live | PASS | PF+TMCP | — |
| 10 | PR lifecycle | PF `github_merge_service` (find/create PR, `gh pr merge` only from the explicit merge path), `merge_records`, merge reconciliation; PF #134 open | `test_merge_reconciliation.py`: 1 **pre-existing failure on unmodified main** (`test_done_ui_shows_verification_sandbox_action_when_supported`, `health_status` assert); rest pass | — | FAIL (test red on main) / #134 pending | PF | Fix the failing test or its env; land #134 |
| 11 | Admin approval | PF `require_role(…,"ADMIN")` on `approve-production`; `human_decisions`; `gate_waiver_service.approve_waiver`; TMCP `grants.py`, `permissions.py`, `access_policy.py`; auto-dispatch/merge OFF by default (`QueueConfig.enabled=False`, lane opt-in) | covered indirectly | Config: queue `enabled: false` default | PASS (gates exist, defaults OFF) | both | `approve_waiver(... approved_by="local-operator")` is hard-coded in `app/main.py:3306`; see PF #101 (attribution) |
| 12 | Evidence completion | PF `TaskDecisionService.evaluate()` (live STALE on new commit/brief), `evidence_store`, `completion_report_parser`; HarnessStore refuses acceptance from a receipt alone; TMCP `TMCP-DONE:<id>` marker, `verifier.py`, `delivery_gate.py` | `test_autonomous_execution.py` pass | HP: 284 DONE by marker | PASS (per plane) / FAIL (cross-plane) | both | TMCP DONE is not pinned to an exact commit. PF PASS is pinned to `reviewed_commit`, but nothing joins a TMCP `dt_` receipt to that commit |

### P0 blockers named in the brief

| Item | Finding | Verdict | Action |
|---|---|---|---|
| STATUS_PROBE_TIMEOUT | Three root causes reproduced and fixed in **TMCP #164**: probe before persist, own reader refused, inline owner health. HP still runs 591b411, so the bug is live | FAIL (live); fix exists, unmerged | Review/merge #164 (its base #158 is merged) → next HP controller packet → its 10-cold-start canary. Not duplicated here |
| Follower TTL (Codex FIX_REQUIRED addressed: atomic store guard, see TMCP #169) | `StartedTaskFollower` dropped its thread at `TTL_EXPIRED` (default 900 s) with only the return value: no log, no event. The task stays active with nobody ticking (QueueLoop is OFF). Runtime: the queue has been dormant since 2026-10-08, so this is a **latent** gap with no live impact | FAIL (latent) | Canary in the TMCP companion PR: `queue.follower_expiry_evidence` (default **OFF**) records one durable `FOLLOWER_TTL_EXPIRED` event. Without the flag it adds a WARNING log only |
| Bridge ID mapping | PF `harness_tasks.external_task_id` + `scripts/harness_monitor_bridge.py` map a monitor goal to a TMCP receipt. **AutonomousExecutionService has no mapping**: it launches local PTYs | FAIL | Spec §5 (revised: `supervise` + key lookup); slice 1 ledger in separate draft PR, flag OFF, unwired |
| Idempotency | TMCP direct tasks: PASS (UNIQUE `idempotency_key`, verified by probe). PF→TMCP key `pf:{task}:{ws}:{attempt}` | partial (slice 1 tests only) | Spec §5 |
| Replay / reconcile | TMCP: SEND receipt never resent, DISPATCH_UNCERTAIN never auto-resent, `replay_guard.py`. PF: `reconcile_exited_goals` | PASS per plane | Cross-plane reconcile spec §5 |
| Lease / fencing | PF: `orchestration_leases` single supervisor lease, re-checked before every side effect (`SUPERVISOR_LEASE_LOST`). TMCP: `lease.py` pane lease per send attempt. **tmux-instance fencing is open in TMCP #154** | partial | Land #154 |
| Exact-commit evidence | PF: PASS (`reviewed_commit`, live STALE). TMCP: none | FAIL cross-plane | Spec §5 |

## 4. Target architecture (no third scheduler)

- **ProjectFlow is the control plane and the single task owner.** It decides *what* and *when*
  through `TaskDecisionService` → `SpecGate` / `TaskDispatchGate` → `ExecutionWaveService` →
  `AutonomousExecutionService` under the single `projectflow-supervisor` lease. Review, fix and QA
  run through `ReviewFixOrchestrator`.
- **Terminal MCP is the execution plane.** It decides *where* and *how* and never chooses the next
  task:
  - direct supervised tasks (`dt_*`), DirectTaskLoop and the pane lease;
  - the controller's node routing;
  - the recovery engine.

  The TMCP QueueLoop/work_loop/harness_engine auto-dispatch stays OFF for PF-owned work.
- `harness_engine` / `harness_scheduler` / `work_loop` / `queue_engine` are reused *as execution
  primitives only*. A PF-owned task must never also be planned by them. Enforce this with a
  `owner=projectflow` marker on the TMCP side (future).

## 5. Bridge spec (revised 2026-12-04 after Codex review dt_bd557c62e4cb498d)

**Correction.** The first draft of this section used `terminal_turn start`. That was wrong for the
live configuration:
- With the queue OFF (production default), `start` is translated into a guarded plain `send`
  (`compact_tools.py`: `if not queue_submission_enabled(): … normalized = "send"`).
- That creates **no durable supervised task**, so there is no task id to reconcile.

**The bridge must use the direct supervised path that is live today:**

| Step | TMCP API (verified in source, TMCP main `5af5c0a`) | Verified how |
|---|---|---|
| Dispatch | `terminal_turn action="supervise" target text idempotency_key` → `DirectTaskSupervisor.start` | Code read |
| Persist-first | `start` inserts the `dt_*` row (`state=DISPATCHING`, `receipt=PERSISTED`) **before** any observe/send | Code read; probe with the real `DirectTaskSupervisor` on a disposable DB: row exists, 0 sends at return |
| Dedup | `idempotency_key` is `UNIQUE`; a repeat returns the same task with `deduplicated: true` and never resends | Same probe: second start returned the same id with `deduplicated=True` |
| Lookup by key | `supervise_status idempotency_key=…` → `get_by_key`; an unknown key gives `{"error":"UNKNOWN_IDEMPOTENCY_KEY"}` | Code read; same probe; existing TMCP test `test_status_from_a_new_client_reads_the_same_task` |
| Deployed? | `get_by_key` introduced in `c073c9b`, which is an ancestor of HP release `591b411` | `git merge-base --is-ancestor` |
| Status read | `supervise_status task_id=…` (refresh=True **may advance** the task, i.e. it ticks like the loop does; it is not a pure read) | Code read |

**Rules.**

```
key        = "pf:{task_id}:{workspace_id}:{attempt}"          # stable; a retry never mints a new key
persist    → ledger row PREPARED(target, exact 40-hex base_commit) BEFORE any TMCP call
fence      → PF supervisor lease re-checked immediately before every call that can send input
send       → supervise(target, text, idempotency_key=key)
  task returned, same target        → DISPATCHED(tmcp_task_id)
  task returned, other target       → BLOCKED TARGET_MISMATCH
  DISPATCH_UNCERTAIN / status BLOCKED → UNCERTAIN, never resent automatically
  transport error / lost response   → UNCERTAIN
reconcile (restart, lost response, second dispatch of the same attempt):
  supervise_status(idempotency_key=key)
  task found            → apply its state (no send)
  UNKNOWN_IDEMPOTENCY_KEY → nothing reached the pane (TMCP persists first) → supervise again with the
                          SAME key; a still-in-flight first call is de-duplicated by TMCP's UNIQUE key
  lookup error/timeout  → stay UNCERTAIN, fail closed, no send
completion: TMCP DONE → PF reads branch HEAD itself; DONE evidence pinned to that exact commit;
            HEAD ≠ completed_commit later → STALE (computed live, never stored)
            TMCP BLOCKED / WAITING_INPUT → PF BLOCKED with TMCP's reason; FAILED/CANCELLED → FAILED
```

**Gaps (fail closed, not assumed).**

1. **Receiver fencing.** See §5.1: session pinning (#154) and PF-lease fencing (D1+D2) are both required. There is no tmux-instance pin until TMCP **#154** lands (draft:
   `/send-pinned`, `PINNED_SEND_UNSUPPORTED`). Until then the bridge refuses every dispatch with
   `FENCING_UNAVAILABLE`. **This blocks enabling.**
2. **Key collision across targets.** TMCP dedup is per key, not per target. A reused key with a
   different target returns the old task. The PF ledger refuses this (`KEY_REUSED_WITH_DIFFERENT_INPUT`)
   and checks the target returned by TMCP.
3. **`TerminalMCPAdapter.dispatch` (existing code)** still calls `start`, so with the queue OFF its
   "task_id" receipt contract cannot be met. It is unused, so it was not changed here. It should be
   retired or ported to `supervise` when the bridge is wired.
4. **Read-only receipt endpoint.** The scoped receipt GET for ProjectFlow is part of #154. Until then
   `supervise_status` (which may tick) is the only lookup.
5. **Exact commit.** TMCP does not report a commit. PF must read HEAD itself; a DONE with an unreadable
   HEAD is not accepted (`HEAD_UNREADABLE`).

### 5.1 Fencing and completion contracts (revised after Codex review dt_050f969d0b064717)

**A local lease re-check is not fencing.** The PF lease can be lost after the last local check and
before the receiver acts on the input. That gap is a distributed TOCTOU, and only the **receiver**
can close it. TMCP **#154** pins the receiving tmux *instance*. It does **not** fence the PF lease.
Both protections are required.

**D1 (ProjectFlow, not implemented): fence authority.**
- `orchestration_leases` gains a monotonic `fence_generation`.
- The generation is incremented atomically on every successful acquisition, including a takeover
  after expiry.
- The holder passes `{authority:"projectflow-supervisor", generation, holder}` with every
  input-bearing call.

**D2 (Terminal MCP): receiver contract `pf-fence-v1`.** Implemented 2026-12-05 as draft terminal-mcp #172 (flag OFF, stacked on #154); see §8.
- The receiver advertises `pf-fence-v1` and `session-pin-v1` (#154) on a read-only capability
  surface. Today no such surface exists.
- `supervise` (and every continuation send for that task) accepts `args.fence`. Inside the same
  store transaction that would insert the `dt_*` row, the receiver compares the generation with the
  highest generation durably stored for that authority:
  - lower → `{"status":"FAILED","error":"FENCE_STALE"}`, nothing persisted, nothing sent;
  - otherwise → store the max, proceed, and echo `fence:{authority, accepted: generation}`.
- A task whose authority generation has advanced must not receive further continuations from the
  older holder.
- Acceptance for D2:
  - stale generation rejected before persist;
  - concurrent equal/higher generations;
  - generation survives restart;
  - a continuation from a deposed holder is refused;
  - no change for callers that do not send a fence while the PF flag is OFF.

**Bridge behaviour until D1 and D2 exist.** The bridge **blocks every dispatch before any call**:
- `FENCE_AUTHORITY_UNAVAILABLE` (the production default authority returns None);
- `RECEIVER_FENCING_UNSUPPORTED` (the production default capability set is empty);
- a receiver that claims the capability but does not echo the generation → `UNCERTAIN
  FENCE_NOT_ACKNOWLEDGED`, never resent.

**Base commit.**
- Lowercase 40-hex.
- An existing git object (`cat-file -e`).
- An ancestor of the task branch head.
- Checks use read-only `GitWorkspaceService` helpers.

**Completion (never inferred from HEAD).** DONE only when all of these hold:
- TMCP state is DONE.
- TMCP task evidence includes `input_sent_at` plus `execution_accepted_at` or `running_confirmed`.
- A completion report exists, and its `request_key`, `pf_task_id`, `attempt`, `tmcp_task_id`,
  `branch` and `worktree` all equal the ledger row.
- The reported commit is 40-hex, exists, is not the base, descends from the base, and is an ancestor
  of the task branch head.
- The commit carries the trailer `ProjectFlow-Dispatch: <request_key>`.
- Otherwise the row stays non-DONE with an explicit code.
- Later commits on the branch make the evidence `STALE` (computed live).
- Open item: the report source. Extend the executor report (`completion_report_parser`, which
  already has `COMMIT_SHA`) with the identity fields; for now it is an injected callable.

**Slice 1 implemented** (separate draft PR, flag OFF, not wired):
`app/services/tmcp_dispatch_bridge.py`, tests `tests/test_tmcp_dispatch_bridge.py`.

Acceptance still open (slice 2, after #154):
- wire the bridge into `AutonomousExecutionService._launch` behind the flag;
- end-to-end on a disposable repo/session through a real controller.

## 6. DAG of follow-up work (checkpoints)

```
A  merge TMCP #164 (STATUS_PROBE_TIMEOUT)  ──► B  HP packet + 10 cold-start canary
C  land TMCP #154 (tmux fencing)           ──┐
D  PF bridge table + request_key (§5, flag OFF) ◄┘──► E  disposable-repo e2e: crash/restart/dedup/stale
F  TMCP follower canary (this PR) review    (independent; queue dormant)
G  fix pre-existing PF test_merge_reconciliation failure ──► H land PF #134
```

## 7. Rules kept

- No merge to main.
- No deploy or production restart.
- No global auto-dispatch or auto-merge.
- No approval bypass.
- No branch or PR deleted.
- No secrets read or printed.
- HP access was read-only SQLite only.

## 8. Status update 2026-12-05 (P0 Enterprise Harness lane, Claude on NEC1)

This is a re-audit against exact SHAs. All tests were scoped and run sequentially on NEC1, because its
RAM, swap and disk were under pressure; the full suite was not run. Logs are in
`~/workspace/p0h-20261205/logs/` on NEC1. Nothing was merged, deployed, restarted or enabled.

| Baseline | SHA |
|---|---|
| PF `main` | `fe93ffac22947c5ba033897a2b16f1fec7101c48` (#134 and #139 merged since §1) |
| TMCP `main` | `5af5c0ab978c69a69cd8cb5776330d545eab7238` (unchanged) |

### 8.1 P0 items, re-verified

| Item | PR / exact head | Evidence | Verdict |
|---|---|---|---|
| Receiver instance fencing (`session-pin-v1`) | TMCP #154 `a2830c7` (Codex, draft) | The PR's own scoped suites: 146 passed. Independent real-tmux tests (TMCP #172, `tests/test_pinned_fence_independent.py`): RED 12/12 on `8bb8bbd`, GREEN 12/12 on `a2830c7`. They cover server restart, a cross-session token, concurrent same-key requests (1 write), lost ACK then restart (no resend), malformed bodies and auth | PASS (code+test). **Not mergeable yet**: 9 commits behind main and no CI at the exact head |
| Stale generation (`pf-fence-v1`, D2) | TMCP #172 `a754545` (Claude, draft, base = #154) | `tests/test_pf_fence_v1.py`: RED 25/25 on `9434b74`. Scoped exact head: 425 passed. Covers all five D2 acceptance items. A cross-repo contract run of PF #138 `b62c0a6` against #172 `a754545` passed 8/8 | PASS (code+test), flag OFF. Not reviewed or merged |
| Fence authority (D1) | none | `orchestration_leases` has no `fence_generation` | **FAIL / open**. Owner: PF |
| Bridge slice 1 | PF #138 `b62c0a6` | 36 passed | PASS (unit). **New gap:** `reconcile` of an existing key never re-presents the fence. After a lease takeover, the receiver would freeze the task at `FENCE_SUPERSEDED`. Fix in slice 2 (re-`supervise` with the same key and the current fence) |
| Bridge wiring into `_launch` | none | — | **BLOCKED** on #154 merge, D1 and the slice 2 adopt fix |
| Follower TTL evidence + bounded recovery | TMCP #169 `461847d` (Claude) | `tests/test_follower_recovery.py` 31 passed. Scoped exact head: 343 passed. Typed causes: STATUS_PROBE_TIMEOUT / CONNECTION_LOST / SESSION_LOST / AUTH_EXPIRED (including Claude IDLE + /login) / DISPATCH_UNCERTAIN / …; checkpoint with no pane text; at most N durable re-follows, only after a confirmed dispatch; never an auto-retry when the outcome is uncertain | PASS (code+test), flag OFF. **Approval action surface:** a follow-up (owner decision) |
| STATUS_PROBE_TIMEOUT root fix | TMCP #164 `5453468` | Not re-run here | Unchanged: open and mergeable, not deployed |
| Criterion 10 (PR lifecycle) | PF #134 merged | `tests/test_merge_reconciliation.py` on `fe93ffa`: 13 passed, including the previously failing `test_done_ui_shows_verification_sandbox_action_when_supported` | PASS on NEC1. Not re-checked on Dell, and why it passes now is not established |

### 8.2 DAG (updated): owner and state

```
C  TMCP #154 rebase on main + exact-head CI + independent approve     [Codex]   OPEN   ─┐
C2 TMCP #172 review (D2 + independent #154 tests), restack after C    [Claude]  DRAFT  ─┤
D1 PF orchestration_leases.fence_generation (+ holder fence API)      [PF lane] TODO   ─┤
D2 PF #138 slice 2: adopt on reconcile, map fence.superseded → BLOCKED [Claude] TODO   ─┼─► E wire into _launch (flag OFF)
                                                                                         └─► F disposable-repo e2e via real controller
A  TMCP #164 review/merge ─► B HP packet + 10 cold-start canary        [owner]   OPEN
G  TMCP #169 review; approval surface decision                          [owner]   DRAFT
```

Enabling any live flag (`TERMINAL_MCP_PF_FENCE`, `queue.follower_expiry_evidence`, the PF bridge flag) needs
the admin's explicit approval and an isolated staging canary first.
