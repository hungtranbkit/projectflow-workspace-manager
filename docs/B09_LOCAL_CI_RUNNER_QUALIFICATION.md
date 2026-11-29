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
suite. The service does not pass a B09 run ID, owner manifest, or dedicated
endpoint into pytest. Therefore its current normal interface cannot qualify
B09: ordinary pytest invocation correctly fails closed when the B09 fixture
reaches real Compose provisioning without verified ownership. PR #107 is also
a draft targeting the #102 branch, so the controller will not select it.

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
regressions. It uses stdlib `unittest` with mocked subprocess/runner inputs and
does not execute the Docker CLI. This verifies fail-closed behavior but is not
real Docker integration acceptance.

## Administrator prerequisite for real qualification

The authorized runner owner must publish a reviewed runner contract that
invokes the B09 suite and supplies its ownership proof from the actual
per-run nested daemon. The proof must include a fresh run ID, the dedicated
Unix socket endpoint, the endpoint's observed `docker info` engine ID, and a
0600 manifest inside a 0700 private run directory; `DOCKER_HOST` and the
explicit endpoint must match. Since the B09 helper requires the socket to be
inside that private run directory, the runner must create the nested daemon's
socket there or provide a reviewed compatible ownership contract. Keep the
host Docker socket unmounted and do not weaken existing isolation. The service
also needs an eligible exact-source PR under its current open, non-draft,
`main`-target selector. No runner config, privilege, daemon, or publisher
change was made as part of this candidate.
