"""Local CI pilot runner: exact-SHA, clean-checkout, evidence-producing.

Narrow pilot (docs/LOCAL_CI_PILOT.md). It runs a repository's *existing*
gates locally so an engineer or agent does not have to idle on hosted
runners, and it records evidence another reviewer can check:

* exact head / base / merge-base / ``git merge-tree`` tree and the local
  merge commit that was actually tested (GitHub ``pull_request`` semantics);
* a fresh clone at that commit, verified clean before any gate runs;
* toolchain versions, every command, exit code, duration, full log and the
  log's SHA256, PASS / FAIL / TIMEOUT / NOT_RUN / SKIPPED per gate.

It reuses rather than duplicates:

* ``github_job`` gates replay the ``run:`` steps of a job *read from the
  tested tree's own* ``.github/workflows`` file, so a PR that adds a test to
  CI is exercised locally with no manifest change;
* ``project_contract`` gates run the ``ci.required`` stages through
  :func:`app.services.project_contract.load_contract`, the same contract
  :class:`app.services.test_runner.TestRunner` dispatches.

Trust boundary (fail closed, see docs/LOCAL_CI_PILOT.md "Trust boundary"):
the code under test is classified before anything is cloned or executed.

* ``merged``    head and base are both reachable from a trusted ref;
* ``attested``  the operator passed ``--attest-head <full sha>`` naming exactly
                the head they reviewed (and the base is trusted);
* ``untrusted`` anything else, e.g. an unmerged PR head: REFUSED (exit 4)
                with nothing cloned, installed or executed.

This pilot has NO sandbox backend. Trusted code runs as the operator on the
host with an allowlisted environment; that is not isolation and is only ever
used for code that is already merged or explicitly attested. ``--repo`` must
be a git root below a host-config ``workspace_roots`` entry
(``~/.config/local-ci/config.yaml``); with no host config nothing runs.

What it deliberately never does: post a commit status or check (it cannot
satisfy or spoof a required GitHub check such as ``local-ci/verify``), push,
merge, deploy, flash, or run a gate whose toolchain is missing (that gate is
``NOT_RUN`` with the reason, never "equivalent"). Secrets are not passed to
gates: the environment is rebuilt from an allowlist, and the values of any
sensitive-looking parent variables plus well-known token shapes are redacted
from logs.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import fcntl
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import shlex

import yaml

from app.services.git_workspace import GitSafetyError, GitWorkspaceService

SCHEMA_VERSION = 1
STATUSES = ("PASS", "FAIL", "TIMEOUT", "NOT_RUN", "SKIPPED")
EXIT_PASS, EXIT_FAIL, EXIT_USAGE, EXIT_INCOMPLETE, EXIT_REFUSED = 0, 1, 2, 3, 4
DEFAULT_STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "local-ci"
DEFAULT_HOST_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "local-ci" / "config.yaml"
TRUSTED_LEVELS = ("merged", "attested")
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# Every git call: ignore the operator's global/system config (filters, merge
# drivers, credential helpers), never run hooks or fsmonitor, never fetch LFS.
_GIT_SAFE_ARGS = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
_GIT_SAFE_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_LFS_SKIP_SMUDGE": "1",
                 "GIT_TERMINAL_PROMPT": "0"}
_FULL_SHA = re.compile(r"^[0-9a-f]{40}$")

# Actions a github_job gate may meet. Anything else makes the gate NOT_RUN:
# we never pretend a third-party action ran.
_CHECKOUT = re.compile(r"^actions/checkout@")
_SETUP_PYTHON = re.compile(r"^actions/setup-python@")

_SENSITIVE_NAME = re.compile(r"(TOKEN|SECRET|PASSW|PASSWD|API_?KEY|_KEY$|PRIVATE|CREDENTIAL|AUTH|COOKIE|SESSION|DSN|DATABASE_URL)", re.I)
_PEM_BEGIN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
# PEP 508 name/extras/version/marker only: no URL, path or option forms.
_REQ_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._,\s-]+\])?\s*([<>=!~][^@/\\]*)?(;[^@/\\]*)?$")
_MIN_ENV_KEYS = ("PATH", "LANG", "LC_ALL")
_TOKEN_SHAPES = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"npm_[A-Za-z0-9]{30,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?<=://)[^/\s:@]+:[^@\s/]+(?=@)"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"(?i)(authorization:\s*(?:bearer|token|basic)\s+)[^\s'\"]+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


class ManifestError(ValueError):
    pass


# ----------------------------------------------------------------- helpers
def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


class RefusedError(RuntimeError):
    """The run must not execute (untrusted code,
    repository outside the allowlisted workspace roots, ...)."""


def git(repo: Path, *args: str, check: bool = True, env: dict | None = None, operator_config: bool = False):
    """All git execution goes through GitWorkspaceService (argv, shell=False),
    per AGENTS.md. Paths are validated separately against workspace_roots."""
    repo = Path(repo)
    svc = GitWorkspaceService(repo if repo.is_dir() else repo.parent, timeout=600)
    safe_env = {} if operator_config else _GIT_SAFE_ENV  # only `fetch` needs the operator's credential helper
    # Inherited GIT_DIR/GIT_WORK_TREE/GIT_CONFIG_* (e.g. launched from a hook) would retarget every call.
    base = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return svc.git(repo, *_GIT_SAFE_ARGS, *args, check=check, env={**base, **(env or {}), **safe_env})


def tree_entries(checkout: Path, sha: str) -> list[tuple[str, str, str]]:
    """(mode, blob sha, path) of the tested tree, read before any gate runs."""
    out = git(checkout, "ls-tree", "-r", "-z", "--full-tree", sha).stdout
    entries = []
    for rec in filter(None, out.split("\0")):
        meta, path = rec.split("\t", 1)
        mode, _type, blob = meta.split()
        entries.append((mode, blob, path))
    return entries


def tracked_changes(checkout: Path, entries: list[tuple[str, str, str]]) -> list[str]:
    """Paths whose bytes differ from the tested tree, computed in Python.
    Deliberately runs no git on the checkout: its .git is gate-writable, so
    any git command there could execute gate-planted filters or helpers
    (including inside submodules) on the host."""
    changed = []
    for mode, blob, path in entries:
        if mode == "160000":  # submodule gitlink: not checked out by the runner
            continue
        p = checkout / path
        try:
            if mode == "120000":
                data = os.readlink(p).encode() if p.is_symlink() else None
            else:
                data = None if p.is_symlink() or not p.is_file() else p.read_bytes()
        except OSError:
            data = None
        if data is None or hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != blob:
            changed.append(path)
    return changed


def load_host_config(path: Path | None = None) -> dict:
    """Host-only trust config; never read from the repository under test."""
    path = Path(path) if path else DEFAULT_HOST_CONFIG
    if not path.is_file():
        return {"workspace_roots": [], "_source": f"{path} (missing)"}
    data = yaml.safe_load(path.read_text()) or {}
    roots = [str(Path(os.path.expanduser(p)).resolve()) for p in data.get("workspace_roots") or []]
    if data.get("trusted_workspaces"):
        raise ManifestError("host config 'trusted_workspaces' is not supported: a checked-out PR would become "
                            "trusted; use --attest-head <sha> for unmerged local work")
    return {"workspace_roots": roots, "_source": str(path)}


def venv_digest(venv: Path) -> str:
    """Content hash of a venv (excluding bytecode caches and the marker), so
    a venv modified by a gate is detected and rebuilt instead of reused."""
    h = hashlib.sha256()
    for p in sorted(venv.rglob("*")):
        rel = p.relative_to(venv)
        if rel.name == ".complete" or p.is_dir() and not p.is_symlink():
            continue
        h.update(str(rel).encode() + b"\0")
        h.update(os.readlink(p).encode() if p.is_symlink() else hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def runner_commit() -> str:
    """Commit of the runner's own checkout, '+dirty' when it has local edits."""
    here = Path(__file__).resolve().parent
    head = git(here, "rev-parse", "HEAD", check=False).stdout.strip() or "unknown"
    dirty = git(here, "status", "--porcelain", "--", "local_ci.py", "git_workspace.py", "project_contract.py",
                "../../config/local_ci", "../../scripts/local-ci.sh", check=False).stdout.strip()
    return head + ("+dirty" if dirty else "")


