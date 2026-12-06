"""ProjectFlow Home Repo pattern: one versioned bundle of shared agent rules,
policies, skills, tools and templates, consumed by every registered repo.

Pieces (docs/HOME_REPO_PATTERN.md):
- bundle: home/HOME.json lists the files; home/home.lock.json pins each file's
  sha256 plus one bundle digest. Skills are referenced in place (.agents/skills).
- registry: config/home_repo/repos.json (public) + an optional local overlay
  outside git for private repositories. Must agree with governance policy.
- context: per task, a provider-specific (claude|codex) context block. Repo
  instructions always win; home policy is deny-only and grants nothing.
- node sync: install a pinned bundle into releases/<version>-<digest12>, switch
  an atomic `current` symlink, keep history for rollback. Dry-run unless apply.
- checkpoint: handoff JSON (templates/agent-handoff.md fields), redacted, 0600,
  optionally mirrored to the Memanto gateway (flag-gated, fail-open, outbox).
- status: read-only view for the Skills Center dashboard; no network calls.

Nothing here dispatches, merges, deploys, edits a managed repo, or touches a
running agent session.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.secret_redaction import redact

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = "home/HOME.json"
LOCK = "home/home.lock.json"
REGISTRY = "config/home_repo/repos.json"
PINS = "config/home_repo/pins.json"
GOVERNANCE = "config/governance/policy.json"
PROVIDERS = ("claude", "codex")
AUTOMATION = ("merge_scope", "pr_only", "read_only")
REASONS = ("end", "interrupt", "handoff", "progress")
MAX_FILE = 512 * 1024
MAX_FILES = 400
ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
GH_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
VER_RE = re.compile(r"\d+\.\d+\.\d+\Z")
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
RELEASE_RE = re.compile(r"\d+\.\d+\.\d+-[0-9a-f]{12}\Z")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
OWNED_PREFIX = "pfhome-"
MEMANTO_FLAG = "PROJECTFLOW_HOME_MEMANTO"
CONTEXT_FLAG = "PROJECTFLOW_HOME_CONTEXT"


class HomeRepoError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "on", "yes"}


def default_state_dir(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("PROJECTFLOW_HOME_STATE"):
        return Path(env["PROJECTFLOW_HOME_STATE"]).expanduser()
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(base) / "projectflow-home"


def default_local_registry(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("PROJECTFLOW_HOME_REPOS_LOCAL"):
        return Path(env["PROJECTFLOW_HOME_REPOS_LOCAL"]).expanduser()
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "projectflow-home" / "repos.local.json"


def _read_json(path: Path, limit: int = MAX_FILE) -> Any:
    if path.is_symlink() or not path.is_file():
        raise HomeRepoError(f"missing or non-regular file: {path.name}")
    if path.stat().st_size > limit:
        raise HomeRepoError(f"file too large: {path.name}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise HomeRepoError(f"invalid JSON: {path.name}") from exc


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_rel(rel: Any) -> str:
    """A bundle path: relative POSIX, normalised, no `..`, no absolute/drive/backslash."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\0" in rel or rel.startswith("/"):
        raise HomeRepoError(f"unsafe bundle path: {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        raise HomeRepoError(f"unsafe bundle path: {rel!r}")
    return rel


def _no_symlink_chain(base: Path, rel: str) -> Path:
    """base/rel where no component below base (directories or the file) is a symlink."""
    cur = base
    for part in _safe_rel(rel).split("/"):
        cur = cur / part
        if cur.is_symlink():
            raise HomeRepoError(f"symlink in bundle path: {rel}")
    return cur


def _inside(root: Path, path: Path) -> Path:
    resolved = path.resolve(strict=True)
    if resolved != root and root not in resolved.parents:
        raise HomeRepoError(f"path escapes root: {path}")
    return resolved


# --------------------------------------------------------------------- bundle
def load_manifest(root: Path = ROOT) -> dict:
    data = _read_json(root / MANIFEST)
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise HomeRepoError("unsupported manifest schema")
    if data.get("name") != "projectflow-home" or not VER_RE.fullmatch(str(data.get("version", ""))):
        raise HomeRepoError("manifest identity/version invalid")
    for key in ("policies", "skills", "tools", "templates"):
        if not isinstance(data.get(key), list) or not all(isinstance(v, str) and v for v in data[key]):
            raise HomeRepoError(f"manifest {key} must be a list of strings")
    for rel in [data.get("agents_base"), *data["policies"], *data["tools"], *data["templates"]]:
        _safe_rel(rel)
    if not all(ID_RE.fullmatch(s) for s in data["skills"]):
        raise HomeRepoError("invalid skill id")
    providers = data.get("providers")
    if not isinstance(providers, dict) or set(providers) != set(PROVIDERS):
        raise HomeRepoError("providers must be exactly claude and codex")
    return data


def bundle_files(root: Path = ROOT, manifest: dict | None = None) -> list[str]:
    """Every file in the bundle, sorted, repo-relative. Symlinks are refused
    (a symlinked file could smuggle content from outside the checkout)."""
    root = root.resolve(strict=True)
    manifest = manifest or load_manifest(root)
    rels = [MANIFEST, manifest["agents_base"], *manifest["policies"], *manifest["tools"], *manifest["templates"]]
    for skill in manifest["skills"]:
        sdir = root / ".agents/skills" / skill
        if sdir.is_symlink() or not (sdir / "SKILL.md").is_file():
            raise HomeRepoError(f"skill missing: {skill}")
        for p in sorted(sdir.rglob("*")):
            if p.is_symlink():
                raise HomeRepoError(f"symlink inside skill {skill}: {p.name}")
            if p.is_file() and "__pycache__" not in p.parts:
                rels.append(p.relative_to(root).as_posix())
    out = sorted(set(rels))
    if len(out) > MAX_FILES:
        raise HomeRepoError("bundle has too many files")
    for rel in out:
        p = _no_symlink_chain(root, rel)
        if not p.is_file():
            raise HomeRepoError(f"bundle file missing or symlink: {rel}")
        _inside(root, p)
        if p.stat().st_size > MAX_FILE:
            raise HomeRepoError(f"bundle file too large: {rel}")
    return out


def bundle_digest(files: dict[str, str]) -> str:
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(f"{rel}\0{files[rel]}\n".encode())
    return h.hexdigest()


def compute_lock(root: Path = ROOT) -> dict:
    root = root.resolve(strict=True)
    manifest = load_manifest(root)
    files = {rel: _sha256_file(root / rel) for rel in bundle_files(root, manifest)}
    return {"schema_version": 1, "name": manifest["name"], "version": manifest["version"],
            "bundle_sha256": bundle_digest(files), "files": files}


def read_lock(root: Path = ROOT) -> dict:
    data = _read_json(root / LOCK)
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("files"), dict):
        raise HomeRepoError("invalid lock")
    if not HEX64.fullmatch(str(data.get("bundle_sha256", ""))):
        raise HomeRepoError("invalid lock digest")
    for rel, digest in data["files"].items():
        _safe_rel(rel)
        if rel == LOCK or not HEX64.fullmatch(str(digest)):
            raise HomeRepoError(f"invalid lock entry: {rel}")
    if MANIFEST not in data["files"] or not VER_RE.fullmatch(str(data.get("version", ""))):
        raise HomeRepoError("lock does not cover the manifest")
    if bundle_digest(data["files"]) != data["bundle_sha256"]:
        raise HomeRepoError("lock digest does not match its file list")
    return data


