# Local CI pilot (MESFlow ESP + ProjectFlow)

Status: **pilot**, MacBook lane, 2026-12-02. Scope is narrow on purpose. It
runs the gates a repository *already* has, at an exact SHA, in a clean clone,
and leaves evidence another reviewer can check. It does **not** replace hosted
CI or the Dell `local-ci/verify` service, and it never posts a GitHub status.

## Run it

```bash
# ESP firmware PR, tested as the merge into main (GitHub pull_request semantics)
scripts/local-ci.sh --manifest config/local_ci/mesflow-esp32-kiosk.yaml \
  --repo ~/workspace/mesflow-esp32-kiosk --pr 49 --fetch --label pr49

# Integrated main, as is
scripts/local-ci.sh --manifest config/local_ci/mesflow-esp32-kiosk.yaml \
  --repo ~/workspace/mesflow-esp32-kiosk --head origin/main --subject head

# ProjectFlow itself
scripts/local-ci.sh --manifest config/local_ci/projectflow-workspace-manager.yaml \
  --repo . --head HEAD --subject head
```

Exit codes:

| code | meaning |
|---|---|
| 0 | PASS: every required gate passed |
| 1 | FAIL: a required gate failed or timed out, the merge conflicts, or setup failed |
| 2 | usage error |
| 3 | INCOMPLETE: nothing failed, but a required gate was NOT_RUN. **This is not PASS.** |

## What a run records

Each run writes `~/.local/state/local-ci/runs/<project>/<UTC>-<head12>[-label]/`:

- `summary.json` / `summary.md`:
  - head, base, merge-base, `git merge-tree --write-tree` tree and conflicts;
  - the tested commit (a local merge commit, never pushed) and its tree;
  - whether the checkout was clean, before and after the gates;
  - the runner commit and runner sha256;
  - toolchain versions, isolation mode and resource limits;
  - per gate: status, exit code, duration, test counts, log sha256 and artifact sha256s;
  - per step: command, status and exit code.
- `logs/<gate>.log` is the full, redacted log of each command; `logs/_setup.log` covers the checkout and venv steps.
- `artifacts/<gate>/…` holds the files the manifest asks to keep (e.g. JUnit).

## Gate kinds (reuse, not duplication)

| kind | source of truth |
|---|---|
| `github_job` | `run:` steps of a job **read from the tested tree's own** `.github/workflows/*.yml`. `actions/checkout` is satisfied by the verified clean clone. `actions/setup-python` uses the local Python and records the pinned version. Any other `uses:` action makes the gate NOT_RUN; nothing is emulated. |
| `project_contract` | `PROJECT.yaml` `ci.required` stages via `app.services.project_contract.load_contract`: the same contract `TestRunner` dispatches. |
| `command` | an explicit command, e.g. the `scripts/ci-test.sh fast/remaining` tiers that define `local-ci/verify`. |
| `evidence` | a sha256-pinned external harness. It is informational, and the manifest loader refuses to make it required. |

`requires:` names executables, `env:VAR` or `path:...`. If any is missing, the gate is
NOT_RUN with the reason. A required NOT_RUN gate makes the run INCOMPLETE.

## Safety and resource controls

- **Environment:** rebuilt from an allowlist (`PATH`, `HOME` and `TMPDIR` in the run dir, `CI=true`, …). Parent tokens are never inherited.
- **Redaction:** logs mask the values of sensitive-looking parent variables (`*TOKEN*`, `*SECRET*`, …) and well-known token shapes (`ghp_`, `github_pat_`, `sk-ant-`, AKIA, Bearer, private keys).
- **Limits:**
  - each step runs in its own process group under `timeout`, with SIGTERM then SIGKILL of the whole group;
  - RLIMIT_AS per process (`limits.memory_mb`), nice 10 and `ionice -c3`;
  - optional RLIMIT_NPROC / CPU seconds;
  - one run at a time (`flock`).
- **Isolation:** with working unprivileged bubblewrap, each gate gets a private `/tmp` and no network. Otherwise (`tmp-remap`, the case on this MacBook) `/tmp/` path tokens in commands are rewritten into a per-gate directory, and the summary says **network: NOT isolated**.
- **Never:** posting statuses or checks, push, merge, deploy, flash, or a firmware build unless the toolchain is present *and* `LOCAL_CI_ALLOW_FIRMWARE_BUILD` is set.

## Required GitHub checks still apply

- **ProjectFlow `main`** is protected with required status `local-ci/verify` (strict, enforce admins). That context comes from the existing Dell service. This runner cannot and must not satisfy it; a local PASS here is advisory.
- **mesflow-esp32-kiosk `main`** has no branch protection or ruleset (checked 2026-12-02). Hosted `ESP OTA firmware CI` and `Operation cache compatibility` still run on every push/PR, and they remain the only evidence for the firmware image jobs.

## Not covered (NOT_RUN, not "equivalent")

- **ESP `build-release`, `jc4827-display-proof`, `jc4827-full-app-compile`:** they need arduino-cli with the esp32 core 3.3.11 and GB-scale RAM/disk. Without them, an ESP run is at best INCOMPLETE.
- **ProjectFlow `project-contract` (full `pytest`)** needs a `docker` binary on the host. `tests/test_repository_runtime_sandbox.py:243` calls `docker info` inside a `skipif` at import time, which raises `FileNotFoundError` when docker is absent, so collection fails. Observed on 2026-12-02 at `99806e0`.
- **ProjectFlow hosted `verify` job:** an editable pip install, not replayed into the shared venv.
- **PostgreSQL:** neither repository's workflows contain a PostgreSQL job today. A future one must be declared with `requires:` so that it reports NOT_RUN where no database exists.
- **Python version:** this host has 3.14.4; ProjectFlow CI pins 3.11, and the summary records both.

## Evidence from the pilot runs

See the PR description and the coordination comments on mesflow-esp32-kiosk
PR #49, which carry the exact SHAs, exit codes and log digests.
