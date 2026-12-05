"""Cross-repo contract for pf-fence-v2, in-process with real code and real wall time.

Components (all disposable, under tmp_path; no tmux, no network):
- PF D1 v2: PF #143, `Database` with `fence_not_after` and takeover grace.
- PF bridge v2: stacked on #141, `TmcpDispatchBridge(fence_v2=True)`.
- TMCP receiver v2: TMCP #173, the real `DirectTaskSupervisor` with `fence_v2`.
  The pane is #172's in-process test Receiver, extended so a pinned send
  honours its deadline the way core does.

Small real-time numbers: receiver skew 0.2 s, send budget 0.3 s; PF grace
1.0 s (>= 2*skew + budget = 0.7 s); bridge local floor 0.5 s.

Run from a TMCP checkout that has #173 (copy into its tests/):
PYTHONPATH=<tmcp tree>:<this PF tree>. Not collected by PF's suite.
"""
from __future__ import annotations

import asyncio
import subprocess
import time

import pytest

from app.db import Database
from app.services.git_workspace import GitWorkspaceService
from app.services.tmcp_dispatch_bridge import (BLOCKED, DISPATCHED, DispatchLedger, RepoGitEvidence,
                                               TmcpDispatchBridge)
from terminal_mcp.direct_task import DirectTaskStore
from tests.test_pf_fence_v1 import AUTH, PF_SERVICE, Receiver, Sup

SKEW, BUDGET, GRACE, FLOOR = 0.2, 0.3, 1.0, 0.5
# PF #143: a timed fence is issued only with grace >= 2*skew + send_budget (here 0.7 s).
TIMED = {"takeover_grace_seconds": GRACE, "min_takeover_grace_seconds": 2 * SKEW + BUDGET}
TARGET = "session:n1/agent-a"
BRANCH = "agent/claude/task-7"
PROMPT = "implement 7"


class Pane(Receiver):
    """A shell pane; after each input it stays RUNNING for `busy_after_send` s
    (the agent working on that step)."""
    busy_until = 0.0
    busy_after_send = 0.0

    def status(self, target):
        observed = Receiver.status(target)
        if time.time() < self.busy_until:
            observed = {**observed, "state": "RUNNING"}
        return observed

    def pinned_send(self, target, text, key, instance, deadline=None):
        if deadline is not None and time.time() >= deadline:
            return {"status": "BLOCKED", "error": "SEND_DEADLINE_PASSED", "evidence": {"delivery_state": "BLOCKED"}}
        self.busy_until = time.time() + self.busy_after_send
        return super().pinned_send(target, text, key, instance)


def receiver(tmp_path, pane, *, v2=True):
    return Sup(DirectTaskStore(tmp_path / "direct.db"), send=lambda *a: pytest.fail("unpinned"),
               pinned_send=pane.pinned_send, require_instance=True, fence_enabled=True,
               fence_authorities={AUTH: frozenset({PF_SERVICE})}, fence_v2=v2,
               fence_skew_seconds=SKEW, fence_send_budget_seconds=BUDGET,
               status=pane.status, tail=pane.tail, clock=time.time, settle_seconds=0.05)


def turn_for(sup):
    async def turn(args):
        if args["action"] == "supervise_capabilities":
            return {"status": "OK", "capabilities": sup.capabilities()}
        if args["action"] == "supervise":
            return sup.start(args["target"], steps=[args["text"], "continue " + args["text"]], mode="shell",
                             idempotency_key=args["idempotency_key"], fence=(args.get("args") or {}).get("fence"))
        if args["action"] == "supervise_status":
            task = (sup.store.by_idempotency_key(args["idempotency_key"]) if args.get("idempotency_key")
                    else sup.store.get(args["task_id"]))
            if task is None:
                return {"status": "FAILED", "error": "UNKNOWN_IDEMPOTENCY_KEY"}
            return {"status": "OK", "task": sup._view(task)}
        raise AssertionError(args)
    return turn


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.invalid"),
                 ("config", "user.name", "t"), ("commit", "-q", "--allow-empty", "-m", "base"),
                 ("checkout", "-q", "-b", BRANCH)):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True,
                          text=True).stdout.strip()
    db = Database(tmp_path / "pf.db")
    db.init()
    return {"tmp": tmp_path, "repo": repo, "base": base, "db": db, "pane": Pane(),
            "evidence": RepoGitEvidence(GitWorkspaceService(tmp_path), repo)}


def bridge(env, sup, owner, *, v2=True, timed=True):
    async def caps():
        return frozenset((await turn_for(sup)({"action": "supervise_capabilities"}))["capabilities"])
    return TmcpDispatchBridge(
        DispatchLedger(env["tmp"] / "bridge.db"), turn_for(sup), enabled=True, git=env["evidence"],
        fence_authority=lambda: env["db"].lease_fence(AUTH, owner, with_not_after=timed, **TIMED),
        receiver_capabilities=caps, lease_is_current=lambda: env["db"].lease_fence(AUTH, owner) is not None,
        fence_v2=v2, local_floor_seconds=FLOOR, renew_margin_seconds=1.5)


def go(b, env):
    return asyncio.run(b.dispatch(task_id=7, workspace_id=3, attempt=0, target=TARGET, prompt=PROMPT,
                                  base_commit=env["base"], branch=BRANCH, worktree=str(env["repo"])))


def ticks(sup, seconds):
    end = time.time() + seconds
    while time.time() < end:
        sup.tick()
        time.sleep(0.05)


def texts(env):
    return [t for _, t, _ in env["pane"].sends]


