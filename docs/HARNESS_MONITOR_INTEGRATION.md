# Harness Monitor Bridge — 16/11/2026

The Harness release on Dell tracks the user's existing ChatGPT automations without
creating duplicate schedules or changing a paused task's enabled state.

## Inventory and current activation

The versioned file `config/harness_monitor_registry.json` inventories **25 existing
automations**. Three were enabled when imported:
- CDTM — goal: actual legal sellable product sources and evidence-based Facebook eligibility
- Screen Remote — goal: real iPhone/NEC/Brave YouTube native runtime acceptance
- Terminal MCP cleanup — goal: safely remove truly finished sessions without losing work

All other 22 are **PAUSED**. BrandAgent, Zalo Hub and Offline POS are among
those paused. Registration **never** resumes them. Reactivation is a separate
user action and requires refreshing the immutable goal binding.

## Dell operations

The bridge uses the same production Harness SQLite DB, not a separate task DB.
Use a clean checkout of the deployed ProjectFlow main branch.

~~~bash
cd /home/dell/workspace/projectflow-harness-main-20261115
PF=/home/dell/workspace/projectflow-workspace-manager/.venv/bin/python
TMCP=/home/dell/workspace/terminal-mcp/.venv/bin/python

# Idempotent first registration: 25 bindings, only 3 active
$PF scripts/harness_monitor_bridge.py bootstrap
$PF scripts/harness_monitor_bridge.py status
$PF scripts/harness_monitor_bridge.py status --automation-id 6af698c9a5308191899c6a7e013cee5f

# Read-only reconciliation of linked Terminal MCP task states.
$TMCP scripts/harness_monitor_bridge.py reconcile
~~~

The currently deployed `projectflow-harness-reconcile-staging.timer` runs every
five minutes. Integrate the additional bridge `reconcile` invocation into the
same service, not a second unlimited scheduled worker.

## Register a real child receipt

A monitor must inspect existing agent sessions/worktrees **first** and avoid
duplicate agent dispatch. Use the authoritative connected Terminal MCP
`terminal_turn(action=start)`, keeping its durable `task_id`. No task
receipt equals a running or finished worker.

