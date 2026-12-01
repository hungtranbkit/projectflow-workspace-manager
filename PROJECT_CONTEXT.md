# ProjectFlow Workspace Manager — project handoff

## Recent isolated B09 canary candidate (2026-12-01)

- Draft PR #113 remains stacked on PR #47 and is not installed. Its branch
  `agent/codex/pr47-cgroup-canary-20261130` now ends at
  `45b7a0bc1ddc0c77f079a505ed8d39388e8f04f5`; source/test commit
  `ea75a4f33b330c4d622c01a50741c2704cf827c0` adds a
  bounded read-only cgroup snapshot from the exact attested outer run when a
  nested canary exits 125. It records parsed `/proc/self/cgroup`, cgroup2
  mount fields and controller/subtree/type values in the private canary receipt,
  plus a canonical JSON hash. Follow-on commit `45b7a0bc1ddc0c77f079a505ed8d39388e8f04f5`
  persists the diagnostic in the per-run result and documents it. Invalid
  identity, timeout, command failure or malformed output fails closed as
  `unavailable`; it does not alter limits, daemon config, cleanup behavior or
  publisher behavior.
- Regression was first red (`KeyError: outer_cgroup`), then green. The complete
  mocked `tests/test_local_ci_controller.py` file passed 23 tests, exit 0, with
  Docker absent from `PATH`; JUnit SHA-256
  `a344540a802d4bbc799f3e505f844d4279148c40811a74f02c2e049558e04c7b`.
  Python syntax and `git diff --check` passed. No live Docker command ran.
- Historical private PR47 run evidence records Docker/containerd/runc
  `27.5.1 / 1.7.25 / 1.2.4` and exit 125 before workload start because runc
  could not enter cgroup v2 `/sys/fs/cgroup/docker` (“domain controllers …
  invalid state”). That receipt lacks cgroup driver/version and delegation
  evidence. The new diagnostic is evidence capture, not a root-cause fix.
- Installed Dell controller/guest do not include B09 canary routing; no
  approved installed one-shot config exists. No service, daemon, timer,
  publisher, Docker resource or host setting changed. PR #47 still has exact
  head `e0d2bceda847f4e3319a64016069b935408ea75f` and its 138-test
  `local-ci/verify` success, but independent review is not complete. The
  existing Mac reviewer task is blocked, not a PASS. Next: obtain a real
  independent review and owner-authorized runner release, then capture fresh
  cgroup diagnostics and run the exact pinned PR #107 suite in the approved
  per-run isolated daemon. Mocked tests do not satisfy B09 live acceptance.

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
