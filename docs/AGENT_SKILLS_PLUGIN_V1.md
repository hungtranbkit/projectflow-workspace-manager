# ProjectFlow operations skills v1

This is the first, isolated foundation of ProjectFlow's agent capability layer.
It preserves the existing archify skill, Terminal MCP, task lifecycle and
review/CI gates. It does not install anything globally, grant permissions,
modify the dispatcher or report a skill as running.

## Inventory

| Skill | Purpose |
| --- | --- |
| fix-blocker | Reproduction, root cause, regression and bounded recovery |
| session-cleanup | Read-only inventory and safe dry-run, preserving checkpoints |
| merge-deploy | Commit-pinned release evidence, review, CI, canary and rollback |
| esp32-acceptance | Correct node/serial and evidence-first hardware verification |
| knowledge-save | Redacted, deduplicated knowledge records with provenance |

Canonical sources: .agents/skills/<id>/SKILL.md. Claude aliases use the same
repository convention as archify (.claude/skills symlinks). The JSON catalog
lists version, routing hints, time budget, capability hints and expected
evidence. These are descriptive, **not** runtime grants, automatic routing or
enforced deadlines. Authorization remains with existing platform controls.

## Validate and package

From a clean, trusted checkout (Python 3.11+):

    python scripts/build_agent_skills_plugin.py --check
    python -m pytest tests/test_agent_skills_plugin.py
    python scripts/build_agent_skills_plugin.py --output /tmp/projectflow-ops-v1

The output path must not already exist. A new portable directory contains
plugin.json and skills/<id>/SKILL.md, with no MCP configuration, hooks, secrets
or installer. Package separately from the project-native discovery paths to
avoid loading duplicate skill names. Use the installed client's supported
local plugin/marketplace workflow; verify actual CLI version and commands before
installation. See https://developers.openai.com/plugins/build/plugins and
https://developers.openai.com/plugins/concepts/skills.

## Native canary

1. In an isolated checkout/session, inspect the installed Codex version and
   verify discovery of the project's .agents/skills. In Claude Code, validate
   symlink support and .claude/skills discovery; do not assume compatibility.
2. Ask for an explicit fix-blocker or session-cleanup dry-run on a synthetic
   task; observe skill selection and record task/session/node, commit and
   actual output. Do not touch production, terminate sessions or use real
   customer data. Confirm existing authorization gates still apply.
3. Record selection, evidence and actual result; do not count file presence
   or packaging tests as a runtime canary. Verify disabled/rollback behavior.
4. Only after review and successful canary consider dispatcher integration:
   explicit opt-in, approved catalog version, task metadata, deterministic
   selection reasons, evidence receipts and truthful dashboard display. Do
   not duplicate TaskDecisionService or write derived lifecycle statuses.

Rollback: do not install the generated package; disable/uninstall any installed
copy through supported client controls, or revert the PR through normal review.
No service configuration, database migration or production change is required
for this foundation. Full dispatcher integration, live RAG writes and fleet
canary remain separate acceptance work.
