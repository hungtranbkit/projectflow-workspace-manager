# Project Context

## Current repository snapshot

- Project: ProjectFlow Workspace Manager, Python web application. `AGENTS.md`, `PROJECT.yaml`, and `specs/SPEC.yaml` are authoritative. Application changes use one agent, one branch, one worktree and normal PR + CI gates. Production deployment is disabled in this checkout's project contract.
- This documentation-only handoff is on branch `agent/codex/pfs-master-context-tracker-20261201`, based on `origin/main` at `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`. Commit `bf12b5ec532abb42b7ff22ad1fbb63412027d14a` opened draft PR [#116](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/116); PR was not mergeable at creation and has no independent review yet.
- Existing canonical checkout `/home/dell/workspace/projectflow-workspace-manager` remains on `main` at `8cf138cea6df962613a10ad5695e1db63f33f491`, 60 commits behind its local `origin/main` ref. Its pre-existing `PROJECT.yaml` modification and four untracked `.deb` files were preserved.

## Recent handoff: ProjectFlow Skills + dispatch (2026-12-01)

- Detailed durable work order and PFS-01..12 tracker: [`docs/PFS-MASTER-DELIVERY-PLAN.md`](docs/PFS-MASTER-DELIVERY-PLAN.md).
- Live PR heads observed: ProjectFlow #114 `49781a0d9883d4f05135961e9372562cb4159ac1`, #115 `0e37fd669e6773e738e57993d7f28eed4ab98810` stacked on #114. GitHub Actions run `46605047334` (#114) and `46605107220` (#115) were `in_progress` at the last observation. No manual rerun/dispatch was made.
- Documentation PR #116 CI run `46606544882` for head `bb66232ffa91a97b3f44683be05990f20b9896ab` was `in_progress` at 08:23 UTC; subsequent documentation commits supersede that head, so check Actions on the latest SHA. Official OpenAI/Claude Code docs cross-check the `SKILL.md` metadata and package layout; installed Codex/Claude CLI discovery and `.claude/skills` symlink handling remain unverified.
- Terminal MCP #139 head `71cff6f460f966bc9c7193c0c3c7118711ea3c93` had 4/4 successful check runs and no formal review submission. Its issue comment `https://github.com/hungtranbkit/terminal-mcp/pull/139#issuecomment-7298164820` records this state; do not merge while its owner-coordinated exact-main transaction is active.
- Terminal MCP fleet list showed Dell, M910, MacBook Linux, and NEC online; HP online but overloaded; Windows/dell-5530/mac17/local offline. Terminal MCP connector advertised server 0.13.0. Fleet listing alone does not establish controller source SHA or native CLI execution. The denied canary lane was not accessed.
- Existing sessions `pf-skills-master-release-dell-20261201` and `pf-skills-pr114-qa-dell-20261130` were observed as RUNNING. Do not send duplicate work or interrupt them. `pf-skills-pr114-review-mac-20261201` has prior NODE_UNREACHABLE evidence; do not blindly retry.
- No application code, API, schema, dependency, configuration, or deployment changes have been made in this documentation worktree. No tests/build/lint were run. GitHub Actions for the PR heads above are the only test evidence currently observed here.

## Remaining gates / next action

- Finish exact-head CI review on #114/#115 and obtain independent reviewer identity. Resolve the actual red-to-green test baseline and run applicable full tests; do not claim subset success as full green.
- Coordinate native Codex/Claude invocation evidence through the existing owner lane. Never report guidance selection/delivery as invocation or task completion.
- Prepare, but do not execute, release r5 actions until all exact packet hashes, independent reviews, node-owner ACKs, checkpoint/window/attestation and fresh resource gates are met. No production stage/restart or production flag enablement has approval in this handoff.
- #115 needs exact-head source/security/tenant review, authenticated two-tenant isolation, real delivery-receipt correlation, and PC/iPhone acceptance. Public GitHub Pages is not its authenticated service endpoint.
- Keep P1 routes/invocation receipts out of the P0 critical path. See tracker for owners, dependencies, evidence and status vocabulary.

## Verification and release record

- Documentation worktree status at handoff creation: branch above, clean before adding these two documentation files.
- Not verified/deployed: production `/skills`, native Claude compatibility, native Codex command exit 0, controller release runtime, physical iPhone acceptance, merge/rollback.
- PR #116 is draft; exact-head CI and independent review remain pending. Do not mark this documentation handoff merged until normal PR gates pass.
