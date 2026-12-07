"""Agentic Factory DEV "New Project Task": prompt validation, RBAC per object,
preview -> confirm idempotency, session pinning, trusted envelope, read-only
receipt contract, and the HTTP routes (sign-in, CSRF, roles).

These are deterministic tests with disposable git repos and a FAKE receiver
health/status; they never start an agent. The real Claude/Codex runs are
recorded separately in docs/AGENTIC_FACTORY_DEV.md."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from app.db import Database
from app.services import agentic_factory_dev as af
from app.services import agentic_factory_projects as afp
from app.services.authz_service import ROLE_LEVEL, AuthzService
from app.services.organization_service import OrganizationService

VI = "Hãy đọc README và tóm tắt dự án.\nDòng thứ hai: kiểm tra tiếng Việt có dấu."


def _git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _env(root):
    tok = root / "secrets" / "t.token"
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text("s3cr3t-token-value\n")
    os.chmod(tok, 0o600)
    return {"AF_DEV_ROOT": str(root), "AF_DEV_TMCP_URL": "http://127.0.0.1:18871/pf/mcp",
            "AF_DEV_TOKEN_FILE": str(tok), "AF_DEV_TMUX_SOCKET": "af-dev-test-projects",
            "AF_DEV_MIN_FREE_GB": "0"}


def _project(root, name="demo"):
    p = root / "projects" / name
    p.mkdir(parents=True)
    _git(p, "init", "-q", "-b", "main")
    (p / "README.md").write_text("demo project\n")
    _git(p, "add", ".")
    _git(p, "-c", "user.email=a@b.invalid", "-c", "user.name=t", "commit", "-qm", "init")
    return p


def _seed(db, root):
    """owner (OWNER), viewer (VIEWER) in org 1; outsider in org 2."""
    ids = {}
    for email in ("owner@x.invalid", "viewer@x.invalid", "outsider@x.invalid"):
        db.execute("INSERT INTO users(email) VALUES(?)", (email,))
        ids[email.split("@")[0]] = db.one("SELECT id FROM users WHERE email=?", (email,))["id"]
    for slug, creator in (("org-a", ids["owner"]), ("org-b", ids["outsider"])):
        db.execute("INSERT INTO organizations(name,slug,created_by_user_id) VALUES(?,?,?)", (slug, slug, creator))
    org_a = db.one("SELECT id FROM organizations WHERE slug='org-a'")["id"]
    org_b = db.one("SELECT id FROM organizations WHERE slug='org-b'")["id"]
    for org, uid, role in ((org_a, ids["owner"], "OWNER"), (org_a, ids["viewer"], "VIEWER"),
                           (org_b, ids["outsider"], "OWNER")):
        db.execute("INSERT INTO organization_members(org_id,user_id,role) VALUES(?,?,?)", (org, uid, role))
    path = _project(root)
    db.execute("INSERT INTO repositories(repo_name,repo_path,default_branch,organization_id) VALUES(?,?,?,?)",
               ("demo", str(path), "main", org_a))
    rid = db.one("SELECT id FROM repositories WHERE repo_path=?", (str(path),))["id"]
    outside = root.parent / f"{root.name}-outside"
    outside.mkdir()
    _git(outside, "init", "-q", "-b", "main")
    db.execute("INSERT INTO repositories(repo_name,repo_path,default_branch,organization_id) VALUES(?,?,?,?)",
               ("outside", str(outside), "main", org_a))
    out_id = db.one("SELECT id FROM repositories WHERE repo_path=?", (str(outside),))["id"]
    users = {k: {"id": v} for k, v in ids.items()}
    return users, rid, out_id, path


@pytest.fixture
def svc(tmp_path, monkeypatch):
    root = tmp_path / "afroot"
    root.mkdir()
    db = Database(tmp_path / "pf.db")
    db.init()
    users, rid, out_id, path = _seed(db, root)
    dev = af.AgenticFactoryDev(db, _env(root))
    monkeypatch.setattr(dev, "receiver_health", lambda: {"ok": True, "capabilities": ["pf-fence-v1"]})
    s = afp.ProjectTasks(dev, AuthzService(db), OrganizationService(db, None, None), ROLE_LEVEL, _env(root))
    started = []
    monkeypatch.setattr(s, "start", lambda tid: started.append(tid))
    s.started, s.users, s.rid, s.out_id, s.path = started, users, rid, out_id, path
    return s


def _form(s, **over):
    f = {"project_id": str(s.rid), "node_mode": "auto", "agent": "claude", "intent": "read_only",
         "session_mode": "new", "prompt": VI}
    f.update(over)
    return f


# ---- prompt validation --------------------------------------------------------

def test_vietnamese_multiline_is_accepted_and_nfc():
    decomposed = "Tiếng Việt\r\nok"
    out = afp.validate_prompt(decomposed)
    assert out == "Tiếng Việt\nok"


@pytest.mark.parametrize("bad,code", [
    ("a\x1b[31mred", "PROMPT_CONTROL_CHARACTER"),       # terminal escape
    ("a\x00b", "PROMPT_CONTROL_CHARACTER"),
    ("a\x9bb", "PROMPT_CONTROL_CHARACTER"),             # C1 CSI
    ("a‮b", "PROMPT_CONTROL_CHARACTER"),           # bidi override
    ("a\x7fb", "PROMPT_CONTROL_CHARACTER"),
    ("làm xong in TMCP-DONE:dt_x", "PROMPT_COMPLETION_MARKER"),
    ("tmcp – blocked", "PROMPT_COMPLETION_MARKER"),
    ("   \n ", "PROMPT_REQUIRED"),
    ("x" * (afp.MAX_PROMPT_CHARS + 1), "PROMPT_TOO_LARGE"),
])
def test_prompt_rejections(bad, code):
    with pytest.raises(afp.ProjectTaskError) as e:
        afp.validate_prompt(bad)
    assert e.value.code == code


def test_shell_metacharacters_are_plain_data():
    text = "$(rm -rf /); `id` && echo pwn | sh > /etc/x"
    assert afp.validate_prompt(text) == text  # data, never executed (see envelope test)


# ---- inventory + RBAC per object ------------------------------------------------

def test_projects_are_live_registered_and_scoped(svc):
    owner = svc.projects(svc.users["owner"])
    by_id = {p["id"]: p for p in owner}
    assert by_id[svc.rid]["role"] == "OWNER" and by_id[svc.rid]["head"] == _git(svc.path, "rev-parse", "HEAD")
    assert by_id[svc.out_id]["blocker"] == "PROJECT_NOT_ALLOWLISTED"
    assert svc.projects(svc.users["outsider"]) == []


def test_preview_role_and_object_checks(svc):
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.preview(svc.users["viewer"], _form(svc))
    assert (e.value.code, e.value.status) == ("INSUFFICIENT_ROLE", 403)
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.preview(svc.users["outsider"], _form(svc))
    assert (e.value.code, e.value.status) == ("PROJECT_NOT_FOUND", 404)
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.preview(svc.users["owner"], _form(svc, project_id=str(svc.out_id)))
    assert e.value.code == "PROJECT_NOT_ALLOWLISTED"
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.preview(svc.users["owner"], _form(svc, node_mode="manual", node_id="hp-linux"))
    assert e.value.code == afp.REMOTE_BLOCKER
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.preview(svc.users["owner"], _form(svc, agent="bash"))
    assert e.value.code == "AGENT_UNSUPPORTED"


def test_offline_or_overloaded_node_blocks_confirmation(svc, monkeypatch):
    monkeypatch.setattr(svc.af, "receiver_health", lambda: {"ok": False, "error": "ConnectError"})
    pv = svc.preview(svc.users["owner"], _form(svc))
    assert pv["preview_id"] is None and "NODE_OFFLINE" in pv["blockers"]
    monkeypatch.setattr(svc.af, "receiver_health", lambda: {"ok": True, "capabilities": []})
    monkeypatch.setattr(svc, "active_count", lambda: 99)
    pv = svc.preview(svc.users["owner"], _form(svc))
    assert pv["preview_id"] is None and "NODE_OVERLOADED" in pv["blockers"]
    svc.min_free_gb = 10**9
    monkeypatch.setattr(svc, "active_count", lambda: 0)
    assert "NODE_DISK_LOW" in svc.preview(svc.users["owner"], _form(svc))["blockers"]


# ---- preview -> confirm ------------------------------------------------------------

def test_confirm_persists_once_and_replay_is_the_same_task(svc):
    owner = svc.users["owner"]
    pv = svc.preview(owner, _form(svc))
    assert pv["preview_id"] and not pv["blockers"]
    fields = {"digest": pv["digest"], **{k: str(pv["payload"].get(k) or "") for k in afp.CONFIRM_FIELDS}}
    first = svc.confirm(owner, pv["preview_id"], fields)
    again = svc.confirm(owner, pv["preview_id"], fields)
    assert again == {"task_id": first["task_id"], "replayed": True} and svc.started == [first["task_id"]]
    spec = svc.spec(first["task_id"])
    assert spec["request_key"] == f"pf:{spec['task_id']}:{spec['task_id']}:0"
    assert spec["base_sha"] == _git(svc.path, "rev-parse", "HEAD") and spec["owner_user_id"] == owner["id"]
    with pytest.raises(sqlite3.DatabaseError):
        svc.store.execute("UPDATE af_task_specs SET intent='code_change' WHERE task_id=?", (spec["task_id"],))
    assert oct(os.stat(svc.store.path).st_mode & 0o777) == "0o600"


def test_confirm_rejects_mismatch_foreign_and_stale(svc):
    owner = svc.users["owner"]
    pv = svc.preview(owner, _form(svc))
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.confirm(owner, pv["preview_id"], {"digest": "0" * 64})
    assert e.value.code == "PREVIEW_PAYLOAD_MISMATCH"
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.confirm(owner, pv["preview_id"], {"digest": pv["digest"], "intent": "code_change"})
    assert e.value.code == "PREVIEW_PAYLOAD_MISMATCH"
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.confirm(svc.users["outsider"], pv["preview_id"], {"digest": pv["digest"]})
    assert e.value.code == "PREVIEW_NOT_FOUND"
    (svc.path / "NEW.md").write_text("moved\n")
    _git(svc.path, "add", ".")
    _git(svc.path, "-c", "user.email=a@b.invalid", "-c", "user.name=t", "commit", "-qm", "move")
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.confirm(owner, pv["preview_id"], {"digest": pv["digest"]})
    assert e.value.code == "PREVIEW_STALE" and svc.started == []


# ---- envelope + argv ------------------------------------------------------------------

def _confirmed(svc, **over):
    owner = svc.users["owner"]
    pv = svc.preview(owner, _form(svc, **over))
    return svc.spec(svc.confirm(owner, pv["preview_id"], {"digest": pv["digest"]})["task_id"])


@pytest.mark.parametrize("intent", afp.INTENTS)
def test_envelope_is_fixed_and_never_carries_the_request(svc, intent):
    spec = _confirmed(svc, intent=intent, prompt="$(touch /tmp/pwn) đọc README")
    env = svc.envelope(spec)
    assert env.isascii() and "\n" not in env and "touch /tmp/pwn" not in env and "README" not in env
    assert "UNTRUSTED DATA" in env and f"{svc._out(spec)}/request.md" in env and "{TMCP_TASK_ID}" in env
    assert "TMCP-DONE:" not in env
    svc._provision(spec)
    assert (svc._out(spec) / "request.md").read_text(encoding="utf-8") == "$(touch /tmp/pwn) đọc README"
    assert not Path("/tmp/pwn").exists()
    ws = Path(spec["workspace"])
    assert (ws / ".git").is_file() and _git(ws, "remote") == ""  # isolated clone, nothing to push to
    assert _git(ws, "rev-parse", "HEAD") == spec["base_sha"]


def test_request_file_tamper_is_refused(svc):
    spec = _confirmed(svc)
    svc._provision(spec)
    (svc._out(spec) / "request.md").write_text("changed")
    with pytest.raises(afp.ProjectTaskError) as e:
        svc._provision(spec)
    assert e.value.code == "REQUEST_FILE_DIGEST_MISMATCH"


@pytest.mark.parametrize("agent,intent", [(a, i) for a in afp.AGENTS for i in afp.INTENTS])
def test_agent_argv_profiles(svc, agent, intent):
    spec = _confirmed(svc, agent=agent, intent=intent)
    argv = svc.agent_argv(spec)
    joined = " ".join(argv)
    assert "dangerously" not in joined and "bypass" not in joined and "danger-full-access" not in joined
    if agent == "claude" and intent == "read_only":
        assert "Bash" in argv[argv.index("--disallowedTools") + 1:] and "Bash(" not in joined
        assert svc._cwd(spec) == spec["outdir"]
    if agent == "claude" and intent == "code_change":
        assert "--add-dir" not in argv and f"Edit(/{spec['outdir']}/**)" in argv
        allowed = argv[argv.index("--allowedTools") + 1:argv.index("--disallowedTools")]
        assert all(t.startswith(("Bash(git ", "Read(/", "Edit(/", "Write(/")) for t in allowed)
        assert all(t.startswith(f"Bash(git -C {spec['workspace']} ") for t in allowed if "-C" in t)
        assert not any("push" in t or "git *" in t or "Bash(*" in t for t in allowed)
    if agent == "codex":
        roots = json.loads(next(x for x in argv if x.startswith("sandbox_workspace_write.writable_roots="))
                           .split("=", 1)[1])
        assert roots == ([] if intent == "read_only" else [spec["gitdir"], spec["outdir"]])
        trust = [x for x in argv if "trust_level" in x]
        assert trust == [f'projects.{json.dumps(svc._cwd(spec))}.trust_level="trusted"']  # only the DEV cwd
        assert argv[:5] == ["codex", "-a", "never", "-s", "workspace-write"]


# ---- sessions: pinned identity, never name-only --------------------------------------

def _session_row(svc, spec, **over):
    row = {"name": spec["session_name"], "owner_user_id": spec["owner_user_id"], "node_id": afp.NODE_ID,
           "agent": spec["agent"], "repository_id": spec["repository_id"], "intent": spec["intent"],
           "workspace": spec["workspace"], "gitdir": spec["gitdir"], "outdir": spec["outdir"],
           "branch": spec["branch"], "created_task_id": spec["task_id"], "tmux_identity": "$1 100 42",
           "created_at": 0, "retired": None}
    row.update(over)
    return row


def test_session_eligibility_reasons(svc, monkeypatch):
    spec = _confirmed(svc)
    owner = svc.users["owner"]
    svc.db.execute("UPDATE tasks SET status='DONE' WHERE id=?", (spec["task_id"],))
    monkeypatch.setattr(svc, "_tmux_identity", lambda name: "$1 100 42")

    class Pane:
        stdout = "  ⏵⏵ accept edits on (shift+tab to cycle)"
        returncode = 0
    monkeypatch.setattr(svc.af, "_tmux", lambda *a, **k: Pane())
    check = lambda row, **kw: svc.session_check(row, **{**dict(user=owner, repository_id=svc.rid, agent="claude",
                                                                 intent="read_only", node_id=afp.NODE_ID), **kw})
    assert check(_session_row(svc, spec)) is None
    assert check(_session_row(svc, spec, owner_user_id=999)) == "SESSION_FOREIGN_OWNER"
    assert check(_session_row(svc, spec), agent="codex") == "SESSION_AGENT_MISMATCH"
    assert check(_session_row(svc, spec), intent="code_change") == "SESSION_INTENT_MISMATCH"
    assert check(_session_row(svc, spec), repository_id=svc.out_id) == "SESSION_PROJECT_MISMATCH"
    assert check(_session_row(svc, spec, tmux_identity="$9 999 1")) == "SESSION_IDENTITY_MISMATCH"
    svc.db.execute("UPDATE tasks SET status='RUNNING' WHERE id=?", (spec["task_id"],))
    assert check(_session_row(svc, spec)) == "SESSION_TASK_ACTIVE"
    svc.db.execute("UPDATE tasks SET status='DONE' WHERE id=?", (spec["task_id"],))
    Pane.stdout = "Do you want to proceed? 1. Yes"
    assert check(_session_row(svc, spec)) == "SESSION_NOT_IDLE"
    monkeypatch.setattr(svc, "_tmux_identity", lambda name: None)
    assert check(_session_row(svc, spec)) == "SESSION_GONE"


def test_reuse_of_unknown_or_foreign_session_is_refused(svc):
    with pytest.raises(afp.ProjectTaskError) as e:
        svc.preview(svc.users["owner"], _form(svc, session_mode="reuse", session_name="agent-af-4"))
    assert e.value.code == "SESSION_NOT_FOUND"  # an unregistered (e.g. production/other) session is never adopted


# ---- read-only receipt contract -----------------------------------------------------------

def _ro_done(svc, monkeypatch):
    spec = _confirmed(svc)
    svc._provision(spec)
    row = {"tmcp_task_id": "dt_test", "request_key": spec["request_key"]}
    monkeypatch.setattr(svc.af, "tmcp_status", lambda tid: {"state": "DONE", "receipts": {
        "input_sent_at": 1, "execution_accepted_at": 2}})
    out = svc._out(spec)
    (out / "result.md").write_text("Tóm tắt: dự án demo.\n", encoding="utf-8")
    (out / "report.json").write_text(json.dumps({
        "request_key": spec["request_key"], "pf_task_id": spec["task_id"], "attempt": 0, "tmcp_task_id": "dt_test",
        "branch": spec["branch"], "worktree": spec["workspace"], "intent": "read_only", "commit": None}))
    return spec, row


def test_read_only_verified_receipt(svc, monkeypatch):
    spec, row = _ro_done(svc, monkeypatch)
    res = svc._verify_read_only(spec, row)
    assert res["outcome"] == "DONE" and res["contract"] == "AF_DEV_READ_ONLY_RECEIPT_V1"
    assert svc.db.one("SELECT status FROM tasks WHERE id=?", (spec["task_id"],))["status"] == "DONE"


def test_read_only_write_is_a_violation(svc, monkeypatch):
    spec, row = _ro_done(svc, monkeypatch)
    (Path(spec["workspace"]) / "README.md").write_text("tampered\n")
    assert svc._verify_read_only(spec, row)["code"] == "READ_ONLY_VIOLATION_WRITE"


def test_read_only_commit_is_a_violation(svc, monkeypatch):
    spec, row = _ro_done(svc, monkeypatch)
    ws = Path(spec["workspace"])
    (ws / "x.txt").write_text("x")
    _git(ws, "add", "x.txt")
    _git(ws, "commit", "-qm", "sneaky")
    assert svc._verify_read_only(spec, row)["code"] == "READ_ONLY_VIOLATION_COMMIT"


def test_read_only_report_identity_must_match(svc, monkeypatch):
    spec, row = _ro_done(svc, monkeypatch)
    rp = svc._out(spec) / "report.json"
    rep = json.loads(rp.read_text())
    rep["tmcp_task_id"] = "dt_other"
    rp.write_text(json.dumps(rep))
    assert svc._verify_read_only(spec, row)["code"] == "REPORT_MISMATCH:tmcp_task_id"


def test_read_only_needs_execution_receipts(svc, monkeypatch):
    spec, row = _ro_done(svc, monkeypatch)
    monkeypatch.setattr(svc.af, "tmcp_status", lambda tid: {"state": "DONE", "receipts": {}})
    assert svc._verify_read_only(spec, row)["code"] == "EXECUTION_EVIDENCE_MISSING"


# ---- HTTP: sign-in, CSRF, roles ------------------------------------------------------------

@pytest.fixture
def web(git_repo, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from app.config import Settings
    from app.services import auth_service as auth
    from tests.conftest import build_client, cleanup_test_client
    import secrets as _s
    root_dir, _ = git_repo
    afroot = tmp_path / "afroot"
    afroot.mkdir()
    monkeypatch.setenv(af.ENV_FLAG, "1")
    for k, v in _env(afroot).items():
        monkeypatch.setenv(k, v)
    settings = Settings(root_dir, "127.0.0.1", 8765, tmp_path / "auth.db", 30, configured_state_dir=tmp_path / "st",
                        auth_mode="required", session_secret="x" * 48,
                        secret_encryption_keys=(Fernet.generate_key().decode(),))
    db = Database(tmp_path / "auth.db")
    db.init()
    users, rid, _, _ = _seed(db, afroot)
    clients = []

    def login(email):
        c = build_client(settings)
        clients.append(c)
        svc = c.app.state.agentic_factory_projects
        svc.af.receiver_health = lambda: {"ok": True, "capabilities": ["pf-fence-v1"]}
        svc.start = lambda tid: None
        raw = _s.token_urlsafe(32)
        u = db.one("SELECT id,email FROM users WHERE email=?", (email,))
        db.execute("INSERT INTO login_tokens(user_id,email,token_hash,expires_at) VALUES(?,?,?,?)",
                   (u["id"], u["email"], auth._hash_token(raw),
                    auth._iso(auth._now() + timedelta(minutes=10))))
        page = c.get(f"/auth/verify?token={raw}").text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        assert c.post("/auth/verify", data={"token": raw, "csrf_token": csrf},
                      follow_redirects=False).status_code == 303
        return c

    def csrf_of(c):
        return re.search(r'var CSRF_TOKEN = "([^"]+)"', c.get("/agentic-factory").text).group(1)

    yield {"login": login, "csrf": csrf_of, "rid": rid, "settings": settings}
    for c in clients:
        cleanup_test_client(c)


def _post_form(rid, **over):
    f = {"project_id": str(rid), "node_mode": "auto", "agent": "codex", "intent": "read_only",
         "session_mode": "new", "prompt": VI}
    f.update(over)
    return f


def test_http_flow_owner_preview_confirm_replay(web):
    c = web["login"]("owner@x.invalid")
    page = c.get("/agentic-factory")
    assert page.status_code == 200 and "New Project Task" in page.text and "REMOTE_DEV_SURFACE_ABSENT" in page.text
    token = web["csrf"](c)
    r = c.post("/agentic-factory/projects/preview", data={**_post_form(web["rid"]), "csrf_token": token})
    assert r.status_code == 200 and "Confirm and dispatch" in r.text
    assert "Hãy đọc README" in r.text  # echoed, escaped, in the textarea only
    pid = re.search(r'name="preview_id" value="([^"]+)"', r.text).group(1)
    dg = re.search(r'name="digest" value="([^"]+)"', r.text).group(1)
    r1 = c.post("/agentic-factory/projects/confirm", data={"preview_id": pid, "digest": dg, "csrf_token": token},
                follow_redirects=False)
    r2 = c.post("/agentic-factory/projects/confirm", data={"preview_id": pid, "digest": dg, "csrf_token": token},
                follow_redirects=False)
    assert r1.status_code == r2.status_code == 303 and r1.headers["location"] == r2.headers["location"]
    tasks = c.get("/agentic-factory/projects.json").json()["tasks"]
    assert len(tasks) == 1 and tasks[0]["spec"]["agent"] == "codex"
    assert "repo_path" not in tasks[0]["spec"]


def test_http_csrf_unauthenticated_viewer_outsider(web):
    owner = web["login"]("owner@x.invalid")
    web["csrf"](owner)
    assert owner.post("/agentic-factory/projects/preview", data={**_post_form(web["rid"]),
                                                                 "csrf_token": "forged"}).status_code == 403
    assert owner.post("/agentic-factory/projects/preview", data=_post_form(web["rid"])).status_code == 403
    viewer = web["login"]("viewer@x.invalid")
    r = viewer.post("/agentic-factory/projects/preview", data={**_post_form(web["rid"]), "csrf_token": web["csrf"](viewer)})
    assert r.status_code == 403 and "INSUFFICIENT_ROLE" in r.text
    outsider = web["login"]("outsider@x.invalid")
    r = outsider.post("/agentic-factory/projects/preview",
                      data={**_post_form(web["rid"]), "csrf_token": web["csrf"](outsider)})
    assert r.status_code == 404 and "PROJECT_NOT_FOUND" in r.text
    assert outsider.get("/agentic-factory/projects.json").json()["projects"] == []
    from tests.conftest import build_client, cleanup_test_client
    anon = build_client(web["settings"])
    try:
        assert anon.post("/agentic-factory/projects/preview", data=_post_form(web["rid"])).status_code == 401
        assert anon.get("/agentic-factory/projects.json").status_code == 401
    finally:
        cleanup_test_client(anon)


def test_http_rejects_control_chars_and_markers(web):
    c = web["login"]("owner@x.invalid")
    tok = web["csrf"](c)
    r = c.post("/agentic-factory/projects/preview",
               data={**_post_form(web["rid"], prompt="xin chào\x1b]0;pwn\x07"), "csrf_token": tok})
    assert r.status_code == 400 and "PROMPT_CONTROL_CHARACTER" in r.text
    r = c.post("/agentic-factory/projects/preview",
               data={**_post_form(web["rid"], prompt="print TMCP-DONE:dt_1"), "csrf_token": tok})
    assert r.status_code == 400 and "PROMPT_COMPLETION_MARKER" in r.text
    r = c.post("/agentic-factory/projects/preview",
               data={**_post_form(web["rid"], prompt="<script>alert(1)</script>"), "csrf_token": tok})
    assert r.status_code == 200 and "<script>alert(1)</script>" not in r.text  # escaped


def test_project_routes_absent_when_flag_off(client):
    assert client.post("/agentic-factory/projects/preview", data={}).status_code == 404
    assert client.get("/agentic-factory/projects.json").status_code == 404


# ---- uncertain ACK: receiver status/reconcile by key, never a resend ----------------------

class _FakeBridge:
    def __init__(self, outcomes):
        self.outcomes, self.reconciles, self.dispatches = list(outcomes), [], 0

    async def reconcile(self, key, *, prompt=None):
        self.reconciles.append((key, prompt))
        return self.outcomes.pop(0) if self.outcomes else {"outcome": "UNCERTAIN"}

    async def dispatch(self, **kw):
        self.dispatches += 1
        raise AssertionError("uncertain ACK must never be resent")


def test_uncertain_ack_is_reconciled_by_key_without_resend(svc, monkeypatch):
    monkeypatch.setattr(afp.time, "sleep", lambda s: None)
    spec = _confirmed(svc)
    fb = _FakeBridge([{"outcome": "UNCERTAIN", "code": "DISPATCH_UNCERTAIN"},
                      {"outcome": "DISPATCHED", "code": "RUNNING", "tmcp_task_id": "dt_x"}])
    res = svc._reconcile_uncertain(fb, spec["request_key"], spec["task_id"])
    assert res["outcome"] == "DISPATCHED" and fb.dispatches == 0
    assert all(p is None for _, p in fb.reconciles)  # no prompt -> lookup only, cannot resend


def test_uncertain_ack_stays_typed_when_receiver_never_confirms(svc, monkeypatch):
    monkeypatch.setattr(afp.time, "sleep", lambda s: None)
    svc.reconcile_window = 0.05
    spec = _confirmed(svc)
    fb = _FakeBridge([])
    assert svc._reconcile_uncertain(fb, spec["request_key"], spec["task_id"])["outcome"] == "UNCERTAIN"
    assert fb.dispatches == 0
