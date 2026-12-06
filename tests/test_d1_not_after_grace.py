"""pf-fence-v2, D1 side (#172 review F3): not_after high-water + takeover grace.

The receiver (TMCP #173) refuses any claim that would not finish before
not_after - skew. D1 must therefore never mint generation g+1 before
max(expires_at, fence_not_after(g)) + G, with G >= 2*skew + send_budget, even
after a voluntary release. G = 0 keeps the V44 behaviour.
"""
from __future__ import annotations

import threading
import time

import pytest

from app.db import Database
from app.services.autonomous_execution_service import AutonomousExecutionService, _SUPERVISOR_LEASE_OWNER

KEY = "projectflow-supervisor"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "pf.db")
    d.init()
    return d


def row(db):
    with db.connect() as conn:
        return dict(conn.execute("SELECT owner_id,expires_at,fence_generation,fence_not_after "
                                 "FROM orchestration_leases WHERE lease_key=?", (KEY,)).fetchone())


def test_v45_column_and_default_fence_shape_unchanged(db):
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    r = row(db)
    assert r["fence_not_after"] == pytest.approx(r["expires_at"])
    assert db.lease_fence(KEY, "a") == {"authority": KEY, "generation": 1, "holder": "a"}  # v1 receivers
    timed = db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=35.0)
    assert timed["not_after"] == pytest.approx(r["expires_at"]) and set(timed) == {
        "authority", "generation", "holder", "not_after"}


def test_renew_raises_and_release_never_lowers_the_issued_bound(db):
    db.acquire_lease_generation(KEY, "a", 1)
    first = row(db)["fence_not_after"]
    assert db.renew_lease(KEY, "a", 1, 60)
    renewed = row(db)["fence_not_after"]
    assert renewed > first + 50
    assert db.release_lease(KEY, "a", 1)
    r = row(db)
    assert r["expires_at"] == 0 and r["fence_not_after"] == renewed


def test_grace_zero_keeps_v44_behaviour(db):
    db.acquire_lease_generation(KEY, "a", 60)
    db.release_lease(KEY, "a", 1)
    assert db.acquire_lease_generation(KEY, "b", 60) == 2  # immediate, as before


def test_release_then_takeover_waits_for_issued_bound_plus_grace(db):
    """The release hole: expires_at=0 must not let a successor in while the
    deposed holder's time-bounded fences are still valid at receivers."""
    db.acquire_lease_generation(KEY, "a", 0.4)
    db.release_lease(KEY, "a", 1)
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.4) is None
    assert row(db)["fence_generation"] == 1 and row(db)["owner_id"] == "a"
    time.sleep(0.45)  # past the issued bound, still inside the grace
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.4) is None
    time.sleep(0.45)
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.4) == 2
    r = row(db)
    assert r["owner_id"] == "b" and r["fence_not_after"] == pytest.approx(r["expires_at"])


def test_expiry_takeover_waits_for_the_grace(db):
    db.acquire_lease_generation(KEY, "a", 0.2)
    time.sleep(0.25)
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.5) is None
    time.sleep(0.5)
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.5) == 2
    assert db.lease_fence(KEY, "a") is None


def test_live_holder_reacquire_is_not_delayed_by_grace(db):
    assert db.acquire_lease_generation(KEY, "a", 60, takeover_grace_seconds=30) == 1
    assert db.acquire_lease_generation(KEY, "a", 60, takeover_grace_seconds=30) == 1


@pytest.mark.parametrize("grace", [-1, float("nan"), float("inf"), True, "5"])
def test_invalid_grace_fails_closed(db, grace):
    db.acquire_lease_generation(KEY, "a", 0.01)
    time.sleep(0.02)
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=grace) is None


def test_corrupt_issued_bound_refuses_takeover_with_grace(db):
    db.acquire_lease_generation(KEY, "a", 0.01)
    with db.connect() as conn:
        conn.execute("UPDATE orchestration_leases SET fence_not_after='later'")
    time.sleep(0.02)
    assert db.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.01) is None


