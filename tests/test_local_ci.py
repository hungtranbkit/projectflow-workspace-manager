"""Local CI pilot runner (app/services/local_ci.py) against throwaway git repos."""
from __future__ import annotations

import fcntl
import json
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from app.services import local_ci
from app.services.local_ci import LocalCiRunner, ManifestError, load_manifest

ROOT = Path(__file__).resolve().parents[1]
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def sh(cwd: Path, *args: str) -> str:
    import os
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def commit(repo: Path, files: dict[str, str], msg: str) -> str:
    for rel, body in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", msg)
    return sh(repo, "git", "rev-parse", "HEAD")


def workflow(*steps: dict, job: str = "unit", extra_jobs: dict | None = None) -> str:
    jobs = {job: {"runs-on": "ubuntu-latest", "steps": [{"uses": "actions/checkout@v4"}, *steps]}}
    jobs.update(extra_jobs or {})
    return yaml.safe_dump({"name": "CI", "on": {"pull_request": None}, "jobs": jobs}, sort_keys=False)


@pytest.fixture
def repos(tmp_path):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    sh(upstream, "git", "init", "-q", "-b", "main")
    commit(upstream, {"README": "x\n", ".github/workflows/ci.yml": workflow(
        {"name": "tmp round trip", "run": "echo hello > /tmp/probe.txt\ncat /tmp/probe.txt\ntest \"$CI\" = true"},
        {"name": "second", "run": "echo second-ok"})}, "base")
    local = tmp_path / "local"
    sh(tmp_path, "git", "clone", "-q", str(upstream), str(local))
    return upstream, local


def manifest(**gates_and_more) -> dict:
    data = {"schema_version": 1, "project": "demo", "repository": {"default_branch": "main"},
            "gates": [{"id": "unit", "kind": "github_job", "workflow": ".github/workflows/ci.yml", "job": "unit",
                       "required": True, "timeout_seconds": 60}]}
    data.update(gates_and_more)
    return data


def run(local: Path, tmp_path: Path, m: dict, env: dict | None = None, **kw):
    runner = LocalCiRunner(m, local, tmp_path / "state", parent_env=env or {}, isolation="tmp-remap")
    return runner.run(**kw)


def test_github_job_replays_tested_tree_steps_with_clean_checkout(repos, tmp_path):
    _, local = repos
    code, run_dir, s = run(local, tmp_path, manifest(), head="origin/main", subject="head")
    assert code == local_ci.EXIT_PASS and s["overall"] == "PASS"
    gate = s["gates"][0]
    assert [st["status"] for st in gate["steps"]] == ["PASS", "PASS", "PASS"]
    assert "clean checkout" in gate["steps"][0]["note"]
    assert gate["steps"][1]["note"] == "/tmp remapped x2"
    rev = s["revision"]
    assert rev["clean_checkout"] is True and rev["tested_sha"] == rev["head_sha"]
    log = run_dir / gate["log"]
    assert "hello" in log.read_text() and gate["log_sha256"] == local_ci.sha256_file(log)
    on_disk = json.loads((run_dir / "summary.json").read_text())
    assert on_disk["posts_github_status"] is False and on_disk["overall"] == "PASS"
    assert not (run_dir / "checkout").exists() and not (run_dir / "tmp").exists()


def test_pr_merge_subject_tests_merge_commit_and_new_ci_steps(repos, tmp_path):
    upstream, local = repos
    sh(upstream, "git", "checkout", "-qb", "feature")
    head = commit(upstream, {".github/workflows/ci.yml": workflow(
        {"name": "tmp round trip", "run": "echo hello > /tmp/probe.txt"},
        {"name": "added by PR", "run": "echo pr-step-ran"}), "feature.txt": "f\n"}, "feature")
    sh(upstream, "git", "checkout", "-q", "main")
    base = commit(upstream, {"other.txt": "o\n"}, "main moves")
    sh(local, "git", "fetch", "-q", "origin", "feature:refs/remotes/origin/feature", "main:refs/remotes/origin/main")
    code, run_dir, s = run(local, tmp_path, manifest(), head="origin/feature")
    rev = s["revision"]
    assert code == 0 and rev["subject"] == "merge"
    assert rev["head_sha"] == head and rev["base_sha"] == base and rev["merge_tree_clean"] is True
    assert rev["tested_sha"] not in (head, base) and rev["merge_tree_sha"] == rev["tested_tree_sha"]
    assert "pr-step-ran" in (run_dir / s["gates"][0]["log"]).read_text()


def test_merge_conflict_fails_and_runs_nothing(repos, tmp_path):
    upstream, local = repos
    sh(upstream, "git", "checkout", "-qb", "feature")
    commit(upstream, {"README": "feature\n"}, "f")
    sh(upstream, "git", "checkout", "-q", "main")
    commit(upstream, {"README": "main\n"}, "m")
    sh(local, "git", "fetch", "-q", "origin", "feature:refs/remotes/origin/feature", "main:refs/remotes/origin/main")
    code, _, s = run(local, tmp_path, manifest(), head="origin/feature")
    assert code == local_ci.EXIT_FAIL
    assert s["revision"]["merge_tree_clean"] is False and "README" in s["revision"]["merge_conflicts"]
    assert all(g["status"] == "NOT_RUN" for g in s["gates"])


