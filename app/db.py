from __future__ import annotations

import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from app.services.request_memo import RequestMemo

# Upper bound for any orchestration lease TTL (about 31.7 years). Larger values
# fail closed in acquire/renew instead of overflowing `now + ttl` (#140 review r1 P2).
MAX_LEASE_TTL_SECONDS = 10**9

# Versioned, additive migrations. Each entry is (version, sql). Applied in
# order, once, tracked in schema_migrations -- a fresh DB applies all of
# them; an existing local dev DB only applies whichever versions it is
# missing. Never edit an already-shipped migration's SQL after it has been
# released; add a new version instead (same discipline as any other
# project's Alembic-style migrations in this workspace).
MIGRATIONS: list[tuple[int, str]] = [
    (1, """
CREATE TABLE IF NOT EXISTS repositories(id INTEGER PRIMARY KEY, repo_name TEXT NOT NULL, repo_path TEXT NOT NULL UNIQUE, enabled INTEGER NOT NULL DEFAULT 1, default_branch TEXT NOT NULL DEFAULT 'main', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS agent_workspaces(id INTEGER PRIMARY KEY, repository_id INTEGER NOT NULL REFERENCES repositories(id), agent TEXT NOT NULL, task_name TEXT NOT NULL, branch TEXT NOT NULL UNIQUE, worktree_path TEXT NOT NULL UNIQUE, base_branch TEXT NOT NULL, base_commit TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'CREATED', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_commit TEXT, ready_for_integration INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '', closed_at TEXT);
CREATE TABLE IF NOT EXISTS integration_workspaces(id INTEGER PRIMARY KEY, repository_id INTEGER NOT NULL REFERENCES repositories(id), name TEXT NOT NULL, branch TEXT NOT NULL UNIQUE, worktree_path TEXT NOT NULL UNIQUE, base_branch TEXT NOT NULL, base_commit TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'CREATED', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, ready_for_main INTEGER NOT NULL DEFAULT 0, verified_commit TEXT, verified_at TEXT, closed_at TEXT);
CREATE TABLE IF NOT EXISTS integration_sources(integration_id INTEGER NOT NULL REFERENCES integration_workspaces(id), workspace_id INTEGER NOT NULL REFERENCES agent_workspaces(id), merged_commit TEXT, merged_at TEXT, PRIMARY KEY(integration_id, workspace_id));
CREATE TABLE IF NOT EXISTS test_runs(id INTEGER PRIMARY KEY, workspace_type TEXT NOT NULL, workspace_id INTEGER NOT NULL, command TEXT NOT NULL, stage TEXT NOT NULL, started_at TEXT, finished_at TEXT, exit_code INTEGER, status TEXT NOT NULL DEFAULT 'QUEUED', stdout_tail TEXT NOT NULL DEFAULT '', stderr_tail TEXT NOT NULL DEFAULT '', tested_commit TEXT);
CREATE TABLE IF NOT EXISTS workspace_events(id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_id INTEGER NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_agent_active ON agent_workspaces(status);
CREATE INDEX IF NOT EXISTS idx_test_entity ON test_runs(workspace_type, workspace_id);
"""),
    # V2: Sandbox & Cross-Repo Integration -- Task spans many AgentWorkspaces
    # (each still exactly one repo/branch/worktree) and coordinates many
    # per-repo integration_workspaces (now "repo integrations") under one
    # task_integrations row. Sandbox is the runtime layer, independent of
    # both: an AgentWorkspace may own zero-or-one sandbox, a task_integration
    # owns exactly one (never reuses an agent's).
    (2, """
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'OPEN',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  merged_at TEXT, cleanup_eligible_at TEXT, closed_at TEXT
);
CREATE TABLE IF NOT EXISTS task_integrations(
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
  status TEXT NOT NULL DEFAULT 'CREATED',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  ready_for_main INTEGER NOT NULL DEFAULT 0, verified_at TEXT
);
CREATE TABLE IF NOT EXISTS sandboxes(
  id INTEGER PRIMARY KEY,
  task_id INTEGER REFERENCES tasks(id),
  repository_id INTEGER REFERENCES repositories(id),
  owner_type TEXT NOT NULL,
  owner_id INTEGER NOT NULL,
  sandbox_slug TEXT NOT NULL UNIQUE,
  profile TEXT NOT NULL DEFAULT 'NONE',
  runtime_type TEXT NOT NULL DEFAULT 'docker-compose',
  compose_project TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'CREATED',
  worktree_path TEXT,
  environment_path TEXT,
  source_manifest_json TEXT NOT NULL DEFAULT '{}',
  health_status TEXT NOT NULL DEFAULT 'UNKNOWN',
  last_health_check TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at TEXT, stopped_at TEXT,
  cleanup_eligible_at TEXT, cleaned_at TEXT,
  error_code TEXT, error_message TEXT
);
CREATE TABLE IF NOT EXISTS sandbox_sources(
  id INTEGER PRIMARY KEY, sandbox_id INTEGER NOT NULL REFERENCES sandboxes(id),
  repository_id INTEGER NOT NULL REFERENCES repositories(id),
  role TEXT NOT NULL, branch TEXT NOT NULL, commit_sha TEXT NOT NULL, worktree_path TEXT NOT NULL,
  source_type TEXT NOT NULL DEFAULT 'AGENT_WORKSPACE',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sandbox_ports(
  id INTEGER PRIMARY KEY, sandbox_id INTEGER NOT NULL REFERENCES sandboxes(id),
  service TEXT NOT NULL, host_port INTEGER NOT NULL, container_port INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  released_at TEXT,
  UNIQUE(sandbox_id, service)
);
CREATE TABLE IF NOT EXISTS sandbox_operations(
  id INTEGER PRIMARY KEY, sandbox_id INTEGER NOT NULL REFERENCES sandboxes(id),
  operation_type TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'RUNNING',
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, finished_at TEXT,
  exit_code INTEGER, stdout_tail TEXT NOT NULL DEFAULT '', stderr_tail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS hardware_test_results(
  id INTEGER PRIMARY KEY, sandbox_id INTEGER NOT NULL REFERENCES sandboxes(id),
  result TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sandbox_owner ON sandboxes(owner_type, owner_id);
CREATE INDEX IF NOT EXISTS idx_sandbox_task ON sandboxes(task_id);
CREATE INDEX IF NOT EXISTS idx_sandbox_cleanup ON sandboxes(status, cleanup_eligible_at);
CREATE INDEX IF NOT EXISTS idx_sandbox_source_sandbox ON sandbox_sources(sandbox_id);
CREATE INDEX IF NOT EXISTS idx_sandbox_port_sandbox ON sandbox_ports(sandbox_id);
CREATE INDEX IF NOT EXISTS idx_sandbox_op_sandbox ON sandbox_operations(sandbox_id);
"""),
    # V3: additive columns linking the existing single-repo entities into
    # the new task model. Nullable/zero-default so every pre-V2 row (and
    # every existing test fixture) keeps working unchanged -- a workspace
    # or repo-integration with no task_id is simply not part of a Task yet.
    (3, """
ALTER TABLE agent_workspaces ADD COLUMN task_id INTEGER REFERENCES tasks(id);
ALTER TABLE agent_workspaces ADD COLUMN role TEXT NOT NULL DEFAULT '';
ALTER TABLE agent_workspaces ADD COLUMN sandbox_profile TEXT;
ALTER TABLE integration_workspaces ADD COLUMN task_integration_id INTEGER REFERENCES task_integrations(id);
ALTER TABLE tasks ADD COLUMN default_sandbox_profile TEXT;
CREATE INDEX IF NOT EXISTS idx_agent_task ON agent_workspaces(task_id);
CREATE INDEX IF NOT EXISTS idx_integration_task_integration ON integration_workspaces(task_integration_id);
"""),
    # V4: Verification UX. Two new, purely additive tables -- no existing
    # column gains a second meaning. A verification_reports row is the
    # agent's own completion report (WORK_STATUS/WHAT_CHANGED/HOW_TO_VERIFY/
    # EXPECTED_RESULT/TEST_DATA/RISKS -- see templates/agent-completion-
    # report.md); workspace_id NULL means it is the Task-level note,
    # workspace_id set means a workspace-specific addition. A
    # manual_verifications row is a human's PASS/FAIL against one exact
    # sandbox_id at one exact source_commit -- staleness is never stored,
    # it is recomputed by comparing source_commit to the source branch's
    # current git HEAD at render time (the same way sandbox staleness
    # already works), so there is no second copy of "is it still valid".
    (4, """
CREATE TABLE IF NOT EXISTS verification_reports(
  id INTEGER PRIMARY KEY,
  task_id INTEGER REFERENCES tasks(id),
  workspace_id INTEGER REFERENCES agent_workspaces(id),
  work_status TEXT NOT NULL DEFAULT 'READY',
  what_changed TEXT NOT NULL DEFAULT '',
  automated_tests TEXT NOT NULL DEFAULT '',
  how_to_verify TEXT NOT NULL DEFAULT '',
  expected_result TEXT NOT NULL DEFAULT '',
  test_data TEXT NOT NULL DEFAULT '',
  runtime_requirements TEXT NOT NULL DEFAULT 'NONE',
  risks TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS manual_verifications(
  id INTEGER PRIMARY KEY,
  task_id INTEGER REFERENCES tasks(id),
  workspace_id INTEGER REFERENCES agent_workspaces(id),
  sandbox_id INTEGER NOT NULL REFERENCES sandboxes(id),
  result TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  source_commit TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_verification_task ON verification_reports(task_id);
CREATE INDEX IF NOT EXISTS idx_verification_workspace ON verification_reports(workspace_id);
CREATE INDEX IF NOT EXISTS idx_manual_verif_sandbox ON manual_verifications(sandbox_id);
CREATE INDEX IF NOT EXISTS idx_manual_verif_workspace ON manual_verifications(workspace_id);
"""),
    # V5: task-first control plane. tasks.status now moves through an
    # explicit BACKLOG->PREPARE->DEVELOPMENT->REVIEW->QA->INTEGRATION->
    # READY_FOR_MAIN->MERGED->CLOSED (+CANCELLED) lifecycle -- a Task can
    # sit in BACKLOG with no branch/worktree/sandbox at all until
    # explicitly selected. Old rows (OPEN/IN_PROGRESS/READY_FOR_INTEGRATION/
    # INTEGRATING/TESTING) keep their existing string; app/main.py maps them
    # for display (normalize_task_status) rather than rewriting history.
    # review_status/qa_status/review_commit live on agent_workspaces (a
    # discrete recorded decision, like manual_verifications already is)
    # so per-workspace gate state is never a second guess derived
    # elsewhere. AgentSession is the new real entity behind the web
    # terminal: one row per PTY-backed agent process, cwd always pinned to
    # a registered Agent Workspace worktree, never a browser-supplied path.
    (5, """
ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'NORMAL';
ALTER TABLE tasks ADD COLUMN tags TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN repo_scope_id INTEGER REFERENCES repositories(id);
ALTER TABLE tasks ADD COLUMN notes TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN risk_profile TEXT NOT NULL DEFAULT 'NORMAL';
ALTER TABLE tasks ADD COLUMN brief_goal TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN brief_context TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN brief_requirements TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN brief_acceptance_criteria TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN brief_out_of_scope TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN brief_test_plan TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN brief_risks TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN agent_prompt TEXT NOT NULL DEFAULT '';
ALTER TABLE agent_workspaces ADD COLUMN reviewer_agent TEXT;
ALTER TABLE agent_workspaces ADD COLUMN review_status TEXT;
ALTER TABLE agent_workspaces ADD COLUMN review_notes TEXT NOT NULL DEFAULT '';
ALTER TABLE agent_workspaces ADD COLUMN review_commit TEXT;
ALTER TABLE agent_workspaces ADD COLUMN tester_agent TEXT;
ALTER TABLE agent_workspaces ADD COLUMN qa_status TEXT;
ALTER TABLE agent_workspaces ADD COLUMN qa_notes TEXT NOT NULL DEFAULT '';
ALTER TABLE verification_reports ADD COLUMN files_changed TEXT NOT NULL DEFAULT '';
ALTER TABLE verification_reports ADD COLUMN tests_run TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS agent_sessions(
  id INTEGER PRIMARY KEY,
  task_id INTEGER REFERENCES tasks(id),
  workspace_id INTEGER NOT NULL REFERENCES agent_workspaces(id),
  agent TEXT NOT NULL,
  command_profile TEXT NOT NULL,
  cwd TEXT NOT NULL,
  pid INTEGER,
  status TEXT NOT NULL DEFAULT 'STARTING',
  mode TEXT NOT NULL DEFAULT 'INTERACTIVE',
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_activity_at TEXT,
  exited_at TEXT,
  exit_code INTEGER,
  transcript_tail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_workspace ON agent_sessions(workspace_id);
CREATE INDEX IF NOT EXISTS idx_agent_sessions_status ON agent_sessions(status);
"""),
    # V6: Task Lifecycle & Gate Model Refactor. tasks.status is reduced to
    # three PERSISTED values from here on -- BACKLOG / ACTIVE / CANCELLED.
    # BLOCKED / READY_FOR_MAIN / DONE are never written to this column;
    # TaskDecisionService computes them live from real child evidence on
    # every read (the same fix already applied twice before in this
    # codebase's history to task_integrations.ready_for_main and the V5
    # Kanban column -- a status a route can forget to update is a status
    # that WILL drift). review_runs/qa_runs are real history tables (never
    # overwritten -- old evidence stays queryable) replacing the single
    # mutable reviewer_agent/review_status/... columns V5 added directly
    # on agent_workspaces; those columns are left in place, unused by any
    # new code, and their last known values are copied into one seed
    # review_runs/qa_runs row each so V5 evidence is not silently lost.
    # merge_records makes cross-repo partial-merge tracking real: Task
    # DONE is a fact derived from every REQUIRED repo's MergeRecord being
    # MERGED, never a single "Mark Merged" click for the whole Task.
    (6, """
ALTER TABLE tasks ADD COLUMN brief_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE tasks ADD COLUMN legacy_status TEXT;
ALTER TABLE tasks ADD COLUMN needs_reconciliation INTEGER NOT NULL DEFAULT 0;
-- Section 13: Builder completion is pinned to the exact commit and Brief
-- version at submission time, so a later commit or Brief edit can make a
-- downstream Review/QA PASS stale without rewriting the report itself.
ALTER TABLE verification_reports ADD COLUMN commit_sha TEXT;
ALTER TABLE verification_reports ADD COLUMN brief_version INTEGER;
CREATE TABLE IF NOT EXISTS review_runs(
  id INTEGER PRIMARY KEY,
  task_id INTEGER REFERENCES tasks(id),
  workspace_id INTEGER REFERENCES agent_workspaces(id),
  integration_id INTEGER REFERENCES integration_workspaces(id),
  reviewer_type TEXT NOT NULL DEFAULT 'BUILDER_WORKSPACE',
  reviewer_agent TEXT,
  brief_version INTEGER,
  reviewed_commit TEXT,
  status TEXT NOT NULL DEFAULT 'PENDING',
  findings TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT
);
CREATE TABLE IF NOT EXISTS qa_runs(
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  workspace_id INTEGER REFERENCES agent_workspaces(id),
  brief_version INTEGER,
  source_manifest TEXT NOT NULL DEFAULT '{}',
  sandbox_id INTEGER REFERENCES sandboxes(id),
  tester_agent TEXT,
  status TEXT NOT NULL DEFAULT 'PENDING',
  automated_results TEXT NOT NULL DEFAULT '',
  manual_result TEXT,
  hardware_result TEXT,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT
);
CREATE TABLE IF NOT EXISTS merge_records(
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  repository_id INTEGER NOT NULL REFERENCES repositories(id),
  required INTEGER NOT NULL DEFAULT 1,
  integration_branch TEXT,
  pr_ref TEXT,
  merge_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
  merged_commit TEXT,
  merged_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(task_id, repository_id)
);
CREATE TABLE IF NOT EXISTS prompts(
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  workspace_id INTEGER REFERENCES agent_workspaces(id),
  prompt_type TEXT NOT NULL,
  brief_version INTEGER NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  generated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_review_runs_workspace ON review_runs(workspace_id);
CREATE INDEX IF NOT EXISTS idx_review_runs_task ON review_runs(task_id);
CREATE INDEX IF NOT EXISTS idx_qa_runs_task ON qa_runs(task_id);
CREATE INDEX IF NOT EXISTS idx_merge_records_task ON merge_records(task_id);
CREATE INDEX IF NOT EXISTS idx_prompts_task ON prompts(task_id);

-- Seed review_runs/qa_runs from V5's single-row columns so existing
-- evidence survives as real history instead of being dropped.
INSERT INTO review_runs(task_id,workspace_id,reviewer_type,reviewer_agent,reviewed_commit,status,findings,created_at)
  SELECT task_id,id,'BUILDER_WORKSPACE',reviewer_agent,review_commit,COALESCE(review_status,'PENDING'),COALESCE(review_notes,''),updated_at
  FROM agent_workspaces WHERE reviewer_agent IS NOT NULL;
INSERT INTO qa_runs(task_id,workspace_id,tester_agent,status,notes,created_at)
  SELECT task_id,id,tester_agent,COALESCE(qa_status,'PENDING'),COALESCE(qa_notes,''),updated_at
  FROM agent_workspaces WHERE tester_agent IS NOT NULL AND task_id IS NOT NULL;

-- Required MergeRecord per distinct repository already represented by a
-- Task's Builder Workspaces, so cross-repo merge tracking exists for
-- every Task carried over from before this phase.
INSERT OR IGNORE INTO merge_records(task_id,repository_id,required,merge_status)
  SELECT DISTINCT task_id,repository_id,1,'NOT_STARTED' FROM agent_workspaces WHERE task_id IS NOT NULL;
UPDATE merge_records SET merge_status='MERGED',merged_at=CURRENT_TIMESTAMP
  WHERE task_id IN (SELECT id FROM tasks WHERE status IN ('MERGED','CLOSED'));

-- Collapse the old, much larger status vocabulary into the three values
-- this column holds from now on. BLOCKED/READY_FOR_MAIN/DONE are NEVER
-- written here -- they are always computed live by TaskDecisionService.
-- A legacy MERGED/CLOSED task becomes ACTIVE with its merge_records
-- already marked MERGED above, so the decision engine derives DONE for
-- it on the very next read -- exactly the same evidence-based path a
-- brand new Task reaches DONE through, not a special-cased status value.
UPDATE tasks SET legacy_status=status WHERE legacy_status IS NULL;
UPDATE tasks SET status='BACKLOG' WHERE status IN ('OPEN');
UPDATE tasks SET status='ACTIVE' WHERE status IN ('PREPARE','IN_PROGRESS','READY_FOR_INTEGRATION','INTEGRATING','TESTING','MERGED','CLOSED');
UPDATE tasks SET needs_reconciliation=1 WHERE legacy_status IN ('MERGED','CLOSED','READY_FOR_INTEGRATION','INTEGRATING','TESTING');
-- BACKLOG/ACTIVE/CANCELLED rows were already valid values and pass through unchanged.
"""),
    (7, """
-- Prompt-first Task creation UX: the single Implementation Prompt field
-- that replaces the structured Brief form as the primary way to describe
-- a Task. Deliberately reuses `brief_version` as the version counter for
-- this field too (bumped on every actual content change, same as the old
-- structured brief_* fields already did) instead of adding a second,
-- parallel "prompt_version" column -- TaskDecisionService.builder_view()
-- already treats brief_version as "the version of whatever currently
-- defines this Task's intent" and flips a pinned Review/QA row to STALE
-- the moment it moves, so this staleness cascade needs no code change.
-- Existing rows default to '' (empty), which is exactly what makes
-- render_agent_prompt() take the legacy structured-brief rendering path
-- for every Task that already existed before this migration -- old
-- structured tasks keep behaving exactly as before, unchanged.
ALTER TABLE tasks ADD COLUMN implementation_prompt TEXT NOT NULL DEFAULT '';
"""),
    (8, """
-- Builder execution UX: optional, per-Builder-Workspace extra
-- instructions layered on top of the Task's own effective prompt (Title
-- fallback or Implementation Prompt) -- e.g. "Backend: add API support
-- only." vs "Firmware: consume the new API from ESP." on the same Task.
-- Never required; empty means "use the Task prompt alone". Not
-- separately versioned -- it has no Review/QA staleness implications of
-- its own beyond what brief_version already covers for the shared intent.
ALTER TABLE agent_workspaces ADD COLUMN builder_instructions TEXT NOT NULL DEFAULT '';
"""),
    # V9: real prompt delivery + evidence-backed baseline waiver model
    # (Task #5 demo gaps). agent_sessions gains prompt_status (PENDING/
    # DELIVERED/FAILED) so 'Agent RUNNING' is never conflated with 'prompt
    # actually delivered' -- prompt_version/prompt_sha256/prompt_source
    # are a point-in-time audit snapshot of exactly what was sent, never
    # recomputed after the fact. baseline_failure_evidence is only ever
    # written after a REAL reproduction run against the Task's own base
    # commit (never inferred from "looks unrelated"). gate_waivers is an
    # explicit, audited, per-failure-fingerprint exception -- never a
    # blanket "ignore tests"; a fingerprint mismatch (source changed,
    # failure changed) makes a stored waiver simply not match anymore,
    # rather than needing a second "still valid?" flag to maintain.
    (9, """
ALTER TABLE agent_sessions ADD COLUMN prompt_status TEXT NOT NULL DEFAULT 'PENDING';
ALTER TABLE agent_sessions ADD COLUMN prompt_version INTEGER;
ALTER TABLE agent_sessions ADD COLUMN prompt_sha256 TEXT;
ALTER TABLE agent_sessions ADD COLUMN prompt_source TEXT;
ALTER TABLE agent_sessions ADD COLUMN delivered_at TEXT;
CREATE TABLE IF NOT EXISTS baseline_failure_evidence(
  id INTEGER PRIMARY KEY,
  repository_id INTEGER NOT NULL REFERENCES repositories(id),
  base_commit TEXT NOT NULL,
  gate TEXT NOT NULL,
  test_identifier TEXT NOT NULL,
  failure_fingerprint TEXT NOT NULL,
  baseline_run_id INTEGER REFERENCES test_runs(id),
  first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  evidence TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_baseline_evidence_lookup ON baseline_failure_evidence(repository_id, base_commit, gate, test_identifier);
CREATE TABLE IF NOT EXISTS gate_waivers(
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  integration_id INTEGER REFERENCES integration_workspaces(id),
  gate TEXT NOT NULL,
  test_identifier TEXT NOT NULL,
  failure_fingerprint TEXT NOT NULL,
  baseline_commit TEXT NOT NULL,
  baseline_run_id INTEGER REFERENCES test_runs(id),
  integration_run_id INTEGER REFERENCES test_runs(id),
  reason TEXT NOT NULL DEFAULT '',
  approved_by TEXT NOT NULL DEFAULT '',
  approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_gate_waivers_task ON gate_waivers(task_id);
CREATE INDEX IF NOT EXISTS idx_gate_waivers_integration ON gate_waivers(integration_id,gate,test_identifier);
"""),
    # V10: real GitHub-backed merge execution. merge_records grows real
    # PR/CI/mergeability tracking fields, all of them a live snapshot
    # from the last successful `gh pr view` (never hand-typed) --
    # `verified_commit`/`source_branch`/`target_branch` are pinned at
    # Create PR time so staleness (a later commit landing on the source
    # branch) is a real, detectable fact, never assumed current.
    # merge_status keeps its existing small vocabulary
    # (NOT_STARTED/PR_OPEN/MERGED/FAILED/CONFLICT) -- pr_state/ci_status/
    # mergeability are the NEW, separate, more granular live signals a
    # route/template reads to compute the exact merge-blocker reason,
    # never re-derived ad hoc.
    (10, """
ALTER TABLE merge_records ADD COLUMN pr_number INTEGER;
ALTER TABLE merge_records ADD COLUMN pr_url TEXT;
ALTER TABLE merge_records ADD COLUMN pr_state TEXT;
ALTER TABLE merge_records ADD COLUMN ci_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE merge_records ADD COLUMN mergeability TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE merge_records ADD COLUMN merge_state_status TEXT;
ALTER TABLE merge_records ADD COLUMN head_sha TEXT;
ALTER TABLE merge_records ADD COLUMN base_branch TEXT;
ALTER TABLE merge_records ADD COLUMN source_branch TEXT;
ALTER TABLE merge_records ADD COLUMN verified_commit TEXT;
ALTER TABLE merge_records ADD COLUMN merge_strategy TEXT NOT NULL DEFAULT 'MERGE_COMMIT';
ALTER TABLE merge_records ADD COLUMN last_synced_at TEXT;
ALTER TABLE merge_records ADD COLUMN external_merge_reason TEXT;
"""),
    # V11: real "Push Integration Branch" action. integration_workspaces
    # gains its own small, integration-scoped push state -- deliberately
    # NOT a new Task lifecycle status (section 5): local HEAD is always
    # read live via git, never stored; last_pushed_head/push_status/
    # pushed_at/push_error are the only new persisted facts, purely
    # answering "did the CURRENT local HEAD actually reach GitHub yet".
    (11, """
ALTER TABLE integration_workspaces ADD COLUMN last_pushed_head TEXT;
ALTER TABLE integration_workspaces ADD COLUMN push_status TEXT NOT NULL DEFAULT 'NOT_PUSHED';
ALTER TABLE integration_workspaces ADD COLUMN pushed_at TEXT;
ALTER TABLE integration_workspaces ADD COLUMN push_error TEXT;
"""),
    # V12: uniform action-button feedback (IDLE -> RUNNING -> SUCCEEDED/
    # FAILED). One small, generic ledger for the handful of actions that
    # had no existing job/run table of their own -- Merge Latest Changes,
    # Push Integration Branch, Create PR, Merge PR, Mark Ready for Main.
    # Deliberately NOT used for Run Tests (test_runs already tracks
    # QUEUED/RUNNING/PASS/FAIL) or Sandbox provision/reset/cleanup
    # (sandbox_operations already tracks RUNNING/SUCCESS/FAILED) -- both
    # keep their own table as the single source of truth, per the "reuse
    # existing job/run models" rule; `operations` never duplicates them.
    # At most one QUEUED/RUNNING row can exist for a given
    # (entity_type, entity_id, operation_type) at a time -- that is what
    # makes double-click / double-submit protection possible: a second
    # request finds the still-active row and simply reflects it back
    # instead of launching a second real git/GitHub call.
    (12, """
CREATE TABLE IF NOT EXISTS operations(
  id INTEGER PRIMARY KEY,
  operation_type TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'QUEUED',
  requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at TEXT,
  completed_at TEXT,
  error TEXT,
  result_summary TEXT
);
CREATE INDEX IF NOT EXISTS idx_operations_lookup ON operations(entity_type, entity_id, operation_type, status);
"""),
    # V13: Post-Merge DEV Deployment. A Deployment is a genuinely separate
    # aggregate from Task/MergeRecord (section 23) -- Task lifecycle
    # (DONE) and Deployment lifecycle (NOT_DEPLOYED/.../VERIFIED/FAILED)
    # never share a status column, and a FAILED deployment must never be
    # able to move a Task back out of DONE. `deployments` is append-only
    # evidence: a Redeploy/Retry always INSERTs a new row (rollback_of/
    # redeploy chains via that column), never UPDATEs a finished row's
    # historical result out from under it -- only a still-in-flight row
    # (status not yet terminal) is ever updated, exactly like test_runs/
    # sandbox_operations/operations already do. source_commit is always
    # the exact MergeRecord.merged_commit (section 3/24), never an
    # integration/agent branch -- enforced by the route that creates a
    # row, not by a constraint here (SQLite has no enum type).
    (13, """
CREATE TABLE IF NOT EXISTS deployments(
  id INTEGER PRIMARY KEY,
  task_id INTEGER REFERENCES tasks(id),
  repository_id INTEGER NOT NULL REFERENCES repositories(id),
  environment TEXT NOT NULL DEFAULT 'DEV',
  target_name TEXT,
  source_branch TEXT NOT NULL,
  source_commit TEXT NOT NULL,
  artifact_version TEXT,
  artifact_image TEXT,
  artifact_digest TEXT,
  status TEXT NOT NULL DEFAULT 'PENDING',
  health_status TEXT,
  health_checked_at TEXT,
  smoke_status TEXT,
  deployed_url TEXT,
  error TEXT,
  rollback_of INTEGER REFERENCES deployments(id),
  requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at TEXT,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_deployments_lookup ON deployments(task_id, repository_id, environment);
CREATE TABLE IF NOT EXISTS deployment_phases(
  id INTEGER PRIMARY KEY,
  deployment_id INTEGER NOT NULL REFERENCES deployments(id),
  phase TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'RUNNING',
  stdout_tail TEXT NOT NULL DEFAULT '',
  stderr_tail TEXT NOT NULL DEFAULT '',
  exit_code INTEGER,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_deployment_phases_deployment ON deployment_phases(deployment_id);
"""),
    (14, """
ALTER TABLE deployments ADD COLUMN artifact_filename TEXT;
ALTER TABLE deployments ADD COLUMN artifact_sha256 TEXT;
ALTER TABLE deployments ADD COLUMN rollback_to_deployment_id INTEGER REFERENCES deployments(id);
ALTER TABLE deployments ADD COLUMN rollback_started_at TEXT;
ALTER TABLE deployments ADD COLUMN rollback_finished_at TEXT;
ALTER TABLE deployments ADD COLUMN rollback_status TEXT;
ALTER TABLE deployments ADD COLUMN rollback_error TEXT;
"""),
    (15, """
-- EXITED-without-report recovery: distinguishes a report that came from
-- the agent itself (detected/confirmed from its own terminal, or the old
-- manual paste form) from one a human wrote from scratch as a recovery
-- fallback after the agent process is gone and cannot be asked again.
-- Never changes what READY means -- both still require the exact same
-- clean-worktree + exact-commit-pinning discipline commit_sha already
-- enforces; this only records which path produced the report.
ALTER TABLE verification_reports ADD COLUMN ready_source TEXT NOT NULL DEFAULT 'AGENT_SUBMITTED';
ALTER TABLE verification_reports ADD COLUMN operator TEXT;
"""),
    (16, """
-- QA Center sandbox spec section 16: a recorded manual verification
-- must pin exactly who recorded it, matching verification_reports'
-- existing `operator` column (this app is single-operator/local-only --
-- 'ui' means "recorded through the web UI", same convention V15 already
-- established; never a real multi-user identity system). Runtime
-- dependency source commit(s) are NOT duplicated onto this row -- they
-- stay queryable from sandbox_sources(sandbox_id) via the same sandbox_id
-- already recorded here, one source of truth, never a second copy that
-- could drift.
ALTER TABLE manual_verifications ADD COLUMN operator TEXT;
"""),
    (17, """
-- Spec Layer V1: the canonical specification is the file tree under
-- specs/ (SpecRegistry reads it fresh every time -- these columns are
-- an INDEX/trace pointer into that tree, never a second copy of spec
-- content itself). All nullable/optional -- a Task created before this
-- feature existed, or through a route that doesn't ask, keeps
-- spec_change_classification NULL ("not yet classified", distinct from
-- the explicit AMBIGUOUS value) and SpecGate treats that as
-- NOT_APPLICABLE (passes unchanged) -- required for backward
-- compatibility with every existing Task/test/workflow. Only a Task
-- explicitly classified BEHAVIOR_CHANGE/NEW_FEATURE/SPEC_CHANGE/
-- BUG_FIX_TO_EXISTING_SPEC/AMBIGUOUS is ever gated.
ALTER TABLE tasks ADD COLUMN spec_change_classification TEXT;
ALTER TABLE tasks ADD COLUMN spec_feature_id TEXT;
ALTER TABLE tasks ADD COLUMN spec_version INTEGER;
ALTER TABLE tasks ADD COLUMN spec_requirement_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN spec_acceptance_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE tasks ADD COLUMN spec_invariant_ids TEXT NOT NULL DEFAULT '[]';
-- Evidence trace metadata on the existing verification_reports table
-- (the EvidenceStore's real backing store -- see
-- app/services/evidence_store.py -- never a second, parallel evidence
-- table). Snapshotted from the Task at report-creation time so evidence
-- stays traceable to the exact spec slice it was produced against, even
-- if the Task's own linkage is edited afterward.
ALTER TABLE verification_reports ADD COLUMN spec_feature_id TEXT;
ALTER TABLE verification_reports ADD COLUMN spec_version INTEGER;
ALTER TABLE verification_reports ADD COLUMN spec_requirement_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE verification_reports ADD COLUMN spec_acceptance_ids TEXT NOT NULL DEFAULT '[]';
ALTER TABLE verification_reports ADD COLUMN spec_invariant_ids TEXT NOT NULL DEFAULT '[]';
-- Release <-> spec baseline binding (section S10) -- minimal, additive
-- extension point on the one existing Release-shaped table
-- (DeploymentService/`deployments`), never a new Release/Qualification
-- model of its own.
ALTER TABLE deployments ADD COLUMN spec_baseline_sha256 TEXT;
"""),
    # V18: Engineering Domain Foundation (Phase E1). Adds Change and
    # WorkProduct as first-class entities ABOVE the existing Task model,
    # additive only -- every existing Task/Workspace/Spec/Evidence/
    # Deployment table and column is untouched.
    #
    # Project identity (E1.6): ProjectFlow has no separate `projects`
    # table -- `repositories` already IS the project boundary (one row
    # per registered repo, each with its own PROJECT.yaml/specs root,
    # already referenced this same way by tasks.repo_scope_id,
    # sandboxes.repository_id, deployments.repository_id, ...). Reused
    # directly as `project_id -> repositories(id)` rather than inventing
    # a parallel concept; nullable, matching tasks.repo_scope_id's own
    # optionality (a Change/WorkProduct may not be scoped to one repo
    # yet, e.g. an early cross-repo intent).
    #
    # changes: one human/product intent that may produce many Tasks.
    # lifecycle_state is stored, not derived (E1 explicitly defers
    # automatic lifecycle derivation to a later phase) -- an Agent has
    # no route that can set it to DONE in this phase (see change_service.py).
    #
    # tasks.change_id: nullable FK, so every existing Task (and every
    # existing test fixture) keeps working completely unchanged with
    # change_id NULL -- Change is additive, never mandatory in E1.
    #
    # work_products: a generic, typed-kind core table (never one table
    # per WorkProduct kind) for durable engineering outputs (specs,
    # designs, ADRs, code changes, review/verification reports, release
    # manifests, ...). Content itself is never stored inline here --
    # `content_ref` points at where the real content lives (a spec file
    # path, a verification_reports.id, a deployments.id, a free-form
    # URI, ...) and `content_metadata` carries small structured facts;
    # this is a reference/index row, the same discipline the Spec Layer
    # already established for tasks.spec_* (S1: "never a second copy of
    # the real content"). History-friendly: a revision is a NEW row with
    # `supersedes_id` pointing at the one it replaces -- no UPDATE ever
    # overwrites another WorkProduct's historical content/status wholesale.
    #
    # task_work_product_links: Task -> WorkProduct as typed INPUT/OUTPUT
    # references (E1.4) -- never large documents stored on the Task row
    # itself.
    #
    # trace_links: a minimal, TYPED (not polymorphic-blob) source/target
    # relationship table -- added only for the trace edges E1.5 requires
    # that existing columns do not already express (Change -> Spec
    # feature id, WorkProduct -> Release/Deployment). Every other
    # required trace already has a clean, existing, typed mechanism and
    # is deliberately NOT duplicated here: Requirement -> Task is
    # tasks.spec_requirement_ids, Task -> WorkProduct is
    # task_work_product_links, Task -> AgentSession is
    # agent_sessions.task_id, Task -> Evidence is EvidenceStore over
    # verification_reports/review_runs/qa_runs/test_runs (all already
    # task_id-keyed).
    (18, """
CREATE TABLE IF NOT EXISTS changes(
  id INTEGER PRIMARY KEY,
  project_id INTEGER REFERENCES repositories(id),
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  change_type TEXT NOT NULL DEFAULT 'FEATURE',
  risk_level TEXT NOT NULL DEFAULT 'NORMAL',
  lifecycle_state TEXT NOT NULL DEFAULT 'NEW',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_changes_project ON changes(project_id);
CREATE INDEX IF NOT EXISTS idx_changes_lifecycle ON changes(lifecycle_state);

ALTER TABLE tasks ADD COLUMN change_id INTEGER REFERENCES changes(id);
CREATE INDEX IF NOT EXISTS idx_tasks_change ON tasks(change_id);

CREATE TABLE IF NOT EXISTS work_products(
  id INTEGER PRIMARY KEY,
  project_id INTEGER REFERENCES repositories(id),
  change_id INTEGER REFERENCES changes(id),
  task_id INTEGER REFERENCES tasks(id),
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT',
  content_ref TEXT,
  content_metadata TEXT NOT NULL DEFAULT '{}',
  content_digest TEXT,
  supersedes_id INTEGER REFERENCES work_products(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_wp_project ON work_products(project_id);
CREATE INDEX IF NOT EXISTS idx_wp_change ON work_products(change_id);
CREATE INDEX IF NOT EXISTS idx_wp_task ON work_products(task_id);
CREATE INDEX IF NOT EXISTS idx_wp_kind ON work_products(kind);

CREATE TABLE IF NOT EXISTS task_work_product_links(
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  work_product_id INTEGER NOT NULL REFERENCES work_products(id),
  direction TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(task_id, work_product_id, direction)
);
CREATE INDEX IF NOT EXISTS idx_twpl_task ON task_work_product_links(task_id, direction);
CREATE INDEX IF NOT EXISTS idx_twpl_wp ON task_work_product_links(work_product_id);

CREATE TABLE IF NOT EXISTS trace_links(
  id INTEGER PRIMARY KEY,
  source_type TEXT NOT NULL,
  source_id TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  relation TEXT NOT NULL DEFAULT 'RELATES_TO',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(source_type, source_id, target_type, target_id, relation)
);
CREATE INDEX IF NOT EXISTS idx_trace_source ON trace_links(source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_trace_target ON trace_links(target_type, target_id);
"""),
    # V19: Role & Capability Catalog (Phase E2). Structure only -- the
    # actual catalog ROWS (which roles/capabilities exist, their
    # descriptions, the role<->capability and provider<->capability
    # mappings) are NOT seeded here as literal SQL. Unlike the rest of
    # this file, that catalog is real application data that legitimately
    # evolves (a capability's description gets clearer, a provider
    # gains support) without being a schema change -- baking ~150 rows
    # of it into an append-only, never-editable-after-release migration
    # would make every future wording tweak require a brand new
    # migration. Instead app/services/engineering_catalog.py holds the
    # canonical Python definitions and RoleCapabilityService.seed()
    # upserts them (ON CONFLICT DO UPDATE, keyed by the stable `key`/
    # (provider,capability_id) columns below) every time the app starts
    # -- idempotent and restart-safe by construction, the same
    # discipline AGENT_LAUNCHERS already uses for provider definitions
    # (a Python dict, not a table).
    #
    # GLOBAL vs PROJECT-SCOPED (E2 section 4): every table here is
    # global/canonical -- no project_id anywhere. A repository-level
    # override (allowed_providers per role, etc.) is modeled as a
    # read-time PROJECT.yaml `engineering:` policy overlay
    # (project_contract.load_engineering_policy), never cloned catalog
    # rows -- see that function's docstring.
    (19, """
CREATE TABLE IF NOT EXISTS engineering_roles(
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT 'DELIVERY',
  enabled INTEGER NOT NULL DEFAULT 1,
  system_defined INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS capabilities(
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT 'GENERAL',
  sensitivity TEXT NOT NULL DEFAULT 'NORMAL',
  system_defined INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS role_capabilities(
  id INTEGER PRIMARY KEY,
  role_id INTEGER NOT NULL REFERENCES engineering_roles(id),
  capability_id INTEGER NOT NULL REFERENCES capabilities(id),
  requirement TEXT NOT NULL DEFAULT 'REQUIRED',
  UNIQUE(role_id, capability_id)
);
CREATE TABLE IF NOT EXISTS agent_capabilities(
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,
  capability_id INTEGER NOT NULL REFERENCES capabilities(id),
  support_level TEXT NOT NULL DEFAULT 'UNSUPPORTED',
  source TEXT NOT NULL DEFAULT 'BUILTIN',
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(provider, capability_id)
);
CREATE INDEX IF NOT EXISTS idx_role_capabilities_role ON role_capabilities(role_id);
CREATE INDEX IF NOT EXISTS idx_role_capabilities_capability ON role_capabilities(capability_id);
CREATE INDEX IF NOT EXISTS idx_agent_capabilities_provider ON agent_capabilities(provider);
CREATE INDEX IF NOT EXISTS idx_agent_capabilities_capability ON agent_capabilities(capability_id);
"""),
    # V20: Workflow / Process Engine (Phase E3). Structure only -- same
    # discipline as V19: the actual catalog rows (stages/gates/profiles/
    # profile-stage mapping/task types) are seeded idempotently by
    # WorkflowCatalogService.seed() on every app startup
    # (app/services/workflow_engine.py), not baked into this
    # append-only migration.
    #
    # Three responsibilities, three table groups, deliberately never
    # merged (E3's key architectural rule):
    #   DEFINITION: workflow_stages, gate_requirements, workflow_profiles,
    #     workflow_profile_stages, task_types -- declarative, global.
    #   INSTANCE: workflow_runs -- one row per Change (change_id UNIQUE),
    #     records ONLY identity (profile_key/version). No status/stage
    #     column here at all -- WorkflowService.evaluate_workflow()
    #     always derives those fresh from Tasks/gates/evidence, the same
    #     "never a persisted status a route can forget to update"
    #     discipline TaskDecisionService already uses for Task status.
    #   EXECUTION: task_dependencies -- extends the existing Task model
    #     (tasks table, untouched) with a first-class dependency graph;
    #     TaskDecisionService/_start_builder_session remain the sole
    #     source of a Task's own execution truth.
    #
    # tasks.task_type is nullable/optional (E3.1) -- every existing Task
    # keeps working with it NULL, exactly the same backward-compatible
    # pattern tasks.change_id (E1) and tasks.spec_* (Spec Layer) already
    # established.
    (20, """
CREATE TABLE IF NOT EXISTS workflow_stages(
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  order_index INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS gate_requirements(
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  stage_id INTEGER NOT NULL REFERENCES workflow_stages(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workflow_profiles(
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  system_defined INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workflow_profile_stages(
  id INTEGER PRIMARY KEY,
  profile_id INTEGER NOT NULL REFERENCES workflow_profiles(id),
  stage_id INTEGER NOT NULL REFERENCES workflow_stages(id),
  requirement TEXT NOT NULL DEFAULT 'OPTIONAL',
  condition_key TEXT,
  UNIQUE(profile_id, stage_id)
);
CREATE TABLE IF NOT EXISTS task_types(
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  stage_key TEXT,
  preferred_role_key TEXT,
  compatible_role_keys TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE tasks ADD COLUMN task_type TEXT;

CREATE TABLE IF NOT EXISTS workflow_runs(
  id INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL UNIQUE REFERENCES changes(id),
  profile_key TEXT NOT NULL,
  profile_version INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS task_dependencies(
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  depends_on_task_id INTEGER NOT NULL REFERENCES tasks(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(task_id, depends_on_task_id)
);
CREATE INDEX IF NOT EXISTS idx_workflow_profile_stages_profile ON workflow_profile_stages(profile_id);
CREATE INDEX IF NOT EXISTS idx_gate_requirements_stage ON gate_requirements(stage_id);
CREATE INDEX IF NOT EXISTS idx_task_types_stage ON task_types(stage_key);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_change ON workflow_runs(change_id);
CREATE INDEX IF NOT EXISTS idx_task_dependencies_task ON task_dependencies(task_id);
CREATE INDEX IF NOT EXISTS idx_task_dependencies_dep ON task_dependencies(depends_on_task_id);
CREATE INDEX IF NOT EXISTS idx_tasks_task_type ON tasks(task_type);
"""),
    # V21: Dynamic Planner (Phase E4). PLAN ARTIFACT storage, deliberately
    # separate from PLANNER REASONING (nothing here is code -- the LLM
    # call happens in app/services/planner_service.py, never stored as
    # executable logic) and from TASK MATERIALIZATION (a materialized
    # plan_item points at a real tasks(id) row via materialized_task_id;
    # the tasks table itself, and every existing Task column, is
    # untouched by this migration).
    #
    # History-friendly by construction (E4.1): a Plan is never UPDATEd
    # to rewrite its own tasks/summary/raw_output after creation --
    # replanning always INSERTs a new plans row (revision+1,
    # supersedes_plan_id set), the same "never overwrite a historical
    # decision, add a new row instead" discipline WorkProduct (E1)
    # already established. status DOES transition in place
    # (DRAFT->VALIDATED->MATERIALIZED, or ->REJECTED/SUPERSEDED) --
    # that is bookkeeping about the SAME plan, never a rewrite of what
    # it proposed.
    (21, """
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL REFERENCES changes(id),
  workflow_run_id INTEGER REFERENCES workflow_runs(id),
  revision INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'DRAFT',
  planner_provider TEXT NOT NULL,
  planner_role TEXT NOT NULL DEFAULT 'PLANNER',
  input_context_digest TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  assumptions TEXT NOT NULL DEFAULT '[]',
  raw_output TEXT NOT NULL DEFAULT '{}',
  validation_result TEXT NOT NULL DEFAULT '{}',
  supersedes_plan_id INTEGER REFERENCES plans(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  materialized_at TEXT,
  UNIQUE(change_id, revision)
);
CREATE TABLE IF NOT EXISTS plan_items(
  id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES plans(id),
  item_key TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  task_type TEXT,
  preferred_role TEXT,
  depends_on_keys TEXT NOT NULL DEFAULT '[]',
  required_inputs TEXT NOT NULL DEFAULT '[]',
  expected_outputs TEXT NOT NULL DEFAULT '[]',
  requirement_ids TEXT NOT NULL DEFAULT '[]',
  scope_hints TEXT NOT NULL DEFAULT '[]',
  rationale TEXT NOT NULL DEFAULT '',
  optional INTEGER NOT NULL DEFAULT 0,
  materialized_task_id INTEGER REFERENCES tasks(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(plan_id, item_key)
);
CREATE TABLE IF NOT EXISTS plan_human_decisions(
  id INTEGER PRIMARY KEY,
  plan_id INTEGER NOT NULL REFERENCES plans(id),
  question TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  spec_change_signal TEXT NOT NULL DEFAULT 'NONE',
  resolved INTEGER NOT NULL DEFAULT 0,
  resolution_note TEXT,
  resolved_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_plans_change ON plans(change_id);
CREATE INDEX IF NOT EXISTS idx_plans_supersedes ON plans(supersedes_plan_id);
CREATE INDEX IF NOT EXISTS idx_plan_items_plan ON plan_items(plan_id);
CREATE INDEX IF NOT EXISTS idx_plan_items_task ON plan_items(materialized_task_id);
CREATE INDEX IF NOT EXISTS idx_plan_human_decisions_plan ON plan_human_decisions(plan_id, resolved);
"""),
    # V22: Autonomous Spec Lifecycle (Phase E5). spec_proposals is the
    # PLAN ARTIFACT half of E5's own critical rule (author/review/apply
    # kept strictly separate) -- a proposed FeatureSpec revision,
    # separate from the canonical approved specs/ tree until explicitly
    # APPLIED (app/services/spec_lifecycle_service.py). History-friendly
    # the same way plans already are: refine/replan always INSERTs a new
    # spec_proposals row (supersedes_proposal_id), never rewrites a
    # prior revision's proposed_content in place.
    #
    # human_decisions GENERALIZES V21's plan_human_decisions (E5.11:
    # "Integrate with the E4 human-decision mechanism rather than
    # creating a second decision system") into a subject_type/subject_id
    # pair, exactly the same typed-reference pattern trace_links (V18)
    # already established -- Plan and SpecProposal (and a Change
    # directly) all create/resolve decisions through this ONE table now.
    # plan_human_decisions itself is left in the schema (migrations are
    # never rewritten after shipping, and dropping a table is
    # destructive) but is superseded/unused going forward -- it held
    # zero rows in every environment this migration has been applied to,
    # so the INSERT...SELECT below is a real, verified no-op today and
    # only a safety net if that were ever not true.
    #
    # plans.spec_baseline_sha256 (E5.18): the spec baseline that was
    # CURRENT at plan-generation time, captured once and never
    # recomputed -- PlannerService.check_staleness() compares it against
    # SpecRegistry's live baseline_digest() to detect SPEC_BASELINE_CHANGED
    # / PLAN_SPEC_DRIFT without a second, independent baseline concept.
    (22, """
CREATE TABLE IF NOT EXISTS spec_proposals(
  id INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL REFERENCES changes(id),
  project_id INTEGER REFERENCES repositories(id),
  feature_id TEXT NOT NULL,
  base_spec_version INTEGER,
  proposed_version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT',
  author_provider TEXT NOT NULL,
  author_role TEXT NOT NULL DEFAULT 'SPEC_ANALYST',
  spec_change_signal TEXT NOT NULL DEFAULT 'NONE',
  input_context_digest TEXT NOT NULL,
  proposed_content TEXT NOT NULL,
  validation_result TEXT NOT NULL DEFAULT '{}',
  review_result TEXT NOT NULL DEFAULT '{}',
  refinement_round INTEGER NOT NULL DEFAULT 0,
  id_remap_notes TEXT NOT NULL DEFAULT '[]',
  supersedes_proposal_id INTEGER REFERENCES spec_proposals(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  applied_at TEXT
);
CREATE TABLE IF NOT EXISTS human_decisions(
  id INTEGER PRIMARY KEY,
  subject_type TEXT NOT NULL,
  subject_id INTEGER NOT NULL,
  question TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  spec_change_signal TEXT NOT NULL DEFAULT 'NONE',
  resolved INTEGER NOT NULL DEFAULT 0,
  resolution_note TEXT,
  resolved_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO human_decisions(subject_type,subject_id,question,reason,spec_change_signal,resolved,resolution_note,resolved_at,created_at)
  SELECT 'plan',plan_id,question,reason,spec_change_signal,resolved,resolution_note,resolved_at,created_at FROM plan_human_decisions;

ALTER TABLE plans ADD COLUMN spec_baseline_sha256 TEXT;

CREATE INDEX IF NOT EXISTS idx_spec_proposals_change ON spec_proposals(change_id);
CREATE INDEX IF NOT EXISTS idx_spec_proposals_feature ON spec_proposals(feature_id);
CREATE INDEX IF NOT EXISTS idx_spec_proposals_supersedes ON spec_proposals(supersedes_proposal_id);
CREATE INDEX IF NOT EXISTS idx_human_decisions_subject ON human_decisions(subject_type,subject_id,resolved);
"""),
    # V23: Architecture & Technical/UI Design Lifecycle (Phase E6). No
    # new tables -- E6's own instruction is to prefer WorkProduct
    # relationships (ARCHITECTURE_ANALYSIS/ADR/TECHNICAL_DESIGN/
    # UI_UX_DESIGN/ARCHITECTURE_REVIEW/DESIGN_REVIEW, all already-typed
    # WorkProduct kinds -- see app/services/work_product_service.py) plus
    # a thin ArchitectureDesignLifecycleService over them, never a
    # redundant state table. human_decisions already generalizes to a
    # new subject_type='work_product' value with zero schema change
    # (TEXT column, no CHECK constraint). The one real column this phase
    # needs: a design-state digest on plans, exactly mirroring V22's
    # spec_baseline_sha256 (E5.18), so a Plan can surface
    # PLAN_DESIGN_STALE (E6.17) the same way it already surfaces
    # SPEC_BASELINE_CHANGED/PLAN_SPEC_DRIFT.
    (23, """
ALTER TABLE plans ADD COLUMN design_baseline_digest TEXT;
"""),
    # V24: Test Design, Requirement Coverage & Executable Acceptance
    # Mapping (Phase E7). TEST_PLAN/TEST_CASE_SET WorkProducts (already-
    # typed kinds, seeded ahead of time in E1) wrap the strategy summary
    # and "this batch of TestCaseSpecs was produced by this invocation"
    # respectively -- test_case_specs is the ONE new domain table E7.3
    # asked for ("prefer a thin domain/table only if needed for trace/
    # queryability" -- individual TestCaseSpecs are referenced by the
    # coverage engine, the executable mapping, and future E8 Planner
    # Task generation, so a real table earns its keep here unlike E6's
    # WorkProduct-only choice). test_executable_mappings is E7.13's
    # separate TestCaseSpec<->implementation domain (its own status
    # machine: UNIMPLEMENTED/IMPLEMENTED/PASS/FAIL, staleness computed
    # live rather than stored -- same E5/E6 staleness discipline).
    # verification_reports/test_runs each gain one additive, nullable
    # test_case_spec_id column (E7.19: "reference TestCaseSpec ID...
    # where current schema safely permits... additive") -- both tables
    # already carry requirement/acceptance/invariant trace columns
    # (verification_reports since V-whatever-the-Spec-Layer-added-them);
    # nothing here duplicates that. plans.test_design_baseline_digest
    # mirrors V23's design_baseline_digest exactly (E7.16:
    # PLAN_TEST_DESIGN_STALE).
    (24, """
CREATE TABLE IF NOT EXISTS test_case_specs(
  id INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL REFERENCES changes(id),
  work_product_id INTEGER REFERENCES work_products(id),
  item_key TEXT NOT NULL,
  source_feature_id TEXT,
  requirement_ids TEXT NOT NULL DEFAULT '[]',
  acceptance_ids TEXT NOT NULL DEFAULT '[]',
  invariant_ids TEXT NOT NULL DEFAULT '[]',
  test_level TEXT NOT NULL,
  test_type TEXT NOT NULL DEFAULT 'POSITIVE',
  title TEXT NOT NULL,
  purpose TEXT NOT NULL DEFAULT '',
  preconditions TEXT NOT NULL DEFAULT '',
  setup TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL DEFAULT '',
  expected_results TEXT NOT NULL DEFAULT '',
  failure_expectations TEXT NOT NULL DEFAULT '',
  data_requirements TEXT NOT NULL DEFAULT '',
  environment_requirements TEXT NOT NULL DEFAULT '',
  automation_candidate INTEGER NOT NULL DEFAULT 1,
  execution_hint TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'DRAFT',
  supersedes_id INTEGER REFERENCES test_case_specs(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(work_product_id, item_key)
);
CREATE TABLE IF NOT EXISTS test_executable_mappings(
  id INTEGER PRIMARY KEY,
  test_case_spec_id INTEGER NOT NULL REFERENCES test_case_specs(id),
  repository_id INTEGER REFERENCES repositories(id),
  repository_path TEXT NOT NULL DEFAULT '',
  test_symbol TEXT NOT NULL DEFAULT '',
  command TEXT NOT NULL DEFAULT '',
  framework TEXT NOT NULL DEFAULT '',
  implementation_status TEXT NOT NULL DEFAULT 'UNIMPLEMENTED',
  last_result_reference TEXT,
  mapped_by TEXT NOT NULL DEFAULT 'HUMAN',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(test_case_spec_id)
);
ALTER TABLE verification_reports ADD COLUMN test_case_spec_id INTEGER REFERENCES test_case_specs(id);
ALTER TABLE test_runs ADD COLUMN test_case_spec_id INTEGER REFERENCES test_case_specs(id);
ALTER TABLE plans ADD COLUMN test_design_baseline_digest TEXT;
CREATE INDEX IF NOT EXISTS idx_test_case_specs_change ON test_case_specs(change_id);
CREATE INDEX IF NOT EXISTS idx_test_case_specs_wp ON test_case_specs(work_product_id);
CREATE INDEX IF NOT EXISTS idx_test_exec_mappings_spec ON test_executable_mappings(test_case_spec_id);
"""),
    # V25: Worktree Isolation Foundation (Phase E8.5). Discovery finding:
    # agent_workspaces ALREADY IS the Task<->managed-git-worktree
    # relationship -- GitWorkspaceService.create_agent() has created a
    # real, isolated `git worktree add` per Builder Workspace since
    # before E1, for every manual AND autonomous launch alike (there is
    # no "direct on canonical checkout" code path in this codebase to
    # migrate away from). E8.5 therefore adds only the two columns that
    # genuinely don't exist yet -- everything else (branch, worktree_path,
    # base_commit, status, task_id, closed_at, ...) is already there and
    # is what app/services/worktree_manager.py's WorktreeManager reads/
    # writes, never a second/duplicate workspace table.
    #
    # `abandoned_at`: explicit, human/operator-driven abandonment (E8.5.21)
    # -- distinct from `closed_at` (the existing clean-close path via
    # git.close()/[Close Workspace]), since an abandoned worktree may
    # still be dirty and its filesystem worktree is never auto-removed
    # just because it's abandoned (E8.5.20: "never delete worktree merely
    # because Builder process exits").
    #
    # `canonical_status_snapshot`: a hash of the CANONICAL repository's
    # own `git status --porcelain` taken the moment a Builder session is
    # launched into this workspace's worktree (E8.5.5) -- compared again
    # when the workspace's Builder submits work, so an unexpected change
    # to the canonical checkout during that window (CANONICAL_REPO_
    # MODIFIED) is detected from real evidence, never assumed impossible
    # just because the execution model is isolated by convention.
    (25, """
ALTER TABLE agent_workspaces ADD COLUMN abandoned_at TEXT;
ALTER TABLE agent_workspaces ADD COLUMN canonical_status_snapshot TEXT;
"""),
    # V26: Independent Code Review, Security Review & Autonomous Fix Loop
    # (Phase E9). Discovery finding: review_runs already IS a durable,
    # commit-pinned review record (task_id/workspace_id/reviewer_agent/
    # reviewed_commit/status/findings), used by the existing manual
    # Submit-for-Review flow -- extended additively here for E9's own
    # AI-driven, structured, commit/baseline-bound reviews, rather than
    # a second review table. `findings` is genuinely new: review_runs.
    # findings is a flat TEXT blob (free-form notes), never queryable
    # per-finding (category/severity/status/dedup) the way E9.2 needs.
    #
    # review_runs new columns (all NULL for every pre-E9 row -- zero
    # behavior change for the legacy human flow, which never sets them):
    #   review_kind: 'CODE'|'SECURITY', distinguishes an E9 AI review
    #     row from a legacy human one (reviewer_type keeps its own
    #     existing vocabulary untouched).
    #   verdict: the E9.3 normalized 5-value scheme, kept separate from
    #     the legacy `status` column (PENDING/RUNNING/PASS/FIX_REQUIRED/
    #     BLOCKED) since the two schemes are not 1:1 and status stays
    #     the truth manual UI already reads.
    #   provider, base_commit, worktree_id, code_change_work_product_id,
    #   spec_baseline_work_product_id, design_baseline_work_product_id,
    #   work_product_id (the REVIEW_REPORT/SECURITY_REVIEW WorkProduct
    #     this row's structured output was persisted to): the full
    #     immutable-change-set trace E9.1 requires.
    #   independence_note: SAME_PROVIDER_INDEPENDENT_CONTEXT or
    #     CROSS_PROVIDER_REVIEW (E9.19/E9.36 audit).
    #   round_number: this review's position in the bounded fix loop
    #     (E9.18), 0 for the first CodeReview of a Task.
    #
    # tasks.fix_of_task_id / fix_review_id: additive Fix-Task linkage
    # (E9.13) -- a FIX Task always has task_type='FIX' (existing E3
    # TaskType, no new type invented) plus these two pointers back to
    # the Task it repairs and the review_runs row whose blocking
    # Findings it exists to resolve.
    (26, """
CREATE TABLE IF NOT EXISTS findings(
  id INTEGER PRIMARY KEY,
  change_id INTEGER REFERENCES changes(id),
  task_id INTEGER REFERENCES tasks(id),
  review_id INTEGER REFERENCES review_runs(id),
  category TEXT NOT NULL,
  severity TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  file_path TEXT,
  line_start INTEGER,
  line_end INTEGER,
  requirement_ids TEXT NOT NULL DEFAULT '[]',
  acceptance_ids TEXT NOT NULL DEFAULT '[]',
  invariant_ids TEXT NOT NULL DEFAULT '[]',
  test_case_ids TEXT NOT NULL DEFAULT '[]',
  fingerprint TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'OPEN',
  resolution_reference TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_findings_task ON findings(task_id);
CREATE INDEX IF NOT EXISTS idx_findings_fingerprint ON findings(task_id,fingerprint);
ALTER TABLE review_runs ADD COLUMN review_kind TEXT;
ALTER TABLE review_runs ADD COLUMN verdict TEXT;
ALTER TABLE review_runs ADD COLUMN provider TEXT;
ALTER TABLE review_runs ADD COLUMN base_commit TEXT;
ALTER TABLE review_runs ADD COLUMN worktree_id INTEGER REFERENCES agent_workspaces(id);
ALTER TABLE review_runs ADD COLUMN code_change_work_product_id INTEGER REFERENCES work_products(id);
ALTER TABLE review_runs ADD COLUMN spec_baseline_work_product_id INTEGER REFERENCES work_products(id);
ALTER TABLE review_runs ADD COLUMN design_baseline_work_product_id INTEGER REFERENCES work_products(id);
ALTER TABLE review_runs ADD COLUMN work_product_id INTEGER REFERENCES work_products(id);
ALTER TABLE review_runs ADD COLUMN independence_note TEXT;
ALTER TABLE review_runs ADD COLUMN round_number INTEGER;
ALTER TABLE tasks ADD COLUMN fix_of_task_id INTEGER REFERENCES tasks(id);
ALTER TABLE tasks ADD COLUMN fix_review_id INTEGER REFERENCES review_runs(id);
CREATE INDEX IF NOT EXISTS idx_review_runs_task_kind ON review_runs(task_id,review_kind);
"""),
    # V27: Integration, Release, Deploy & Runtime Verification Loop
    # (Phase E10). Discovery finding: DeploymentService (build-once
    # artifact reuse, real health+smoke verification, real rollback via
    # a pinned prior artifact image, per-phase audit trail) and
    # `deployments`/`deployment_phases` ALREADY implement most of E10's
    # own build/deploy/runtime-verify/rollback requirements -- reused
    # as-is, never rebuilt. `merge_records`/GitWorkspaceService.merge()/
    # create_baseline_probe (E1/E8.5) are reused for the real local
    # integration merge. What's genuinely new: a durable Release
    # lifecycle (releases/release_tasks) wrapping one or more integrated
    # Tasks around one immutable artifact/version, and a minimal
    # repository-scoped integration lock (E10.4 -- "establish safety
    # now" even though E13 concurrency isn't enabled yet).
    (27, """
CREATE TABLE IF NOT EXISTS releases(
  id INTEGER PRIMARY KEY,
  repository_id INTEGER NOT NULL REFERENCES repositories(id),
  version TEXT NOT NULL,
  source_commit TEXT NOT NULL,
  spec_baseline_work_product_id INTEGER REFERENCES work_products(id),
  design_baseline_work_product_id INTEGER REFERENCES work_products(id),
  test_design_baseline_work_product_id INTEGER REFERENCES work_products(id),
  status TEXT NOT NULL DEFAULT 'DRAFT',
  artifact_version TEXT,
  artifact_image TEXT,
  artifact_digest TEXT,
  artifact_filename TEXT,
  artifact_sha256 TEXT,
  build_evidence TEXT NOT NULL DEFAULT '',
  migration_classification TEXT,
  test_deployment_id INTEGER REFERENCES deployments(id),
  production_deployment_id INTEGER REFERENCES deployments(id),
  production_approved_by TEXT,
  production_approved_at TEXT,
  production_approval_digest TEXT,
  work_product_id INTEGER REFERENCES work_products(id),
  error TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  released_at TEXT,
  UNIQUE(repository_id, version)
);
CREATE TABLE IF NOT EXISTS release_tasks(
  release_id INTEGER NOT NULL REFERENCES releases(id),
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  merged_commit TEXT,
  PRIMARY KEY(release_id, task_id)
);
CREATE TABLE IF NOT EXISTS repository_integration_locks(
  repository_id INTEGER PRIMARY KEY REFERENCES repositories(id),
  locked_by TEXT NOT NULL,
  locked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_releases_repo ON releases(repository_id);
CREATE INDEX IF NOT EXISTS idx_release_tasks_task ON release_tasks(task_id);
"""),
    # V28 (Phase E11: Human Product Acceptance & Production Outcome
    # Review). ProductAcceptance binds to the EXACT deployed artifact
    # being reviewed (release_id/deployment_id/artifact_digest/
    # observed_version), never only to a Change -- so a new production
    # deployment always makes a prior acceptance request stale (E11.11).
    # Checklist items are their own rows (not JSON inside
    # product_acceptances) so each one can carry a real trace reference
    # (test_case_spec_id) and be checked independently, mirroring
    # test_case_specs' own "one row per checkable thing" shape.
    # changes.parent_change_id is the same direct-FK lineage convention
    # tasks.fix_of_task_id already established for Fix Tasks (E9) --
    # never a generic trace_links row for a first-class structural
    # relationship the UI needs to query cheaply and often.
    (28, """
CREATE TABLE IF NOT EXISTS product_acceptances(
  id INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL REFERENCES changes(id),
  release_id INTEGER REFERENCES releases(id),
  deployment_id INTEGER REFERENCES deployments(id),
  artifact_digest TEXT,
  observed_version TEXT,
  spec_baseline_digest TEXT,
  ui_ux_design_work_product_id INTEGER REFERENCES work_products(id),
  applicability TEXT NOT NULL DEFAULT 'USER_FACING',
  status TEXT NOT NULL DEFAULT 'PENDING',
  requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  requested_by TEXT NOT NULL DEFAULT 'system',
  decided_at TEXT,
  decided_by TEXT,
  note TEXT NOT NULL DEFAULT '',
  work_product_id INTEGER REFERENCES work_products(id),
  follow_up_change_id INTEGER REFERENCES changes(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS product_acceptance_checklist_items(
  id INTEGER PRIMARY KEY,
  product_acceptance_id INTEGER NOT NULL REFERENCES product_acceptances(id),
  item_key TEXT NOT NULL,
  title TEXT NOT NULL,
  expected_behavior TEXT NOT NULL DEFAULT '',
  source_type TEXT NOT NULL DEFAULT 'ACCEPTANCE_CRITERION',
  source_ref TEXT,
  test_case_spec_id INTEGER REFERENCES test_case_specs(id),
  status TEXT NOT NULL DEFAULT 'UNCHECKED',
  note TEXT NOT NULL DEFAULT '',
  checked_at TEXT,
  UNIQUE(product_acceptance_id, item_key)
);
ALTER TABLE changes ADD COLUMN parent_change_id INTEGER REFERENCES changes(id);
CREATE INDEX IF NOT EXISTS idx_product_acceptance_change ON product_acceptances(change_id);
CREATE INDEX IF NOT EXISTS idx_product_acceptance_checklist_pa ON product_acceptance_checklist_items(product_acceptance_id);
CREATE INDEX IF NOT EXISTS idx_changes_parent ON changes(parent_change_id);
"""),
    # V29 (Phase E12: Bug/Incident Closed Loop). An Incident is a thin
    # orchestration/tracking layer OVER a Change (fix_change_id) --
    # exactly the same relationship ProductAcceptance already has to
    # Release/Deployment (E11): it never re-implements Spec/Plan/Task/
    # Review/Release/Deploy, it composes them and adds only what's
    # genuinely incident-specific (reproduction evidence, a regression
    # test that must go FAIL-before-fix / PASS-after-fix, and a final
    # "verify incident resolved" check bound to the exact resolving
    # Release/Deployment -- same artifact-binding discipline E11 used).
    (29, """
CREATE TABLE IF NOT EXISTS incidents(
  id INTEGER PRIMARY KEY,
  project_id INTEGER REFERENCES repositories(id),
  change_id INTEGER REFERENCES changes(id),
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'MANUAL',
  severity TEXT NOT NULL DEFAULT 'MEDIUM',
  classification TEXT,
  status TEXT NOT NULL DEFAULT 'REPORTED',
  spec_feature_id TEXT,
  requirement_ids TEXT NOT NULL DEFAULT '[]',
  acceptance_ids TEXT NOT NULL DEFAULT '[]',
  spec_gap_proposal_id INTEGER REFERENCES spec_proposals(id),
  reproduction_note TEXT NOT NULL DEFAULT '',
  reproduced_commit TEXT,
  regression_test_case_spec_id INTEGER REFERENCES test_case_specs(id),
  resolved_release_id INTEGER REFERENCES releases(id),
  resolved_deployment_id INTEGER REFERENCES deployments(id),
  verification_note TEXT NOT NULL DEFAULT '',
  verified_at TEXT,
  work_product_id INTEGER REFERENCES work_products(id),
  reported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  reported_by TEXT NOT NULL DEFAULT 'system',
  closed_at TEXT,
  closed_by TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_incidents_change ON incidents(change_id);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status);
CREATE INDEX IF NOT EXISTS idx_incidents_project ON incidents(project_id);
"""),
    # V30 (Phase E13: Parallel Multi-Agent Execution & Integration
    # Waves). An ExecutionWave is a runtime scheduling interpretation of
    # the EXISTING Task DAG (plans/plan_items/task_dependencies) -- never
    # a second Plan. execution_waves/execution_wave_tasks are a thin
    # audit model (E13.7); Task/AgentSession truth is never duplicated
    # here, only referenced (session_id/workspace_id). task_reservations
    # is the atomic double-launch guard (E13.14/15): task_id is its own
    # PRIMARY KEY, so a second concurrent INSERT for the same Task fails
    # outright on SQLite's own constraint -- no separate scheduler lock
    # needed. plan_items.exclusive_resources is additive (E13.13): a
    # JSON array of simple resource-key strings (e.g. "port:8080",
    # "docker-compose:default") a Plan can declare when scope_hints
    # alone can't express a shared runtime resource.
    (30, """
ALTER TABLE plan_items ADD COLUMN exclusive_resources TEXT NOT NULL DEFAULT '[]';
CREATE TABLE IF NOT EXISTS execution_waves(
  id INTEGER PRIMARY KEY,
  change_id INTEGER NOT NULL REFERENCES changes(id),
  wave_number INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'PLANNED',
  base_commit TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at TEXT,
  completed_at TEXT,
  UNIQUE(change_id, wave_number)
);
CREATE TABLE IF NOT EXISTS execution_wave_tasks(
  id INTEGER PRIMARY KEY,
  wave_id INTEGER NOT NULL REFERENCES execution_waves(id),
  task_id INTEGER NOT NULL REFERENCES tasks(id),
  repository_id INTEGER REFERENCES repositories(id),
  safety_result TEXT,
  provider TEXT,
  reservation_state TEXT NOT NULL DEFAULT 'RESERVED',
  session_id INTEGER REFERENCES agent_sessions(id),
  workspace_id INTEGER REFERENCES agent_workspaces(id),
  task_base_commit TEXT,
  result_metadata TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(wave_id, task_id)
);
CREATE TABLE IF NOT EXISTS task_reservations(
  task_id INTEGER PRIMARY KEY REFERENCES tasks(id),
  wave_id INTEGER REFERENCES execution_waves(id),
  state TEXT NOT NULL DEFAULT 'RESERVED',
  reserved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_execution_waves_change ON execution_waves(change_id);
CREATE INDEX IF NOT EXISTS idx_execution_wave_tasks_wave ON execution_wave_tasks(wave_id);
CREATE INDEX IF NOT EXISTS idx_execution_wave_tasks_task ON execution_wave_tasks(task_id);
"""),
    # Track A1.7: query index audit. Additive only, measured (never
    # guessed) -- workspace_events(entity_type,entity_id) is queried by
    # several already-existing hot paths with no supporting index at all
    # (autonomous_execution_service.py's own recent-AUTO_* lookback,
    # app/main.py's repository-contract/integration-events history, the
    # TASK_COMPLETED dedupe check, and this track's own new Simple Mode
    # History section, simple_view_service.py) -- every one of them a
    # full table scan of an append-only, whole-app-wide audit log that
    # only ever grows. Every other column this track's own /changes
    # profiling+cProfile run actually touched (tasks.change_id,
    # work_products.change_id, human_decisions' subject_type/subject_id
    # composite, product_acceptances.change_id, incidents.change_id,
    # agent_workspaces.task_id, qa_runs.task_id, merge_records.task_id,
    # workflow_runs.change_id) already had a supporting index -- see
    # docs/TRACK_A1_PERFORMANCE_AND_SIMPLE_MODE.md for the full audit.
    (31, """
CREATE INDEX IF NOT EXISTS idx_workspace_events_entity ON workspace_events(entity_type, entity_id);
"""),
    # B0.1 (Hosted Platform Security Foundation, AuthN foundation) --
    # ADR-002's own resolved design: email magic-link login, no password
    # system (password_hash stays NULLable so adding one later is purely
    # additive, never a migration fight -- ADR-002's own explicit
    # requirement), API tokens for service/automation accounts, hashed
    # single-use short-TTL login tokens (never a raw token persisted
    # anywhere -- the same "never store the raw secret" discipline
    # ADR-001 applied to GitHub installation tokens). No `sessions`
    # table: the session itself is a signed, stateless cookie
    # (Starlette's SessionMiddleware), never DB-backed, per ADR-002's
    # own resolved design. `AUTH_MODE=none` (default, unchanged) never
    # writes to any of these tables at all -- see docs/
    # B0_HOSTED_PLATFORM_SECURITY_FOUNDATION.md.
    (32, """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS login_tokens(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  email TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_login_tokens_email ON login_tokens(email);
CREATE INDEX IF NOT EXISTS idx_login_tokens_user ON login_tokens(user_id);
CREATE TABLE IF NOT EXISTS api_tokens(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  token_prefix TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_used_at TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);
"""),
    # B0.2 (Organizations/Tenants -- see docs/B0_HOSTED_PLATFORM_SECURITY_
    # FOUNDATION.md's Design Principle #3): `repositories.organization_id`
    # is the ONE scoping lever that transitively tenant-scopes the entire
    # existing E1-E13 schema (every other table already FKs through
    # `project_id` -> `repositories.id`, E1.6's own convention) -- no
    # `organization_id` column is added to any of the other 50 tables.
    # Nullable: a pre-B0.2 repository (or any repository registered under
    # `AUTH_MODE=none`, which has no organizations at all) is valid with
    # no organization. `organization_invitations` mirrors `login_tokens`'
    # own "hashed at rest, single-use, short TTL" discipline exactly (see
    # app/services/auth_service.py) -- never a raw, reusable token
    # persisted anywhere.
    (33, """
CREATE TABLE IF NOT EXISTS organizations(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_by_user_id INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS organization_members(
  id INTEGER PRIMARY KEY,
  org_id INTEGER NOT NULL REFERENCES organizations(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  role TEXT NOT NULL CHECK(role IN ('OWNER','ADMIN','MEMBER','VIEWER')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(org_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_org_members_org ON organization_members(org_id);
CREATE INDEX IF NOT EXISTS idx_org_members_user ON organization_members(user_id);
CREATE TABLE IF NOT EXISTS organization_invitations(
  id INTEGER PRIMARY KEY,
  org_id INTEGER NOT NULL REFERENCES organizations(id),
  email TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('OWNER','ADMIN','MEMBER','VIEWER')),
  token_hash TEXT NOT NULL UNIQUE,
  invited_by_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at TEXT NOT NULL,
  accepted_at TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_org_invitations_org ON organization_invitations(org_id);
CREATE INDEX IF NOT EXISTS idx_org_invitations_email ON organization_invitations(email);
ALTER TABLE repositories ADD COLUMN organization_id INTEGER REFERENCES organizations(id);
CREATE INDEX IF NOT EXISTS idx_repositories_org ON repositories(organization_id);
"""),
    # B0.7 -- Secrets boundary (docs/B0_HOSTED_PLATFORM_SECURITY_
    # FOUNDATION.md): the general encrypted, org-scoped secret-storage
    # primitive. `ciphertext` is a Fernet token (AES-128-CBC + HMAC,
    # authenticated -- app/services/secrets_service.py) keyed by an
    # app-wide master key never stored in this database; NO plaintext
    # column exists anywhere in this table by construction. `name` is
    # unique per org (never globally) so two orgs may each declare their
    # own e.g. "github_token" independently. secret_access_log is
    # metadata-only (actor, action, timestamp) -- it never carries the
    # plaintext or ciphertext value itself, so the audit trail itself
    # can never become a second place a secret leaks from.
    (34, """
CREATE TABLE IF NOT EXISTS org_secrets(
  id INTEGER PRIMARY KEY,
  org_id INTEGER NOT NULL REFERENCES organizations(id),
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'GENERIC',
  ciphertext TEXT NOT NULL,
  created_by_user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  rotated_at TEXT,
  revoked_at TEXT,
  last_accessed_at TEXT,
  UNIQUE(org_id, name)
);
CREATE INDEX IF NOT EXISTS idx_org_secrets_org ON org_secrets(org_id);
CREATE TABLE IF NOT EXISTS secret_access_log(
  id INTEGER PRIMARY KEY,
  secret_id INTEGER NOT NULL REFERENCES org_secrets(id),
  org_id INTEGER NOT NULL REFERENCES organizations(id),
  actor_user_id INTEGER REFERENCES users(id),
  action TEXT NOT NULL CHECK(action IN ('CREATE','REVEAL','ROTATE','REVOKE','USE','USE_FAILED')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_secret_access_log_secret ON secret_access_log(secret_id);
CREATE INDEX IF NOT EXISTS idx_secret_access_log_org ON secret_access_log(org_id);
"""),
    # B3.1 (docs/B3_GITHUB_APP_INSTALLATION_ARCHITECTURE.md, ADR-001):
    # an opaque integer, safe in a plain column (ADR-001's own
    # "Credential/token types actually stored" section -- not a
    # credential itself, just which GitHub App installation this org
    # maps to). Nullable: an org may exist with no GitHub App installed
    # at all (self-hosted BYOC via `gh` CLI, or B0.7's PAT fallback).
    (35, """
ALTER TABLE organizations ADD COLUMN github_installation_id INTEGER;
"""),
    # B4 (docs/B4_GITHUB_WEBHOOK_STATUS_INGESTION.md, ADR-001's own
    # "phase 2"): `github_owner_repo` is DERIVED_TRUTH -- parsed from
    # `git remote get-url origin` (the exact same local, no-network
    # check GitHubMergeService.available() already makes), never a
    # second hand-entered value. merge_records already has real
    # `pr_number`/`head_sha` columns (E10's own migration 10) kept fresh
    # by the existing live-poll path -- B4 reads them to MATCH an
    # incoming webhook event to the right row, never writes them (that
    # remains the live-poll path's own job, unchanged). The three new
    # `webhook_*` columns are a read-only, webhook-sourced SNAPSHOT,
    # deliberately distinct from the existing `ci_status`/`mergeability`
    # columns (which the live-poll path still exclusively owns) --
    # never conflated, never used for a merge/gate decision (see this
    # phase's own doc, Non-goals).
    (36, """
ALTER TABLE repositories ADD COLUMN github_owner_repo TEXT;
ALTER TABLE merge_records ADD COLUMN webhook_ci_status TEXT;
ALTER TABLE merge_records ADD COLUMN webhook_mergeability TEXT;
ALTER TABLE merge_records ADD COLUMN webhook_updated_at TEXT;
"""),
    # B7.1 (docs/B7_WORKSPACE_REPOSITORY_IDENTITY.md): `repositories.
    # repo_path` is the ONLY durable identity a repository has today --
    # a renamed/moved directory re-registers as an orphaned duplicate,
    # disconnected from every Task/Change/Release/evidence row the OLD
    # id still owns. `git_fingerprint` is DERIVED_TRUTH (a real git
    # root-commit-SHA hash, GitWorkspaceService.repo_fingerprint() --
    # never the remote URL alone, survives a rename/move/re-clone/
    # remote change, works for a local-only repo with no remote at
    # all) -- nullable, computed lazily (at registration, and via a
    # bounded startup backfill for rows registered before B7), never a
    # guess when a repo has no commits to fingerprint.
    (37, """
ALTER TABLE repositories ADD COLUMN git_fingerprint TEXT;
"""),
    # Agent observability P0 (specs/001-agent-observability-recovery,
    # DRAFT): the read-only per-task observability view bounds its
    # agent_sessions read by task_id. Every other evidence table it reads
    # already has a task_id / (workspace_type, workspace_id) index. Index
    # only -- no data change; rollback is DROP INDEX.
    (38, """
CREATE INDEX IF NOT EXISTS idx_agent_sessions_task ON agent_sessions(task_id, id);
"""),
    # V39: ORCH-STD Task Contract V2 dispatch gate. Existing Tasks are
    # explicitly retained as V1 history and must be upgraded before a new
    # coding dispatch; new rows default to V2, including Planner materialized
    # Tasks. Contract contents remain in implementation_prompt, the existing
    # human-authored source of Task intent.
    (39, """
ALTER TABLE tasks ADD COLUMN task_contract_version TEXT NOT NULL DEFAULT 'V2';
UPDATE tasks SET task_contract_version='V1';
"""),
    # V40: stable human owner label for Change-level orchestration and
    # factual recovery blockers. Existing goals remain explicitly unassigned.
    (40, """
ALTER TABLE changes ADD COLUMN owner_name TEXT NOT NULL DEFAULT '';
"""),
    # V41: idempotent link from a persisted executor report to its real
    # AgentSession; manual/historical reports remain NULL and unchanged.
    (41, """
ALTER TABLE verification_reports ADD COLUMN source_session_id INTEGER REFERENCES agent_sessions(id);
ALTER TABLE verification_reports ADD COLUMN report_sha256 TEXT;
CREATE UNIQUE INDEX idx_verification_report_source_session
  ON verification_reports(source_session_id) WHERE source_session_id IS NOT NULL;
"""),
    # V42: an executor-authored final response captured through Codex CLI's
    # supported --output-last-message file, separately identified from
    # interactive PTY output (which may contain an echoed prompt).
    (42, """
ALTER TABLE agent_sessions ADD COLUMN completion_transport TEXT NOT NULL DEFAULT 'PTY_INTERACTIVE';
ALTER TABLE agent_sessions ADD COLUMN final_output_path TEXT;
ALTER TABLE agent_sessions ADD COLUMN final_output_sha256 TEXT;
ALTER TABLE agent_sessions ADD COLUMN final_output_text TEXT;
ALTER TABLE agent_sessions ADD COLUMN final_output_status TEXT NOT NULL DEFAULT 'NOT_CONFIGURED';
"""),
    # V43: one durable lease for the existing cleanup-worker-driven
    # ProjectFlow supervisor tick. This is coordination metadata only;
    # task/incident state and recovery evidence stay in their existing
    # authoritative rows and workspace_events.
    (43, """
CREATE TABLE IF NOT EXISTS orchestration_leases(
  lease_key TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  expires_at REAL NOT NULL,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""),
    # V44 (D1, PR #137 §5.1): monotonic fence generation per lease key.
    # Additive only: existing rows read 0 ("unfenced legacy"), which is never
    # a valid fence; the next acquisition after expiry/release makes it 1.
    # The generation is bumped inside the acquiring transaction and is never
    # reset: release_lease() now expires the row instead of deleting it.
    (44, """
ALTER TABLE orchestration_leases ADD COLUMN fence_generation INTEGER NOT NULL DEFAULT 0;
"""),
    # V45 (pf-fence-v2, #172 review F3): the highest expires_at ever handed out
    # for the CURRENT generation (acquire/renew raise it, release never lowers
    # it). A successor generation may be minted only after it + a takeover
    # grace, so a deposed holder's time-bounded fence never overlaps the next.
    # Additive and nullable: NULL = no time-bounded fence was ever issued.
    # fence_grace_seconds: the takeover grace in force once a time-bounded
    # fence was issued (MAX, never lowered). Every process sharing the database
    # honours it, whatever grace it was configured with (Codex review of #143).
    (45, """
ALTER TABLE orchestration_leases ADD COLUMN fence_not_after REAL;
ALTER TABLE orchestration_leases ADD COLUMN fence_grace_seconds REAL;
"""),
]


class Database:
    def __init__(self, path: Path):
        self.path = path
        # Track A1 (A1.2/A1.5/A1.6) perf fix: OPT-IN, request-scoped
        # memoization of read queries -- explicitly NOT the "long-lived
        # shared connection" change A1.2 forbids without proof of safety
        # (connection-per-call semantics below are completely unchanged;
        # every cache miss still opens a fresh connection exactly as
        # before). Callers must explicitly open `with db.memoize():`
        # around ONE read-only request/composition (e.g. GET /changes) --
        # never wrap a route that writes, since execute()/event() are
        # deliberately NOT memoized (a write's result, and any read made
        # after it, must always be live). This is what finally collapses
        # the remaining N+1 fan-out A1.1's benchmark showed surviving
        # TaskDecisionService.evaluate()'s own memoization: identical
        # per-task SELECTs issued from separate accessor methods
        # (dependencies_for, the DEPLOYMENT_REQUESTED condition check,
        # deploy-failure detection, ProductAcceptanceService's own
        # sub-queries, ...) without threading a prefetch context through
        # every one of their signatures.
        self._memo = RequestMemo()
    def memoize(self):
        """`with db.memoize(): ...` around one read-only HTTP
        request/composition operation. See RequestMemo for the
        reentrant/thread-isolation contract."""
        return self._memo.scope()
    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
            applied = {r[0] for r in db.execute("SELECT version FROM schema_migrations").fetchall()}
            for version, sql in MIGRATIONS:
                if version in applied: continue
                # P0 (docs/CORE_USABILITY_QUALIFICATION.md failure/
                # recovery matrix: 'interrupted migration'): reproduced
                # directly -- executescript() applies each statement as
                # it goes (SQLite auto-commits DDL), never atomically,
                # so a script that fails partway through leaves earlier
                # statements' effects committed but this version never
                # gets INSERTed into schema_migrations. The NEXT startup
                # then retries the WHOLE script from statement 1, which
                # now fails with an opaque "duplicate column"/"table
                # already exists" error that names neither the stuck
                # migration version nor what actually happened -- a real
                # incident during this project's own B4 phase, confirmed
                # to still reproduce exactly this way. Never attempted
                # automatic reconciliation here (this codebase's own
                # established "REFUSED, never guessed" precedent for
                # anything data-safety-adjacent) -- just a clear, honest
                # error naming the exact migration and the real cause,
                # so an operator isn't left debugging a cryptic SQLite
                # message with no context at all.
                try:
                    db.executescript(sql)
                except sqlite3.OperationalError as exc:
                    raise sqlite3.OperationalError(
                        f"Migration {version} failed partway through and could not be completed: {exc}. "
                        f"This usually means an earlier attempt at migration {version} was interrupted "
                        f"(a crash/restart mid-migration) and partially applied -- inspect the real schema "
                        f"(PRAGMA table_info/sqlite_master) against this migration's own SQL before retrying; "
                        f"do not delete or guess at the fix without comparing them.") from exc
                db.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
            db.commit()
        finally: db.close()
    def all(self, sql, args=()):
        return self._memo.get(("all", sql, tuple(args)), lambda: self._all_uncached(sql, args))
    def _all_uncached(self, sql, args=()):
        with self.connect() as db: return [dict(r) for r in db.execute(sql, args)]
    def one(self, sql, args=()):
        return self._memo.get(("one", sql, tuple(args)), lambda: self._one_uncached(sql, args))
    def _one_uncached(self, sql, args=()):
        with self.connect() as db:
            row = db.execute(sql, args).fetchone()
            return dict(row) if row else None
    def execute(self, sql, args=()):
        with self.connect() as db:
            cur = db.execute(sql, args)
            return cur.lastrowid
    # --- orchestration leases + D1 fence generation (PR #137 §5.1) ---------
    # A lease row is live only while expires_at is a finite number in the
    # future. Every successful *acquisition* (first insert, takeover after
    # expiry, reacquire after release) increments fence_generation inside one
    # BEGIN IMMEDIATE transaction, so two processes can never observe the same
    # generation for different holders. A same-owner acquire while still live
    # is the pre-existing no-op (no extension, no new generation); extending
    # is renew_lease(), a compare-and-set on (owner, generation). Reads use a
    # fresh connection, never the request memo: the memo is not authoritative
    # across processes.
    @staticmethod
    def _lease_live(expires_at, now: float) -> bool:
        return (isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool)
                and math.isfinite(expires_at) and now < expires_at)
    @staticmethod
    def _lease_expired(expires_at, now: float) -> bool:
        # Mirrors the original UPSERT predicate `expires_at < now`: NULL, text,
        # +inf and NaN rows are neither live nor taken over (operator repair).
        return (isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool)
                and not math.isnan(expires_at) and expires_at < now)
    @staticmethod
    def _valid_ttl(ttl_seconds) -> bool:
        # Bounded (review r1 P2): an absurd TTL fails closed instead of raising
        # OverflowError in `now + ttl` or when SQLite binds the value.
        return (isinstance(ttl_seconds, (int, float)) and not isinstance(ttl_seconds, bool)
                and 0 < ttl_seconds <= MAX_LEASE_TTL_SECONDS and math.isfinite(ttl_seconds))
    def acquire_lease_generation(self, lease_key: str, owner_id: str, ttl_seconds, *,
                                 takeover_grace_seconds=0.0) -> int | None:
        """Acquire `lease_key` for `owner_id`; return its fence generation or None.

        0 is returned only for a pre-V44 lease the same owner still holds; it
        is never a valid fence (see lease_fence).

        pf-fence-v2: with `takeover_grace_seconds` G > 0 a NEW generation is
        minted only once `now >= max(expires_at, fence_not_after) + G`, also
        after a voluntary release (which zeroes expires_at but never lowers
        fence_not_after). G must be >= 2*skew + send_budget of the receivers.
        G = 0 keeps the V44 behaviour exactly."""
        if not isinstance(owner_id, str) or not owner_id or not self._valid_ttl(ttl_seconds):
            return None
        if (isinstance(takeover_grace_seconds, bool) or not isinstance(takeover_grace_seconds, (int, float))
                or not math.isfinite(takeover_grace_seconds) or takeover_grace_seconds < 0):
            return None
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = conn.execute("SELECT * FROM orchestration_leases WHERE lease_key=?", (lease_key,)).fetchone()
            # A pre-V45 table (no fence_not_after) keeps V44 behaviour without a
            # grace and refuses with one (it cannot prove the issued bound).
            has_bound = self._lease_has_bound(conn)
            if row is None:
                if has_bound:
                    conn.execute("INSERT INTO orchestration_leases(lease_key,owner_id,expires_at,updated_at,"
                                 "fence_generation,fence_not_after) VALUES(?,?,?,CURRENT_TIMESTAMP,1,?)",
                                 (lease_key, owner_id, now + ttl_seconds, now + ttl_seconds))
                else:
                    conn.execute("INSERT INTO orchestration_leases(lease_key,owner_id,expires_at,updated_at,"
                                 "fence_generation) VALUES(?,?,?,CURRENT_TIMESTAMP,1)",
                                 (lease_key, owner_id, now + ttl_seconds))
                return 1
            generation = row["fence_generation"]
            if not isinstance(generation, int) or isinstance(generation, bool) or generation < 0:
                return None  # corrupt counter: refuse rather than guess a generation
            if self._lease_live(row["expires_at"], now):
                return generation if row["owner_id"] == owner_id else None
            if not self._lease_expired(row["expires_at"], now):
                return None
            if has_bound:
                recorded = row["fence_grace_seconds"]
                if recorded is not None:
                    if (isinstance(recorded, bool) or not isinstance(recorded, (int, float))
                            or not math.isfinite(recorded) or recorded < 0):
                        return None  # corrupt recorded grace: refuse rather than guess
                    # A timed fence was issued under this grace: it binds every
                    # process, including one configured with a smaller grace.
                    takeover_grace_seconds = max(takeover_grace_seconds, recorded)
            if takeover_grace_seconds > 0:
                if not has_bound:
                    return None
                issued = row["fence_not_after"]
                if issued is not None and (isinstance(issued, bool) or not isinstance(issued, (int, float))
                                           or math.isnan(issued)):
                    return None  # corrupt bound: refuse rather than guess
                bound = max(row["expires_at"], issued if issued is not None else 0.0)
                if not math.isfinite(bound) or now < bound + takeover_grace_seconds:
                    return None  # the deposed generation may still be writing
            generation += 1
            if has_bound:
                # The recorded grace was enforced for the outgoing generation
                # above; the successor starts without one and records its own
                # only if it issues a timed fence (Codex re-review of #143).
                conn.execute("UPDATE orchestration_leases SET owner_id=?,expires_at=?,fence_generation=?,"
                             "fence_not_after=?,fence_grace_seconds=NULL,updated_at=CURRENT_TIMESTAMP "
                             "WHERE lease_key=?",
                             (owner_id, now + ttl_seconds, generation, now + ttl_seconds, lease_key))
            else:
                conn.execute("UPDATE orchestration_leases SET owner_id=?,expires_at=?,fence_generation=?,"
                             "updated_at=CURRENT_TIMESTAMP WHERE lease_key=?",
                             (owner_id, now + ttl_seconds, generation, lease_key))
            return generation
    def acquire_lease(self, lease_key: str, owner_id: str, ttl_seconds: int, *,
                      takeover_grace_seconds=0.0) -> bool:
        return self.acquire_lease_generation(lease_key, owner_id, ttl_seconds,
                                             takeover_grace_seconds=takeover_grace_seconds) is not None
    def renew_lease(self, lease_key: str, owner_id: str, generation: int, ttl_seconds) -> bool:
        """Extend a live lease only if (owner, generation) still match. Never
        changes the generation; an expired lease must be re-acquired."""
        if (not isinstance(owner_id, str) or not owner_id or not self._valid_ttl(ttl_seconds)
                or not isinstance(generation, int) or isinstance(generation, bool) or generation < 1):
            return False
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = conn.execute("SELECT owner_id,expires_at,fence_generation FROM orchestration_leases "
                               "WHERE lease_key=?", (lease_key,)).fetchone()
            if not (row and row["owner_id"] == owner_id and row["fence_generation"] == generation
                    and self._lease_live(row["expires_at"], now)):
                return False
            if self._lease_has_bound(conn):
                conn.execute("UPDATE orchestration_leases SET expires_at=?,"
                             "fence_not_after=MAX(COALESCE(fence_not_after,0),?),updated_at=CURRENT_TIMESTAMP "
                             "WHERE lease_key=? AND owner_id=? AND fence_generation=?",
                             (now + ttl_seconds, now + ttl_seconds, lease_key, owner_id, generation))
            else:  # pre-V45 table: the V44 renew (Codex review of #143, P2)
                conn.execute("UPDATE orchestration_leases SET expires_at=?,updated_at=CURRENT_TIMESTAMP "
                             "WHERE lease_key=? AND owner_id=? AND fence_generation=?",
                             (now + ttl_seconds, lease_key, owner_id, generation))
            return True
    @staticmethod
    def _lease_has_bound(conn) -> bool:
        """V45 present: both the issued bound and the recorded grace columns exist."""
        columns = {c[1] for c in conn.execute("PRAGMA table_info(orchestration_leases)").fetchall()}
        return {"fence_not_after", "fence_grace_seconds"} <= columns
    def release_lease(self, lease_key: str, owner_id: str, generation: int | None = None) -> bool:
        """Expire (not delete) the lease if `owner_id` (and `generation`, when
        given) still hold it, so the generation survives for the next holder."""
        if generation is not None and (not isinstance(generation, int) or isinstance(generation, bool)):
            return False
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT owner_id,expires_at,fence_generation FROM orchestration_leases "
                               "WHERE lease_key=?", (lease_key,)).fetchone()
            if (not row or row["owner_id"] != owner_id or row["expires_at"] == 0
                    or (generation is not None and row["fence_generation"] != generation)):
                return False
            conn.execute("UPDATE orchestration_leases SET expires_at=0,updated_at=CURRENT_TIMESTAMP "
                         "WHERE lease_key=? AND owner_id=? AND fence_generation=?",
                         (lease_key, owner_id, row["fence_generation"]))
            return True
    #: 2*skew + send_budget with the TMCP #173 receiver defaults (5 s, 25 s).
    MIN_TAKEOVER_GRACE_SECONDS = 35.0

    def lease_fence(self, lease_key: str, owner_id: str | None, *, with_not_after: bool = False,
                    takeover_grace_seconds=None, min_takeover_grace_seconds=None) -> dict | None:
        """`{"authority","generation","holder"}` for a live, fenced lease held
        by `owner_id`; None otherwise (fail closed: not held, expired, legacy
        generation 0, corrupt row or unreadable table).

        `with_not_after` (pf-fence-v2) adds `not_after` = the lease's current
        expires_at. Off by default: a v1 receiver refuses a 4-key fence. A
        timed fence is issued only with a takeover grace of at least
        `min_takeover_grace_seconds` (default 2*skew + send_budget = 35 s), and
        only on a V45 table; issuing it records that grace on the lease row
        (MAX), so every process sharing the database honours it on takeover."""
        if not isinstance(owner_id, str) or not owner_id:
            return None
        if with_not_after:
            return self._timed_lease_fence(lease_key, owner_id, takeover_grace_seconds,
                                           self.MIN_TAKEOVER_GRACE_SECONDS if min_takeover_grace_seconds is None
                                           else min_takeover_grace_seconds)
        try:
            with self.connect() as conn:
                row = conn.execute("SELECT owner_id,expires_at,fence_generation FROM orchestration_leases "
                                   "WHERE lease_key=?", (lease_key,)).fetchone()
        except sqlite3.Error:
            return None
        if not (row and row["owner_id"] == owner_id and self._lease_live(row["expires_at"], time.time())):
            return None
        generation = row["fence_generation"]
        if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
            return None
        return {"authority": lease_key, "generation": generation, "holder": owner_id}

    def _timed_lease_fence(self, lease_key: str, owner_id: str, grace, minimum) -> dict | None:
        def finite(value):
            return (not isinstance(value, bool) and isinstance(value, (int, float))
                    and math.isfinite(value) and value >= 0)
        if not (finite(grace) and finite(minimum) and grace >= minimum and grace > 0):
            return None  # no timed fence without an adequate takeover grace (fail closed)
        try:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if not self._lease_has_bound(conn):
                    return None  # pre-V45: the bound and the grace cannot be recorded
                row = conn.execute("SELECT owner_id,expires_at,fence_generation FROM orchestration_leases "
                                   "WHERE lease_key=?", (lease_key,)).fetchone()
                if not (row and row["owner_id"] == owner_id and self._lease_live(row["expires_at"], time.time())):
                    return None
                generation = row["fence_generation"]
                if not isinstance(generation, int) or isinstance(generation, bool) or generation < 1:
                    return None
                conn.execute("UPDATE orchestration_leases SET "
                             "fence_grace_seconds=MAX(COALESCE(fence_grace_seconds,0),?),"
                             "fence_not_after=MAX(COALESCE(fence_not_after,0),expires_at) "
                             "WHERE lease_key=? AND owner_id=? AND fence_generation=?",
                             (float(grace), lease_key, owner_id, generation))
                return {"authority": lease_key, "generation": generation, "holder": owner_id,
                        "not_after": float(row["expires_at"])}
        except sqlite3.Error:
            return None
    def event(self, kind, entity_id, action, details=""):
        self.execute("INSERT INTO workspace_events(entity_type,entity_id,action,details) VALUES(?,?,?,?)", (kind, entity_id, action, details))
