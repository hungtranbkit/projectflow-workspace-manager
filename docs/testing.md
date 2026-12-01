# Test lanes

`./scripts/test.sh` runs the deterministic suite used by local verification and public GitHub Actions. Tests which need Claude's genuine CLI are marked `native_acceptance`; the script reports their collected nodeids after the deterministic run so they remain visible as a separate acceptance lane.

To execute that lane, an operator must explicitly authorize provider use by setting `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1`, install and authenticate the genuine `claude` CLI in the environment, then run `./scripts/test-native-acceptance.sh`. The command exits with a clear blocked status when authorization or the real CLI is absent. It never installs a provider, reads or prints credentials, replaces the provider with a fake, or changes test validation.

Deterministic tests that inject a fake provider runner must also inject an explicit fake executable-discovery result through `tests.pfs_test_helpers.install_fake_invoker_runner`. This keeps them independent of host PATH while separate fail-closed tests verify that a missing real CLI prevents a genuine invocation.
