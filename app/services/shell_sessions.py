"""Native Shell sessions: the third session mode beside Codex and Claude.

A Shell session is a real interactive bash on a PTY in an Agent
Workspace's worktree. It runs as the ProjectFlow service user and nothing
more. This module never elevates, never calls sudo, and refuses to start a
shell at all if the service itself runs as root.

It is deliberately separate from AgentSessionManager and agent_sessions:
the Builder decision engine (latest_session, start-all-builders, review
readiness, prompt delivery) must never mistake an operator's shell for a
Builder session. Codex/Claude behavior is therefore unchanged by this
module.

Contract
- OFF by default. PROJECTFLOW_SHELL_SESSIONS=1 enables it; anything else
  keeps it disabled (fail closed). Hosted mode (AUTH_MODE=required) also
  needs PROJECTFLOW_SHELL_HOSTED=1: the shell runs as the service uid.
- Environment is an allowlist (PATH, HOME, LANG, ...). ProjectFlow's own
  secrets (session secret, encryption keys, GitHub App key, SMTP password,
  provider tokens) are never inherited.
- Exit status: the generated rcfile adds a PROMPT_COMMAND hook that prints
  a private OSC sequence carrying the previous command's status and a
  per-session nonce. The nonce is a non-exported shell variable, so child
  programs do not inherit it and ordinary output cannot forge a status.
- Cancellation sends SIGINT to the PTY's foreground process group, only
  after checking that the group belongs to this session's own Unix
  session (never a stranger's process).
- Stop sends SIGHUP to the shell's process group, then SIGKILL to every
  process still in the shell's Unix session after a short grace period.
  This is cleanup, not containment: a process that leaves the session
  (setsid, systemd-run --user, cron) survives, as any same-uid shell can.
- Capacity: a per-host live-session cap and a minimum MemAvailable check.
- Lifecycle: idle timeout, maximum lifetime, detached timeout (no viewer),
  and startup reconciliation (an in-process PTY never survives a restart,
  so a stale RUNNING row becomes LOST).
- Audit/provenance: start/attach/detach/cancel/stop/exit events record the
  actor, surface, client address, node, uid, pid and launcher SHA-256.
  Command text is never recorded (it can contain secrets); exit statuses
  and counts are.
"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import pty
import re
import secrets
import shutil
import signal
import socket
import struct
import tempfile
import termios
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from app.services.secret_redaction import redact

ENABLE_ENV = "PROJECTFLOW_SHELL_SESSIONS"
# Hosted mode (AUTH_MODE=required) needs this second, separate opt-in: a
# shell runs as the ProjectFlow service uid, so granting it to tenant ADMINs
# is a host-operator trust decision, never implied by enabling shells.
HOSTED_ENABLE_ENV = "PROJECTFLOW_SHELL_HOSTED"
LIVE_STATUSES = ("STARTING", "RUNNING")

SHELL_SCHEMA = """
CREATE TABLE IF NOT EXISTS shell_sessions(
  id INTEGER PRIMARY KEY,
  workspace_id INTEGER NOT NULL REFERENCES agent_workspaces(id),
  task_id INTEGER,
  node_id TEXT NOT NULL,
  shell TEXT NOT NULL,
  launcher_sha256 TEXT NOT NULL,
  cwd TEXT NOT NULL,
  uid INTEGER NOT NULL,
  pid INTEGER,
  status TEXT NOT NULL DEFAULT 'STARTING',
  started_by TEXT NOT NULL,
  started_surface TEXT NOT NULL,
  client_addr TEXT,
  attach_token_sha256 TEXT NOT NULL,
  started_at TEXT NOT NULL,
  last_activity_at TEXT,
  last_input_at TEXT,
  exited_at TEXT,
  exit_code INTEGER,
  stop_reason TEXT,
  command_count INTEGER NOT NULL DEFAULT 0,
  last_command_exit INTEGER,
  last_command_at TEXT,
  cancel_count INTEGER NOT NULL DEFAULT 0,
  transcript_tail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_shell_sessions_workspace ON shell_sessions(workspace_id);
CREATE INDEX IF NOT EXISTS idx_shell_sessions_status ON shell_sessions(status);
"""

#: Environment variables a native shell inherits. Everything else, in
#: particular every WORKSPACE_MANAGER_* setting and any provider token, is
#: dropped.
ENV_ALLOWLIST = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LANGUAGE", "TZ", "TMPDIR")
ENV_PREFIX_ALLOWLIST = ("LC_",)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ShellError(RuntimeError):
    """`http_status` lets the route layer map refusals without guessing."""

    def __init__(self, code: str, message: str, http_status: int = 409):
        self.code = code
        self.http_status = http_status
        super().__init__(message)


@dataclass(frozen=True)
class ShellPolicy:
    enabled: bool = False
    hosted_enabled: bool = False
    max_sessions: int = 4
    min_mem_available_mb: int = 256
    idle_timeout_seconds: int = 1800
    detached_timeout_seconds: int = 900
    max_lifetime_seconds: int = 8 * 3600
    stop_grace_seconds: float = 2.0
    node_id: str = field(default_factory=socket.gethostname)
    shell: str = "bash"

    @classmethod
    def from_env(cls, environ=None) -> "ShellPolicy":
        env = os.environ if environ is None else environ

        def _int(name, default):
            try:
                value = int(env.get(name, default))
            except (TypeError, ValueError):
                return default
            return value if value > 0 else default

        return cls(
            enabled=env.get(ENABLE_ENV, "").strip() == "1",
            hosted_enabled=env.get(HOSTED_ENABLE_ENV, "").strip() == "1",
            max_sessions=_int("PROJECTFLOW_SHELL_MAX_SESSIONS", 4),
            min_mem_available_mb=_int("PROJECTFLOW_SHELL_MIN_MEM_MB", 256),
            idle_timeout_seconds=_int("PROJECTFLOW_SHELL_IDLE_TIMEOUT", 1800),
            detached_timeout_seconds=_int("PROJECTFLOW_SHELL_DETACHED_TIMEOUT", 900),
            max_lifetime_seconds=_int("PROJECTFLOW_SHELL_MAX_LIFETIME", 8 * 3600),
            node_id=(env.get("PROJECTFLOW_NODE_ID") or socket.gethostname()).strip()[:64] or "local",
        )


def sanitized_env(source: dict[str, str], *, session_id: int, node_id: str) -> dict[str, str]:
    env = {k: v for k, v in source.items()
           if k in ENV_ALLOWLIST or any(k.startswith(p) for p in ENV_PREFIX_ALLOWLIST)}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["PROJECTFLOW_SHELL_SESSION"] = str(session_id)
    env["PROJECTFLOW_NODE"] = node_id
    return env


def mem_available_mb() -> int | None:
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


# ---- exit-status markers ------------------------------------------------

MARKER_PREFIX = b"\x1b]6973;pf;"
MARKER_RE = re.compile(rb"\x1b\]6973;pf;([0-9a-f]{32});rc=(\d{1,3})\x07")
_ANY_MARKER_RE = re.compile(rb"\x1b\]6973;pf;[^\x07]{0,64}\x07")


def build_rcfile(nonce: str) -> str:
    """Bash rcfile: the user's own ~/.bashrc first (a native shell), then
    the exit-status hook. `__pf_nonce` is not exported. The hook keeps any
    PROMPT_COMMAND the user's bashrc set, and preserves `$?` for it."""
    assert re.fullmatch(r"[0-9a-f]{32}", nonce)
    return (
        "[ -f \"$HOME/.bashrc\" ] && . \"$HOME/.bashrc\"\n"
        f"__pf_nonce={nonce}\n"
        "__pf_status() { local __pf_rc=$?; "
        "printf '\\033]6973;pf;%s;rc=%s\\007' \"$__pf_nonce\" \"$__pf_rc\"; return $__pf_rc; }\n"
        "case \"$PROMPT_COMMAND\" in *__pf_status*) ;; "
        "*) PROMPT_COMMAND=\"__pf_status${PROMPT_COMMAND:+; $PROMPT_COMMAND}\" ;; esac\n"
    )


class ExitMarkerParser:
    """Finds this session's nonce-bound markers across chunk boundaries.
    Returns the exit statuses found; a marker with another nonce is
    ignored (and stripped from the transcript all the same)."""

    CARRY = 64

    def __init__(self, nonce: str):
        self.nonce = nonce.encode("ascii")
        self._carry = b""
        self.first_prompt_seen = False

    def feed(self, chunk: bytes) -> list[int]:
        data = self._carry + chunk
        found: list[int] = []
        last_end = 0
        for m in MARKER_RE.finditer(data):
            last_end = m.end()
            if m.group(1) == self.nonce:
                if not self.first_prompt_seen:
                    # The first prompt reports the rcfile's own status,
                    # not a command the user ran.
                    self.first_prompt_seen = True
                else:
                    found.append(int(m.group(2)))
        tail = data[last_end:]
        idx = tail.rfind(b"\x1b")
        self._carry = tail[idx:][-self.CARRY:] if idx != -1 and len(tail) - idx < self.CARRY else b""
        return found


def strip_markers(data: bytes) -> bytes:
    return _ANY_MARKER_RE.sub(b"", data)


# ---- process helpers ----------------------------------------------------

def _processes_in_session(sid: int) -> list[int]:
    """Every live PID whose Unix session id is `sid` (Linux /proc)."""
    pids: list[int] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return pids
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            fields = stat[stat.rindex(")") + 2:].split()
            if int(fields[3]) == sid:
                pids.append(int(entry.name))
        except (OSError, ValueError, IndexError):
            continue
    return pids


class LiveShell:
    BUFFER_CAP = 200_000

    def __init__(self, session_id: int, master_fd: int, pid: int, nonce: str, attach_token: str,
                 rcfile: str, on_exit: Callable[[int | None], None], on_activity: Callable[[], None],
                 on_status: Callable[[int], None]):
        self.id = session_id
        self.master_fd = master_fd
        self.pid = pid
        self.attach_token = attach_token
        self.rcfile = rcfile
        self.on_exit, self.on_activity, self.on_status = on_exit, on_activity, on_status
        self.parser = ExitMarkerParser(nonce)
        self._lock = threading.Lock()
        self._buffer = bytearray()
        self._subscribers: set = set()
        self._event_subscribers: set = set()
        self.closed = False
        self.exit_code: int | None = None
        self.started_monotonic = time.monotonic()
        self.last_activity = time.monotonic()
        self.detached_since: float | None = time.monotonic()
        self.stop_reason: str | None = None
        self._wait_lock = threading.Lock()
        self._reaped = False
        self._wait_code: int | None = None
        self._thread = threading.Thread(target=self._read_loop, name=f"shell-{session_id}", daemon=True)
        self._thread.start()

    # reader ------------------------------------------------------------
    def _read_loop(self) -> None:
        while True:
            try:
                chunk = os.read(self.master_fd, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                self._finish()
                return
            statuses = self.parser.feed(chunk)
            if self.rcfile and self.parser.first_prompt_seen:
                self._remove_rcfile()
            with self._lock:
                self._buffer.extend(chunk)
                if len(self._buffer) > self.BUFFER_CAP:
                    del self._buffer[: len(self._buffer) - self.BUFFER_CAP]
                subs = list(self._subscribers)
                event_subs = list(self._event_subscribers)
            self.last_activity = time.monotonic()
            self.on_activity()
            for send in subs:
                try:
                    send(chunk)
                except Exception:
                    pass
            for rc in statuses:
                self.on_status(rc)
                for send in event_subs:
                    try:
                        send({"type": "exit_status", "rc": rc})
                    except Exception:
                        pass

    def _remove_rcfile(self) -> None:
        try:
            os.unlink(self.rcfile)
        except OSError:
            pass
        self.rcfile = ""

    @staticmethod
    def _decode_status(status: int) -> int | None:
        if os.WIFEXITED(status):
            return os.WEXITSTATUS(status)
        if os.WIFSIGNALED(status):
            return 128 + os.WTERMSIG(status)
        return None

    def poll_exit(self) -> bool:
        """True once bash itself has exited (reaped here or in _finish)."""
        with self._wait_lock:
            if self._reaped:
                return True
            try:
                pid, status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                self._reaped = True
                return True
            if pid == 0:
                return False
            self._reaped, self._wait_code = True, self._decode_status(status)
            return True

    def kill_leftovers(self) -> list[int]:
        """SIGKILL every process still in this shell's Unix session. Used
        when bash has gone but a job (e.g. `nohup cmd &`) holds the PTY
        open: the managed shell owns its session, so nothing outlives it
        uncounted. Detached daemons (setsid) are outside its session."""
        killed = []
        for pid in _processes_in_session(self.pid):
            try:
                os.kill(pid, signal.SIGKILL)
                killed.append(pid)
            except (ProcessLookupError, PermissionError):
                pass
        return killed

    def _finish(self) -> None:
        with self._wait_lock:
            if not self._reaped:
                try:
                    _, status = os.waitpid(self.pid, 0)
                    self._wait_code = self._decode_status(status)
                except ChildProcessError:
                    pass
                self._reaped = True
            code = self._wait_code
        self.kill_leftovers()
        self.exit_code = code
        self.closed = True
        try:
            os.close(self.master_fd)
        except OSError:
            pass
        if self.rcfile:
            self._remove_rcfile()
        with self._lock:
            event_subs = list(self._event_subscribers)
        for send in event_subs:
            try:
                send({"type": "exit", "exit_code": code, "reason": self.stop_reason})
            except Exception:
                pass
        self.on_exit(code)

    # viewers -------------------------------------------------------------
    def subscribe(self, send, send_event) -> bytes:
        with self._lock:
            self._subscribers.add(send)
            self._event_subscribers.add(send_event)
            self.detached_since = None
            return bytes(self._buffer)

    def unsubscribe(self, send, send_event) -> None:
        with self._lock:
            self._subscribers.discard(send)
            self._event_subscribers.discard(send_event)
            if not self._subscribers:
                self.detached_since = time.monotonic()

    def viewer_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def tail(self) -> bytes:
        with self._lock:
            return bytes(self._buffer)

    # input / control -----------------------------------------------------
    def write(self, data: bytes) -> None:
        if self.closed:
            raise ShellError("SESSION_CLOSED", "Shell session is no longer running", 410)
        view = memoryview(data)
        while view:
            try:
                written = os.write(self.master_fd, view)
            except OSError as exc:
                if exc.errno == errno.EAGAIN:
                    time.sleep(0.01)
                    continue
                raise ShellError("SESSION_CLOSED", "Shell session is no longer running", 410) from exc
            view = view[written:]

    def resize(self, rows: int, cols: int) -> None:
        if self.closed:
            return
        rows = max(2, min(int(rows), 500))
        cols = max(10, min(int(cols), 1000))
        try:
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def foreground_pgrp(self) -> int | None:
        try:
            return os.tcgetpgrp(self.master_fd)
        except OSError:
            return None

    def cancel(self) -> str:
        """SIGINT to the foreground job, only if it is in this shell's own
        Unix session. At a bare prompt it sends ^C so readline clears the
        line, the same as a local terminal."""
        if self.closed:
            raise ShellError("SESSION_CLOSED", "Shell session is no longer running", 410)
        pgrp = self.foreground_pgrp()
        if pgrp and pgrp != self.pid:
            try:
                if os.getsid(pgrp) == self.pid:
                    os.killpg(pgrp, signal.SIGINT)
                    return "SIGINT_FOREGROUND"
            except (ProcessLookupError, PermissionError):
                pass
        self.write(b"\x03")
        return "CTRL_C_PROMPT"

    def stop(self, reason: str, grace_seconds: float = 2.0) -> None:
        if self.closed:
            return
        self.stop_reason = reason
        try:
            os.killpg(self.pid, signal.SIGHUP)
        except (ProcessLookupError, PermissionError):
            pass

        def _escalate():
            deadline = time.monotonic() + grace_seconds
            while time.monotonic() < deadline:
                if not _processes_in_session(self.pid) and self.closed:
                    return
                time.sleep(0.05)
            self.kill_leftovers()
        threading.Thread(target=_escalate, name=f"shell-stop-{self.id}", daemon=True).start()


class ShellSessionService:
    def __init__(self, db, policy: ShellPolicy | None = None, *, which=shutil.which,
                 geteuid=os.geteuid, mem_probe=mem_available_mb, environ=None,
                 reap_interval: float = 15.0):
        self.db = db
        self.policy = policy if policy is not None else ShellPolicy.from_env()
        self.which, self.geteuid, self.mem_probe = which, geteuid, mem_probe
        self.environ = os.environ if environ is None else environ
        self.reap_interval = reap_interval
        self._live: dict[int, LiveShell] = {}
        self._lock = threading.Lock()
        self._reaper: threading.Thread | None = None
        self._stop_reaper = threading.Event()
        with db.connect() as conn:
            conn.executescript(SHELL_SCHEMA)

    # ---- policy ---------------------------------------------------------
    def status(self) -> dict:
        return {"enabled": self.policy.enabled, "node_id": self.policy.node_id,
                "live_sessions": len(self._live), "max_sessions": self.policy.max_sessions,
                "mem_available_mb": self.mem_probe(), "min_mem_available_mb": self.policy.min_mem_available_mb,
                "runs_as_root": self.geteuid() == 0, "nodes": [self.policy.node_id]}

    def _admit(self, node_id: str | None) -> str:
        if not self.policy.enabled:
            raise ShellError("SHELL_DISABLED", f"Shell sessions are disabled ({ENABLE_ENV}=1 enables them)", 404)
        if self.geteuid() == 0:
            raise ShellError("SHELL_REFUSED_ROOT", "ProjectFlow is running as root; a shell would be a root shell. Refused.", 403)
        if node_id not in (None, "", "local", self.policy.node_id):
            raise ShellError("NODE_NOT_AVAILABLE",
                             f"Node {node_id!r} is not this ProjectFlow host ({self.policy.node_id}). "
                             "Use Terminal MCP's node picker for fleet nodes.", 400)
        with self._lock:
            live = sum(1 for s in self._live.values() if not s.closed)
        if live >= self.policy.max_sessions:
            raise ShellError("SHELL_CAPACITY_EXCEEDED",
                             f"{live}/{self.policy.max_sessions} shell sessions already running on {self.policy.node_id}", 429)
        mem = self.mem_probe()
        if mem is not None and mem < self.policy.min_mem_available_mb:
            raise ShellError("NODE_CAPACITY_LOW",
                             f"MemAvailable {mem} MiB < {self.policy.min_mem_available_mb} MiB on {self.policy.node_id}", 503)
        executable = self.which(self.policy.shell)
        if not executable:
            raise ShellError("SHELL_NOT_FOUND", f"{self.policy.shell} not found on PATH", 409)
        return executable

    # ---- lifecycle ------------------------------------------------------
    def start(self, *, workspace_id: int, task_id: int | None, cwd: str | Path, actor: str,
              surface: str = "web", client_addr: str | None = None, node_id: str | None = None) -> int:
        executable = self._admit(node_id)
        cwd = str(cwd)
        if not Path(cwd).is_dir():
            raise ShellError("WORKTREE_NOT_FOUND", "Worktree không còn tồn tại", 409)
        nonce = secrets.token_hex(16)
        attach_token = secrets.token_urlsafe(32)
        rc_text = build_rcfile(nonce)
        launcher_sha = hashlib.sha256(json.dumps([executable, "--rcfile", "<rcfile>", "-i"]).encode()
                                      + rc_text.replace(nonce, "<nonce>").encode()).hexdigest()
        sid = self.db.execute(
            "INSERT INTO shell_sessions(workspace_id,task_id,node_id,shell,launcher_sha256,cwd,uid,status,"
            "started_by,started_surface,client_addr,attach_token_sha256,started_at,last_activity_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (workspace_id, task_id, self.policy.node_id, executable, launcher_sha, cwd, self.geteuid(), "STARTING",
             actor, surface, client_addr, hashlib.sha256(attach_token.encode()).hexdigest(), now(), now()))
        fd, rcfile = tempfile.mkstemp(prefix="pf-shell-", suffix=".rc")
        try:
            os.write(fd, rc_text.encode())
        finally:
            os.close(fd)
        os.chmod(rcfile, 0o600)
        env = sanitized_env(dict(self.environ), session_id=sid, node_id=self.policy.node_id)
        argv = [executable, "--rcfile", rcfile, "-i"]
        try:
            pid, master_fd = pty.fork()
        except OSError as exc:
            os.unlink(rcfile)
            self.db.execute("UPDATE shell_sessions SET status='FAILED',exited_at=?,stop_reason=? WHERE id=?",
                            (now(), "PTY_SPAWN_FAILED", sid))
            raise ShellError("PTY_SPAWN_FAILED", str(exc), 500) from exc
        if pid == 0:  # child
            try:
                os.chdir(cwd)
                os.execve(argv[0], argv, env)
            finally:
                os._exit(127)

        def on_exit(code):
            live = self._live.get(sid)
            reason = (live.stop_reason if live else None) or "SHELL_EXITED"
            tail = strip_markers(live.tail()) if live else b""
            self.db.execute(
                "UPDATE shell_sessions SET status='EXITED',exited_at=?,exit_code=?,stop_reason=?,transcript_tail=? WHERE id=?",
                (now(), code, reason, redact(tail.decode("utf-8", "replace")), sid))
            self.db.event("shell", sid, "SHELL_EXITED", f"exit_code={code} reason={reason}")
            with self._lock:
                self._live.pop(sid, None)

        last_write = [0.0]

        def on_activity():
            t = time.monotonic()
            if t - last_write[0] >= 2.0:  # bound DB writes under heavy output
                last_write[0] = t
                self.db.execute("UPDATE shell_sessions SET last_activity_at=? WHERE id=?", (now(), sid))

        def on_status(rc):
            self.db.execute(
                "UPDATE shell_sessions SET command_count=command_count+1,last_command_exit=?,last_command_at=? WHERE id=?",
                (rc, now(), sid))

        live = LiveShell(sid, master_fd, pid, nonce, attach_token, rcfile, on_exit, on_activity, on_status)
        with self._lock:
            self._live[sid] = live
        self.db.execute("UPDATE shell_sessions SET status='RUNNING',pid=? WHERE id=?", (pid, sid))
        self.db.event("shell", sid, "SHELL_STARTED",
                      f"workspace={workspace_id} actor={actor} surface={surface} client={client_addr or '-'} "
                      f"node={self.policy.node_id} uid={self.geteuid()} pid={pid} launcher_sha256={launcher_sha}")
        self._ensure_reaper()
        return sid

    def get(self, sid: int) -> LiveShell | None:
        return self._live.get(sid)

    def row(self, sid: int) -> dict | None:
        return self.db.one("SELECT * FROM shell_sessions WHERE id=?", (sid,))

    def verify_attach_token(self, sid: int, token: str | None) -> bool:
        row = self.row(sid)
        if not row or not token:
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        return secrets.compare_digest(digest, row["attach_token_sha256"])

    def record_input(self, sid: int) -> None:
        live = self._live.get(sid)
        if live:
            live.last_activity = time.monotonic()

    def cancel(self, sid: int, actor: str) -> str:
        live = self._live.get(sid)
        if not live:
            raise ShellError("SESSION_CLOSED", "Shell session is no longer running", 410)
        how = live.cancel()
        self.db.execute("UPDATE shell_sessions SET cancel_count=cancel_count+1 WHERE id=?", (sid,))
        self.db.event("shell", sid, "SHELL_CANCEL", f"actor={actor} method={how}")
        return how

    def stop(self, sid: int, actor: str, reason: str = "STOPPED_BY_USER") -> bool:
        live = self._live.get(sid)
        if not live:
            return False
        self.db.event("shell", sid, "SHELL_STOP_REQUESTED", f"actor={actor} reason={reason}")
        live.stop(reason, self.policy.stop_grace_seconds)
        return True

    def audit(self, sid: int, action: str, details: str) -> None:
        self.db.event("shell", sid, action, details)

    def list_for_workspace(self, workspace_id: int) -> list[dict]:
        return self.db.all("SELECT * FROM shell_sessions WHERE workspace_id=? ORDER BY id DESC LIMIT 20", (workspace_id,))

    def list_live(self) -> list[dict]:
        return self.db.all("SELECT * FROM shell_sessions WHERE status IN ('STARTING','RUNNING') ORDER BY id DESC")

    # ---- cleanup --------------------------------------------------------
    def reap_once(self) -> list[tuple[int, str]]:
        """One pass of the lifecycle rules. Returns (sid, reason) stopped."""
        stopped = []
        t = time.monotonic()
        with self._lock:
            sessions = list(self._live.items())
        for sid, live in sessions:
            if live.closed:
                continue
            if live.poll_exit():
                # bash is gone but something still holds the PTY open.
                live.stop_reason = live.stop_reason or "SHELL_EXITED"
                live.kill_leftovers()
                continue
            reason = None
            if t - live.started_monotonic >= self.policy.max_lifetime_seconds:
                reason = "MAX_LIFETIME"
            elif t - live.last_activity >= self.policy.idle_timeout_seconds:
                reason = "IDLE_TIMEOUT"
            elif live.detached_since is not None and t - live.detached_since >= self.policy.detached_timeout_seconds:
                reason = "DETACHED_TIMEOUT"
            if reason:
                self.stop(sid, "system:reaper", reason)
                stopped.append((sid, reason))
        return stopped

    def _ensure_reaper(self) -> None:
        if self._reaper and self._reaper.is_alive():
            return

        def loop():
            while not self._stop_reaper.wait(self.reap_interval):
                try:
                    self.reap_once()
                except Exception:
                    pass
        self._reaper = threading.Thread(target=loop, name="shell-reaper", daemon=True)
        self._reaper.start()

    def shutdown(self, reason: str = "SERVICE_SHUTDOWN") -> None:
        self._stop_reaper.set()
        with self._lock:
            ids = list(self._live)
        for sid in ids:
            self.stop(sid, "system:shutdown", reason)

    def reconcile_on_startup(self) -> None:
        """A PTY never survives a restart of this process. Any row still
        live belonged to a previous process: mark it LOST, never RUNNING."""
        self.db.execute(
            "UPDATE shell_sessions SET status='LOST',exited_at=?,stop_reason='SERVICE_RESTARTED' "
            "WHERE status IN ('STARTING','RUNNING')", (now(),))
