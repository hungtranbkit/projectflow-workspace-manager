"""Opt-in, per-operation privileged actions through an operator-installed
restricted sudo broker. OFF by default; every check fails closed.

ProjectFlow never gains a root shell. A native Shell session runs as the
service user. This module is the only path to a privileged effect, and it
can run only operations that are all of the following:

1. Enabled: PROJECTFLOW_PRIVILEGED_OPS=1 (default off).
2. Hosted auth: AUTH_MODE=required, because approval needs two distinct
   identities. In single-user AUTH_MODE=none it is unavailable.
3. Broker: PROJECTFLOW_PRIVILEGED_BROKER is an absolute path to a
   root-owned regular file. Neither it nor its directory is writable by
   group or others. The owner installs it; ProjectFlow never installs,
   edits or creates sudoers rules or broker files.
4. Catalog: PROJECTFLOW_PRIVILEGED_CATALOG is a root-owned JSON file
   listing operation ids and, for each parameter, its enumerated allowed
   values. There is no free text, no shell and no path argument the caller
   chooses. Operation ids and values that name a shell or a root/sudo
   escalation are rejected when the catalog is loaded.
5. sudo policy: `sudo -n -l` must NOT grant unrestricted NOPASSWD ALL. If
   it does, the host's policy is unsafe and the gate refuses everything.
   `sudo -n -l -- <broker>` must succeed, i.e. the operator granted
   exactly this broker.
6. Approval: a requester (ADMIN) asks for one operation with a reason. A
   different user who is OWNER approves it. The approval expires after a
   short TTL (default 600 s, capped at 900 s) and is single use.
7. Audit: request, approval, denial, expiry, execution, exit code and the
   SHA-256 of the redacted output, all recorded.

Execution is argv only: ["sudo", "-n", "--", broker, op_id, *values],
shell=False, with a minimal environment and a timeout.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from app.services.secret_redaction import redact

ENABLE_ENV = "PROJECTFLOW_PRIVILEGED_OPS"
BROKER_ENV = "PROJECTFLOW_PRIVILEGED_BROKER"
CATALOG_ENV = "PROJECTFLOW_PRIVILEGED_CATALOG"
TTL_ENV = "PROJECTFLOW_PRIVILEGED_APPROVAL_TTL"
MAX_TTL_SECONDS = 900
OUTPUT_CAP = 8192

REQUESTER_ROLE = "ADMIN"
APPROVER_ROLE = "OWNER"

_FORBIDDEN_TOKEN = re.compile(r"(?i)(^|[^a-z])(sh|bash|zsh|dash|fish|shell|su|sudo|root|login|passwd|visudo|sudoers)([^a-z]|$)")
_SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9@._:+-]{1,128}$")
_SUDO_ENTRY = re.compile(r"^\s*\((?P<runas>[^)]*)\)\s*(?P<rest>.*)$")
_SUDO_TAG = re.compile(r"^\s*([A-Z_]+):\s*")


def unrestricted_nopasswd(listing: str) -> bool:
    """True if any `sudo -l` entry grants passwordless ALL commands, under any
    run-as spec: `(ALL) NOPASSWD: ALL`, `(ALL : ALL) NOPASSWD: ALL`,
    `(root) NOPASSWD: ALL`, `(root) SETENV: NOPASSWD: ALL`, or `ALL` inside a
    command list. Fail closed: such a policy makes the broker pointless."""
    for line in (listing or "").splitlines():
        m = _SUDO_ENTRY.match(line)
        if not m:
            continue
        rest, tags = m.group("rest"), set()
        while (t := _SUDO_TAG.match(rest)):
            tags.add(t.group(1))
            rest = rest[t.end():]
        if "NOPASSWD" in tags and any(c.strip() == "ALL" for c in rest.split(",")):
            return True
    return False

PRIVILEGED_SCHEMA = """
CREATE TABLE IF NOT EXISTS privileged_requests(
  id INTEGER PRIMARY KEY,
  workspace_id INTEGER NOT NULL REFERENCES agent_workspaces(id),
  operation TEXT NOT NULL,
  params_json TEXT NOT NULL,
  reason TEXT NOT NULL,
  requested_by INTEGER NOT NULL,
  requested_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'PENDING',
  decided_by INTEGER,
  decided_at TEXT,
  expires_at TEXT,
  executed_at TEXT,
  exit_code INTEGER,
  output_redacted TEXT NOT NULL DEFAULT '',
  output_sha256 TEXT
);
CREATE INDEX IF NOT EXISTS idx_privileged_requests_status ON privileged_requests(status);
"""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PrivilegedError(RuntimeError):
    def __init__(self, code: str, message: str, http_status: int = 409):
        self.code = code
        self.http_status = http_status
        super().__init__(message)


@dataclass(frozen=True)
class PrivilegedConfig:
    enabled: bool = False
    broker: str | None = None
    catalog: str | None = None
    approval_ttl_seconds: int = 600

    @classmethod
    def from_env(cls, environ=None) -> "PrivilegedConfig":
        env = os.environ if environ is None else environ
        try:
            ttl = int(env.get(TTL_ENV, "600"))
        except ValueError:
            ttl = 600
        return cls(enabled=env.get(ENABLE_ENV, "").strip() == "1",
                   broker=env.get(BROKER_ENV) or None, catalog=env.get(CATALOG_ENV) or None,
                   approval_ttl_seconds=max(60, min(ttl, MAX_TTL_SECONDS)))


def check_root_owned(path: Path) -> str | None:
    """None if `path` and its directory are root-owned and not writable by
    group/others; otherwise the refusal reason."""
    try:
        st = path.lstat()
    except OSError:
        return "MISSING"
    if stat.S_ISLNK(st.st_mode):
        return "SYMLINK_REFUSED"
    if not stat.S_ISREG(st.st_mode):
        return "NOT_REGULAR_FILE"
    if st.st_uid != 0:
        return "NOT_ROOT_OWNED"
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return "GROUP_OR_OTHER_WRITABLE"
    try:
        dst = path.parent.stat()
    except OSError:
        return "PARENT_UNREADABLE"
    if dst.st_uid != 0 or dst.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return "PARENT_NOT_ROOT_CONTROLLED"
    return None


def parse_catalog(text: str) -> dict[str, dict]:
    """Validate the operation catalog. Raises PrivilegedError on anything
    that is not a closed, enumerated, non-shell operation set."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise PrivilegedError("CATALOG_INVALID", f"catalog is not JSON: {exc}") from exc
    ops = data.get("operations") if isinstance(data, dict) else None
    if not isinstance(ops, dict) or not ops:
        raise PrivilegedError("CATALOG_INVALID", "catalog needs a non-empty 'operations' object")
    out: dict[str, dict] = {}
    for op_id, spec in ops.items():
        if not isinstance(op_id, str) or not _SAFE_ID.fullmatch(op_id) or _FORBIDDEN_TOKEN.search(op_id):
            raise PrivilegedError("CATALOG_FORBIDDEN_OPERATION", f"operation id {op_id!r} is not allowed")
        if not isinstance(spec, dict):
            raise PrivilegedError("CATALOG_INVALID", f"{op_id}: spec must be an object")
        params = spec.get("params", {})
        if not isinstance(params, dict):
            raise PrivilegedError("CATALOG_INVALID", f"{op_id}: params must be an object")
        clean_params: dict[str, list[str]] = {}
        for name, values in params.items():
            if not isinstance(name, str) or not _SAFE_ID.fullmatch(name):
                raise PrivilegedError("CATALOG_INVALID", f"{op_id}: bad parameter name {name!r}")
            if not isinstance(values, list) or not values:
                raise PrivilegedError("CATALOG_INVALID", f"{op_id}.{name}: needs a non-empty list of allowed values")
            for v in values:
                if not isinstance(v, str) or not _SAFE_VALUE.fullmatch(v) or _FORBIDDEN_TOKEN.search(v):
                    raise PrivilegedError("CATALOG_FORBIDDEN_VALUE", f"{op_id}.{name}: value {v!r} is not allowed")
            clean_params[name] = list(values)
        out[op_id] = {"description": str(spec.get("description", ""))[:200], "params": clean_params}
    return out


