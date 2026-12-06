"""Agentic Factory DEV preview (OFF unless PROJECTFLOW_AGENTIC_FACTORY_DEV=1).

A thin DEV driver over the EXISTING pieces -- no new engine:
  ProjectFlow `tasks` row (DEV DB) -> `TmcpDispatchBridge` (D1 lease fence,
  ledger, exact-commit completion) -> `pf_surface_turn` over the MCP SDK
  streamable-HTTP client with a scoped staging bearer token -> TMCP `/pf/mcp`
  (#174, real PfServiceTokenVerifier) -> DirectTaskSupervisor -> tmux.

It is the composition `scripts/e2e_pf_surface` proves, run as a service. The
execution lane is a DEV *shell executor*: the dispatched prompt is a shell
command typed into a bash pane on a PRIVATE tmux socket. No LLM agent is
started, so there is no context/usage to report (shown as not applicable,
never invented).

Not wired: `AutonomousExecutionService._launch_via_tmcp` (PROJECTFLOW_TMCP_BRIDGE
stays OFF; `app/main.py` injects no bridge). This module never enables it.

Isolation is refused-if-wrong: every path must live under AF_DEV_ROOT, the
tmux socket must be af-dev-*, the receiver must be loopback on a
non-production port. The token is read from a 0600 file per call and never
rendered, logged or stored.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from app.services.secret_redaction import redact

ENV_FLAG = "PROJECTFLOW_AGENTIC_FACTORY_DEV"
AUTHORITY = "projectflow-supervisor"
BRANCH = "agent/af-dev/task"
PRODUCTION_PORTS = {8765, 8766, 8767, 8768}
EXECUTION_MODE = "DEV_SHELL_EXECUTOR"


class AgenticFactoryConfigError(RuntimeError):
    pass


def enabled(environ=None) -> bool:
    return (environ if environ is not None else os.environ).get(ENV_FLAG, "").strip() == "1"


class AgenticFactoryDev:
    def __init__(self, db, environ=None):
        env = environ if environ is not None else os.environ
        self.db = db
        self.root = Path(env.get("AF_DEV_ROOT", "")).expanduser()
        self.url = env.get("AF_DEV_TMCP_URL", "")
        self.token_file = Path(env.get("AF_DEV_TOKEN_FILE", ""))
        self.socket = env.get("AF_DEV_TMUX_SOCKET", "")
        self.node = env.get("AF_DEV_NODE_LABEL", "dell-linux (DEV)")
        self.holder = env.get("AF_DEV_HOLDER", "pf-af-dev-holder")
        self.lease_ttl = int(env.get("AF_DEV_LEASE_TTL", "300"))
        self.done_timeout = float(env.get("AF_DEV_DONE_TIMEOUT", "90"))
        self._validate()
        self.work = self.root / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.root / "pf" / "bridge-ledger.db"
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        from app.services.tmcp_dispatch_bridge import DispatchLedger
        self.ledger = DispatchLedger(self.ledger_path)
        self._lock = threading.Lock()
        self._running: set[int] = set()

    # -- isolation ---------------------------------------------------------
    def _validate(self) -> None:
        from urllib.parse import urlparse
        if not self.root.is_absolute() or not self.root.is_dir():
            raise AgenticFactoryConfigError("AF_DEV_ROOT must be an existing absolute directory")
        u = urlparse(self.url)
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or not u.port \
                or u.port in PRODUCTION_PORTS or u.path != "/pf/mcp":
            raise AgenticFactoryConfigError("AF_DEV_TMCP_URL must be loopback /pf/mcp on a non-production port")
        if not self.socket.startswith("af-dev-"):
            raise AgenticFactoryConfigError("AF_DEV_TMUX_SOCKET must be a private af-dev-* socket")
        if self.root not in self.token_file.resolve().parents:
            raise AgenticFactoryConfigError("AF_DEV_TOKEN_FILE must live under AF_DEV_ROOT")

    def _token(self) -> str:
        st = self.token_file.stat()
        if stat.S_IMODE(st.st_mode) & 0o077:
            raise AgenticFactoryConfigError("token file must be 0600")
        return self.token_file.read_text().strip()

    # -- transport ---------------------------------------------------------
    def _turn(self):
        url, token_of = self.url, self._token

        async def turn(args: dict[str, Any]) -> dict[str, Any]:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client
            from mcp.shared._httpx_utils import create_mcp_http_client

            from app.services.tmcp_dispatch_bridge import pf_surface_turn
            async with create_mcp_http_client(headers={"Authorization": f"Bearer {token_of()}"}) as http, \
                    streamable_http_client(url, http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as client:
                    await client.initialize()
                    return await pf_surface_turn(client)(args)
        return turn

    def _fence(self):
        return self.db.lease_fence(AUTHORITY, self.holder)

    def bridge(self, repo: Path):
        from app.services.git_workspace import GitWorkspaceService
        from app.services.tmcp_dispatch_bridge import RepoGitEvidence, TmcpDispatchBridge, receiver_capabilities_via
        turn = self._turn()

        def report_of(row):
            path = self._report_path(row["task_id"])
            try:
                return json.loads(path.read_text()) if path.exists() else None
            except ValueError:
                return None
        return TmcpDispatchBridge(
            self.ledger, turn, enabled=True, git=RepoGitEvidence(GitWorkspaceService(self.work), repo),
            fence_authority=self._fence, receiver_capabilities=receiver_capabilities_via(turn),
            report_of=report_of, lease_is_current=lambda: self._fence() is not None)

    # -- helpers -----------------------------------------------------------
    def _tmux(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["tmux", "-L", self.socket, *args], check=check, capture_output=True,
                              text=True, timeout=10)

    def _git(self, repo: Path, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True,
                              timeout=30).stdout.strip()

    def _repo(self, task_id: int) -> Path:
        return self.work / f"task-{task_id}"

    def _report_path(self, task_id: int) -> Path:
        return self.work / f"task-{task_id}.report.json"

    def _session(self, task_id: int) -> str:
        return f"agent-af-{task_id}"

    def _prompt(self, task_id: int, key: str) -> str:
        repo, report = self._repo(task_id), self._report_path(task_id)
        payload = (f'{{"request_key":"{key}","pf_task_id":{task_id},"attempt":0,'
                   f'"tmcp_task_id":"{{TMCP_TASK_ID}}","branch":"{BRANCH}","worktree":"{repo}","commit":"%s"}}')
        return (f"cd {repo} && echo 'af-dev task {task_id}' >> WORK.md && git add WORK.md && "
                f"git commit -q -m 'af-dev task {task_id}' -m 'ProjectFlow-Dispatch: {key}' && "
                f"printf '{payload}\\n' \"$(git rev-parse HEAD)\" > {report} && "
                f"printf 'TMCP-%s:%s\\n' DONE {{TMCP_TASK_ID}}")

    def _event(self, task_id: int, action: str, detail: str = "") -> None:
        self.db.event("task", task_id, action, detail[:1000])

    def _set_status(self, task_id: int, status: str) -> None:
        self.db.execute("UPDATE tasks SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, task_id))

    # -- actions -----------------------------------------------------------
    def create_test_task(self) -> int:
        slug = f"af-dev-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
        self.db.execute("INSERT INTO tasks(slug,title,description,status) VALUES(?,?,?,?)",
                        (slug, "Agentic Factory DEV disposable test task",
                         f"Disposable DEV task: one attributed commit via TMCP /pf/mcp ({EXECUTION_MODE}).", "OPEN"))
        task_id = self.db.one("SELECT id FROM tasks WHERE slug=?", (slug,))["id"]
        self._event(task_id, "AF_DEV_TASK_CREATED", f"slug={slug} mode={EXECUTION_MODE}")
        return task_id

    def start(self, task_id: int | None = None) -> int:
        task_id = task_id or self.create_test_task()
        with self._lock:
            if task_id in self._running:
                return task_id
            self._running.add(task_id)
        threading.Thread(target=self._run_safe, args=(task_id,), daemon=True, name=f"af-dev-{task_id}").start()
        return task_id

    def _run_safe(self, task_id: int) -> None:
        try:
            self.run(task_id)
        except Exception as exc:  # noqa: BLE001 -- recorded, never hidden
            self._event(task_id, "AF_DEV_RUN_ERROR", redact(f"{type(exc).__name__}: {exc}"))
            self._set_status(task_id, "BLOCKED")
        finally:
            with self._lock:
                self._running.discard(task_id)

    def run(self, task_id: int) -> dict[str, Any]:
        repo = self._repo(task_id)
        if not repo.exists():
            repo.mkdir(parents=True)
            self._git(repo, "init", "-q", "-b", BRANCH)
            self._git(repo, "config", "user.email", "af-dev@example.invalid")
            self._git(repo, "config", "user.name", "af-dev")
            self._git(repo, "commit", "-q", "--allow-empty", "-m", "af-dev base")
        base = self._git(repo, "rev-parse", "HEAD") if not self.ledger_row_for(task_id) else \
            self.ledger_row_for(task_id)["base_commit"]
        session = self._session(task_id)
        if self._tmux("has-session", "-t", session, check=False).returncode != 0:
            self._tmux("new-session", "-d", "-s", session, "-x", "200", "-y", "50", "-c", str(repo),
                       "-e", "PS1=$ ", "bash", "--norc", "--noprofile")
            time.sleep(0.5)
        # The same D1 authority the PF supervisor tick uses: wait briefly while
        # that tick holds it (one holder at a time), never steal it.
        generation, deadline = None, time.time() + 60
        while generation is None and time.time() < deadline:
            generation = self.db.acquire_lease_generation(AUTHORITY, self.holder, self.lease_ttl)
            if generation is None:
                time.sleep(1.0)
        self._event(task_id, "AF_DEV_LEASE", f"authority={AUTHORITY} holder={self.holder} generation={generation}")
        if generation is None:
            self._set_status(task_id, "BLOCKED")
            return {"outcome": "BLOCKED", "code": "FENCE_AUTHORITY_BUSY"}
        try:
            return self._dispatch_and_verify(task_id, repo, base, session)
        finally:
            self.db.release_lease(AUTHORITY, self.holder, generation)

    def _dispatch_and_verify(self, task_id: int, repo: Path, base: str, session: str) -> dict[str, Any]:
        bridge = self.bridge(repo)
        from app.services.tmcp_dispatch_bridge import request_key
        key = request_key(task_id, task_id, 0)
        prompt = self._prompt(task_id, key)
        self._set_status(task_id, "DISPATCHING")
        first = asyncio.run(bridge.dispatch(task_id=task_id, workspace_id=task_id, attempt=0, target=session,
                                            prompt=prompt, base_commit=base, branch=BRANCH, worktree=str(repo)))
        self._event(task_id, "AF_DEV_DISPATCH", json.dumps(first, sort_keys=True))
        if first.get("outcome") not in ("DISPATCHED", "DONE"):
            self._set_status(task_id, "BLOCKED")
            return first
        self._set_status(task_id, "RUNNING")
        deadline, last = time.time() + self.done_timeout, first
        while time.time() < deadline:
            last = asyncio.run(bridge.observe(key))
            if last.get("outcome") in ("DONE", "FAILED", "BLOCKED"):
                break
            time.sleep(1.0)
        self._event(task_id, "AF_DEV_OBSERVE", json.dumps(last, sort_keys=True))
        if last.get("outcome") != "DONE":
            self._set_status(task_id, "BLOCKED" if last.get("outcome") != "FAILED" else "FAILED")
            return last
        # Anti-duplicate proof: the SAME key again must not send a second input.
        again = asyncio.run(bridge.dispatch(task_id=task_id, workspace_id=task_id, attempt=0, target=session,
                                            prompt=prompt, base_commit=base, branch=BRANCH, worktree=str(repo)))
        commits = int(self._git(repo, "rev-list", "--count", f"--grep=ProjectFlow-Dispatch: {key}", BRANCH))
        self._event(task_id, "AF_DEV_DEDUP_CHECK",
                    json.dumps({"redispatch": again, "attributed_commits": commits}, sort_keys=True))
        self._set_status(task_id, "DONE" if again.get("outcome") == "DONE" and commits == 1 else "BLOCKED")
        return last

    # -- read model --------------------------------------------------------
    def ledger_row_for(self, task_id: int) -> dict | None:
        from app.services.tmcp_dispatch_bridge import request_key
        return self.ledger.get(request_key(task_id, task_id, 0))

    def _pane_tail(self, session: str, lines: int = 30) -> str | None:
        r = self._tmux("capture-pane", "-p", "-t", session, "-S", f"-{lines}", check=False)
        return redact(r.stdout.rstrip()) if r.returncode == 0 else None

    def receiver_health(self) -> dict[str, Any]:
        try:
            caps = asyncio.run(self._receiver_caps())
            return {"ok": True, "capabilities": sorted(caps)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": redact(f"{type(exc).__name__}: {exc}")[:300]}

    async def _receiver_caps(self):
        from app.services.tmcp_dispatch_bridge import receiver_capabilities_via
        return await receiver_capabilities_via(self._turn())()

    def tmcp_status(self, tmcp_task_id: str) -> dict[str, Any] | None:
        try:
            reply = asyncio.run(self._turn()({"action": "supervise_status", "task_id": tmcp_task_id}))
        except Exception as exc:  # noqa: BLE001
            return {"error": redact(f"{type(exc).__name__}: {exc}")[:300]}
        task = reply.get("task") if isinstance(reply, dict) else None
        if not isinstance(task, dict):
            return {"error": str(reply.get("error") if isinstance(reply, dict) else "NO_TASK")}
        keep = ("task_id", "state", "target", "wait_reason", "reason", "created_at", "updated_at",
                "receipts", "running_confirmed", "agent", "agent_type", "node", "context", "usage")
        return {k: task[k] for k in keep if k in task}

    def snapshot(self, limit: int = 20) -> dict[str, Any]:
        tasks = self.db.all("SELECT * FROM tasks WHERE slug LIKE 'af-dev-%' ORDER BY id DESC LIMIT ?", (limit,))
        out = []
        for t in tasks:
            row = self.ledger_row_for(t["id"])
            events = self.db.all("SELECT action,details,created_at FROM workspace_events WHERE entity_type='task' "
                                 "AND entity_id=? ORDER BY id", (t["id"],))
            ledger_events = self.ledger.events(row["request_key"]) if row else []
            live = self.tmcp_status(row["tmcp_task_id"]) if row and row.get("tmcp_task_id") else None
            blocker = None
            if t["status"] in ("BLOCKED", "FAILED"):
                blocker = (row or {}).get("reason") or next(
                    (e["details"] for e in reversed(events) if e["action"] in ("AF_DEV_RUN_ERROR", "AF_DEV_DISPATCH",
                                                                              "AF_DEV_OBSERVE")), None)
            commits = None
            if row:
                try:
                    commits = int(self._git(self._repo(t["id"]), "rev-list", "--count",
                                            f"--grep=ProjectFlow-Dispatch: {row['request_key']}", BRANCH))
                except Exception:  # noqa: BLE001
                    commits = None
            out.append({"task": t, "ledger": row, "ledger_events": ledger_events, "events": events, "live": live,
                        "pane": self._pane_tail(self._session(t["id"])), "blocker": blocker,
                        "attributed_commits": commits, "running": t["id"] in self._running,
                        "session": self._session(t["id"]), "repo": str(self._repo(t["id"]))})
        return {"mode": EXECUTION_MODE, "node": self.node, "receiver_url": self.url, "socket": self.socket,
                "authority": AUTHORITY, "holder": self.holder, "fence": self._fence(),
                "bridge_flag_autonomous": os.environ.get("PROJECTFLOW_TMCP_BRIDGE", "") == "1",
                "items": out}