def check_lock(root: Path = ROOT) -> dict:
    """Fresh = the committed lock equals what the checkout actually contains."""
    computed = compute_lock(root)
    try:
        committed = read_lock(root)
    except HomeRepoError as exc:
        return {"fresh": False, "reason": str(exc), "computed": computed["bundle_sha256"]}
    drift = sorted(set(computed["files"]) ^ set(committed["files"]) |
                   {k for k in computed["files"] if committed["files"].get(k) != computed["files"][k]})
    fresh = not drift and committed["version"] == computed["version"]
    return {"fresh": fresh, "version": computed["version"], "bundle_sha256": computed["bundle_sha256"],
            "committed_sha256": committed["bundle_sha256"], "drift": drift[:50]}


def write_lock(root: Path = ROOT) -> dict:
    lock = compute_lock(root)
    (root / LOCK).write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return lock


def load_pins(root: Path = ROOT) -> dict:
    data = _read_json(root / PINS)
    channels = data.get("channels") if isinstance(data, dict) else None
    if not isinstance(channels, dict) or not channels:
        raise HomeRepoError("pins: channels missing")
    for name, pin in channels.items():
        if not ID_RE.fullmatch(name) or not isinstance(pin, dict):
            raise HomeRepoError("pins: bad channel")
        if not VER_RE.fullmatch(str(pin.get("version", ""))) or not HEX64.fullmatch(str(pin.get("bundle_sha256", ""))):
            raise HomeRepoError(f"pins: channel {name} needs version + bundle_sha256")
    nodes = data.get("nodes", {})
    if not isinstance(nodes, dict) or any(c not in channels for c in nodes.values()):
        raise HomeRepoError("pins: node points to an unknown channel")
    return data


def pin_for(root: Path, node: str | None = None, channel: str | None = None) -> dict:
    pins = load_pins(root)
    name = channel or pins.get("nodes", {}).get(node or "", "") or pins.get("default_channel", "stable")
    if name not in pins["channels"]:
        raise HomeRepoError(f"unknown channel {name}")
    return {"channel": name, **pins["channels"][name]}


# ------------------------------------------------------------------- registry
def _validate_repo_entry(entry: Any, source: str) -> dict:
    if not isinstance(entry, dict):
        raise HomeRepoError(f"{source}: entry must be an object")
    rid, gh = entry.get("id"), entry.get("github")
    if not isinstance(rid, str) or not ID_RE.fullmatch(rid):
        raise HomeRepoError(f"{source}: invalid id")
    if not isinstance(gh, str) or not GH_RE.fullmatch(gh):
        raise HomeRepoError(f"{source}: invalid github for {rid}")
    if entry.get("automation") not in AUTOMATION:
        raise HomeRepoError(f"{source}: invalid automation for {rid}")
    deny = entry.get("extra_deny", [])
    if not isinstance(deny, list) or not all(isinstance(d, str) and ID_RE.fullmatch(d) for d in deny):
        raise HomeRepoError(f"{source}: invalid extra_deny for {rid}")
    if "grants" in entry or "allow" in entry:
        raise HomeRepoError(f"{source}: {rid}: the registry cannot grant permissions")
    path = entry.get("path")
    if path is not None and not isinstance(path, str):
        raise HomeRepoError(f"{source}: invalid path for {rid}")
    return {"id": rid, "github": gh, "default_branch": str(entry.get("default_branch") or "main"),
            "channel": str(entry.get("channel") or "stable"), "automation": entry["automation"],
            "extra_deny": list(deny), "path": path, "source": source}


def load_registry(root: Path = ROOT, local: Path | None = None, *, include_local: bool = True) -> list[dict]:
    data = _read_json(root / REGISTRY)
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("repositories"), list):
        raise HomeRepoError("registry schema invalid")
    entries = [_validate_repo_entry(e, "public") for e in data["repositories"]]
    if any(e["path"] for e in entries):
        raise HomeRepoError("public registry must not contain machine-local paths")
    if include_local:
        lp = local if local is not None else default_local_registry()
        if lp.exists():
            ldata = _read_json(lp)
            if not isinstance(ldata, dict) or not isinstance(ldata.get("repositories"), list):
                raise HomeRepoError("local registry schema invalid")
            for e in ldata["repositories"]:
                entry = _validate_repo_entry(e, "local")
                base = next((x for x in entries if x["id"] == entry["id"]), None)
                if base is None:
                    entries.append(entry)
                    continue
                # Local overlay may add a path or extra restrictions; it can never
                # change identity or relax automation.
                if entry["github"] != base["github"]:
                    raise HomeRepoError(f"local overlay changes github of {entry['id']}")
                rank = {a: i for i, a in enumerate(AUTOMATION)}
                if rank[entry["automation"]] < rank[base["automation"]]:
                    raise HomeRepoError(f"local overlay relaxes automation of {entry['id']}")
                base.update(path=entry["path"] or base["path"], automation=entry["automation"],
                            extra_deny=sorted(set(base["extra_deny"]) | set(entry["extra_deny"])))
    ids = [e["id"] for e in entries]
    if len(ids) != len(set(ids)):
        raise HomeRepoError("duplicate repository id")
    ghs = [e["github"].lower() for e in entries]
    if len(ghs) != len(set(ghs)):
        # an alias id for the same GitHub repo could carry weaker automation/denies
        raise HomeRepoError("two registry entries name the same GitHub repository")
    return entries


