"""Stable per-process supervisor lease holder (opt-in), PF #138 owner FIX_REQUIRED.

Comment 7435185925: `scheduled_reconcile_tick` minted a new uuid owner per
tick, so under D1 every tick was a new generation (in-flight TMCP tasks
FENCE_SUPERSEDED each tick) and, with pf-fence-v2 and G >= 35 s, the next
tick could not re-acquire for not_after + G. With `supervisor_stable_holder`
ON the process acquires ONE generation, renews it as the per-tick heartbeat,
never releases it per tick, and releases it only on shutdown/handover.
OFF (default) is the unchanged one-owner-per-tick path used by local PTY.

Real SQLite (Database.init, all migrations); the DAG action is a recorder.
"""
from __future__ import annotations

import threading
import time

import pytest

from app.db import Database
from app.services.autonomous_execution_service import AutonomousExecutionService

KEY = "projectflow-supervisor"


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "pf.db")
    database.init()
    return database


def service(db, *, stable=True, ttl=180, interval=60, v2=False, grace=0.0):
    svc = object.__new__(AutonomousExecutionService)
    svc.db = db
    svc._supervisor_lease_seconds = ttl
    svc.supervisor_fence_v2 = v2
    svc.supervisor_takeover_grace_seconds = grace
    svc.supervisor_receiver_skew_seconds = 0.05
    svc.supervisor_receiver_send_budget_seconds = 0.1  # minimum grace 0.2 s
    svc.supervisor_stable_holder = stable
    svc.supervisor_tick_interval_seconds = interval
    svc._supervisor_holder_state = None
    svc.dispatches = []
    svc.reconcile_exited_goals = lambda: []

    def actions(change_id=None):
        # Stands in for the DAG action: what a dispatch would carry to TMCP.
        svc.dispatches.append(svc.supervisor_fence())
        return {"outcome": "ACTED", "launched": True}

    svc._tick_actions = actions
    return svc


def freeze(svc):
    """A process pause/crash freezes every thread, the lease heartbeat too."""
    holder = svc._supervisor_holder_state
    holder.heartbeat_stop.set()
    if holder.heartbeat_thread is not None:
        holder.heartbeat_thread.join(5)


def lease_row(db):
    with db.connect() as conn:
        return conn.execute("SELECT owner_id, expires_at, fence_generation FROM orchestration_leases "
                            "WHERE lease_key=?", (KEY,)).fetchone()


# -- OFF: the unchanged path ----------------------------------------------------------

def test_default_off_keeps_one_owner_and_generation_per_tick(db):
    svc = service(db, stable=False)
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in svc.dispatches] == [1, 2]
    assert svc.dispatches[0]["holder"] != svc.dispatches[1]["holder"]
    assert lease_row(db)["expires_at"] == 0, "released after every tick"
    assert svc._supervisor_holder_state is None


def test_default_is_off_and_release_is_a_no_op():
    import inspect
    init = inspect.getsource(AutonomousExecutionService.__init__)
    assert "self.supervisor_stable_holder = False" in init
    assert "self.supervisor_tick_interval_seconds = None" in init
    svc = object.__new__(AutonomousExecutionService)
    assert svc.release_supervisor_holder() is False  # never held


# -- ON: one generation, renewed, never released per tick ------------------------------

def test_stable_holder_keeps_one_generation_across_ticks_and_renews(db):
    svc = service(db)
    expiries = []
    for _ in range(5):
        assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
        row = lease_row(db)
        expiries.append(row["expires_at"])
        assert row["expires_at"] > time.time(), "not released between ticks"
        time.sleep(0.01)
    assert {f["generation"] for f in svc.dispatches} == {1}
    assert len({f["holder"] for f in svc.dispatches}) == 1
    assert expiries == sorted(expiries) and expiries[-1] > expiries[0], "each tick renews"
    assert svc.supervisor_fence() is None, "no fence outside a tick"