class Redactor:
    """Masks exact secret values from the parent env and token-shaped text."""

    def __init__(self, parent_env: dict[str, str] | None = None):
        env = os.environ if parent_env is None else parent_env
        self.values = sorted({v for k, v in env.items() if _SENSITIVE_NAME.search(k) and len(v) >= 8},
                             key=len, reverse=True)

    def __call__(self, text: str) -> str:
        # Mask whole PEM private-key blocks, including when they span lines.
        out, left = [], getattr(self, "_pem_left", 0)
        for line in text.split("\n"):
            if _PEM_BEGIN.search(line):
                left = 120  # a key block never needs more lines than this
            if left:
                left = 0 if _PEM_END.search(line) else left - 1
                out.append("[REDACTED PRIVATE KEY LINE]")
            else:
                out.append(line)
        self._pem_left = left
        text = "\n".join(out)
        for value in self.values:
            text = text.replace(value, "[REDACTED]")
        for pattern in _TOKEN_SHAPES:
            if pattern.groups:
                text = pattern.sub(lambda m: m.group(1) + "[REDACTED]", text)
            else:
                text = pattern.sub("[REDACTED]", text)
        return text


# ---------------------------------------------------------------- manifest
def normalize_remote_url(url: str) -> str:
    """'git@github.com:o/r.git', 'ssh://git@github.com/o/r', 'https://github.com/o/r/' -> 'github.com/o/r'."""
    u = url.strip()
    if u.startswith("file://"):
        u = u[len("file://"):]
    if u.startswith("/"):  # a local upstream (tests, mirrors): exact resolved path
        return "path:" + str(Path(u.rstrip("/")).resolve()).removesuffix(".git")
    m = re.match(r"^(?:[a-z+]+://)?(?:[^@/]+@)?([^/:]+)[:/](.+?)(?:\.git)?/?$", u, re.I)
    if not m or u.startswith("."):
        return ""
    return f"{m.group(1).lower()}/{m.group(2)}"


def load_manifest(path: Path) -> dict:
    data = yaml.safe_load(Path(path).read_text()) or {}
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ManifestError(f"schema_version must be {SCHEMA_VERSION}")
    for key in ("project", "repository", "gates"):
        if key not in data:
            raise ManifestError(f"manifest missing '{key}'")
    repo = data["repository"]
    if not isinstance(repo, dict) or not repo.get("default_branch"):
        raise ManifestError("repository.default_branch is required")
    if not normalize_remote_url(repo.get("url") or ""):
        raise ManifestError("repository.url is required: trust is anchored to that exact upstream")
    for ref in (data.get("trust") or {}).get("trusted_refs") or []:
        prefix = f"refs/remotes/{repo.get('remote', 'origin')}/"
        if not str(ref).startswith(prefix) or str(ref).startswith(prefix + "pr/"):
            raise ManifestError(f"trusted_refs must be remote-tracking refs of the verified remote: {ref}")
    gates = data["gates"]
    if not isinstance(gates, list) or not gates:
        raise ManifestError("gates must be a non-empty list")
    seen = set()
    for g in gates:
        gid = g.get("id")
        if not gid or gid in seen:
            raise ManifestError(f"gate id missing or duplicated: {gid!r}")
        seen.add(gid)
        kind = g.get("kind")
        if kind not in ("github_job", "command", "project_contract", "evidence"):
            raise ManifestError(f"gate {gid}: unknown kind {kind!r}")
        if kind == "github_job" and not (g.get("workflow") and g.get("job")):
            raise ManifestError(f"gate {gid}: github_job needs workflow and job")
        if kind == "command" and not g.get("command"):
            raise ManifestError(f"gate {gid}: command gate needs command")
        if kind == "evidence" and not (g.get("source") and g.get("sha256") and g.get("command")):
            raise ManifestError(f"gate {gid}: evidence gate needs source, sha256 and command")
        if kind == "evidence" and g.get("required"):
            raise ManifestError(f"gate {gid}: evidence gates are informational and cannot be required")
        if int(g.get("timeout_seconds", 600)) <= 0:
            raise ManifestError(f"gate {gid}: timeout_seconds must be positive")
    limits = data.get("limits") or {}
    for key in ("memory_mb", "max_processes", "cpu_seconds", "nice"):
        if key in limits and (not isinstance(limits[key], int) or limits[key] < 0):
            raise ManifestError(f"limits.{key} must be a non-negative integer")
    return data