def check_registry_against_governance(root: Path = ROOT) -> list[str]:
    """Problems where the public registry disagrees with governance policy."""
    gov = _read_json(root / GOVERNANCE)
    problems = []
    for e in load_registry(root, include_local=False):
        gh = e["github"]
        if gh in gov.get("read_only", []) and e["automation"] != "read_only":
            problems.append(f"{e['id']}: governance read_only but registry {e['automation']}")
        if e["automation"] == "merge_scope" and gh not in gov.get("merge_scope", []):
            problems.append(f"{e['id']}: registry merge_scope but not in governance merge_scope")
        if gh in gov.get("merge_scope", []) and e["automation"] != "merge_scope":
            problems.append(f"{e['id']}: governance merge_scope but registry {e['automation']}")
    return problems


def find_repo(registry: list[dict], repo_id: str | None = None, path: Path | None = None) -> dict | None:
    if repo_id:
        return next((e for e in registry if e["id"] == repo_id), None)
    if path is not None:
        rp = path.resolve()
        by_path = next((e for e in registry if e["path"] and Path(e["path"]).expanduser().resolve() == rp), None)
        return by_path or next((e for e in registry if e["id"] == rp.name), None)
    return None


# ------------------------------------------------------------------- policies
def effective_policy(root: Path, repo: dict | None) -> dict:
    manifest = load_manifest(root)
    deny: set[str] = set()
    versions = []
    for rel in manifest["policies"]:
        pol = _read_json(root / rel)
        if not isinstance(pol, dict):
            raise HomeRepoError(f"policy {rel} must be an object")
        if pol.get("grants"):
            raise HomeRepoError(f"policy {rel} tries to grant permissions")
        rules = pol.get("deny", [])
        if not isinstance(rules, list) or not all(isinstance(d, str) and ID_RE.fullmatch(d) for d in rules):
            raise HomeRepoError(f"policy {rel}: deny must be a list of ids")
        deny |= set(rules)
        versions.append(f"{pol.get('id')}@{pol.get('version')}")
    extra = set(repo["extra_deny"]) if repo else set()
    return {"deny": sorted(deny | extra), "repo_extra_deny": sorted(extra), "grants": [],
            "policies": versions, "precedence": "repository instructions and permissions win; home only adds restrictions"}


# -------------------------------------------------------------------- context
def _file_fact(path: Path) -> dict | None:
    if path.is_symlink() or not path.is_file():
        return None
    return {"file": path.name, "sha256": _sha256_file(path), "bytes": path.stat().st_size}


def compose_context(repo_path: Path, provider: str, *, root: Path = ROOT, repo_id: str | None = None,
                    registry: list[dict] | None = None, memory: dict | None = None) -> dict:
    """What an agent should load for a task in `repo_path`. Repository files are
    referenced by digest, never rewritten; nothing is installed or granted."""
    if provider not in PROVIDERS:
        raise HomeRepoError("provider must be claude or codex")
    manifest = load_manifest(root)
    registry = load_registry(root) if registry is None else registry
    repo_path = Path(repo_path).resolve()
    entry = find_repo(registry, repo_id, repo_path)
    prov = manifest["providers"][provider]
    instructions = [f for name in prov["instructions"] if (f := _file_fact(repo_path / name))]
    repo_skills_dir = repo_path / prov["skills_dir"]
    repo_skills = sorted(p.name for p in repo_skills_dir.iterdir()) if repo_skills_dir.is_dir() else []
    home_skills = [{"id": s, "shadowed_by_repo": s in repo_skills,
                    "source": "repository" if s in repo_skills else "home"} for s in manifest["skills"]]
    lock = check_lock(root)
    ctx = {
        "home": {"name": manifest["name"], "version": manifest["version"],
                 "bundle_sha256": lock.get("bundle_sha256"), "lock_fresh": lock["fresh"]},
        "provider": provider,
        "repo": ({k: entry[k] for k in ("id", "github", "automation", "channel")} if entry
                 else {"id": repo_id or repo_path.name, "registered": False}),
        "instructions": instructions,
        "project_context": _file_fact(repo_path / "PROJECT_CONTEXT.md"),
        "skills": {"repository": repo_skills, "home": home_skills},
        "policy": effective_policy(root, entry),
        "memory": memory or {"status": "not_requested"},
    }
    return ctx


def render_context(ctx: dict, *, root: Path = ROOT) -> str:
    manifest = load_manifest(root)
    home = ctx["home"]
    lines = [f"## HOME REPO CONTEXT ({home['name']} v{home['version']}, bundle {str(home['bundle_sha256'])[:12]})",
             "Repository instructions below/at the repo root WIN over this block. Home rules only add restrictions and grant nothing."]
    if not home["lock_fresh"]:
        lines.append("WARNING: home bundle lock is stale; treat home rules as advisory.")
    repo = ctx["repo"]
    lines.append(f"- Repository: {repo['id']}" + (f" (automation={repo['automation']})" if "automation" in repo else " (not registered)"))
    if ctx["instructions"]:
        lines.append("- Read first: " + ", ".join(f"{i['file']} sha256 {i['sha256'][:12]}" for i in ctx["instructions"]))
    if ctx["project_context"]:
        lines.append("- Then read PROJECT_CONTEXT.md (living handoff); live code/git/CI beat it on conflict.")
    lines.append("- Denied (home + repo): " + ", ".join(ctx["policy"]["deny"]))
    home_only = [s["id"] for s in ctx["skills"]["home"] if not s["shadowed_by_repo"]]
    if home_only:
        lines.append("- Home skills available: " + ", ".join(home_only))
    lines.append("- At exit/handoff: python scripts/home_repo.py checkpoint (fields of templates/agent-handoff.md).")
    mem = ctx.get("memory") or {}
    if mem.get("status") == "ok":
        lines.append("- MEMORY IS NOT LIVE TRUTH. Hints: " + "; ".join(
            str(d)[:200] for d in (mem.get("decisions") or [])[:5]))
    base = (root / manifest["agents_base"]).read_text(encoding="utf-8")[:4000].strip()
    lines += ["", base, ""]
    return "\n".join(lines)


