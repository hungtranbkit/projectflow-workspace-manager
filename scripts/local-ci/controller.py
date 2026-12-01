#!/usr/bin/env python3
"""Trusted-repository CI, independent of GitHub Actions. One local worker."""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET

REPO = 'hungtranbkit/projectflow-workspace-manager'
OWNER = 'hungtranbkit'
CONTEXT = 'local-ci/verify'
IMAGE = 'projectflow-local-ci:1'
SHA = re.compile(r'^[0-9a-f]{40}$')
ROOT = Path(__file__).resolve().parent
B09_CONFIG = Path.home() / '.config/projectflow-local-ci/b09-full-suite.json'
B09_SOCKET_ROOT = '/run/projectflow-local-ci'
B09_RUN_RE = re.compile(r'^pf-ci-[0-9a-f]{16}$')
B09_REF_RE = re.compile(r'^[A-Za-z0-9._/-]{1,160}$')
B09_DAEMON_INFO_FORMAT = '{{.ID}}|{{.ServerVersion}}|{{.CgroupDriver}}|{{.CgroupVersion}}'
B09_TARGET_PR = 107
B09_PINNED_RUNNER_CONFIG = ROOT / 'b09-full-suite.json'
B09_OFFICIAL_STATE = Path.home() / '.local/share/projectflow-local-ci/state'
B09_ONCE_STATE_ROOT = Path.home() / '.local/share/projectflow-local-ci/b09-one-shot'


def command(args, *, cwd=None, timeout=60, check=True, data=None):
    return subprocess.run(args, cwd=cwd, input=data, text=True,
                          capture_output=True, timeout=timeout, check=check)


def api(path, payload=None):
    args = ['gh', 'api', path]
    if payload is not None:
        args += ['--method', 'POST', '--input', '-']
    out = command(args, data=json.dumps(payload) if payload is not None else None)
    return json.loads(out.stdout or '{}')


def trusted(pr):
    return (pr.get('state') == 'open' and not pr.get('draft')
            and pr.get('user', {}).get('login') == OWNER
            and (pr.get('head', {}).get('repo') or {}).get('full_name') == REPO
            and pr.get('base', {}).get('ref') == 'main'
            and bool(SHA.fullmatch(pr.get('head', {}).get('sha', '')))
            and bool(SHA.fullmatch(pr.get('base', {}).get('sha', ''))))


def identity(pr):
    return pr['head']['sha'], pr['base']['sha']


def current(pr):
    latest = api(f'repos/{REPO}/pulls/{pr["number"]}')
    return trusted(latest) and identity(latest) == identity(pr)


def load_b09_config(path=B09_CONFIG, *, uid=None):
    """Load the private, exact-source opt-in. Missing config disables B09."""
    path = Path(path)
    if not path.exists():
        return {}
    owner_uid = os.getuid() if uid is None else uid
    try:
        parent = path.parent.lstat()
        info = path.lstat()
        if (stat.S_ISLNK(parent.st_mode) or not stat.S_ISDIR(parent.st_mode)
                or parent.st_uid != owner_uid or stat.S_IMODE(parent.st_mode) != 0o700):
            raise ValueError('B09 config directory must be runner-owned mode 0700')
        if (stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode)
                or info.st_uid != owner_uid or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size > 16384):
            raise ValueError('B09 config must be runner-owned mode 0600 and bounded')
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError('B09 config could not be read safely') from exc
    if not isinstance(value, dict) or value.get('schema_version') != 1:
        raise ValueError('unsupported B09 config schema')
    runs = value.get('runs')
    if not isinstance(runs, list) or len(runs) > 10:
        raise ValueError('B09 config runs must be a bounded array')
    by_pr = {}
    for item in runs:
        if not isinstance(item, dict) or item.get('enabled') is not True:
            raise ValueError('each configured B09 run must be explicitly enabled')
        pr_number = item.get('pr')
        if not isinstance(pr_number, int) or isinstance(pr_number, bool) or pr_number <= 0:
            raise ValueError('B09 config PR number is invalid')
        if pr_number in by_pr:
            raise ValueError('duplicate B09 config PR number')
        if not SHA.fullmatch(str(item.get('head_sha', ''))) or not SHA.fullmatch(str(item.get('base_sha', ''))):
            raise ValueError('B09 config must pin exact head and base SHAs')
        if not B09_REF_RE.fullmatch(str(item.get('base_ref', ''))):
            raise ValueError('B09 config base ref is invalid')
        by_pr[pr_number] = dict(item)
    return by_pr


def b09_candidate_matches(pr, config):
    """Only a pinned same-repository owner PR can enter the full-suite lane."""
    return bool(
        pr.get('state') == 'open'
        and pr.get('number') == config.get('pr')
        and pr.get('user', {}).get('login') == OWNER
        and (pr.get('head', {}).get('repo') or {}).get('full_name') == REPO
        and pr.get('head', {}).get('sha') == config.get('head_sha')
        and pr.get('base', {}).get('ref') == config.get('base_ref')
        and pr.get('base', {}).get('sha') == config.get('base_sha')
    )


def current_b09(pr, config):
    latest = api(f'repos/{REPO}/pulls/{config["pr"]}')
    return b09_candidate_matches(latest, config) and identity(latest) == identity(pr)


def build_b09_attestation(pr, *, run_id, endpoint, tested_commit, tested_tree,
                          engine_id, inspection):
    """Build evidence only from an inspected owned container and live engine probe."""
    if not B09_RUN_RE.fullmatch(run_id):
        raise ValueError('invalid runner container identity')
    if endpoint != f'unix://{B09_SOCKET_ROOT}/{run_id}/docker.sock':
        raise ValueError('B09 daemon endpoint is not the dedicated per-run socket')
    if not SHA.fullmatch(tested_commit) or not SHA.fullmatch(tested_tree):
        raise ValueError('invalid exact tested source identity')
    if not isinstance(engine_id, str) or not engine_id or len(engine_id) > 256:
        raise ValueError('actual nested daemon engine ID is required')
    if not isinstance(inspection, dict):
        raise ValueError('owned runner container inspection is required')
    if inspection.get('Name', '').lstrip('/') != run_id or not re.fullmatch(r'[0-9a-f]{64}', inspection.get('Id', '')):
        raise ValueError('inspected container does not match this run')
    labels = inspection.get('Config', {}).get('Labels') or {}
    if labels.get('projectflow.local-ci') != 'owned' or labels.get('projectflow.local-ci.run') != run_id:
        raise ValueError('inspected container ownership labels do not match')
    host = inspection.get('HostConfig') or {}
    if host.get('Binds') or host.get('Mounts') or host.get('NetworkMode') == 'host':
        raise ValueError('host mounts or host networking are forbidden for B09')
    if any(mount.get('Type') == 'bind' for mount in inspection.get('Mounts') or []):
        raise ValueError('host bind mount is forbidden for B09')
    return {
        'schema_version': 1, 'runner': 'projectflow-local-ci',
        'run_id': run_id, 'container': run_id, 'container_id': inspection['Id'],
        'container_label': 'owned', 'pr': pr['number'],
        'head_sha': pr['head']['sha'], 'base_sha': pr['base']['sha'],
        'tested_commit': tested_commit, 'tested_tree': tested_tree,
        'docker_endpoint': endpoint, 'docker_engine_id': engine_id,
    }


