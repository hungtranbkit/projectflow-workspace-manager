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
| Follower TTL | `StartedTaskFollower` dropped its thread at `TTL_EXPIRED` (default 900 s) with only the return value: no log, no event. The task stays active with nobody ticking (QueueLoop is OFF). Runtime: the queue has been dormant since 2026-10-08, so this is a **latent** gap with no live impact | FAIL (latent) | Canary in the TMCP companion PR: `queue.follower_expiry_evidence` (default **OFF**) records one durable `FOLLOWER_TTL_EXPIRED` event. Without the flag it adds a WARNING log only |
| Bridge ID mapping | PF `harness_tasks.external_task_id` + `scripts/harness_monitor_bridge.py` map a monitor goal to a TMCP receipt. **AutonomousExecutionService has no mapping**: it launches local PTYs | FAIL | Spec §5 (no code) |
| Idempotency | TMCP direct tasks: PASS. PF→TMCP request_key derivation: undefined | partial | Spec §5 |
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

## 5. Bridge spec (proposed, not implemented)

```
pf_dispatch(task_id, workspace_id, attempt, head_commit):
  request_key  = "pf:{task_id}:{workspace_id}:{attempt}"        # stable across PF retries
  PF row       = tmcp_dispatches(task_id, workspace_id, attempt, request_key UNIQUE,
                                 tmcp_task_id NULL, base_commit, state=PREPARED)   # persist BEFORE call
  call         = terminal_turn start(target, text, request_key)  # TMCP dedups on idempotency_key
  on receipt   → UPDATE state=DISPATCHED, tmcp_task_id=dt_…  (only if lease still current)
  on timeout   → state=UNCERTAIN; reconcile by GET task by request_key, never resend blindly
  completion   = TMCP DONE + PF observes branch HEAD == commit named in the completion report
                 → evidence row pinned to that commit; a later commit makes it STALE (existing rule)
```

Acceptance for a future implementation:
- crash between PREPARED and DISPATCHED → restart finds one TMCP task, not two;
- lease lost mid-dispatch → no send;
- a stale commit flips PASS to STALE;
- a TMCP BLOCKED marker surfaces as a PF blocking_reason;
- the `PROJECT_CONTEXT.md` handoff is written.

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
