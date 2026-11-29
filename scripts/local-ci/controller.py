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


def run_pr(pr, state, b09_config=None):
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
            return
        (remove_b09_owned if b09_mode else remove_owned)(old.get('container'))
    folder.mkdir(parents=True, exist_ok=True)
    result = {'repository': REPO, 'pr': pr['number'], 'head': head, 'base': base,
              'base_ref': pr['base']['ref'], 'mode': 'b09-full-suite' if b09_mode else 'official',
              'started_at': time.time(), 'status': 'pending', 'description': key}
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
            result['image_id'] = command(['docker', 'image', 'inspect', IMAGE, '--format', '{{.Id}}']).stdout.strip()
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--b09-config', type=Path, default=B09_CONFIG)
    args = parser.parse_args()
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


if __name__ == '__main__':
    main()