def builder_context_lines(repo_path: str | Path | None, agent: str | None, *, root: Path = ROOT) -> list[str]:
    """Builder prompt hook. OFF unless PROJECTFLOW_HOME_CONTEXT=1. Fails closed
    to nothing: a broken home bundle never blocks or alters a dispatch."""
    if not _truthy(os.environ.get(CONTEXT_FLAG)) or not repo_path:
        return []
    provider = {"claude": "claude", "claude-code": "claude", "codex": "codex"}.get(str(agent or "").lower())
    if provider is None:
        return []
    try:
        return render_context(compose_context(Path(repo_path), provider, root=root), root=root).splitlines() + [""]
    except Exception:  # noqa: BLE001 - optional prompt add-on: any failure adds nothing, never blocks dispatch
        return []


# ------------------------------------------------------------------ node sync
def _state(state_dir: Path) -> dict:
    p = state_dir / "state.json"
    if not p.exists():
        return {"schema_version": 1, "current": None, "history": []}
    data = _read_json(p)
    if not isinstance(data, dict) or not isinstance(data.get("history"), list) or "current" not in data:
        raise HomeRepoError("node state corrupt")
    cur = data["current"]
    if cur is not None and not (isinstance(cur, str) and RELEASE_RE.fullmatch(cur)):
        raise HomeRepoError("node state corrupt")
    for h in data["history"]:
        if not isinstance(h, dict) or not isinstance(h.get("release"), str) or not RELEASE_RE.fullmatch(h["release"]):
            raise HomeRepoError("node state corrupt")
        prev = h.get("previous")
        if prev is not None and not (isinstance(prev, str) and RELEASE_RE.fullmatch(prev)):
            raise HomeRepoError("node state corrupt")
    return data


def _write_state(state_dir: Path, data: dict) -> None:
    tmp = state_dir / f".state.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    os.replace(tmp, state_dir / "state.json")


def verify_release(release: Path, expected: dict | None = None) -> dict:
    """A release is good only if its lock is self-consistent, covers exactly the
    files its own manifest declares, every file matches, no path component is a
    symlink, and (when given) version + FULL digest equal the expected pin."""
    try:
        if release.is_symlink():
            raise HomeRepoError("release dir is a symlink")
        lock = read_lock(release)
        bad = []
        for rel, digest in lock["files"].items():
            p = _no_symlink_chain(release, rel)
            if not p.is_file() or _sha256_file(p) != digest:
                bad.append(rel)
        if not bad and sorted(lock["files"]) != bundle_files(release):
            bad.append("<file set differs from manifest>")
        if not bad and load_manifest(release)["version"] != lock["version"]:
            bad.append("<manifest version != lock version>")
    except (OSError, HomeRepoError) as exc:
        return {"ok": False, "version": None, "bundle_sha256": None, "bad": [str(exc)[:200]]}
    if expected and (lock["version"] != expected.get("version") or lock["bundle_sha256"] != expected.get("bundle_sha256")):
        bad.append("<release does not match expected version/digest>")
    return {"ok": not bad, "version": lock["version"], "bundle_sha256": lock["bundle_sha256"], "bad": bad[:20]}


def _switch_current(state_dir: Path, release_name: str) -> None:
    link = state_dir / "current"
    tmp = state_dir / f".current.{os.getpid()}"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(Path("releases") / release_name, tmp)
    os.replace(tmp, link)  # atomic on POSIX: readers see old or new, never none


def _lock_state(state_dir: Path):
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fh = open(state_dir / ".lock", "a+")
    fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


def plan_install(source_root: Path, pin: dict) -> dict:
    lock = check_lock(source_root)
    problems = []
    if not lock["fresh"]:
        problems.append("source lock is stale (run lock --write and commit)")
    if lock.get("version") != pin["version"]:
        problems.append(f"source version {lock.get('version')} != pinned {pin['version']}")
    if lock.get("bundle_sha256") != pin["bundle_sha256"]:
        problems.append("source bundle digest != pinned digest")
    name = f"{pin['version']}-{pin['bundle_sha256'][:12]}"
    return {"ok": not problems, "problems": problems, "release": name, "pin": pin,
            "source_bundle_sha256": lock.get("bundle_sha256")}


def install(source_root: Path, state_dir: Path, pin: dict, *, apply: bool = False) -> dict:
    plan = plan_install(source_root, pin)
    plan["applied"] = False
    if not plan["ok"] or not apply:
        return plan
    fh = _lock_state(state_dir)
    try:
        releases = state_dir / "releases"
        releases.mkdir(exist_ok=True, mode=0o700)
        target = releases / plan["release"]
        if target.is_symlink():
            raise HomeRepoError(f"release {plan['release']} is a symlink; refusing")
        if not target.exists():
            tmp = Path(tempfile.mkdtemp(prefix=".staging-", dir=releases))
            try:
                lock = read_lock(source_root)
                src = source_root.resolve(strict=True)
                for rel in [*lock["files"], LOCK]:
                    s = _no_symlink_chain(src, rel)
                    _inside(src, s)
                    dst = tmp / rel  # rel is normalised and tmp is fresh: stays inside tmp
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(s, dst)
                check = verify_release(tmp, pin)
                if not check["ok"]:
                    raise HomeRepoError("staged release failed verification; current left unchanged")
                os.rename(tmp, target)
            finally:
                if tmp.exists():
                    shutil.rmtree(tmp, ignore_errors=True)
        elif not verify_release(target, pin)["ok"]:
            raise HomeRepoError(f"existing release {plan['release']} is corrupt or not the pinned bundle; refusing")
        state = _state(state_dir)
        if state["current"] != plan["release"]:
            _switch_current(state_dir, plan["release"])
            state["history"].append({"release": plan["release"], "activated_at": _now(), "channel": pin["channel"],
                                     "previous": state["current"], "version": pin["version"],
                                     "bundle_sha256": pin["bundle_sha256"]})
            state["history"] = state["history"][-20:]
            state["current"] = plan["release"]
            _write_state(state_dir, state)
        elif _expected_for(state, plan["release"]) is None:
            # current release just re-verified against the FULL pin: record that digest
            for h in reversed(state["history"]):
                if h["release"] == plan["release"]:
                    h.update(version=pin["version"], bundle_sha256=pin["bundle_sha256"])
                    break
            else:
                state["history"].append({"release": plan["release"], "activated_at": _now(),
                                         "channel": pin["channel"], "previous": None,
                                         "version": pin["version"], "bundle_sha256": pin["bundle_sha256"]})
            _write_state(state_dir, state)
        plan["applied"] = True
        return plan
    finally:
        fh.close()