def validate_b09_receipt(path, *, junit_path, test_log_path, preflight_log_path,
                         pr, head, base, tested_commit, tested_tree):
    receipt = json.loads(Path(path).read_text(encoding='utf-8'))
    if (receipt.get('status') != 'passed' or receipt.get('exit_code') != 0
            or receipt.get('test_exit_code') != 0 or receipt.get('preflight_exit_code') != 0):
        raise ValueError('B09 guest did not record successful actual exits')
    expected = {'pr': pr, 'pr_head_sha': head, 'base_sha': base,
                'tested_commit': tested_commit, 'tested_tree': tested_tree}
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError('B09 receipt source identity does not match controller checkout')
    counts = receipt.get('junit') or {}
    if (not Path(junit_path).is_file()
            or hashlib.sha256(Path(junit_path).read_bytes()).hexdigest() != receipt.get('junit_sha256')
            or counts.get('tests', 0) <= 0
            or any(counts.get(key, 0) for key in ('failures', 'errors', 'skipped'))):
        raise ValueError('B09 JUnit evidence is absent or not fully passing')
    for artifact_path, key in ((test_log_path, 'test_log_sha256'),
                               (preflight_log_path, 'preflight_log_sha256')):
        artifact = Path(artifact_path)
        if (not artifact.is_file()
                or hashlib.sha256(artifact.read_bytes()).hexdigest() != receipt.get(key)):
            raise ValueError(f'B09 {key} does not match the returned log artifact')
    return receipt


def _b09_engine_identity(name, endpoint):
    socket_path = endpoint[len('unix://'):]
    socket_info = command(['docker', 'exec', name, 'stat', '-c', '%F %a %u', socket_path]).stdout.strip()
    if socket_info != 'socket 600 0':
        raise RuntimeError('B09 private Docker socket must be a root-owned mode-0600 Unix socket')
    directory = str(Path(socket_path).parent)
    directory_info = command(['docker', 'exec', name, 'stat', '-c', '%F %a %u', directory]).stdout.strip()
    if directory_info != 'directory 700 0':
        raise RuntimeError('B09 per-run directory must be root-owned mode 0700')
    engine = command(['docker', 'exec', name, 'docker', '--host', endpoint,
                      'info', '--format', '{{.ID}}']).stdout.strip()
    if not engine or len(engine) > 256:
        raise RuntimeError('nested Docker daemon returned no engine identity')
    return engine


def _prepare_b09_attestation(pr, result, folder, endpoint):
    name = result['container']
    inspected = json.loads(command(['docker', 'inspect', name]).stdout)
    if not isinstance(inspected, list) or len(inspected) != 1:
        raise RuntimeError('could not inspect the exact B09 runner container')
    engine_id = _b09_engine_identity(name, endpoint)
    attestation = build_b09_attestation(
        pr, run_id=name, endpoint=endpoint,
        tested_commit=result['tested_commit'], tested_tree=result['tested_tree'],
        engine_id=engine_id, inspection=inspected[0],
    )
    path = folder / 'runner-attestation.json'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(attestation, stream, sort_keys=True)
        stream.write('\n')
    os.chmod(path, 0o400)
    private_path = f'{B09_SOCKET_ROOT}/{name}/runner-attestation.json'
    command(['docker', 'cp', str(path), f'{name}:{private_path}'], timeout=30)
    command(['docker', 'exec', name, 'chmod', '0400', private_path])
    copied_mode = command(['docker', 'exec', name, 'stat', '-c', '%F %a %u', private_path]).stdout.strip()
    if copied_mode != 'regular file 400 0':
        raise RuntimeError('copied B09 attestation is not root-owned mode 0400')
    docker_bin = command(['docker', 'exec', name, 'which', 'docker']).stdout.strip()
    if not docker_bin.startswith('/'):
        raise RuntimeError('B09 guest Docker CLI path is not absolute')
    result.update({
        'runner_container_id': inspected[0]['Id'],
        'docker_engine_id': engine_id,
        'docker_endpoint': endpoint,
        'runner_attestation_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        'runner_attestation_path': str(path),
        'guest_docker_bin': docker_bin,
    })
    return private_path, docker_bin


def b09_container_args(name, image_id):
    if not B09_RUN_RE.fullmatch(name):
        raise ValueError('invalid runner container identity')
    endpoint = f'unix://{B09_SOCKET_ROOT}/{name}/docker.sock'
    return [
        'docker', 'run', '-d', '--name', name, '--privileged',
        '--label', 'projectflow.local-ci=owned',
        '--label', f'projectflow.local-ci.run={name}',
        '--cpus', '2', '--memory', '4g', '--pids-limit', '2048',
        '--tmpfs', f'{B09_SOCKET_ROOT}:rw,noexec,nosuid,nodev,size=16m,mode=700',
        '--entrypoint', '/usr/local/bin/projectflow-local-ci-dind-entrypoint',
        '-e', f'PROJECTFLOW_LOCAL_CI_RUN_ID={name}',
        '-e', f'DOCKER_HOST={endpoint}', image_id,
    ]


B09_CANARY_IMAGE = 'python:3.12-slim'
B09_CANARY_SCRIPT = r'''import json, os
def read(name):
    with open('/sys/fs/cgroup/' + name, encoding='ascii') as stream:
        return stream.read().strip()
controllers = read('cgroup.controllers').split()
cpu_max = read('cpu.max')
cpu_quota, cpu_period = cpu_max.split()
memory_max = int(read('memory.max'))
pids_max = int(read('pids.max'))
status = {}
with open('/proc/self/status', encoding='ascii') as stream:
    for line in stream:
        if line.startswith(('CapEff:', 'NoNewPrivs:')):
            key, value = line.split(':', 1)
            status[key] = value.strip()
interfaces = sorted(os.listdir('/sys/class/net'))
print(json.dumps({'cgroup_version': 2, 'controllers': controllers, 'cpu_max': cpu_max,
                  'memory_max': memory_max, 'pids_max': pids_max,
                  'cap_eff': status.get('CapEff'),
                  'no_new_privs': int(status.get('NoNewPrivs', '0')),
                  'interfaces': interfaces}, sort_keys=True))
assert {'cpu', 'memory', 'pids'} <= set(controllers)
assert cpu_quota != 'max' and int(cpu_quota) / int(cpu_period) <= 0.5
assert memory_max <= 128 * 1024 * 1024 and pids_max <= 32
assert int(status.get('CapEff', '0'), 16) == 0 and status.get('NoNewPrivs') == '1'
assert interfaces == ['lo']
'''

