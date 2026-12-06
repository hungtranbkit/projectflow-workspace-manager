"""Bridge side of pf-fence-v2 (#172 F3/F4; receiver TMCP #173; D1 PF #143).

`Tmcp173` extends the #172 fake from test_tmcp_bridge_adoption with the
v2 receiver rules: a timed fence is required (FENCE_NOT_AFTER_REQUIRED),
admit refuses a bound without room (FENCE_EXPIRED), a same-generation renew
raises the bound by MAX through the dedup path (nothing sent), and the task
view carries `not_after` / `expired`. The real receiver is exercised by the
cross-repo contract test (contract/test_pf_v2_contract.py).
"""
from __future__ import annotations

import time

import pytest

from app.services.tmcp_dispatch_bridge import (BLOCKED, DISPATCHED, FENCE_CAPABILITY, FENCE_V2_CAPABILITY,
                                               PIN_CAPABILITY, DispatchLedger, TmcpDispatchBridge)
from tests.test_tmcp_bridge_adoption import AUTH, KEY, PROMPT, Tmcp172, dispatch, env, run  # noqa: F401

ROOM = 5 + 25  # receiver skew + send budget


class Tmcp173(Tmcp172):
    def __init__(self, now):
        super().__init__()
        self.now = now
        self.bound: dict[str, float] = {}
        self.v2 = True

    async def caps(self):
        return frozenset({FENCE_CAPABILITY, PIN_CAPABILITY} | ({FENCE_V2_CAPABILITY} if self.v2 else set()))

    def view(self, tid):
        task = super().view(tid)
        bound = self.bound.get(tid)
        task["fence"].update(not_after=bound, expired=bound is not None and bound <= self.now() + ROOM)
        return task

    async def __call__(self, args):
        fence = (args.get("args") or {}).get("fence")
        if args["action"] == "supervise" and self.v2:
            if not fence or "not_after" not in fence:
                self.calls.append(("supervise", fence and fence["generation"]))
                return {"status": "FAILED", "error": "FENCE_NOT_AFTER_REQUIRED"}
            if self.now() + ROOM >= fence["not_after"]:
                self.calls.append(("supervise", fence["generation"]))
                return {"status": "FAILED", "error": "FENCE_EXPIRED"}
        before = set(self.tasks)
        response = await super().__call__(args)
        if args["action"] == "supervise" and response.get("status") == "OK" and fence and "not_after" in fence:
            tid = response["task"]["task_id"]
            self.bound[tid] = max(self.bound.get(tid, 0.0), fence["not_after"]) if tid in before \
                else fence["not_after"]
            response["task"] = self.view(tid)
        return response


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def v2env(env):  # noqa: F811
    clock = Clock()
    env["clock"] = clock
    env["rx"] = Tmcp173(clock)
    return env


def bridge(env, *, not_after=None, v2=True, generation=1, holder="owner-1", ttl=180.0):
    def fence():
        f = {"authority": AUTH, "generation": generation, "holder": holder}
        bound = env["lease_bound"] if "lease_bound" in env else env["clock"]() + ttl
        if not_after is not False:
            f["not_after"] = not_after if not_after is not None else bound
        return f
    return TmcpDispatchBridge(
        DispatchLedger(env["tmp"] / "bridge.db"), env["rx"], enabled=True, git=env["evidence"],
        fence_authority=fence, receiver_capabilities=env["rx"].caps, lease_is_current=lambda: True,
        fence_v2=v2, local_floor_seconds=ROOM, renew_margin_seconds=90.0, clock=env["clock"])


def test_v1_bridge_shape_is_unchanged_even_with_a_timed_authority(v2env):
    rx = v2env["rx"]
    rx.v2 = False
    sent = []

    async def spy(args):
        if args["action"] == "supervise":
            sent.append(dict(args["args"]["fence"]))
        return await Tmcp173.__call__(rx, args)
    b = bridge(v2env, v2=False)
    b.turn = spy
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    assert sent == [{"authority": AUTH, "generation": 1, "holder": "owner-1"}]  # exact v1 shape