def test_failure_skips_remaining_steps_and_later_required_gates(repos, tmp_path):
    upstream, local = repos
    commit(upstream, {".github/workflows/ci.yml": workflow(
        {"name": "boom", "run": "echo before; exit 7"}, {"name": "never", "run": "echo never"})}, "fail")
    sh(local, "git", "pull", "-q")
    m = manifest()
    m["gates"].append({"id": "later", "kind": "command", "command": "echo later", "required": True})
    m["gates"].append({"id": "info", "kind": "command", "command": "echo info-ran", "required": False})
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    unit, later, info = s["gates"]
    assert code == local_ci.EXIT_FAIL and s["overall"] == "FAIL"
    assert unit["status"] == "FAIL" and unit["exit_code"] == 7
    assert [st["status"] for st in unit["steps"]] == ["PASS", "FAIL", "SKIPPED"]
    assert later["status"] == "SKIPPED" and info["status"] == "PASS"


def test_timeout_kills_the_whole_process_group(repos, tmp_path):
    _, local = repos
    m = manifest(gates=[{"id": "slow", "kind": "command", "required": True, "timeout_seconds": 2,
                         "command": "sleep 60 & sleep 60; echo unreachable"}])
    started = time.monotonic()
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert time.monotonic() - started < 30
    gate = s["gates"][0]
    assert gate["status"] == "TIMEOUT" and gate["exit_code"] == 124 and code == local_ci.EXIT_FAIL
    output = (run_dir / gate["log"]).read_text().split("## command:")[1].split("\n", 2)[2]
    assert "unreachable" not in output
    assert subprocess.run(["pgrep", "-f", "sleep 60 & sleep 60"], capture_output=True).returncode != 0


def test_missing_toolchain_or_unsupported_action_is_not_run_and_incomplete(repos, tmp_path):
    upstream, local = repos
    commit(upstream, {".github/workflows/ci.yml": workflow(
        {"name": "ok", "run": "true"},
        extra_jobs={"build": {"runs-on": "ubuntu-latest", "steps": [
            {"uses": "actions/checkout@v4"}, {"uses": "arduino/setup-arduino-cli@v2"}, {"run": "true"}]}})}, "jobs")
    sh(local, "git", "pull", "-q")
    m = manifest()
    m["gates"] += [
        {"id": "firmware", "kind": "github_job", "workflow": ".github/workflows/ci.yml", "job": "build",
         "required": True, "requires": ["definitely-not-a-real-tool-xyz"], "not_run_note": "no firmware toolchain"},
        {"id": "action", "kind": "github_job", "workflow": ".github/workflows/ci.yml", "job": "build", "required": True},
    ]
    code, _, s = run(local, tmp_path, m, head="origin/main", subject="head")
    unit, firmware, action = s["gates"]
    assert unit["status"] == "PASS"
    assert firmware["status"] == "NOT_RUN" and "definitely-not-a-real-tool-xyz" in firmware["reason"]
    assert "no firmware toolchain" in firmware["reason"]
    assert action["status"] == "NOT_RUN" and "arduino/setup-arduino-cli@v2" in action["reason"]
    assert code == local_ci.EXIT_INCOMPLETE and s["overall"] == "INCOMPLETE"


def test_secrets_are_not_passed_to_gates_and_are_redacted(repos, tmp_path):
    _, local = repos
    secret = "s3cr3t-value-that-must-not-leak"
    fake_pat = "ghp_" + "A" * 36
    m = manifest(gates=[{"id": "env", "kind": "command", "required": True,
                         "command": f'echo "token=${{MY_API_TOKEN:-unset}}"; echo {secret}; echo {fake_pat}; env | sort'}])
    code, run_dir, s = run(local, tmp_path, m, env={"MY_API_TOKEN": secret, "HOME": "/x"},
                           head="origin/main", subject="head")
    text = (run_dir / s["gates"][0]["log"]).read_text()
    assert code == 0 and "token=unset" in text
    assert secret not in text and fake_pat not in text and text.count("[REDACTED]") >= 2
    assert "MY_API_TOKEN" not in text.split("## command:")[-1].split("token=unset")[-1]


def test_project_contract_gate_reuses_project_yaml_required_stages(repos, tmp_path):
    upstream, local = repos
    commit(upstream, {"PROJECT.yaml": yaml.safe_dump({
        "commands": {"preflight": {"command": "echo preflight-stage"}, "test": {"command": "echo test-stage"},
                     "smoke": {"command": "echo smoke-must-not-run"}},
        "ci": {"required": ["preflight", "test"]}})}, "contract")
    sh(local, "git", "pull", "-q")
    m = manifest(gates=[{"id": "contract", "kind": "project_contract", "required": True}])
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    gate = s["gates"][0]
    text = (run_dir / gate["log"]).read_text()
    assert code == 0 and [st["name"] for st in gate["steps"]] == ["stage:preflight", "stage:test"]
    assert "preflight-stage" in text and "smoke-must-not-run" not in text.split("## result")[-1]


