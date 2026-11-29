#!/usr/bin/env bash
set -euo pipefail

script_dir="${BASH_SOURCE[0]%/*}"
cd "$script_dir/.."
repo_root="$(pwd -P)"
cd "$repo_root"
python_bin="${PYTHON:-python3}"
"$python_bin" -m unittest discover -s tests -p 'test_docker_cleanup_safety.py' -v
exec "$python_bin" -m unittest discover -s tests -p 'test_local_ci_full_guest.py' -v
