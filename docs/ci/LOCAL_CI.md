# ProjectFlow local CI

GitHub Actions is retired for this repository. GitHub stores source, PRs and
commit statuses; Dell executes tests without an Actions runner/registration.
This is CI infrastructure only (NO_BEHAVIOR_CHANGE to application gates).

## Execution and merge gate

`projectflow-local-ci.timer` checks open PRs every two minutes after the previous
worker exits. Only non-draft PRs authored by `hungtranbkit`, from this exact repo,
targeting main are eligible. Forks/other authors require explicit review and an
operator-controlled change to the allowlist; they never receive a guessed PASS.

One flock-protected worker runs at a time. Each job records head + base SHA,
merges that exact base into an ephemeral checkout, and tests the resulting tree.
A change to either SHA cancels the running job. Result context: `local-ci/verify`.
Require this context on main, strict/up-to-date, enforce admins, and PRs. Do not
merge using admin bypass. The workflow file is removed from .github/workflows;
`retired-github-actions.yml` is documentation, not an executable workflow.

The host creates a dedicated privileged Docker-in-Docker container for each
TRUSTED first-party PR. No host Docker socket, home, gh configuration or API token
is mounted into it. It has 2 CPUs, 4 GiB and a 2048 PID limit; no published ports.
All test `wm-*` containers belong to its inner daemon; host cleanup removes only
the unique `pf-ci-*` container after checking its ownership label. This is NOT a
sandbox for hostile PRs: privileged DinD requires the stated trust boundary.

The outer image installs Python in its own venv. The guest preloads nginx and
python sandbox images, installs the test dependencies, runs preflight, then the
fast and remaining deterministic tiers. Real security/Docker tests are retained.
Per-test timeout: 60s; overall active job: 60 minutes. Failed exit, missing/empty
JUnit, failure/error in JUnit, skipped security/isolation cases, stale SHA or
cleanup failure prevents SUCCESS. Nine real Claude-provider tests remain separate
qualification on an isolated trusted machine/account; do not call deterministic
CI evidence a live-provider PASS. No credentials for live providers enter CI.

Failed revisions are recorded once, not retried forever. A new commit/base triggers
a new run. Transient failure retry: inspect result/log, stop the service, remove
only that exact run's result.json, restart the service. Do not erase evidence logs.
Completed status is published once; publication failure retries next tick.
Crash recovery cleans the exact recorded owned container before retrying.

## B09 full-suite qualification (opt-in)

The optional `~/.config/projectflow-local-ci/b09-full-suite.json` is a private,
runner-owned mode-0600 allowlist under a mode-0700 directory. Each entry pins an
open same-repository owner PR number, exact head SHA, exact base branch and base
SHA. This narrow lane may include a draft or stacked PR only when all pinned
identity fields still match. It does not publish or overwrite `local-ci/verify`;
the standard main-target fast/remaining job and publisher keep their current
contract. B09 evidence stays in the private per-run state folder.

For an enabled B09 entry, the controller creates the ordinary `pf-ci-*` owned
container with the existing 2 CPU / 4 GiB / 2048 PID limits and privileged
nested-Docker trust boundary unchanged. The B09-only container gets a private
tmpfs at `/run/projectflow-local-ci`; its entrypoint binds nested `dockerd` to
`/run/projectflow-local-ci/<run-id>/docker.sock` with a 0600 socket. The runner
inspects its exact container label and mounts, queries the live nested engine
ID, and only then copies a private runner attestation to that per-run directory.
No host Docker socket or host bind mount is passed to the guest. The fixed
installed `guest.sh` installs the repository's test dependencies, then calls
the exact checked-out `scripts/local-ci/b09-full-guest.sh` only for this
opt-in; that helper runs preflight and `scripts/test.sh`. The controller records
the guest exit, exact source identities, engine/run identity, JUnit/log hashes,
and private receipt. Missing or mismatched source/ownership/evidence fails the
B09 run closed. Existing ordinary jobs do not use this path.

Before launching the full guest, the controller pulls the canary image through
the private per-run daemon, resolves it to an immutable image ID, and runs one
resource-limited probe in a `network=none` container. The probe records cgroup
v2 CPU/memory/PID controller values, effective capabilities, `NoNewPrivs`, and
network interfaces. It has a 0.5 CPU, 128 MiB, and 32 PID limit, drops all
capabilities, runs read-only as an unprivileged UID, and uses a private tmpfs.
The controller writes separate canary JSON, log, and JUnit evidence, preserving
the Docker exit (including 125), classifying timeout as 124, and recording pull,
image-ID, or launch errors as failed receipts. It inspects only the exact canary name and
removes an exact container ID only after validating both canary and parent-run
labels; unknown ownership or cleanup state fails the B09 run closed. On exit
125, a bounded, read-only `docker exec` of the exact attested outer run records
its `/proc/self/cgroup`, cgroup2 mount metadata, available controllers,
`cgroup.subtree_control`, and `cgroup.type` in the private canary receipt. This
helps distinguish the guest's delegated cgroup view from an inner-daemon
failure; unavailable or malformed diagnostics do not turn the canary into a
pass. The full
suite does not start if this qualification fails. This preflight does not
change the installed runner or the ordinary CI publisher.

