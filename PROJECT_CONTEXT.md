## PR47 current-main synchronization — 2026-12-01 (candidate; no merge to main)

- Reconciled remote ProjectFlow refs: `main`=`eaf1c4cafe9ba35b9f15fe4c257025b3238387ab`; PR47=`4e0c9f39507f6b86052ddc1153b61fa6610f775d`; stacked PR113=`064f888a4838e2285a5b290e20470565309da6e2`. PR47's existing branch had no other registered local worktree.
- In the existing PR47 branch/worktree, merged current main normally (no force) as `c0be7afe0e63d2a0e602870629fbee4b5d8fefe3`; first parent is PR47 `4e0c9f3`, second parent is main `eaf1c4c`. The merge had no conflict and only brought in the ten main-side observability demo files. PR47 branch update is a source-candidate sync only; main is unchanged.
- Verification on merged candidate: mock-only `tests/test_local_ci_controller.py` — 16 passed, exit 0 with `--noconftest` and a PATH containing no Docker; `scripts/preflight.sh` — PASS, exit 0; `py_compile`, shell syntax checks and `git diff --check` — exit 0. An initial direct pytest invocation was blocked at collection because system Python lacks FastAPI; rerunning the pure mocked test file with `--noconftest` succeeded.
- Did not run `scripts/test.sh`, Docker tests, B06 nested-cgroup canary, service/installer, or shared daemon operations. The PR47 safety document requires real isolated Docker qualification before merging to main. PR113 is still stacked and lacks independent review/official checks; it has not been merged. No approval or full-suite PASS is claimed.
- Next: push this normal merge commit to PR47, verify fresh `local-ci/verify` for its exact head/base, obtain independent technical review and approved isolated-runner canary/full B09 receipt. Merge to main only after all documented gates pass. PR110 remains Mac-owner-owned and untouched; its current-main checkpoint awaits the existing owner's review/handoff.

# ProjectFlow Workspace Manager — project handoff

This checkout is the runner-source branch `agent/codex/local-ci-20261116`, PR
#47. The Dell user service currently runs the previously installed controller
and guest from this branch's prior head `7e349e94f9e9729e18c5e655d96bce5c0799222c`.
Do not infer that editing or pushing this checkout updates the installed files;
only the reviewed, owner-controlled `scripts/local-ci/install.sh` release does.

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

- Current `main` is `cbeaffe417765f2778eeb9ad96cd0db21a9acb69`, advanced from
  the PR's old base `0bd3e299bdad2342ef151bcd00c0b16670ec62be`. It was merged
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