def test_v2_sends_the_lease_bound(v2env):
    out = dispatch(bridge(v2env), v2env)
    assert out["outcome"] == DISPATCHED, out
    (bound,) = v2env["rx"].bound.values()
    assert bound == pytest.approx(v2env["clock"]() + 180.0)
    assert v2env["rx"].sends == [PROMPT]


@pytest.mark.parametrize("not_after", [False, float("nan"), float("inf"), -1.0, True, "soon"])
def test_v2_untimed_or_corrupt_authority_fails_closed_without_a_call(v2env, not_after):
    out = dispatch(bridge(v2env, not_after=not_after), v2env)
    assert (out["outcome"], out["code"]) == (BLOCKED, "FENCE_AUTHORITY_UNTIMED"), out
    assert v2env["rx"].supervise_calls() == [] and v2env["rx"].sends == []


def test_v2_refuses_a_v1_only_receiver_without_a_call(v2env):
    v2env["rx"].v2 = False
    out = dispatch(bridge(v2env), v2env)
    assert (out["outcome"], out["code"]) == (BLOCKED, "RECEIVER_FENCE_V2_UNSUPPORTED"), out
    assert v2env["rx"].supervise_calls() == []


def test_v2_refuses_locally_when_the_bound_leaves_no_room(v2env):
    out = dispatch(bridge(v2env, ttl=ROOM - 1), v2env)
    assert (out["outcome"], out["code"]) == (BLOCKED, "FENCE_EXPIRED_LOCAL"), out
    assert v2env["rx"].supervise_calls() == []


@pytest.mark.parametrize("error", ["FENCE_EXPIRED", "FENCE_NOT_AFTER_REQUIRED"])
def test_receiver_v2_refusals_are_typed_blocked_not_uncertain(v2env, error):
    rx = v2env["rx"]

    async def refuse(args):
        if args["action"] == "supervise":
            rx.calls.append(("supervise", None))
            return {"status": "FAILED", "error": error}
        return await Tmcp173.__call__(rx, args)
    b = bridge(v2env)
    b.turn = refuse
    out = dispatch(b, v2env)
    assert out["outcome"] == BLOCKED and error in str(out.get("code")), out
    assert rx.sends == []


