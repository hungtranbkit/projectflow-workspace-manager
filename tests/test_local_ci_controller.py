"""Safety and evidence contracts for the host-side local CI controller."""
import importlib.util
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest

spec = importlib.util.spec_from_file_location('local_ci', Path(__file__).parents[1] / 'scripts/local-ci/controller.py')
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


def pr():
    return {'number': 1, 'state': 'open', 'draft': False, 'user': {'login': ci.OWNER},
            'head': {'sha': 'a'*40, 'repo': {'full_name': ci.REPO}},
            'base': {'sha': 'b'*40, 'ref': 'main'}}


def test_trust_boundary():
    p = pr()
    assert ci.trusted(p)
    p['head']['repo'] = {'full_name': 'attacker/fork'}
    assert not ci.trusted(p)
    p['head']['repo'] = None
    assert not ci.trusted(p)
    p = pr(); p['user']['login'] = 'stranger'
    assert not ci.trusted(p)
    p = pr(); p['draft'] = True
    assert not ci.trusted(p)
    p = pr(); p['head']['sha'] = '--upload-pack=evil'
    assert not ci.trusted(p)


def test_base_drift_invalidates_evidence(monkeypatch):
    latest = pr(); latest['base']['sha'] = 'c'*40
    monkeypatch.setattr(ci, 'api', lambda *a: latest)
    assert not ci.current(pr())


def xml(folder, skipped='', failure=''):
    for tier in ('fast', 'remaining'):
        (folder / (tier+'.xml')).write_text('<testsuite><testcase classname="tests.test_b06_sandbox" name="isolation">'+skipped+failure+'</testcase></testsuite>')


def test_junit_must_exist_and_security_cannot_be_skipped(tmp_path):
    with pytest.raises(FileNotFoundError): ci.evidence_valid(tmp_path)
    xml(tmp_path, skipped='<skipped/>')
    with pytest.raises(ValueError, match='security'): ci.evidence_valid(tmp_path)
    xml(tmp_path, failure='<failure/>')
    with pytest.raises(ValueError, match='failing'): ci.evidence_valid(tmp_path)
    xml(tmp_path)
    assert ci.evidence_valid(tmp_path) == {'tests': 2, 'skipped': []}


def test_cleanup_checks_exact_name_and_label(monkeypatch):
    calls = []
    def cmd(args, **kw):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout='someone-else\n')
    monkeypatch.setattr(ci, 'command', cmd)
    ci.remove_owned('production-db')
    assert calls == []
    with pytest.raises(RuntimeError, match='ownership'):
        ci.remove_owned('pf-ci-'+'a'*16)
    assert len(calls) == 1


def test_cached_failure_is_not_reexecuted_or_reposted(tmp_path, monkeypatch):
    folder = tmp_path / 'runs' / ('pr-1-'+'a'*12+'-'+'b'*12)
    folder.mkdir(parents=True)
    ci.atomic_json(folder/'result.json', {'finished_at': 1, 'status': 'failure', 'published': True})
    def forbidden(*a, **kw): raise AssertionError('must not rerun/repost')
    monkeypatch.setattr(ci, 'command', forbidden)
    monkeypatch.setattr(ci, 'status', forbidden)
    ci.run_pr(pr(), tmp_path)


@pytest.mark.parametrize('exit_code,drift,expected', [(1, False, 'failure'), (0, True, 'failure'), (0, False, 'success')])
def test_exit_code_and_exact_revision_gate(tmp_path, monkeypatch, exit_code, drift, expected):
    publications=[]; checks=[]
    monkeypatch.setattr(ci, 'status', lambda head,state,desc: publications.append((head,state)))
    def current(_):
        checks.append(1)
        return not (drift and len(checks)>1)
    monkeypatch.setattr(ci, 'current', current)
    monkeypatch.setattr(ci, 'remove_owned', lambda name: None)
    def cmd(args, **kw):
        if args[:2] == ['git','clone']: Path(args[-1]).mkdir()
        if args[:2] == ['docker','cp'] and ':/work/evidence/.' in args[2]: xml(Path(args[3]))
        return SimpleNamespace(returncode=0, stdout='d'*40+'\n')
    monkeypatch.setattr(ci, 'command', cmd)
    class Process:
        returncode = exit_code
        def poll(self): return self.returncode
    monkeypatch.setattr(ci.subprocess, 'Popen', lambda *a,**kw: Process())
    ci.run_pr(pr(), tmp_path)
    assert publications[0] == ('a'*40, 'pending')
    assert publications[-1] == ('a'*40, expected)
    data=json.loads(next((tmp_path/'runs').glob('*/result.json')).read_text())
    assert data['head']=='a'*40 and data['base']=='b'*40
    assert data['status']==expected and data['published']


def b09_pr():
    return {'number': 107, 'state': 'open', 'draft': True,
            'user': {'login': ci.OWNER},
            'head': {'sha': 'c'*40, 'repo': {'full_name': ci.REPO}},
            'base': {'sha': 'd'*40, 'ref': 'agent/codex/b10-archify-exit-20261128'}}


def b09_config():
    return {'enabled': True, 'pr': 107, 'head_sha': 'c'*40,
            'base_ref': 'agent/codex/b10-archify-exit-20261128', 'base_sha': 'd'*40}


def b09_info(engine_id='nested-engine', version='27.5.1', driver='cgroupfs', cgroup_version='2'):
    return SimpleNamespace(returncode=0,
                           stdout=f'{engine_id}|{version}|{driver}|{cgroup_version}\n', stderr='')


