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

# ProjectFlow itself: an unmerged head runs only when you attest its exact SHA
scripts/local-ci.sh --manifest config/local_ci/projectflow-workspace-manager.yaml \
  --repo . --head HEAD --attest-head "$(git rev-parse HEAD)"
```

Before the first run, create the host-only trust config. It is read from the
host and never from the repository under test:

```yaml
# ~/.config/local-ci/config.yaml
workspace_roots: [~/workspace]          # --repo must be a git root below one of these
```

Exit codes:

| code | meaning |
|---|---|
| 0 | PASS: every required gate passed |
| 1 | FAIL: a required gate failed or timed out, the merge conflicts, or setup failed |
| 2 | usage error |
| 3 | INCOMPLETE: nothing failed, but a required gate was NOT_RUN. **This is not PASS.** |
| 4 | REFUSED: untrusted (unmerged, unattested) code, or a repository outside the allowlisted roots. Nothing was cloned, installed or executed. |

## Trust boundary (fail closed)

Before cloning or executing anything, each run classifies the code it would run:

| level | rule |
|---|---|
| `merged` | head **and** base are reachable from a trusted ref (default `refs/remotes/<remote>/<default_branch>`; `trust.trusted_refs` may only name other `refs/remotes/<remote>/…` refs, never `…/pr/*`). **The remote must be the manifest's `repository.url`**: before anything else, `git ls-remote --get-url <remote>` (with your `insteadOf` rewrites applied) is compared with it. A clone whose `origin` is a fork is REFUSED, because the fork's `main` would otherwise become the trust anchor. |
| `attested` | `--attest-head <40-hex sha>` equals the exact head: the operator reviewed that diff. This mirrors GitHub's "approve and run" for outside contributors. |
| `untrusted` | anything else, e.g. `--pr N` for an unmerged PR, an arbitrary SHA, or an untrusted `--base` |

**This pilot has no sandbox.** Trusted code runs as your user on the host. Only `/tmp/` path tokens are remapped into a per-gate directory, which is **not isolation**: the gates can read your files and use the network. Untrusted code is therefore **REFUSED (exit 4)** before anything is cloned or executed. No flag runs it other than `--attest-head <exact sha>`, which records that you reviewed that diff.

Why there is no bubblewrap backend: a draft profile was reviewed adversarially before merge and rejected. It had a writable run dir that held `.git/config`, which the host later read through `git status` (`core.fsmonitor` gives host code execution), and run-dir symlinks that would let host-side log, summary and artifact writes land anywhere. Unprivileged user namespaces are also blocked on this MacBook (`bwrap` exits 159), so a sandbox could not even be exercised here. A future backend must:
- keep `.git` and every runner-written file outside the writable bind;
- create files with `O_NOFOLLOW`;
- be probed with the exact gate profile;

and it must ship with a real escape test, not a mocked probe.

Other boundaries:
- **Git:** all git execution goes through `GitWorkspaceService` (argv, `shell=False`). Every call adds `-c core.hooksPath=/dev/null -c core.fsmonitor=false`, plus `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1` and `GIT_LFS_SKIP_SMUDGE=1`, so your global filters, merge drivers and aliases never apply to a tree under test. The only exception is `--fetch`, which needs your credential helper and transfers objects only.
- **Clones** are self-contained (`--no-hardlinks`, no alternates).
- **Credentials:** gates get an allowlisted environment with `HOME` set to the run dir. `GH_TOKEN`, `SSH_AUTH_SOCK`, `*_API_KEY`, `*_KEY`, DSNs and similar are dropped, and their values are redacted from logs. So are token shapes (`ghp_`, `github_pat_`, `sk-…`, `AIza…`, `npm_…`, JWTs, `user:pass@` in URLs) and whole PEM private-key blocks, even when they span log lines. Because this is host mode, **a gate could still read credential files in your real home**; that is exactly why only merged or attested code runs.
- **Real-provider tests are not reachable:** gate `PATH` is `venv:/usr/local/bin:/usr/bin:/bin`, so `~/.local/bin/claude` is not found and the repository's real-provider tests skip.
- **Toolchain probes** are argv lists run from an empty temp dir with an empty `HOME`.
- **Dependencies (trusted code only):**
  - Requirements must be plain PEP 508 names, extras, versions and markers; URL, path and option forms are refused.
  - `pip` runs with a minimal environment (no parent tokens, separate `HOME`), `--only-binary=:all:` (no sdist build code) and a 30-minute timeout.
  - A cached venv is content-hashed, bytecode included, when built and re-verified before every reuse; gates run with `PYTHONDONTWRITEBYTECODE=1`. If the venv changed, it is rebuilt. This catches **accidental** drift only: gates run as you, and a deliberately malicious gate could rewrite the venv and its stored digest together. Attesting code means vouching for it.
- **The post-gate "checkout modified" check runs no git at all.** The tested tree's `(mode, blob, path)` list is read before any gate runs. Afterwards, each tracked file's git blob hash is recomputed in Python, so a gate-written `.git` (filters, submodule config, hooks) can never execute anything on the host through the runner. Only tracked files count; ignored or untracked build output does not.
- **Symlinks:** a workflow file or `PROJECT.yaml` must resolve inside the tested tree; symlinked parent directories are refused too.
- **What host mode cannot prevent:** merged or attested code runs **as you**. It can read anything you can, including your files and `/proc/<pid>/environ` of your processes. The measures above remove accidental exposure and runner-side escalation; they do not contain deliberately malicious trusted code. That is why trust is limited to merged or reviewed-and-attested SHAs.
- **Robustness:**
  - artifacts never follow symlinks out of the tree;
  - workflow features that are not emulated (`if:`, `shell:`, `continue-on-error`, `${{ }}`, job `strategy/services/container/defaults`, workflow-level `env`) make the gate NOT_RUN instead of a misleading PASS;
  - a runner error in one gate becomes FAIL with a reason, and the summary is always written;
  - background processes are killed when a step's shell exits, so they cannot hang the run past its timeout;
  - `--label` and `project` must be slugs.
- **Residual (trusted code only):** a gate process that calls `setsid` escapes the process-group kill, and there are no disk or cgroup quotas.

## Relationship to the existing Dell `local-ci/verify` service

- **Dell service:** owns the **required** `local-ci/verify` status for ProjectFlow, running the `scripts/ci-test.sh` tiers (122 tests).
- **This runner:** never posts a status and does not replace that service. It adds what that service does not cover:
  - on-demand, exact-SHA evidence for repositories with no local CI service (MESFlow ESP);
  - replay of hosted workflow jobs;
  - explicit NOT_RUN accounting.

  For ProjectFlow it re-runs the same tiers only as an independent cross-check. Both reported 122 at `abe0d17`.
- **Heavy firmware jobs** (ESP `build-release`, `jc4827-*`) stay NOT_RUN here. Route them to an existing, authorized Dell/HP runner, by arrangement with its owner, or rely on hosted CI. This pilot installs no system-wide toolchain.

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
- **Isolation:** none (see "Trust boundary"). Every summary records the trust level and states the network/filesystem exposure.
- **Never:** running unmerged code that you have not attested, posting statuses or checks, push, merge, deploy, flash, or a firmware build unless the toolchain is present *and* `LOCAL_CI_ALLOW_FIRMWARE_BUILD` is set.
- **ESP virtual QA (Wokwi):** the `mesflow-esp32-kiosk` gate `wokwi-virtual-qa-offline` is opt-in (`LOCAL_CI_ALLOW_WOKWI_QA=1`), informational (`required: false`) and offline only: it runs the rig's STATIC/HOST/MOCK checks with `--no-sim` and writes `results.json`/`summary.md`. Gates get no secrets, so a real simulation (needs `WOKWI_CLI_TOKEN`) never runs here; use QA Center `python3 -m qualification.cli esp-virtual` or the repo's manual `wokwi-virtual-qa.yml` workflow. A simulator PASS is never hardware evidence.

## Required GitHub checks still apply

- **ProjectFlow `main`** is protected with required status `local-ci/verify` (strict, enforce admins). That context comes from the existing Dell service. This runner cannot and must not satisfy it; a local PASS here is advisory.
- **mesflow-esp32-kiosk `main`** has no branch protection or ruleset (checked 2026-12-02). Hosted `ESP OTA firmware CI` and `Operation cache compatibility` still run on every push/PR, and they remain the only evidence for the firmware image jobs.

## Not covered (NOT_RUN, not "equivalent")

- **ESP `build-release`, `jc4827-display-proof`, `jc4827-full-app-compile`:** they need arduino-cli with the esp32 core 3.3.11 and GB-scale RAM/disk. Without them, an ESP run is at best INCOMPLETE.
- **ProjectFlow `project-contract` (full `pytest`)** needs a `docker` binary on this host. `tests/test_repository_runtime_sandbox.py:243` aborts collection without one. The fix is in PR #126; until it merges, the gate is NOT_RUN here.
- **ProjectFlow hosted `verify` job:** an editable pip install, not replayed into the shared venv.
- **PostgreSQL:** neither repository's workflows contain a PostgreSQL job today. A future one must be declared with `requires:` so that it reports NOT_RUN where no database exists.
- **Python version:** this host has 3.14.4; ProjectFlow CI pins 3.11, and the summary records both.

## Evidence from the pilot runs

See the PR description and the coordination comments on mesflow-esp32-kiosk
PR #49, which carry the exact SHAs, exit codes and log digests.
