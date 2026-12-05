# Active Supervisor (opt-in, default OFF)

Owner-approved P0 slice: one small, reusable module that watches evidence that
already exists and raises **deduplicated, evidence-backed, actionable alerts**.
It runs no commands, grants nothing, merges and deploys nothing. ACTIVE mode can
propose a bounded correction from a fixed template. That correction is sent only
when the owner has approved it, the charter carries an unexpired task-scoped
authorization, and a guarded dispatcher is injected. No dispatcher is wired in
this build.

| Piece | Path |
|---|---|
| Engine + ledger | `app/services/active_supervisor.py` |
| Only writer (CLI) | `scripts/active_supervisor.py` (`ingest`, `harness`, `git`, `tick`, `decide`, `dispatch`, `alerts`, `packet`, `audit`) |
| Read-only inbox | `GET /supervisor`, `GET /supervisor/alerts/{id}`, `GET /api/supervisor/review` (`app/templates/supervisor.html`) |
| Isolated canary | `scripts/active_supervisor_canary.py` |
| Tests | `tests/test_active_supervisor.py` (required fast tier), `tests/test_b1_read_isolation.py` |
| Flag | `PROJECTFLOW_ACTIVE_SUPERVISOR=off|shadow|active` (unset = off) |
| Ledger | `PROJECTFLOW_SUPERVISOR_DB` or `<state_dir>/supervisor/ledger.sqlite3` (0600) |

## Audit: what already existed, and what this slice reuses (bases: PF `origin/main` fe93ffa, TMCP `origin/main` 5af5c0a)

| Existing piece | Where | How this slice uses it |
|---|---|---|
| Harness event ledger (`harness_tasks`/`harness_events`, states incl. `STALLED`, `BLOCKED`) | PF main `app/services/agent_harness_mvp.py` | Read-only event source (`harness_events()` adapter, `mode=ro`). Row ids become event ids, so a replay is a no-op. |
| PR governance ledger pattern (own SQLite, CLI-only writer, read-only `/governance`, single-user only) | PF main `app/services/pr_governance.py`, #134 | Same shape: `Ledger`, `BEGIN IMMEDIATE` transactions, hosted-mode 404, `Cache-Control: no-store`. `/supervisor` links back to `/governance`. |
| Monitor durable dispatch | PF #54 @00a768c9 (draft; `scripts/harness_monitor_bridge.py`) | Not touched. Its task receipts can be fed as `RECEIPT`/`DISPATCH` events. |
| Meta-Monitor ledger | PF #53 @63722f1f (draft) | Not touched or duplicated. It measures L1/L2/L3 metrics; this slice raises per-task alerts. |
| Orchestrator lease takeover / recovery | PF #92 (merged 44aabf33) | Unchanged. Lease state is fed in as `LEASE` events. |
| Bridge + fencing stack | PF #138 @8a0e3f75, #140–#145; TMCP #154 @a2830c76, #172 @62664850, #173 @96d7247b | Not modified. `STALE_LEASE` reads `LEASE` events with `holder`/`generation`/`expires_at`, which is the field shape of pf-fence v1/v2. |
| Home Repo | PF #146 @214e44d4 | Not touched. |
| TMCP Supervisor v1/v2 (durable attention events; guarded claim→decide→review→`execute_send`) | TMCP main `terminal_mcp/supervisor.py`, `supervisor2.py` | This is the **guarded dispatch** a correction must go through. The `dispatcher(request)` hook expects `{receipt_id, idempotency_key}` back. Wiring it needs the authenticated PF→TMCP write surface that does not exist yet (see Blockers). |
| TMCP approvals (`work_approvals`, `work_request_approval`/`work_approve`) | TMCP main `terminal_mcp/work_store.py:548`, `mcp_app.py:2589` | The source of `APPROVAL_REQUEST`/`APPROVAL_DECIDED` events (permission wait, `auth_required`). |
| Admin Inbox / Dot attention mail | TMCP #162 @27e24b45 (draft, OFF, no mail sender on dell/hp) | Not merged, so not depended on. The review packet is the payload #162 can carry later. |
| Task-scoped grants | TMCP #171 @2ef4f9ba (flag OFF) | The charter's `authorization` names `grant_id`/`scope:"task"`/`task_id`/`expires_at`. This slice checks that the authorization is present and unexpired. It never creates a grant. |
| Supervise fixes | TMCP #164 @5453468e, #165, #167 @785bcc60 (scoped confirm token), #169 @78bdd207 | Not modified. The confirmation idea is mirrored: `decide` requires `--confirm <alert dedupe-key prefix>`. |

