#!/usr/bin/env bash
# Local CI pilot entry point. Example:
#   scripts/local-ci.sh --manifest config/local_ci/mesflow-esp32-kiosk.yaml \
#     --repo ~/workspace/mesflow-esp32-kiosk --pr 49 --fetch
# Exit: 0 PASS, 1 FAIL, 2 usage/setup error, 3 INCOMPLETE (a required gate NOT_RUN).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/python}"
if [[ -z "$PYTHON" || ! -x "$PYTHON" ]]; then PYTHON="$ROOT/.venv/bin/python"; fi
if [[ ! -x "$PYTHON" ]]; then PYTHON=python3; fi
PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" exec "$PYTHON" -m app.services.local_ci "$@"
