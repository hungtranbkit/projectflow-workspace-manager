## PR47 current-main synchronization — 2026-12-01 (candidate; no merge to main)

- Reconciled remote ProjectFlow refs: `main`=`eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`; PR47=`4e0c9f39507f6b86052ddc1153b61fa6610f775d`; stacked PR113=`064f888a4838e2285a5b290e20470565309da6e2`. PR47's existing branch had no other registered local worktree.
- In the existing PR47 branch/worktree, merged current main normally (no force) as `c0be7afe0e63d2a0e602870629fbee4b5d8fefe3`; first parent is PR47 `4e0c9f3`, second parent is main `eaf1c4c`. The merge had no conflict and only brought in the ten main-side observability demo files. PR47 branch update is a source-candidate sync only; main is unchanged.
- Verification on merged candidate: mock-only `tests/test_local_ci_controller.py` — 16 passed, exit 0 with `--noconftest` and a PATH containing no Docker; `scripts/preflight.sh` — PASS, exit 0; `py_compile`, shell syntax checks and `git diff --check` — exit 0. An initial direct pytest invocation was blocked at collection because system Python lacks FastAPI; rerunning the pure mocked test file with `--noconftest` succeeded.
- Did not run `scripts/test.sh`, Docker tests, B06 nested-cgroup canary, service/installer, or shared daemon operations. The PR47 safety document requires real isolated Docker qualification before merging to main. PR113 is still stacked and lacks independent review/official checks; it has not been merged. No approval or full-suite PASS is claimed.
- Next: push this normal merge commit to PR47, verify fresh `local-ci/verify` for its exact head/base, obtain independent technical review and approved isolated-runner canary/full B09 receipt. Merge to main only after all documented gates pass. PR110 remains Mac-owner-owned and untouched; its current-main checkpoint awaits the existing owner's review/handoff.

# ProjectFlow Workspace Manager — project handoff

## Recent isolated B09 qualification candidate (2026-12-01)

- PR #113 branch `agent/codex/pr47-cgroup-canary-20261130` was at
  `6f5e3f4b849d9a54e824101e7ba2fccd7769fb0b` before this change. The source
  implementation commit is `1760fe9f058894d636b29d4f7bc3601fde0f35ee`
  (tree `31e2e0c6ae3a0e3750d2fec749f4fc5630900fcb`), followed by regression
  test commit `c579d51215466cd8fd54f48ee3b2395faf79d86d` (tree
  `d7b1dd29e3f9bbc09b4a4d417579f3f8e979c618`) proving engine identity is
  rechecked before removing an inspected canary ID, and image cleanup commit
  `39a368461abce53d05e367b2387b9df6529c665c` (tree
  `66dfb7e1a0d3a499958be7d025e7e6fbdc940cfd`) verifies source label, digest,
  and sole tag before removing the exact one-shot image tag. It records cleanup
  status in `qualification.json`, followed by preflight commit
  `89e64c5aec1c4d3174f9ff6d399acf32d7fa6adb` (tree
  `f9ffeeee11e755a6e3220968c702df2299221924`), which requires affirmative
  Docker “no such image” evidence before building and emits a refusal receipt
  otherwise. Test commit `7169bef947d441794a672c7d20b1c98cebda096d` (tree
  `e7009dfc1be7c80a79cfcbb5bbf59818859835a7`) proves a cleanup timeout after
  a successful guest still yields a failed qualification receipt. Handoff-only
  commits also follow. Build-failure hardening commit
  `d518912ccd5c2bdde1e39f269b30f4a8b6029801` (tree
  `548a6a6424c5c1823a4a60ef6abe6dfacdffd34f`) writes a private failure receipt
  and removes a partial one-shot image only after source label and exact-tag
  validation; tests assert the Docker build label matches the cleanup label.
  The candidate adds an owner-invoked
  `--b09-once` mode to
  `scripts/local-ci/controller.py`, separate private state and a runner-SHA
  labeled image, exact PR #107 pin checks before build, a shared lock with the
  ordinary publisher, no CI status publishing, and the existing per-run
  bounded DinD contract. The image context contains only the checked-in
  Dockerfile and B09 entrypoint. The cgroup receipt now records nested Docker
  server version/engine ID/cgroup driver+version and bounded outer
  `/sys/fs/cgroup/docker` type/controller/subtree state. Canary mutation now
  fails closed on engine mismatch; cleanup exceptions/timeouts preserve a
  failed JSON/JUnit receipt.
- `tests/test_local_ci_controller.py`: 36 tests passed with Docker omitted from
  PATH, exit 0; JUnit SHA-256
  `4d8caefb8ea82c57341a0eb1f843c05b8ef8e90ff77bc6b193219857658a8536`.
  Python source/test compilation, shell syntax checks, and `git diff --check`
  passed. No Docker daemon or actual cgroup canary was accessed; this is mocked
  source verification, not B09 acceptance.
- The one-shot route has not been invoked: the installed Dell controller lacks
  the B09 entrypoint/config, and no independent review/authorized isolated
  execution receipt is available. The route requires approval by the runner
  owner after exact-source review. No service, timer, daemon, publisher,
  Docker resource, or host setting changed. Historical exit 125 remains
  unresolved until actual diagnostics from an approved isolated runner.