def _expected_for(state: dict, release: str) -> dict | None:
    """Version + full digest recorded when `release` was activated, independent of the
    release's own lock. No record = no trusted digest (never a name-prefix guess)."""
    for h in reversed(state["history"]):
        if h["release"] == release and HEX64.fullmatch(str(h.get("bundle_sha256", ""))):
            return {"version": h.get("version"), "bundle_sha256": h["bundle_sha256"]}
    return None


def _rollback_plan(state_dir: Path) -> tuple[dict, dict]:
    state = _state(state_dir)
    previous = state["history"][-1]["previous"] if state["history"] else None
    out = {"current": state["current"], "rollback_to": previous, "applied": False}
    if not previous:
        out["problem"] = "no previous release recorded"
        return state, out
    release = state_dir / "releases" / previous
    exp = _expected_for(state, previous)
    if exp is None:
        out["problem"] = "no trusted digest recorded for the previous release; refusing"
        return state, out
    if not release.is_dir() or not verify_release(release, exp)["ok"]:
        out["problem"] = "previous release missing or corrupt; refusing"
    return state, out


def rollback(state_dir: Path, *, apply: bool = False) -> dict:
    if not apply:
        return _rollback_plan(state_dir)[1]  # preview: read-only, takes no lock (creates nothing)
    fh = _lock_state(state_dir)
    try:
        state, out = _rollback_plan(state_dir)  # decided under the lock: no lost concurrent install
        if out.get("problem"):
            return out
        previous = out["rollback_to"]
        exp = _expected_for(state, previous) or {}
        _switch_current(state_dir, previous)
        state["history"].append({"release": previous, "activated_at": _now(), "channel": "rollback",
                                 "previous": state["current"], "version": exp.get("version"),
                                 **({"bundle_sha256": exp["bundle_sha256"]} if exp.get("bundle_sha256") else {})})
        state["history"] = state["history"][-20:]
        state["current"] = previous
        _write_state(state_dir, state)
        out["applied"] = True
        return out
    finally:
        fh.close()


def link_skills(state_dir: Path, provider_home: Path, *, apply: bool = False) -> dict:
    """Expose installed home skills to a provider's user skill dir as
    pfhome-<id> symlinks through `current` (so rollback switches them too).
    Never touches an entry it does not own."""
    current = state_dir / "current"
    manifest = load_manifest(current) if current.exists() else None
    if manifest is None:
        return {"applied": False, "problem": "no current release"}
    actions, conflicts = [], []
    for skill in manifest["skills"]:
        link = provider_home / f"{OWNED_PREFIX}{skill}"
        target = current / ".agents/skills" / skill
        if link.is_symlink():
            dest = Path(os.readlink(link))
            if dest == target:
                continue
            if dest.parent != current / ".agents/skills":  # exact component match, not a substring
                conflicts.append(link.name)
                continue
        elif link.exists():
            conflicts.append(link.name)
            continue
        actions.append(link.name)
        if apply:
            provider_home.mkdir(parents=True, exist_ok=True)
            tmp = provider_home / f".{link.name}.{os.getpid()}"
            if tmp.is_symlink():
                tmp.unlink()
            os.symlink(target, tmp)
            os.replace(tmp, link)
    return {"applied": apply and bool(actions), "link": actions, "conflicts": conflicts}


def node_status(state_dir: Path) -> dict:
    try:
        state = _state(state_dir)
    except HomeRepoError as exc:
        return {"installed": False, "problem": str(exc)}
    if not state["current"]:
        return {"installed": False, "state_dir_exists": state_dir.exists()}
    release = state_dir / "releases" / state["current"]
    exp = _expected_for(state, state["current"])
    if exp is None:
        check = {"ok": False, "bad": ["no trusted digest recorded"]}
    else:
        check = verify_release(release, exp) if release.is_dir() else {"ok": False, "bad": ["missing release"]}
    link = state_dir / "current"
    link_ok = link.is_symlink() and os.readlink(link) == str(Path("releases") / state["current"])
    last = state["history"][-1] if state["history"] else {}
    return {"installed": True, "current": state["current"], "verified": check["ok"] and link_ok,
            "version": check.get("version"), "bundle_sha256": check.get("bundle_sha256"),
            "activated_at": last.get("activated_at"), "channel": last.get("channel"),
            "rollback_available": bool(last.get("previous"))}


def canary(source_root: Path, state_dir: Path, node: str | None = None) -> dict:
    """Read-only: what would sync do on this node? Writes nothing."""
    node = node or socket.gethostname()
    out: dict[str, Any] = {"node": node, "observed_at": _now(), "read_only": True}
    try:
        out["pin"] = pin_for(source_root, node)
        out["plan"] = plan_install(source_root, out["pin"])
    except HomeRepoError as exc:
        out["plan"] = {"ok": False, "problems": [str(exc)]}
    out["node"] = {"name": node, **node_status(state_dir)}
    out["providers"] = {p: bool(shutil.which(b)) for p, b in (("claude", "claude"), ("codex", "codex"))}
    out["ok"] = bool(out["plan"].get("ok"))
    return out


# ---------------------------------------------------------- native discovery
# The CLI runs with an ALLOWLISTED environment (no API keys, cloud/provider
# credentials, Bedrock/Vertex switches, base URLs or tokens of any kind), so the
# probe can never reach a model; it reads an EMPTY temporary config dir whose
# only content is a `skills` symlink to the real provider skills dir. Nothing
# outside the temp dir is written.
# The Claude probe prompt is `/cost`, a LOCAL command: Claude emits its init
# event (with the skills list) and answers without any model request (verified
# with real credentials: num_turns 0, 0 tokens, duration_api_ms 0). Defence in
# depth: machine-wide (managed) Claude policy is read regardless of HOME,
# CLAUDE_CONFIG_DIR and --setting-sources, so discovery refuses to start Claude
# when any managed policy file or macOS MDM profile for Claude exists.
CLAUDE_PROBE_PROMPT = "/cost"
CLAUDE_MANAGED_PATHS = ("/etc/claude-code", "/Library/Application Support/ClaudeCode",
                        "/Library/Managed Preferences/com.anthropic.claudecode.plist")