def test_v2_ticks_beyond_the_ttl_never_supersede_or_stall(db):
    """Ticks every 0.3 s for > 2 TTLs with a timed fence and grace: the same
    generation throughout, not_after advances, no LEASE_HELD, no stall."""
    svc = service(db, ttl=1.0, interval=0.3, v2=True, grace=0.3)
    outcomes = []
    deadline = time.time() + 2.4
    while time.time() < deadline:
        outcomes.append(svc.scheduled_reconcile_tick()["outcome"])
        time.sleep(0.3)
    assert set(outcomes) == {"TICKED"}, outcomes
    assert {f["generation"] for f in svc.dispatches} == {1}
    not_after = [f["not_after"] for f in svc.dispatches]
    assert not_after == sorted(not_after) and not_after[-1] - not_after[0] > 1.5


def test_operator_tick_shares_the_holder_and_generation(db):
    svc = service(db)
    svc.scheduled_reconcile_tick()
    assert svc.tick()["launched"] is True
    assert [f["generation"] for f in svc.dispatches] == [1, 1]


# -- lease loss: stop dispatch -----------------------------------------------------------

def test_renewal_failure_after_a_pause_stops_dispatch_then_reacquires(db):
    svc = service(db, ttl=0.5, interval=0.2)
    svc.scheduled_reconcile_tick()
    freeze(svc)
    time.sleep(0.6)  # paused past the TTL
    assert svc.scheduled_reconcile_tick() == {"outcome": "LEASE_LOST"}
    assert len(svc.dispatches) == 1, "no dispatch in the tick that lost the lease"
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in svc.dispatches] == [1, 2]


def test_paused_holder_never_acts_after_a_takeover(db):
    a, b = service(db, ttl=0.5, interval=0.2), service(db, ttl=0.5, interval=0.2)
    a.scheduled_reconcile_tick()
    freeze(a)
    time.sleep(0.6)
    assert b.scheduled_reconcile_tick()["outcome"] == "TICKED"  # takeover, generation 2
    assert a.scheduled_reconcile_tick() == {"outcome": "LEASE_LOST"}
    assert a.scheduled_reconcile_tick() == {"outcome": "LEASE_HELD"}
    assert b.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in a.dispatches] == [1]
    assert [f["generation"] for f in b.dispatches] == [2, 2]


def test_mid_tick_loss_stops_the_dag_action(db):
    svc = service(db, ttl=0.5, interval=0.2)

    def slow_recovery():
        freeze(svc)      # the process pauses inside recovery ...
        time.sleep(0.6)  # ... past the TTL
        return []

    svc.reconcile_exited_goals = slow_recovery
    out = svc.scheduled_reconcile_tick()
    assert out["outcome"] == "LEASE_LOST" and svc.dispatches == []


# -- races and restarts ----------------------------------------------------------------

def test_takeover_race_has_exactly_one_holder(db):
    services = [service(db) for _ in range(4)]
    barrier = threading.Barrier(len(services))
    outcomes = [None] * len(services)

    def run(i):
        barrier.wait()
        outcomes[i] = services[i].scheduled_reconcile_tick()["outcome"]

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(services))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(outcomes) == ["LEASE_HELD"] * 3 + ["TICKED"]
    winner = services[outcomes.index("TICKED")]
    for _ in range(3):
        assert [s.scheduled_reconcile_tick()["outcome"] for s in services].count("TICKED") == 1
    assert len(winner.dispatches) == 4 and {f["generation"] for f in winner.dispatches} == {1}
    assert sum(len(s.dispatches) for s in services) == 4, "no duplicate dispatch"


