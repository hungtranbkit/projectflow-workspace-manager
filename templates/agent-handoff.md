# Agent Handoff Checkpoint (PR_LIFECYCLE_V1)

Write this JSON when a session ends, a provider changes (Claude -> Codex,
quota), or you hand the item to someone else, then run
`python scripts/pr_governance.py release <item> --owner <you> --reason <REASON> --checkpoint handoff.json`.
`branch`, `head_sha` (40 hex) and `next_step` are required; the release is
refused without them (`CHECKPOINT_INCOMPLETE`).

```json
{
  "branch": "agent/<agent>/<task>",
  "head_sha": "40-hex SHA that is pushed to the remote",
  "worktree": "absolute path on the node, if any",
  "node": "dell-linux | hp-linux | m910 | macbook",
  "next_step": "the single next action for the successor",
  "verified": ["commands actually run, with exit codes"],
  "not_verified": ["what is still unproven"],
  "notes": "anything the successor must not redo or must not touch"
}
```

The next owner's `claim` returns this checkpoint as `resume_checkpoint`.
Unpushed work is not handed off: push to the PR branch first (normal
fast-forward push, never force).