CLAUDE_MANAGED_GLOBS = ("/Library/Managed Preferences/*/com.anthropic.claudecode.plist",)
_ENV_ALLOW = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SHELL", "TZ")
_CODEX_ROOT = re.compile(r"^- `(r\d+)` = `([^`]+)`\s*$")
_CODEX_SKILL = re.compile(r"^- ([^:\s][^:]*): .*\(file: (r\d+)/([^)]+)\)\s*$")


def _skill_policy_hidden(skill_dir: Path) -> bool:
    """Codex hides a skill from the model list when agents/openai.yaml says
    allow_implicit_invocation: false (operator-invoked only, by design)."""
    meta = skill_dir / "agents/openai.yaml"
    try:
        return bool(re.search(r"^\s*allow_implicit_invocation:\s*false\s*$", meta.read_text(encoding="utf-8"), re.M))
    except OSError:
        return False


def parse_claude_init(line: str) -> list[str] | None:
    """Skill names from a stream-json `system/init` event; None for any other event."""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("type") != "system" or data.get("subtype") != "init":
        return None
    skills = data.get("skills")
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        raise HomeRepoError("claude init event has an invalid skills list")
    return sorted(skills)


def parse_codex_prompt(text: str) -> list[dict]:
    text = text.replace("\\n", "\n").replace('\\"', '"')
    start = text.rfind("### Skill roots")
    if start < 0:
        return []
    roots: dict[str, str] = {}
    out = []
    for line in text[start:].splitlines():
        if "</skills_instructions>" in line:
            break
        m = _CODEX_ROOT.match(line)
        if m:
            roots[m.group(1)] = m.group(2)
            continue
        m = _CODEX_SKILL.match(line)
        if m:
            out.append({"name": m.group(1), "file": str(Path(roots.get(m.group(2), m.group(2))) / m.group(3))})
    return out


def _read_init(proc, deadline: float, max_lines: int = 50) -> list[str]:
    for _ in range(max_lines):
        if time.monotonic() > deadline:
            break
        line = proc.stdout.readline(1_000_000)
        if not line:
            break
        names = parse_claude_init(line)
        if names is not None:
            return names
    raise HomeRepoError("claude produced no init event (timeout, exit or too much output)")


_PLATFORM = sys.platform  # module-level so tests can exercise the macOS refusal


def native_discovery(provider: str, provider_home: Path, *, state_dir: Path | None = None,
                     timeout: float = 60.0) -> dict:
    """Ask the real provider CLI which skills it loads from provider_home. Read-only:
    allowlisted env with a temporary HOME/XDG/TMPDIR (no credential of any kind is
    reachable, so no model call can be authenticated), an empty temporary config dir
    whose only entry is a `skills` probe view of provider_home bound to the verified release, an empty temporary cwd (no project
    settings, hooks or instructions), user settings only, no MCP servers. The process
    group is killed on return or timeout and the temp dir removed."""
    if provider not in PROVIDERS:
        raise HomeRepoError(f"provider must be one of {PROVIDERS}")
    exe = shutil.which(provider)
    out: dict[str, Any] = {"provider": provider, "provider_home": str(provider_home), "observed_at": _now(),
                           "read_only": True, "cli": exe}
    if not exe:
        return {**out, "ok": False, "problem": f"{provider} not on PATH"}
    if _PLATFORM == "darwin":
        # macOS CLIs may read credentials from the login keychain, which a temporary
        # HOME does not hide: isolation cannot be proven there, so fail closed.
        return {**out, "ok": False, "problem": "macOS: keychain-backed credentials cannot be proven "
                "isolated; native discovery refused"}
    state = state_dir or default_state_dir()
    current = state / "current"
    if not current.exists():
        return {**out, "ok": False, "problem": "no current release installed"}
    # node_status checks that `current` IS the recorded release and that release
    # verifies against its recorded full digest. Everything below uses that one
    # resolved target; a skill only counts when its link resolves into it.
    if not node_status(state).get("verified"):
        return {**out, "ok": False, "problem": "installed release not verified against its recorded digest"}
    target = current.resolve()
    expected = {s: f"{OWNED_PREFIX}{s}" for s in load_manifest(target).get("skills", [])}
    if not expected:
        return {**out, "ok": False, "problem": "no current release installed"}

    def _into_target(s: str) -> bool:
        link = provider_home / expected[s]
        try:
            return link.is_symlink() and link.resolve() == target / ".agents/skills" / s
        except (OSError, RuntimeError):
            return False
    if provider == "claude":
        import glob
        managed = [p for p in CLAUDE_MANAGED_PATHS if os.path.lexists(p)]
        managed += [m for g in CLAUDE_MANAGED_GLOBS for m in glob.glob(g)]
        if managed:
            return {**out, "ok": False, "problem": "managed Claude settings present (cannot isolate): "
                    + ", ".join(managed)}
    import signal
    import subprocess  # local: keeps module import cheap for the web app
    with tempfile.TemporaryDirectory(prefix="pfhome-discover-") as tmp:
        base = Path(tmp)
        cfg, home, work = base / "cfg", base / "home", base / "work"
        for d in (cfg, home, work):
            d.mkdir(mode=0o700)
        # Stable probe view: the CLI never reads provider_home itself. Each home skill
        # whose provider link resolves into the verified release NOW is linked straight
        # to that release dir; other entries are linked to their resolved paths. A link
        # changed during the probe therefore cannot change what the CLI loads.
        view = cfg / "skills"
        view.mkdir(mode=0o700)
        bound = {s: _into_target(s) for s in expected}
        for s, ok in bound.items():
            if ok:
                os.symlink(target / ".agents/skills" / s, view / expected[s])
        for entry in (sorted(provider_home.iterdir()) if provider_home.is_dir() else []):
            if entry.name.startswith(OWNED_PREFIX):
                continue  # home skills only via the bound links above
            try:
                os.symlink(entry.resolve(strict=True), view / entry.name)
            except (OSError, RuntimeError):
                continue
        env = {k: os.environ[k] for k in _ENV_ALLOW if k in os.environ}
        env.update(HOME=str(home), TMPDIR=tmp, XDG_CONFIG_HOME=str(home / ".config"),
                   XDG_CACHE_HOME=str(home / ".cache"), XDG_DATA_HOME=str(home / ".local/share"),
                   XDG_STATE_HOME=str(home / ".local/state"))
        proc = None
        try:
            if provider == "claude":
                env["CLAUDE_CONFIG_DIR"] = str(cfg)
                proc = subprocess.Popen([exe, "-p", CLAUDE_PROBE_PROMPT, "--output-format", "stream-json",
                                         "--verbose", "--max-turns", "1", "--setting-sources", "user",
                                         "--strict-mcp-config"], cwd=work, env=env, text=True,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, start_new_session=True)
                timer = threading.Timer(timeout, lambda: os.killpg(proc.pid, signal.SIGKILL))
                timer.start()
                try:
                    names = _read_init(proc, time.monotonic() + timeout)
                finally:
                    timer.cancel()
                seen = {s: expected[s] in names for s in expected}
                out["skills"] = names
                hidden: list[str] = []
            else:
                env["CODEX_HOME"] = str(cfg)
                proc = subprocess.Popen([exe, "debug", "prompt-input", "pfhome discovery probe"], cwd=work,
                                        env=env, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, start_new_session=True)
                try:
                    stdout, _ = proc.communicate(timeout=timeout)
                except subprocess.TimeoutExpired as exc:
                    raise HomeRepoError("codex prompt-input timed out") from exc
                if proc.returncode != 0:
                    raise HomeRepoError(f"codex prompt-input exited {proc.returncode}")
                entries = parse_codex_prompt(stdout[:4_000_000])
                homes = {str(view), str(view.resolve())}
                seen = {s: any(e["file"].startswith(f"{h}/{link}/") for e in entries for h in homes)
                        for s, link in expected.items()}
                out["skills"] = sorted({e["name"] for e in entries})
                # hidden only if the link really exists and points at our skill: never a free pass
                hidden = [s for s, link in expected.items() if not seen[s] and bound[s]
                          and (provider_home / link).is_symlink()
                          and Path(os.readlink(provider_home / link)) == current / ".agents/skills" / s
                          and (target / ".agents/skills" / s / "SKILL.md").is_file()
                          and not (target / ".agents/skills" / s / "SKILL.md").is_symlink()
                          and _skill_policy_hidden(target / ".agents/skills" / s)]
                out["hidden_by_policy"] = hidden
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return {**out, "ok": False, "problem": f"{type(exc).__name__}: {exc}"[:300]}
        finally:
            if proc is not None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
    seen = {s: seen[s] and bound[s] for s in expected}
    if provider == "codex":
        out["hidden_by_policy"] = hidden
    out["release"] = target.name
    out["expected"] = sorted(expected.values())
    out["observed"] = sorted(link for s, link in expected.items() if seen[s])
    out["missing"] = sorted(link for s, link in expected.items() if not seen[s] and s not in hidden)
    out["ok"] = not out["missing"]
    if current.resolve() != target or not node_status(state).get("verified"):
        out["ok"] = False
        out["problem"] = "current release changed or stopped verifying during discovery"
    return out


