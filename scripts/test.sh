#!/usr/bin/env bash
set -euo pipefail
PYTHON="${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/python}"
if [[ -z "$PYTHON" || ! -x "$PYTHON" ]]; then PYTHON="$(pwd)/.venv/bin/python"; fi
if [[ ! -x "$PYTHON" ]]; then PYTHON=python3; fi
echo "Deterministic CI suite (native_acceptance tests are reported separately below)"
"$PYTHON" -m pytest -p tests.pfs_resource_diagnostics -m 'not native_acceptance'
echo
echo "Native provider acceptance inventory (collected, not executed by this script):"
"$PYTHON" -m pytest --collect-only -q -m native_acceptance
