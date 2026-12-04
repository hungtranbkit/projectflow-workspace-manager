"""ProjectFlow -> Terminal MCP dispatch ledger (slice 1, OFF by default).

ProjectFlow stays the single task owner (control plane); Terminal MCP's
supervised direct task (`terminal_turn action="supervise"`) is the execution
plane. This module only records and reconciles the mapping between the two.
It is NOT wired into AutonomousExecutionService: nothing calls it unless an
operator constructs it with ``enabled=True`` (env
``PROJECTFLOW_TMCP_BRIDGE=1``), and even then every dispatch also needs the
TMCP receiver-pinning capability (Terminal MCP PR #154) to be declared, or it
fails closed with ``FENCING_UNAVAILABLE``.

Why `supervise` and not `start`: with the queue OFF (production default),
`terminal_turn start` is translated into a guarded plain `send` -- no durable
supervised task, no task id to reconcile. `supervise` persists a `dt_*` row
BEFORE observing or sending, de-duplicates on ``idempotency_key`` (UNIQUE),
and `supervise_status` can look that row up by the same key
(`DirectTaskSupervisor.get_by_key`, present on TMCP main 5af5c0a and in the
deployed HP release 591b411).

Invariants (each is a test in tests/test_tmcp_dispatch_bridge.py):

* persist-before-call: a PREPARED ledger row exists before any TMCP call;
* one stable key per (task, workspace, attempt): ``pf:{task}:{ws}:{attempt}``;
  a retry never invents a new key, so TMCP de-duplicates every resend;
* no blind resend: a lost/uncertain response is reconciled by key lookup;
  only ``UNKNOWN_IDEMPOTENCY_KEY`` (TMCP persists first, so nothing was sent)
  permits calling `supervise` again, and only with the SAME key;
  any other lookup failure leaves the row UNCERTAIN (fail closed);
* lease fencing on the ProjectFlow side: the supervisor lease is re-checked
  immediately before every call that could send input;
* exact-commit evidence: DONE is pinned to the branch HEAD observed at
  completion; a different HEAD later makes the evidence STALE (computed live,
  never written as a flag).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ENV_FLAG = "PROJECTFLOW_TMCP_BRIDGE"

PREPARED, DISPATCHED, UNCERTAIN, DONE, BLOCKED, FAILED = (
    "PREPARED", "DISPATCHED", "UNCERTAIN", "DONE", "BLOCKED", "FAILED")
FINAL_STATES = frozenset({DONE, FAILED})

# Terminal MCP direct_task.py vocabulary.
_TMCP_ACTIVE = frozenset({"DISPATCHING", "EXECUTION_ACCEPTED", "RUNNING"})
_TMCP_NEEDS_HUMAN = frozenset({"BLOCKED", "WAITING_INPUT", "DISPATCH_UNCERTAIN"})
_TMCP_FAILED = frozenset({"FAILED", "CANCELLED"})


def bridge_enabled(environ: dict[str, str] | None = None) -> bool:
    return (environ if environ is not None else os.environ).get(ENV_FLAG, "") == "1"


def request_key(task_id: int, workspace_id: int, attempt: int) -> str:
    for value in (task_id, workspace_id, attempt):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("task_id, workspace_id and attempt must be non-negative ints")
    return f"pf:{task_id}:{workspace_id}:{attempt}"


class DispatchLedger:
    """Own SQLite file: no ProjectFlow schema migration while the flag is OFF."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        with self._tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tmcp_dispatches(
                request_key TEXT PRIMARY KEY,
                task_id INTEGER NOT NULL, workspace_id INTEGER NOT NULL, attempt INTEGER NOT NULL,
                target TEXT NOT NULL, base_commit TEXT NOT NULL,
                state TEXT NOT NULL, tmcp_task_id TEXT, tmcp_state TEXT,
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

    def prepare(self, *, key: str, task_id: int, workspace_id: int, attempt: int,
                target: str, base_commit: str) -> tuple[dict[str, Any], bool]:
        """Insert PREPARED once; return (row, created)."""
        now = time.time()
        with self._tx() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO tmcp_dispatches(request_key,task_id,workspace_id,attempt,target,"
                "base_commit,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (key, task_id, workspace_id, attempt, target, base_commit, PREPARED, now, now))
            created = cur.rowcount == 1
            if created:
                self._event(db, key, "PREPARED", {"target": target, "base_commit": base_commit})
            row = db.execute("SELECT * FROM tmcp_dispatches WHERE request_key=?", (key,)).fetchone()
        return dict(row), created

    def transition(self, key: str, state: str, *, expect: tuple[str, ...], **fields: Any) -> dict[str, Any] | None:
        """Compare-and-set on state; returns the new row, or None if `expect` no longer holds."""
        allowed = {"tmcp_task_id", "tmcp_state", "completed_commit", "reason"}
        if set(fields) - allowed:
            raise ValueError("unknown ledger field")
        with self._tx() as db:
            row = db.execute("SELECT state FROM tmcp_dispatches WHERE request_key=?", (key,)).fetchone()
            if row is None or row["state"] not in expect:
                return None
            sets = ", ".join(f"{k}=?" for k in fields)
            db.execute(f"UPDATE tmcp_dispatches SET state=?, updated_at=?{', ' + sets if sets else ''} "
                       "WHERE request_key=?", (state, time.time(), *fields.values(), key))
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


class TmcpDispatchBridge:
    """`turn(args)` performs one `terminal_turn` call and returns its dict
    (an MCP client wrapper in production, a fake in tests). It may raise on
    transport failure -- that is treated as an uncertain outcome."""

    def __init__(self, ledger: DispatchLedger, turn: Turn, *, enabled: bool = False,
                 receiver_pinning: bool = False, lease_is_current: Callable[[], bool] = lambda: False,
                 head_of: Callable[[dict[str, Any]], str | None] = lambda row: None):
        self.ledger = ledger
        self.turn = turn
        self.enabled = enabled
        self.receiver_pinning = receiver_pinning
        self.lease_is_current = lease_is_current
        self.head_of = head_of

    # -- dispatch ----------------------------------------------------------
    async def dispatch(self, *, task_id: int, workspace_id: int, attempt: int, target: str,
                       prompt: str, base_commit: str) -> dict[str, Any]:
        if not self.enabled:
            return {"outcome": "DISABLED"}
        if not self.receiver_pinning:
            # Without TMCP #154 the receiving tmux instance is not fenced: a
            # pane re-created under the same name could take the input.
            return {"outcome": "BLOCKED", "code": "FENCING_UNAVAILABLE"}
        if not (isinstance(target, str) and target.strip() and isinstance(prompt, str) and prompt.strip()):
            return {"outcome": "BLOCKED", "code": "TARGET_AND_PROMPT_REQUIRED"}
        if not (isinstance(base_commit, str) and len(base_commit) == 40):
            return {"outcome": "BLOCKED", "code": "EXACT_BASE_COMMIT_REQUIRED"}
        if not self.lease_is_current():
            return {"outcome": "BLOCKED", "code": "SUPERVISOR_LEASE_LOST"}
        key = request_key(task_id, workspace_id, attempt)
        row, created = self.ledger.prepare(key=key, task_id=task_id, workspace_id=workspace_id,
                                           attempt=attempt, target=target, base_commit=base_commit)
        if row["target"] != target or row["base_commit"] != base_commit:
            return {"outcome": "BLOCKED", "code": "KEY_REUSED_WITH_DIFFERENT_INPUT", "request_key": key}
        if not created:
            # A previous call (maybe a crashed process) owns this key: never
            # call blindly, reconcile from TMCP's durable record instead.
            return await self.reconcile(key, prompt=prompt)
        return await self._send(row, prompt)

    async def _send(self, row: dict[str, Any], prompt: str) -> dict[str, Any]:
        key = row["request_key"]
        if not self.lease_is_current():  # fence: re-check right before input can be sent
            return {"outcome": "BLOCKED", "code": "SUPERVISOR_LEASE_LOST", "request_key": key}
        try:
            response = await self.turn({"action": "supervise", "target": row["target"],
                                        "text": prompt, "idempotency_key": key})
        except Exception as exc:  # noqa: BLE001 -- lost response: the target may have the text
            self.ledger.transition(key, UNCERTAIN, expect=(PREPARED,),
                                   reason=f"TRANSPORT:{type(exc).__name__}")
            return {"outcome": UNCERTAIN, "request_key": key}
        return self._apply(key, response, expect=(PREPARED,))

    def _apply(self, key: str, response: dict[str, Any], *, expect: tuple[str, ...]) -> dict[str, Any]:
        row = self.ledger.get(key) or {}
        task = response.get("task") if isinstance(response, dict) else None
        if not isinstance(task, dict) or not task.get("task_id"):
            error = (response or {}).get("error") if isinstance(response, dict) else None
            if error == "TARGET_HAS_ACTIVE_SUPERVISED_TASK":
                self.ledger.transition(key, BLOCKED, expect=expect, reason=error)
                return {"outcome": BLOCKED, "code": error, "request_key": key}
            self.ledger.transition(key, UNCERTAIN, expect=expect, reason=f"NO_TASK:{error or 'UNKNOWN'}")
            return {"outcome": UNCERTAIN, "request_key": key}
        if task.get("target") not in (None, row.get("target")):
            self.ledger.transition(key, BLOCKED, expect=expect, tmcp_task_id=str(task["task_id"]),
                                   reason="TARGET_MISMATCH")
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
                               tmcp_state=state, reason=code)
        return {"outcome": new, "code": code, "request_key": key, "tmcp_task_id": str(task["task_id"])}

    # -- reconcile (restart / lost response) ---------------------------------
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
            return {"outcome": row["state"], "code": f"LOOKUP_FAILED:{type(exc).__name__}",
                    "request_key": key}
        if isinstance(found, dict) and found.get("error") == "UNKNOWN_IDEMPOTENCY_KEY":
            # TMCP persists the dt_ row before it observes or sends, so an
            # unknown key means nothing reached the pane. The SAME key is
            # re-used, so a still-in-flight first call is de-duplicated by
            # TMCP's UNIQUE idempotency_key -- this is not a blind resend.
            if prompt is None or not self.receiver_pinning:
                return {"outcome": row["state"], "code": "RESEND_NEEDS_PROMPT_AND_FENCING",
                        "request_key": key}
            if row["state"] == UNCERTAIN:
                self.ledger.transition(key, PREPARED, expect=(UNCERTAIN,), reason="TMCP_KEY_UNKNOWN")
            return await self._send(self.ledger.get(key), prompt)
        if isinstance(found, dict) and isinstance(found.get("task"), dict):
            return self._apply(key, found, expect=(PREPARED, UNCERTAIN))
        return {"outcome": row["state"], "code": "LOOKUP_INCONCLUSIVE", "request_key": key}

    # -- completion with exact-commit evidence --------------------------------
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
            head = self.head_of(row)
            if not (isinstance(head, str) and len(head) == 40):
                return {"outcome": row["state"], "code": "HEAD_UNREADABLE"}
            self.ledger.transition(key, DONE, expect=(DISPATCHED, BLOCKED), tmcp_state=state,
                                   completed_commit=head, reason="TMCP_DONE")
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
        """Live, never stored: DONE evidence is CURRENT only while HEAD still
        equals the commit observed at completion."""
        row = self.ledger.get(key)
        if row is None or row["state"] != DONE:
            return {"outcome": (row or {}).get("state", "UNKNOWN_KEY"), "evidence": None}
        head = self.head_of(row)
        status = "CURRENT" if head == row["completed_commit"] else "STALE"
        return {"outcome": DONE, "evidence": status, "completed_commit": row["completed_commit"],
                "current_head": head, "base_commit": row["base_commit"], "tmcp_task_id": row["tmcp_task_id"]}