# ----------------------------------------------------------------- checkpoint
def validate_handoff(data: Any) -> dict:
    """Same required fields as templates/agent-handoff.md / pr_governance."""
    if not isinstance(data, dict):
        raise HomeRepoError("checkpoint must be a JSON object")
    missing = [k for k in ("branch", "head_sha", "next_step", "repo") if not data.get(k)]
    if missing:
        raise HomeRepoError("CHECKPOINT_INCOMPLETE: missing " + ",".join(missing))
    if not HEX40.fullmatch(str(data["head_sha"])):
        raise HomeRepoError("head_sha must be 40 lowercase hex")
    if not ID_RE.fullmatch(str(data["repo"])):
        raise HomeRepoError("repo must be a registry id")
    reason = data.get("reason", "handoff")
    if reason not in REASONS:
        raise HomeRepoError(f"reason must be one of {REASONS}")
    clean: dict[str, Any] = {"reason": reason}
    for key in ("repo", "branch", "head_sha", "next_step", "worktree", "node", "task", "agent", "status",
                "notes", "handoff_to"):
        if data.get(key) is not None:
            clean[key] = redact(str(data[key]))[:2000]
    for key in ("verified", "not_verified", "decisions", "bugs", "fixes", "tests"):
        val = data.get(key, [])
        if not isinstance(val, list):
            raise HomeRepoError(f"{key} must be a list")
        clean[key] = [redact(str(v))[:500] for v in val[:20]]
    return clean


def _memanto_url_ok(url: str) -> bool:
    """https anywhere, or plain http only to an exact loopback host. No userinfo,
    query or fragment (a token must never ride a look-alike host)."""
    try:
        u = urllib.parse.urlsplit(url)
        host, _port = u.hostname, u.port
    except ValueError:
        return False
    if u.username is not None or u.password is not None or u.query or u.fragment or not host:
        return False
    if u.scheme == "https":
        return True
    return u.scheme == "http" and host in LOOPBACK_HOSTS


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # never follow: the bearer token must not reach another URL


_OPENER = urllib.request.build_opener(_NoRedirect)


class FailedMirror:
    """Stand-in when the mirror is enabled but cannot be built (bad token file...):
    the checkpoint is still written locally and records the degraded mirror."""

    def __init__(self, detail: str):
        self.detail = detail

    def send(self, cp: dict) -> dict:
        return {"status": "error", "detail": self.detail}


