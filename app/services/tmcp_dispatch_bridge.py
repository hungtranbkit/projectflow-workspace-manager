"""ProjectFlow -> Terminal MCP dispatch ledger (slice 1, OFF by default, fail closed).

ProjectFlow stays the single task owner (control plane); Terminal MCP's
supervised direct task (`terminal_turn action="supervise"`) is the execution
plane. This module records and reconciles the mapping between the two. It is
NOT wired into AutonomousExecutionService: nothing calls it unless an operator
constructs it with ``enabled=True`` (env ``PROJECTFLOW_TMCP_BRIDGE=1``).

FENCING (Codex review dt_050f969d0b064717). A local "is my lease still
current?" check cannot fence a distributed send: the lease can be lost after
the last check and before the receiver acts on the input (TOCTOU). Only the
RECEIVER can enforce it. This module therefore sends input only when:

1. a fence authority returns ``{"authority", "generation", "holder"}`` -- the
   ProjectFlow supervisor lease with a monotonic generation bumped on every
   acquisition (dependency D1, not implemented: ``orchestration_leases`` has
   no generation today, so the production default returns None), AND
2. the receiver itself advertises BOTH ``pf-fence-v1`` and ``session-pin-v1``
   (dependency D2 receiver work; ``session-pin-v1`` is TMCP #154, while
   ``pf-fence-v1`` exists in no PR yet). The production default advertises
   nothing, AND
3. the receiver's answer acknowledges that exact generation
   (``fence.accepted``). A missing acknowledgement means the receiver
   ignored the fence and may have taken the input: the row becomes UNCERTAIN
   ``FENCE_NOT_ACKNOWLEDGED`` and is never resent automatically.

Contract ``pf-fence-v1`` (receiver side; see docs in PR #137 §5):
every input-bearing call carries ``args.fence``. Before persisting or sending,
inside the same transaction that would create the task, the receiver compares
``generation`` with the highest generation it has durably seen for
``authority``. If it is lower, it answers ``{"status":"FAILED","error":"FENCE_STALE"}``
and persists nothing. Otherwise it stores the maximum, proceeds, and echoes
``fence: {"authority", "accepted": generation}``. The same rule applies to the
receiver's own continuation sends for that task.

The local lease re-check stays only as a cheap early exit. It is NOT relied on
for safety.

COMPLETION is never inferred from HEAD. DONE requires all of the following:
- TMCP DONE;
- a completion report whose identity (pf task, attempt, request key, tmcp
  task, branch, worktree) matches this row;
- a reported commit that exists, descends from the base, differs from the
  base and is on the task branch;
- a commit attributed by the trailer ``ProjectFlow-Dispatch: <request_key>``;
- independent TMCP execution evidence (``input_sent_at`` plus an execution
  acceptance or running signal).

A missing, mismatched or stale report is not DONE.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

ENV_FLAG = "PROJECTFLOW_TMCP_BRIDGE"
FENCE_CAPABILITY = "pf-fence-v1"
PIN_CAPABILITY = "session-pin-v1"
REQUIRED_RECEIVER_CAPABILITIES = frozenset({FENCE_CAPABILITY, PIN_CAPABILITY})
ATTRIBUTION_TRAILER = "ProjectFlow-Dispatch"
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")

PREPARED, DISPATCHED, UNCERTAIN, DONE, BLOCKED, FAILED = (
    "PREPARED", "DISPATCHED", "UNCERTAIN", "DONE", "BLOCKED", "FAILED")
FINAL_STATES = frozenset({DONE, FAILED})

# Terminal MCP direct_task.py vocabulary.
_TMCP_NEEDS_HUMAN = frozenset({"BLOCKED", "WAITING_INPUT", "DISPATCH_UNCERTAIN"})
_TMCP_FAILED = frozenset({"FAILED", "CANCELLED"})
# Top-level supervise errors that TMCP #172 returns before persisting or sending.
_PRE_PERSIST_FENCE_REJECTIONS = frozenset({"FENCE_UNSUPPORTED", "INVALID_FENCE"})


def bridge_enabled(environ: dict[str, str] | None = None) -> bool:
    return (environ if environ is not None else os.environ).get(ENV_FLAG, "") == "1"


def request_key(task_id: int, workspace_id: int, attempt: int) -> str:
    for value in (task_id, workspace_id, attempt):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("task_id, workspace_id and attempt must be non-negative ints")
    return f"pf:{task_id}:{workspace_id}:{attempt}"


class GitEvidence(Protocol):
    def commit_exists(self, sha: str) -> bool: ...
    def is_ancestor(self, ancestor: str, descendant: str) -> bool: ...
    def branch_head(self, branch: str) -> str | None: ...
    def trailer_values(self, sha: str, key: str) -> list[str]: ...


class RepoGitEvidence:
    """GitEvidence over GitWorkspaceService (the only place git runs)."""

    def __init__(self, git: Any, repo: str | Path):
        self.git, self.repo = git, repo

    def commit_exists(self, sha: str) -> bool:
        return self.git.commit_exists(self.repo, sha)

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        return self.git.commit_is_ancestor(self.repo, ancestor, descendant)

    def branch_head(self, branch: str) -> str | None:
        return self.git.branch_head(self.repo, branch)

    def trailer_values(self, sha: str, key: str) -> list[str]:
        return self.git.commit_trailer_values(self.repo, sha, key)


class DispatchLedger:
    """Own SQLite file: no ProjectFlow schema migration while the flag is OFF."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        with self._tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tmcp_dispatches(
                request_key TEXT PRIMARY KEY,
                task_id INTEGER NOT NULL, workspace_id INTEGER NOT NULL, attempt INTEGER NOT NULL,
                target TEXT NOT NULL, base_commit TEXT NOT NULL, branch TEXT NOT NULL, worktree TEXT NOT NULL,
                state TEXT NOT NULL, tmcp_task_id TEXT, tmcp_state TEXT, fence_generation INTEGER,
                completed_commit TEXT, reason TEXT,
                created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS tmcp_dispatch_events(
                id INTEGER PRIMARY KEY, request_key TEXT NOT NULL, at REAL NOT NULL,
                event TEXT NOT NULL, detail TEXT NOT NULL)""")

    @contextmanager
    def _tx(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._tx() as db:
            row = db.execute("SELECT * FROM tmcp_dispatches WHERE request_key=?", (key,)).fetchone()
        return dict(row) if row else None

    def prepare(self, *, key: str, task_id: int, workspace_id: int, attempt: int, target: str,
                base_commit: str, branch: str, worktree: str) -> tuple[dict[str, Any], bool]:
        now = time.time()
        with self._tx() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO tmcp_dispatches(request_key,task_id,workspace_id,attempt,target,"
                "base_commit,branch,worktree,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (key, task_id, workspace_id, attempt, target, base_commit, branch, worktree, PREPARED, now, now))
            created = cur.rowcount == 1
            if created:
                self._event(db, key, "PREPARED", {"target": target, "base_commit": base_commit,
                                                  "branch": branch, "worktree": worktree})
            row = db.execute("SELECT * FROM tmcp_dispatches WHERE request_key=?", (key,)).fetchone()
        return dict(row), created

    def transition(self, key: str, state: str, *, expect: tuple[str, ...], **fields: Any) -> dict[str, Any] | None:
        """Compare-and-set on state; returns the new row, or None if `expect` no longer holds."""
        allowed = {"tmcp_task_id", "tmcp_state", "completed_commit", "reason", "fence_generation"}
        if set(fields) - allowed:
            raise ValueError("unknown ledger field")
        with self._tx() as db:
            row = db.execute("SELECT state FROM tmcp_dispatches WHERE request_key=?", (key,)).fetchone()
            if row is None or row["state"] not in expect:
                return None
            sets = "".join(f", {k}=?" for k in fields)
            db.execute(f"UPDATE tmcp_dispatches SET state=?, updated_at=?{sets} WHERE request_key=?",
                       (state, time.time(), *fields.values(), key))
            self._event(db, key, state, fields)
            row = db.execute("SELECT * FROM tmcp_dispatches WHERE request_key=?", (key,)).fetchone()
        return dict(row)

    def events(self, key: str) -> list[dict[str, Any]]:
        with self._tx() as db:
            return [dict(r) for r in db.execute(
                "SELECT event, detail FROM tmcp_dispatch_events WHERE request_key=? ORDER BY id", (key,))]

    @staticmethod
    def _event(db, key: str, event: str, detail: dict[str, Any]) -> None:
        db.execute("INSERT INTO tmcp_dispatch_events(request_key,at,event,detail) VALUES(?,?,?,?)",
                   (key, time.time(), event, json.dumps(detail, sort_keys=True, default=str)))


Turn = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


async def _no_capabilities() -> frozenset[str]:
    """Production default: no TMCP release advertises pf-fence-v1 today."""
    return frozenset()


class TmcpDispatchBridge:
    """`turn(args)` performs one `terminal_turn` call and returns its dict.
    It may raise on transport failure, which is treated as an uncertain outcome.

    `fence_authority()` returns the current fence or None (the production
    default is None: dependency D1). `receiver_capabilities()` must come from
    the receiver (the production default is an empty set: dependency D2).
    `report_of(row)` returns the structured completion report or None.
    """

    def __init__(self, ledger: DispatchLedger, turn: Turn, *, enabled: bool = False,
                 git: GitEvidence | None = None,
                 fence_authority: Callable[[], dict[str, Any] | None] = lambda: None,
                 receiver_capabilities: Callable[[], Awaitable[frozenset[str]]] = _no_capabilities,
                 report_of: Callable[[dict[str, Any]], dict[str, Any] | None] = lambda row: None,
                 lease_is_current: Callable[[], bool] = lambda: False):
        self.ledger = ledger
        self.turn = turn
        self.enabled = enabled
        self.git = git
        self.fence_authority = fence_authority
        self.receiver_capabilities = receiver_capabilities
        self.report_of = report_of
        self.lease_is_current = lease_is_current

    # -- gates -------------------------------------------------------------
    async def _fence(self) -> tuple[dict[str, Any] | None, str | None]:
        fence = self.fence_authority()
        if not (isinstance(fence, dict) and isinstance(fence.get("authority"), str) and fence["authority"]
                and isinstance(fence.get("generation"), int) and not isinstance(fence["generation"], bool)
                and fence["generation"] > 0 and isinstance(fence.get("holder"), str) and fence["holder"]):
            return None, "FENCE_AUTHORITY_UNAVAILABLE"
        try:
            caps = await self.receiver_capabilities()
        except Exception:  # noqa: BLE001 -- unknown receiver = unsupported
            caps = frozenset()
        if not REQUIRED_RECEIVER_CAPABILITIES <= frozenset(caps or ()):
            return None, "RECEIVER_FENCING_UNSUPPORTED"
        return {"authority": fence["authority"], "generation": fence["generation"],
                "holder": fence["holder"]}, None

    def _verify_base(self, base_commit: str, branch: str) -> str | None:
        if not FULL_SHA.fullmatch(base_commit or ""):
            return "EXACT_BASE_COMMIT_REQUIRED"
        if self.git is None:
            return "GIT_EVIDENCE_REQUIRED"
        if not self.git.commit_exists(base_commit):
            return "BASE_COMMIT_NOT_FOUND"
        head = self.git.branch_head(branch)
        if head is None:
            return "TASK_BRANCH_NOT_FOUND"
        if not self.git.is_ancestor(base_commit, head):
            return "BASE_NOT_ANCESTOR_OF_BRANCH"
        return None

    # -- dispatch ----------------------------------------------------------
    async def dispatch(self, *, task_id: int, workspace_id: int, attempt: int, target: str,
                       prompt: str, base_commit: str, branch: str, worktree: str) -> dict[str, Any]:
        if not self.enabled:
            return {"outcome": "DISABLED"}
        if not (isinstance(target, str) and target.strip() and isinstance(prompt, str) and prompt.strip()
                and isinstance(branch, str) and branch and isinstance(worktree, str) and worktree.startswith("/")):
            return {"outcome": BLOCKED, "code": "TARGET_PROMPT_BRANCH_WORKTREE_REQUIRED"}
        fence, code = await self._fence()
        if code:
            return {"outcome": BLOCKED, "code": code}
        code = self._verify_base(base_commit, branch)
        if code:
            return {"outcome": BLOCKED, "code": code}
        key = request_key(task_id, workspace_id, attempt)
        row, created = self.ledger.prepare(key=key, task_id=task_id, workspace_id=workspace_id, attempt=attempt,
                                           target=target, base_commit=base_commit, branch=branch,
                                           worktree=worktree)
        if (row["target"], row["base_commit"], row["branch"], row["worktree"]) != (
                target, base_commit, branch, worktree):
            return {"outcome": BLOCKED, "code": "KEY_REUSED_WITH_DIFFERENT_INPUT", "request_key": key}
        if not created:
            # A previous call (maybe a crashed process or a deposed owner) owns
            # this key: never call blindly, reconcile from TMCP's durable record.
            return await self.reconcile(key, prompt=prompt)
        return await self._send(row, prompt, fence)

    async def _send(self, row: dict[str, Any], prompt: str, fence: dict[str, Any]) -> dict[str, Any]:
        key = row["request_key"]
        if not self.lease_is_current():  # early exit only; the receiver fence is the guarantee
            return {"outcome": BLOCKED, "code": "SUPERVISOR_LEASE_LOST", "request_key": key}
        try:
            response = await self.turn({"action": "supervise", "target": row["target"], "text": prompt,
                                        "idempotency_key": key, "args": {"fence": dict(fence)}})
        except Exception as exc:  # noqa: BLE001 -- lost response: the target may have the text
            self.ledger.transition(key, UNCERTAIN, expect=(PREPARED,),
                                   reason=f"TRANSPORT:{type(exc).__name__}",
                                   fence_generation=fence["generation"])
            return {"outcome": UNCERTAIN, "request_key": key}
        if isinstance(response, dict) and response.get("error") == "FENCE_STALE":
            # Contract: rejected before persist/send. The row stays PREPARED so
            # the current owner can reconcile it (UNKNOWN key -> same-key send).
            self.ledger.transition(key, PREPARED, expect=(PREPARED,), reason="FENCE_STALE",
                                   fence_generation=fence["generation"])
            return {"outcome": BLOCKED, "code": "FENCE_STALE", "request_key": key}
        if isinstance(response, dict) and response.get("error") in _PRE_PERSIST_FENCE_REJECTIONS:
            # TMCP #172: the fence was refused before anything was persisted or
            # sent (flag OFF / malformed). Definitive, so BLOCKED rather than
            # UNCERTAIN; the row stays PREPARED for reconcile.
            self.ledger.transition(key, PREPARED, expect=(PREPARED,), reason=response["error"],
                                   fence_generation=fence["generation"])
            return {"outcome": BLOCKED, "code": response["error"], "request_key": key}
        ack = (response.get("fence") or {}) if isinstance(response, dict) else {}
        if not (ack.get("accepted") == fence["generation"] and ack.get("authority") == fence["authority"]):
            self.ledger.transition(key, UNCERTAIN, expect=(PREPARED,), reason="FENCE_NOT_ACKNOWLEDGED",
                                   fence_generation=fence["generation"])
            return {"outcome": UNCERTAIN, "code": "FENCE_NOT_ACKNOWLEDGED", "request_key": key}
        return self._apply(key, response, expect=(PREPARED,), fence_generation=fence["generation"])

    def _apply(self, key: str, response: dict[str, Any], *, expect: tuple[str, ...],
               **extra: Any) -> dict[str, Any]:
        row = self.ledger.get(key) or {}
        task = response.get("task") if isinstance(response, dict) else None
        error = response.get("error") if isinstance(response, dict) else None
        if error == "TARGET_HAS_ACTIVE_SUPERVISED_TASK":
            # TMCP attaches the OTHER active task's view here. Never adopt its
            # task_id as ours: nothing was persisted for this key.
            self.ledger.transition(key, BLOCKED, expect=expect, reason=error, **extra)
            return {"outcome": BLOCKED, "code": error, "request_key": key}
        if error == "IDEMPOTENCY_CONFLICT":
            self.ledger.transition(key, BLOCKED, expect=expect, reason=error, **extra)
            return {"outcome": BLOCKED, "code": error, "request_key": key}
        if error or not isinstance(task, dict) or not task.get("task_id"):
            self.ledger.transition(key, UNCERTAIN, expect=expect, reason=f"NO_TASK:{error or 'UNKNOWN'}", **extra)
            return {"outcome": UNCERTAIN, "request_key": key}
        if task.get("target") not in (None, row.get("target")):
            self.ledger.transition(key, BLOCKED, expect=expect, tmcp_task_id=str(task["task_id"]),
                                   reason="TARGET_MISMATCH", **extra)
            return {"outcome": BLOCKED, "code": "TARGET_MISMATCH", "request_key": key}
        state = str(task.get("state") or "")
        if state == "DISPATCH_UNCERTAIN" or response.get("status") == "BLOCKED":
            new, code = UNCERTAIN, "DISPATCH_UNCERTAIN"
        elif state in _TMCP_NEEDS_HUMAN:
            new, code = BLOCKED, state
        elif state in _TMCP_FAILED:
            new, code = FAILED, state
        else:
            new, code = DISPATCHED, state or "ACCEPTED"
        self.ledger.transition(key, new, expect=expect, tmcp_task_id=str(task["task_id"]),
                               tmcp_state=state, reason=code, **extra)
        return {"outcome": new, "code": code, "request_key": key, "tmcp_task_id": str(task["task_id"])}

    # -- reconcile (restart, lost response, deposed owner) -------------------
    async def reconcile(self, key: str, *, prompt: str | None = None) -> dict[str, Any]:
        if not self.enabled:
            return {"outcome": "DISABLED"}
        row = self.ledger.get(key)
        if row is None:
            return {"outcome": "UNKNOWN_KEY"}
        if row["state"] not in (PREPARED, UNCERTAIN):
            return {"outcome": row["state"], "request_key": key, "tmcp_task_id": row["tmcp_task_id"],
                    "reconciled": False}
        try:
            found = await self.turn({"action": "supervise_status", "idempotency_key": key})
        except Exception as exc:  # noqa: BLE001
            return {"outcome": row["state"], "code": f"LOOKUP_FAILED:{type(exc).__name__}", "request_key": key}
        if isinstance(found, dict) and isinstance(found.get("task"), dict):
            return self._apply(key, found, expect=(PREPARED, UNCERTAIN))
        if not (isinstance(found, dict) and found.get("error") == "UNKNOWN_IDEMPOTENCY_KEY"):
            return {"outcome": row["state"], "code": "LOOKUP_INCONCLUSIVE", "request_key": key}
        if row["reason"] == "FENCE_NOT_ACKNOWLEDGED":
            # The receiver ignored the fence once; it is not trusted to have
            # honoured persist-first either. Human decision only.
            return {"outcome": row["state"], "code": "FENCE_NOT_ACKNOWLEDGED", "request_key": key}
        if row["reason"] == "DISPATCH_UNCERTAIN" or row.get("tmcp_task_id"):
            # The receiver once held a durable task for this key, and the input
            # may have reached the pane: an unknown key now means its record
            # was lost, not that nothing was sent. Human decision only.
            return {"outcome": row["state"], "code": "RESEND_REFUSED_POSSIBLY_DISPATCHED", "request_key": key}
        # TMCP persists the dt_ row before it observes or sends, and a stale
        # fence is rejected before persist, so an unknown key means nothing
        # reached the pane. Same key, current fence: not a blind resend.
        if prompt is None:
            return {"outcome": row["state"], "code": "RESEND_NEEDS_PROMPT", "request_key": key}
        fence, code = await self._fence()
        if code:
            return {"outcome": row["state"], "code": code, "request_key": key}
        if row["state"] == UNCERTAIN:
            self.ledger.transition(key, PREPARED, expect=(UNCERTAIN,), reason="TMCP_KEY_UNKNOWN")
        return await self._send(self.ledger.get(key), prompt, fence)

    # -- completion: independent evidence, never HEAD inference ---------------
    def _verify_completion(self, row: dict[str, Any], task: dict[str, Any]) -> tuple[str | None, str | None]:
        """Return (commit, None) when the completion is proven, else (None, code)."""
        if not task.get("input_sent_at") or not (task.get("execution_accepted_at") or task.get("running_confirmed")):
            return None, "EXECUTION_EVIDENCE_MISSING"
        report = self.report_of(row)
        if not isinstance(report, dict):
            return None, "COMPLETION_REPORT_MISSING"
        expected = {"request_key": row["request_key"], "pf_task_id": row["task_id"], "attempt": row["attempt"],
                    "tmcp_task_id": row["tmcp_task_id"], "branch": row["branch"], "worktree": row["worktree"]}
        for field, value in expected.items():
            if report.get(field) != value:
                return None, f"REPORT_MISMATCH:{field}"
        commit = report.get("commit")
        if not FULL_SHA.fullmatch(commit or ""):
            return None, "REPORT_COMMIT_INVALID"
        if self.git is None:
            return None, "GIT_EVIDENCE_REQUIRED"
        if not self.git.commit_exists(commit):
            return None, "REPORT_COMMIT_NOT_FOUND"
        if commit == row["base_commit"] or not self.git.is_ancestor(row["base_commit"], commit):
            return None, "REPORT_COMMIT_NOT_AFTER_BASE"
        head = self.git.branch_head(row["branch"])
        if head is None or not self.git.is_ancestor(commit, head):
            return None, "REPORT_COMMIT_NOT_ON_BRANCH"
        if row["request_key"] not in self.git.trailer_values(commit, ATTRIBUTION_TRAILER):
            return None, "COMMIT_NOT_ATTRIBUTED"
        return commit, None

    async def observe(self, key: str) -> dict[str, Any]:
        if not self.enabled:
            return {"outcome": "DISABLED"}
        row = self.ledger.get(key)
        if row is None or not row["tmcp_task_id"]:
            return {"outcome": "NO_RECEIPT"}
        if row["state"] in FINAL_STATES:
            return self.evidence(key)
        found = await self.turn({"action": "supervise_status", "task_id": row["tmcp_task_id"]})
        task = found.get("task") if isinstance(found, dict) else None
        if not isinstance(task, dict) or task.get("task_id") != row["tmcp_task_id"]:
            return {"outcome": row["state"], "code": "READBACK_MISMATCH"}
        state = str(task.get("state") or "")
        if state == "DONE":
            commit, code = self._verify_completion(row, task)
            if code:
                self.ledger.transition(key, row["state"], expect=(DISPATCHED, BLOCKED), tmcp_state=state,
                                       reason=code)
                return {"outcome": row["state"], "code": code, "request_key": key}
            self.ledger.transition(key, DONE, expect=(DISPATCHED, BLOCKED), tmcp_state=state,
                                   completed_commit=commit, reason="VERIFIED_COMPLETION")
            return self.evidence(key)
        if state in _TMCP_NEEDS_HUMAN:
            self.ledger.transition(key, BLOCKED, expect=(DISPATCHED, BLOCKED), tmcp_state=state,
                                   reason=str(task.get("wait_reason") or task.get("reason") or state)[:300])
            return {"outcome": BLOCKED, "code": state, "request_key": key}
        if state in _TMCP_FAILED:
            self.ledger.transition(key, FAILED, expect=(DISPATCHED, BLOCKED), tmcp_state=state, reason=state)
            return {"outcome": FAILED, "code": state, "request_key": key}
        return {"outcome": row["state"], "code": state, "request_key": key}

    def evidence(self, key: str) -> dict[str, Any]:
        """Live, never stored: CURRENT only while the task branch HEAD still
        equals the verified completed commit."""
        row = self.ledger.get(key)
        if row is None or row["state"] != DONE:
            return {"outcome": (row or {}).get("state", "UNKNOWN_KEY"), "evidence": None}
        head = self.git.branch_head(row["branch"]) if self.git is not None else None
        status = "CURRENT" if head == row["completed_commit"] else "STALE"
        return {"outcome": DONE, "evidence": status, "completed_commit": row["completed_commit"],
                "current_head": head, "base_commit": row["base_commit"], "tmcp_task_id": row["tmcp_task_id"]}