def b09_cgroup_snapshot():
    return {'self_cgroup': [{'hierarchy': '0', 'controllers': '', 'path': '/docker/job'}],
            'mounts': [{'root': '/', 'mountpoint': '/sys/fs/cgroup', 'options': 'rw'}],
            'controllers': ['cpu', 'memory', 'pids'], 'subtree_control': [],
            'type': 'domain', 'path_states': [
                {'path': '/sys/fs/cgroup', 'exists': True, 'type': 'domain',
                 'controllers': ['cpu', 'memory', 'pids'], 'subtree_control': ['+cpu', '+memory']},
                {'path': '/sys/fs/cgroup/docker', 'exists': True, 'type': 'domain',
                 'controllers': ['cpu', 'memory', 'pids'], 'subtree_control': []},
            ]}


def b09_exact_config_map():
    document = json.loads(ci.B09_PINNED_RUNNER_CONFIG.read_text())
    return {item['pr']: item for item in document['runs']}


def b09_exact_pr():
    pin = b09_exact_config_map()[ci.B09_TARGET_PR]
    return {'number': pin['pr'], 'state': 'open', 'draft': True,
            'user': {'login': ci.OWNER},
            'head': {'sha': pin['head_sha'], 'repo': {'full_name': ci.REPO}},
            'base': {'sha': pin['base_sha'], 'ref': pin['base_ref']}}


def b09_official_state(tmp_path):
    official = tmp_path / 'official-state'
    official.mkdir(mode=0o700)
    (official / 'worker.lock').touch(mode=0o600)
    return official


def b09_git_command_response(args, runner_sha, runner_tree):
    if args[:3] == ['git', 'rev-parse', 'HEAD']:
        return SimpleNamespace(returncode=0, stdout=runner_sha + '\n', stderr='')
    if args[:3] == ['git', 'rev-parse', 'HEAD^{tree}']:
        return SimpleNamespace(returncode=0, stdout=runner_tree + '\n', stderr='')
    if args[:3] == ['git', 'status', '--porcelain']:
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    return None


def test_b09_config_is_private_and_pins_exact_source(tmp_path):
    config_dir = tmp_path / 'config'
    config_dir.mkdir(mode=0o700)
    os.chmod(config_dir, 0o700)
    path = config_dir / 'b09.json'
    path.write_text(json.dumps({'schema_version': 1, 'runs': [b09_config()]}))
    os.chmod(path, 0o600)
    loaded = ci.load_b09_config(path)
    assert loaded == {107: b09_config()}
    assert ci.b09_candidate_matches(b09_pr(), loaded[107])
    for mutate in (
        lambda p: p['head'].update(sha='e'*40),
        lambda p: p['base'].update(sha='f'*40),
        lambda p: p['base'].update(ref='main'),
        lambda p: p['user'].update(login='other'),
        lambda p: p['head'].update(repo={'full_name': 'fork/repo'}),
        lambda p: p.update(state='closed'),
    ):
        candidate = b09_pr()
        mutate(candidate)
        assert not ci.b09_candidate_matches(candidate, loaded[107])
    os.chmod(path, 0o644)
    with pytest.raises(ValueError, match='mode 0600'):
        ci.load_b09_config(path)


def test_b09_missing_config_disables_opt_in(tmp_path):
    assert ci.load_b09_config(tmp_path / 'missing.json') == {}


def _b09_inspection(run_id):
    return {'Id': '1'*64, 'Name': f'/{run_id}',
            'Config': {'Labels': {'projectflow.local-ci': 'owned',
                                  'projectflow.local-ci.run': run_id}},
            'HostConfig': {'Binds': [], 'Mounts': [], 'NetworkMode': 'bridge'},
            'Mounts': []}


def test_b09_attestation_requires_real_run_label_engine_and_isolated_mounts():
    run_id = 'pf-ci-'+'a'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    result = ci.build_b09_attestation(
        b09_pr(), run_id=run_id, endpoint=endpoint,
        tested_commit='1'*40, tested_tree='2'*40, engine_id='nested-engine-123',
        inspection=_b09_inspection(run_id),
    )
    assert result['run_id'] == run_id and result['container_id'] == '1'*64
    assert result['docker_endpoint'] == endpoint
    for inspection in (
        {**_b09_inspection(run_id), 'Config': {'Labels': {'projectflow.local-ci': 'other'}}},
        {**_b09_inspection(run_id), 'HostConfig': {'Binds': ['/var/run/docker.sock:/var/run/docker.sock']}},
        {**_b09_inspection(run_id), 'Mounts': [{'Type': 'bind', 'Source': '/var/run/docker.sock'}]},
    ):
        with pytest.raises(ValueError):
            ci.build_b09_attestation(
                b09_pr(), run_id=run_id, endpoint=endpoint,
                tested_commit='1'*40, tested_tree='2'*40, engine_id='nested-engine-123',
                inspection=inspection,
            )
    with pytest.raises(ValueError, match='engine ID'):
        ci.build_b09_attestation(
            b09_pr(), run_id=run_id, endpoint=endpoint,
            tested_commit='1'*40, tested_tree='2'*40, engine_id='',
            inspection=_b09_inspection(run_id),
        )


def test_b09_launch_uses_private_socket_without_host_mounts_or_host_network():
    run_id = 'pf-ci-'+'b'*16
    args = ci.b09_container_args(run_id, 'sha256:image')
    assert '--privileged' in args  # unchanged trusted nested-Docker boundary
    assert '--network' not in args and not any('docker.sock:' in arg for arg in args)
    assert '--tmpfs' in args
    assert f'{ci.B09_SOCKET_ROOT}:rw,noexec,nosuid,nodev,size=16m,mode=700' in args
    assert f'DOCKER_HOST=unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock' in args
    with pytest.raises(ValueError):
        ci.b09_container_args('bad-id', 'sha256:image')