# -------------------------------------------------------------- data types
@dataclass
class StepResult:
    name: str
    command: str
    status: str
    exit_code: int | None = None
    duration_s: float = 0.0
    note: str = ""


@dataclass
class GateResult:
    id: str
    kind: str
    required: bool
    status: str
    reason: str = ""
    exit_code: int | None = None
    duration_s: float = 0.0
    log: str = ""
    log_sha256: str = ""
    steps: list[StepResult] = field(default_factory=list)
    tests: dict[str, int] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)


# ------------------------------------------------------------------ runner
class LocalCiRunner:
    def __init__(self, manifest: dict, source_repo: Path, state_dir: Path = DEFAULT_STATE_DIR,
                 parent_env: dict[str, str] | None = None, isolation: str = "auto",
                 host_config: dict | None = None):
        self.m = manifest
        self.source = Path(source_repo).resolve()
        self.state_dir = Path(state_dir)
        self.redact = Redactor(parent_env)
        # max_processes defaults off: RLIMIT_NPROC counts every process of the user.
        self.limits = {"memory_mb": 3072, "max_processes": 0, "cpu_seconds": 0, "nice": 10,
                       **(manifest.get("limits") or {})}
        if isolation != "host":
            raise ManifestError("this pilot has no sandbox backend; only trusted code runs, on the host")
        if not _SLUG.match(str(manifest.get("project", ""))):
            raise ManifestError("manifest project must be a slug")
        self.isolation = "host"
        self.host_config = load_host_config() if host_config is None else host_config
        self.venv = None

    # -- trust ------------------------------------------------------------
    def check_workspace(self) -> None:
        roots = self.host_config.get("workspace_roots") or []
        if not roots:
            raise RefusedError(f"no workspace_roots in host config {self.host_config.get('_source')}; refusing to run")
        for root in roots:
            try:
                GitWorkspaceService(Path(root)).validate_repo(self.source)
                return
            except GitSafetyError:
                continue
        raise RefusedError(f"--repo {self.source} is not a git repository root below an allowlisted workspace root")

    def check_remote(self) -> str:
        """The trust anchor is only meaningful if the remote IS the manifest's
        upstream (not, e.g., the PR author's fork). Uses the operator's config
        so url.insteadOf rewrites are seen as git will actually apply them."""
        remote = self.m["repository"].get("remote", "origin")
        got = git(self.source, "ls-remote", "--get-url", remote, check=False, operator_config=True).stdout.strip()
        want = normalize_remote_url(self.m["repository"].get("url") or "")
        if not want or normalize_remote_url(got) != want:
            raise RefusedError(f"remote '{remote}' resolves to {got or '(none)'!r}, not the manifest's upstream "
                               f"{self.m['repository'].get('url')!r}; trusted refs would not prove anything")
        return got

    def evaluate_trust(self, ids: dict, attest: str | None) -> dict:
        remote = self.m["repository"].get("remote", "origin")
        refs = (self.m.get("trust") or {}).get("trusted_refs") or [f"refs/remotes/{remote}/{self.m['repository']['default_branch']}"]

        def merged(sha: str) -> str | None:
            for ref in refs:
                if git(self.source, "rev-parse", "--verify", "--quiet", ref, check=False).returncode:
                    continue
                if git(self.source, "merge-base", "--is-ancestor", sha, ref, check=False).returncode == 0:
                    return ref
            return None

        base_ref = merged(ids["base_sha"])
        head_ref = merged(ids["head_sha"])
        if head_ref:
            level, detail = "merged", f"head reachable from {head_ref}"
        elif attest and _FULL_SHA.match(attest) and attest == ids["head_sha"]:
            level, detail = "attested", f"operator attested exact head {attest}"
        else:
            level, detail = "untrusted", "head is neither reachable from a trusted ref nor attested"
        if attest and level != "attested" and attest != ids["head_sha"]:
            detail += f"; --attest-head {attest[:12]} does not match head {ids['head_sha'][:12]}"
        if level != "untrusted" and not base_ref and ids["base_sha"] != ids["head_sha"]:
            level, detail = "untrusted", f"base {ids['base_sha'][:12]} is not reachable from a trusted ref"
        return {"level": level, "detail": detail, "trusted_refs": refs, "base_trusted_via": base_ref}

    def decide_isolation(self, trust: dict) -> dict:
        if trust["level"] not in TRUSTED_LEVELS:
            raise RefusedError(f"untrusted code ({trust['detail']}); this pilot has no sandbox and will not run it. "
                               "Review the diff and pass --attest-head <full sha>, or wait until it merges.")
        return {"mode": "host", "tmp": "per-gate dir; '/tmp/' path tokens remapped",
                "network": "NOT isolated (host network)",
                "filesystem": "NOT isolated: operator's files readable; trusted (merged/attested) code only",
                "note": "host mode is not a sandbox"}

    def resolve(self, head: str, base: str | None, pr: int | None, fetch: bool) -> dict:
        remote = self.m["repository"].get("remote", "origin")
        branch = self.m["repository"]["default_branch"]
        if fetch:
            refspecs = [f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}"]
            if pr is not None:
                refspecs.append(f"+refs/pull/{pr}/head:refs/remotes/{remote}/pr/{pr}")
            # fetch transfers objects only; no tree content is checked out or executed.
            git(self.source, "fetch", "--quiet", "--no-recurse-submodules", remote, *refspecs, operator_config=True)
        if pr is not None and head in ("", "HEAD", None):
            head = f"refs/remotes/{remote}/pr/{pr}"
        base = base or f"refs/remotes/{remote}/{branch}"
        head_sha = git(self.source, "rev-parse", "--verify", f"{head}^{{commit}}").stdout.strip()
        base_sha = git(self.source, "rev-parse", "--verify", f"{base}^{{commit}}").stdout.strip()
        return {"head_ref": head, "head_sha": head_sha, "base_ref": base, "base_sha": base_sha, "pr": pr}

    # -- checkout ---------------------------------------------------------
    def prepare_checkout(self, run_dir: Path, ids: dict, subject: str) -> dict:
        checkout = run_dir / "checkout"
        # Self-contained object store (no alternates into the source repo), so a
        # gate's git cannot reach into the developer's checkout.
        git(self.source, "clone", "--quiet", "--no-hardlinks", "--no-checkout", str(self.source), str(checkout))
        info = dict(ids)
        mb = git(checkout, "merge-base", ids["base_sha"], ids["head_sha"], check=False)
        info["merge_base_sha"] = mb.stdout.strip() or None
        mt = git(checkout, "merge-tree", "--write-tree", "--name-only", ids["base_sha"], ids["head_sha"], check=False)
        lines = mt.stdout.strip().splitlines()
        info["merge_tree_sha"] = lines[0] if lines else None
        if mt.returncode not in (0, 1):
            raise RuntimeError(f"git merge-tree failed (exit {mt.returncode}); git >= 2.38 required")
        info["merge_tree_clean"] = mt.returncode == 0
        info["merge_conflicts"] = [x for x in lines[1:] if x and not x.startswith("Auto-merging")] if mt.returncode == 1 else []
        if subject == "merge" and ids["head_sha"] != ids["base_sha"]:
            if not info["merge_tree_clean"]:
                info["tested_sha"] = None
                info["subject"] = "merge"
                return info
            fixed = {**os.environ, "GIT_AUTHOR_NAME": "local-ci", "GIT_AUTHOR_EMAIL": "local-ci@localhost",
                     "GIT_COMMITTER_NAME": "local-ci", "GIT_COMMITTER_EMAIL": "local-ci@localhost",
                     "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"}
            tested = git(checkout, "commit-tree", info["merge_tree_sha"], "-p", ids["base_sha"], "-p", ids["head_sha"],
                         "-m", f"local-ci merge of {ids['head_sha']} into {ids['base_sha']}", env=fixed).stdout.strip()
        else:
            subject, tested = "head", ids["head_sha"]
        git(checkout, "checkout", "--quiet", "--detach", tested)
        dirty = git(checkout, "status", "--porcelain", "--ignored").stdout.strip()
        info.update(subject=subject, tested_sha=tested, tested_tree_sha=git(checkout, "rev-parse", f"{tested}^{{tree}}").stdout.strip(),
                    clean_checkout=not dirty)
        return info

    # -- environment ------------------------------------------------------
    def toolchain(self) -> dict[str, str]:
        probes = {"os": None, "python3": "python3 --version", "git": "git --version", **(self.m.get("toolchain") or {})}
        out = {"os": f"{platform.system()} {platform.release()} {platform.machine()}",
               "runner_python": sys.version.split()[0]}
        for name, cmd in probes.items():
            if cmd is None:
                continue
            exe = cmd.split()[0]
            if not shutil.which(exe, path=self._path()):
                out[name] = "MISSING"
                continue
            import tempfile
            with tempfile.TemporaryDirectory(prefix="local-ci-probe-") as empty:
                # Empty cwd and HOME: no conftest/pytest.ini/sitecustomize from wherever we were launched.
                try:
                    proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=30, cwd=empty,
                                          env=self.gate_env(Path(empty), Path(empty), Path(empty)),
                                          start_new_session=True)
                except (subprocess.TimeoutExpired, OSError) as exc:
                    out[name] = f"probe failed: {type(exc).__name__}"
                    continue
            first = (proc.stdout or proc.stderr).strip().splitlines()
            out[name] = self.redact(first[0]) if first else f"exit {proc.returncode}"
        return out

    def _path(self) -> str:
        venv = getattr(self, "venv", None)
        parts = [str(venv / "bin")] if venv else []
        return os.pathsep.join(parts + ["/usr/local/bin", "/usr/bin", "/bin"])

    def gate_env(self, checkout: Path, tmp: Path, home: Path) -> dict[str, str]:
        env = {"PATH": self._path(), "HOME": str(home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
               "TMPDIR": str(tmp), "CI": "true", "LOCAL_CI": "1", "GITHUB_WORKSPACE": str(checkout),
               "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PYTHONUNBUFFERED": "1",
               "PYTHONDONTWRITEBYTECODE": "1"}  # gates never add bytecode, so the venv digest can include it
        venv = getattr(self, "venv", None)
        if venv:
            env["VIRTUAL_ENV"] = str(venv)
        return env

    def requirements(self, checkout: Path) -> list[str]:
        """pip requirements: manifest pins plus the tested tree's pyproject
        extras. Only ever reached for trusted (merged/attested) code."""
        import tomllib
        spec = self.m.get("python") or {}
        reqs = list(spec.get("requirements") or [])
        if spec.get("pyproject_extras") is not None:
            pp = checkout / "pyproject.toml"
            if pp.is_symlink() or not pp.is_file():
                raise RuntimeError("pyproject.toml is missing or not a regular file")
            proj = tomllib.loads(pp.read_text())["project"]
            reqs += proj.get("dependencies", [])
            for extra in spec["pyproject_extras"]:
                reqs += proj.get("optional-dependencies", {}).get(extra, [])
        return sorted(set(reqs))

    def ensure_python(self, checkout: Path, log) -> Path | None:
        reqs = self.requirements(checkout)
        if not reqs:
            self.venv = None
            return None
        reqs = sorted(set(reqs))
        key = hashlib.sha256(json.dumps([sys.version_info[:2], reqs]).encode()).hexdigest()[:16]
        venv = self.state_dir / "venvs" / key
        bad = [r for r in reqs if not _REQ_OK.match(r.strip())]
        if bad:
            raise RuntimeError(f"requirement strings with URL/path/option forms are refused: {bad}")
        if (venv / ".complete").exists() and venv_digest(venv) != (venv / ".complete").read_text().split("\n")[0]:
            log(f"[setup] venv {venv} changed since it was built (possible tampering by an earlier gate); rebuilding")
            (venv / ".complete").unlink()
        if not (venv / ".complete").exists():
            log(f"[setup] creating venv {venv} for {len(reqs)} requirement(s) (network used here only)")
            shutil.rmtree(venv, ignore_errors=True)
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
            pip_home = self.state_dir / "pip-home"
            pip_home.mkdir(parents=True, exist_ok=True)
            pip_env = {k: os.environ[k] for k in _MIN_ENV_KEYS if k in os.environ}
            pip_env.update({"HOME": str(pip_home), "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"})
            try:
                proc = subprocess.run([str(venv / "bin" / "python"), "-m", "pip", "install", "--quiet",
                                       "--only-binary=:all:", *reqs],
                                      capture_output=True, text=True, env=pip_env, timeout=1800)
            except subprocess.TimeoutExpired:
                raise RuntimeError("venv install timed out after 1800s") from None
            log(self.redact(proc.stdout + proc.stderr))
            if proc.returncode:
                raise RuntimeError(f"venv install failed (exit {proc.returncode})")
            (venv / ".complete").write_text(venv_digest(venv) + "\n" + json.dumps(reqs))
        self.venv = venv
        log(f"[setup] python venv {venv} requirements={reqs}")
        return venv

    # -- execution --------------------------------------------------------
    def _limits(self):
        mem, procs, cpu, nice = (self.limits[k] for k in ("memory_mb", "max_processes", "cpu_seconds", "nice"))

        def apply():
            os.setsid()
            if nice:
                os.nice(nice)
            if mem:
                resource.setrlimit(resource.RLIMIT_AS, (mem << 20, mem << 20))
            if procs:
                resource.setrlimit(resource.RLIMIT_NPROC, (procs, procs))
            if cpu:
                resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        return apply

    def _exec(self, script: str, cwd: Path, env: dict, timeout: int, logfh) -> tuple[int | None, float, bool]:
        self.redact._pem_left = 0  # an unterminated key block in one step must not hide the next
        argv = ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script]
        if shutil.which("ionice"):
            argv = ["ionice", "-c", "3", *argv]
        start = time.monotonic()
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, preexec_fn=self._limits())
        timed_out = False
        deadline = start + timeout
        import selectors
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        pending = b""
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(10)
                # Always SIGKILL the group after the grace period: children that
                # ignore TERM must not outlive the step even if bash exited.
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                break
            if not sel.select(min(remaining, 1.0)):
                if proc.poll() is not None:
                    break
                continue
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            pending += chunk
            *lines, pending = pending.split(b"\n")
            for line in lines:
                logfh.write(self.redact(line.decode("utf-8", "replace")) + "\n")
        if not timed_out:
            # The step is over once bash exits. Kill background children left
            # in its process group, so they neither outlive the timeout nor
            # keep the log pipe open (previously a blocking read hung here).
            try:
                proc.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            if proc.poll() is None:
                proc.wait()
        os.set_blocking(proc.stdout.fileno(), False)
        with contextlib.suppress(BlockingIOError, OSError):
            while len(pending) < (1 << 24):
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                pending += chunk
        if pending:
            logfh.write(self.redact(pending.decode("utf-8", "replace")) + "\n")
        sel.close()
        proc.stdout.close()
        logfh.flush()
        return (None if timed_out else proc.returncode), time.monotonic() - start, timed_out

    _TMP_TOKEN = re.compile(r"(?<![\w./~-])/tmp/")

    def _remap(self, script: str, tmp: Path) -> tuple[str, int]:
        """Give a gate its own /tmp without namespaces: rewrite '/tmp/' path
        tokens (not '/var/tmp/' or 'x/tmp/'). Hosted runners start with an
        empty /tmp, so this is the faithful translation. Runner-supplied
        paths (evidence sources) are substituted only after this step."""
        return self._TMP_TOKEN.subn(str(tmp).replace("\\", "\\\\") + "/", script)

    def _missing(self, gate: dict) -> list[str]:
        miss = []
        for req in gate.get("requires") or []:
            if req.startswith("env:"):
                if not os.environ.get(req[4:]):
                    miss.append(req)
            elif req.startswith("path:"):
                if not Path(os.path.expanduser(req[5:])).exists():
                    miss.append(req)
            elif not shutil.which(req, path=self._path()):
                miss.append(req)
        return miss

    def _gate_steps(self, gate: dict, checkout: Path) -> tuple[list[dict], str]:
        """Expand a gate into [{name, run, cwd, env}] or return a NOT_RUN reason."""
        kind = gate["kind"]
        if kind == "command":
            return [{"name": gate["id"], "run": gate["command"], "cwd": gate.get("working_directory", "."), "env": {}}], ""
        if kind == "evidence":
            src = checkout.parent / "evidence" / gate["id"] / Path(os.path.expanduser(gate["source"])).name
            return [{"name": gate["id"], "run": gate["command"], "subst": {"{source}": str(src)},
                     "cwd": gate.get("working_directory", "."), "env": {}}], ""
        if kind == "project_contract":
            from app.services.project_contract import ContractError, load_contract
            try:
                pj = checkout / "PROJECT.yaml"
                if pj.exists() and (pj.is_symlink() or not pj.is_file() or pj.resolve().parent != checkout.resolve()):
                    return [], "PROJECT.yaml is not a regular file inside the tested tree"
                stages = load_contract(checkout)
            except ContractError as exc:
                return [], f"PROJECT.yaml contract unusable: {exc}"
            return [{"name": f"stage:{st}", "run": cmd, "cwd": wd, "env": {}, "timeout": to}
                    for st, cmd, wd, to in stages], ""
        wf_path = checkout / gate["workflow"]
        if (wf_path.is_symlink() or not wf_path.is_file()
                or checkout.resolve() not in wf_path.resolve().parents):
            return [], f"workflow {gate['workflow']} not present in tested tree"
        wf = yaml.safe_load(wf_path.read_text()) or {}
        job = (wf.get("jobs") or {}).get(gate["job"])
        if not job:
            return [], f"job {gate['job']} not present in {gate['workflow']}"
        if not isinstance(job, dict) or not isinstance(job.get("steps"), list):
            return [], f"job {gate['job']} has no steps list"
        for key in ("if", "defaults", "container", "services", "strategy"):
            if key in job:
                return [], f"job uses '{key}:', which is not emulated"
        if "env" in wf or "defaults" in wf:
            return [], "workflow-level env/defaults are not emulated"
        job_env = {k: str(v) for k, v in (job.get("env") or {}).items()}
        steps = []
        for i, st in enumerate(job["steps"]):
            if not isinstance(st, dict):
                return [], f"step {i + 1} is not a mapping"
            name = str(st.get("name") or st.get("uses") or f"step {i + 1}")
            for key in ("if", "shell", "continue-on-error"):
                if key in st:
                    return [], f"step '{name}' uses '{key}:', which is not emulated"
            if ("run" not in st and "uses" not in st) or not isinstance(st.get("run", ""), str):
                return [], f"step '{name}' has neither a run script nor uses"
            if "uses" in st:
                if _CHECKOUT.match(st["uses"]):
                    extra = sorted(set((st.get("with") or {})) - {"fetch-depth"})
                    if extra:
                        return [], f"step '{name}' checks out with {extra}; only the tested tree is emulated"
                    steps.append({"name": name, "uses": st["uses"], "note": "satisfied by verified clean checkout"})
                    continue
                if _SETUP_PYTHON.match(st["uses"]):
                    want = str((st.get("with") or {}).get("python-version", "?"))
                    steps.append({"name": name, "uses": st["uses"],
                                  "note": f"local python used; workflow pins {want} (version mismatch is recorded, not hidden)"})
                    continue
                return [], f"step '{name}' uses unsupported action {st['uses']}; not emulated"
            if "${{" in st["run"] + str(st.get("env") or "") + str(st.get("working-directory") or "") + str(job_env):
                return [], f"step '{name}' uses ${{{{ }}}} expressions, which are not emulated"
            steps.append({"name": name, "run": st["run"], "cwd": st.get("working-directory", "."),
                          "env": {**job_env, **{k: str(v) for k, v in (st.get("env") or {}).items()}}})
        if not any("run" in st for st in steps):
            return [], "job has no run steps; nothing would be tested"
        return steps, ""

    def run_gate(self, gate: dict, checkout: Path, run_dir: Path, previous_failed: bool) -> GateResult:
        res = GateResult(id=gate["id"], kind=gate["kind"], required=bool(gate.get("required", False)), status="NOT_RUN")
        if previous_failed and gate.get("needs_success", True) and res.required:
            res.status, res.reason = "SKIPPED", "an earlier required gate failed (fail-fast)"
            return res
        miss = self._missing(gate)
        if miss:
            res.reason = "missing prerequisite(s): " + ", ".join(miss)
            if gate.get("not_run_note"):
                res.reason += f"; {gate['not_run_note']}"
            return res
        if gate["kind"] == "evidence":
            src = Path(os.path.expanduser(gate["source"]))
            if not src.is_file():
                res.reason = f"evidence source {src} not found"
                return res
            actual = sha256_file(src)
            res.artifacts[str(src)] = actual
            if actual != gate["sha256"]:
                res.status, res.reason = "FAIL", f"evidence source sha256 {actual} != pinned {gate['sha256']}"
                return res
            staged = run_dir / "evidence" / gate["id"] / src.name
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, staged)
        steps, reason = self._gate_steps(gate, checkout)
        if reason:
            res.reason = reason
            return res
        tmp = run_dir / "tmp" / gate["id"]
        tmp.mkdir(parents=True, exist_ok=True)
        (run_dir / "home").mkdir(exist_ok=True)
        log_path = run_dir / "logs" / f"{gate['id']}.log"
        log_path.parent.mkdir(exist_ok=True)
        budget = int(gate.get("timeout_seconds", 600))
        started = time.monotonic()
        failed = False
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"# gate {gate['id']} kind={gate['kind']} isolation={self.isolation} started={utcnow()}\n")
            for st in steps:
                if "uses" in st:
                    res.steps.append(StepResult(st["name"], f"uses: {st['uses']}", "PASS", 0, 0.0, st["note"]))
                    fh.write(f"\n## step: {st['name']} (uses {st['uses']}) -> {st['note']}\n")
                    continue
                if failed:
                    res.steps.append(StepResult(st["name"], st["run"], "SKIPPED"))
                    continue
                script, remapped = self._remap(st["run"], tmp)
                for placeholder, value in (st.get("subst") or {}).items():
                    script = script.replace(placeholder, value)
                remaining = budget - (time.monotonic() - started)
                timeout = int(min(remaining, st.get("timeout", remaining)))
                fh.write(f"\n## step: {st['name']}\n## cwd: {st['cwd']}  timeout: {timeout}s  tmp-remaps: {remapped}\n")
                fh.write("## command:\n" + "\n".join("##   " + ln for ln in self.redact(st["run"]).splitlines()) + "\n")
                fh.flush()
                if timeout <= 0:
                    rc, dur, to = None, 0.0, True
                else:
                    env = {**self.gate_env(checkout, tmp, run_dir / "home"), **st["env"]}
                    rc, dur, to = self._exec(script, (checkout / st["cwd"]).resolve(), env, timeout, fh)
                status = "TIMEOUT" if to else ("PASS" if rc == 0 else "FAIL")
                fh.write(f"## result: {status} exit={rc} duration={dur:.1f}s\n")
                res.steps.append(StepResult(st["name"], st["run"], status, rc, round(dur, 2),
                                            f"/tmp remapped x{remapped}" if remapped else ""))
                if status != "PASS":
                    failed = True
                    res.exit_code = 124 if to else rc
                    res.status = status
        res.duration_s = round(time.monotonic() - started, 2)
        if not failed:
            res.status, res.exit_code = "PASS", 0
        res.log = str(log_path.relative_to(run_dir))
        text = log_path.read_text(encoding="utf-8", errors="replace")
        res.tests = count_tests(text)
        for pattern in gate.get("artifacts") or []:
            for root in (checkout, tmp):
                real_root = root.resolve()
                for p in sorted(root.glob(pattern)):
                    # Never follow a symlink out of the tree (e.g. to ~/.config/gh/hosts.yml).
                    if p.is_symlink() or not p.is_file() or real_root not in p.resolve().parents:
                        continue
                    kept = run_dir / "artifacts" / gate["id"] / ("tree" if root == checkout else "tmp") / p.relative_to(root)
                    kept.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, kept)
                    res.artifacts[str(kept.relative_to(run_dir))] = sha256_file(kept)
        for rel in list(res.artifacts):
            if rel.endswith(".xml"):
                for k, v in junit_counts(run_dir / rel).items():
                    res.tests[k] = res.tests.get(k, 0) + v
        res.log_sha256 = sha256_file(log_path)
        return res

    # -- orchestration ----------------------------------------------------
    def run(self, head: str = "HEAD", base: str | None = None, pr: int | None = None, subject: str = "merge",
            gates: list[str] | None = None, fetch: bool = False, label: str = "",
            attest_head: str | None = None) -> tuple[int, Path, dict]:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        lock = open(self.state_dir / "runner.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("another local-ci run holds the lock (one run at a time)") from None
        try:
            if label and not _SLUG.match(label):
                raise RuntimeError("--label must be a slug ([A-Za-z0-9._-], max 64)")
            refused = None
            try:
                self.check_workspace()
                self.check_remote()
            except RefusedError as exc:
                refused = str(exc)
            ids = self.resolve(head, base, pr, fetch) if refused is None else {
                "head_ref": head, "head_sha": "0" * 40, "base_ref": base, "base_sha": "0" * 40, "pr": pr}
            trust = {"level": "unknown", "detail": refused} if refused else self.evaluate_trust(ids, attest_head)
            isolation = {}
            if refused is None:
                try:
                    isolation = self.decide_isolation(trust)
                except RefusedError as exc:
                    refused = str(exc)
            stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            run_dir = self.state_dir / "runs" / self.m["project"] / f"{stamp}-{ids['head_sha'][:12]}{('-' + label) if label else ''}"
            base_dir, n = run_dir, 1
            while True:
                try:
                    run_dir.mkdir(parents=True)
                    break
                except FileExistsError:
                    n += 1
                    run_dir = base_dir.with_name(f"{base_dir.name}-{n}")
            self.run_dir = run_dir
            setup_log = run_dir / "logs" / "_setup.log"
            setup_log.parent.mkdir()
            if refused is not None:
                return self._refuse(run_dir, setup_log, ids, trust, refused, label)
            with open(setup_log, "w") as slog:
                def log(msg):
                    slog.write(msg.rstrip() + "\n")
                    slog.flush()
                log(json.dumps({"trust": trust, "isolation": isolation}, indent=2))
                info = self.prepare_checkout(run_dir, ids, subject)
                log(json.dumps(info, indent=2))
                summary: dict[str, Any] = {
                    "schema_version": SCHEMA_VERSION, "project": self.m["project"], "label": label,
                    "started_at": utcnow(), "runner": "app/services/local_ci.py", "runner_commit": runner_commit(),
                    "runner_sha256": sha256_file(Path(__file__)), "posts_github_status": False,
                    "trust": trust, "isolation": isolation,
                    "limits": self.limits, "revision": info, "manifest_gates": [g["id"] for g in self.m["gates"]],
                }
                results: list[GateResult] = []
                if info.get("tested_sha") is None:
                    for g in self.m["gates"]:
                        results.append(GateResult(g["id"], g["kind"], bool(g.get("required")), "NOT_RUN",
                                                  "merge-tree has conflicts; nothing to test"))
                else:
                    checkout = run_dir / "checkout"
                    try:
                        self.ensure_python(checkout, log)
                    except Exception as exc:  # setup failure is a FAIL, not a silent skip
                        log(f"[setup] FAILED: {exc}")
                        self.venv = None
                        summary["setup_error"] = str(exc)
                    summary["toolchain"] = self.toolchain()
                    baseline = tree_entries(checkout, info["tested_sha"])  # before any gate can touch .git
                    failed = bool(summary.get("setup_error"))
                    for g in self.m["gates"]:
                        if gates and g["id"] not in gates:
                            results.append(GateResult(g["id"], g["kind"], bool(g.get("required")), "NOT_RUN",
                                                      "not selected for this run (--gate)"))
                            continue
                        if summary.get("setup_error"):
                            results.append(GateResult(g["id"], g["kind"], bool(g.get("required")), "NOT_RUN",
                                                      "environment setup failed"))
                            continue
                        try:
                            r = self.run_gate(g, checkout, run_dir, failed)
                        except Exception as exc:  # tree-controlled data must never skip the summary
                            r = GateResult(g["id"], g["kind"], bool(g.get("required")), "FAIL",
                                           f"runner error: {type(exc).__name__}: {self.redact(str(exc))[:300]}")
                        results.append(r)
                        if r.required and r.status in ("FAIL", "TIMEOUT"):
                            failed = True
                    after = tracked_changes(checkout, baseline)
                    summary["checkout_dirty_after_gates"] = bool(after)
                    summary["tracked_files_changed_by_gates"] = after[:50]
            summary["finished_at"] = utcnow()
            summary["gates"] = [as_dict(r) for r in results]
            overall, code = verdict(results, summary)
            summary["overall"] = overall
            summary["exit_code"] = code
            summary["setup_log_sha256"] = sha256_file(setup_log)
            (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
            (run_dir / "summary.md").write_text(render_markdown(summary))
            summary["summary_json_sha256"] = sha256_file(run_dir / "summary.json")
            shutil.rmtree(run_dir / "tmp", ignore_errors=True)
            shutil.rmtree(run_dir / "home", ignore_errors=True)
            shutil.rmtree(run_dir / "evidence", ignore_errors=True)
            if not self.m.get("keep_checkout"):
                shutil.rmtree(run_dir / "checkout", ignore_errors=True)
            return code, run_dir, summary
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    def _refuse(self, run_dir: Path, setup_log: Path, ids: dict, trust: dict, reason: str, label: str):
        """Fail closed: nothing was cloned, installed or executed."""
        setup_log.write_text(f"REFUSED: {reason}\n")
        summary = {"schema_version": SCHEMA_VERSION, "project": self.m["project"], "label": label,
                   "started_at": utcnow(), "finished_at": utcnow(), "runner": "app/services/local_ci.py",
                   "runner_commit": runner_commit(), "runner_sha256": sha256_file(Path(__file__)),
                   "posts_github_status": False, "trust": trust,
                   "isolation": {"mode": "none"},
                   "limits": self.limits, "revision": ids, "refused": reason,
                   "gates": [as_dict(GateResult(g["id"], g["kind"], bool(g.get("required")), "NOT_RUN",
                                                f"run refused: {reason}")) for g in self.m["gates"]],
                   "overall": "REFUSED", "exit_code": EXIT_REFUSED, "setup_log_sha256": sha256_file(setup_log)}
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        (run_dir / "summary.md").write_text(render_markdown(summary))
        summary["summary_json_sha256"] = sha256_file(run_dir / "summary.json")
        return EXIT_REFUSED, run_dir, summary


# ------------------------------------------------------------ reporting
_PYTEST = re.compile(r"=+ (?:(\d+) failed, )?(\d+) passed")
_PYTEST_Q = re.compile(r"^(?:(\d+) failed, )?(\d+) passed(?:, (\d+) skipped)?.* in [\d.]+s", re.M)
_UNITTEST = re.compile(r"^Ran (\d+) tests? in", re.M)


def count_tests(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    passed = [int(m.group(2)) for m in _PYTEST_Q.finditer(text)] or [int(m.group(2)) for m in _PYTEST.finditer(text)]
    if passed:
        out["pytest_passed"] = sum(passed)
    ran = [int(x) for x in _UNITTEST.findall(text)]
    if ran:
        out["unittest_ran"] = sum(ran)
    return out


def junit_counts(path: Path) -> dict[str, int]:
    """tests/failures/errors/skipped summed over every <testsuite> in a JUnit file."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return {}
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    out: dict[str, int] = {}
    for suite in suites:
        for key in ("tests", "failures", "errors", "skipped"):
            try:
                n = int(suite.get(key, 0) or 0)
            except ValueError:
                n = 0
            out[f"junit_{key}"] = out.get(f"junit_{key}", 0) + n
    return out


def as_dict(r: GateResult) -> dict:
    d = r.__dict__.copy()
    d["steps"] = [s.__dict__ for s in r.steps]
    return d


def verdict(results: list[GateResult], summary: dict) -> tuple[str, int]:
    if summary.get("setup_error"):
        return "FAIL", EXIT_FAIL
    req = [r for r in results if r.required]
    if any(r.status in ("FAIL", "TIMEOUT") for r in req):
        return "FAIL", EXIT_FAIL
    rev = summary.get("revision") or {}
    if rev.get("tested_sha") is None or rev.get("clean_checkout") is False:
        return "FAIL", EXIT_FAIL
    if summary.get("checkout_dirty_after_gates"):
        # Not a test failure, but a reviewer must know the tree changed.
        summary.setdefault("warnings", []).append("checkout modified by gates (tracked files)")
    if not req or any(r.status != "PASS" for r in req):
        return "INCOMPLETE", EXIT_INCOMPLETE
    return "PASS", EXIT_PASS


def render_markdown(s: dict) -> str:
    rev = s["revision"]
    lines = [f"# Local CI: {s['project']} - **{s['overall']}** (exit {s['exit_code']})", "",
             f"- head `{rev.get('head_sha')}` ({rev.get('head_ref')}), base `{rev.get('base_sha')}`",
             f"- merge-base `{rev.get('merge_base_sha')}`, merge-tree `{rev.get('merge_tree_sha')}` clean={rev.get('merge_tree_clean')}",
             f"- tested `{rev.get('tested_sha')}` ({rev.get('subject')}), clean checkout={rev.get('clean_checkout')}",
             f"- trust: {s.get('trust', {}).get('level')} ({s.get('trust', {}).get('detail')})",
             f"- isolation: {s['isolation'].get('mode')}; tmp: {s['isolation'].get('tmp')}; network: {s['isolation'].get('network')}; "
             f"filesystem: {s['isolation'].get('filesystem')}",
             *([f"- **REFUSED**: {s['refused']}"] if s.get("refused") else []),
             f"- limits: {s['limits']}; GitHub status posted: no", "",
             "| gate | required | status | exit | duration | tests | log sha256 | reason |",
             "|---|---|---|---|---|---|---|---|"]
    for g in s["gates"]:
        tests = ", ".join(f"{k}={v}" for k, v in g["tests"].items())
        lines.append(f"| {g['id']} | {'yes' if g['required'] else 'no'} | {g['status']} | {g['exit_code']} | "
                     f"{g['duration_s']}s | {tests} | `{g['log_sha256'][:16]}` | {g['reason']} |")
    lines += ["", "## Toolchain", ""] + [f"- {k}: {v}" for k, v in (s.get("toolchain") or {}).items()]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="local-ci", description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--repo", required=True, type=Path, help="local clone of the target repository")
    ap.add_argument("--head", default="HEAD", help="commit-ish to test (default HEAD, or the PR head with --pr)")
    ap.add_argument("--base", help="base commit-ish (default <remote>/<default_branch>)")
    ap.add_argument("--pr", type=int, help="PR number: tests refs/pull/N/head")
    ap.add_argument("--subject", choices=("merge", "head"), default="merge",
                    help="merge = test the merge of head into base, like GitHub pull_request (default)")
    ap.add_argument("--gate", action="append", help="run only these gate ids (others NOT_RUN)")
    ap.add_argument("--fetch", action="store_true", help="fetch base (and PR) refs first")
    ap.add_argument("--isolation", choices=("host",), default="host",
                    help="host only: this pilot has no sandbox, so untrusted code is refused")
    ap.add_argument("--attest-head", help="full head SHA you reviewed; lets that exact unmerged head run (on the host)")
    ap.add_argument("--host-config", type=Path, help=f"default {DEFAULT_HOST_CONFIG}")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    ap.add_argument("--label", default="")
    args = ap.parse_args(argv)
    for k in [k for k in os.environ if k.startswith("GIT_")]:
        os.environ.pop(k)  # also covers GitWorkspaceService.validate_repo; see git()
    try:
        manifest = load_manifest(args.manifest)
        runner = LocalCiRunner(manifest, args.repo, args.state_dir, isolation=args.isolation,
                               host_config=load_host_config(args.host_config))
        code, run_dir, summary = runner.run(args.head, args.base, args.pr, args.subject, args.gate, args.fetch,
                                            args.label, attest_head=args.attest_head)
    except (ManifestError, subprocess.CalledProcessError, RuntimeError, GitSafetyError) as exc:
        detail = getattr(exc, "stderr", "") or ""
        print(f"local-ci: {exc} {Redactor()(detail).strip()}", file=sys.stderr)
        return EXIT_USAGE
    print((run_dir / "summary.md").read_text())
    print(f"run dir: {run_dir}\nsummary.json sha256: {summary['summary_json_sha256']}")
    return code


if __name__ == "__main__":
    sys.exit(main())
