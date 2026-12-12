# B09 local CI qualification boundary

## Current supported runner contract

The installed Dell `projectflow-local-ci` service runs the controller at
`/home/dell/.local/share/projectflow-local-ci/controller.py`. The controller
accepts only open, non-draft, same-repository PRs targeting `main`. For an
eligible PR it checks out the PR head, merges current `main`, starts one
`projectflow-local-ci:1` container with a nested `dockerd`, copies the source
tree and fixed `guest.sh` into that container, and removes the exact CI
container after the run. The nested daemon's Unix socket is
`unix:///var/run/docker.sock` inside that CI container; the host socket is not
mounted into the guest.

The installed guest runs `scripts/preflight.sh` and
`scripts/ci-test.sh fast` plus `remaining`. The repository `ci-test.sh` tiers
cover Harness/monitoring; they do not include the B09 Docker cleanup safety
suite. The installed guest does not pass a B09 run ID, owner manifest, or
dedicated endpoint into pytest. Therefore its current normal interface cannot
qualify B09: ordinary pytest invocation correctly fails closed when the B09
fixture reaches real Compose provisioning without verified ownership. PR #107
is also a draft targeting the #102 branch, so the controller will not select
it.

Read-only runner observations on 2026-11-29: the installed timer was active
and the one-shot service was inactive between ticks. PR #108's exact recorded
run used head `b2961d16d24d2256042d6ebb96ee431352f33ba2`, image digest
`sha256:b93950af33be316bc379f6caeda87f737d1badad0b8df88a2aceb42e7b01a316`,
tested commit unchanged, and reported the existing 122-test contract passing.
That run did not include B09. Dell reported about 96 GiB free on the workspace
filesystem and 18.5 GiB available memory at inspection time; the runner's
configured container cap is 2 CPUs and 4 GiB. These capacity readings do not
grant access to the runner's nested daemon or qualify B09.

## Repository-side mocked qualification

Run `scripts/test-docker-safety.sh` for the B09 ownership and teardown
and full-guest regressions. It uses stdlib `unittest` with mocked
subprocess/runner inputs and does not execute the Docker CLI. The new
`scripts/local-ci/b09-full-guest.sh` entrypoint checks the exact clean checkout
against runner attestation, verifies the private per-run socket and actual
nested daemon engine ID through `test_support.docker_test_safety`, creates the
B09 owner manifest from that live probe, runs `scripts/preflight.sh` and the
declared `scripts/test.sh`, then records actual exits, JUnit counts/hash,
source identity and run/engine identity under a private evidence directory.
It refuses PASS for test failures, skips, missing JUnit, timeout, or any
attestation/ownership mismatch. The full-test bound is 50 minutes, below the
installed controller's 60-minute guest timeout. Unit coverage exercises
missing/mismatched attestation, engine mismatch, unavailable daemon, wrong
source, exit preservation, skip rejection, and the exact-source receipt path.
These mocked tests and the missing-attestation CLI probe do not qualify real
Docker integration.

Current B09 guest-code regression receipt: `scripts/test-docker-safety.sh`
ran 19 teardown ownership cases plus 8 full-guest contract cases (27 passed,
exit 0) with `PATH=/nonexistent`; output SHA-256
`d85f29cf6b0048c7fc46b0491943c03cf1da56cd8f34a946f289b8ae188dfb82`.
Python compilation and `git diff --check` passed. A bounded direct invocation
of `scripts/local-ci/b09-full-guest.sh` with no runner attestation failed
closed at exit 2 and wrote a private preflight-failure receipt
`/home/dell/.local/state/projectflow/b09-full-guest-negative-20261129-fresh/evidence/unqualified/full-test-result.json`
(SHA-256 `63823247a923056ed9c5cf6da8b9a82db8e99f4b68789a0c5ebb4629e1ae21cf`).
That negative invocation did not probe Docker or run repository tests. No real
per-job daemon was available through the current runner interface, so no
Docker-backed pass is claimed.

## Administrator prerequisite for real qualification

The authorized runner owner must publish a reviewed controller/guest contract
that invokes `scripts/local-ci/b09-full-guest.sh` from the exact checkout and
injects a controller-generated private `runner-attestation.json`. The
attestation schema is version 1 and binds `runner=projectflow-local-ci`, the
exact `pf-ci-<16 hex>` container/run ID, its `projectflow.local-ci=owned`
label, PR number, PR head/base, tested merge commit/tree, and dedicated Unix
socket endpoint. The controller must generate it only after inspecting the
actual running per-job container and confirming its ownership label and lack
of a host Docker socket mount. The guest then probes that daemon itself and
creates `docker-owner.json` with the observed engine ID; it does not invent a
run ID, endpoint, engine ID, or owner manifest.

The existing controller hard-codes its nested daemon at
`unix:///var/run/docker.sock`; that socket is outside the private owner
directory required by B09. The reviewed runner update must create a 0700
per-job directory, start the nested daemon on a 0600 socket inside that
directory, copy/mount the 0400 controller attestation there, and pass the run
ID, attestation path, endpoint, and absolute Docker CLI path to the guest. Keep
the host Docker socket unmounted and preserve the existing approved runner
isolation. The service also needs an eligible exact-source PR under its
current open, non-draft, `main`-target selector. No runner config, privilege,
daemon, or publisher change was made as part of this candidate.
