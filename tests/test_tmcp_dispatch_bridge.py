"""Slice 1 of the ProjectFlow -> Terminal MCP bridge (flag OFF by default).

`FakeDirectTasks` mirrors the Terminal MCP behaviour this bridge relies on,
as read from terminal_mcp/direct_task.py + compact_tools.py on TMCP main
5af5c0a (present in HP release 591b411):
  * `supervise` persists the dt_ row BEFORE sending; idempotency_key is UNIQUE
    and a repeat returns the same task with deduplicated=True, never resending;
  * `supervise_status` with idempotency_key -> get_by_key, or
    {"status":"FAILED","error":"UNKNOWN_IDEMPOTENCY_KEY"};
  * a DISPATCH_UNCERTAIN task answers status "BLOCKED".
Each test uses a disposable tmp ledger file; no network, no tmux.
"""
from __future__ import annotations

import asyncio

import pytest

from app.services.tmcp_dispatch_bridge import (DONE, BLOCKED, DISPATCHED, FAILED, PREPARED, UNCERTAIN,
                                               DispatchLedger, TmcpDispatchBridge, bridge_enabled,
                                               request_key)

BASE = "a" * 40
HEAD2 = "b" * 40


class FakeDirectTasks:
    def __init__(self, ledger: DispatchLedger | None = None):
        self.tasks: dict[str, dict] = {}
        self.by_key: dict[str, str] = {}
        self.sends: list[tuple[str, str]] = []
        self.ledger = ledger
        self.fail_after_persist = False   # response lost after TMCP accepted
        self.fail_before_persist = False  # transport failed before TMCP saw it
        self.lookup_error: Exception | None = None
        self.start_state = "RUNNING"
        self.answer_target: str | None = None

    async def __call__(self, args: dict) -> dict:
        action = args["action"]
        if action == "supervise":
            key = args["idempotency_key"]
            if self.ledger is not None:  # persist-before-call contract
                row = self.ledger.get(key)
                assert row is not None and row["state"] == PREPARED, "ledger row must exist before the call"
            if self.fail_before_persist:
                raise ConnectionError("lost before TMCP")
            if key in self.by_key:
                task = self.tasks[self.by_key[key]]
                return {"status": "BLOCKED" if task["state"] == "DISPATCH_UNCERTAIN" else "OK",
                        "deduplicated": True, "task": dict(task)}
            tid = f"dt_{len(self.tasks):016x}"
            task = {"task_id": tid, "target": self.answer_target or args["target"], "state": self.start_state}
            self.tasks[tid] = task
            self.by_key[key] = tid
            self.sends.append((args["target"], args["text"]))
            if self.fail_after_persist:
                raise TimeoutError("response lost")
            return {"status": "BLOCKED" if task["state"] == "DISPATCH_UNCERTAIN" else "OK", "task": dict(task)}
        if action == "supervise_status":
            if self.lookup_error is not None:
                raise self.lookup_error
            if args.get("idempotency_key"):
                tid = self.by_key.get(args["idempotency_key"])
                if tid is None:
                    return {"status": "FAILED", "error": "UNKNOWN_IDEMPOTENCY_KEY"}
            else:
                tid = args["task_id"]
            return {"status": "OK", "task": dict(self.tasks[tid])}
        raise AssertionError(f"unexpected action {action}")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env(tmp_path):
    ledger = DispatchLedger(tmp_path / "bridge.db")
    tmcp = FakeDirectTasks(ledger)
    state = {"lease": True, "head": BASE}
    bridge = TmcpDispatchBridge(ledger, tmcp, enabled=True, receiver_pinning=True,
                                lease_is_current=lambda: state["lease"], head_of=lambda row: state["head"])
    return ledger, tmcp, bridge, state


def dispatch(bridge, attempt=0, target="dell-linux/harness-pf-7", base=BASE):
    return run(bridge.dispatch(task_id=7, workspace_id=3, attempt=attempt, target=target,
                               prompt="implement task 7", base_commit=base))


