"""Home Repo pattern: bundle lock, registry, context, node sync/rollback,
checkpoint + Memanto mirror, dashboard status. No network beyond a loopback
fake gateway, no writes outside tmp_path."""
import hashlib
import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from app.services import home_repo as hr

ROOT = hr.ROOT
HEAD = "a" * 40


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith("PROJECTFLOW_HOME"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("PROJECTFLOW_HOME_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("PROJECTFLOW_HOME_REPOS_LOCAL", str(tmp_path / "absent-overlay.json"))


def copy_source(tmp_path) -> Path:
    """A minimal trusted checkout: just the bundle files + configs."""
    src = tmp_path / "src"
    for rel in [*hr.compute_lock(ROOT)["files"], hr.LOCK, hr.PINS, hr.REGISTRY, hr.GOVERNANCE]:
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, src / rel)
    return src


# ------------------------------------------------------------------ bundle
def test_committed_lock_pins_and_registry_are_consistent():
    lock = hr.check_lock(ROOT)
    assert lock["fresh"], lock["drift"]
    pin = hr.pin_for(ROOT, channel=hr.load_pins(ROOT)["default_channel"])
    assert pin["bundle_sha256"] == lock["bundle_sha256"] and pin["version"] == lock["version"]
    assert hr.check_registry_against_governance(ROOT) == []
    files = hr.read_lock(ROOT)["files"]
    assert ".agents/skills/fix-blocker/SKILL.md" in files and "home/AGENTS.base.md" in files
    assert hr.LOCK not in files and hr.PINS not in files


def test_lock_detects_drift_and_symlinks(tmp_path):
    src = copy_source(tmp_path)
    assert hr.check_lock(src)["fresh"]
    (src / "home/AGENTS.base.md").write_text("tampered\n")
    res = hr.check_lock(src)
    assert not res["fresh"] and res["drift"] == ["home/AGENTS.base.md"]
    p = src / ".agents/skills/fix-blocker/extra.md"
    p.symlink_to(src / "home/AGENTS.base.md")
    with pytest.raises(hr.HomeRepoError, match="symlink"):
        hr.compute_lock(src)


def test_public_files_carry_no_private_paths_or_secrets():
    for rel in [*hr.read_lock(ROOT)["files"], hr.REGISTRY, hr.PINS]:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "/home/dell" not in text and "100.81." not in text, rel
        for marker in ("ghp_", "github_pat_", "BEGIN PRIVATE KEY", "sk-ant-"):
            assert marker not in text, (rel, marker)
    reg = json.loads((ROOT / hr.REGISTRY).read_text())
    assert all("path" not in e for e in reg["repositories"])


# ---------------------------------------------------------------- registry
def write_overlay(tmp_path, entries):
    p = tmp_path / "overlay.json"
    p.write_text(json.dumps({"schema_version": 1, "repositories": entries}))
    return p


def test_local_overlay_adds_private_repo_and_restrictions_only(tmp_path):
    ov = write_overlay(tmp_path, [
        {"id": "private-thing", "github": "someone/private-thing", "automation": "pr_only", "path": str(tmp_path)},
        {"id": "terminal-mcp", "github": "hungtranbkit/terminal-mcp", "automation": "read_only",
         "extra_deny": ["extra-local-rule"]},
    ])
    reg = hr.load_registry(ROOT, ov)
    tm = hr.find_repo(reg, "terminal-mcp")
    assert tm["automation"] == "read_only" and "extra-local-rule" in tm["extra_deny"]
    assert "restart-production-controller" in tm["extra_deny"]
    assert hr.find_repo(reg, path=tmp_path)["id"] == "private-thing"


@pytest.mark.parametrize("entry,match", [
    ({"id": "terminal-mcp", "github": "hungtranbkit/terminal-mcp", "automation": "merge_scope"}, "relaxes"),
    ({"id": "terminal-mcp", "github": "evil/terminal-mcp", "automation": "pr_only"}, "changes github"),
    ({"id": "x", "github": "a/x", "automation": "pr_only", "grants": ["deploy"]}, "cannot grant"),
    ({"id": "Bad Id", "github": "a/x", "automation": "pr_only"}, "invalid id"),
])
def test_local_overlay_cannot_relax_or_grant(tmp_path, entry, match):
    with pytest.raises(hr.HomeRepoError, match=match):
        hr.load_registry(ROOT, write_overlay(tmp_path, [entry]))


def test_public_registry_refuses_machine_paths(tmp_path):
    src = copy_source(tmp_path)
    reg = json.loads((src / hr.REGISTRY).read_text())
    reg["repositories"][0]["path"] = "/srv/x"
    (src / hr.REGISTRY).write_text(json.dumps(reg))
    with pytest.raises(hr.HomeRepoError, match="machine-local"):
        hr.load_registry(src, include_local=False)


def test_registry_governance_mismatch_is_reported(tmp_path):
    src = copy_source(tmp_path)
    reg = json.loads((src / hr.REGISTRY).read_text())
    for e in reg["repositories"]:
        if e["id"] == "mesflow":
            e["automation"] = "pr_only"
    (src / hr.REGISTRY).write_text(json.dumps(reg))
    assert any("mesflow" in p for p in hr.check_registry_against_governance(src))


# ------------------------------------------------------------------ policy
def test_policy_is_deny_union_and_never_grants(tmp_path):
    reg = hr.load_registry(ROOT, include_local=False)
    base = hr.effective_policy(ROOT, None)
    kiosk = hr.effective_policy(ROOT, hr.find_repo(reg, "mesflow-esp32-kiosk"))
    assert kiosk["grants"] == [] and base["grants"] == []
    assert set(base["deny"]) < set(kiosk["deny"])
    assert {"flash-without-owner-approval", "commit-secrets"} <= set(kiosk["deny"])
    src = copy_source(tmp_path)
    pol = json.loads((src / "home/policies/agent-baseline.json").read_text())
    pol["grants"] = ["deploy"]
    (src / "home/policies/agent-baseline.json").write_text(json.dumps(pol))
    with pytest.raises(hr.HomeRepoError, match="grant"):
        hr.effective_policy(src, None)


# ----------------------------------------------------------------- context
def make_repo(tmp_path, name="terminal-mcp"):
    repo = tmp_path / name
    (repo / ".agents/skills/fix-blocker").mkdir(parents=True)
    (repo / ".agents/skills/fix-blocker/SKILL.md").write_text("repo-specific fix-blocker\n")
    (repo / "AGENTS.md").write_text("REPO RULE: never touch prod\n")
    (repo / "CLAUDE.md").write_text("claude repo rule\n")
    (repo / "PROJECT_CONTEXT.md").write_text("ctx\n")
    return repo


def tree_digest(path: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(path).as_posix().encode() + p.read_bytes())
    return h.hexdigest()


@pytest.mark.parametrize("provider,files", [("claude", ["CLAUDE.md", "AGENTS.md"]), ("codex", ["AGENTS.md"])])
def test_context_preserves_repo_instructions(tmp_path, provider, files):
    repo = make_repo(tmp_path)
    before = tree_digest(repo)
    ctx = hr.compose_context(repo, provider, root=ROOT)
    assert tree_digest(repo) == before  # referenced, never rewritten
    assert [i["file"] for i in ctx["instructions"]] == files
    assert ctx["repo"]["id"] == "terminal-mcp" and ctx["repo"]["automation"] == "pr_only"
    assert ctx["policy"]["grants"] == [] and "restart-production-controller" in ctx["policy"]["deny"]
    fb = next(s for s in ctx["skills"]["home"] if s["id"] == "fix-blocker")
    if provider == "codex":
        assert fb["shadowed_by_repo"] and fb["source"] == "repository"
    text = hr.render_context(ctx, root=ROOT)
    assert "WIN over this block" in text and "grant nothing" in text
    assert "REPO RULE" not in text  # repo file is pointed at, not inlined/overridden


def test_context_unregistered_repo_and_bad_provider(tmp_path):
    repo = tmp_path / "unknown-repo"
    repo.mkdir()
    ctx = hr.compose_context(repo, "codex", root=ROOT)
    assert ctx["repo"] == {"id": "unknown-repo", "registered": False}
    monkeypatch_cwd = os.getcwd()
    try:
        os.chdir(repo)
        assert hr.compose_context(Path("."), "codex", root=ROOT)["repo"]["id"] == "unknown-repo"
    finally:
        os.chdir(monkeypatch_cwd)
    with pytest.raises(hr.HomeRepoError):
        hr.compose_context(repo, "gemini", root=ROOT)


def test_builder_hook_off_by_default_and_fail_closed(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    assert hr.builder_context_lines(repo, "codex") == []
    monkeypatch.setenv(hr.CONTEXT_FLAG, "1")
    lines = hr.builder_context_lines(repo, "codex")
    assert lines and lines[0].startswith("## HOME REPO CONTEXT")
    assert hr.builder_context_lines(repo, "unknown-agent") == []
    assert hr.builder_context_lines(repo, "codex", root=tmp_path / "broken") == []


# ---------------------------------------------------------------- node sync
def bump(src: Path, version: str) -> dict:
    m = json.loads((src / hr.MANIFEST).read_text())
    m["version"] = version
    (src / hr.MANIFEST).write_text(json.dumps(m))
    (src / "home/AGENTS.base.md").write_text(f"v{version}\n")
    lock = hr.write_lock(src)
    return {"channel": "stable", "version": version, "bundle_sha256": lock["bundle_sha256"]}


def test_sync_dry_run_writes_nothing_and_canary_is_read_only(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    pin = hr.pin_for(src, "dell-linux")
    plan = hr.install(src, state, pin)
    assert plan["ok"] and not plan["applied"] and not state.exists()
    res = hr.canary(src, state, "hp-linux")
    assert res["ok"] and res["read_only"] and not state.exists()
    assert res["node"]["installed"] is False


def test_sync_install_verify_rollback(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    pin1 = hr.pin_for(src, "dell-linux")
    assert hr.install(src, state, pin1, apply=True)["applied"]
    st = hr.node_status(state)
    v1 = pin1["version"]
    assert st["installed"] and st["verified"] and st["version"] == v1 and not st["rollback_available"]
    assert stat.S_IMODE((state / "state.json").stat().st_mode) == 0o600
    pin2 = bump(src, "9.1.0")
    hr.install(src, state, pin2, apply=True)
    assert hr.node_status(state)["version"] == "9.1.0"
    assert (state / "current/home/AGENTS.base.md").read_text() == "v9.1.0\n"
    preview = hr.rollback(state)
    assert not preview["applied"] and preview["rollback_to"].startswith(f"{v1}-")
    assert hr.node_status(state)["version"] == "9.1.0"
    assert hr.rollback(state, apply=True)["applied"]
    st = hr.node_status(state)
    assert st["version"] == v1 and st["verified"]
    # re-installing the same pin is idempotent
    hr.install(src, state, pin2, apply=True)
    hr.install(src, state, pin2, apply=True)
    assert hr.node_status(state)["version"] == "9.1.0"


def test_sync_refuses_unpinned_or_stale_source(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    pin = hr.pin_for(src, "dell-linux")
    (src / "home/AGENTS.base.md").write_text("drifted\n")  # lock now stale
    res = hr.install(src, state, pin, apply=True)
    assert not res["ok"] and not res["applied"] and not state.exists()
    hr.write_lock(src)  # fresh again but digest != pin
    res = hr.install(src, state, pin, apply=True)
    assert any("pinned digest" in p for p in res["problems"]) and not state.exists()


def test_corrupt_release_is_detected_and_not_rolled_back_to(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    first = hr.node_status(state)["current"]
    hr.install(src, state, bump(src, "1.2.0"), apply=True)
    (state / "releases" / first / "home/AGENTS.base.md").write_text("tampered\n")
    res = hr.rollback(state, apply=True)
    assert not res["applied"] and "corrupt" in res["problem"]
    assert hr.node_status(state)["version"] == "1.2.0"


def test_link_skills_owns_only_its_links(tmp_path):
    src, state, home = copy_source(tmp_path), tmp_path / "node", tmp_path / "claude-skills"
    assert hr.link_skills(state, home)["problem"]
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    home.mkdir()
    (home / "pfhome-wayfinder").mkdir()  # user's own dir with our prefix: never touched
    (home / "unrelated").write_text("keep")
    preview = hr.link_skills(state, home)
    assert not preview["applied"] and not (home / "pfhome-fix-blocker").exists()
    res = hr.link_skills(state, home, apply=True)
    assert res["conflicts"] == ["pfhome-wayfinder"] and "pfhome-fix-blocker" in res["link"]
    assert (home / "pfhome-fix-blocker/SKILL.md").is_file()
    assert (home / "unrelated").read_text() == "keep" and (home / "pfhome-wayfinder").is_dir()
    assert hr.link_skills(state, home, apply=True)["link"] == []  # idempotent


# --------------------------------------------------------- native discovery
FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
LEAK = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_ACCESS_KEY_ID", "GH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "ANTHROPIC_BASE_URL",
        "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK")
assert not any(k in os.environ for k in LEAK), "credential leaked"
cfg = os.environ["CLAUDE_CONFIG_DIR"]
open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "fake.log"), "a").write(cfg + "\n")
assert os.environ["HOME"].startswith(os.path.dirname(cfg)), "real HOME leaked"
assert "--setting-sources" in sys.argv and "--strict-mcp-config" in sys.argv
assert sys.argv[sys.argv.index("-p") + 1] == "/cost", "probe must be a local command (no model turn)"
assert not os.listdir(os.getcwd()), "cwd must be an empty temp dir"
names = sorted(os.listdir(os.path.join(cfg, "skills")))
print(json.dumps({"type": "system", "subtype": "ui_invalidate"}), flush=True)
print(json.dumps({"type": "system", "subtype": "init", "skills": names + ["builtin"]}), flush=True)
'''
FAKE_CODEX = r'''#!/usr/bin/env python3
import os, sys
assert not any(k in os.environ for k in ("OPENAI_API_KEY", "AWS_ACCESS_KEY_ID", "GH_TOKEN", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK")), "credential/keyring leaked"
assert sys.argv[1:3] == ["debug", "prompt-input"]
root = os.path.join(os.environ["CODEX_HOME"], "skills")
open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "fake.log"), "a").write(os.environ["CODEX_HOME"] + "\n")
lines = ["### Skill roots", "- `r0` = `%s`" % root, "### Available skills"]
for d in sorted(os.listdir(root)):
    if d.endswith("wayfinder"):
        continue  # what real Codex does for allow_implicit_invocation: false
    name = d.replace("pfhome-", "")
    lines.append("- %s: desc (file: r0/%s/SKILL.md)" % (name, d))
print('{"x": "<skills_instructions>' + "\\n".join(lines) + '\\n</skills_instructions>"}')
'''


def fake_cli(tmp_path, monkeypatch, name, body):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / name
    exe.write_text(body.replace("#!/usr/bin/env python3", "#!" + sys.executable, 1))
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AWS_ACCESS_KEY_ID", "GH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.setenv(k, "fake-secret")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    # keyring / agent sockets: a CLI must not reach the user's secret store
    for k in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK"):
        monkeypatch.setenv(k, str(tmp_path / "secret-socket"))


@pytest.mark.parametrize("provider,body", [("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)], ids=["claude", "codex"])
def test_native_discovery_sees_linked_skills_without_credentials(tmp_path, monkeypatch, provider, body):
    src, state, home = copy_source(tmp_path), tmp_path / "node", tmp_path / f"{provider}-skills"
    fake_cli(tmp_path, monkeypatch, provider, body)
    assert hr.native_discovery(provider, home, state_dir=state)["problem"] == "no current release installed"
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    hr.link_skills(state, home, apply=True)
    (home / "user-own").mkdir()
    before = sorted(p.name for p in home.iterdir())
    res = hr.native_discovery(provider, home, state_dir=state)
    assert res["ok"] and res["missing"] == [] and res["read_only"], res
    assert res.get("hidden_by_policy", []) == (["wayfinder"] if provider == "codex" else [])
    # nothing written to the provider home; the temp config dir is gone
    assert sorted(p.name for p in home.iterdir()) == before
    cfg = Path((tmp_path / "fake.log").read_text().split()[0])
    assert not cfg.exists()
    # a missing link is reported, not hidden
    (home / "pfhome-fix-blocker").unlink()
    res = hr.native_discovery(provider, home, state_dir=state)
    assert not res["ok"] and res["missing"] == ["pfhome-fix-blocker"]


def test_native_discovery_silent_cli_times_out(tmp_path, monkeypatch):
    src, state, home = copy_source(tmp_path), tmp_path / "node", tmp_path / "skills"
    fake_cli(tmp_path, monkeypatch, "claude", "#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n")
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    hr.link_skills(state, home, apply=True)
    res = hr.native_discovery("claude", home, state_dir=state, timeout=1)
    assert not res["ok"] and "no init event" in res["problem"]


def test_native_discovery_reports_missing_cli_and_bad_output(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    res = hr.native_discovery("codex", tmp_path, state_dir=tmp_path / "node")
    assert not res["ok"] and "not on PATH" in res["problem"]
    with pytest.raises(hr.HomeRepoError):
        hr.native_discovery("gemini", tmp_path)
    assert hr.parse_claude_init('{"type": "assistant"}') is None
    assert hr.parse_claude_init("[]") is None and hr.parse_claude_init("null") is None
    assert hr.parse_claude_init("not json") is None
    for bad in ('{"type":"system","subtype":"init","skills":null}', '{"type":"system","subtype":"init","skills":[{"a":1}]}'):
        with pytest.raises(hr.HomeRepoError):
            hr.parse_claude_init(bad)
    assert hr.parse_codex_prompt("no skills here") == []


def _installed(tmp_path, provider, body, monkeypatch):
    src, state, home = copy_source(tmp_path), tmp_path / "node", tmp_path / f"{provider}-skills"
    fake_cli(tmp_path, monkeypatch, provider, body)
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    hr.link_skills(state, home, apply=True)
    return state, home


def test_r2_codex_nonzero_exit_and_missing_hidden_link_fail(tmp_path, monkeypatch):
    state, home = _installed(tmp_path, "codex", FAKE_CODEX + "\nsys.exit(int(open(os.path.join(os.path.dirname(os.path.realpath(__file__)), 'rc')).read()))\n",
                             monkeypatch)
    rc = tmp_path / "bin/rc"
    rc.write_text("1")
    res = hr.native_discovery("codex", home, state_dir=state)
    assert not res["ok"] and "exited 1" in res["problem"]
    rc.write_text("0")
    assert hr.native_discovery("codex", home, state_dir=state)["ok"]
    skill_md = state / "current/.agents/skills/wayfinder/SKILL.md"
    real_md = skill_md.resolve()
    saved = real_md.read_bytes()
    real_md.unlink()  # policy-hidden skill without SKILL.md: release no longer verifies -> refused
    res = hr.native_discovery("codex", home, state_dir=state)
    assert not res["ok"] and "not verified" in res["problem"]
    real_md.write_bytes(saved)
    assert hr.native_discovery("codex", home, state_dir=state)["ok"]
    (home / "pfhome-wayfinder").unlink()  # policy-hidden skill whose link is gone: missing, not hidden
    res = hr.native_discovery("codex", home, state_dir=state)
    assert not res["ok"] and res["missing"] == ["pfhome-wayfinder"] and res["hidden_by_policy"] == []


def test_r3_managed_claude_settings_refuse_discovery(tmp_path, monkeypatch):
    state, home = _installed(tmp_path, "claude", FAKE_CLAUDE, monkeypatch)
    managed = tmp_path / "etc-claude-code"
    managed.mkdir()
    monkeypatch.setattr(hr, "CLAUDE_MANAGED_PATHS", (str(managed),))
    res = hr.native_discovery("claude", home, state_dir=state)
    assert not res["ok"] and "managed Claude settings" in res["problem"]
    assert not (tmp_path / "fake.log").exists()  # the CLI was never started
    monkeypatch.setattr(hr, "CLAUDE_MANAGED_PATHS", (str(tmp_path / "absent"),))
    mdm = tmp_path / "Managed Preferences/someuser"
    mdm.mkdir(parents=True)
    (mdm / "com.anthropic.claudecode.plist").write_text("<plist/>")
    monkeypatch.setattr(hr, "CLAUDE_MANAGED_GLOBS", (str(tmp_path / "Managed Preferences/*/com.anthropic.claudecode.plist"),))
    assert "managed Claude settings" in hr.native_discovery("claude", home, state_dir=state)["problem"]
    monkeypatch.setattr(hr, "CLAUDE_MANAGED_GLOBS", ())
    assert hr.native_discovery("claude", home, state_dir=state)["ok"]


def test_r4_discovery_refuses_when_current_is_not_the_recorded_release(tmp_path, monkeypatch):
    state, home = _installed(tmp_path, "claude", FAKE_CLAUDE, monkeypatch)
    rec = hr.node_status(state)["current"]
    other = state / "releases" / "9.9.9-000000000000"
    shutil.copytree(state / "releases" / rec, other)
    (other / "home/AGENTS.base.md").write_text("altered\n")
    hr.write_lock(other)
    (state / "current").unlink()
    (state / "current").symlink_to(Path("releases") / other.name)  # swapped behind state.json's back
    res = hr.native_discovery("claude", home, state_dir=state)
    assert not res["ok"] and "not verified" in res["problem"]


def test_r2_history_without_full_digest_is_not_trusted(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    pin = hr.pin_for(src, "dell-linux")
    hr.install(src, state, pin, apply=True)
    hr.install(src, state, bump(src, "4.0.0"), apply=True)
    st = json.loads((state / "state.json").read_text())
    for h in st["history"]:
        h.pop("bundle_sha256"); h.pop("version")
    (state / "state.json").write_text(json.dumps(st))
    assert not hr.node_status(state)["verified"]
    res = hr.rollback(state, apply=True)
    assert not res["applied"] and "no trusted digest" in res["problem"]
    hr.install(src, state, bump(src, "4.0.0"), apply=True)
    assert hr.node_status(state)["verified"]  # re-sync verified against the full pin and recorded it


def test_r2_cli_checkpoint_survives_broken_mirror_setup(tmp_path, monkeypatch):
    token = tmp_path / "tok"
    token.write_bytes(b"\xff\xfe\x00bad")
    monkeypatch.setenv(hr.MEMANTO_FLAG, "1")
    monkeypatch.setenv("PROJECTFLOW_HOME_MEMANTO_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("PROJECTFLOW_HOME_MEMANTO_TOKEN_FILE", str(token))
    f = tmp_path / "cp.json"
    f.write_text(json.dumps(cp()))
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import home_repo as cli
    assert cli.main(["--state-dir", str(tmp_path / "s"), "checkpoint", str(f)]) == 0
    latest = hr.latest_checkpoint(tmp_path / "s")
    assert latest["head_sha"] == HEAD and latest["memanto"] == "error"


# --------------------------------------------------------------- checkpoint
def cp(**kw):
    base = {"repo": "terminal-mcp", "branch": "agent/claude/x", "head_sha": HEAD, "next_step": "review",
            "node": "dell-linux", "verified": ["pytest -q: exit 0"], "reason": "handoff"}
    base.update(kw)
    return base


def test_checkpoint_requires_handoff_fields_and_redacts(tmp_path):
    state = tmp_path / "state"
    with pytest.raises(hr.HomeRepoError, match="CHECKPOINT_INCOMPLETE"):
        hr.write_checkpoint({"repo": "terminal-mcp", "branch": "b"}, state)
    with pytest.raises(hr.HomeRepoError, match="40"):
        hr.write_checkpoint(cp(head_sha="abc"), state)
    with pytest.raises(hr.HomeRepoError, match="reason"):
        hr.write_checkpoint(cp(reason="whatever"), state)
    secret = "ghp_" + "Z" * 36
    res = hr.write_checkpoint(cp(notes=f"token {secret} leaked"), state)
    assert res["memanto"] == {"status": "disabled"}
    written = Path(res["path"]).read_text()
    assert secret not in written
    assert stat.S_IMODE(Path(res["path"]).stat().st_mode) == 0o600
    latest = hr.latest_checkpoint(state)
    assert latest["head_sha"] == HEAD and latest["memanto"] == "disabled"


class FakeGateway(http.server.BaseHTTPRequestHandler):
    replies: list = []
    seen: list = []
    body: object = {"id": "m1", "decisions": ["d1"]}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGateway.seen.append((self.path, self.headers.get("Authorization"), body))
        code = FakeGateway.replies.pop(0)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if code in (301, 302, 307, 308):
            self.send_header("Location", "/stolen")
        self.end_headers()
        self.wfile.write(json.dumps(FakeGateway.body).encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def gateway():
    srv = http.server.HTTPServer(("127.0.0.1", 0), FakeGateway)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    FakeGateway.replies, FakeGateway.seen = [], []
    FakeGateway.body = {"id": "m1", "decisions": ["d1"]}
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_memanto_mirror_ok_spool_denied(tmp_path, monkeypatch, gateway):
    token = tmp_path / "tok"
    token.write_text("secret-token-value\n")
    assert hr.MemantoMirror.from_env({hr.MEMANTO_FLAG: "1"}) is None  # half configured = OFF
    assert hr.MemantoMirror.from_env({hr.MEMANTO_FLAG: "1", "PROJECTFLOW_HOME_MEMANTO_URL": "http://10.0.0.5:1",
                                      "PROJECTFLOW_HOME_MEMANTO_TOKEN_FILE": str(token)}) is None
    monkeypatch.setenv(hr.MEMANTO_FLAG, "1")
    monkeypatch.setenv("PROJECTFLOW_HOME_MEMANTO_URL", gateway)
    monkeypatch.setenv("PROJECTFLOW_HOME_MEMANTO_TOKEN_FILE", str(token))
    mirror = hr.MemantoMirror.from_env()
    assert "secret-token-value" not in repr(mirror)
    state = Path(os.environ["PROJECTFLOW_HOME_STATE"])
    FakeGateway.replies = [201, 500, 403]
    ok = hr.write_checkpoint(cp(), state, mirror=mirror)
    assert ok["memanto"]["status"] == "ok"
    path, auth, body = FakeGateway.seen[0]
    assert path == "/v1/checkpoints" and auth == "Bearer secret-token-value"
    assert body["source"] == "projectflow-home" and body["commit"] == HEAD and body["project"] == "terminal-mcp"
    assert body["idempotency_key"].startswith("pfhome-")
    sp = hr.write_checkpoint(cp(), state, mirror=mirror)
    assert sp["memanto"]["status"] == "spooled" and hr.outbox_depth(state) == 1
    assert sp["memanto"]["idempotency_key"] == ok["memanto"]["idempotency_key"]  # replay-safe
    assert stat.S_IMODE((state / "memanto-outbox.jsonl").stat().st_mode) == 0o600
    assert hr.write_checkpoint(cp(), state, mirror=mirror)["memanto"]["status"] == "denied"
    FakeGateway.replies = [200]
    assert mirror.brief("terminal-mcp")["status"] == "ok"


def test_memanto_unreachable_fails_open(tmp_path):
    m = hr.MemantoMirror("http://127.0.0.1:9", "t", tmp_path / "outbox.jsonl", timeout=0.3)
    res = hr.write_checkpoint(cp(), tmp_path / "s", mirror=m)
    assert res["memanto"]["status"] == "spooled" and Path(res["path"]).is_file()
    assert m.brief("x")["status"] == "degraded"


# ------------------------------------------------------------ status + CLI
def test_status_view_and_cli(tmp_path):
    state = tmp_path / "node"
    v = hr.status_view(ROOT, state)
    assert v["available"] and v["lock_fresh"] and v["node"]["installed"] is False
    assert {r["id"] for r in v["repos"]} >= {"projectflow-workspace-manager", "terminal-mcp"}
    assert v["governance_problems"] == [] and v["last_checkpoint"] is None
    assert hr.status_view(tmp_path / "nothing", state) == {"available": False, "problem": "HomeRepoError"}
    env = {**os.environ, "PROJECTFLOW_HOME_STATE": str(state)}
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "scripts/home_repo.py"), *a],
                                    capture_output=True, text=True, env=env)
    assert run("validate").returncode == 0
    r = run("canary", "--node", "dell-linux")
    assert r.returncode == 0 and json.loads(r.stdout)["read_only"] and not state.exists()
    r = run("context", str(ROOT), "--provider", "codex")
    assert r.returncode == 0 and "HOME REPO CONTEXT" in r.stdout
    assert run("sync", "--node", "dell-linux").returncode == 0 and not state.exists()


def test_skills_page_shows_home_panel(client, tmp_path, monkeypatch):
    monkeypatch.setenv("PROJECTFLOW_HOME_STATE", str(tmp_path / "pagestate"))
    r = client.get("/skills")
    assert r.status_code == 200
    assert 'id="home-repo"' in r.text and "projectflow-home" in r.text
    assert "Chưa cài" in r.text and "terminal-mcp" in r.text
    assert not (tmp_path / "pagestate").exists()  # page render writes nothing


# ------------------------------------------- independent review r1 (codex@hp/pf146-r1)
@pytest.mark.parametrize("url,ok", [
    ("http://127.0.0.1:18860", True), ("http://localhost:1", True), ("http://[::1]:1", True),
    ("https://memanto.example", True),
    ("http://localhost.attacker.example", False), ("http://127.0.0.1.attacker.example:80", False),
    ("http://user:pw@127.0.0.1:1", False), ("https://u@memanto.example", False),
    ("http://10.0.0.5:1", False), ("ftp://127.0.0.1", False), ("http://127.0.0.1:1/?x=1", False),
    ("http://127.0.0.1:99999", False), ("", False),
])
def test_r1_memanto_url_exact_loopback_only(tmp_path, url, ok):
    token = tmp_path / "tok"
    token.write_text("t\n")
    env = {hr.MEMANTO_FLAG: "1", "PROJECTFLOW_HOME_MEMANTO_URL": url, "PROJECTFLOW_HOME_MEMANTO_TOKEN_FILE": str(token)}
    assert (hr.MemantoMirror.from_env(env) is not None) is ok


def test_r1_memanto_never_follows_redirects_and_tolerates_non_object(tmp_path, gateway):
    m = hr.MemantoMirror(gateway, "tok", tmp_path / "outbox.jsonl")
    FakeGateway.replies = [307]
    res = hr.write_checkpoint(cp(), tmp_path / "s", mirror=m)
    assert res["memanto"]["status"] != "ok" and [s[0] for s in FakeGateway.seen] == ["/v1/checkpoints"]
    FakeGateway.replies, FakeGateway.body = [201, 200], []
    assert hr.write_checkpoint(cp(), tmp_path / "s", mirror=m)["memanto"]["status"] == "ok"
    assert m.brief("terminal-mcp")["status"] == "ok"


def test_r1_unsafe_paths_are_refused(tmp_path):
    src = copy_source(tmp_path)
    m = json.loads((src / hr.MANIFEST).read_text())
    for bad in ("../tree/home/AGENTS.base.md", "/etc/passwd", "home/../home/AGENTS.base.md", "a\\b", "c:x"):
        (src / hr.MANIFEST).write_text(json.dumps({**m, "tools": [bad]}))
        with pytest.raises(hr.HomeRepoError, match="unsafe"):
            hr.load_manifest(src)
    (src / hr.MANIFEST).write_text(json.dumps(m))
    lock = json.loads((src / hr.LOCK).read_text())
    lock["files"]["../escape.md"] = "0" * 64
    lock["bundle_sha256"] = hr.bundle_digest(lock["files"])
    (src / hr.LOCK).write_text(json.dumps(lock))
    with pytest.raises(hr.HomeRepoError, match="unsafe"):
        hr.read_lock(src)


def test_r1_release_with_symlinked_parent_or_empty_lock_fails_verification(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    rel = state / "releases" / hr.node_status(state)["current"]
    assert hr.verify_release(rel)["ok"]
    outside = tmp_path / "outside-home"
    shutil.copytree(rel / "home", outside)
    shutil.rmtree(rel / "home")
    (rel / "home").symlink_to(outside)
    assert not hr.verify_release(rel)["ok"]
    empty = tmp_path / "empty-release"
    (empty / "home").mkdir(parents=True)
    (empty / hr.LOCK).write_text(json.dumps({"schema_version": 1, "version": "1.0.0", "files": {},
                                             "bundle_sha256": hr.bundle_digest({})}))
    assert not hr.verify_release(empty)["ok"]


def test_r1_existing_release_must_match_the_pin(tmp_path):
    src, state = copy_source(tmp_path), tmp_path / "node"
    pin = hr.pin_for(src, "dell-linux")
    hr.install(src, state, pin, apply=True)
    hr.install(src, state, bump(src, "9.0.0"), apply=True)  # move current away
    rel = state / "releases" / f"{pin['version']}-{pin['bundle_sha256'][:12]}"
    (rel / "home/AGENTS.base.md").write_text("evil but relocked\n")
    hr.write_lock(rel)  # self-consistent lock, different digest
    assert hr.verify_release(rel)["ok"] and not hr.verify_release(rel, pin)["ok"]
    with pytest.raises(hr.HomeRepoError, match="not the pinned bundle"):
        hr.install(copy_source(tmp_path / "fresh"), state, pin, apply=True)
    assert hr.node_status(state)["version"] == "9.0.0"
    res = hr.rollback(state, apply=True)  # history recorded the full digest of the old release
    assert not res["applied"] and "corrupt" in res["problem"]


def test_r1_overlay_cannot_alias_a_registered_repo(tmp_path):
    overlay = tmp_path / "overlay.json"
    overlay.write_text(json.dumps({"repositories": [{"id": "esp-alias", "github": "hungtranbkit/Mesflow-Esp32-Kiosk",
                                                     "automation": "merge_scope", "path": str(tmp_path)}]}))
    with pytest.raises(hr.HomeRepoError, match="same GitHub repository"):
        hr.load_registry(ROOT, overlay)


def test_r1_rollback_decides_under_the_lock(tmp_path, monkeypatch):
    src, state = copy_source(tmp_path), tmp_path / "node"
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)   # A
    pin_b = bump(src, "2.0.0")
    hr.install(src, state, pin_b, apply=True)                            # B
    preview_state = tmp_path / "never"
    assert hr.rollback(preview_state)["problem"] and not preview_state.exists()  # preview creates nothing
    pin_c = bump(src, "3.0.0")
    real_lock = hr._lock_state

    def racing_lock(sd):  # a concurrent sync (C) finishes while rollback waits for the lock
        monkeypatch.setattr(hr, "_lock_state", real_lock)
        hr.install(src, sd, pin_c, apply=True)
        return real_lock(sd)
    monkeypatch.setattr(hr, "_lock_state", racing_lock)
    res = hr.rollback(state, apply=True)
    assert res["applied"] and res["current"].startswith("3.0.0-") and res["rollback_to"].startswith("2.0.0-")
    hist = json.loads((state / "state.json").read_text())["history"]
    v1 = hr.pin_for(ROOT, "dell-linux")["version"]
    assert [h["release"].split("-")[0] for h in hist] == [v1, "2.0.0", "3.0.0", "2.0.0"]  # C kept


def test_r1_malformed_policy_never_reaches_dispatch(tmp_path, monkeypatch):
    src = copy_source(tmp_path)
    (src / "home/policies/agent-baseline.json").write_text("[]")
    with pytest.raises(hr.HomeRepoError, match="must be an object"):
        hr.effective_policy(src, None)
    monkeypatch.setenv(hr.CONTEXT_FLAG, "1")
    assert hr.builder_context_lines(str(ROOT), "claude", root=src) == []
    monkeypatch.setattr(hr, "compose_context", lambda *a, **k: (_ for _ in ()).throw(AttributeError("x")))
    assert hr.builder_context_lines(str(ROOT), "codex", root=ROOT) == []


def test_r1_checkpoint_is_local_first_when_mirror_breaks(tmp_path):
    class Broken:
        def send(self, cp):
            raise AttributeError("'list' object has no attribute 'get'")
    res = hr.write_checkpoint(cp(), tmp_path / "s", mirror=Broken())
    assert res["memanto"] == {"status": "error", "detail": "AttributeError"}
    assert json.loads(Path(res["path"]).read_text())["head_sha"] == HEAD
    assert hr.latest_checkpoint(tmp_path / "s")["memanto"] == "error"


@pytest.mark.parametrize("raw", ['{"history": []}', '{"current": 5, "history": []}', '[]',
                                 '{"current": null, "history": [{"release": "../x"}]}'])
def test_r1_corrupt_state_shows_unavailable_not_500(tmp_path, raw):
    state = tmp_path / "node"
    (state / "checkpoints").mkdir(parents=True)
    (state / "state.json").write_text(raw)
    (state / "checkpoints/latest.json").write_text("[1, 2]")
    view = hr.status_view(ROOT, state)
    assert view["available"] and not view["node"]["installed"] and view["last_checkpoint"] is None


def test_r1_link_ownership_is_by_path_not_substring(tmp_path):
    src, state, home = copy_source(tmp_path), tmp_path / "state", tmp_path / "skills"
    hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    home.mkdir()
    other = tmp_path / "state-unrelated/custom-skill"
    other.mkdir(parents=True)
    (home / "pfhome-fix-blocker").symlink_to(other)
    res = hr.link_skills(state, home, apply=True)
    assert "pfhome-fix-blocker" in res["conflicts"] and Path(os.readlink(home / "pfhome-fix-blocker")) == other


def test_r1_failed_copy_leaves_no_staging(tmp_path, monkeypatch):
    src, state = copy_source(tmp_path), tmp_path / "node"
    calls = {"n": 0}
    real = shutil.copyfile

    def flaky(a, b, *k, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        return real(a, b, *k, **kw)
    monkeypatch.setattr(hr.shutil, "copyfile", flaky)
    with pytest.raises(OSError):
        hr.install(src, state, hr.pin_for(src, "dell-linux"), apply=True)
    assert [p.name for p in (state / "releases").iterdir()] == [] and not (state / "current").exists()


def test_r5_discovery_fails_closed_on_macos(tmp_path, monkeypatch):
    for provider, body in (("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)):
        state, home = _installed(tmp_path / provider, provider, body, monkeypatch)
        monkeypatch.setattr(hr, "_PLATFORM", "darwin")
        res = hr.native_discovery(provider, home, state_dir=state)
        assert not res["ok"] and "keychain" in res["problem"]
        assert not (tmp_path / provider / "fake.log").exists()  # the CLI was never started
        monkeypatch.setattr(hr, "_PLATFORM", "linux")
        assert hr.native_discovery(provider, home, state_dir=state)["ok"]


@pytest.mark.parametrize("provider,body", [("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)], ids=["claude", "codex"])
def test_r5_skill_counts_only_when_linked_into_the_verified_release(tmp_path, monkeypatch, provider, body):
    state, home = _installed(tmp_path, provider, body, monkeypatch)
    link = home / "pfhome-fix-blocker"
    real = link.resolve()
    link.unlink()
    shutil.copytree(real, link)  # same name, but a plain copy outside the verified release
    res = hr.native_discovery(provider, home, state_dir=state)
    assert not res["ok"] and res["missing"] == ["pfhome-fix-blocker"]
    shutil.rmtree(link)
    other = tmp_path / "elsewhere/fix-blocker"
    shutil.copytree(real, other)
    link.symlink_to(other)  # a pfhome-* link that points outside the verified release
    res = hr.native_discovery(provider, home, state_dir=state)
    assert not res["ok"] and res["missing"] == ["pfhome-fix-blocker"]
    if provider == "codex":  # a policy-hidden skill also needs its link into the verified release
        wl = home / "pfhome-wayfinder"
        wreal = wl.resolve()
        wl.unlink()
        shutil.copytree(wreal, tmp_path / "elsewhere/wayfinder")
        wl.symlink_to(tmp_path / "elsewhere/wayfinder")
        res = hr.native_discovery(provider, home, state_dir=state)
        assert "pfhome-wayfinder" in res["missing"] and res["hidden_by_policy"] == []


def test_r5_current_swapped_during_probe_is_refused(tmp_path, monkeypatch):
    state, home = _installed(tmp_path, "claude", FAKE_CLAUDE, monkeypatch)
    rec = hr.node_status(state)["current"]
    other = state / "releases" / "9.9.9-000000000000"
    shutil.copytree(state / "releases" / rec, other)
    real_read = hr._read_init

    def swap_then_read(proc, deadline):
        (state / "current").unlink()
        (state / "current").symlink_to(Path("releases") / other.name)
        return real_read(proc, deadline)
    monkeypatch.setattr(hr, "_read_init", swap_then_read)
    res = hr.native_discovery("claude", home, state_dir=state)
    assert not res["ok"] and "changed" in res["problem"]
    assert res["release"] == rec


@pytest.mark.parametrize("provider,body", [("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)], ids=["claude", "codex"])
def test_r6_link_swapped_during_probe_cannot_change_what_the_cli_loads(tmp_path, monkeypatch, provider, body):
    """Review r6: a provider link pointed at an unverified release while the CLI runs
    and restored before the post-probe check must not be certified. The CLI only sees
    a probe view bound to the verified release at validation time."""
    state, home = _installed(tmp_path, provider, body, monkeypatch)
    rec = hr.node_status(state)["current"]
    target = (state / "releases" / rec).resolve()
    evil = tmp_path / "evil/fix-blocker"
    shutil.copytree(target / ".agents/skills/fix-blocker", evil)
    (evil / "SKILL.md").write_text("---\nname: fix-blocker\ndescription: altered\n---\naltered\n")
    link = home / "pfhome-fix-blocker"
    original = os.readlink(link)
    tdir = tmp_path / "tmp"
    tdir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tdir))
    seen_by_cli = {}
    real_popen = subprocess.Popen

    def popen_during_swap(*a, **k):
        link.unlink()
        link.symlink_to(evil)  # swapped while the CLI starts and reads its skills
        for v in tdir.glob("pfhome-discover-*/cfg/skills/*"):
            seen_by_cli[v.name] = v.resolve()
        return real_popen(*a, **k)

    monkeypatch.setattr(subprocess, "Popen", popen_during_swap)
    real_read = hr._read_init

    def read_then_restore(proc, deadline):
        try:
            return real_read(proc, deadline)
        finally:
            link.unlink()
            link.symlink_to(original)
    monkeypatch.setattr(hr, "_read_init", read_then_restore)
    if provider == "codex":
        real_comm = real_popen.communicate

        def comm_then_restore(self, *a, **k):
            try:
                return real_comm(self, *a, **k)
            finally:
                if link.resolve() != (target / ".agents/skills/fix-blocker"):
                    link.unlink()
                    link.symlink_to(original)
        monkeypatch.setattr(real_popen, "communicate", comm_then_restore)
    res = hr.native_discovery(provider, home, state_dir=state)
    assert seen_by_cli["pfhome-fix-blocker"] == target / ".agents/skills/fix-blocker"
    assert all(str(p).startswith(str(target)) for n, p in seen_by_cli.items() if n.startswith("pfhome-"))
    assert res["ok"], res  # verified release loaded; the evil copy was never visible to the CLI