def test_evidence_gate_is_pinned_and_never_required(repos, tmp_path):
    _, local = repos
    src = tmp_path / "harness.sh"
    src.write_text("echo evidence-ran\n")
    good = local_ci.sha256_file(src)
    gate = {"id": "ev", "kind": "evidence", "source": str(src), "sha256": good, "command": 'bash "{source}"'}
    code, run_dir, s = run(local, tmp_path, manifest(gates=manifest()["gates"] + [gate]), head="origin/main", subject="head")
    assert code == 0 and s["gates"][1]["status"] == "PASS" and s["gates"][1]["artifacts"][str(src)] == good
    src.write_text("echo tampered\n")
    code, _, s = run(local, tmp_path, manifest(gates=manifest()["gates"] + [gate]), head="origin/main", subject="head")
    assert s["gates"][1]["status"] == "FAIL" and "!= pinned" in s["gates"][1]["reason"]
    assert code == 0  # informational: does not change the required verdict
    path = tmp_path / "m.yaml"
    path.write_text(yaml.safe_dump(manifest(gates=[{**gate, "required": True}])))
    with pytest.raises(ManifestError, match="cannot be required"):
        load_manifest(path)


def test_junit_artifacts_are_kept_hashed_and_counted(repos, tmp_path):
    _, local = repos
    xml = '<testsuites><testsuite tests="5" failures="0" errors="0" skipped="1"/></testsuites>'
    m = manifest(gates=[{"id": "j", "kind": "command", "required": True, "artifacts": ["junit-*.xml"],
                         "command": f"echo '{xml}' > \"$TMPDIR/junit-a.xml\""}])
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    gate = s["gates"][0]
    (rel, digest), = gate["artifacts"].items()
    assert code == 0 and (run_dir / rel).is_file() and digest == local_ci.sha256_file(run_dir / rel)
    assert gate["tests"]["junit_tests"] == 5 and gate["tests"]["junit_skipped"] == 1


def test_tmp_remap_only_rewrites_path_tokens(tmp_path):
    r = LocalCiRunner(manifest(), tmp_path, tmp_path / "state", parent_env={}, isolation="tmp-remap")
    out, n = r._remap('g++ x -o /tmp/a && /tmp/a; cat "/tmp/b" /var/tmp/c dir/tmp/d', tmp_path / "t")
    assert n == 3 and "/var/tmp/c" in out and "dir/tmp/d" in out and f'"{tmp_path}/t/b"' in out


def test_one_run_at_a_time(repos, tmp_path):
    _, local = repos
    state = tmp_path / "state"
    state.mkdir()
    with open(state / "runner.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match="one run at a time"):
            run(local, tmp_path, manifest(), head="origin/main", subject="head")


@pytest.mark.parametrize("bad, msg", [
    ({"schema_version": 2}, "schema_version"),
    ({"gates": []}, "non-empty"),
    ({"gates": [{"id": "a", "kind": "github_job"}]}, "workflow and job"),
    ({"gates": [{"id": "a", "kind": "command", "command": "x"}, {"id": "a", "kind": "command", "command": "y"}]}, "duplicated"),
    ({"gates": [{"id": "a", "kind": "shell"}]}, "unknown kind"),
])
def test_manifest_validation(tmp_path, bad, msg):
    path = tmp_path / "m.yaml"
    path.write_text(yaml.safe_dump(manifest(**bad)))
    with pytest.raises(ManifestError, match=msg):
        load_manifest(path)


def test_shipped_manifests_never_claim_firmware_equivalence():
    esp = load_manifest(ROOT / "config/local_ci/mesflow-esp32-kiosk.yaml")
    gates = {g["id"]: g for g in esp["gates"]}
    assert gates["host-tests"]["required"] and gates["cache-tests"]["required"]
    for gid in ("build-release", "jc4827-display-proof", "jc4827-full-app-compile"):
        assert gates[gid]["required"] is True and "arduino-cli" in gates[gid]["requires"]
    assert gates["qr-responsiveness-evidence"].get("required") is not True
    pf = load_manifest(ROOT / "config/local_ci/projectflow-workspace-manager.yaml")
    commands = [g.get("command", "") for g in pf["gates"]]
    assert any(c.startswith("./scripts/ci-test.sh fast") for c in commands)
    assert any(c.startswith("./scripts/ci-test.sh remaining") for c in commands)


def test_runner_never_posts_github_statuses():
    src = (ROOT / "app/services/local_ci.py").read_text()
    for forbidden in ("/statuses", "check-runs", "gh api", "requests.post", "urlopen"):
        assert forbidden not in src