## Architecture

```mermaid
flowchart LR
  subgraph Sources["Existing evidence (trusted by source)"]
    H[(Harness harness_events\nread-only)]
    T[TMCP task receipts\nwork_approvals]
    G[git commits\nsha + files]
    C[CI / test runs\nsha-bound]
    P[ProjectFlow / owner\nCHARTER, LEASE]
  end
  A[Agent text\nCOMPLETION_CLAIM, LOG\nUNTRUSTED] --> N
  H --> N
  T --> N
  G --> N
  C --> N
  P --> N
  N[normalize_event\nsource→kind allowlist\nrefuse, never repair] -->|one SQLite tx| L[(supervisor ledger\nsv_events unique event_id)]
  L --> F[fold → TaskState]
  F --> K{checks}
  K --> AL[(sv_alerts\ndedupe task+check+fingerprint\nrate limit, P0 never suppressed)]
  AL --> UI[/supervisor read-only inbox\nactions: View Diff, Audit, Architecture,\nRoot Cause, Correct Direction, Review,\nApprove/Reject/]
  AL --> PK[/api/supervisor/review\nstructured packet, pull-only,\nuntrusted text withheld/]
  AL -->|ACTIVE only| CP[(sv_corrections\nfixed template)]
  O[owner: scripts/active_supervisor.py decide\n--confirm key prefix] --> AU[(sv_audit)]
  O --> CP
  CP -->|APPROVED + task-scoped auth\n+ injected guarded dispatcher| D[TMCP supervisor2 guarded send\nNOT WIRED in this build]
  D -->|receipt_id + idempotency_key| CP
```

### Data flow

1. A source emits an event `{event_id, source, kind, task_id, at, actor?, data}` as a JSONL line to `ingest`, or through the Harness replay (`harness`).
2. The ingest channel is fixed by the caller, not by the event. Commits come only from `git --repo --range --task`, which derives SHA, files and time from the repository's object store with read-only git plumbing (argv, `shell=False`). Harness facts come only from `harness`, which reads the DB with `mode=ro`. Both are labelled `provenance: derived`. Every other feed (`ingest --source <ci|pf|owner|tmcp|agent>`) is labelled `provenance: attested`. An event whose `source` differs from its channel is refused with `SOURCE_CHANNEL_MISMATCH`, so an agent feed cannot self-label a git, CI, Harness or owner fact. The trust boundary is the local OS account that owns the 0600 ledger, the same as `scripts/pr_governance.py`. `normalize_event` then refuses unknown sources or kinds, a source asserting a kind it does not own (an agent cannot assert `COMMIT`, `TEST_RESULT` or `CHARTER`), naive timestamps, and evidence without a commit SHA or file list. Each refusal is written to `sv_audit` as `EVENT_REFUSED`.
3. In one `BEGIN IMMEDIATE` transaction:
   - Insert the event. The same `event_id` with the same payload returns `DUPLICATE`. The same id with a different payload returns `REFUSED EVENT_ID_REUSED`.
   - Fold the task's whole durable log.
   - Run the checks.
   - Upsert the alerts (an existing dedupe key only bumps `seen_count`).
   - Append to the audit and, in ACTIVE mode, propose corrections.

   A crash rolls back the whole transaction, and the retry is processed normally (`test_crash_mid_transaction_leaves_no_half_state`).
4. `tick` re-runs the time-based checks: stall, waiting input, unknown state, approval wait. Run it from the existing monitor timer once enabled.
5. The owner reads `/supervisor`, or pulls `/api/supervisor/review`, and decides with `decide --confirm`. Only the charter `owner` may resolve, dismiss, or approve/reject a correction; anyone may ACK. The local OS user is recorded in the audit.
6. `dispatch` re-checks the authorization's expiry after claiming the row (at the send boundary). It passes `not_after` to the receiver, so the receiver also refuses late sends. A crash after the receiver accepted leaves the row `SENDING`. The next run never resends it: it asks the receiver's `lookup(idempotency_key)` for the durable receipt and otherwise reports `SENDING_UNRESOLVED`.