def test_timed_dispatch_carries_the_d1_bound(env):
    sup = receiver(env["tmp"], env["pane"])
    assert env["db"].acquire_lease_generation(AUTH, "a", 5, takeover_grace_seconds=GRACE) == 1
    out = go(bridge(env, sup, "a"), env)
    assert out["outcome"] == DISPATCHED, out
    task = sup.store.by_idempotency_key("pf:7:3:0")
    assert task["fence_not_after"] == pytest.approx(env["db"].lease_fence(AUTH, "a", with_not_after=True, **TIMED)["not_after"])
    assert texts(env) == [PROMPT]


def test_v2_bridge_refuses_a_v1_receiver_and_an_untimed_authority_without_calling(env):
    env["db"].acquire_lease_generation(AUTH, "a", 5)
    v1 = receiver(env["tmp"], env["pane"], v2=False)
    assert go(bridge(env, v1, "a"), env)["code"] == "RECEIVER_FENCE_V2_UNSUPPORTED"
    v2 = receiver(env["tmp"], env["pane"])
    assert go(bridge(env, v2, "a", timed=False), env)["code"] == "FENCE_AUTHORITY_UNTIMED"
    assert texts(env) == [] and v2.store.by_idempotency_key("pf:7:3:0") is None


def test_v1_bridge_against_a_v2_receiver_is_refused_before_persist(env):
    env["db"].acquire_lease_generation(AUTH, "a", 5)
    sup = receiver(env["tmp"], env["pane"])
    out = go(bridge(env, sup, "a", v2=False, timed=False), env)
    assert (out["outcome"], out["code"]) == (BLOCKED, "FENCE_NOT_AFTER_REQUIRED")
    assert texts(env) == []


def test_expiry_freezes_then_renew_resumes_without_resend(env):
    sup = receiver(env["tmp"], env["pane"])
    db = env["db"]
    db.acquire_lease_generation(AUTH, "a", 2.0, takeover_grace_seconds=GRACE)
    b = bridge(env, sup, "a")
    # The pane frees at ~1.6 s: after the claim floor (2.0 - 0.5) but well
    # before not_after, so an un-timed receiver WOULD send in this window.
    env["pane"].busy_after_send = 1.6
    assert go(b, env)["outcome"] == DISPATCHED
    ticks(sup, 1.0)
    # PF heartbeat: the D1 lease is renewed while live, but the in-flight key
    # still carries the old bound at the receiver (not renewed yet).
    assert db.renew_lease(AUTH, "a", 1, 30)
    ticks(sup, 1.4)
    assert texts(env) == [PROMPT]
    seen = asyncio.run(b.observe("pf:7:3:0"))
    assert (seen["outcome"], seen["code"]) == (BLOCKED, "FENCE_EXPIRED"), seen
    renewed = asyncio.run(b.renew("pf:7:3:0", prompt=PROMPT))
    assert renewed.get("renewed") is True, renewed
    assert texts(env) == [PROMPT], "renewing never resends"
    ticks(sup, 0.8)
    assert texts(env) == [PROMPT, "continue " + PROMPT]


def test_deposed_holder_cannot_write_after_its_bound_even_before_the_successor_calls(env):
    """F3 end to end: holder a stops renewing (partitioned). The receiver refuses
    a's continuation at a's bound although b has not reached it; D1 refuses b
    until bound + grace; b then adopts and the step is sent exactly once."""
    sup = receiver(env["tmp"], env["pane"])
    db = env["db"]
    db.acquire_lease_generation(AUTH, "a", 2.0, takeover_grace_seconds=GRACE)
    a = bridge(env, sup, "a")
    env["pane"].busy_after_send = 1.6  # frees inside a's last 0.5 s: only the time bound stops a
    assert go(a, env)["outcome"] == DISPATCHED
    assert db.acquire_lease_generation(AUTH, "b", 30, takeover_grace_seconds=GRACE) is None  # a is live
    ticks(sup, 2.2)  # a's bound passes: no continuation for a
    assert texts(env) == [PROMPT]
    assert db.acquire_lease_generation(AUTH, "b", 30, takeover_grace_seconds=GRACE) is None  # inside grace
    assert sup.store.fence_generation(AUTH) == 1, "b has not reached the receiver"
    time.sleep(GRACE)
    assert db.acquire_lease_generation(AUTH, "b", 30, takeover_grace_seconds=GRACE) == 2
    b = bridge(env, sup, "b")
    adopted = go(b, env)  # same key + same request -> adopt with b's bound
    assert adopted.get("adopted") is True, adopted
    ticks(sup, 0.8)
    assert texts(env) == [PROMPT, "continue " + PROMPT]
    # a, deposed, replays its old timed fence: stale at the receiver.
    stale = asyncio.run(turn_for(sup)({"action": "supervise", "target": "session:n1/agent-z", "text": "z",
                                       "idempotency_key": "pf:9:9:0",
                                       "args": {"fence": {"authority": AUTH, "generation": 1, "holder": "a",
                                                          "not_after": time.time() + 60}}}))
    assert stale["error"] == "FENCE_STALE"


def test_release_then_successor_waits_for_the_issued_bound(env):
    db = env["db"]
    db.acquire_lease_generation(AUTH, "a", 1.0, takeover_grace_seconds=GRACE)
    db.release_lease(AUTH, "a", 1)
    assert db.acquire_lease_generation(AUTH, "b", 30, takeover_grace_seconds=GRACE) is None
    time.sleep(1.0 + GRACE + 0.05)
    assert db.acquire_lease_generation(AUTH, "b", 30, takeover_grace_seconds=GRACE) == 2