B09_OUTER_CGROUP_SCRIPT = r'''import json, pathlib
root = pathlib.Path('/sys/fs/cgroup')
def read(path, limit=4096):
    try:
        with path.open(encoding='utf-8') as stream:
            return stream.read(limit).strip()
    except (OSError, UnicodeError):
        return None
def group_state(path):
    state = {'path': str(path), 'exists': path.is_dir()}
    if state['exists']:
        state.update({
            'type': read(path / 'cgroup.type'),
            'controllers': (read(path / 'cgroup.controllers') or '').split()[:64],
            'subtree_control': (read(path / 'cgroup.subtree_control') or '').split()[:64],
        })
    return state
groups = []
for line in (read(pathlib.Path('/proc/self/cgroup'), 16384) or '').splitlines()[:16]:
    parts = line.split(':', 2)
    if len(parts) == 3:
        groups.append({'hierarchy': parts[0], 'controllers': parts[1][:256], 'path': parts[2][:1024]})
mounts = []
for line in (read(pathlib.Path('/proc/self/mountinfo'), 1048576) or '').splitlines()[:4096]:
    before, sep, after = line.partition(' - ')
    fields, tail = before.split(), after.split()
    if sep and len(fields) >= 6 and len(tail) >= 3 and tail[0] == 'cgroup2':
        mounts.append({'root': fields[3][:1024], 'mountpoint': fields[4][:1024],
                       'options': fields[5][:512], 'super_options': tail[2][:512]})
snapshot = {'self_cgroup': groups, 'mounts': mounts,
            'controllers': (read(root / 'cgroup.controllers') or '').split()[:64],
            'subtree_control': (read(root / 'cgroup.subtree_control') or '').split()[:64],
            'type': read(root / 'cgroup.type'),
            'path_states': [group_state(root), group_state(root / 'docker')]}
print(json.dumps(snapshot, sort_keys=True))
'''


class B09PreflightError(RuntimeError):
    """Safe, bounded canary preflight failure category."""


def b09_daemon_info(run_id, endpoint, expected_engine_id, *, command_runner=None):
    """Read nested-daemon identity/config through this run's exact private socket."""
    if not B09_RUN_RE.fullmatch(run_id):
        raise ValueError('invalid B09 daemon run identity')
    if endpoint != f'unix://{B09_SOCKET_ROOT}/{run_id}/docker.sock':
        raise ValueError('B09 daemon info requires the exact per-run socket')
    command_runner = command_runner or command
    args = ['docker', 'exec', run_id, 'docker', '--host', endpoint,
            'info', '--format', B09_DAEMON_INFO_FORMAT]
    try:
        result = command_runner(args, check=False, timeout=5)
    except subprocess.TimeoutExpired:
        return {'status': 'unavailable', 'reason': 'info_timeout'}
    except (OSError, subprocess.SubprocessError):
        return {'status': 'unavailable', 'reason': 'info_command_failed'}
    if result.returncode != 0:
        return {'status': 'unavailable', 'reason': 'info_command_failed',
                'exit_code': int(result.returncode)}
    raw = result.stdout or ''
    if len(raw) > 1024:
        return {'status': 'unavailable', 'reason': 'info_output_too_large'}
    fields = raw.strip().split('|')
    if len(fields) != 4 or any(not field for field in fields):
        return {'status': 'unavailable', 'reason': 'info_fields_missing'}
    engine_id, server_version, cgroup_driver, cgroup_version = fields
    if cgroup_driver not in ('cgroupfs', 'systemd', 'none') or cgroup_version not in ('1', '2'):
        return {'status': 'unavailable', 'reason': 'info_fields_invalid'}
    value = {'engine_id': engine_id, 'server_version': server_version,
             'cgroup_driver': cgroup_driver, 'cgroup_version': cgroup_version}
    value['status'] = 'verified' if engine_id == expected_engine_id else 'mismatch'
    if value['status'] == 'mismatch':
        value['reason'] = 'engine_identity_mismatch'
    return value


def b09_outer_cgroup_diagnostic(run_id, *, command_runner=None):
    """Read a bounded cgroup snapshot from the exact attested outer run only."""
    if not B09_RUN_RE.fullmatch(run_id):
        raise ValueError('invalid B09 diagnostic run identity')
    command_runner = command_runner or command
    try:
        result = command_runner(
            ['docker', 'exec', run_id, 'python3', '-c', B09_OUTER_CGROUP_SCRIPT],
            check=False, timeout=5)
        raw = result.stdout or ''
        if result.returncode != 0:
            return {'status': 'unavailable', 'reason': 'read_command_failed',
                    'exit_code': int(result.returncode)}
        if len(raw) > 16384:
            return {'status': 'unavailable', 'reason': 'output_too_large'}
        value = json.loads(raw)
        if (not isinstance(value, dict)
                or set(value) != {'self_cgroup', 'mounts', 'controllers', 'subtree_control', 'type', 'path_states'}
                or not isinstance(value['self_cgroup'], list)
                or not isinstance(value['mounts'], list)
                or not isinstance(value['controllers'], list)
                or not isinstance(value['subtree_control'], list)
                or not isinstance(value['path_states'], list)
                or (value['type'] is not None and not isinstance(value['type'], str))):
            return {'status': 'unavailable', 'reason': 'invalid_snapshot'}
        encoded = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
        return {'status': 'captured', 'snapshot': value,
                'sha256': hashlib.sha256(encoded).hexdigest()}
    except subprocess.TimeoutExpired:
        return {'status': 'unavailable', 'reason': 'read_timeout'}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {'status': 'unavailable', 'reason': 'read_or_parse_failed'}