Terminal MCP's *local Dell endpoint* cannot read all durable task IDs from the
ChatGPT-level central controller (observed `TASK_NOT_FOUND` for a task that
ChatGPT's Terminal MCP could read). There are two explicit modes:

- `register`: verified against the local MCP server. Rejects missing tasks.
- `register-attested`: caller supplies a **sanitized readback** produced by
  the central Terminal MCP tool, validated for matching task ID, target/session
  and agent. The provenance is `CENTRAL_ATTESTED`, **not** cryptographic
  verification. This records DISPATCHED only, never RUNNING_VERIFIED or DONE.

After a subsequent central tool check, `observe-attested` may record
NOT_RUNNING/BLOCKED/UNKNOWN/FAILED, but cannot certify RUNNING or business DONE
from forwarded JSON. Every failed task keeps `CLEANUP_PENDING` and occupies
the WIP slot. An actual project-specific independent acceptance verifier is
required before `DONE_VERIFIED`.

Example when a monitor already has a trusted Terminal MCP tool readback:

~~~bash
$TMCP scripts/harness_monitor_bridge.py register-attested \
  --automation-id '<exact id>' --task-id 'dt_...' \
  --session '<exact terminal session>' --agent codex --node dell-linux \
  --child-goal 'One atomic result' --dod 'One independent pass condition' \
  --ttl-seconds 86400 \
  --attestation-json '{"status":"OK","result":{"task":{"task_id":"dt_...","target":"<exact terminal session>","agent":"codex","mode":"agent","state":"RUNNING"}}}'
~~~

Never fabricate this JSON, and never copy secrets, account data or agent pane
content into it. If a valid central readback cannot be obtained, leave the
task UNREGISTERED/UNKNOWN; the original monitor can continue read-only
investigation, but must not report a Harness-enforced child as running.

## Guards

- Each enabled parent's main goal is pinned immutably with SHA-256 in SQLite.
  A changed goal/ref without an explicit migration fails closed.
- At most **two outstanding child tasks per main goal**; registered receipts
  and pending cleanup consume capacity. Task TTL must be 1–86400 seconds and
  cannot be reset by another check.
- The Terminal MCP cleanup automation has `observe_only` mode, so it cannot
  spawn new Harness child tasks.
- The bridge does not send messages, manipulate Brave/NEC, spend money, grant
  Zalo/Meta permissions, merge/deploy projects or destroy sessions.
- Paused automations are an **inventory snapshot**, not executable schedules.
  The actual ChatGPT automation settings remain authoritative.
- There is no unattended project-specific runtime acceptance for all 25
  automations. Only the Harness-owned coding pilot has E2E acceptance; wider
  multi-project acceptance requires each monitor's own verified DoD.

Tracking branch: `feat/harness-monitor-integration-20261116` in
`hungtranbkit/projectflow-workspace-manager`.


## Independent technical monitor-to-Harness acceptance (one-shot)

Run this only on trusted Dell, from a CLEAN deployed main checkout with the
existing Harness SQLite DB and user-systemd timer:

~~~bash
PF=/home/dell/workspace/projectflow-workspace-manager/.venv/bin/python
MAIN=/home/dell/workspace/projectflow-harness-main-20261115
cd "$MAIN"
$PF scripts/harness_monitor_canary.py --monitor-id 6af65f5c6cdc8191a2ecc2f47085bea6 --launch
$PF scripts/harness_monitor_canary.py --monitor-id 6af698c9a5308191899c6a7e013cee5f --launch
systemctl --user start projectflow-harness-reconcile-staging.service
$PF scripts/harness_monitor_bridge.py status
~~~

Each task writes a unique marker using the existing systemd-owned echo-probe
executor, testing only the monitor-to-immutable-goal-to-checkpoint and cleanup.
Child goal includes CANARY ONLY and project_DoD is NOT_TESTED_BY_CANARY.
It is NOT a CDTM source-license approval or a Screen Remote native hardware
acceptance, and it cannot authorize Facebook posts, browser control, spending,
permissions or a downstream merge/deploy.

Repeated launches never duplicate the same canary. Paused monitors and the
maintenance cleanup monitor are forbidden to start a canary.

## Fail-closed WIP invariant

A task reaching DONE_VERIFIED or FAILED now becomes CLEANUP_PENDING immediately;
it still consumes one of two parent WIP slots until independent cleanup proof.
EXPIRED behaves likewise. Even after cleanup, repeating the same child goal
with a new key is refused; a genuinely new scoped goal is required.

The service does not infer business completion from these canaries. Terminal
MCP controller task IDs may be invisible to the Dell local MCP endpoint;
CENTRAL_ATTESTED receipts are never cryptographic RUNNING/DONE proof.

## Durable managed dispatch when Terminal MCP queue is disabled (16/11/2026)

The Terminal MCP implementation maps `start` → `send` when its durable
queue feature is disabled. A returned `SUBMIT_CONFIRMED` in that mode **does
not contain a durable task_id**. Do not register it as an external Harness
child or call it RUNNING. This is expected server behavior, not proof that the
agent finished. The monitored project goal stays unchanged.

A reviewed enabled parent can now dispatch directly to Harness's durable,
systemd-owned local executor with a short CLI invocation; Terminal MCP only
transports this invocation. The Harness SQLite task ID and systemd unit are the
source of truth. The command refuses paused/maintenance monitors, a project
origin that differs from the locked registry, paths outside Dell workspace,
and anything other than a clean isolated harness/* branch. WIP and TTL guards
are provided by the same HarnessStore as other monitor children.

Safe technical read-only Codex E2E, with NO project business acceptance:

~~~bash
cd /home/dell/workspace/projectflow-harness-main-20261115
PF=/home/dell/workspace/projectflow-workspace-manager/.venv/bin/python
$PF scripts/harness_monitor_bridge.py launch-managed \
  --automation-id 6af698c9a5308191899c6a7e013cee5f \
  --child-goal 'CANARY ONLY: verify Screen Remote read-only Codex handoff' \
  --repo-dir /home/dell/workspace/harness-screen-agentpilot-20261116 \
  --executor codex \
  --proof-token HARNESS_SCREEN_REMOTE_CODEX_BRIDGE_20261116 \
  --ttl-seconds 180
systemctl --user start projectflow-harness-reconcile-staging.service
$PF scripts/harness_monitor_bridge.py status \
  --automation-id 6af698c9a5308191899c6a7e013cee5f
~~~

Only report DONE_VERIFIED + CLEANED_VERIFIED if the service has verified the
actual Codex output, unit completion, artifact hashes and cleanup. Even then
project_DoD remains NOT_TESTED_BY_CANARY: physical iPhone/NEC/Brave video and
audio acceptance is separate.

For a genuine atomic implementation task on an already-existing pytest
acceptance, use `--executor codex-task --test-path tests/test_*.py
--allowed-file existing_implementation.py`; this is restricted to a clean
harness/* branch of the reviewed monitor's exact GitHub repo and **does not
push/merge/deploy**. Only use it when a monitor has an explicit specific bug
and independent DoD. CDTM is primarily TypeScript and cannot use this pytest
executor directly; do not invent a Python acceptance test to bypass the gate.

At each monitor turn, check existing Harness status and existing agent
sessions before launching. Do not spawn canaries repeatedly or use a completed
technical probe as a business milestone.

## P0 repair: atomic service health + Zalo Hub Node/JDK21 QA (16/11/2026)

**Never rely on a green timer/service alone for business acceptance.** The
previous user unit used `ExecStartPost=-...harness_monitor_bridge.py reconcile`:
the leading minus caused systemd to ignore bridge errors. Replace that
configuration with a **single fail-closed ExecStart**:

```ini
[Service]
Type=oneshot
WorkingDirectory=/home/dell/workspace/projectflow-harness-main-20261115
ExecStart=/home/dell/workspace/terminal-mcp/.venv/bin/python /home/dell/workspace/projectflow-harness-main-20261115/scripts/harness_monitor_service.py --db /home/dell/.local/state/projectflow-harness/harness-mvp.db
NoNewPrivileges=true
UMask=0077
TimeoutStartSec=60
```

Do not add an ExecStartPost with an error-ignoring prefix. The entrypoint
runs the existing ownership-aware expiry/cleanup reconciler and the monitor
bridge sequentially; it returns nonzero if either stage fails. It writes
`~/.local/state/projectflow-harness/monitor-health.json` (owner-only)
with distinct `scheduler_healthy`, `bridge_healthy`, `agent_verified`,
`dispatch_unverified`, `stalled_children`, `cleanup_pending`,
`business_accepted` and error counters. The project business gate is NEVER
inferred from an automated systemd test. Persistent task errors remain
visible without pretending to cancel unknown controllers.

### Why Node/Java QA is a separate executor

Zalo Hub is Java/Android plus Node and cannot legitimately run under the
Python-only codex-task/pytest harness. The dedicated **QA-only** executor
`zgh-node-java-qa` accepts *only* the exact reviewed
`scripts/v2-source-integration-tests.sh` in an isolated clean `harness/*`
branch of `hungtranbkit/zalo-group-hub`. It reads a symlink-free snapshot
made from an immutable Git commit and uses the locally pinned Docker image ID
`sha256:06a9939e57531807f8d5fd76ce44b53165ffb7d7501d87ab10e285c20b1e971f`.
The image is never pulled at task time, networking is disabled, the container
runs as UID 65534, the input snapshot is bind-mounted read-only, and JDK21
and org.json test dependencies are mounted read-only. No Docker socket,
Zalo credentials, host home or live project filesystem is exposed.

A QA unit may compile and test inside a **container-only writable tmpfs**;
it cannot commit code, upload an APK, send a message, manipulate live WAL,
change owner PIN/grants, or prove device-level delivery. The acceptance
requires exit=0, immutable tracked source + script SHA, image identity,
test-output evidence, no worktree drift, stopped unit and verified cleanup.

```sh
cd /home/dell/workspace/projectflow-harness-main-20261115
PF=/home/dell/workspace/projectflow-workspace-manager/.venv/bin/python
$PF scripts/harness_monitor_bridge.py launch-managed \
  --automation-id Automation_eec08a5752d08191b3de371065c27320 \
  --child-goal 'QA ONLY: independent Node/JDK21 tests for reviewed ZGH V2 snapshot' \
  --repo-dir /home/dell/workspace/harness-zgh-nodejava-qa-20261116 \
  --executor zgh-node-java-qa \
  --test-path scripts/v2-source-integration-tests.sh \
  --ttl-seconds 300
systemctl --user start projectflow-harness-reconcile-staging.service
$PF scripts/harness_monitor_bridge.py status \
  --automation-id Automation_eec08a5752d08191b3de371065c27320
```

A previous test attempt FAIL is not overwritten. Each new run requires a
**different atomic child goal with a real fix**, not a reset of the old TTL.
When deploying this executor for the first time, update `main` and reload
the systemd service **before launching** it: an older reconciler cannot
verify the new QA task and must not be used concurrently. Unknown executor
types now fail closed with an actionable error rather than producing fake
FAILED/cleanup receipts.

### Stall and cleanup discipline

PID heartbeat proves a process exists, not useful progress. Harness now
persists last observed growth of the child's output log; a process with a
fresh live heartbeat but no log growth for over 10 minutes becomes `STALLED`
for investigation. Do not automatically terminate an unknown/dirty session.
The existing owned systemd unit still has its immutable hard TTL; expiry
stops only owned units and retains `CLEANUP_PENDING` until safe cleanup is
independently verified. WIP stays reserved until then. The health JSON
reports stale, unverified dispatch and pending cleanup for monitor action.

The existing ChatGPT automation schedules and Zalo Hub production runtime
are separate. Keep the original immutable goal and the A1a/A1b PR audit,
UI lease, receiver account and rollback acceptance gates. No QA runner test
is a production GO for missing text/image/video/file.

## Monitor Loop V5 — evidence-backed course correction (17/11/2026)

This operator rule applies to the **existing enabled monitoring automations**
listed under "Inventory and current activation" above (currently three: Screen
Remote P0, CDTM product sources, safe Terminal MCP session cleanup). Zalo Hub V229
is **PAUSED**; this rule covers it only after a separate user reactivation. It
operationalizes the existing `monitor-progress-report` and
`monitor-course-correction` skills; it does not create another monitor,
change any schedule, resume a paused automation or alter an immutable project
goal, permission, approval gate or production process.

### Evidence and cycle accounting

For each fresh, independently checked monitor cycle, distinguish:

- **business gate delta**: newly accepted gate(s) with independent runtime/
  legal-rights/business proof, acceptance date, weight and source. Only this
  changes the gate completion percentage.
- **useful execution delta**: independently verified failing/passing test,
  narrowed blocker, reproduced defect or real delivered artifact directly
  advancing the current failed gate. This may advance work without increasing
  gate percentage. Commit/PR alone, agent heartbeat, submitted task receipt,
  technical canary and repeated status comment do not prove business acceptance.
- **stagnation count**: consecutive distinct *verified monitoring cycles*
  with neither business delta nor useful execution delta. A scheduled tick
  with stale or missing readback does not count as evidence or reset it.
- **trajectory**: signed percent-point gaps to both the original immutable
  provisional baseline and current active projection. No invented progress
  or fabricated before/after gains. The seven-day target is a reference,
  **not** an owner-approved delivery deadline.

### Mandatory decision policy

| Verified trigger | Required action |
| --- | --- |
| A business gate passes | Record evidence and advance accepted percentage |
| Gate % remains flat but useful execution proof exists | Continue current atomic gate work, keep percentage flat; record next independent acceptance test |
| Two consecutive fresh cycles without accepted gate movement | Diagnose the lowest failed gate and execute one concrete hypothesis/test, without interrupting genuinely progressing agent work |
| Three consecutive cycles with neither useful execution nor gate delta, a gate verification time that a previous verified cycle recorded in its own evidence and that passed with no verification (never an assumed or unrecorded time), or a child at 12h with no useful delta | Change the authorized *tactic*, not the goal: record evidence-backed reasoning and one smaller independent testable task; no repeat submission, renaming or creating a new worker just to reset a clock |
| No authorized alternative or external approval/permission needed | Explicitly enter BLOCKED_EXTERNAL/NO_EXECUTABLE_WORK with exactly one owner action and an event condition for the next check; do not pretend to pivot |
| Child at 24h or expired | Block new work on that child, reconcile the owned process safely and retain WIP until CLEANED_VERIFIED; never reset TTL or delete uncertain work |
| Maintenance cleanup monitor with zero eligible sessions | NO_ACTION_REQUIRED; do not count normal quiet operation as project stagnation |

Every actual correction is append-only, retains the original diagonal, cites
the pre-correction signed gaps, starts the revised line at the **actual
accepted gate percent**, identifies a specific root-cause test and owner, and
sets its post-correction gap to UNKNOWN until a subsequent observation.
Do not record a correction unless the method really changes and independent
evidence justifies it. A passive status update is not a correction.

### One useful action per monitor turn

Choose exactly one **current failed gate → root-cause hypothesis → next atomic
step → independent DoD → owner/node → verification deadline → source**. Check
existing Terminal MCP tasks, sessions, worktrees and cleanup before dispatch.
Max two outstanding children per main goal, the same scope as the guard above (1 implementation, 1 independent QA);
their immutable TTL is <=24 hours, and pending cleanup still consumes WIP.
Never call a receipt RUNNING_VERIFIED, nor an agent canary business DONE.
Owner approvals, user privacy, dirty worktrees, Zalo data/WAL, native devices,
advertising permissions and security review all remain protected.

### Minimum mobile checkpoint

Record: goal text; gate pass count and accepted percent; planned-vs-actual
signed gap; last 3 fresh cycle outcomes and stagnation count; latest justified
correction and independently measured before/after result; current agent/WIP
and remaining TTL; **ĐÃ LÀM / ĐANG LÀM / SẼ LÀM** with one next independent
test; verified blocker and one owner action if needed. Inline report is
mandatory when a meaningful state transition, critical issue, deadline,
or user CHECK occurs. No notification spam on unchanged ticks.

The Harness `harness_monitor_report.py` output is only valid with a matching
automation ID, VERIFIED_READBACK and age <=900 seconds. Otherwise show
UNKNOWN; never reuse a stale percent or infer all agent sessions are idle from
HARNESS_ONLY WIP. This is an operational decision rule; it does not claim
deterministic backend enforcement until an independent executor/test has
demonstrated that enforcement.