def test_observe_maps_receiver_expiry_to_typed_blocked_never_done(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    v2env["clock"].t += 80  # the bound (100) now leaves < skew + budget
    seen = run(b.observe(KEY))
    assert (seen["outcome"], seen["code"]) == (BLOCKED, "FENCE_EXPIRED"), seen
    assert b.ledger.get(KEY)["reason"] == "FENCE_EXPIRED"


def test_renew_extends_a_near_bound_on_the_dedup_path_without_resend(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    (tid,) = v2env["rx"].bound
    first = v2env["rx"].bound[tid]
    v2env["clock"].t += 40  # 60 s left < renew margin 90; the PF lease was renewed meanwhile
    out = run(b.renew(KEY, prompt=PROMPT))
    assert out.get("renewed") is True and out["outcome"] == DISPATCHED, out
    assert v2env["rx"].bound[tid] == pytest.approx(v2env["clock"]() + 100.0) and v2env["rx"].bound[tid] > first
    assert v2env["rx"].sends == [PROMPT], "renewing never resends"
    assert len(v2env["rx"].tasks) == 1


def test_renew_after_receiver_froze_the_task_resumes_it(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    v2env["clock"].t += 80
    assert run(b.observe(KEY))["code"] == "FENCE_EXPIRED"
    out = run(b.renew(KEY, prompt=PROMPT))
    assert out.get("renewed") is True and out["outcome"] == DISPATCHED, out
    assert v2env["rx"].sends == [PROMPT]


def test_no_renew_call_while_the_bound_has_room(v2env):
    b = bridge(v2env, ttl=1000.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    calls = len(v2env["rx"].supervise_calls())
    out = run(b.renew(KEY, prompt=PROMPT))
    assert not out.get("renewed") and len(v2env["rx"].supervise_calls()) == calls


def test_renew_with_a_different_prompt_is_refused_typed(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    v2env["clock"].t += 40
    out = run(b.renew(KEY, prompt="something else"))
    assert out["code"] == "ADOPT_REQUEST_MISMATCH" and v2env["rx"].sends == [PROMPT]


def test_renew_with_a_lost_ack_is_uncertain_not_assumed(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    v2env["clock"].t += 40
    v2env["rx"].ack = False
    out = run(b.renew(KEY, prompt=PROMPT))
    assert out["code"] == "FENCE_NOT_ACKNOWLEDGED" and v2env["rx"].sends == [PROMPT]


# -- Codex review of #144 at 1ec7b90 (P2): _apply keeps the receiver's expiry -------

def test_reconcile_of_a_frozen_expired_task_stays_typed_fence_expired(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    (tid,) = v2env["rx"].bound
    v2env["lease_bound"] = v2env["rx"].bound[tid]  # the PF lease has not moved: no renewal possible
    v2env["clock"].t += 80  # the receiver froze the task at its bound
    assert run(b.observe(KEY))["code"] == "FENCE_EXPIRED"
    out = run(b.reconcile(KEY, prompt=PROMPT))
    assert (out.get("outcome"), out.get("code")) == (BLOCKED, "FENCE_EXPIRED"), out
    assert b.ledger.get(KEY)["state"] == BLOCKED and b.ledger.get(KEY)["reason"] == "FENCE_EXPIRED"
    assert v2env["rx"].sends == [PROMPT]


def test_adopt_that_cannot_extend_the_bound_keeps_fence_expired(v2env):
    """The current lease is not later than the receiver's bound (not renewed yet):
    no renewal can be made, and the frozen task must not read as DISPATCHED."""
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    (tid,) = v2env["rx"].bound
    v2env["lease_bound"] = v2env["rx"].bound[tid]  # the PF lease has not moved
    v2env["clock"].t += 80
    out = run(b.adopt(KEY, prompt=PROMPT))
    assert (out.get("outcome"), out.get("code")) == (BLOCKED, "FENCE_EXPIRED"), out
    assert b.ledger.get(KEY)["state"] == BLOCKED and b.ledger.get(KEY)["reason"] == "FENCE_EXPIRED"
    assert v2env["rx"].sends == [PROMPT]


def test_apply_maps_an_expired_task_view_to_fence_expired(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    (tid,) = v2env["rx"].bound
    v2env["clock"].t += 80
    view = v2env["rx"].view(tid)
    assert view["fence"]["expired"] is True
    out = b._apply(KEY, {"status": "OK", "task": view}, expect=(DISPATCHED, BLOCKED))
    assert (out["outcome"], out["code"]) == (BLOCKED, "FENCE_EXPIRED"), out


# -- Codex re-review of #144 at 756c57e (P2 x2) ---------------------------------------

@pytest.mark.parametrize("terminal", ["FAILED", "CANCELLED"])
def test_terminal_failure_after_the_bound_is_recorded_not_hidden_as_expired(v2env, terminal):
    from app.services.tmcp_dispatch_bridge import FAILED
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    (tid,) = v2env["rx"].bound
    v2env["rx"].tasks[tid]["state"] = terminal
    v2env["clock"].t += 80  # the bound has expired as well
    seen = run(b.observe(KEY))
    assert seen.get("code") != "FENCE_EXPIRED", seen
    applied = b._apply(KEY, {"status": "OK", "task": v2env["rx"].view(tid)}, expect=(DISPATCHED, BLOCKED, FAILED))
    assert (applied["outcome"], applied["code"]) == (FAILED, terminal), applied


def test_done_task_near_its_bound_is_never_renewed(v2env):
    b = bridge(v2env, ttl=100.0)
    assert dispatch(b, v2env)["outcome"] == DISPATCHED
    (tid,) = v2env["rx"].bound
    v2env["rx"].tasks[tid]["state"] = "DONE"
    v2env["clock"].t += 40  # inside the renew margin
    calls = len(v2env["rx"].supervise_calls())
    out = run(b.renew(KEY, prompt=PROMPT))
    assert not out.get("renewed"), out
    assert len(v2env["rx"].supervise_calls()) == calls, "no renewal call for a completed task"
