"""Supervisor-lease takeover: same-key, same-request adoption with the current fence.

`Tmcp172` mirrors the Terminal MCP #172 receiver (pf-fence-v1):
- stale check first, in the insert transaction;
- dedup by key;
- adoption only for the same target and request digest (otherwise IDEMPOTENCY_CONFLICT);
- per-task fence with a live `superseded` view;
- an admitted fence is echoed.

The real receiver is exercised separately by the combined-tree E2E.
"""
from __future__ import annotations

import asyncio
import hashlib
import sqlite3
import subprocess

import pytest

from app.services.git_workspace import GitWorkspaceService
from app.services.tmcp_dispatch_bridge import (BLOCKED, DISPATCHED, FENCE_CAPABILITY, PIN_CAPABILITY, UNCERTAIN,
                                               DispatchLedger, RepoGitEvidence, TmcpDispatchBridge)

AUTH = "projectflow-supervisor"
BRANCH = "agent/claude/task-7"
KEY = "pf:7:3:0"
TARGET = "dell-linux/harness-pf-7"
PROMPT = "implement 7"


def run(coro):
    return asyncio.run(coro)


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


class Tmcp172:
    def __init__(self):
        self.watermark: dict[str, int] = {}
        self.tasks: dict[str, dict] = {}
        self.by_key: dict[str, str] = {}
        self.sends: list[str] = []
        self.calls: list[tuple[str, int | None]] = []
        self.state_after_create = "RUNNING"
        self.ack = True
        self.force_new_task = False

    async def caps(self):
        return frozenset({FENCE_CAPABILITY, PIN_CAPABILITY})

    def view(self, tid):
        task = dict(self.tasks[tid])
        gen = task.pop("_gen")
        task.pop("_digest")
        task["fence"] = {"authority": AUTH, "generation": gen,
                         "superseded": gen < self.watermark.get(AUTH, 0)}
        return task

    def depose(self, generation):
        """Another holder's fenced call raised the receiver's high-water mark."""
        self.watermark[AUTH] = max(self.watermark.get(AUTH, 0), generation)

    async def __call__(self, args):
        fence = (args.get("args") or {}).get("fence")
        self.calls.append((args["action"], fence["generation"] if fence else None))
        if args["action"] == "supervise_status":
            tid = self.by_key.get(args.get("idempotency_key")) or args.get("task_id")
            if tid is None:
                return {"status": "FAILED", "error": "UNKNOWN_IDEMPOTENCY_KEY"}
            return {"status": "OK", "task": self.view(tid)}
        assert args["action"] == "supervise"
        if fence["generation"] < self.watermark.get(AUTH, 0):
            return {"status": "FAILED", "error": "FENCE_STALE", "fence": {"authority": AUTH,
                                                                         "current": self.watermark[AUTH]}}
        self.watermark[AUTH] = fence["generation"]
        digest = hashlib.sha256(f'{args["target"]}|{args["text"]}'.encode()).hexdigest()
        echo = {"fence": {"authority": AUTH, "accepted": fence["generation"]}} if self.ack else {}
        key = args["idempotency_key"]
        if key in self.by_key and not self.force_new_task:
            tid = self.by_key[key]
            task = self.tasks[tid]
            if task["_digest"] != digest:
                return {"status": "FAILED", "error": "IDEMPOTENCY_CONFLICT"}
            if task["state"] != "DONE":  # like #172: a settled task is never re-fenced
                task["_gen"] = fence["generation"]  # adopt
            return {"status": "OK", "deduplicated": True, "task": self.view(tid), **echo}
        tid = f"dt_{len(self.tasks):016x}"
        self.tasks[tid] = {"task_id": tid, "target": args["target"], "state": self.state_after_create,
                           "receipt": "EXECUTION_ACCEPTED",
                           "receipts": {"input_sent_at": 1.0, "execution_accepted_at": 2.0},
                           "_gen": fence["generation"], "_digest": digest}
        self.by_key[key] = tid
        self.sends.append(args["text"])
        return {"status": "OK", "task": self.view(tid), **echo}

    def supervise_calls(self):
        return [g for action, g in self.calls if action == "supervise"]


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "t")
    (repo / "f").write_text("x")
    git(repo, "add", "f")
    git(repo, "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", BRANCH)
    return {"tmp": tmp_path, "repo": repo, "base": base, "rx": Tmcp172(),
            "evidence": RepoGitEvidence(GitWorkspaceService(tmp_path), repo)}