### Checks (severity)

| Check | Sev | Fires when (evidence only) |
|---|---|---|
| `SENSITIVE_EDIT` | P0 | A commit touches DB/RBAC/workflow paths (`*migrations/*`, `*.sql`, `app/db.py`, `*authz*`, `*rbac*`, `*permission*`, `*grants*`, `.github/workflows/*`, …) that the charter does not name |
| `SCOPE_DRIFT` | P1 | A commit touches other files outside `allowed_paths` |
| `FALSE_COMPLETION` | P0 | A completion claim without: a commit, a passing test at head, green CI at head, or with the claimed SHA ≠ head. One alert per claim. |
| `CHARTER_MUTATION` | P0 | A second, different charter. It is refused and the first one stays authoritative. |
| `STALLED` | P1 | **Verified** only: the last two receipts are fresh (≤15 min), both RUNNING with a live process, and there has been no trusted progress for ≥45 min |
| `WAITING_INPUT` | P2 | The receipt is WAITING_INPUT/BLOCKED/AUTH_REQUIRED/PERMISSION_WAIT for ≥10 min. This is **not** a stall. |
| `AGENT_IDLE` | P2 | The pane is IDLE/EXITED/FINISHED, with no claim and no verified result |
| `STATE_UNKNOWN` | P2 | The receipt has been stale or unknown for ≥30 min. It is not called stalled. |
| `REPEATED_FAILED_FIX` | P1 | 3 or more consecutive commits fail tests (common failing tests listed) |
| `CI_REGRESSION` | P1 | A context that was SUCCESS on an earlier commit is FAILURE/ERROR on a later one |
| `BLOCKED_APPROVAL` | P2→P1 | An approval has been pending ≥30 min (P1 after 4 h) |
| `STALE_LEASE` | P1 | An actor writes after its lease expired or after another holder got the current lease |
| `CONCURRENT_CONFLICT` | P1 | Another unfinished task in the same repo changed the same files within 24 h |
| `PROMPT_INJECTION` | P1 | Untrusted text contains instruction-like content. The text is ignored and never executed. |

Rate limit: at most 5 new non-P0 alerts per task per hour. The rest are stored as `SUPPRESSED`, stay visible, and are never dropped. P0 alerts are never suppressed.

## Before / after

| | Before (main fe93ffa) | After (this PR, flag OFF by default) |
|---|---|---|
| Detecting a task drifting into `app/db.py`/RBAC | Nothing automatic; found at review | P0 alert with commit SHA, files, View Diff link |
| "Done" with no CI/tests at head | Caught only by #133's PR completion gate at merge time | P0 `FALSE_COMPLETION` as soon as the claim is made, listing the exact gaps |
| Stalled vs waiting vs unknown | Harness `STALLED` = RUNNING without fresh progress in one observation | Separate `STALLED` (two fresh receipts + 45 min), `WAITING_INPUT`, `AGENT_IDLE`, `STATE_UNKNOWN` |
| Duplicate alerts / replays | n/a | `event_id` unique, per-evidence alert dedupe, restart-safe |
| Correction | Manual | ACTIVE: fixed-template proposal → owner `decide --confirm` → guarded dispatch (not wired) with idempotency key + receipt |

## ChatGPT delivery: verified, and the fallback

- **Verified on TMCP main 5af5c0a:** `terminal_mcp/supervisor.py` (v1) and `supervisor2.py` state that no verified wake/callback mechanism to ChatGPT exists. `chatgpt_sidecar.py` is a request/response MCP surface. ChatGPT connectors only answer calls ChatGPT makes, so **ChatGPT does not receive unsolicited callbacks**, and this PR does not promise any.
- **Fallback, implemented:**
  - The pull packet `GET /api/supervisor/review` (or `scripts/active_supervisor.py packet`) has schema `pf-active-supervisor-v1/review-packet`. It contains `manual_review_required: true`, `automatic_actions_taken: []`, and per alert: severity, check, evidence refs, actions and the confirm prefix.
  - Untrusted text is withheld from the packet; only its sha256 is included.
  - ChatGPT (or the owner) reads the packet when asked, through an existing read path. Two examples are a Terminal MCP session that runs the CLI, and the owner pasting the packet.