def test_same_process_concurrent_ticks_run_one_at_a_time(db):
    svc = service(db)
    entered, release = threading.Event(), threading.Event()
    original = svc._tick_actions

    def blocking(change_id=None):
        entered.set()
        release.wait(5)
        return original(change_id)

    svc._tick_actions = blocking
    t = threading.Thread(target=svc.scheduled_reconcile_tick)
    t.start()
    assert entered.wait(5)
    assert svc.scheduled_reconcile_tick() == {"outcome": "LEASE_HELD", "code": "TICK_IN_PROGRESS"}
    assert svc.tick()["launched"] is False
    release.set()
    t.join(5)
    assert len(svc.dispatches) == 1


def test_clean_shutdown_release_then_successor_waits_for_bound_plus_grace(db):
    a = service(db, ttl=1.0, interval=0.3, v2=True, grace=0.3)
    a.scheduled_reconcile_tick()
    not_after = a.dispatches[0]["not_after"]
    assert a.release_supervisor_holder() is True
    assert lease_row(db)["expires_at"] == 0
    b = service(db, ttl=1.0, interval=0.3)  # even a successor configured without grace
    assert b.scheduled_reconcile_tick() == {"outcome": "LEASE_HELD"}
    time.sleep(max(0.0, not_after + 0.3 - time.time()) + 0.05)
    assert b.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert b.dispatches[0]["generation"] == 2
    assert a.scheduled_reconcile_tick() == {"outcome": "LEASE_RELEASED"}, "the released holder re-acquires nothing"


def test_crash_without_release_successor_waits_for_expiry(db):
    a = service(db, ttl=0.5, interval=0.2)
    a.scheduled_reconcile_tick()
    freeze(a)  # crashed: no release, no heartbeat
    b = service(db, ttl=0.5, interval=0.2)
    assert b.scheduled_reconcile_tick() == {"outcome": "LEASE_HELD"}
    time.sleep(0.6)
    assert b.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert b.dispatches[0]["generation"] == 2


def test_release_never_happens_under_a_running_tick(db):
    svc = service(db)
    entered, release = threading.Event(), threading.Event()
    original = svc._tick_actions

    def blocking(change_id=None):
        entered.set()
        release.wait(5)
        return original(change_id)

    svc._tick_actions = blocking
    t = threading.Thread(target=svc.scheduled_reconcile_tick)
    t.start()
    assert entered.wait(5)
    assert svc.release_supervisor_holder(timeout=0.1) is False
    assert lease_row(db)["expires_at"] > time.time(), "never released under the running tick"
    release.set()
    t.join(5)
    assert svc.release_supervisor_holder() is True


# -- configuration fails closed ----------------------------------------------------------

@pytest.mark.parametrize("interval", [None, 0, -1, 90, 100, float("nan"), float("inf"), True, "60"])
def test_unsafe_heartbeat_configuration_fails_closed(db, interval):
    svc = service(db, ttl=180, interval=interval)
    assert svc.scheduled_reconcile_tick() == {"outcome": "BLOCKED", "code": "LEASE_HEARTBEAT_UNSAFE"}
    assert svc.tick() == {"outcome": "BLOCKED", "code": "LEASE_HEARTBEAT_UNSAFE", "launched": False}
    assert lease_row(db) is None and svc.dispatches == []


# -- Codex review of #148 at 93fd95f -------------------------------------------------------

