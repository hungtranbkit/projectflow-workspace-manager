# PR lifecycle governance (#133, PR_LIFECYCLE_V1)

Owner directive #133: enforce the PR lifecycle, merge ownership and release
Definition of Done in code. Policy context: #104 AUTONOMY_FIRST (act within
authority, explicit blockers, no fake DONE) and #97 (one tracker, no second
task store, no duplicate dispatch).

## What it is and what it reuses

| Piece | Where |
|---|---|
| Policy + ledger + completion gate + release validator | `app/services/pr_governance.py` |
| Runtime / only GitHub executor | `scripts/pr_governance.py` |
| Watched repositories, read-only repos, merge scope, default owners | `config/governance/policy.json` |
| Actionable queue UI / API (read-only) | `GET /governance`, `GET /api/governance/queue` |
| Shared agent templates | `templates/agent-task-contract.md`, `templates/agent-handoff.md`, `templates/agent-completion-report.md` |
| MESFlow read-only acceptance fixture | `tests/fixtures/governance/mesflow-20261204/` |
| Tests (required `local-ci/verify` fast tier) | `tests/test_pr_governance.py` |

Not duplicated: `TaskDecisionService` stays the only source of ProjectFlow
Task status; `TaskDispatchGate` stays the only dispatch gate; Terminal MCP's
durable task store stays the dispatcher. This ledger covers fleet PRs
(including repos ProjectFlow does not manage) and **dispatches nothing**.
Merges go through GitHub branch protection, never around it.

## Rules enforced

- **One item per PR.** A partial unique index allows one open work item per
  PR; the kind is the single next action (`CLOSE_SUPERSEDED`,
  `WAIT_DEPENDENCY`, `RETARGET`, `RESOLVE_CONFLICT`, `FIX_CI`,
  `ADDRESS_REVIEW`, `FINISH_DRAFT`, `RUN_CI`, `WAIT_CI`, `UPDATE_BRANCH`,
  `REVIEW`, `MERGE`, `ESCALATE_MERGE`, `ESCALATE`). Reconciling unchanged
  state adds no event and no item.
- **Flags:** AGED (>24 h since creation), UNOWNED, DRAFT, CONFLICTING,
  CI_FAILING / CI_MISSING / CI_PENDING, BEHIND, STACKED, SUPERSEDED,
  SUPERSEDE_CLAIMED_UNVERIFIED, CHANGES_REQUESTED, UNREVIEWED.
- **Ownership:** `claim` is atomic (`BEGIN IMMEDIATE`) with a 4 h lease;
  another identity is refused while the lease is live. At most
  `max_attempts` (3) claims without progress, then `ESCALATED` with a PR
  link; a new head SHA resets the budget. `--assign-default` assigns the
  policy lane to unowned actionable items.
- **Handoff/recovery:** `release` requires `branch`, `head_sha`, `next_step`;
  the next `claim` returns it as `resume_checkpoint`. An expired lease is
  recorded as a `LEASE_EXPIRED` handoff by the next reconcile, so a dead
  session or provider switch never strands an item.
- **Automatic merge** only when: repo in `merge_scope` (not `read_only`),
  base is the default branch, branch protection readable with required
  checks, every required check SUCCESS on the exact head, independent
  review of that head (GitHub approval or ledger receipt by an identity
  that never owned the PR), mergeable and CLEAN, not draft/stacked/
  superseded. The executor re-reads the PR and runs
  `gh pr merge N --merge --match-head-commit <sha>`; `--admin`, `--auto`
  and force are never used.
- **Superseded** PRs are closed only after `supersede` recorded evidence and
  a successor that exists (open or merged); closing is limited to
  `merge_scope` repos.
- **Evidence is read, not claimed.** Required checks must be `SUCCESS`
  (skipped/neutral never count). A ledger review receipt must name a PR
  comment/review that the CLI fetches and that contains the exact head SHA,
  `Reviewer: <id>` and `VERDICT: PASS|FAIL` (a GitHub review must be for
  that commit). Post-merge proof is GitHub statuses on the merge commit or a
  merge commit whose tree equals the tested head's tree; agent-written
  receipts are ignored. A DEPLOY task's approval (`APPROVE DEPLOY <commit>`)
  and acceptance (`ACCEPTANCE: PASS` + commit) are fetched GitHub comments,
  both must be on the task's own repository and PR, and the deployed revision is read as an exact
  `revision`/`commit` JSON field from an https readback URL whose host is in the policy
  `readback_hosts` allowlist (empty by default, so no deploy verifies until the owner lists a target).
  Branch protection is re-read immediately before every merge.
- **Known limit (#127):** all fleet agents and the owner share one GitHub
  login, so a comment proves *what* was recorded and for which exact SHA,
  not *who* wrote it. Review independence and approvals are therefore
  attested and auditable, not cryptographically authenticated, until
  per-agent identities exist. Ledger receipts are labelled `ATTESTED` in
  the queue/UI; a real GitHub approval (`GITHUB`) from another login is
  always accepted. Accepted risk, raised by the independent review.
- **Completion gate:** see `templates/agent-task-contract.md`. PR created is
  not DONE; a claimed DONE that fails is stored as `FALSE_DONE`; a
  verified DONE is terminal; a second task for the same PR is
  `DUPLICATE_TASK`.
- **Release manifest** (`projectflow.release-manifest/v1`): pins version,
  commit, build profile, artifact SHA-256 (checked against the file when a
  path is given), test evidence, rollback and physical acceptance. Refuses
  `STALE_ARTIFACT`, `STALE_TEST_EVIDENCE`, `MISSING_REQUIRED_FIX` (ancestry
  checked via git or the GitHub compare API; unknown fails closed),
  `UNVERIFIED_HARDWARE_CLAIM`. Physical acceptance `PENDING` = valid
  candidate, not releasable.

## Escalation

Escalated items carry `{code, message, link}` and are listed first in the
queue. Delivery to the admin inbox is not wired yet: Terminal MCP's Admin
Inbox is still a draft PR (terminal-mcp #162). Until it merges, the
dashboard and `queue --format json` are the escalation surface.

## Operating it

```bash
python scripts/pr_governance.py reconcile                 # all policy repos, read-only
python scripts/pr_governance.py queue --actionable
python scripts/pr_governance.py review --repo O/R --pr N --head-sha <sha> --reviewer codex@hp/<id> --verdict PASS --evidence <link>
python scripts/pr_governance.py reconcile --apply-merge   # merges only reviewed eligible PRs in merge_scope
python scripts/pr_governance.py release-validate manifest.json --repo O/R
```

Ledger: `~/.local/state/projectflow-workspace-manager/governance/ledger.sqlite3`
(0600, WAL), override with `PROJECTFLOW_GOVERNANCE_DB`. The web routes read
the same file and are served in single-user mode only (404 under
`AUTH_MODE=required`, like Wayfinder).

Periodic run: not installed by this PR (it would be a deployment). A
read-only timer is one owner-approved step; see PROJECT_CONTEXT.md.

Rollback: delete the ledger file; revert the PR. No migration of the main
ProjectFlow DB.
