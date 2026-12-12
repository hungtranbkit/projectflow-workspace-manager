from __future__ import annotations
import os
import shutil
import subprocess
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from test_support.docker_test_safety import (
    cleanup_registered_sandboxes,
    load_verified_docker_test_owner,
    register_test_sandbox,
    verify_exact_compose_project_resources,
)
from app.services.cleanup_worker import CleanupWorker
from tests.pfs_test_helpers import cleanup_test_cleanup_worker, cleanup_test_client


def native_acceptance_block_reason(opt_in: str | None, cli_path: str | None) -> str | None:
    """Return why real-provider acceptance is not authorized/available.

    This is a preflight predicate only. It never executes or substitutes a
    provider; the collection hook below supplies the real PATH lookup.
    """
    if opt_in != "1":
        return "set PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE=1 to authorize provider use"
    if not cli_path:
        return "the genuine claude CLI was not found on PATH"
    return None


def pytest_collection_finish(session):
    """Block direct native test runs before fixtures can invoke a provider."""
    config = session.config
    if config.option.collectonly:
        return  # collection is the explicit, safe way to inventory the lane
    # pytest's mark plugin applies `-m` selection in collection_modifyitems;
    # session.items here contains only tests that can actually execute.
    if not any(item.get_closest_marker("native_acceptance") for item in session.items):
        return

    reason = native_acceptance_block_reason(
        os.environ.get("PROJECTFLOW_ALLOW_NATIVE_ACCEPTANCE"),
        shutil.which("claude"),
    )
    if reason:
        raise pytest.UsageError(f"BLOCKED native acceptance: {reason}; no test fixture was run")

_TEST_CLEANUP_WORKERS = []
_cleanup_worker_start = CleanupWorker.start

def _track_test_cleanup_worker_start(worker):
    _TEST_CLEANUP_WORKERS.append(worker)
    return _cleanup_worker_start(worker)

CleanupWorker.start = _track_test_cleanup_worker_start

@pytest.fixture(autouse=True)
def _cleanup_test_app_workers():
    """Join only CleanupWorkers started while this test is running."""
    start = len(_TEST_CLEANUP_WORKERS)
    yield
    workers = _TEST_CLEANUP_WORKERS[start:]
    del _TEST_CLEANUP_WORKERS[start:]
    seen = set()
    for worker in reversed(workers):
        if id(worker) not in seen:
            seen.add(id(worker))
            cleanup_test_cleanup_worker(worker)

def run(path, *args): return subprocess.run(list(args),cwd=path,text=True,capture_output=True,check=True)

@pytest.fixture
def git_repo(tmp_path):
    root=tmp_path/"root"; repo=root/"demo"; repo.mkdir(parents=True)
    run(repo,"git","init","-b","main"); run(repo,"git","config","user.email","test@example.invalid"); run(repo,"git","config","user.name","Test")
    (repo/"README.md").write_text("base\n"); (repo/"PROJECT.yaml").write_text("schema_version: 1\nproject: {code: demo}\nsource: {root: .}\ncommands:\n  preflight: {command: 'true'}\n  test: {command: 'true'}\nci: {required: [preflight, test]}\n")
    run(repo,"git","add","."); run(repo,"git","commit","-m","base")
    return root,repo

def build_client(settings):
    """Shared TestClient factory -- ALWAYS use this (never a bare
    `TestClient(create_app(settings))`) so every test, including ones
    that build a second/third app instance to simulate a process
    restart, gets the same synchronous-spawn override below.
    Button-state-ux: SandboxManager.provision/reset_data/cleanup run
    their real docker work via self.spawn (a real background thread in
    production, so a browser request never blocks on `docker compose
    up/down`). Tests override it to run synchronously inline -- every
    existing assertion made right after calling one of these methods
    still sees the already-finished real result; docker itself is
    still 100% real either way, only the thread scheduling differs."""
    c=TestClient(create_app(settings))
    c.app.state.sandboxes.spawn=lambda fn,args=():fn(*args)
    c.app.state.deployer.spawn=lambda fn,args=():fn(*args)
    return c

