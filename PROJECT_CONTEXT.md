# Project Context

## Current remediation snapshot

- Repository: ProjectFlow Workspace Manager. `AGENTS.md`, `PROJECT.yaml`, and `specs/SPEC.yaml` are the contracts. Work follows one agent, one assigned branch/worktree, and PR + CI; no main changes, self-approval, merge, or deployment.
- QA remediation branch: `agent/codex/pfs-ci-harness-remediation-20261201`, based on `main` SHA `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`. Implementation commit: `48c4ffcbd38e6d43e03432ab723923c38af31c52`. Dedicated clone: `/home/dell/workspace/.worktrees/projectflow-ci-remediation-main-20261201`.
- PR #114/#115/#117 author branches and the canonical checkout were not modified. Draft PR #118 is open at https://github.com/hungtranbkit/projectflow-workspace-manager/pull/118. The first pull_request run was cancelled because the handoff was being updated with its PR identifier; wait for and record the Actions run on the resulting final head.

## CI failure diagnosis and remediation

- Exact prior Actions runs: #114 `46605047334` at `49781a0d9883d4f05135961e9372562cb4159ac1` (1371 passed/191 failed/20 errors/7 skipped); #115 `46605107220` at `0e37fd669e6773e738e57993d7f28eed4ab98810` (1376/193/20/7); #117 `46607712079` at `4e07c9dd004a71fa5b1ac73eaa8459c632829d6d` (1368/202/20/7). All were preflight PASS, `scripts/test.sh` FAIL, smoke skipped. Workflow: public `CI`, one `ubuntu-latest` runner, active; no paid/custom runner or repo visibility change.
- Exact `main` baseline representative test command (Python 3.11.18, no provider auth variables, clean PATH, Docker CLI stubbed to prevent broad Docker cleanup) reproduced 4 failures and 1 setup error among 5 nodes. `PlannerAgentInvoker.invoke()` looked up a genuine `claude` executable before calling an injected fake runner. Downstream “No Requirement Analysis/Architecture Analysis” and HTML JSON parsing errors followed because deterministic fixtures never created their expected work products. The fake tests now explicitly inject a discovery sentinel together with their own runner; a separate regression asserts missing native CLI still fails closed and does not call the runner.
- Native provider cases are visible as `native_acceptance` (9 collected nodeids). `scripts/test.sh` runs deterministic tests and reports the native inventory. `scripts/test-native-acceptance.sh` requires explicit `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1` and a genuine `claude` executable; it was checked without the gate and returned exit 2 with a BLOCKED message. No native Claude acceptance was run.
- Memory/resource evidence: a single workflow test on baseline left a stale RUNNING DB row when its test-owned subprocess had already exited. TestClient teardown now stops and joins only active session IDs from that client's isolated DB/manager. No host process scan, Docker prune, global resource cleanup, or Docker daemon change was made. The seven workspace-detail PTY cases and exact workflow/worktree memory-failure nodes passed together after scoped cleanup.
- Fake PTY tests had a provider-name mismatch: task workspaces defaulted to Codex while some fixtures registered only Claude. The shared deterministic helper now maps Codex and Claude test sessions to a disposable `bash -c 'echo READY; cat'` PTY. This is not used by native acceptance.
- Golden acceptance tests launched nested pytest with `python3`, which resolved to a system interpreter without pytest on the CI runner. Their temporary PROJECT.yaml and subprocess tests now use the active `sys.executable`.
- `tests/__init__.py` makes local tests imports deterministic; `pyproject.toml` includes both project root and `tests` in pytest `pythonpath`, retaining existing top-level `conftest` imports and `tests.*` imports.

## Verification actually run

Environment: isolated `.venv`, CPython 3.11.18; provider credentials unset; Docker stub in temporary PATH for non-Docker checks.

- Before fix, exact main representative command (five nodeids): exit 1, 4 failed + 1 fixture error.
- Candidate focused fake-provider and harness command: 9 passed, 1 warning, exit 0.
- Candidate representative service group across architecture/spec/test design/planner/review/release/B2/incidents/productization/execution waves: 277 passed, 4 failed, 5 deselected (native marker), exit 1 in 462.75s. All four were deterministic launcher harness mismatches: two fix-loop builders used default Codex without a fake launcher; two wave tests registered Claude while workspaces used Codex.
- Re-ran those exact four failed nodeids after correcting the harness: 4 passed, 1 warning, exit 0 in 8.83s.
- Candidate resource group (`test_workspace_detail_ux.py`, workflow launch regression, worktree autonomous launch and prompt isolation): 13 passed, 1 warning, exit 0 in 65.86s.
- Candidate golden acceptance tests: 2 passed, 2 warnings, exit 0 in 20.52s. Candidate workflow-engine legacy launch node: 1 passed within a combined run whose two golden tests initially exposed a template-format placeholder error; that placeholder was corrected and both golden tests then passed.
- Native inventory: `pytest --collect-only -q -m native_acceptance` collected 9; exit 0. Native gate negative check exited 2 as intended.
- No full deterministic suite or Actions run has yet been performed on the candidate. Do not report CI green until an exact-head workflow receipt is available.

## Current PR/runtime gates and next actions

- Live repository was rechecked public, default branch `main`, Actions enabled, workflow `CI` active; latest main observed at `eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`. No paid runners, budget changes, branch-protection edits, or other repos' Actions settings.
- #114 exact prior failed run: https://github.com/hungtranbkit/projectflow-workspace-manager/actions/runs/46605047334 ; #115: https://github.com/hungtranbkit/projectflow-workspace-manager/actions/runs/46605107220 ; #117: https://github.com/hungtranbkit/projectflow-workspace-manager/actions/runs/46607712079 .
- Open a separate draft PR from this assigned branch and allow its standard CI to run once on the exact head. Use its logs for remaining deterministic regressions; do not rerun the three author branches or merge around checks.
- Then post factual root cause, branch/PR, CI receipt and acceptance matrix to #114/#115/#117. Obtain an independent reviewer (owner will provide identity); do not self-approve. No merge/deploy or production flag changes.
- Native Codex canary: CLI `0.171.0` selected `fix-blocker` v1.0.0 in synthetic repo head `71977dee93e51448c3e0e02d157b1b62d1cb33ac`, skill digest `a2b84c6bce242d9332c860e73cd6b997ce5d0ae5e1d358d2ed84c55389023def`. Both `read-only` and scoped `workspace-write` Codex command attempts exited 159 before even `pwd`, so the synthetic fixture did not run. This is not native skill success or test evidence; do not bypass the sandbox. Claude login status was observed but no paid/native Claude test was executed.
- ProjectFlow #114/#115 skill behavior, Codex CLI native acceptance, platform-specific browser/device checks, independent review, merge and deployment remain unverified. Preserve the existing QA clones, checkpoint, and unrelated blockers.