def test_p2_concurrent_first_ticks_share_one_holder(db, monkeypatch):
    """Two first entries (operator + scheduled) must not create two holders."""
    import app.services.autonomous_execution_service as aes
    svc = service(db)
    original = aes.SupervisorHolder.__init__

    def slow_init(self, *args, **kwargs):
        time.sleep(0.2)  # widen the check-then-create window
        original(self, *args, **kwargs)

    monkeypatch.setattr(aes.SupervisorHolder, "__init__", slow_init)
    barrier, seen = threading.Barrier(2), []

    def first():
        barrier.wait()
        seen.append(svc._stable_holder())

    threads = [threading.Thread(target=first) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(seen) == 2 and seen[0] is seen[1] is svc._supervisor_holder_state


def test_p1_app_wiring_default_off_and_shutdown_hook(client):
    svc = client.app.state.autonomous_execution_service
    assert svc.supervisor_stable_holder is False and svc.supervisor_tick_interval_seconds is None
    hooks = client.app.router.on_shutdown
    assert any(getattr(h, "__name__", "") == "_release_supervisor_holder_on_shutdown" for h in hooks)


def test_p1_app_wiring_env_on_uses_the_worker_interval(git_repo, tmp_path, monkeypatch):
    from app.config import Settings
    from tests.conftest import build_client
    from tests.pfs_test_helpers import cleanup_test_client
    monkeypatch.setenv("PROJECTFLOW_SUPERVISOR_STABLE_HOLDER", "1")
    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "on.db", 30, configured_state_dir=tmp_path / "state")
    test_client = build_client(settings)
    try:
        svc = test_client.app.state.autonomous_execution_service
        assert svc.supervisor_stable_holder is True
        assert svc.supervisor_tick_interval_seconds == float(settings.cleanup_poll_seconds)
        assert svc._stable_holder() is not None  # 2 * 60 < 180: a real heartbeat
    finally:
        cleanup_test_client(test_client)


# -- Codex re-review of #148 at eef782b: renewal independent of work duration; shutdown --

def test_p1_a_tick_longer_than_the_ttl_keeps_its_generation(db):
    svc = service(db, ttl=0.6, interval=0.2)
    original = svc._tick_actions

    def long_action(change_id=None):
        time.sleep(1.2)  # two TTLs of DAG work
        return original(change_id)

    svc._tick_actions = long_action
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in svc.dispatches] == [1]


def test_p1_other_work_longer_than_the_ttl_between_ticks_keeps_the_generation(db):
    svc = service(db, ttl=0.6, interval=0.2)
    svc.scheduled_reconcile_tick()
    time.sleep(1.3)  # sandbox cleanup, health checks, report ingestion ...
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in svc.dispatches] == [1, 1]


def test_p1_a_stalled_worker_stops_renewing_and_is_taken_over(db):
    a = service(db, ttl=0.6, interval=0.2)
    a.supervisor_heartbeat_stall_seconds = 0.5
    a.scheduled_reconcile_tick()
    b = service(db, ttl=0.6, interval=0.2)
    assert b.scheduled_reconcile_tick() == {"outcome": "LEASE_HELD"}
    time.sleep(1.4)  # no tick starts on `a`: stall (0.5) + TTL (0.6)
    assert b.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert a.scheduled_reconcile_tick() == {"outcome": "LEASE_LOST"}
    assert [f["generation"] for f in b.dispatches] == [2]
    freeze(b)


@pytest.mark.parametrize("stall", [0.1, 0, float("nan"), True])
def test_p1_stall_limit_must_exceed_the_interval(db, stall):
    svc = service(db, ttl=0.6, interval=0.2)
    svc.supervisor_heartbeat_stall_seconds = stall
    assert svc.scheduled_reconcile_tick()["code"] == "LEASE_HEARTBEAT_UNSAFE"


def test_p1_a_released_holder_never_reacquires_and_its_heartbeat_stops(db):
    svc = service(db, ttl=0.6, interval=0.2)
    svc.scheduled_reconcile_tick()
    holder = svc._supervisor_holder_state
    assert svc.release_supervisor_holder() is True
    holder.heartbeat_thread.join(2)
    assert not holder.heartbeat_thread.is_alive()
    assert svc.scheduled_reconcile_tick() == {"outcome": "LEASE_RELEASED"}
    assert svc.tick() == {"outcome": "LEASE_RELEASED", "launched": False}
    assert lease_row(db)["expires_at"] == 0 and len(svc.dispatches) == 1


