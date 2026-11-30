# ProjectFlow Workspace Manager — project handoff

## Recent isolated B09 canary candidate (2026-11-30)

- A separate candidate branch `agent/codex/pr47-cgroup-canary-20261130` is based
  on PR #47 head `4e0c9f39507f6b86052ddc1153b61fa6610f775d`; it adds a fail-closed,
  resource-limited nested-Docker cgroup-v2 canary before the existing pinned
  PR #107 full guest. It records immutable canary image ID, numeric exit,
  observed sandbox facts, cleanup disposition, log/JUnit hashes and private
  receipts. Cleanup addresses only the exact canary ID after owner-label checks.
- Changed files: `scripts/local-ci/controller.py`,
  `tests/test_local_ci_controller.py`, `docs/ci/LOCAL_CI.md`, and this handoff.
  Mocked-only
  controller tests exercise command isolation, invalid endpoint refusal,
  successful synthetic receipt, exit 125, timeout classification, foreign
  owner labels and unchanged ordinary status publisher. These do not qualify
  a real daemon.
- Candidate is not installed and no Docker command, service, daemon, publisher,
  or host resource was changed. PR #47 still needs genuine independent review
  and owner-authorized rollout before an actual canary or #107 full suite can
  run. Preserve the existing B09 PR/head/base pin and do not call mocked
  receipt tests live qualification.
- Draft dependent PR #113 is stacked on PR #47. Current branch commit
  `fb57d67696f4b891c1b27975b8534a981da96e41`, tree
  `294803a2d1ec3ca27b819d40fbc1e7199b00f527`. The controller suite records
  22 passed, 0 failed/errors/skipped, exit 0; JUnit SHA-256
  `6ac62737b2067fdd9d93e5942cb52ee92fffbda3eabcd4cfd144d4a1381d2607`.
  Python compile, shell syntax and `git diff --check` also exited 0. Mock
  tests only; live cgroup and B09 full-suite gates remain open.
  Python compile, shell syntax and `git diff --check` also exited 0. PR #47
  still has 138-test `local-ci/verify` success but no formal reviews. Next:
  obtain independent review/owner-controlled PR #47 release, then execute the
  actual canary and pinned PR #107 full guest in the approved isolated runner.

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