- **Push later:** TMCP #162 (Dot attention mail) can carry the packet once a mail sender is installed and approved. That is not part of this PR.

## Acceptance criteria (all covered by tests)

1. With the flag OFF nothing is written. The CLI creates no file (`test_disabled_flag_records_nothing`).
2. A replayed or duplicate event is a no-op. A reused id with a different payload is refused and audited.
3. A restart rebuilds state from the durable log, with no duplicate alerts. A mid-transaction crash leaves no partial state.
4. Missing or untrusted evidence is refused and never counted as progress.
5. Scope drift is P1 and DB/RBAC edits are P0, unless the charter names the path.
6. A false completion lists its exact gaps. A true completion (commit, passing test and green CI at head) raises nothing.
7. Stalled is only ever verified; idle, input and unknown are named separately. Permission wait escalates from P2 to P1 once.
8. Stale-lease writers and concurrent same-file work are flagged with the other task id.
9. Prompt injection in logs is flagged, shown only as a bounded and hashed excerpt in the UI, withheld from the packet, and never placed in a correction.
10. A correction is proposed only in ACTIVE mode, capped at 2 per task, and needs a confirmed owner approval. It is dispatched once, with an idempotency key and receipt. An unconfirmed receipt is `DISPATCH_UNCONFIRMED` and is never resent automatically. These cases are each refused: no task-scoped authorization, an expired authorization, a non-ACTIVE mode, and no dispatcher.
11. A feed cannot impersonate another source, a non-owner cannot approve, auth/dependency/CSRF files are P0, an authorization that expires between check and send blocks the send, and a crash while sending is recovered by lookup and never resent (Codex review round 1).
12. Hosted mode (`AUTH_MODE=required`) serves no supervisor route (404 for every role).

## Rollback

- Unset `PROJECTFLOW_ACTIVE_SUPERVISOR` (the default). Every write command then returns `DISABLED`.
- The routes only read an existing ledger; with none, they show an empty state.
- To remove all data, delete `<state_dir>/supervisor/ledger.sqlite3`. No ProjectFlow DB migration was added and no existing table was changed.
- A code rollback is a plain revert of this PR's commit.

## Trust boundary and accepted risk (Codex review round 2)

- **Commit evidence and Harness state** are derived from ground truth, so a feed cannot fabricate a commit or its file list.
- **`ci`, `pf`, `owner` and `tmcp` feeds and the `--by` identity** are *attested* by whoever runs the CLI as the local OS account that owns the 0600 ledger. On Dell, agents run as that same account. Any process with that account can also write the SQLite file directly, so an in-process check cannot authenticate the operator.
- This is the same accepted limit as #134's shared-login risk (#127). What exists today:
  - provenance labels on every event
  - the owner must match the charter
  - a typed `--confirm` dedupe-key prefix
  - the OS user is recorded in the audit
  - nothing is ever dispatched without a guarded receiver that enforces the task-scoped grant
- **Real fix (not in this slice):**
  - run agents under a separate OS identity or sandbox (the #127/#171 direction), so the ledger is not writable by them
  - read CI from GitHub statuses with a read-only adapter
  - authenticate owner decisions through the TMCP scoped confirm token (#167) or the PF auth session

## Blockers and next actions

- **Guarded dispatch is not wired (AUTHENTICATED_WRITE_SURFACE_ABSENT).** PF has no authenticated write path to TMCP `supervisor2`, and that path is still a proposal in PF #137. Until it exists, ACTIVE mode stops at an approved proposal and the `dispatch` command reports `GUARDED_DISPATCH_UNAVAILABLE`.
- **Enabling shadow mode on Dell needs owner approval.** It means `PROJECTFLOW_ACTIVE_SUPERVISOR=shadow` plus a `tick`/`harness` step in the existing monitor timer (`scripts/harness_monitor_service.py`).
- **Charters must be emitted by the PF task contract.** Today a charter is an explicit `CHARTER` event. The next slice maps the V2 task contract (objective, scope, acceptance) to one at dispatch time.