def bridge(env, generation, holder, *, lease=True, ledger=None):
    return TmcpDispatchBridge(
        ledger or DispatchLedger(env["tmp"] / "bridge.db"), env["rx"], enabled=True, git=env["evidence"],
        fence_authority=lambda: {"authority": AUTH, "generation": generation, "holder": holder},
        receiver_capabilities=env["rx"].caps, lease_is_current=lambda: lease)


def dispatch(b, env, prompt=PROMPT):
    return run(b.dispatch(task_id=7, workspace_id=3, attempt=0, target=TARGET, prompt=prompt,
                          base_commit=env["base"], branch=BRANCH, worktree=str(env["repo"])))


def test_takeover_is_typed_blocked_then_adopted_without_resend(env):
    old = bridge(env, 1, "owner-1")
    assert dispatch(old, env)["outcome"] == DISPATCHED
    env["rx"].depose(2)  # the lease moved to generation 2 elsewhere
    seen = run(old.observe(KEY))
    assert (seen["outcome"], seen["code"]) == (BLOCKED, "FENCE_SUPERSEDED")
    new = bridge(env, 2, "owner-2")
    adopted = dispatch(new, env)  # same key + same request -> reconcile -> adopt
    assert adopted["outcome"] == DISPATCHED and adopted["adopted"] is True and adopted["code"] == "RUNNING"
    assert env["rx"].sends == [PROMPT], "adoption resent the prompt"
    row = new.ledger.get(KEY)
    assert row["fence_generation"] == 2 and row["state"] == DISPATCHED
    assert [e["event"] for e in new.ledger.events(KEY)][-2:] == ["ADOPTED", DISPATCHED] or \
        "ADOPTED" in [e["event"] for e in new.ledger.events(KEY)]
    assert run(new.observe(KEY))["outcome"] == DISPATCHED  # no longer superseded