def test_b09_cleanup_removes_only_exact_owned_run_container(monkeypatch):
    run_id = 'pf-ci-'+'c'*16
    removed = []
    inspected = _b09_inspection(run_id)
    def command(args, **kwargs):
        if args[:2] == ['docker', 'inspect']:
            return SimpleNamespace(returncode=0, stdout=json.dumps([inspected]))
        if args[:3] == ['docker', 'rm', '-fv']:
            removed.append(args[-1])
            return SimpleNamespace(returncode=0, stdout='')
        raise AssertionError(f'unexpected command: {args}')
    monkeypatch.setattr(ci, 'command', command)
    ci.remove_b09_owned(run_id)
    assert removed == [run_id]
    removed.clear()
    inspected['Config']['Labels']['projectflow.local-ci.run'] = 'pf-ci-'+'d'*16
    with pytest.raises(RuntimeError, match='mismatched'):
        ci.remove_b09_owned(run_id)
    assert removed == []


def test_b09_cgroup_canary_uses_resource_limits_and_private_run_socket():
    run_id = 'pf-ci-'+'a'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'

    args = ci.b09_cgroup_canary_args(run_id, endpoint)

    assert args[:5] == ['docker', 'exec', run_id, 'docker', '--host']
    assert endpoint in args
    assert args[args.index('--network') + 1] == 'none'
    assert args[args.index('--cpus') + 1] == '0.5'
    assert args[args.index('--memory') + 1] == '128m'
    assert args[args.index('--pids-limit') + 1] == '32'
    assert args[args.index('--cap-drop') + 1] == 'ALL'
    assert args[args.index('--security-opt') + 1] == 'no-new-privileges'
    assert '--read-only' in args and '--rm' in args
    assert '/var/run/docker.sock' not in args


def test_b09_cgroup_canary_rejects_unowned_endpoint_before_docker(tmp_path):
    run_id = 'pf-ci-'+'a'*16
    calls = []
    with pytest.raises(ValueError, match='exact per-run Unix socket'):
        ci.run_b09_cgroup_canary(run_id, 'unix:///tmp/shared/docker.sock',
                                 'nested-engine', tmp_path,
                                 command_runner=lambda args, **kwargs: calls.append(args))
    assert calls == []


def test_b09_one_shot_refuses_active_publisher_lock_before_docker_or_api(tmp_path):
    official = b09_official_state(tmp_path)
    held = (official / 'worker.lock').open('r+')
    import fcntl
    fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    calls = []
    with pytest.raises(RuntimeError, match='another local CI'):
        ci.run_b09_once(
            config_path=tmp_path / 'private-config.json', state_root=tmp_path / 'one-shot',
            runner_sha='a'*40, official_state=official,
            command_runner=lambda args, **kwargs: calls.append(args),
            api_get=lambda path: pytest.fail('must not read GitHub while publisher lock is held'),
            run=lambda *args, **kwargs: pytest.fail('must not run B09 while publisher lock is held'),
            config_loader=lambda _: b09_exact_config_map())
    held.close()
    assert calls == []


def test_b09_one_shot_refuses_wrong_runner_source_before_build_or_pr_lookup(tmp_path):
    official = b09_official_state(tmp_path)
    calls = []

    def command_runner(args, **kwargs):
        calls.append(args)
        if args[:3] == ['git', 'rev-parse', 'HEAD']:
            return SimpleNamespace(returncode=0, stdout='b'*40+'\n', stderr='')
        if args[:3] == ['git', 'status', '--porcelain']:
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        raise AssertionError(f'unexpected command before source validation: {args}')

    with pytest.raises(ValueError, match='exact source SHA'):
        ci.run_b09_once(
            config_path=tmp_path / 'private-config.json', state_root=tmp_path / 'one-shot',
            runner_sha='a'*40, official_state=official, command_runner=command_runner,
            api_get=lambda path: pytest.fail('wrong runner source must be rejected before PR lookup'),
            run=lambda *args, **kwargs: pytest.fail('wrong runner source must not run'),
            config_loader=lambda _: b09_exact_config_map())
    assert not any(args[0] == 'docker' for args in calls)


def test_b09_one_shot_refuses_stale_pr_pin_before_building_image(tmp_path):
    official = b09_official_state(tmp_path)
    calls = []
    runner_sha, runner_tree = 'a'*40, 'b'*40

    def command_runner(args, **kwargs):
        calls.append(args)
        response = b09_git_command_response(args, runner_sha, runner_tree)
        return response or SimpleNamespace(returncode=1, stdout='', stderr='not found')

    stale = b09_exact_pr()
    stale['head']['sha'] = 'c'*40
    with pytest.raises(ValueError, match='exact reviewed head/base pin'):
        ci.run_b09_once(
            config_path=tmp_path / 'private-config.json', state_root=tmp_path / 'one-shot',
            runner_sha=runner_sha, official_state=official, command_runner=command_runner,
            api_get=lambda path: stale, run=lambda *args, **kwargs: pytest.fail('stale pin ran'),
            config_loader=lambda _: b09_exact_config_map())
    assert not any(args[0] == 'docker' for args in calls)


