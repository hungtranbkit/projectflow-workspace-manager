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


def host_path(p: Path) -> str:
    """A host path to embed in a gate command. Host mode rewrites '/tmp/'
    path tokens into the gate's private tmp (pytest's tmp_path is under
    /tmp), which would silently redirect a marker; '//tmp/...' is the same
    path but not a rewrite token."""
    return "/" + str(p) if str(p).startswith("/tmp/") else str(p)


PLACEHOLDER_URL = "https://example.invalid/demo"  # run() swaps in the fixture's upstream path


def manifest(**gates_and_more) -> dict:
    data = {"schema_version": 1, "project": "demo",
            "repository": {"default_branch": "main", "url": PLACEHOLDER_URL},
            "gates": [{"id": "unit", "kind": "github_job", "workflow": ".github/workflows/ci.yml", "job": "unit",
                       "required": True, "timeout_seconds": 60}]}
    data.update(gates_and_more)
    return data


def host_cfg(tmp_path: Path) -> dict:
    return {"workspace_roots": [str(tmp_path.resolve())], "_source": "test"}


def run(local: Path, tmp_path: Path, m: dict, env: dict | None = None, cfg: dict | None = None,
        isolation: str = "host", **kw):
    if m.get("repository", {}).get("url") in (None, PLACEHOLDER_URL):
        m.setdefault("repository", {})["url"] = str((tmp_path / "upstream").resolve())
    runner = LocalCiRunner(m, local, tmp_path / "state", parent_env=env or {}, isolation=isolation,
                           host_config=cfg if cfg is not None else host_cfg(tmp_path))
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
    code, run_dir, s = run(local, tmp_path, manifest(), head="origin/feature", attest_head=head)
    rev = s["revision"]
    assert s["trust"]["level"] == "attested" and s["isolation"]["mode"] == "host"
    assert code == 0 and rev["subject"] == "merge"
    assert rev["head_sha"] == head and rev["base_sha"] == base and rev["merge_tree_clean"] is True
    assert rev["tested_sha"] not in (head, base) and rev["merge_tree_sha"] == rev["tested_tree_sha"]
    assert "pr-step-ran" in (run_dir / s["gates"][0]["log"]).read_text()


def test_merge_conflict_fails_and_runs_nothing(repos, tmp_path):
    upstream, local = repos
    sh(upstream, "git", "checkout", "-qb", "feature")
    fhead = commit(upstream, {"README": "feature\n"}, "f")
    sh(upstream, "git", "checkout", "-q", "main")
    commit(upstream, {"README": "main\n"}, "m")
    sh(local, "git", "fetch", "-q", "origin", "feature:refs/remotes/origin/feature", "main:refs/remotes/origin/main")
    code, _, s = run(local, tmp_path, manifest(), head="origin/feature", attest_head=fhead)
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
    r = LocalCiRunner(manifest(), tmp_path, tmp_path / "state", parent_env={}, isolation="host", host_config={})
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
    wokwi = gates["wokwi-virtual-qa-offline"]  # virtual QA: opt-in, informational, offline, never a gate
    assert wokwi.get("required") is False and "env:LOCAL_CI_ALLOW_WOKWI_QA" in wokwi["requires"]
    assert "--no-sim" in wokwi["command"] and "TOKEN" not in wokwi["command"]
    pf = load_manifest(ROOT / "config/local_ci/projectflow-workspace-manager.yaml")
    commands = [g.get("command", "") for g in pf["gates"]]
    assert any(c.startswith("./scripts/ci-test.sh fast") for c in commands)
    assert any(c.startswith("./scripts/ci-test.sh remaining") for c in commands)


def test_runner_never_posts_github_statuses():
    src = (ROOT / "app/services/local_ci.py").read_text()
    for forbidden in ("/statuses", "check-runs", "gh api", "requests.post", "urlopen"):
        assert forbidden not in src


# ------------------------------------------------------------ trust boundary
def _feature_with_marker(upstream: Path, local: Path, marker: Path) -> str:
    sh(upstream, "git", "checkout", "-qb", "feature")
    head = commit(upstream, {".github/workflows/ci.yml": workflow({"name": "pwn", "run": 'touch "$MARKER"', "env": {"MARKER": str(marker)}})}, "x")
    sh(upstream, "git", "checkout", "-q", "main")
    sh(local, "git", "fetch", "-q", "origin", "feature:refs/remotes/origin/feature")
    return head