def test_flag_defaults_off_and_does_nothing(tmp_path):
    assert bridge_enabled({}) is False and bridge_enabled({"PROJECTFLOW_TMCP_BRIDGE": "true"}) is False
    assert bridge_enabled({"PROJECTFLOW_TMCP_BRIDGE": "1"}) is True
    ledger = DispatchLedger(tmp_path / "off.db")
    tmcp = FakeDirectTasks()
    bridge = TmcpDispatchBridge(ledger, tmcp)  # defaults: enabled=False
    assert dispatch(bridge) == {"outcome": "DISABLED"}
    assert run(bridge.reconcile("pf:7:3:0")) == {"outcome": "DISABLED"}
    assert ledger.get("pf:7:3:0") is None and tmcp.sends == []


def test_without_receiver_pinning_fails_closed(env):
    ledger, tmcp, bridge, _ = env
    bridge.receiver_pinning = False
    assert dispatch(bridge)["code"] == "FENCING_UNAVAILABLE"
    assert ledger.get("pf:7:3:0") is None and tmcp.sends == []


def test_stable_key_and_validation():
    assert request_key(7, 3, 0) == "pf:7:3:0"
    with pytest.raises(ValueError):
        request_key(7, 3, -1)
    with pytest.raises(ValueError):
        request_key(True, 3, 0)


def test_persist_before_call_then_dispatched(env):
    ledger, tmcp, bridge, _ = env
    result = dispatch(bridge)  # the fake asserts the PREPARED row exists at call time
    assert result["outcome"] == DISPATCHED and result["tmcp_task_id"].startswith("dt_")
    assert ledger.get("pf:7:3:0")["tmcp_task_id"] == result["tmcp_task_id"]
    assert [e["event"] for e in ledger.events("pf:7:3:0")] == [PREPARED, DISPATCHED]


def test_dedup_same_attempt_sends_once(env):
    _, tmcp, bridge, _ = env
    first = dispatch(bridge)
    second = dispatch(bridge)
    assert second["outcome"] == DISPATCHED and second["tmcp_task_id"] == first["tmcp_task_id"]
    assert len(tmcp.sends) == 1


def test_lost_response_then_restart_reconciles_without_resend(env, tmp_path):
    ledger, tmcp, bridge, state = env
    tmcp.fail_after_persist = True
    assert dispatch(bridge)["outcome"] == UNCERTAIN
    tmcp.fail_after_persist = False
    # restart: brand-new objects over the same ledger file
    reopened = DispatchLedger(tmp_path / "bridge.db")
    tmcp.ledger = reopened
    again = TmcpDispatchBridge(reopened, tmcp, enabled=True, receiver_pinning=True,
                               lease_is_current=lambda: True, head_of=lambda row: state["head"])
    result = run(again.reconcile("pf:7:3:0", prompt="implement task 7"))
    assert result["outcome"] == DISPATCHED
    assert len(tmcp.sends) == 1  # found by key, never resent


def test_crash_before_tmcp_saw_it_resends_with_same_key_once(env):
    ledger, tmcp, bridge, _ = env
    tmcp.fail_before_persist = True
    assert dispatch(bridge)["outcome"] == UNCERTAIN
    assert tmcp.sends == []
    tmcp.fail_before_persist = False
    result = dispatch(bridge)  # same attempt -> reconcile -> UNKNOWN key -> same-key send
    assert result["outcome"] == DISPATCHED and len(tmcp.sends) == 1
    assert dispatch(bridge)["tmcp_task_id"] == result["tmcp_task_id"] and len(tmcp.sends) == 1


def test_lookup_failure_stays_uncertain_and_never_sends(env):
    ledger, tmcp, bridge, _ = env
    tmcp.fail_before_persist = True
    dispatch(bridge)
    tmcp.fail_before_persist = False
    tmcp.lookup_error = TimeoutError("controller slow")
    result = run(bridge.reconcile("pf:7:3:0", prompt="implement task 7"))
    assert result["outcome"] == UNCERTAIN and result["code"].startswith("LOOKUP_FAILED")
    assert tmcp.sends == []