def test_b09_one_shot_builds_distinct_image_and_never_publishes_status(tmp_path, monkeypatch):
    official = b09_official_state(tmp_path)
    state_root = tmp_path / 'one-shot'
    runner_sha, runner_tree = 'a'*40, 'b'*40
    calls = []
    run_calls = []
    monkeypatch.setattr(ci, 'status', lambda *args, **kwargs: pytest.fail('B09 one-shot published CI status'))

    def command_runner(args, **kwargs):
        calls.append((args, kwargs))
        git_result = b09_git_command_response(args, runner_sha, runner_tree)
        if git_result:
            return git_result
        if args[:3] == ['docker', 'image', 'inspect'] and '--format' not in args:
            return SimpleNamespace(returncode=1, stdout='',
                                   stderr='Error: No such image: projectflow-local-ci')
        if args[:3] == ['docker', 'image', 'inspect'] and args[-1] == '{{json .RepoTags}}':
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps([run_calls[0][3]]) + '\n', stderr='')
        if args[:2] == ['docker', 'build']:
            assert args[args.index('--label') + 1] == (
                f'io.projectflow.local-ci.qualifier-source={runner_sha}')
            context = Path(args[-1])
            assert context.is_relative_to(state_root)
            assert sorted(path.name for path in context.iterdir()) == [
                'Dockerfile', 'b09-dind-entrypoint.sh']
            return SimpleNamespace(returncode=0, stdout='built', stderr='')
        if args[:3] == ['docker', 'image', 'inspect']:
            return SimpleNamespace(returncode=0,
                                   stdout='sha256:'+'d'*64+'|'+runner_sha+'\n', stderr='')
        if args[:3] == ['docker', 'image', 'rm']:
            return SimpleNamespace(returncode=0, stdout='removed', stderr='')
        raise AssertionError(f'unexpected one-shot command: {args}')

    def fake_run(pr, state, *, b09_config, image_ref, runner_source):
        run_calls.append((pr, state, b09_config, image_ref, runner_source))
        assert state.is_relative_to(state_root)
        assert stat.S_IMODE(state.stat().st_mode) == 0o700
        return {'status': 'success'}

    result = ci.run_b09_once(
        config_path=tmp_path / 'private-config.json', state_root=state_root,
        runner_sha=runner_sha, official_state=official, command_runner=command_runner,
        api_get=lambda path: b09_exact_pr(), run=fake_run,
        config_loader=lambda _: b09_exact_config_map())

    assert result == 0
    assert len(run_calls) == 1
    assert run_calls[0][3] == f'projectflow-local-ci:b09-once-{runner_sha[:12]}'
    assert run_calls[0][4] == {'commit': runner_sha, 'tree': runner_tree,
                               'image_id': 'sha256:'+'d'*64,
                               'image_ref': run_calls[0][3]}
    assert any(args[:2] == ['docker', 'build'] for args, _ in calls)
    assert ['docker', 'image', 'rm', run_calls[0][3]] in [args for args, _ in calls]
    receipt = json.loads((run_calls[0][1] / 'qualification.json').read_text())
    assert receipt['status'] == 'success'
    assert receipt['image_cleanup']['status'] == 'removed_exact_tag'
    assert not any('status' in args and args[:2] == ['gh', 'api'] for args, _ in calls)


@pytest.mark.parametrize('bad_identity', ['source_label', 'extra_tag', 'cleanup_timeout'])
def test_b09_one_shot_fails_closed_on_image_identity_or_cleanup(tmp_path, bad_identity):
    official = b09_official_state(tmp_path)
    state_root = tmp_path / 'one-shot'
    runner_sha, runner_tree = 'a'*40, 'b'*40

    def command_runner(args, **kwargs):
        git_result = b09_git_command_response(args, runner_sha, runner_tree)
        if git_result:
            return git_result
        if args[:3] == ['docker', 'image', 'inspect'] and '--format' not in args:
            return SimpleNamespace(returncode=1, stdout='',
                                   stderr='Error: No such image: projectflow-local-ci')
        if args[:2] == ['docker', 'build']:
            return SimpleNamespace(returncode=0, stdout='built', stderr='')
        if args[:3] == ['docker', 'image', 'inspect'] and args[-1] == '{{json .RepoTags}}':
            tags = [f'projectflow-local-ci:b09-once-{runner_sha[:12]}']
            if bad_identity == 'extra_tag':
                tags.append('foreign:tag')
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps(tags) + '\n', stderr='')
        if args[:3] == ['docker', 'image', 'inspect']:
            label = 'c'*40 if bad_identity == 'source_label' else runner_sha
            return SimpleNamespace(returncode=0,
                                   stdout='sha256:'+'d'*64+'|'+label+'\n', stderr='')
        if args[:3] == ['docker', 'image', 'rm']:
            if bad_identity == 'cleanup_timeout':
                raise subprocess.TimeoutExpired(args, 30)
            pytest.fail('must not remove an image whose source label mismatches')
        raise AssertionError(f'unexpected command: {args}')

    result = ci.run_b09_once(
        config_path=tmp_path / 'private-config.json', state_root=state_root,
        runner_sha=runner_sha, official_state=official, command_runner=command_runner,
        api_get=lambda path: b09_exact_pr(),
        run=((lambda *args, **kwargs: {'status': 'success'})
             if bad_identity in ('extra_tag', 'cleanup_timeout')
             else (lambda *args, **kwargs: pytest.fail(
                 'unverified source image must not execute'))),
        config_loader=lambda _: b09_exact_config_map())

    assert result == 1
    receipts = list(state_root.glob('b09-pr-107-*/qualification.json'))
    assert len(receipts) == 1
    receipt = json.loads(receipts[0].read_text())
    assert receipt['status'] == 'failure'
    if bad_identity == 'cleanup_timeout':
        assert receipt['runner_status'] == 'success'
        assert receipt['image_cleanup']['status'] == 'cleanup_timeout'
    else:
        assert receipt['image_cleanup']['status'] == 'identity_unverified'