@pytest.fixture
def client(git_repo,tmp_path):
    root,_=git_repo
    # configured_state_dir is test-isolated (tmp_path), not the real host
    # ~/.local/state/projectflow-workspace-manager/ -- sandbox env files
    # must never leak into (or be polluted by) a real user's state dir.
    settings=Settings(root,"127.0.0.1",8765,tmp_path/"test.db",30,configured_state_dir=tmp_path/"state")
    test_client = build_client(settings)
    try:
        yield test_client
    finally:
        cleanup_test_client(test_client)

def make_repo(root, name, project_yaml_extra=""):
    """A disposable git repo with a minimal but real PROJECT.yaml -- shared
    helper for sandbox/cross-repo tests that need more than one repo."""
    repo=root/name; repo.mkdir(parents=True)
    run(repo,"git","init","-b","main"); run(repo,"git","config","user.email","test@example.invalid"); run(repo,"git","config","user.name","Test")
    (repo/"README.md").write_text("base\n")
    (repo/"PROJECT.yaml").write_text(
        "schema_version: 1\nproject: {code: "+name+"}\nsource: {root: .}\n"
        "commands:\n  preflight: {command: 'true'}\n  test: {command: 'true'}\nci: {required: [preflight, test]}\n"
        +project_yaml_extra
    )
    run(repo,"git","add","."); run(repo,"git","commit","-m","base")
    return repo

NGINX_SANDBOX_CONTRACT = """
sandbox:
  compose_file: compose.yml
  default_profile: backend
  profiles:
    backend:
      services: [app]
  ports:
    app:
      container: 80
      range: {lo}-{hi}
  health:
    app:
      path: /
  outputs:
    backend_url:
      service: app
"""

NGINX_COMPOSE = """
services:
  app:
    image: nginx:1.28-alpine
    ports:
      - "${WM_PORT_APP}:80"
"""

@pytest.fixture
def sandboxable_repo_factory(tmp_path):
    """Creates a repo with a real, runnable sandbox: contract (nginx:alpine,
    already present locally in this environment -- no network pull) so
    sandbox tests exercise the actual docker compose pipeline, not a mock."""
    counter = {"n": 0}
    def make(root, name, port_range=(21000, 21099)):
        counter["n"] += 1
        lo, hi = port_range
        repo = make_repo(root, name, NGINX_SANDBOX_CONTRACT.format(lo=lo, hi=hi))
        (repo/"compose.yml").write_text(NGINX_COMPOSE)
        run(repo,"git","add","."); run(repo,"git","commit","-m","sandbox contract")
        return repo
    return make

@pytest.fixture(scope="session", autouse=True)
def _docker_sandbox_safety_net():
    """Clean only sandboxes provisioned by this test run on its owned daemon.

    This is deliberately autouse so a test that tries to create a real
    sandbox cannot bypass the ownership gate. Ordinary unit tests register no
    resources and make no Docker calls during teardown. A Docker-backed test
    must supply the dedicated endpoint manifest described by
    ``test_support.docker_test_safety``; cleanup uses the exact sandbox row
    and verified Compose project label, never a host-wide name-prefix scan.
    """
    from app.services.sandbox_manager import SandboxManager
    from app.services.sandbox_runtime import SandboxRuntimeService

    resources = {}
    original_provision = SandboxManager.provision

    def provision_owned(self, sandbox_id):
        real_compose = (
            isinstance(self.runtime, SandboxRuntimeService)
            and getattr(self.runtime.compose_up, "__func__", None) is SandboxRuntimeService.compose_up
        )
        if not real_compose:
            return original_provision(self, sandbox_id)

        register_test_sandbox(
            self,
            sandbox_id,
            resources,
            current_owner=lambda: load_verified_docker_test_owner(docker_bin=self.runtime.docker_bin),
        )
        return original_provision(self, sandbox_id)

    SandboxManager.provision = provision_owned
    yield
    try:
        cleanup_registered_sandboxes(
            resources.values(),
            current_owner=load_verified_docker_test_owner,
            verify_project=verify_exact_compose_project_resources,
            cleanup=lambda manager, sid: manager.cleanup(sid, force=True),
        )
    finally:
        SandboxManager.provision = original_provision