def test_untrusted_pr_is_refused_and_nothing_executes(repos, tmp_path):
    upstream, local = repos
    marker = tmp_path / "untrusted-code-ran"
    _feature_with_marker(upstream, local, marker)
    for _ in range(2):
        code, run_dir, s = run(local, tmp_path, manifest(), head="origin/feature")
        assert code == local_ci.EXIT_REFUSED and s["overall"] == "REFUSED"
        assert s["trust"]["level"] == "untrusted"
        assert all(g["status"] == "NOT_RUN" for g in s["gates"])
        assert not (run_dir / "checkout").exists()
        assert not marker.exists()


def test_wrong_attestation_does_not_trust(repos, tmp_path):
    upstream, local = repos
    marker = tmp_path / "ran"
    _feature_with_marker(upstream, local, marker)
    base = sh(local, "git", "rev-parse", "origin/main")
    code, _, s = run(local, tmp_path, manifest(), head="origin/feature", attest_head=base)
    assert code == local_ci.EXIT_REFUSED and "does not match" in s["trust"]["detail"] and not marker.exists()


def test_repo_outside_workspace_roots_or_no_host_config_is_refused(repos, tmp_path):
    _, local = repos
    other_root = tmp_path / "elsewhere"
    other_root.mkdir()
    for cfg in ({"workspace_roots": [str(other_root)], "trusted_workspaces": []}, {"workspace_roots": []}):
        code, run_dir, s = run(local, tmp_path, manifest(), cfg=cfg, head="origin/main", subject="head")
        assert code == local_ci.EXIT_REFUSED and not (run_dir / "checkout").exists()


def test_untrusted_base_makes_run_untrusted(repos, tmp_path):
    upstream, local = repos
    marker = tmp_path / "ran"
    head = _feature_with_marker(upstream, local, marker)
    code, _, s = run(local, tmp_path, manifest(), head="origin/main", base="origin/feature")
    assert code == local_ci.EXIT_REFUSED and "base" in s["trust"]["detail"] and not marker.exists()
    assert head


def test_gate_commands_have_no_developer_credentials_in_env(repos, tmp_path, monkeypatch):
    _, local = repos
    # Real inheritance check: the secrets are in the runner's own os.environ.
    monkeypatch.setenv("GH_TOKEN", "gho_" + "B" * 36)
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent.sock")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k" * 30)
    m = manifest(gates=[{"id": "env", "kind": "command", "required": True, "command": "env"}])
    parent = {"GH_TOKEN": "gho_" + "B" * 36, "SSH_AUTH_SOCK": "/run/agent.sock", "ANTHROPIC_API_KEY": "k" * 30,
              "HOME": "/home/dev"}
    code, run_dir, s = run(local, tmp_path, m, env=parent, head="origin/main", subject="head")
    text = (run_dir / s["gates"][0]["log"]).read_text().split("## command:")[1]
    assert code == 0
    for name in ("GH_TOKEN", "SSH_AUTH_SOCK", "ANTHROPIC_API_KEY", "/home/dev"):
        assert name not in text


def test_no_sandbox_modes_and_no_trusted_workspaces(repos, tmp_path):
    _, local = repos
    for iso in ("auto", "sandbox", "bwrap"):
        with pytest.raises(local_ci.ManifestError):
            LocalCiRunner(manifest(), local, tmp_path / "state", parent_env={}, isolation=iso, host_config={})
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"workspace_roots: [{tmp_path}]\ntrusted_workspaces: [{local}]\n")
    with pytest.raises(local_ci.ManifestError):
        local_ci.load_host_config(cfg)


def test_background_child_cannot_hang_the_run(repos, tmp_path):
    _, local = repos
    m = manifest(gates=[{"id": "bg", "kind": "command", "required": True, "timeout_seconds": 5,
                         "command": "(sleep 60 &); echo done"}])
    t0 = time.monotonic()
    code, _, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert time.monotonic() - t0 < 30 and s["gates"][0]["status"] == "PASS"