def test_explicit_adopt_is_idempotent(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(2)
    new = bridge(env, 2, "owner-2")
    assert run(new.adopt(KEY, prompt=PROMPT))["adopted"] is True
    calls = len(env["rx"].supervise_calls())
    again = run(new.adopt(KEY, prompt=PROMPT))
    assert again.get("adopted") is not True and len(env["rx"].supervise_calls()) == calls
    assert env["rx"].sends == [PROMPT]


def test_different_request_is_never_adopted(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(2)
    new = bridge(env, 2, "owner-2")
    reply = run(new.adopt(KEY, prompt="implement 7 differently"))
    assert reply["code"] == "ADOPT_REQUEST_MISMATCH"
    assert env["rx"].supervise_calls() == [1]


def test_uncertain_dispatch_without_durable_receipt_is_not_adopted(env):
    env["rx"].state_after_create = "DISPATCH_UNCERTAIN"
    old = bridge(env, 1, "owner-1")
    assert dispatch(old, env)["outcome"] == UNCERTAIN
    env["rx"].depose(2)
    new = bridge(env, 2, "owner-2")
    for reply in (run(new.adopt(KEY, prompt=PROMPT)), dispatch(new, env)):
        assert reply["code"] == "ADOPT_REFUSED_DISPATCH_UNCERTAIN" and reply["outcome"] == UNCERTAIN
    assert env["rx"].supervise_calls() == [1], "an uncertain dispatch was re-presented"
    assert new.ledger.get(KEY)["reason"] == "ADOPT_REFUSED_DISPATCH_UNCERTAIN"


def test_no_durable_task_is_not_adopted(env):
    b = bridge(env, 2, "owner-2")
    b.ledger.prepare(key=KEY, task_id=7, workspace_id=3, attempt=0, target=TARGET, base_commit=env["base"],
                     branch=BRANCH, worktree=str(env["repo"]))
    assert run(b.adopt(KEY, prompt=PROMPT))["code"] == "ADOPT_NO_DURABLE_TASK"
    assert env["rx"].supervise_calls() == []


def test_concurrent_takeover_race_stale_adopter_is_fenced(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    b2, b3 = bridge(env, 2, "owner-2"), bridge(env, 3, "owner-3")
    env["rx"].depose(3)
    assert run(b3.adopt(KEY, prompt=PROMPT))["adopted"] is True
    late = run(b2.adopt(KEY, prompt=PROMPT))  # deposed before it could adopt
    assert (late["outcome"], late["code"]) == (BLOCKED, "FENCE_STALE")
    task = env["rx"].view(env["rx"].by_key[KEY])
    assert task["fence"]["generation"] == 3 and task["fence"]["superseded"] is False
    assert env["rx"].sends == [PROMPT]
    # The current holder re-adopts its own row back from the stale holder's BLOCKED mark.
    assert run(b3.reconcile(KEY, prompt=PROMPT))["outcome"] in (BLOCKED, DISPATCHED)


async def _gather_adopts(bridges):
    return await asyncio.gather(*(b.adopt(KEY, prompt=PROMPT) for b in bridges))


def test_interleaved_adopters_one_wins(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(3)
    replies = run(_gather_adopts([bridge(env, 3, "owner-3"), bridge(env, 2, "owner-2")]))
    codes = sorted(r.get("code") or "" for r in replies)
    assert "FENCE_STALE" in codes
    assert env["rx"].view(env["rx"].by_key[KEY])["fence"]["generation"] == 3
    assert env["rx"].sends == [PROMPT]


def test_adoption_survives_restart(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(2)
    reopened = DispatchLedger(env["tmp"] / "bridge.db")
    new = bridge(env, 2, "owner-2", ledger=reopened)
    assert run(new.adopt(KEY, prompt=PROMPT))["adopted"] is True
    assert env["rx"].sends == [PROMPT]


def test_receiver_creating_a_new_task_on_adopt_is_uncertain(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(2)
    env["rx"].force_new_task = True
    reply = run(bridge(env, 2, "owner-2").adopt(KEY, prompt=PROMPT))
    assert (reply["outcome"], reply["code"]) == (UNCERTAIN, "ADOPT_NOT_DEDUPLICATED")


def test_unacknowledged_adoption_is_uncertain_and_not_repeated(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(2)
    env["rx"].ack = False
    new = bridge(env, 2, "owner-2")
    assert run(new.adopt(KEY, prompt=PROMPT))["code"] == "FENCE_NOT_ACKNOWLEDGED"
    calls = len(env["rx"].supervise_calls())
    assert run(new.adopt(KEY, prompt=PROMPT))["code"] == "FENCE_NOT_ACKNOWLEDGED"
    assert len(env["rx"].supervise_calls()) == calls


def test_lease_lost_before_adopt_makes_no_call(env):
    dispatch(bridge(env, 1, "owner-1"), env)
    env["rx"].depose(2)
    reply = run(bridge(env, 2, "owner-2", lease=False).adopt(KEY, prompt=PROMPT))
    assert reply["code"] == "SUPERVISOR_LEASE_LOST" and env["rx"].supervise_calls() == [1]


def test_legacy_row_without_prompt_digest_fails_closed(env):
    db = env["tmp"] / "bridge.db"
    with sqlite3.connect(db) as raw:  # a slice-1 ledger, before prompt_sha256 existed
        raw.execute("""CREATE TABLE tmcp_dispatches(request_key TEXT PRIMARY KEY, task_id INTEGER NOT NULL,
            workspace_id INTEGER NOT NULL, attempt INTEGER NOT NULL, target TEXT NOT NULL,
            base_commit TEXT NOT NULL, branch TEXT NOT NULL, worktree TEXT NOT NULL, state TEXT NOT NULL,
            tmcp_task_id TEXT, tmcp_state TEXT, fence_generation INTEGER, completed_commit TEXT, reason TEXT,
            created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
        raw.execute("INSERT INTO tmcp_dispatches VALUES(?,7,3,0,?,?,?,?,'DISPATCHED',NULL,NULL,1,NULL,NULL,0,0)",
                    (KEY, TARGET, env["base"], BRANCH, str(env["repo"])))
    env["rx"].by_key[KEY] = "dt_legacy"
    env["rx"].tasks["dt_legacy"] = {"task_id": "dt_legacy", "target": TARGET, "state": "RUNNING",
                                    "receipt": "EXECUTION_ACCEPTED", "_gen": 1, "_digest": "x"}
    env["rx"].depose(2)
    reply = run(bridge(env, 2, "owner-2").adopt(KEY, prompt=PROMPT))
    assert reply["code"] == "ADOPT_REQUEST_MISMATCH" and env["rx"].supervise_calls() == []


def test_superseded_task_is_never_done(env):
    old = bridge(env, 1, "owner-1")
    dispatch(old, env)
    env["rx"].depose(2)
    env["rx"].tasks[env["rx"].by_key[KEY]]["state"] = "WAITING_INPUT"
    env["rx"].tasks[env["rx"].by_key[KEY]]["wait_reason"] = "FENCE_SUPERSEDED"
    assert run(old.observe(KEY))["code"] == "FENCE_SUPERSEDED"
    assert old.ledger.get(KEY)["state"] == BLOCKED


@pytest.mark.parametrize("error", ["FENCE_PRINCIPAL_REQUIRED", "FENCE_PRINCIPAL_NOT_AUTHORIZED",
                                   "FENCE_UNSUPPORTED", "INVALID_FENCE",
                                   "FENCE_HOLDER_MISMATCH", "FENCE_ADOPT_UNVERIFIABLE"])
def test_pre_persist_refusals_are_typed_blocked_and_row_stays_prepared(env, error):
    async def refuse(args):
        if args["action"] == "supervise":
            return {"status": "FAILED", "error": error}
        return await env["rx"](args)

    b = bridge(env, 1, "owner-1")
    b.turn = refuse
    reply = dispatch(b, env)
    assert (reply["outcome"], reply["code"]) == (BLOCKED, error)
    assert b.ledger.get(KEY)["state"] == "PREPARED" and env["rx"].sends == []


def test_task_done_under_the_old_generation_is_not_typed_superseded_on_takeover(env):
    """Found by the real-HTTP OAuth E2E: the in-flight task completes under
    generation 1 before owner-2 reconciles it. The receiver answers the
    adoption from its idempotency record with the DONE task still fenced at
    generation 1 (superseded=true). That is a completed dispatch, not a
    frozen one: it must not be typed BLOCKED/FENCE_SUPERSEDED (observe()
    already applies `state != DONE`), and nothing is resent."""
    old = bridge(env, 1, "owner-1")
    assert dispatch(old, env)["outcome"] == DISPATCHED
    (tid,) = env["rx"].tasks
    env["rx"].tasks[tid]["state"] = "DONE"
    env["rx"].depose(2)
    new = bridge(env, 2, "owner-2")
    out = dispatch(new, env)
    assert out["outcome"] == DISPATCHED and out["code"] == "DONE", out
    assert new.ledger.get(KEY)["reason"] != "FENCE_SUPERSEDED"
    assert env["rx"].sends == [PROMPT]


def test_adopt_refused_uncertain_then_unknown_key_is_never_resent(env):
    """Codex review of #138 (P1), takeover variant: after
    ADOPT_REFUSED_DISPATCH_UNCERTAIN the receiver loses its record; an
    unknown key is not proof that nothing reached the pane."""
    env["rx"].state_after_create = "DISPATCH_UNCERTAIN"
    assert dispatch(bridge(env, 1, "owner-1"), env)["outcome"] == UNCERTAIN
    env["rx"].depose(2)
    new = bridge(env, 2, "owner-2")
    assert run(new.adopt(KEY, prompt=PROMPT))["code"] == "ADOPT_REFUSED_DISPATCH_UNCERTAIN"
    env["rx"].by_key.clear()
    env["rx"].tasks.clear()
    for b in (new, bridge(env, 2, "owner-2"), bridge(env, 3, "owner-3")):  # repeat, restart, next holder
        for reply in (run(b.reconcile(KEY, prompt=PROMPT)), dispatch(b, env)):
            assert env["rx"].sends == [PROMPT], f"resent: {env['rx'].sends}"
            assert reply["outcome"] == UNCERTAIN and reply["code"] == "RESEND_REFUSED_POSSIBLY_DISPATCHED", reply
    assert new.ledger.get(KEY)["state"] == UNCERTAIN
