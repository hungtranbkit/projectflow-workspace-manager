# Test lanes

`./scripts/test.sh` runs the deterministic suite and then prints the collected
`native_acceptance` node IDs without executing them. These tests invoke a real
external Claude CLI and need separately authorized provider access.

To request that lane deliberately, set `PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1`
and select `pytest -m native_acceptance` in an environment where the genuine
`claude` executable is available. The pytest collection hook fails closed
before fixtures run when either condition is missing. No fake provider is
substituted for native acceptance.

Tests with deterministic fake runners install both the fake runner and a
synthetic executable-discovery result through
`tests.pfs_test_helpers.install_fake_invoker_runner`; the sentinel executable
is never run. Keep that helper scoped to tests that provide a fake runner.