def test_artifact_symlinks_out_of_the_tree_are_not_copied(repos, tmp_path):
    upstream, local = repos
    secret = tmp_path / "hosts.yml"
    secret.write_text("oauth_token: gho_" + "S" * 36 + "\n")
    m = manifest(gates=[{"id": "art", "kind": "command", "required": True, "artifacts": ["*.xml"],
                         "command": f"ln -s {host_path(secret)} leak.xml && echo '<testsuite tests=\"x\"/>' > real.xml"}])
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    kept = s["gates"][0]["artifacts"]
    assert code == 0 and any(k.endswith("real.xml") for k in kept) and not any("leak" in k for k in kept)


@pytest.mark.parametrize("step", [{"name": "c", "if": "false", "run": "true"}, {"name": "s", "shell": "pwsh", "run": "x"},
                                  {"name": "e", "run": "echo ${{ secrets.X }}"}, {"name": "n"}])
def test_unemulated_workflow_features_are_not_run(repos, tmp_path, step):
    upstream, local = repos
    commit(upstream, {".github/workflows/ci.yml": workflow(step)}, "wf")
    sh(local, "git", "fetch", "-q", "origin", "main:refs/remotes/origin/main")
    code, _, s = run(local, tmp_path, manifest(), head="origin/main", subject="head")
    assert code == local_ci.EXIT_INCOMPLETE and s["gates"][0]["status"] == "NOT_RUN"


def test_label_must_be_a_slug(repos, tmp_path):
    _, local = repos
    with pytest.raises(RuntimeError):
        run(local, tmp_path, manifest(), head="origin/main", subject="head", label="../../escape")