class MemantoMirror:
    """Mirror a checkpoint to the Memanto pilot gateway (same /v1/checkpoints
    contract as terminal-mcp's memanto adapter). Fail-open with a 0600 outbox."""

    def __init__(self, url: str, token: str, outbox: Path, timeout: float = 2.0):
        self.url, self._token, self.outbox, self.timeout = url.rstrip("/"), token, outbox, timeout

    def __repr__(self) -> str:
        return f"MemantoMirror(url={self.url!r})"

    @classmethod
    def from_env(cls, env: dict | None = None) -> "MemantoMirror | None":
        env = os.environ if env is None else env
        if not _truthy(env.get(MEMANTO_FLAG)):
            return None
        url, token_file = env.get("PROJECTFLOW_HOME_MEMANTO_URL", ""), env.get("PROJECTFLOW_HOME_MEMANTO_TOKEN_FILE", "")
        if not _memanto_url_ok(url) or not token_file:
            return None  # half-configured, userinfo, or non-loopback plain http = OFF
        try:
            token = Path(token_file).expanduser().read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not token:
            return None
        try:
            timeout = min(max(float(env.get("PROJECTFLOW_HOME_MEMANTO_TIMEOUT", "2.0")), 0.2), 10.0)
        except ValueError:
            timeout = 2.0
        return cls(url, token, default_state_dir(env) / "memanto-outbox.jsonl", timeout)

    def _post(self, path: str, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {self._token}"})
        try:
            with _OPENER.open(req, timeout=self.timeout) as r:
                data = json.loads(r.read() or b"{}")
                return r.status, data if isinstance(data, dict) else {}
        except urllib.error.HTTPError as e:
            return e.code, {}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            return 599, {"detail": type(e).__name__}

    def body(self, cp: dict) -> dict:
        body = {"project": cp["repo"], "task": cp.get("task", ""), "session": "", "agent": cp.get("agent", ""),
                "node": cp.get("node", ""), "branch": cp["branch"], "commit": cp["head_sha"],
                "status": cp.get("status", ""), "source": "projectflow-home", "reason": cp["reason"],
                "handoff_to": cp.get("handoff_to", ""), "summary": cp["next_step"],
                "decisions": cp["decisions"], "bugs": cp["bugs"], "fixes": cp["fixes"], "tests": cp["tests"],
                "next_steps": [cp["next_step"]], "observed_at": cp["written_at"]}
        stable = {k: v for k, v in body.items() if k != "observed_at"}
        body["idempotency_key"] = "pfhome-" + hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()[:40]
        return body

    def brief(self, project: str, task: str = "", commit: str = "") -> dict:
        status, out = self._post("/v1/brief", {"project": project, "task": task, "query": "", "commit": commit})
        if status == 200 and isinstance(out, dict) and isinstance(out.get("decisions") or [], list):
            return {"status": "ok", "decisions": list(out.get("decisions") or [])[:10],
                    "banner": "MEMORY IS NOT LIVE TRUTH"}
        return {"status": "denied" if status in (401, 403) else "degraded", "http": status}

    def send(self, cp: dict) -> dict:
        body = self.body(cp)
        status, out = self._post("/v1/checkpoints", body)
        if status in (200, 201):
            return {"status": "ok", "id": str(out.get("id") or "")[:80] or None,
                    "idempotency_key": body["idempotency_key"]}
        if status in (401, 403):
            return {"status": "denied", "http": status}
        if status >= 500:
            self.outbox.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.outbox, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                fh.write(json.dumps({"path": "/v1/checkpoints", "body": body}) + "\n")
            return {"status": "spooled", "idempotency_key": body["idempotency_key"]}
        return {"status": "error", "http": status}


def _write_private(target: Path, payload: str) -> None:
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(payload + "\n")
    os.replace(tmp, target)


def write_checkpoint(data: Any, state_dir: Path, *, mirror: MemantoMirror | None = None) -> dict:
    """Local first: the handoff is on disk before any mirror is tried, and a
    mirror failure of any kind is recorded on it, never raised."""
    cp = validate_handoff(data)
    cp["written_at"] = _now()
    cp["memanto"] = {"status": "pending" if mirror else "disabled"}
    cdir = state_dir / "checkpoints" / cp["repo"]
    cdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{int(time.time())}-{cp['head_sha'][:12]}-{cp['reason']}.json"
    targets = (cdir / name, state_dir / "checkpoints" / "latest.json")
    for target in targets:
        _write_private(target, json.dumps(cp, indent=1, sort_keys=True))
    if mirror:
        try:
            cp["memanto"] = mirror.send(cp)
        except Exception as exc:  # noqa: BLE001 - mirror is optional; the local checkpoint already exists
            cp["memanto"] = {"status": "error", "detail": type(exc).__name__}
        for target in targets:
            _write_private(target, json.dumps(cp, indent=1, sort_keys=True))
    return {"path": str(cdir / name), **cp}


def latest_checkpoint(state_dir: Path) -> dict | None:
    p = state_dir / "checkpoints" / "latest.json"
    try:
        data = _read_json(p, 64 * 1024)
    except HomeRepoError:
        return None
    if not isinstance(data, dict):
        return None
    keys = ("repo", "branch", "head_sha", "reason", "written_at", "node", "agent")
    mem = data.get("memanto")
    return {**{k: (str(data[k])[:200] if data.get(k) is not None else None) for k in keys},
            "memanto": str(mem.get("status"))[:20] if isinstance(mem, dict) and mem.get("status") else None}


def outbox_depth(state_dir: Path) -> int:
    p = state_dir / "memanto-outbox.jsonl"
    try:
        with open(p, encoding="utf-8") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


# --------------------------------------------------------------------- status
def status_view(root: Path = ROOT, state_dir: Path | None = None) -> dict:
    """Read-only dashboard view. No network, no writes; failures shown as unavailable."""
    state_dir = state_dir or default_state_dir()
    view: dict[str, Any] = {"available": False}
    try:
        manifest = load_manifest(root)
        lock = check_lock(root)
        registry = load_registry(root, include_local=False)
        try:
            pin = pin_for(root, socket.gethostname())
        except HomeRepoError:
            pin = None
        view.update(
            available=True, name=manifest["name"], version=manifest["version"],
            bundle_sha256=lock.get("bundle_sha256"), lock_fresh=lock["fresh"],
            pin=pin, pin_matches=bool(pin and pin["bundle_sha256"] == lock.get("bundle_sha256")),
            repos=[{k: e[k] for k in ("id", "automation", "channel")} for e in registry],
            governance_problems=check_registry_against_governance(root),
            skills=manifest["skills"], context_flag=_truthy(os.environ.get(CONTEXT_FLAG)),
            memanto_flag=_truthy(os.environ.get(MEMANTO_FLAG)),
        )
    except (OSError, HomeRepoError, KeyError, TypeError, ValueError, AttributeError) as exc:
        view["problem"] = type(exc).__name__
        return view
    for key, read in (("node", node_status), ("last_checkpoint", latest_checkpoint), ("outbox_depth", outbox_depth)):
        try:
            view[key] = read(state_dir)
        except (OSError, HomeRepoError, KeyError, TypeError, ValueError, AttributeError) as exc:
            view[key] = {"installed": False, "problem": f"unavailable ({type(exc).__name__})"} if key == "node" else None
    return view
