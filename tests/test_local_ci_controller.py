"""Safety and evidence contracts for the host-side local CI controller."""
import importlib.util
import hashlib
import json
import os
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
