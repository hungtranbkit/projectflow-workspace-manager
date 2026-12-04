# Agent Task Contract (fleet, PR_LIFECYCLE_V1)

Every coding or deployment task dispatched to any agent (Claude, Codex,
ChatGPT, Terminal MCP sessions) carries this envelope. It is enforced by
`app/services/pr_governance.py` (`TASK_REQUIRED_FIELDS`,
`validate_task_envelope`, `evaluate_completion`), not by trust.

```json
{
  "task_id": "unique id, e.g. dt_... or gh-<repo>-<issue>-<slug>",
  "kind": "CODE | DEPLOY",
  "scope": "files/modules/behaviour this task may change; nothing else",
  "owner": "accountable identity, e.g. claude@dell/<session>",
  "repository": "owner/name",
  "pr": 0,
  "head_sha": "full 40-hex head SHA of the PR you want accepted",
  "claimed_status": "IN_PROGRESS | BLOCKED | DONE",
  "blocker": {"code": "only when BLOCKED", "owner_action": "one minimal owner action"},
  "post_merge": {"commit": "merge commit SHA", "command": "what ran", "exit_code": 0, "receipt": "sha256 or link"},
  "release_manifest": "DEPLOY only: path to projectflow.release-manifest/v1 JSON",
  "approval": {"approved_by": "DEPLOY only", "reference": "link to the approval"},
  "acceptance": {"observed_revision": "DEPLOY only: SHA read back from the live target", "evidence": "receipt link/digest"}
}
```

## Definition of Done (checked by the gate, never self-declared)

- **PR created is not DONE.** A CODE task is DONE only when the PR is
  MERGED, the merged head equals `head_sha`, every required check on that
  head is SUCCESS, an independent review (GitHub approval or ledger receipt
  by a non-owner) covers that exact head, the merge commit is on the base
  branch and a post-merge check bound to the merge commit passed.
- A DEPLOY task additionally needs an approval reference, a release
  manifest that validates with `ready_for_release: true`, a deployed
  revision read back equal to the manifest commit, and acceptance evidence.
  Physical/hardware acceptance stays PENDING until a real device receipt
  exists; claiming it is refused (`UNVERIFIED_HARDWARE_CLAIM`).
- BLOCKED is explicit: give `blocker.code` and one `owner_action`. It is a
  valid outcome, never a fake DONE.
- Claiming DONE when the gate disagrees is recorded as **FALSE_DONE**.

## Commands

```bash
python scripts/pr_governance.py task register task.json   # refuses a second task for the same PR (DUPLICATE_TASK)
python scripts/pr_governance.py task complete task.json   # exit 0 only when DONE; 3 not done; 4 FALSE_DONE
python scripts/pr_governance.py queue --actionable        # what needs doing, by whom
python scripts/pr_governance.py claim <item> --owner <you>
python scripts/pr_governance.py release <item> --owner <you> --reason SESSION_END --checkpoint handoff.json
```

## Rules

- One open work item per PR; claim it before working, so two agents never
  write the same PR. A lease expires after 4 hours and is recorded as a
  handoff; the next owner gets your last checkpoint.
- At most 3 claims per item without progress (a new head SHA resets the
  count); after that the item is ESCALATED with a link for the owner.
- Merging: only `reconcile --apply-merge`, only inside the policy
  `merge_scope`, only with branch protection + required checks green on the
  exact head + independent review, always `--match-head-commit`. Never
  `--admin`, force-push, or hand-posted statuses.
- Close a PR as superseded only after `supersede` recorded the evidence and
  a real successor PR.
- No deployment, flashing, or production change without an approval
  reference. Preparing and validating a release candidate is allowed.