def test_b09_one_shot_refuses_build_when_image_absence_is_unverified(tmp_path):
    official = b09_official_state(tmp_path)
    state_root = tmp_path / 'one-shot'
    runner_sha, runner_tree = 'a'*40, 'b'*40
    commands = []

    def command_runner(args, **kwargs):
        commands.append(args)
        git_result = b09_git_command_response(args, runner_sha, runner_tree)
        if git_result:
            return git_result
        if args[:3] == ['docker', 'image', 'inspect']:
            return SimpleNamespace(returncode=1, stdout='', stderr='Cannot connect to daemon')
        raise AssertionError(f'build/test must not run after inconclusive image inspect: {args}')

    result = ci.run_b09_once(
        config_path=tmp_path / 'private-config.json', state_root=state_root,
        runner_sha=runner_sha, official_state=official, command_runner=command_runner,
        api_get=lambda path: b09_exact_pr(),
        run=lambda *args, **kwargs: pytest.fail('inconclusive Docker preflight must not run'),
        config_loader=lambda _: b09_exact_config_map())

    assert result == 1
    assert not any(args[:2] == ['docker', 'build'] for args in commands)
    receipts = list(state_root.glob('b09-pr-107-*/qualification.json'))
    assert len(receipts) == 1
    receipt = json.loads(receipts[0].read_text())
    assert receipt['reason'] == 'source_image_absence_unverified'
    assert receipt['image_cleanup']['status'] == 'not_attempted'


def test_b09_one_shot_records_build_failure_and_cleans_verified_partial_image(tmp_path):
    official = b09_official_state(tmp_path)
    state_root = tmp_path / 'one-shot'
    runner_sha, runner_tree = 'a'*40, 'b'*40
    image_ref = f'projectflow-local-ci:b09-once-{runner_sha[:12]}'
    calls = []

    def command_runner(args, **kwargs):
        calls.append(args)
        git_result = b09_git_command_response(args, runner_sha, runner_tree)
        if git_result:
            return git_result
        if args[:3] == ['docker', 'image', 'inspect'] and '--format' not in args:
            return SimpleNamespace(returncode=1, stdout='',
                                   stderr='Error: No such image: projectflow-local-ci')
        if args[:2] == ['docker', 'build']:
            assert args[args.index('--label') + 1] == (
                f'io.projectflow.local-ci.qualifier-source={runner_sha}')
            raise subprocess.CalledProcessError(1, args)
        if args[:3] == ['docker', 'image', 'inspect'] and args[-1] == '{{json .RepoTags}}':
            return SimpleNamespace(returncode=0, stdout=json.dumps([image_ref]), stderr='')
        if args[:3] == ['docker', 'image', 'inspect']:
            return SimpleNamespace(returncode=0,
                                   stdout='sha256:'+'d'*64+'|'+runner_sha+'\n', stderr='')
        if args[:3] == ['docker', 'image', 'rm']:
            return SimpleNamespace(returncode=0, stdout='removed', stderr='')
        raise AssertionError(f'unexpected command: {args}')

    result = ci.run_b09_once(
        config_path=tmp_path / 'private-config.json', state_root=state_root,
        runner_sha=runner_sha, official_state=official, command_runner=command_runner,
        api_get=lambda path: b09_exact_pr(),
        run=lambda *args, **kwargs: pytest.fail('failed image build must not run the guest'),
        config_loader=lambda _: b09_exact_config_map())

    assert result == 1
    receipts = list(state_root.glob('b09-pr-107-*/qualification.json'))
    assert len(receipts) == 1
    receipt = json.loads(receipts[0].read_text())
    assert receipt['status'] == 'failure'
    assert receipt['reason'] == 'source_image_build_failed'
    assert receipt['image_cleanup']['status'] == 'removed_exact_tag'
    assert ['docker', 'image', 'rm', image_ref] in calls


def test_b09_cgroup_canary_refuses_changed_engine_before_mutating_it(tmp_path):
    run_id = 'pf-ci-'+'1'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    calls = []

    def command_runner(args, **kwargs):
        calls.append(args)
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('other-engine')
        if 'inspect' in args:
            return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: canary')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'expected-engine', tmp_path, command_runner=command_runner)

    assert receipt['status'] == 'failed'
    assert receipt['engine_info']['status'] == 'mismatch'
    assert receipt['cleanup'] == 'engine_identity_unverified'
    assert not any('pull' in args or 'run' in args or 'rm' in args for args in calls)
    assert (tmp_path / 'b09-cgroup-canary.json').is_file()


def test_b09_cgroup_canary_writes_failure_receipt_when_cleanup_probe_times_out(tmp_path):
    run_id = 'pf-ci-'+'2'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    calls = []

    def command_runner(args, **kwargs):
        calls.append(args)
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('expected-engine')
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + '2'*64 + '\n', stderr='')
        if 'run' in args:
            return SimpleNamespace(returncode=125, stdout='', stderr='cgroup v2 invalid state')
        if 'python3' in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps(b09_cgroup_snapshot()), stderr='')
        if 'inspect' in args:
            raise subprocess.TimeoutExpired(args, 10)
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'expected-engine', tmp_path, command_runner=command_runner)

    assert receipt['status'] == 'failed' and receipt['cleanup'] == 'cleanup_timeout'
    assert receipt['exit_code'] == 125
    assert (tmp_path / 'b09-cgroup-canary.json').is_file()
    assert '<failure' in (tmp_path / 'b09-cgroup-canary.xml').read_text()
    assert not any('rm' in args for args in calls)


def test_b09_cgroup_canary_missing_resource_cap_fields_fails_closed(tmp_path):
    run_id = 'pf-ci-'+'3'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'

    def command_runner(args, **kwargs):
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('expected-engine')
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + '3'*64 + '\n', stderr='')
        if 'run' in args:
            return SimpleNamespace(returncode=0, stdout='{}', stderr='')
        if 'inspect' in args:
            return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: canary')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'expected-engine', tmp_path, command_runner=command_runner)

    assert receipt['status'] == 'failed' and receipt['exit_code'] == 1
    assert receipt['observed'] is None
    assert 'expected cgroup-v2 limits' in (tmp_path / 'b09-cgroup-canary.log').read_text()