class PrivilegedOpsService:
    def __init__(self, db, config: PrivilegedConfig | None = None, *, auth_mode: str = "none",
                 run: Callable = subprocess.run, check_owner: Callable[[Path], str | None] = check_root_owned,
                 clock: Callable[[], datetime] = _utcnow):
        self.db = db
        self.config = config if config is not None else PrivilegedConfig.from_env()
        self.auth_mode = auth_mode
        self.run, self.check_owner, self.clock = run, check_owner, clock
        with db.connect() as conn:
            conn.executescript(PRIVILEGED_SCHEMA)

    # ---- preflight ------------------------------------------------------
    def preflight(self) -> tuple[dict[str, dict], str]:
        """(catalog, broker_path) or PrivilegedError. Re-run before every
        state change and before execution, so policy changes take effect
        immediately."""
        cfg = self.config
        if not cfg.enabled:
            raise PrivilegedError("PRIVILEGED_DISABLED", f"Privileged operations are disabled ({ENABLE_ENV}=1 enables them)", 404)
        if self.auth_mode != "required":
            raise PrivilegedError("PRIVILEGED_REQUIRES_AUTH",
                                  "Separate requester/approver identities need AUTH_MODE=required", 403)
        if not cfg.broker or not os.path.isabs(cfg.broker):
            raise PrivilegedError("BROKER_NOT_CONFIGURED", f"{BROKER_ENV} must be an absolute path to an approved broker", 503)
        if not cfg.catalog or not os.path.isabs(cfg.catalog):
            raise PrivilegedError("CATALOG_NOT_CONFIGURED", f"{CATALOG_ENV} must be an absolute path", 503)
        for label, path in (("BROKER", cfg.broker), ("CATALOG", cfg.catalog)):
            problem = self.check_owner(Path(path))
            if problem:
                raise PrivilegedError(f"{label}_UNSAFE", f"{label.lower()} {path}: {problem}", 503)
        try:
            catalog = parse_catalog(Path(cfg.catalog).read_text(encoding="utf-8"))
        except OSError as exc:
            raise PrivilegedError("CATALOG_UNREADABLE", str(exc), 503) from exc
        listing = self._sudo(["sudo", "-n", "-l"])
        if listing.returncode == 0 and unrestricted_nopasswd(listing.stdout or ""):
            raise PrivilegedError("UNRESTRICTED_SUDO_DETECTED",
                                  "The service user has unrestricted NOPASSWD sudo; refusing to operate on an unsafe policy", 503)
        allowed = self._sudo(["sudo", "-n", "-l", "--", cfg.broker])
        if allowed.returncode != 0:
            raise PrivilegedError("BROKER_NOT_PERMITTED", "sudo policy does not permit this broker non-interactively", 503)
        return catalog, cfg.broker

    def _sudo(self, argv):
        try:
            return self.run(argv, capture_output=True, text=True, timeout=10, shell=False,
                            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"})
        except (OSError, subprocess.SubprocessError) as exc:
            raise PrivilegedError("SUDO_UNAVAILABLE", str(exc), 503) from exc

    def status(self) -> dict:
        try:
            catalog, _ = self.preflight()
            return {"available": True, "operations": catalog}
        except PrivilegedError as exc:
            return {"available": False, "code": exc.code, "message": str(exc)}

    # ---- state machine --------------------------------------------------
    def _row(self, rid: int) -> dict:
        row = self.db.one("SELECT * FROM privileged_requests WHERE id=?", (rid,))
        if not row:
            raise PrivilegedError("NOT_FOUND", "request not found", 404)
        return row

    def request(self, *, workspace_id: int, operation: str, params: dict, reason: str, user_id: int) -> int:
        catalog, _ = self.preflight()
        spec = catalog.get(operation)
        if spec is None:
            raise PrivilegedError("OPERATION_NOT_ALLOWED", f"{operation!r} is not in the approved catalog", 400)
        if not isinstance(params, dict) or set(params) != set(spec["params"]):
            raise PrivilegedError("PARAMS_INVALID", f"parameters must be exactly {sorted(spec['params'])}", 400)
        for name, value in params.items():
            if value not in spec["params"][name]:
                raise PrivilegedError("PARAM_VALUE_NOT_ALLOWED", f"{name}={value!r} is not an allowed value", 400)
        reason = (reason or "").strip()
        if len(reason) < 8:
            raise PrivilegedError("REASON_REQUIRED", "a reason of at least 8 characters is required", 400)
        rid = self.db.execute(
            "INSERT INTO privileged_requests(workspace_id,operation,params_json,reason,requested_by,requested_at) VALUES(?,?,?,?,?,?)",
            (workspace_id, operation, json.dumps(params, sort_keys=True), reason[:500], user_id, self.clock().isoformat()))
        self.db.event("privileged", rid, "PRIVILEGED_REQUESTED", f"op={operation} by=user:{user_id} workspace={workspace_id}")
        return rid

    def decide(self, rid: int, *, approve: bool, user_id: int) -> dict:
        self.preflight()
        row = self._row(rid)
        if row["status"] != "PENDING":
            raise PrivilegedError("NOT_PENDING", f"request is {row['status']}", 409)
        if row["requested_by"] == user_id:
            raise PrivilegedError("SELF_APPROVAL_REFUSED", "the requester cannot approve their own request", 403)
        t = self.clock()
        if approve:
            expires = (t + timedelta(seconds=self.config.approval_ttl_seconds)).isoformat()
            ok = self._cas(rid, "PENDING", "APPROVED", decided_by=user_id, decided_at=t.isoformat(), expires_at=expires)
        else:
            ok = self._cas(rid, "PENDING", "DENIED", decided_by=user_id, decided_at=t.isoformat())
        if not ok:
            raise PrivilegedError("NOT_PENDING", "request changed concurrently", 409)
        action = "PRIVILEGED_APPROVED" if approve else "PRIVILEGED_DENIED"
        self.db.event("privileged", rid, action, f"by=user:{user_id}")
        return self._row(rid)

    def execute(self, rid: int, *, user_id: int, timeout: int = 120) -> dict:
        catalog, broker = self.preflight()
        row = self._row(rid)
        if row["requested_by"] != user_id:
            raise PrivilegedError("NOT_REQUESTER", "only the requester can run an approved request", 403)
        if row["status"] != "APPROVED":
            raise PrivilegedError("NOT_APPROVED", f"request is {row['status']}", 409)
        if not row["expires_at"] or self.clock() >= datetime.fromisoformat(row["expires_at"]):
            self._cas(rid, "APPROVED", "EXPIRED")
            self.db.event("privileged", rid, "PRIVILEGED_EXPIRED", f"by=user:{user_id}")
            raise PrivilegedError("APPROVAL_EXPIRED", "the approval has expired; request again", 409)
        spec = catalog.get(row["operation"])
        params = json.loads(row["params_json"])
        if spec is None or set(params) != set(spec["params"]) or any(
                params[k] not in spec["params"][k] for k in params):
            self._cas(rid, "APPROVED", "FAILED")
            raise PrivilegedError("OPERATION_NO_LONGER_ALLOWED", "the catalog no longer allows this request", 409)
        if not self._cas(rid, "APPROVED", "EXECUTING", executed_at=self.clock().isoformat()):
            raise PrivilegedError("NOT_APPROVED", "request was already used", 409)
        argv = ["sudo", "-n", "--", broker, row["operation"], *[params[k] for k in sorted(params)]]
        self.db.event("privileged", rid, "PRIVILEGED_EXECUTING", f"by=user:{user_id} op={row['operation']}")
        try:
            result = self.run(argv, capture_output=True, text=True, timeout=timeout, shell=False,
                              env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"})
            code, output = result.returncode, (result.stdout or "") + (result.stderr or "")
        except subprocess.TimeoutExpired:
            code, output = 124, "TIMEOUT"
        except (OSError, subprocess.SubprocessError) as exc:
            code, output = 127, f"EXEC_FAILED: {exc}"
        clean = redact(output)[-OUTPUT_CAP:]
        digest = hashlib.sha256(clean.encode()).hexdigest()
        status = "EXECUTED" if code == 0 else "FAILED"
        self.db.execute("UPDATE privileged_requests SET status=?,exit_code=?,output_redacted=?,output_sha256=? WHERE id=?",
                        (status, code, clean, digest, rid))
        self.db.event("privileged", rid, "PRIVILEGED_" + status, f"by=user:{user_id} exit={code} output_sha256={digest}")
        return self._row(rid)

    def _cas(self, rid: int, expected: str, new: str, **fields) -> bool:
        sets = ",".join(f"{k}=?" for k in fields)
        sql = f"UPDATE privileged_requests SET status=?{',' + sets if sets else ''} WHERE id=? AND status=?"
        with self.db.connect() as conn:
            cur = conn.execute(sql, (new, *fields.values(), rid, expected))
            return cur.rowcount == 1

    def list_for_workspace(self, workspace_id: int) -> list[dict]:
        return self.db.all("SELECT id,operation,params_json,reason,requested_by,requested_at,status,decided_by,"
                           "decided_at,expires_at,executed_at,exit_code,output_sha256 FROM privileged_requests "
                           "WHERE workspace_id=? ORDER BY id DESC LIMIT 50", (workspace_id,))
