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
    assert st["installed"] and st["verified"] and st["version"] == pin1["version"] and not st["rollback_available"]
    assert stat.S_IMODE((state / "state.json").stat().st_mode) == 0o600
    pin2 = bump(src, "9.1.0")
    hr.install(src, state, pin2, apply=True)
    assert hr.node_status(state)["version"] == "9.1.0"
    assert (state / "current/home/AGENTS.base.md").read_text() == "v9.1.0\n"
    preview = hr.rollback(state)
    assert not preview["applied"] and preview["rollback_to"].startswith(pin1["version"] + "-")
    assert hr.node_status(state)["version"] == "9.1.0"
    assert hr.rollback(state, apply=True)["applied"]
    st = hr.node_status(state)
    assert st["version"] == pin1["version"] and st["verified"]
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

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGateway.seen.append((self.path, self.headers.get("Authorization"), body))
        code = FakeGateway.replies.pop(0)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"id": "m1", "decisions": ["d1"]}).encode())

    def log_message(self, *a):
        pass


@pytest.fixture
def gateway():
    srv = http.server.HTTPServer(("127.0.0.1", 0), FakeGateway)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    FakeGateway.replies, FakeGateway.seen = [], []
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
