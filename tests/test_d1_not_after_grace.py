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
    timed = db.lease_fence(KEY, "a", with_not_after=True)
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
        # Owner guard (dt_481d24d20895487a): no timed fence without a matching grace.
        assert svc.supervisor_fence() is None
        svc.supervisor_takeover_grace_seconds = 35.0
        assert svc.supervisor_fence()["not_after"] == pytest.approx(row(db)["expires_at"])
        svc.supervisor_takeover_grace_seconds = 0.0
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)
    svc._release_supervisor_lease("owner-1")
    svc.supervisor_takeover_grace_seconds = 30.0
    assert svc._acquire_supervisor_lease("owner-2") is False  # inside the grace after release