def test_b09_cgroup_canary_rechecks_engine_before_removing_owned_id(tmp_path):
    run_id = 'pf-ci-'+'4'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    calls = []
    info_count = 0

    def command_runner(args, **kwargs):
        nonlocal info_count
        calls.append(args)
        if ci.B09_DAEMON_INFO_FORMAT in args:
            info_count += 1
            return b09_info('expected-engine' if info_count < 3 else 'changed-engine')
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + '4'*64 + '\n', stderr='')
        if 'run' in args:
            return SimpleNamespace(returncode=1, stdout='', stderr='synthetic canary failure')
        if 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps([{
                'Name': '/pf-ci-canary-' + run_id.removeprefix('pf-ci-'), 'Id': '5'*64,
                'Config': {'Labels': {
                    'projectflow.local-ci.canary': 'owned',
                    'projectflow.local-ci.parent-run': run_id,
                }},
            }]), stderr='')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'expected-engine', tmp_path, command_runner=command_runner)

    assert receipt['status'] == 'failed'
    assert receipt['cleanup'] == 'engine_identity_unverified'
    assert info_count == 3
    assert not any('rm' in args for args in calls)
    assert (tmp_path / 'b09-cgroup-canary.json').is_file()
    assert '<failure' in (tmp_path / 'b09-cgroup-canary.xml').read_text()


def test_b09_cgroup_canary_records_exit_junit_and_exact_cleanup(tmp_path):
    run_id = 'pf-ci-'+'a'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    calls = []
    payload = json.dumps({'cgroup_version': 2, 'controllers': ['cpu', 'memory', 'pids'],
                          'cpu_max': '50000 100000', 'memory_max': 134217728,
                          'pids_max': 32, 'cap_eff': '0000000000000000',
                          'no_new_privs': 1, 'interfaces': ['lo']})

    def command_runner(args, **kwargs):
        calls.append(args)
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + 'a'*64 + '\n', stderr='')
        if 'run' in args:
            return SimpleNamespace(returncode=0, stdout=payload, stderr='')
        if 'inspect' in args:
            return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: canary')
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('nested-engine')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'nested-engine', tmp_path, command_runner=command_runner)

    assert receipt['exit_code'] == 0 and receipt['cleanup'] == 'verified_absent'
    assert receipt['engine_id'] == 'nested-engine'
    assert receipt['image_id'] == 'sha256:' + 'a'*64
    assert json.loads((tmp_path / 'b09-cgroup-canary.json').read_text())['status'] == 'passed'
    assert '<testsuite' in (tmp_path / 'b09-cgroup-canary.xml').read_text()
    assert any('run' in args and '--network' in args for args in calls)
    assert not any('rm' in args for args in calls)


def test_b09_cgroup_canary_preserves_exit_125_and_verified_cleanup(tmp_path):
    run_id = 'pf-ci-'+'b'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    calls = []

    def command_runner(args, **kwargs):
        calls.append(args)
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + 'b'*64 + '\n', stderr='')
        if 'run' in args:
            return SimpleNamespace(returncode=125, stdout='', stderr='cgroup v2 invalid state')
        if args[:3] == ['docker', 'exec', run_id] and 'python3' in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps({
                'self_cgroup': [{'hierarchy': '0', 'controllers': '', 'path': '/docker/job'}],
                'mounts': [{'root': '/', 'mountpoint': '/sys/fs/cgroup', 'options': 'rw'}],
                'controllers': ['cpu', 'memory', 'pids'],
                'subtree_control': [], 'type': 'domain',
                'path_states': b09_cgroup_snapshot()['path_states'],
            }), stderr='')
        if 'inspect' in args:
            return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: canary')
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('nested-engine')
        if '{{.ID}}' in args:
            return SimpleNamespace(returncode=0, stdout='nested-engine\n', stderr='')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'nested-engine', tmp_path, command_runner=command_runner)

    assert receipt['exit_code'] == 125 and receipt['cleanup'] == 'verified_absent'
    assert receipt['status'] == 'failed'
    assert 'cgroup v2 invalid state' in (tmp_path / 'b09-cgroup-canary.log').read_text()
    assert receipt['outer_cgroup']['status'] == 'captured'
    assert receipt['outer_cgroup']['snapshot']['path_states'][1]['path'] == '/sys/fs/cgroup/docker'
    assert receipt['engine_info'] == {
        'engine_id': 'nested-engine', 'server_version': '27.5.1',
        'cgroup_driver': 'cgroupfs', 'cgroup_version': '2', 'status': 'verified'}
    assert receipt['outer_cgroup']['sha256']
    assert [args for args in calls if 'python3' in args] == [
        ['docker', 'exec', run_id, 'python3', '-c', ci.B09_OUTER_CGROUP_SCRIPT]]
    assert not any('rm' in args for args in calls)
    assert '<failure' in (tmp_path / 'b09-cgroup-canary.xml').read_text()


def test_b09_outer_cgroup_diagnostic_fails_closed_without_copying_command_output():
    calls = []
    def command_runner(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout='not-json token=private',
                               stderr='private stderr')

    result = ci.b09_outer_cgroup_diagnostic('pf-ci-'+'f'*16, command_runner=command_runner)

    assert result == {'status': 'unavailable', 'reason': 'read_or_parse_failed'}
    assert calls[0][0][:4] == ['docker', 'exec', 'pf-ci-'+'f'*16, 'python3']
    assert calls[0][1] == {'check': False, 'timeout': 5}
    with pytest.raises(ValueError, match='invalid B09 diagnostic run identity'):
        ci.b09_outer_cgroup_diagnostic('foreign-run', command_runner=command_runner)
    assert len(calls) == 1