- PR #47 remains at exact head
  `e0d2bceda847f4e3319a64016069b935408ea75f` with its 138-test
  `local-ci/verify` success. PR #107 pin remains head
  `534ad5d0051bfa32a101997a78a35519379db576`, base
  `00d4b812a0da3ffc9a0ae0b89977cc54490fee6a`. Next: push this candidate to
  candidate is pushed to existing PR #113. Obtain independent review, then use
  the approved one-shot executor for fresh cgroup diagnostics and the exact pinned full
  suite. Do not install it into the active publisher or count mocked tests as
  live acceptance.

This worktree is PR #113 branch `agent/codex/pr47-cgroup-canary-20261130`,
stacked on PR #47's runner-source branch `agent/codex/local-ci-20261116`.
The Dell user service uses separately installed controller/guest files.
Pushing this branch does not update those files; only a reviewed,
owner-controlled release can do so.

## Current B09 runner delta

- Adds a pinned opt-in config at `scripts/local-ci/b09-full-suite.json` for PR
  #107 head `534ad5d0051bfa32a101997a78a35519379db576` and exact base
  `00d4b812a0da3ffc9a0ae0b89977cc54490fee6a`. The config loader enforces a
  private mode-0700 directory and mode-0600 owner file. The target PR is fetched
  separately and selected only while its owner, same-repository identity, open
  state, head, base ref, and base SHA match. Normal main-target PR selection is
  unchanged.
- The B09-only outer container keeps the existing resource caps and trusted
  privileged DinD boundary, with no host bind mount or host network. A container
  private tmpfs holds `/run/projectflow-local-ci/<run-id>/docker.sock`; a new
  image entrypoint validates the run ID/endpoint and creates the mode-0700
  directory. The controller enforces mode 0600 on the socket, inspects exact
  container labels/mounts, queries the live nested engine ID, then creates and
  copies a private mode-0400 attestation.
- The fixed runner guest installs test dependencies then calls the exact
  checkout's `scripts/local-ci/b09-full-guest.sh` for the opt-in only. Its
  controller record validates command exits, source identities and JUnit/log
  hashes. It does not publish `local-ci/verify`; ordinary fast/remaining
  jobs and their status publisher remain unchanged.
- Updated existing `docs/ci/LOCAL_CI.md` with the opt-in contract, activation
  boundary and test commands. No live service, timer, image, Docker resource,
  privilege, or publisher was changed. A mode-0700 off-repository rollback
  snapshot of installed controller, guest and units was captured on Dell.

## Verification and next action

- At the time of integration, `main` was
  `cbeaffe417765f2778eeb9ad96cd0db21a9acb69`, advanced from the PR's old base
  `0bd3e299bdad2342ef151bcd00c0b16670ec62be`. It was merged
  normally into this branch in merge commit `44eec2a` (no force/reset).
- The only merge conflict was `scripts/ci-test.sh`. The resolution preserves
  current main's fast/remaining Harness test inventory, adds
  `tests/test_local_ci_controller.py` to fast so the runner changes are
  exercised, and retains the branch's opt-in `full` and guarded `live` modes.
  The prior official failure for the old head was `test_ephemeral_run_basic_success`:
  Docker exit 125, nested cgroup v2 domain invalid; 87 passed, 1 failed. The
  previous broad fast tier had selected that sandbox test; current main's
  deliberately scoped publisher inventory avoids that unrelated Docker
  runtime test. The actual publisher must confirm the merged head.
- Focused `tests/test_local_ci_controller.py`: 16 passed, exit 0 with Docker
  absent from `PATH`; isolated scratch JUnit SHA-256
  `1a5cc3805b453a9498ee7f59a24e737bdd824d9dc7b34e9694b3da0f585df414`.
  The scratch copy avoids app `tests/conftest.py`, which imports FastAPI not
  installed in the host Python. No Docker command or daemon was used.
- `scripts/preflight.sh` passed; Bash/Shell syntax, B09 JSON parse, and
  `git diff --check origin/main` passed. A whole merge diff check against the
  old first parent includes existing Markdown hard-break trailing spaces from
  current main; those files were left unchanged.
- The official user timer was active before push; its service was inactive at
  inspection. Installed controller, guest, image, service and config remain
  unchanged. No full Docker suite was run. After push, read the genuine
  `local-ci/verify` status/result for the exact merged head; do not install or
  treat prior failure as cleared until a new passing result exists.
- The installed image was read-only inspected as
  `sha256:b93950af33be316bc379f6caeda87f737d1badad0b8df88a2aceb42e7b01a316`.
  The installed controller/guest and unit/timer files have an off-repository
  rollback snapshot; the live service and timer were not altered.
- PR #47 remains the normal review/release route. Request independent review
  on the updated head; no self-approval. Do not install it until review and
  runner-owner authorization; before activation, reconcile unfinished private
  run records and recheck no job is active. Then use the existing installer
  and qualify the exact B09 receipt. If PR #107's head or base moves, update
  the reviewed pin before any run. B09 acceptance remains open.
