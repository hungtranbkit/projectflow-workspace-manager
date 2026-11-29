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

- `tests/test_local_ci_controller.py`: 16 passed, exit 0 in a private copied
  test tree with `PATH=/nonexistent`; JUnit SHA-256
  `7e671aa1c58409b3077a2d6995ab4ae91420327290288b72119646c9f1f4d2e9`.
  The test copy avoids the app-level `tests/conftest.py`, whose FastAPI import
  is unavailable in the host Python. The standard in-repository pytest command
  therefore could not start; this was an environment dependency error, not a
  test failure.
- Python compilation, shell syntax checks, and `git diff --check` passed. No
  Docker executable/daemon was invoked, and no actual full suite was run.
- The installed image was read-only inspected as
  `sha256:b93950af33be316bc379f6caeda87f737d1badad0b8df88a2aceb42e7b01a316`.
  The installed controller/guest and unit/timer files have an off-repository
  rollback snapshot; the live service and timer were not altered.
- PR #47 remains the normal review/release route. The new code/config is staged
  there for independent review. Do not install it until review and runner-owner
  authorization; before activation, reconcile the existing unfinished private
  run records and recheck that no CI job is active. Then run the existing
  installer and qualify the exact B09 receipt. If PR #107's head or base moves,
  update the reviewed pin before any run. B09 acceptance remains open.
