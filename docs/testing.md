# Test lanes

`./scripts/test.sh` runs the deterministic suite used by local verification and public GitHub Actions. Tests which need Claude's genuine CLI are marked `native_acceptance`; the script reports their collected nodeids after the deterministic run so they remain visible as a separate acceptance lane.

`tests/conftest.py` enforces the native boundary for every pytest entry point. When selected tests include `native_acceptance`, collection aborts with `BLOCKED native acceptance` unless `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1` and the genuine `claude` executable is found on `PATH`; this happens before test fixtures run. Direct `pytest` commands and manual node selection use the same gate. `--collect-only` is allowed without opt-in so the inventory remains visible and does not execute tests.

To execute that lane, an operator must explicitly authorize provider use by setting `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1`, install and authenticate the genuine `claude` CLI in the environment, then run `./scripts/test-native-acceptance.sh`. The script retains its own authorization and CLI checks, and pytest repeats them at collection. Both checks return a clear blocked status when authorization or the real CLI is absent. They never install a provider, read or print credentials, replace the provider with a fake, or change test validation.

The guard's deterministic regressions use a synthetic pytest file whose fixture only writes a temporary sentinel; they prove the unauthorised and missing-CLI paths stop before fixture setup, and that explicit opt-in permits this safe synthetic fixture when executable discovery succeeds. For the positive boundary test, a temporary discovery shim exits with an error and records any invocation; the assertion proves pytest never invokes it. This tests the authorization boundary only, never provider success or native acceptance.

Test teardown signals only PTYs still present in that test client's session manager and active in its isolated DB. The SIGKILL fallback rechecks that the same session remains open and manager-owned, and verifies its process group still has the PTY child PID as leader before signaling. A reader-thread race regression proves a closed, de-registered session is never escalated.

Deterministic tests that inject a fake provider runner must also inject an explicit fake executable-discovery result through `tests.pfs_test_helpers.install_fake_invoker_runner`. This keeps them independent of host PATH while separate fail-closed tests verify that a missing real CLI prevents a genuine invocation.