def b09_cgroup_canary_args(run_id, endpoint, image_id=B09_CANARY_IMAGE):
    if not B09_RUN_RE.fullmatch(run_id):
        raise ValueError('invalid B09 cgroup canary run identity')
    if endpoint != f'unix://{B09_SOCKET_ROOT}/{run_id}/docker.sock':
        raise ValueError('B09 cgroup canary requires the exact per-run Unix socket')
    canary_name = 'pf-ci-canary-' + run_id.removeprefix('pf-ci-')
    return [
        'docker', 'exec', run_id, 'docker', '--host', endpoint, 'run', '--rm',
        '--name', canary_name,
        '--label', 'projectflow.local-ci.canary=owned',
        '--label', f'projectflow.local-ci.parent-run={run_id}',
        '--network', 'none', '--cpus', '0.5', '--memory', '128m', '--pids-limit', '32',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--read-only',
        '--user', '65534:65534', '--tmpfs', '/tmp:rw,noexec,nosuid,nodev,size=1m',
        image_id, 'python', '-c', B09_CANARY_SCRIPT,
    ]


def run_b09_cgroup_canary(run_id, endpoint, engine_id, folder, *, command_runner=None):
    """Exercise real nested cgroup-v2 limits before the pinned full guest.

    All Docker calls enter the exact attested outer runner container and use its
    private nested-daemon socket. Cleanup inspects and removes only this canary's
    exact ID after validating its parent-run labels.
    """
    # Validate ownership and endpoint before issuing even an image-pull command.
    base_args = b09_cgroup_canary_args(run_id, endpoint)
    canary_name = base_args[base_args.index('--name') + 1]
    command_runner = command_runner or command
    image_id = None
    stdout = stderr = ''
    exit_code = 0
    engine_info = b09_daemon_info(
        run_id, endpoint, engine_id, command_runner=command_runner)
    try:
        if engine_info['status'] != 'verified':
            raise B09PreflightError(engine_info.get('reason', 'engine_identity_unverified'))
        command_runner(['docker', 'exec', run_id, 'docker', '--host', endpoint,
                        'pull', B09_CANARY_IMAGE], timeout=180)
        image_result = command_runner(
            ['docker', 'exec', run_id, 'docker', '--host', endpoint,
             'image', 'inspect', B09_CANARY_IMAGE, '--format', '{{.Id}}'], timeout=10)
        image_id = image_result.stdout.strip()
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
            raise RuntimeError('B09 canary image identity is not a content-addressed digest')
        args = b09_cgroup_canary_args(run_id, endpoint, image_id)
        completed = command_runner(args, check=False, timeout=60)
        exit_code = int(completed.returncode)
        stdout = completed.stdout or ''
        stderr = completed.stderr or ''
    except subprocess.TimeoutExpired as exc:
        exit_code = 124
        stdout = (exc.stdout or b'').decode(errors='replace') if isinstance(exc.stdout, bytes) else (exc.stdout or '')
        stderr = (exc.stderr or b'').decode(errors='replace') if isinstance(exc.stderr, bytes) else (exc.stderr or '')
        stderr += '\ncanary command exceeded 60 seconds'
    except subprocess.CalledProcessError as exc:
        exit_code = int(exc.returncode)
        stdout = exc.stdout or ''
        stderr = exc.stderr or ''
        stderr += '\ncanary preparation or launch command failed'
    except B09PreflightError as exc:
        exit_code = 1
        stderr = f'canary preflight failed: {exc}'
    except Exception as exc:  # fail closed, retain error class without arbitrary runner output
        exit_code = 1
        stderr = f'canary runner error: {type(exc).__name__}'

    outer_cgroup = (b09_outer_cgroup_diagnostic(run_id, command_runner=command_runner)
                    if exit_code == 125 else {'status': 'not_requested'})

    cleanup = 'not_started'
    inspect_args = ['docker', 'exec', run_id, 'docker', '--host', endpoint,
                    'inspect', canary_name]
    if engine_info['status'] != 'verified':
        cleanup = 'engine_identity_unverified'
    else:
        try:
            cleanup_info = b09_daemon_info(
                run_id, endpoint, engine_id, command_runner=command_runner)
            if cleanup_info['status'] != 'verified':
                cleanup = 'engine_identity_unverified'
            else:
                inspected = command_runner(inspect_args, check=False, timeout=10)
                if inspected.returncode == 0:
                    objects = json.loads(inspected.stdout)
                    item = objects[0] if isinstance(objects, list) and len(objects) == 1 else {}
                    labels = (item.get('Config', {}).get('Labels') or {})
                    if (item.get('Name', '').lstrip('/') != canary_name
                            or not re.fullmatch(r'[0-9a-f]{64}', item.get('Id', ''))
                            or labels.get('projectflow.local-ci.canary') != 'owned'
                            or labels.get('projectflow.local-ci.parent-run') != run_id):
                        cleanup = 'ownership_mismatch'
                    else:
                        remove_info = b09_daemon_info(
                            run_id, endpoint, engine_id, command_runner=command_runner)
                        if remove_info['status'] != 'verified':
                            cleanup = 'engine_identity_unverified'
                        else:
                            removed = command_runner(
                                ['docker', 'exec', run_id, 'docker', '--host', endpoint,
                                 'rm', '-f', item['Id']], check=False, timeout=10)
                            if removed.returncode != 0:
                                cleanup = 'remove_failed'
                            else:
                                remaining = command_runner(inspect_args, check=False, timeout=10)
                                cleanup = ('verified_absent' if remaining.returncode != 0
                                           and 'no such object' in (remaining.stderr or '').lower()
                                           else 'cleanup_unverified')
                elif 'no such object' in (inspected.stderr or '').lower():
                    cleanup = 'verified_absent'
                else:
                    cleanup = 'inspection_failed'
        except subprocess.TimeoutExpired:
            cleanup = 'cleanup_timeout'
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
            cleanup = 'cleanup_failed'
    valid = False
    payload = {}
    if exit_code == 0:
        try:
            payload = json.loads(stdout)
            cpu, period = payload['cpu_max'].split()
            valid = (
                payload.get('cgroup_version') == 2
                and {'cpu', 'memory', 'pids'} <= set(payload.get('controllers', []))
                and cpu != 'max' and int(cpu) / int(period) <= 0.5
                and 0 < int(payload['memory_max']) <= 128 * 1024 * 1024
                and 0 < int(payload['pids_max']) <= 32
                and int(payload['cap_eff'], 16) == 0
                and payload.get('no_new_privs') == 1
                and payload.get('interfaces') == ['lo']
            )
        except (ValueError, TypeError, KeyError, ZeroDivisionError):
            valid = False
        if not valid:
            exit_code = 1
            stderr += '\ncanary did not prove the expected cgroup-v2 limits and isolation'
    status_value = 'passed' if exit_code == 0 and cleanup in ('verified_absent', 'removed_exact_owned_id') else 'failed'
    if cleanup not in ('verified_absent', 'removed_exact_owned_id'):
        exit_code = exit_code or 1
    log_path = Path(folder) / 'b09-cgroup-canary.log'
    log_path.write_text('stdout:\n' + stdout + '\nstderr:\n' + stderr + '\n', encoding='utf-8')
    junit_path = Path(folder) / 'b09-cgroup-canary.xml'
    suite = ET.Element('testsuite', tests='1', failures='0' if status_value == 'passed' else '1', errors='0', skipped='0')
    case = ET.SubElement(suite, 'testcase', classname='local_ci.cgroup_canary', name='resource_limited_nested_docker')
    if status_value != 'passed':
        failure = ET.SubElement(case, 'failure', message=f'cgroup canary exit {exit_code}; cleanup={cleanup}')
        failure.text = stderr[-4000:]
    ET.ElementTree(suite).write(junit_path, encoding='utf-8', xml_declaration=True)
    receipt = {
        'schema_version': 1, 'status': status_value, 'run_id': run_id,
        'docker_endpoint': endpoint, 'engine_id': engine_id, 'container': canary_name,
        'image_id': image_id, 'engine_info': engine_info,
        'exit_code': exit_code, 'cleanup': cleanup,
        'outer_cgroup': outer_cgroup,
        'limits': {'network': 'none', 'cpus': '0.5', 'memory': '128m', 'pids': 32,
                   'cap_drop': 'ALL', 'no_new_privileges': True, 'read_only': True},
        'observed': payload if valid else None,
        'stdout_sha256': hashlib.sha256(stdout.encode()).hexdigest(),
        'stderr_sha256': hashlib.sha256(stderr.encode()).hexdigest(),
        'log_sha256': hashlib.sha256(log_path.read_bytes()).hexdigest(),
        'junit_sha256': hashlib.sha256(junit_path.read_bytes()).hexdigest(),
    }
    atomic_json(Path(folder) / 'b09-cgroup-canary.json', receipt)
    return receipt