def test_p1_shutdown_stops_the_worker_before_releasing(git_repo, tmp_path, monkeypatch):
    from app.config import Settings
    from tests.conftest import build_client
    from tests.pfs_test_helpers import cleanup_test_client
    monkeypatch.setenv("PROJECTFLOW_SUPERVISOR_STABLE_HOLDER", "1")
    root, _ = git_repo
    settings = Settings(root, "127.0.0.1", 8765, tmp_path / "sd.db", 30, configured_state_dir=tmp_path / "state")
    test_client = build_client(settings)
    try:
        app = test_client.app
        svc, worker = app.state.autonomous_execution_service, app.state.cleanup_worker
        order = []
        real_stop = worker.stop
        monkeypatch.setattr(worker, "stop", lambda: (order.append("worker_stopped"), real_stop()))
        monkeypatch.setattr(svc, "release_supervisor_holder", lambda *a, **k: order.append("released"))
        hook = next(h for h in app.router.on_shutdown if getattr(h, "__name__", "") ==
                    "_release_supervisor_holder_on_shutdown")
        hook()
        assert order == ["worker_stopped", "released"]
    finally:
        cleanup_test_client(test_client)


# -- Codex re-review of #148 at be88ab1 ------------------------------------------------------

def test_p1_heartbeat_survives_a_transient_database_error(db, monkeypatch):
    svc = service(db, ttl=0.6, interval=0.2)
    svc.scheduled_reconcile_tick()
    real_renew, failures = db.renew_lease, [2]

    def flaky(*args, **kwargs):
        if failures[0] > 0:
            failures[0] -= 1
            raise __import__("sqlite3").OperationalError("database is locked")
        return real_renew(*args, **kwargs)

    monkeypatch.setattr(db, "renew_lease", flaky)
    time.sleep(1.3)  # > 2 TTLs with no tick: only the heartbeat keeps the lease
    assert svc._supervisor_holder_state.heartbeat_thread.is_alive()
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in svc.dispatches] == [1, 1]
    freeze(svc)


def test_p1_a_dead_heartbeat_is_restarted_by_the_next_renewal(db):
    svc = service(db, ttl=0.6, interval=0.2)
    svc.scheduled_reconcile_tick()
    freeze(svc)  # the heartbeat thread is gone
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"  # renews in time and restarts it
    assert svc._supervisor_holder_state.heartbeat_thread.is_alive()
    time.sleep(1.3)
    assert svc.scheduled_reconcile_tick()["outcome"] == "TICKED"
    assert [f["generation"] for f in svc.dispatches] == [1, 1, 1]
    freeze(svc)


def test_p2_shutdown_timeout_stops_renewal_without_releasing(db):
    svc = service(db, ttl=0.6, interval=0.2)
    entered, release = threading.Event(), threading.Event()
    original = svc._tick_actions

    def blocking(change_id=None):
        entered.set()
        release.wait(5)
        return original(change_id)

    svc._tick_actions = blocking
    t = threading.Thread(target=svc.scheduled_reconcile_tick)
    t.start()
    assert entered.wait(5)
    assert svc.release_supervisor_holder(timeout=0.1) is False
    assert lease_row(db)["expires_at"] > time.time(), "not released under the running tick"
    time.sleep(1.0)  # > TTL: no heartbeat renewed it
    assert lease_row(db)["expires_at"] < time.time(), "the lease lapses after its TTL"
    release.set()
    t.join(5)
    assert svc.scheduled_reconcile_tick() == {"outcome": "LEASE_RELEASED"}


# -- Codex re-review of #148 at 4bedb41 ------------------------------------------------------

def test_p2_shutdown_before_the_first_tick_prevents_any_acquisition(db):
    svc = service(db)
    assert svc.release_supervisor_holder() is False  # nothing held yet
    assert svc.scheduled_reconcile_tick() == {"outcome": "LEASE_RELEASED"}
    assert svc.tick() == {"outcome": "LEASE_RELEASED", "launched": False}
    assert lease_row(db) is None and svc._supervisor_holder_state is None and svc.dispatches == []