def test_unknown_key_without_prompt_does_not_resend(env):
    ledger, tmcp, bridge, _ = env
    tmcp.fail_before_persist = True
    dispatch(bridge)
    tmcp.fail_before_persist = False
    assert run(bridge.reconcile("pf:7:3:0"))["code"] == "RESEND_NEEDS_PROMPT_AND_FENCING"
    assert tmcp.sends == []


def test_lease_lost_before_send_blocks_input(env):
    ledger, tmcp, bridge, state = env
    calls = iter([True, False])  # current at prepare, lost right before the call
    bridge.lease_is_current = lambda: next(calls)
    result = dispatch(bridge)
    assert result["code"] == "SUPERVISOR_LEASE_LOST" and tmcp.sends == []
    assert ledger.get("pf:7:3:0")["state"] == PREPARED  # retained for a later owner to reconcile


def test_dispatch_uncertain_is_never_resent(env):
    ledger, tmcp, bridge, _ = env
    tmcp.start_state = "DISPATCH_UNCERTAIN"
    assert dispatch(bridge)["outcome"] == UNCERTAIN
    result = run(bridge.reconcile("pf:7:3:0", prompt="implement task 7"))
    assert result["outcome"] == UNCERTAIN and len(tmcp.sends) == 1


def test_blocked_marker_surfaces_as_blocked(env):
    ledger, tmcp, bridge, _ = env
    key = "pf:7:3:0"
    dispatch(bridge)
    tid = ledger.get(key)["tmcp_task_id"]
    tmcp.tasks[tid].update(state="BLOCKED", reason="needs credentials")
    result = run(bridge.observe(key))
    assert result["outcome"] == BLOCKED
    assert ledger.get(key)["reason"] == "needs credentials"


def test_done_pins_exact_commit_and_goes_stale_on_new_head(env):
    ledger, tmcp, bridge, state = env
    key = "pf:7:3:0"
    dispatch(bridge)
    tmcp.tasks[ledger.get(key)["tmcp_task_id"]]["state"] = "DONE"
    state["head"] = "c" * 40
    done = run(bridge.observe(key))
    assert done["outcome"] == DONE and done["evidence"] == "CURRENT" and done["completed_commit"] == "c" * 40
    state["head"] = HEAD2
    stale = bridge.evidence(key)
    assert stale["evidence"] == "STALE" and stale["completed_commit"] == "c" * 40
    assert ledger.get(key)["completed_commit"] == "c" * 40  # stored fact unchanged; STALE is live


def test_done_without_readable_head_is_not_accepted(env):
    ledger, tmcp, bridge, state = env
    key = "pf:7:3:0"
    dispatch(bridge)
    tmcp.tasks[ledger.get(key)["tmcp_task_id"]]["state"] = "DONE"
    state["head"] = None
    assert run(bridge.observe(key))["code"] == "HEAD_UNREADABLE"
    assert ledger.get(key)["state"] == DISPATCHED


def test_key_reuse_with_different_input_blocks(env):
    _, tmcp, bridge, _ = env
    dispatch(bridge)
    assert dispatch(bridge, target="hp-linux/other")["code"] == "KEY_REUSED_WITH_DIFFERENT_INPUT"
    assert len(tmcp.sends) == 1


def test_target_mismatch_in_response_blocks(env):
    ledger, tmcp, bridge, _ = env
    tmcp.answer_target = "hp-linux/someone-else"
    result = dispatch(bridge)
    assert result["code"] == "TARGET_MISMATCH" and ledger.get("pf:7:3:0")["state"] == BLOCKED


def test_inexact_base_commit_refused(env):
    ledger, tmcp, bridge, _ = env
    assert dispatch(bridge, base="main")["code"] == "EXACT_BASE_COMMIT_REQUIRED"
    assert ledger.get("pf:7:3:0") is None and tmcp.sends == []


def test_tmcp_failed_maps_to_failed(env):
    ledger, tmcp, bridge, _ = env
    key = "pf:7:3:0"
    dispatch(bridge)
    tmcp.tasks[ledger.get(key)["tmcp_task_id"]]["state"] = "CANCELLED"
    assert run(bridge.observe(key))["outcome"] == FAILED
