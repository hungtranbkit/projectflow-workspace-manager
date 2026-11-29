#!/usr/bin/env bash
set -euo pipefail

script_dir="${BASH_SOURCE[0]%/*}"
cd "$script_dir/../.."
python_bin="${PYTHON:-python3}"
exec "$python_bin" -m test_support.local_ci_full_guest