def status(head, state, description):
    return api(f'repos/{REPO}/statuses/{head}', {
        'state': state, 'context': CONTEXT, 'description': description[:140]})


def evidence_valid(folder):
    count = 0
    skips = []
    for tier in ('fast', 'remaining'):
        root = ET.parse(folder / (tier + '.xml')).getroot()
        cases = list(root.iter('testcase'))
        if not cases:
            raise ValueError(f'{tier}: missing test cases')
        for case in cases:
            if case.find('failure') is not None or case.find('error') is not None:
                raise ValueError(f'{tier}: failing test in JUnit')
            if case.find('skipped') is not None:
                name = case.get('classname', '')
                skips.append(name + '::' + case.get('name', ''))
                if any(x in name for x in ('test_b0', 'test_b1', 'test_b2', 'test_b3',
                                          'test_b4', 'test_b5', 'test_b6', 'test_b7',
                                          'test_state_invariants', 'test_sandbox')):
                    raise ValueError(f'security/isolation test skipped: {name}')
        count += len(cases)
    return {'tests': count, 'skipped': skips}


def remove_owned(name):
    if not name or not re.fullmatch(r'pf-ci-[0-9a-f]{16}', name):
        return
    found = command(['docker', 'inspect', '--format',
                     '{{index .Config.Labels "projectflow.local-ci"}}', name], check=False)
    if found.returncode == 0:
        if found.stdout.strip() != 'owned':
            raise RuntimeError('refusing cleanup of container without ownership label')
        command(['docker', 'rm', '-fv', name])


def remove_b09_owned(name):
    if not B09_RUN_RE.fullmatch(name):
        return
    inspected = json.loads(command(['docker', 'inspect', name]).stdout)
    if not isinstance(inspected, list) or len(inspected) != 1:
        raise RuntimeError('refusing B09 cleanup without exact container inspection')
    container = inspected[0]
    labels = container.get('Config', {}).get('Labels') or {}
    if (container.get('Name', '').lstrip('/') != name
            or not re.fullmatch(r'[0-9a-f]{64}', container.get('Id', ''))
            or labels.get('projectflow.local-ci') != 'owned'
            or labels.get('projectflow.local-ci.run') != name):
        raise RuntimeError('refusing cleanup of mismatched B09 runner container')
    command(['docker', 'rm', '-fv', name])


def atomic_json(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2) + '\n')
    tmp.replace(path)