def test_b09_cgroup_canary_classifies_timeout_and_records_junit(tmp_path):
    run_id = 'pf-ci-'+'e'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    def command_runner(args, **kwargs):
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + 'e'*64 + '\n', stderr='')
        if 'run' in args:
            raise subprocess.TimeoutExpired(args, 60, stderr='probe hung')
        if 'inspect' in args:
            return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: canary')
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('nested-engine')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'nested-engine', tmp_path, command_runner=command_runner)

    assert receipt['exit_code'] == 124 and receipt['status'] == 'failed'
    assert receipt['cleanup'] == 'verified_absent'
    assert 'exceeded 60 seconds' in (tmp_path / 'b09-cgroup-canary.log').read_text()
    assert '<failure' in (tmp_path / 'b09-cgroup-canary.xml').read_text()


def test_b09_cgroup_canary_never_removes_resource_with_mismatched_owner_labels(tmp_path):
    run_id = 'pf-ci-'+'c'*16
    endpoint = f'unix://{ci.B09_SOCKET_ROOT}/{run_id}/docker.sock'
    calls = []
    foreign = {'Id': '1'*64, 'Name': '/foreign-canary',
               'Config': {'Labels': {'projectflow.local-ci.canary': 'owned',
                                     'projectflow.local-ci.parent-run': 'pf-ci-'+'d'*16}}}

    def command_runner(args, **kwargs):
        calls.append(args)
        if 'image' in args and 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout='sha256:' + 'c'*64 + '\n', stderr='')
        if 'run' in args:
            return SimpleNamespace(returncode=0, stdout='{}', stderr='')
        if 'inspect' in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps([foreign]), stderr='')
        if ci.B09_DAEMON_INFO_FORMAT in args:
            return b09_info('nested-engine')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    receipt = ci.run_b09_cgroup_canary(
        run_id, endpoint, 'nested-engine', tmp_path, command_runner=command_runner)

    assert receipt['status'] == 'failed' and receipt['cleanup'] == 'ownership_mismatch'
    assert not any('rm' in args for args in calls)


def test_b09_receipt_must_match_exact_source_exits_and_junit(tmp_path):
    junit = tmp_path / 'full-suite.xml'
    junit.write_text('<testsuite tests="2"><testcase/><testcase/></testsuite>')
    test_log = tmp_path / 'full-suite.log'; test_log.write_text('suite output')
    preflight_log = tmp_path / 'preflight.log'; preflight_log.write_text('preflight output')
    receipt = {'status': 'passed', 'exit_code': 0, 'test_exit_code': 0,
               'preflight_exit_code': 0, 'pr': 107, 'pr_head_sha': 'c'*40,
               'base_sha': 'd'*40, 'tested_commit': '1'*40, 'tested_tree': '2'*40,
               'junit_sha256': hashlib.sha256(junit.read_bytes()).hexdigest(),
               'test_log_sha256': hashlib.sha256(test_log.read_bytes()).hexdigest(),
               'preflight_log_sha256': hashlib.sha256(preflight_log.read_bytes()).hexdigest(),
               'junit': {'tests': 2, 'failures': 0, 'errors': 0, 'skipped': 0}}
    path = tmp_path / 'receipt.json'
    path.write_text(json.dumps(receipt))
    verified = ci.validate_b09_receipt(path, junit_path=junit, test_log_path=test_log,
                                       preflight_log_path=preflight_log, pr=107, head='c'*40,
                                       base='d'*40, tested_commit='1'*40, tested_tree='2'*40)
    assert verified['status'] == 'passed'
    for change in (
        {'exit_code': 2}, {'status': 'failed'}, {'pr_head_sha': 'e'*40},
        {'tested_tree': '3'*40}, {'junit': {'tests': 2, 'failures': 0, 'errors': 0, 'skipped': 1}},
    ):
        path.write_text(json.dumps({**receipt, **change}))
        with pytest.raises(ValueError):
            ci.validate_b09_receipt(path, junit_path=junit, test_log_path=test_log,
                                    preflight_log_path=preflight_log, pr=107, head='c'*40,
                                    base='d'*40, tested_commit='1'*40, tested_tree='2'*40)


def test_b09_receipt_missing_or_junit_checksum_mismatch_fails_closed(tmp_path):
    junit = tmp_path / 'full-suite.xml'
    junit.write_text('<testsuite><testcase/></testsuite>')
    test_log = tmp_path / 'full-suite.log'; test_log.write_text('suite output')
    preflight_log = tmp_path / 'preflight.log'; preflight_log.write_text('preflight output')
    receipt = {'status': 'passed', 'exit_code': 0, 'test_exit_code': 0,
               'preflight_exit_code': 0, 'pr': 107, 'pr_head_sha': 'c'*40,
               'base_sha': 'd'*40, 'tested_commit': '1'*40, 'tested_tree': '2'*40,
               'junit_sha256': '0'*64,
               'test_log_sha256': hashlib.sha256(test_log.read_bytes()).hexdigest(),
               'preflight_log_sha256': hashlib.sha256(preflight_log.read_bytes()).hexdigest(),
               'junit': {'tests': 1, 'failures': 0, 'errors': 0, 'skipped': 0}}
    path = tmp_path / 'receipt.json'
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='JUnit'):
        ci.validate_b09_receipt(path, junit_path=junit, test_log_path=test_log,
                                preflight_log_path=preflight_log, pr=107, head='c'*40,
                                base='d'*40, tested_commit='1'*40, tested_tree='2'*40)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        ci.validate_b09_receipt(path, junit_path=junit, test_log_path=test_log,
                                preflight_log_path=preflight_log, pr=107, head='c'*40,
                                base='d'*40, tested_commit='1'*40, tested_tree='2'*40)


