"""An unknown key after a possibly executed dispatch is not proof of no execution.

Codex review of #138 at 425a507 (P1): the receiver answered with a durable
task in `DISPATCH_UNCERTAIN` (the input may have reached the pane), then a
later `supervise_status` returned `UNKNOWN_IDEMPOTENCY_KEY` (receiver record
lost). `reconcile` must not treat that as "nothing reached the pane" and
resend: the row stays UNCERTAIN for explicit admin reconciliation, across
repeated reconciles and a restart. A known task is still applied, and a
proven pre-receiver failure still retries once with the same key.
"""
from __future__ import annotations

from app.services.tmcp_dispatch_bridge import DISPATCHED, UNCERTAIN, DispatchLedger
from tests.test_tmcp_dispatch_bridge import KEY, dispatch, env, make_bridge, run  # noqa: F401

PROMPT = "implement 7"


def _uncertain_then_receiver_forgets(env):
    env["rx"].start_state = "DISPATCH_UNCERTAIN"
    first = dispatch(env["bridge"], env["repo"])
    assert first["outcome"] == UNCERTAIN and len(env["rx"].sends) == 1
    assert env["ledger"].get(KEY)["tmcp_task_id"]
    env["rx"].by_key.clear()  # the receiver lost its record of the key
    env["rx"].tasks.clear()


def test_unknown_key_after_dispatch_uncertain_is_never_resent(env):
    _uncertain_then_receiver_forgets(env)
    result = run(env["bridge"].reconcile(KEY, prompt=PROMPT))
    assert len(env["rx"].sends) == 1, f"resent after a possibly executed dispatch: {env['rx'].sends}"
    assert result["outcome"] == UNCERTAIN and result["code"] == "RESEND_REFUSED_POSSIBLY_DISPATCHED", result
    row = env["ledger"].get(KEY)
    assert row["state"] == UNCERTAIN and row["reason"] == "DISPATCH_UNCERTAIN"


def test_repeated_reconcile_retry_and_restart_never_resend(env, tmp_path):
    _uncertain_then_receiver_forgets(env)
    for _ in range(3):
        assert run(env["bridge"].reconcile(KEY, prompt=PROMPT))["outcome"] == UNCERTAIN
        assert len(env["rx"].sends) == 1, f"resent: {env['rx'].sends}"
        assert dispatch(env["bridge"], env["repo"])["outcome"] == UNCERTAIN  # same-attempt retry
    reopened = DispatchLedger(tmp_path / "bridge.db")
    env["rx"].ledger = reopened
    restarted = make_bridge(reopened, env["rx"], env["repo"], env["auth"].fence_for(1, "owner-1"), env["reports"])
    for _ in range(2):
        result = run(restarted.reconcile(KEY, prompt=PROMPT))
        assert result["code"] == "RESEND_REFUSED_POSSIBLY_DISPATCHED", result
    assert len(env["rx"].sends) == 1 and reopened.get(KEY)["state"] == UNCERTAIN


def test_known_task_after_dispatch_uncertain_is_still_applied(env):
    env["rx"].start_state = "DISPATCH_UNCERTAIN"
    dispatch(env["bridge"], env["repo"])
    tid = env["ledger"].get(KEY)["tmcp_task_id"]
    env["rx"].tasks[tid]["state"] = "RUNNING"  # the admin/receiver resolved it; the key is known
    result = run(env["bridge"].reconcile(KEY, prompt=PROMPT))
    assert result["outcome"] == DISPATCHED and result["tmcp_task_id"] == tid
    assert len(env["rx"].sends) == 1


def test_proven_pre_receiver_failure_still_retries_once_after_restart(env, tmp_path):
    env["rx"].fail_before_persist = True
    assert dispatch(env["bridge"], env["repo"])["outcome"] == UNCERTAIN
    env["rx"].fail_before_persist = False
    reopened = DispatchLedger(tmp_path / "bridge.db")
    env["rx"].ledger = reopened
    restarted = make_bridge(reopened, env["rx"], env["repo"], env["auth"].fence_for(1, "owner-1"), env["reports"])
    assert run(restarted.reconcile(KEY, prompt=PROMPT))["outcome"] == DISPATCHED
    assert run(restarted.reconcile(KEY, prompt=PROMPT))["outcome"] == DISPATCHED
    assert len(env["rx"].sends) == 1