def run_pr(pr, state, b09_config=None, *, image_ref=IMAGE, runner_source=None):
    head, base = identity(pr)
    b09_mode = b09_config is not None
    if b09_mode and not b09_candidate_matches(pr, b09_config):
        raise ValueError('PR does not match the exact B09 runner allowlist')
    key = f'{"b09-pr" if b09_mode else "pr"}-{pr["number"]}-{head[:12]}-{base[:12]}'
    current_check = (lambda: current_b09(pr, b09_config)) if b09_mode else (lambda: current(pr))
    folder = state / 'runs' / key
    result_path = folder / 'result.json'
    if result_path.exists():
        old = json.loads(result_path.read_text())
        # Never rerun the same failing revision forever. Retry requires a new
        # commit or deliberate removal of this result by the operator.
        if old.get('finished_at'):
            if not b09_mode and not old.get('published'):
                status(head, old['status'], old['description'])
                old['published'] = True
                atomic_json(result_path, old)
            return old
        (remove_b09_owned if b09_mode else remove_owned)(old.get('container'))
    folder.mkdir(parents=True, exist_ok=True)
    result = {'repository': REPO, 'pr': pr['number'], 'head': head, 'base': base,
              'base_ref': pr['base']['ref'], 'mode': 'b09-full-suite' if b09_mode else 'official',
              'started_at': time.time(), 'status': 'pending', 'description': key,
              'image_ref': image_ref}
    if runner_source:
        result['runner_source'] = dict(runner_source)
    result['container'] = 'pf-ci-' + uuid.uuid4().hex[:16]
    atomic_json(result_path, result)
    if not b09_mode:
        status(head, 'pending', f'Local CI running: {key}')
    name = result['container']
    endpoint = f'unix://{B09_SOCKET_ROOT}/{name}/docker.sock'
    try:
        # Public clone: no host credentials or existing production worktree copied.
        with tempfile.TemporaryDirectory(prefix='checkout-', dir=state) as tmp:
            repo = Path(tmp) / 'repo'
            command(['git', 'clone', '--no-checkout', f'https://github.com/{REPO}.git', str(repo)], timeout=180)
            command(['git', 'fetch', 'origin', head, base], cwd=repo, timeout=120)
            command(['git', 'checkout', '--detach', head], cwd=repo)
            command(['git', '-c', 'user.name=Local CI', '-c', 'user.email=ci@example.invalid',
                     'merge', '--no-edit', '--no-ff', base], cwd=repo)
            result['tested_commit'] = command(['git', 'rev-parse', 'HEAD'], cwd=repo).stdout.strip()
            result['tested_tree'] = command(['git', 'rev-parse', 'HEAD^{tree}'], cwd=repo).stdout.strip()
            result['image_id'] = command(
                ['docker', 'image', 'inspect', image_ref, '--format', '{{.Id}}']).stdout.strip()
            if not current_check():
                raise RuntimeError('SUPERSEDED before execution')
            if b09_mode:
                command(b09_container_args(name, result['image_id']), timeout=90)
            else:
                command(['docker', 'run', '-d', '--name', name, '--privileged',
                         '--label', 'projectflow.local-ci=owned', '--cpus', '2', '--memory', '4g',
                         '--pids-limit', '2048', '--entrypoint', 'dockerd', '-e', 'DOCKER_TLS_CERTDIR=',
                         '-e', 'DOCKER_HOST=unix:///var/run/docker.sock',
                         result['image_id'], '--host=unix:///var/run/docker.sock'], timeout=90)
            deadline = time.monotonic() + 90
            while command(['docker', 'exec', name, 'docker', 'info'], check=False).returncode:
                if time.monotonic() > deadline:
                    raise TimeoutError('isolated Docker daemon did not become ready')
                time.sleep(2)
            if b09_mode:
                command(['docker', 'exec', name, 'chmod', '0600', endpoint[len('unix://'):]])
            command(['docker', 'exec', name, 'mkdir', '-p', '/work'])
            command(['docker', 'cp', str(repo), name + ':/work/repo'], timeout=120)
            command(['docker', 'cp', str(ROOT / 'guest.sh'), name + ':/work/guest.sh'])
            if b09_mode:
                private_attestation, docker_bin = _prepare_b09_attestation(pr, result, folder, endpoint)
                if not current_check():
                    raise RuntimeError('SUPERSEDED before cgroup canary')
                canary_receipt = run_b09_cgroup_canary(
                    name, endpoint, result['docker_engine_id'], folder)
                result['cgroup_canary'] = {
                    key: canary_receipt[key] for key in (
                        'status', 'run_id', 'engine_id', 'exit_code', 'cleanup',
                        'log_sha256', 'junit_sha256', 'outer_cgroup', 'engine_info')
                }
                if canary_receipt['status'] != 'passed':
                    raise RuntimeError(
                        f"resource-limited cgroup canary failed with exit {canary_receipt['exit_code']} "
                        f"and cleanup {canary_receipt['cleanup']}")
                if not current_check():
                    raise RuntimeError('SUPERSEDED after cgroup canary')
                guest_env = [
                    'PROJECTFLOW_LOCAL_CI_B09_FULL=1',
                    f'PROJECTFLOW_LOCAL_CI_RUN_ID={name}',
                    f'PROJECTFLOW_LOCAL_CI_ATTESTATION_FILE={private_attestation}',
                    'PROJECTFLOW_LOCAL_CI_EVIDENCE_ROOT=/work/evidence/b09-full',
                    f'PROJECTFLOW_TEST_DOCKER_BIN={docker_bin}',
                    f'DOCKER_HOST={endpoint}',
                ]
            else:
                guest_env = []
            exec_args = ['docker', 'exec']
            for item in guest_env:
                exec_args += ['-e', item]
            exec_args += [name, 'bash', '/work/guest.sh']
            with (folder / 'run.log').open('w') as log:
                process = subprocess.Popen(exec_args,
                                           stdout=log, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + 3600
                try:
                    while process.poll() is None:
                        time.sleep(15)
                        if time.monotonic() > deadline:
                            raise TimeoutError('local CI exceeded 60 minutes')
                        if not current_check():
                            raise RuntimeError('SUPERSEDED during execution')
                    if process.returncode:
                        result['guest_exit_code'] = process.returncode
                        raise RuntimeError(f'test process exited {process.returncode}')
                    result['guest_exit_code'] = process.returncode
                finally:
                    # Stop this one owned container before waiting on its exec client.
                    if process.poll() is None:
                        command(['docker', 'stop', '-t', '5', name], check=False)
                        process.wait(timeout=30)
                    result['guest_exit_code'] = process.returncode
            command(['docker', 'cp', name + ':/work/evidence/.', str(folder)], timeout=60)
            if b09_mode:
                receipt_path = folder / 'b09-full' / name / 'full-test-result.json'
                junit_path = folder / 'b09-full' / name / 'full-suite.xml'
                test_log_path = folder / 'b09-full' / name / 'full-suite.log'
                preflight_log_path = folder / 'b09-full' / name / 'preflight.log'
                receipt = validate_b09_receipt(
                    receipt_path, junit_path=junit_path, test_log_path=test_log_path,
                    preflight_log_path=preflight_log_path, pr=pr['number'], head=head,
                    base=base, tested_commit=result['tested_commit'],
                    tested_tree=result['tested_tree'],
                )
                result['evidence'] = {
                    'tests': receipt['junit']['tests'], 'failures': 0,
                    'errors': 0, 'skipped': 0,
                    'junit_sha256': receipt['junit_sha256'],
                    'receipt_sha256': hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
                    'receipt_path': str(receipt_path),
                    'cgroup_canary_junit_sha256': result['cgroup_canary']['junit_sha256'],
                }
                result['b09_receipt'] = receipt
                description = f'B09 full-suite PASS ({receipt["junit"]["tests"]} tests); {head[:12]}'
            else:
                result['evidence'] = evidence_valid(folder)
                description = f'Local CI PASS ({result["evidence"]["tests"]} tests); {head[:12]}'
            if not current_check():
                raise RuntimeError('SUPERSEDED before publishing evidence')
            result.update(status='success', description=description)
    except Exception as exc:
        prefix = 'B09 full-suite' if b09_mode else 'Local CI'
        result.update(status='failure', description=f'{prefix} FAIL: {str(exc)[:100]}')
        (folder / 'error.txt').write_text(str(exc) + '\n')
    finally:
        # Never scan/delete wm-* resources on the HOST. The guest daemon owns them.
        try:
            command(['docker', 'cp', name + ':/work/evidence/.', str(folder)], check=False)
        except Exception as exc:
            result['evidence_copy_error'] = str(exc)
        try:
            (remove_b09_owned if b09_mode else remove_owned)(name)
        except Exception as exc:
            result.update(status='failure', description='Local CI FAIL: owned-container cleanup failed')
            result['cleanup_error'] = str(exc)
        result['finished_at'] = time.time()
        result['log_sha256'] = hashlib.sha256((folder / 'run.log').read_bytes()).hexdigest() if (folder / 'run.log').exists() else None
        atomic_json(result_path, result)
        if not b09_mode:
            # The official publisher remains scoped to fast/remaining tiers.
            status(head, result['status'], result['description'])
            result['published'] = True
            atomic_json(result_path, result)
    return result


def _private_state_dir(path, *, official_state):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('B09 one-shot state directory cannot be a symlink')
    resolved = path.resolve(strict=False)
    official = Path(official_state).resolve(strict=False)
    if (resolved == official or resolved in official.parents or official in resolved.parents):
        raise ValueError('B09 one-shot state must be separate from official CI state')
    if not path.exists():
        path.mkdir(parents=True, mode=0o700)
        os.chmod(path, 0o700)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError('B09 one-shot state must be owner-owned mode 0700')
    return path.resolve(strict=True)


def _try_lock(path, *, create=False):
    flags = os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    if create:
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise RuntimeError('required local CI lock is unavailable') from exc
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        raise RuntimeError('another local CI or B09 one-shot job is active') from exc
    return os.fdopen(fd, 'r+')


def _b09_once_config(configs):
    expected_doc = json.loads(B09_PINNED_RUNNER_CONFIG.read_text(encoding='utf-8'))
    expected = {item['pr']: item for item in expected_doc.get('runs', [])}
    if (set(configs) != {B09_TARGET_PR} or expected != configs
            or expected_doc.get('schema_version') != 1):
        raise ValueError('one-shot accepts only the checked-in exact PR107 pin')
    return configs[B09_TARGET_PR]


def _cleanup_b09_once_image(image_ref, image_id, runner_sha, *, command_runner):
    """Remove only the source-labeled one-shot tag after verifying its digest."""
    image_format = '{{.Id}}|{{index .Config.Labels "io.projectflow.local-ci.qualifier-source"}}'
    try:
        inspected = command_runner(
            ['docker', 'image', 'inspect', image_ref, '--format', image_format],
            check=False, timeout=10)
        if inspected.returncode != 0:
            return {'status': 'image_missing'}
        fields = inspected.stdout.strip().split('|')
        if (len(fields) != 2 or fields[1] != runner_sha
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', fields[0])
                or (image_id is not None and fields[0] != image_id)):
            return {'status': 'identity_unverified'}
        tag_result = command_runner(
            ['docker', 'image', 'inspect', image_ref, '--format', '{{json .RepoTags}}'],
            check=False, timeout=10)
        if tag_result.returncode != 0:
            return {'status': 'identity_unverified'}
        try:
            tags = json.loads(tag_result.stdout)
        except json.JSONDecodeError:
            return {'status': 'identity_unverified'}
        if tags != [image_ref]:
            return {'status': 'identity_unverified'}
        removed = command_runner(
            ['docker', 'image', 'rm', image_ref], check=False, timeout=30)
        return {'status': 'removed_exact_tag' if removed.returncode == 0 else 'remove_failed'}
    except subprocess.TimeoutExpired:
        return {'status': 'cleanup_timeout'}
    except Exception as exc:
        return {'status': 'cleanup_failed', 'error_class': type(exc).__name__}


def run_b09_once(*, config_path=B09_CONFIG, state_root=B09_ONCE_STATE_ROOT,
                 runner_sha, official_state=B09_OFFICIAL_STATE,
                 command_runner=None, api_get=None, run=None, config_loader=None):
    """Run the pinned B09 guest once without joining the status publisher queue."""
    if not SHA.fullmatch(str(runner_sha)):
        raise ValueError('an exact reviewed runner source SHA is required')
    command_runner = command_runner or command
    api_get = api_get or api
    run = run or run_pr
    config_loader = config_loader or load_b09_config
    configs = config_loader(config_path)
    config = _b09_once_config(configs)

    official_state = Path(official_state).resolve(strict=True)
    official_lock_path = official_state / 'worker.lock'
    if not official_lock_path.is_file() or official_lock_path.is_symlink():
        raise RuntimeError('official local CI worker lock is missing or unsafe')
    root = _private_state_dir(state_root, official_state=official_state)
    shared_lock = _try_lock(official_lock_path)
    try:
        one_shot_lock = _try_lock(root / 'worker.lock', create=True)
        try:
            repo_root = ROOT.parent.parent
            actual_sha = command_runner(['git', 'rev-parse', 'HEAD'], cwd=repo_root).stdout.strip()
            if actual_sha != runner_sha or not SHA.fullmatch(actual_sha):
                raise ValueError('runner checkout does not match the requested exact source SHA')
            dirty = command_runner(
                ['git', 'status', '--porcelain', '--untracked-files=normal'], cwd=repo_root).stdout
            tree = command_runner(['git', 'rev-parse', 'HEAD^{tree}'], cwd=repo_root).stdout.strip()
            if dirty:
                raise ValueError('runner checkout must be clean for B09 one-shot')
            if not SHA.fullmatch(tree):
                raise ValueError('runner source tree identity is invalid')

            candidate = api_get(f'repos/{REPO}/pulls/{B09_TARGET_PR}')
            if not b09_candidate_matches(candidate, config):
                raise ValueError('PR107 no longer matches the exact reviewed head/base pin')

            state = root / (
                f'b09-pr-{B09_TARGET_PR}-{config["head_sha"][:12]}-'
                f'{config["base_sha"][:12]}-runner-{runner_sha[:12]}')
            if not state.exists():
                state.mkdir(mode=0o700)
            state_info = state.lstat()
            if (not stat.S_ISDIR(state_info.st_mode) or state_info.st_uid != os.getuid()
                    or stat.S_IMODE(state_info.st_mode) != 0o700):
                raise ValueError('per-run B09 evidence state must be owner-owned mode 0700')

            image_ref = f'projectflow-local-ci:b09-once-{runner_sha[:12]}'
            existing = command_runner(
                ['docker', 'image', 'inspect', image_ref], check=False, timeout=10)
            if existing.returncode == 0:
                refusal = 'source_image_tag_already_exists'
            elif 'no such image' not in (existing.stderr or '').lower():
                refusal = 'source_image_absence_unverified'
            else:
                refusal = None
            if refusal:
                receipt_path = state / 'qualification.json'
                atomic_json(receipt_path, {
                    'schema_version': 1, 'status': 'failure', 'pr': B09_TARGET_PR,
                    'pr_head_sha': config['head_sha'], 'base_sha': config['base_sha'],
                    'runner_source': {'commit': runner_sha, 'tree': tree},
                    'image_ref': image_ref, 'image_cleanup': {'status': 'not_attempted'},
                    'reason': refusal,
                })
                print(f'B09 one-shot failure; receipt={receipt_path}')
                return 1
            with tempfile.TemporaryDirectory(prefix='image-context-', dir=root) as context_name:
                context = Path(context_name)
                shutil.copyfile(ROOT / 'Dockerfile', context / 'Dockerfile')
                shutil.copyfile(ROOT / 'b09-dind-entrypoint.sh', context / 'b09-dind-entrypoint.sh')
                try:
                    command_runner([
                        'docker', 'build', '--tag', image_ref,
                        '--label', f'io.projectflow.local-ci.qualifier-source={runner_sha}',
                        '--file', str(context / 'Dockerfile'), str(context),
                    ], timeout=900)
                except Exception as exc:
                    image_cleanup = _cleanup_b09_once_image(
                        image_ref, None, runner_sha, command_runner=command_runner)
                    receipt_path = state / 'qualification.json'
                    atomic_json(receipt_path, {
                        'schema_version': 1, 'status': 'failure', 'pr': B09_TARGET_PR,
                        'pr_head_sha': config['head_sha'], 'base_sha': config['base_sha'],
                        'runner_source': {'commit': runner_sha, 'tree': tree},
                        'image_ref': image_ref, 'image_cleanup': image_cleanup,
                        'reason': 'source_image_build_failed',
                        'error_class': type(exc).__name__,
                    })
                    print(f'B09 one-shot failure; receipt={receipt_path}')
                    return 1
            try:
                image = command_runner([
                    'docker', 'image', 'inspect', image_ref, '--format',
                    '{{.Id}}|{{index .Config.Labels "io.projectflow.local-ci.qualifier-source"}}',
                ], timeout=10).stdout.strip().split('|')
            except Exception as exc:
                image_cleanup = _cleanup_b09_once_image(
                    image_ref, None, runner_sha, command_runner=command_runner)
                receipt_path = state / 'qualification.json'
                atomic_json(receipt_path, {
                    'schema_version': 1, 'status': 'failure', 'pr': B09_TARGET_PR,
                    'pr_head_sha': config['head_sha'], 'base_sha': config['base_sha'],
                    'runner_source': {'commit': runner_sha, 'tree': tree},
                    'image_ref': image_ref, 'image_cleanup': image_cleanup,
                    'reason': 'source_image_identity_probe_failed',
                    'error_class': type(exc).__name__,
                })
                print(f'B09 one-shot failure; receipt={receipt_path}')
                return 1
            if (len(image) != 2 or not re.fullmatch(r'sha256:[0-9a-f]{64}', image[0])
                    or image[1] != runner_sha):
                receipt_path = state / 'qualification.json'
                atomic_json(receipt_path, {
                    'schema_version': 1, 'status': 'failure', 'pr': B09_TARGET_PR,
                    'pr_head_sha': config['head_sha'], 'base_sha': config['base_sha'],
                    'runner_source': {'commit': runner_sha, 'tree': tree},
                    'image_ref': image_ref, 'image_cleanup': _cleanup_b09_once_image(
                        image_ref, image[0] if len(image) == 2
                        and re.fullmatch(r'sha256:[0-9a-f]{64}', image[0]) else None,
                        runner_sha, command_runner=command_runner),
                    'reason': 'source_image_identity_unverified',
                })
                print(f'B09 one-shot failure; receipt={receipt_path}')
                return 1

            image_id = image[0]
            runner_result = None
            runner_error = None
            try:
                runner_result = run(
                    candidate, state, b09_config=config, image_ref=image_ref,
                    runner_source={'commit': runner_sha, 'tree': tree,
                                   'image_id': image_id, 'image_ref': image_ref})
            except Exception as exc:
                runner_error = type(exc).__name__
                runner_result = {'status': 'failure'}
            image_cleanup = _cleanup_b09_once_image(
                image_ref, image_id, runner_sha, command_runner=command_runner)
            run_status = runner_result.get('status', 'unknown')
            final_status = ('success' if run_status == 'success'
                            and image_cleanup['status'] == 'removed_exact_tag' else 'failure')
            result_path = (state / 'runs' /
                           f'b09-pr-{B09_TARGET_PR}-{config["head_sha"][:12]}-'
                           f'{config["base_sha"][:12]}' / 'result.json')
            receipt_path = state / 'qualification.json'
            atomic_json(receipt_path, {
                'schema_version': 1, 'status': final_status, 'pr': B09_TARGET_PR,
                'pr_head_sha': config['head_sha'], 'base_sha': config['base_sha'],
                'runner_source': {'commit': runner_sha, 'tree': tree},
                'image_ref': image_ref, 'image_id': image_id,
                'image_cleanup': image_cleanup, 'runner_status': run_status,
                'runner_error_class': runner_error, 'result_path': str(result_path),
            })
            print(f'B09 one-shot {final_status}; receipt={receipt_path}; run_result={result_path}')
            return 0 if final_status == 'success' else 1
        finally:
            one_shot_lock.close()
    finally:
        shared_lock.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', type=Path)
    parser.add_argument('--b09-config', type=Path, default=B09_CONFIG)
    parser.add_argument('--b09-once', action='store_true',
                        help='run only the pinned PR107 qualification without publishing status')
    parser.add_argument('--b09-once-state-root', type=Path, default=B09_ONCE_STATE_ROOT)
    parser.add_argument('--runner-source-sha')
    args = parser.parse_args()
    if args.b09_once:
        if args.state is not None or not args.runner_source_sha:
            parser.error('--b09-once requires --runner-source-sha and forbids --state')
        try:
            return run_b09_once(config_path=args.b09_config,
                                state_root=args.b09_once_state_root,
                                runner_sha=args.runner_source_sha)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            print(f'B09 one-shot refused/failed: {type(exc).__name__}', file=sys.stderr)
            return 2
    if args.state is None:
        parser.error('--state is required for the normal publisher')
    state = args.state.resolve()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / 'worker.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        prs = api(f'repos/{REPO}/pulls?state=open&base=main&per_page=100&sort=updated&direction=desc')
        try:
            b09_runs = load_b09_config(args.b09_config)
        except ValueError as exc:
            # Bad optional B09 configuration must not block the established CI path.
            b09_runs = {}
            atomic_json(state / 'b09-config-error.json', {
                'status': 'disabled', 'reason': str(exc), 'checked_at': time.time()})
        visited_b09 = set()
        for pr in prs:
            if trusted(pr):
                run_pr(pr, state)
                config = b09_runs.get(pr['number'])
                if config and b09_candidate_matches(pr, config):
                    run_pr(pr, state, b09_config=config)
                    visited_b09.add(pr['number'])
        for pr_number, config in b09_runs.items():
            if pr_number in visited_b09:
                continue
            candidate = api(f'repos/{REPO}/pulls/{pr_number}')
            if b09_candidate_matches(candidate, config):
                run_pr(candidate, state, b09_config=config)
        atomic_json(state / 'heartbeat.json', {'checked_at': time.time(), 'open_prs': len(prs)})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
