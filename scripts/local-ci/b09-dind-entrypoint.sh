#!/bin/sh
set -eu

case "${PROJECTFLOW_LOCAL_CI_RUN_ID:-}" in
    pf-ci-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
    *) echo 'invalid projectflow local CI run identity' >&2; exit 64 ;;
esac

run_dir="/run/projectflow-local-ci/${PROJECTFLOW_LOCAL_CI_RUN_ID}"
expected_endpoint="unix://${run_dir}/docker.sock"
if [ "${DOCKER_HOST:-}" != "$expected_endpoint" ]; then
    echo 'invalid projectflow local CI Docker endpoint' >&2
    exit 64
fi
install -d -o 0 -g 0 -m 0700 /run/projectflow-local-ci "$run_dir"
umask 0177
exec dockerd --host="unix://${run_dir}/docker.sock"