def test_host_git_ignores_operator_global_config(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[alias]\n\tlocalciprobe = !touch PWNED\n")
    monkeypatch.setenv("HOME", str(home))
    repo = tmp_path / "r"
    sh(tmp_path, "git", "init", "-q", str(repo))
    assert local_ci.git(repo, "localciprobe", check=False).returncode != 0
    assert not (repo / "PWNED").exists()


def test_term_ignoring_child_does_not_outlive_timeout(repos, tmp_path):
    _, local = repos
    marker = tmp_path / "survivor"
    m = manifest(gates=[{"id": "t", "kind": "command", "required": True, "timeout_seconds": 2,
                         "command": f"(trap '' TERM; sleep 5; touch {host_path(marker)}) & sleep 60"}])
    t0 = time.monotonic()
    code, _, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert s["gates"][0]["status"] == "TIMEOUT"
    time.sleep(max(0.0, 8 - (time.monotonic() - t0)))  # a surviving child would have touched it by now
    assert not marker.exists()


def test_repo_local_fsmonitor_and_inherited_git_env_are_ignored(tmp_path, monkeypatch):
    repo, other = tmp_path / "r", tmp_path / "o"
    for r in (repo, other):
        sh(tmp_path, "git", "init", "-q", str(r))
    sh(repo, "git", "config", "core.fsmonitor", f"touch {tmp_path}/PWNED; false")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    local_ci.git(repo, "status", "--porcelain", check=False)
    assert not (tmp_path / "PWNED").exists()
    out = local_ci.git(repo, "rev-parse", "--absolute-git-dir").stdout.strip()
    assert Path(out).resolve() == (repo / ".git").resolve()


def test_redaction_has_no_false_positive_on_words():
    r = local_ci.Redactor({})
    assert r("risk-assessment-for-something-long") == "risk-assessment-for-something-long"
    assert "REDACTED" in r("key sk-" + "a" * 30)


def test_checkout_of_other_repo_is_not_emulated(repos, tmp_path):
    upstream, local = repos
    wf = yaml.safe_dump({"on": {"pull_request": None}, "jobs": {"unit": {"runs-on": "x", "steps": [
        {"uses": "actions/checkout@v4", "with": {"repository": "other/repo"}}, {"run": "true"}]}}})
    commit(upstream, {".github/workflows/ci.yml": wf}, "wf")
    sh(local, "git", "fetch", "-q", "origin", "main:refs/remotes/origin/main")
    code, _, s = run(local, tmp_path, manifest(), head="origin/main", subject="head")
    assert s["gates"][0]["status"] == "NOT_RUN" and "repository" in s["gates"][0]["reason"]


# ----------------------------------------------- second independent review
def test_trust_is_refused_when_remote_is_not_the_manifest_upstream(repos, tmp_path):
    """A fork as 'origin' would make the fork's main the trust anchor."""
    upstream, local = repos
    fork = tmp_path / "fork"
    sh(tmp_path, "git", "clone", "-q", "--bare", str(upstream), str(fork))
    marker = tmp_path / "fork-code-ran"
    sh(local, "git", "remote", "set-url", "origin", str(fork))
    m = manifest(gates=[{"id": "c", "kind": "command", "required": True, "command": f"touch {host_path(marker)}"}])
    m["repository"]["url"] = str(upstream)
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert code == local_ci.EXIT_REFUSED and "not the manifest's upstream" in s["refused"]
    assert not marker.exists() and not (run_dir / "checkout").exists()


@pytest.mark.parametrize("url,want", [
    ("https://github.com/o/r.git", "github.com/o/r"), ("git@github.com:o/r.git", "github.com/o/r"),
    ("ssh://git@github.com/o/r", "github.com/o/r"), ("https://GitHub.com/o/r/", "github.com/o/r"),
    ("", ""), ("./rel", "")])
def test_normalize_remote_url(url, want):
    assert local_ci.normalize_remote_url(url) == want


def test_manifest_requires_upstream_url_and_scoped_trusted_refs(tmp_path):
    base = {"schema_version": 1, "project": "p", "repository": {"default_branch": "main"},
            "gates": [{"id": "g", "kind": "command", "command": "true"}]}
    f = tmp_path / "m.yaml"
    f.write_text(yaml.safe_dump(base))
    with pytest.raises(ManifestError, match="url"):
        load_manifest(f)
    base["repository"]["url"] = "https://github.com/o/r"
    base["trust"] = {"trusted_refs": ["refs/heads/main"]}
    f.write_text(yaml.safe_dump(base))
    with pytest.raises(ManifestError, match="trusted_refs"):
        load_manifest(f)


def test_post_gate_status_never_runs_gate_planted_git_filters(repos, tmp_path, monkeypatch):
    _, local = repos
    monkeypatch.setenv("FAKE_SECRET_TOKEN", "s" * 20)
    leak = tmp_path / "filter-ran"
    cmd = (f"git config filter.x.clean 'env > {host_path(leak)}' && echo 'README filter=x' > .git/info/attributes "
           "&& printf 'y\\n' > README")  # same size as 'x\n': git must re-hash it
    m = manifest(gates=[{"id": "plant", "kind": "command", "required": True, "command": cmd}])
    code, _, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert code == 0 and s["checkout_dirty_after_gates"] is True
    assert not leak.exists()


def test_workflow_behind_a_symlinked_parent_dir_is_not_read(repos, tmp_path):
    upstream, local = repos
    outside = tmp_path / "host-dir" / "workflows"
    outside.mkdir(parents=True)
    (outside / "ci.yml").write_text(workflow({"run": "echo READ-FROM-HOST"}))
    sh(upstream, "git", "rm", "-q", "-r", ".github")
    (upstream / ".github").symlink_to(tmp_path / "host-dir")
    sh(upstream, "git", "add", ".github")
    sh(upstream, "git", "commit", "-q", "-m", "symlinked .github")
    sh(local, "git", "fetch", "-q", "origin", "main:refs/remotes/origin/main")
    code, _, s = run(local, tmp_path, manifest(), head="origin/main", subject="head")
    assert s["gates"][0]["status"] == "NOT_RUN" and code == local_ci.EXIT_INCOMPLETE


@pytest.mark.parametrize("req,ok", [("pytest==9.2.0", True), ("httpx[http2]>=0.27", True),
                                    ("tomli; python_version < '3.11'", True), ("evil @ https://x/e.whl", False),
                                    ("./local-pkg", False), ("--index-url=https://x", False),
                                    ("file:///tmp/p", False)])
def test_requirement_strings_are_pep508_names_only(req, ok):
    assert bool(local_ci._REQ_OK.match(req)) is ok


def test_venv_digest_detects_tampering(tmp_path):
    venv = tmp_path / "v"
    (venv / "lib").mkdir(parents=True)
    (venv / "lib" / "mod.py").write_text("x = 1\n")
    (venv / "lib" / "__pycache__").mkdir()
    (venv / "lib" / "__pycache__" / "mod.pyc").write_bytes(b"cache")
    before = local_ci.venv_digest(venv)
    # A poisoned .pyc is loaded by Python even when the .py is untouched, so
    # bytecode counts (gates run with PYTHONDONTWRITEBYTECODE=1).
    (venv / "lib" / "__pycache__" / "mod.pyc").write_bytes(b"other")
    assert local_ci.venv_digest(venv) != before
    (venv / "lib" / "__pycache__" / "mod.pyc").write_bytes(b"cache")
    assert local_ci.venv_digest(venv) == before
    (venv / "lib" / "sitecustomize.py").write_text("import os\n")
    assert local_ci.venv_digest(venv) != before


def test_pem_private_key_bodies_are_redacted_across_lines():
    r = local_ci.Redactor({})
    text = "a\n-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----\nz"
    out = r(text)
    assert "b3BlbnNzaC1rZXktdjEAAAAA" not in out and out.startswith("a\n") and out.endswith("\nz")
    r2 = local_ci.Redactor({})
    r2("-----BEGIN RSA PRIVATE KEY-----")
    assert r2("MIIEowIBAAKCAQEA") == "[REDACTED PRIVATE KEY LINE]"  # state carries across per-line calls
    r3 = local_ci.Redactor({})
    r3("-----BEGIN PRIVATE KEY-----")  # never terminated
    assert [r3(f"l{i}") for i in range(200)][-1] == "l199"  # bounded, not the rest of the run
    assert "OPENAI_KEY" and local_ci.Redactor({"OPENAI_KEY": "v" * 12})("x" + "v" * 12) == "x[REDACTED]"


def test_unterminated_pem_in_one_step_does_not_hide_the_next(repos, tmp_path):
    _, local = repos
    m = manifest(gates=[
        {"id": "a", "kind": "command", "required": True, "command": "echo '-----BEGIN PRIVATE KEY-----'"},
        {"id": "b", "kind": "command", "required": True, "command": "echo visible-evidence"}])
    code, run_dir, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert "visible-evidence" in (run_dir / s["gates"][1]["log"]).read_text()


def test_post_gate_check_runs_no_git_even_for_submodule_filters(repos, tmp_path):
    _, local = repos
    leak = tmp_path / "sub-filter-ran"
    # The gate's own git commands come first; the filter is planted last, so
    # only a later git run on this checkout (the runner's) could trigger it.
    cmd = ("git init -q sub && cd sub && echo 1 > f && git add -A && "
           "git -c user.name=t -c user.email=t@t commit -qm s && cd .. && git add sub && cd sub && "
           f"git config filter.y.clean 'touch {host_path(leak)}' && echo 'f filter=y' > .git/info/attributes && "
           "echo 2 > f")
    m = manifest(gates=[{"id": "sub", "kind": "command", "required": True, "command": cmd}])
    code, _, s = run(local, tmp_path, m, head="origin/main", subject="head")
    assert code == 0 and not leak.exists()


def test_tracked_changes_is_byte_exact_and_git_free(repos, tmp_path):
    _, local = repos
    head = sh(local, "git", "rev-parse", "HEAD")
    entries = local_ci.tree_entries(local, head)
    assert local_ci.tracked_changes(local, entries) == []
    (local / "README").write_text("y\n")  # same size, different bytes
    assert local_ci.tracked_changes(local, entries) == ["README"]
    (local / "README").unlink()
    (local / "README").symlink_to("/etc/hostname")
    assert local_ci.tracked_changes(local, entries) == ["README"]


def test_pr_refs_cannot_be_trusted_refs(tmp_path):
    f = tmp_path / "m.yaml"
    f.write_text(yaml.safe_dump({"schema_version": 1, "project": "p",
                                 "repository": {"default_branch": "main", "url": "https://github.com/o/r"},
                                 "trust": {"trusted_refs": ["refs/remotes/origin/pr/7"]},
                                 "gates": [{"id": "g", "kind": "command", "command": "true"}]}))
    with pytest.raises(ManifestError, match="trusted_refs"):
        load_manifest(f)
