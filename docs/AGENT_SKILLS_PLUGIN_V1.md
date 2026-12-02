# ProjectFlow operations skills v1

This is the first, isolated foundation of ProjectFlow's agent capability layer.
It preserves the existing archify skill, Terminal MCP, task lifecycle and
review/CI gates. It does not install anything globally, grant permissions,
grant new runtime capabilities or report a skill as running. The optional Builder prompt adapter is disabled by default.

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
evidence. These are descriptive, **not** runtime grants or enforced deadlines. The pilot routing adapter has its own narrower fixed allowlist. Authorization remains with existing platform controls.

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

## Builder prompt pilot (off by default)

Set `PROJECTFLOW_BUILDER_SKILLS=1` only in an isolated ProjectFlow service
environment. The existing canonical Builder prompt composer adds advisory
guidance for two skills (fix-blocker or esp32-acceptance) for Codex and Claude.
Selection uses bounded normalized task-title keywords in English/Vietnamese,
with hardware taking precedence. It loads only version 1.0.0 from the trusted
ProjectFlow checkout, not a managed project or task-supplied path. Unsupported
providers, unknown titles, invalid sources and disabled flag add nothing.
Legacy brief rendering stays unchanged. No automatic merge, deploy, session
deletion, flashing or RAG write is introduced.

The existing prompt preview and delivery audit snapshot show selected ID,
version, source SHA-256 and reason. Delivered prompt digest can be correlated
to the actual session. Selection/delivery are NOT proof of native CLI skill
discovery, invocation or successful execution. No new session state is inferred.

    python -m pytest tests/test_agent_skill_routing.py tests/test_prompt_delivery.py

Rollback: unset the flag (or set it to 0) and restart the service if needed.
Already delivered prompts remain immutable audit evidence. No DB migration.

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
4. Only after review and successful canary consider enabling the pilot beyond
   the isolated service and expanding to other dispatch paths. Preserve the
   existing TaskDecisionService; never write derived lifecycle statuses.

Rollback: do not install the generated package; disable/uninstall any installed
copy through supported client controls, or revert the PR through normal review.
No service configuration, database migration or production change is required
for this foundation. Fleet/Terminal MCP harness integration, dedicated dashboard status, live RAG writes and real CLI canary remain separate acceptance work.

## Skills Center (follow-up)

The running ProjectFlow service exposes a read-only `/skills` page through
the existing navigation. This is not a new page on the public static GitHub
Pages dashboard. It reads the checked-in catalog and shows pilot configuration.
For new successful Builder deliveries it records server-generated structured
guidance metadata with the exact delivered prompt digest in the existing
audit event table. The page only displays matching receipts in repository
visibility scope. Missing/invalid/old receipts remain unknown; never parse
task prompt text to manufacture receipts.

No native skill execution, fleet node mapping, or test completion is inferred
from delivery. The page exposes no prompt body, raw logs or filesystem path.
No database migration, new mutation endpoint, auto-install or privilege
change. The pilot flag remains off by default; control stays in the approved
service configuration. Run `python -m pytest tests/test_agent_skill_center.py
tests/test_prompt_delivery.py tests/test_agent_skill_routing.py` before
deployment and verify mobile/desktop via the authenticated service.
