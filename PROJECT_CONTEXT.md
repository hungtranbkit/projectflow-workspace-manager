# Project Context

## Recent handoff — PFS QA/CI remediation (2026-12-01 18:49 UTC)

- The current tracker details and evidence are in [`docs/PFS-MASTER-DELIVERY-PLAN.md`](docs/PFS-MASTER-DELIVERY-PLAN.md). PRs #114/#115/#117 exact-head Actions runs are now completed failures (each failed `scripts/test.sh`); detailed counts and URLs are in that tracker.
- Isolated deterministic harness remediation is on draft PR #118, current head `f32ae04b746d3029ba66145199f44953ecc6cba5`, base `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`. Prior exact-head run `46681672804` at `54f8dbcf6adbfa4e43792a9de67cb920c9066157` failed (1551 passed, 1 failed, 1 skipped, 9 deselected, 7 errors); final fixes address a Git 2.56.1 wording assertion and teardown treating synthetic RUNNING DB rows as live PTYs. The corrected exact 9-node regression set passed (exit 0); Exact-head run `46691576214` / job `142800128577` for prior SHA `14035a0371eb5fc128f4565e5a905305630b29bf` completed failure: 1551 passed, 1 failed, 1 skipped, 9 deselected; preflight passed, smoke skipped. Failure was a pre-existing fixed-200ms duplicate-click timing assumption; CI probe completed in about 185ms before second request. Run `46699374192` / job `142828270164` at `4316ffb` completed failure with ten late PTY ENOMEM cases. New run `46718954644` / job `142898751067` at `f32ae04b746d3029ba66145199f44953ecc6cba5` is in progress: preflight passed, test step running. Updated duplicate-click node passed six consecutive focused runs with real runner held behind a test event barrier. Do not claim full suite green. A run on the earlier docs-only head was cancelled and is not evidence.
- Resource telemetry at `cb0caf3` identified per-app CleanupWorker thread leakage (1089 pytest threads by suite end, starting at 2). The new test-only stop/join fix has local RED/GREEN proof; harness + AuthN 28 passed; deterministic workspace/prompt/workflow 16 passed; both finished with 2 pytest threads. A separately selected native Claude test ran on a disposable fixture and failed scope after adding generated PROJECT_CONTEXT.md; see tracker. It is excluded from deterministic CI.
- Native Codex selected `fix-blocker v1.0.0` in the synthetic repo, but sandbox read-only and workspace-write both exited 159 before shell commands ran. This is not successful task execution. Never bypass the sandbox.
- Owner-approved public free Actions remain enabled; no paid runner, flag, merge, deployment or self-approval. #114/#115/#117 now have factual follow-up comments linking the #118 fix and prior failure evidence. Reviewer identity is pending. Follow-up comments including the resource failure and new diagnostic run were posted to #114/#115/#117. Preserve canonical checkout and 27 unrelated blockers.

## Current repository snapshot

