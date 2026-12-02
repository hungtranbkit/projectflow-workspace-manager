#!/usr/bin/env bash
set -euo pipefail
PYTHON="${VIRTUAL_ENV:+$VIRTUAL_ENV/bin/python}"
if [[ -z "$PYTHON" || ! -x "$PYTHON" ]]; then PYTHON="$(pwd)/.venv/bin/python"; fi
if [[ ! -x "$PYTHON" ]]; then PYTHON=python3; fi

if [[ "${PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE:-}" != "1" ]]; then
  echo "BLOCKED: set PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1 after authorizing native provider use." >&2
  exit 2
fi
if ! command -v claude >/dev/null 2>&1; then
  echo "BLOCKED: native acceptance requires the genuine claude CLI on PATH; no provider was substituted." >&2
  exit 2
fi

echo "Running genuine native provider acceptance tests. Provider authentication/cost is controlled outside this script."
"$PYTHON" -m pytest -m native_acceptance