The checked-in B09 allowlist pins PR #107 head
`534ad5d0051bfa32a101997a78a35519379db576` and base
`00d4b812a0da3ffc9a0ae0b89977cc54490fee6a`. If either source moves, the runner
does not execute the old pin; the owner must review and update that entry.
Installation copies this config only if no operator config already exists.
The source/controller delta is staged for normal independent review and is not
active on Dell until an owner-controlled release.

### Isolated one-shot B09 qualification (owner-invoked)

After independent review of the exact controller source and approval for the
test-only run, an owner may invoke the source checkout directly without
installing it or changing the active publisher:

```sh
python3 scripts/local-ci/controller.py \
  --b09-once \
  --runner-source-sha <reviewed-clean-controller-commit> \
  --b09-config "$HOME/.config/projectflow-local-ci/b09-full-suite.json" \
  --b09-once-state-root "$HOME/.local/share/projectflow-local-ci/b09-one-shot"
```

The private config must already exist as an owner-owned mode-0600 file inside
an owner-owned mode-0700 directory. The command refuses a dirty or mismatched
controller checkout, any config other than the checked-in exact PR107 pin, a
changed PR107 head/base, an active worker lock, a shared state directory, or a
pre-existing source-specific image tag. It builds a distinct image tagged with
the controller commit, uses a separate private state tree, and runs the
existing per-run container contract with its 2 CPU / 4 GiB / 2048 PID outer
limits, private nested daemon socket, no host bind mounts and no host network.
It does not write GitHub statuses or stop/replace the systemd timer/service.
The shared worker lock prevents overlap with the ordinary publisher; the timer
may attempt and quickly skip a tick while the lock is held. Evidence is written
under the one-shot state tree and the command prints its exact `result.json`
path. After the guest run, it rechecks the one-shot image digest, source label,
and sole tag before removing only that exact tag. Cleanup mismatch or failure
keeps a failure disposition in `qualification.json`. The per-run controller
also writes a failure receipt for image build or identity-probe errors and
removes a partial image only after the source label and exact tag are verified.
The per-run controller receipt includes exact PR/base/tested-source identity,
source-specific image digest, cgroup-v2 canary JUnit, nested daemon
version/cgroup driver/version, and (for exit 125) outer cgroup and
`/sys/fs/cgroup/docker` type/controller/subtree-control fields.

The command still uses the existing host Docker API to build the unique outer
image and create the normal privileged trusted-runner container. It must only
be invoked by the Dell runner owner after review and authorization; this
repository change does not grant that authority. Do not invoke from an
unreviewed checkout or use it as the official status publisher.

After the reviewed owner release, inspect `systemctl --user status
projectflow-local-ci.timer projectflow-local-ci.service` and private evidence at
`state/runs/b09-pr-107-*/result.json`. The local-ci/verify publisher remains
limited to the original fast/remaining run.

## Install and operate

Run `scripts/local-ci/install.sh` on Dell as its normal user. It installs the
controller outside the checkout, builds `projectflow-local-ci:1`, and installs
user systemd service/timer. Ensure user lingering is enabled for startup without
interactive login. The timer is local, not a ChatGPT recurring automation.

- Status: `systemctl --user status projectflow-local-ci.timer projectflow-local-ci.service`
- Logs: `journalctl --user -u projectflow-local-ci.service`
- Evidence: `~/.local/share/projectflow-local-ci/state/runs/pr-<number>-<head>-<base>/`
- Each run: result.json, run.log, fast.xml, remaining.xml, environment.txt, packages.txt.
- Stop: `systemctl --user disable --now projectflow-local-ci.timer`; stop the service
  and inspect its recorded owned container if cancelling an active job.
- Rollback is explicit: restore a reviewed CI design and required checks before
  changing the merge gate. Do not enable Actions or paid usage automatically.

No public log endpoint is exposed. GitHub commit status shows the result; operators
can inspect local evidence through existing authenticated machine access.

## Validation

Controller contract tests cover first-party trust, base drift, missing/failing
JUnit, skipped security tests, ownership cleanup, no repeat execution/status spam,
nonzero process exit, and publication only for the exact tested revision.
The fixture repair carried with this migration changed a controlled 226-case
sample from 58 pass/148 fail/20 errors to 226 pass. Remaining full Docker-backed
qualification must complete on Dell before merging this PR. Do not substitute
those unit tests or a partial Docker-free local run for the full merge gate.

B09 runner tests additionally cover private exact-source config, mismatched PR
or owner identity, run/container labels, host mount and host-network rejection,
private socket args, exact-source/JUnit/log receipt verification and exact-run
cleanup, engine identity before mutation, bounded cleanup failures, and the
one-shot refusal/no-status contract. Run
`python3 -m pytest -q tests/test_local_ci_controller.py` plus
`python3 -m py_compile scripts/local-ci/controller.py tests/test_local_ci_controller.py`,
`bash -n scripts/local-ci/guest.sh scripts/local-ci/install.sh`, and
`sh -n scripts/local-ci/b09-dind-entrypoint.sh`. Live B09 acceptance still
requires the approved runner release and an actual nested-daemon full-suite run.