def test_b09_controller_runs_full_guest_with_real_identity_contract_and_no_status(monkeypatch, tmp_path):
    pr = b09_pr()
    config = b09_config()
    tested_commit, tested_tree = '1'*40, '2'*40
    status_calls = []
    guest_calls = []
    run_id_box = {}
    monkeypatch.setattr(ci, 'current_b09', lambda *_: True)
    monkeypatch.setattr(ci, 'status', lambda *args: status_calls.append(args))

    def command(args, **kwargs):
        if args[:2] == ['git', 'clone']:
            Path(args[-1]).mkdir()
        if args[:2] == ['git', 'rev-parse']:
            return SimpleNamespace(returncode=0, stdout=(tested_tree if args[-1] == 'HEAD^{tree}' else tested_commit) + '\n')
        if args[:3] == ['docker', 'image', 'inspect']:
            return SimpleNamespace(returncode=0, stdout='sha256:image\n')
        if args[:2] == ['docker', 'run']:
            run_id_box['name'] = args[args.index('--name') + 1]
        if args[:2] == ['docker', 'inspect']:
            return SimpleNamespace(returncode=0, stdout=json.dumps([_b09_inspection(run_id_box['name'])]))
        if args[:2] == ['docker', 'exec']:
            if 'pull' in args:
                return SimpleNamespace(returncode=0, stdout='', stderr='')
            if 'image' in args and 'inspect' in args:
                return SimpleNamespace(returncode=0, stdout='sha256:'+'d'*64+'\n', stderr='')
            if 'run' in args:
                payload = json.dumps({
                    'cgroup_version': 2, 'controllers': ['cpu', 'memory', 'pids'],
                    'cpu_max': '50000 100000', 'memory_max': 134217728,
                    'pids_max': 32, 'cap_eff': '0000000000000000',
                    'no_new_privs': 1, 'interfaces': ['lo'],
                })
                return SimpleNamespace(returncode=0, stdout=payload, stderr='')
            if 'inspect' in args:
                return SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: canary')
            if 'stat' in args:
                target = args[-1]
                if target.endswith('docker.sock'):
                    value = 'socket 600 0'
                elif target.endswith('runner-attestation.json'):
                    value = 'regular file 400 0'
                else:
                    value = 'directory 700 0'
                return SimpleNamespace(returncode=0, stdout=value+'\n')
            if 'which' in args:
                return SimpleNamespace(returncode=0, stdout='/usr/bin/docker\n')
            if ci.B09_DAEMON_INFO_FORMAT in args:
                return b09_info('engine-id-actual')
            if 'info' in args:
                return SimpleNamespace(returncode=0, stdout='engine-id-actual\n')
        if args[:2] == ['docker', 'cp'] and args[2].endswith(':/work/evidence/.'):
            folder = Path(args[-1])
            name = run_id_box['name']
            evidence = folder / 'b09-full' / name
            evidence.mkdir(parents=True, exist_ok=True)
            junit = evidence / 'full-suite.xml'
            test_log = evidence / 'full-suite.log'
            preflight_log = evidence / 'preflight.log'
            junit.write_text('<testsuite tests="1"><testcase/></testsuite>')
            test_log.write_text('actual test output captured by mock')
            preflight_log.write_text('actual preflight output captured by mock')
            receipt = {'status': 'passed', 'exit_code': 0, 'test_exit_code': 0,
                       'preflight_exit_code': 0, 'pr': 107, 'pr_head_sha': pr['head']['sha'],
                       'base_sha': pr['base']['sha'], 'tested_commit': tested_commit,
                       'tested_tree': tested_tree,
                       'junit_sha256': hashlib.sha256(junit.read_bytes()).hexdigest(),
                       'test_log_sha256': hashlib.sha256(test_log.read_bytes()).hexdigest(),
                       'preflight_log_sha256': hashlib.sha256(preflight_log.read_bytes()).hexdigest(),
                       'junit': {'tests': 1, 'failures': 0, 'errors': 0, 'skipped': 0}}
            (evidence / 'full-test-result.json').write_text(json.dumps(receipt))
        return SimpleNamespace(returncode=0, stdout='')

    class Process:
        returncode = 0
        def __init__(self, args, **kwargs):
            guest_calls.append(args)
        def poll(self):
            return self.returncode

    monkeypatch.setattr(ci, 'command', command)
    monkeypatch.setattr(ci.subprocess, 'Popen', Process)
    ci.run_pr(pr, tmp_path, b09_config=config)
    result_path = next((tmp_path / 'runs').glob('b09-pr-*/result.json'))
    result = json.loads(result_path.read_text())
    assert result['status'] == 'success' and result['guest_exit_code'] == 0
    assert result['head'] == pr['head']['sha'] and result['base'] == pr['base']['sha']
    assert result['tested_commit'] == tested_commit and result['tested_tree'] == tested_tree
    assert result['docker_engine_id'] == 'engine-id-actual'
    assert result['b09_receipt']['status'] == 'passed'
    assert status_calls == []  # B09 does not publish or replace local-ci/verify.
    assert len(guest_calls) == 1
    for expected in ('PROJECTFLOW_LOCAL_CI_B09_FULL=1',
                     f'PROJECTFLOW_LOCAL_CI_RUN_ID={result["container"]}',
                     f'DOCKER_HOST=unix://{ci.B09_SOCKET_ROOT}/{result["container"]}/docker.sock'):
        assert expected in guest_calls[0]