def test_concurrent_takeover_after_grace_mints_exactly_one_generation(db, tmp_path):
    db.acquire_lease_generation(KEY, "a", 0.05)
    time.sleep(0.2)
    barrier, got = threading.Barrier(6), []

    def take(owner):
        handle = Database(tmp_path / "pf.db")  # a separate process's handle
        barrier.wait()
        got.append((owner, handle.acquire_lease_generation(KEY, owner, 60, takeover_grace_seconds=0.1)))

    threads = [threading.Thread(target=take, args=(f"o{i}",)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    winners = [g for _, g in got if g is not None]
    assert winners == [2] and row(db)["fence_generation"] == 2


def test_bound_survives_restart(db, tmp_path):
    db.acquire_lease_generation(KEY, "a", 60)
    db.release_lease(KEY, "a", 1)
    again = Database(tmp_path / "pf.db")
    again.init()
    assert again.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.1) is None


def test_supervisor_fence_v2_and_grace_are_opt_in(db):
    svc = object.__new__(AutonomousExecutionService)
    svc.db = db
    svc._supervisor_lease_seconds = 60
    assert svc._acquire_supervisor_lease("owner-1")
    token = _SUPERVISOR_LEASE_OWNER.set("owner-1")
    try:
        assert "not_after" not in svc.supervisor_fence()  # default: v1 shape
        svc.supervisor_fence_v2 = True
        svc.supervisor_takeover_grace_seconds = 35.0
        assert svc.supervisor_fence()["not_after"] == pytest.approx(row(db)["expires_at"])
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)
    svc._release_supervisor_lease("owner-1")
    svc.supervisor_takeover_grace_seconds = 30.0
    assert svc._acquire_supervisor_lease("owner-2") is False  # inside the grace after release


# -- Codex review of #143 at 65711f6 -----------------------------------------------

def _v44_table(db):
    """Recreate the pre-V45 layout (no fence_not_after / fence_grace_seconds)."""
    with db.connect() as conn:
        conn.execute("DROP TABLE orchestration_leases")
        conn.execute("CREATE TABLE orchestration_leases(lease_key TEXT PRIMARY KEY, owner_id TEXT, "
                     "expires_at REAL, updated_at TEXT, fence_generation INTEGER NOT NULL DEFAULT 0)")


def test_p2_renew_on_a_pre_v45_table_keeps_v44_behaviour(db):
    _v44_table(db)
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    assert db.renew_lease(KEY, "a", 1, 120) is True
    assert db.renew_lease(KEY, "b", 1, 120) is False


def test_p2_timed_fence_is_never_issued_on_a_pre_v45_table(db):
    _v44_table(db)
    db.acquire_lease_generation(KEY, "a", 60)
    assert db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=60) is None
    assert db.lease_fence(KEY, "a") == {"authority": KEY, "generation": 1, "holder": "a"}


@pytest.mark.parametrize("grace", [None, 0, 0.0, 10.0, 34.9, float("nan"), True])
def test_p1_timed_fence_requires_an_adequate_takeover_grace(db, grace):
    db.acquire_lease_generation(KEY, "a", 60)
    kwargs = {} if grace is None else {"takeover_grace_seconds": grace}
    assert db.lease_fence(KEY, "a", with_not_after=True, **kwargs) is None


def test_p1_issuing_a_timed_fence_records_the_grace_durably(db):
    db.acquire_lease_generation(KEY, "a", 60)
    fence = db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=40.0)
    assert fence is not None and fence["not_after"] == pytest.approx(row(db)["expires_at"])
    with db.connect() as conn:
        stored = conn.execute("SELECT fence_grace_seconds FROM orchestration_leases").fetchone()[0]
    assert stored == 40.0
    db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=35.0)
    with db.connect() as conn:
        assert conn.execute("SELECT fence_grace_seconds FROM orchestration_leases").fetchone()[0] == 40.0


def test_p1_recorded_grace_binds_every_process_even_one_configured_with_zero(db, tmp_path):
    """Process A issued timed fences with G; process B (grace 0, or v2 off) shares
    the database. B must still wait max(expires_at, not_after) + G after A releases."""
    db.acquire_lease_generation(KEY, "a", 0.3)
    assert db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=0.5,
                          min_takeover_grace_seconds=0.1) is not None
    db.release_lease(KEY, "a", 1)
    other = Database(tmp_path / "pf.db")
    assert other.acquire_lease_generation(KEY, "b", 60) is None
    assert other.acquire_lease_generation(KEY, "b", 60, takeover_grace_seconds=0.0) is None
    time.sleep(0.35)  # past the issued bound, inside the recorded grace
    assert other.acquire_lease_generation(KEY, "b", 60) is None
    time.sleep(0.55)
    assert other.acquire_lease_generation(KEY, "b", 60) == 2