- Project: ProjectFlow Workspace Manager, Python web application. `AGENTS.md`, `PROJECT.yaml`, and `specs/SPEC.yaml` are authoritative. Application changes use one agent, one branch, one worktree and normal PR + CI gates. Production deployment is disabled in this checkout's project contract.
- This documentation-only handoff is on branch `agent/codex/pfs-master-context-tracker-20261201`, based on `origin/main` at `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`, and published via draft PR [#116](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/116). Read the live PR for its current head/checks; it has not been reviewed or merged.
- Existing canonical checkout `/home/dell/workspace/projectflow-workspace-manager` remains on `main` at `8cf138cea6df962613a10ad5695e1db63f33f491`, 60 commits behind its local `origin/main` ref. Its pre-existing `PROJECT.yaml` modification and four untracked `.deb` files were preserved.

## Recent handoff: ProjectFlow Skills + dispatch (2026-12-01)

- Detailed durable work order and PFS-01..12 tracker: [`docs/PFS-MASTER-DELIVERY-PLAN.md`](docs/PFS-MASTER-DELIVERY-PLAN.md), refreshed at 08:34Z with the #139 technical review and current Actions state.
- Live PR heads observed: ProjectFlow #114 `49781a0d9883d4f05135961e9372562cb4159ac1`, #115 `0e37fd669e6773e738e57993d7f28eed4ab98810` stacked on #114. GitHub Actions runs `46605047334` (#114) and `46605107220` (#115) remained `in_progress` at 08:34Z. No manual rerun/dispatch was made.
- Documentation PR #116 has had automatic CI runs on successive documentation heads; none is recorded as passing in this handoff. Check Actions on the live latest SHA before merge. Official OpenAI/Claude Code docs cross-check the `SKILL.md` metadata and package layout; installed Codex/Claude CLI discovery and `.claude/skills` symlink handling remain unverified.
- Parent tracker head `09ce61ad861d2741c639c155ada6715b58493c17` run `46608080937` remained in progress at 08:34Z and does not validate later commits. Consult live PR #116 for its current head and Actions; it remains draft/unmerged.
- Terminal MCP #139 head `71cff6f460f966bc9c7193c0c3c7118711ea3c93` had 4/4 successful check runs; targeted suite 338 passed/1 deselected; formal review list empty. An additional read-only review covered direct dispatch/idempotency, owner hint + guarded send, shared deadline, completion receipt, capped health backoff and bounded session fanout; no concrete blocker was found in those hunks. This is not formal approval or live runtime proof. Its issue comment `https://github.com/hungtranbkit/terminal-mcp/pull/139#issuecomment-7298164820` records owner evidence; do not merge while its owner-coordinated exact-main transaction is active.
- Terminal MCP fleet list showed Dell, M910, MacBook Linux, and NEC online; HP online but overloaded; Windows/dell-5530/mac17/local offline. Terminal MCP connector advertised server 0.13.0. Fleet listing alone does not establish controller source SHA or native CLI execution. The denied canary lane was not accessed.
- Existing sessions `pf-skills-master-release-dell-20261201` and `pf-skills-pr114-qa-dell-20261130` were observed as RUNNING. Do not send duplicate work or interrupt them. `pf-skills-pr114-review-mac-20261201` has prior NODE_UNREACHABLE evidence; do not blindly retry.
- This documentation worktree records QA evidence only. No application code, API, schema, dependency, runtime config, or deployment changes were made here. The QA branch changed test harness code under PR #118. GitHub Actions for the PR heads above are the only test evidence currently observed here.

## Remaining gates / next action

- Finish exact-head CI review on #114/#115 and obtain independent reviewer identity. Resolve the actual red-to-green test baseline and run applicable full tests; do not claim subset success as full green.
- Coordinate native Codex/Claude invocation evidence through the existing owner lane. Never report guidance selection/delivery as invocation or task completion.
- Prepare, but do not execute, release r5 actions until all exact packet hashes, independent reviews, node-owner ACKs, checkpoint/window/attestation and fresh resource gates are met. No production stage/restart or production flag enablement has approval in this handoff.
- #115 needs exact-head source/security/tenant review, authenticated two-tenant isolation, real delivery-receipt correlation, and PC/iPhone acceptance. Public GitHub Pages is not its authenticated service endpoint.
- Keep P1 routes/invocation receipts out of the P0 critical path. See tracker for owners, dependencies, evidence and status vocabulary.

## Verification and release record

- Documentation worktree status at handoff creation: branch above, clean before adding these two documentation files. Subsequent refreshes are committed on the same isolated branch and reflected in PR #116.
- Not verified/deployed: production `/skills`, native Claude compatibility, native Codex command exit 0, controller release runtime, physical iPhone acceptance, merge/rollback.
- PR #116 is draft; exact-head CI and independent review remain pending. Do not mark this documentation handoff merged until normal PR gates pass.
