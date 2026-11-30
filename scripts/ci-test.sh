#!/usr/bin/env bash
set -euo pipefail
# Required local-ci/verify contract. fast/remaining keep the current main
# publisher's scoped test inventory. The runner controller regression is
# included in fast so this PR's publisher checks its own orchestration code.
if [[ $# -lt 1 ]]; then
  echo "usage: scripts/ci-test.sh fast|remaining|full|live [pytest args...]" >&2
  exit 2
fi
tier="$1"; shift
case "$tier" in
  fast)
    set -- tests/test_fleet_steward.py \
      tests/test_sidebar_nav.py \
      tests/test_harness_progress.py \
      tests/test_harness_monitor_report.py \
      tests/test_harness_trajectory.py \
      tests/test_harness_monitor_service.py \
      tests/test_local_ci_controller.py \
      "$@"
    exec "${PYTHON:-python3}" -m pytest -q --disable-warnings "$@"
    ;;
  remaining)
    set -- tests/test_harness_zgh_node_java_qa.py \
      tests/test_harness_monitor_bridge.py \
      tests/test_harness_monitor_canary.py \
      tests/test_agent_harness_mvp.py \
      tests/test_agent_harness_terminal.py \
      tests/test_agent_harness_reconcile_cli.py \
      tests/test_agent_harness_managed.py \
      tests/test_agent_harness_parent.py \
      "$@"
    exec "${PYTHON:-python3}" -m pytest -q --disable-warnings "$@"
    ;;
  full)
    # Opt-in local use only; the protected local-ci publisher does not call
    # this broad profile. It remains available for deterministic full-suite QA.
    cd "$(dirname "$0")/.."
    exec ./scripts/test.sh tests -m 'not live_provider' --strict-markers --timeout=60 --durations=30 "$@"
    ;;
  live)
    # Run only on a disposable, trusted host with a test account, never a
    # shared production node or an untrusted pull-request runner.
    [[ "${PROJECTFLOW_LIVE_TESTS:-}" == 1 ]] || { echo 'Set PROJECTFLOW_LIVE_TESTS=1 for external-provider qualification' >&2; exit 2; }
    command -v claude >/dev/null || { echo 'Missing Claude CLI: live qualification NOT RUN' >&2; exit 2; }
    cd "$(dirname "$0")/.."
    exec ./scripts/test.sh tests -m live_provider --strict-markers --timeout=600 --durations=30 "$@"
    ;;
  *)
    echo "refusing unknown local-ci test tier: $tier" >&2
    exit 2
    ;;
esac