def test_p1_supervisor_v2_without_grace_fails_closed(db):
    svc = object.__new__(AutonomousExecutionService)
    svc.db = db
    svc._supervisor_lease_seconds = 60
    assert svc._acquire_supervisor_lease("owner-1")
    token = _SUPERVISOR_LEASE_OWNER.set("owner-1")
    try:
        svc.supervisor_fence_v2 = True
        svc.supervisor_takeover_grace_seconds = 0.0
        assert svc.supervisor_fence() is None  # no timed fence without a grace
        svc.supervisor_takeover_grace_seconds = 35.0
        assert svc.supervisor_fence()["not_after"] == pytest.approx(row(db)["expires_at"])
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)


def test_p1_minimum_grace_follows_the_receiver_skew_and_budget(db):
    svc = object.__new__(AutonomousExecutionService)
    svc.db = db
    svc._supervisor_lease_seconds = 60
    assert svc._acquire_supervisor_lease("owner-1")
    token = _SUPERVISOR_LEASE_OWNER.set("owner-1")
    try:
        svc.supervisor_fence_v2 = True
        svc.supervisor_receiver_skew_seconds, svc.supervisor_receiver_send_budget_seconds = 10.0, 30.0
        svc.supervisor_takeover_grace_seconds = 35.0
        assert svc.supervisor_fence() is None  # 35 < 2*10 + 30
        svc.supervisor_takeover_grace_seconds = 50.0
        assert svc.supervisor_fence() is not None
        svc.supervisor_receiver_skew_seconds = float("nan")
        assert svc.supervisor_fence() is None  # corrupt config fails closed
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)


def test_p2_recorded_grace_is_reset_for_the_successor_generation(db, tmp_path):
    """Codex re-review of #143 at f7766cf: the recorded grace binds the takeover
    of the generation that issued timed fences, then is cleared, so a later
    generation that never issues one (or v2 off) is not throttled forever."""
    db.acquire_lease_generation(KEY, "a", 0.2)
    assert db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=0.3,
                          min_takeover_grace_seconds=0.1) is not None
    db.release_lease(KEY, "a", 1)
    assert db.acquire_lease_generation(KEY, "b", 60) is None  # enforced for the outgoing generation
    time.sleep(0.55)
    assert db.acquire_lease_generation(KEY, "b", 0.2) == 2
    with db.connect() as conn:
        assert conn.execute("SELECT fence_grace_seconds FROM orchestration_leases").fetchone()[0] is None
    db.release_lease(KEY, "b", 2)
    assert db.acquire_lease_generation(KEY, "c", 60) == 3  # b never issued a timed fence: no grace


def test_owner_guard_2_lease_live_across_v45_migration_records_its_bound_on_issue(tmp_path):
    """Reconciles #145 guard 2 (owner review at 65711f6) with #143: a lease
    live across the V45 migration has fence_not_after NULL. #143 issues a timed
    fence only inside BEGIN IMMEDIATE that first records the bound (and the
    grace), so a release cannot shorten the successor's wait below it."""
    import sqlite3
    path = tmp_path / "legacy.db"
    Database(path).init()
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE orchestration_leases DROP COLUMN fence_grace_seconds")
        conn.execute("ALTER TABLE orchestration_leases DROP COLUMN fence_not_after")
        conn.execute("DELETE FROM schema_migrations WHERE version=45")
    pre = Database(path)
    assert pre.acquire_lease_generation(KEY, "a", 120) == 1  # V44 acquire
    assert pre.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=35) is None  # pre-V45
    db = Database(path)
    db.init()  # V45 applied while "a" is live
    with db.connect() as conn:
        assert conn.execute("SELECT fence_not_after FROM orchestration_leases").fetchone()[0] is None
    assert db.lease_fence(KEY, "a") is not None  # v1 unaffected
    timed = db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=35)
    assert timed is not None and timed["not_after"] > time.time() + 60
    with db.connect() as conn:
        recorded = conn.execute("SELECT fence_not_after, fence_grace_seconds FROM orchestration_leases").fetchone()
    assert recorded[0] >= timed["not_after"] and recorded[1] == 35
    assert db.release_lease(KEY, "a")
    assert db.acquire_lease_generation(KEY, "b", 120) is None  # recorded bound + grace bind the successor
