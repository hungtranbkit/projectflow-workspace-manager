"""D1 owner review of pf-fence-v2 (#143), task dt_481d24d20895487a. Folded into #143 by lane B
(dt_1d83d6820b11471b, 2026-12-15); three tests ported to #143's grace-aware API.

Three fail-closed guards on top of #143 (disposable SQLite under tmp_path):
1. A timed fence is never handed out while the takeover grace is below
   2*skew + send_budget (default 35 s): with G=0 a release lets D1 mint g+1
   immediately while the old holder's bound is still valid.
2. A timed fence is only handed out when its bound is durably recorded
   (fence_not_after >= expires_at). A lease that was live across the V45
   migration has fence_not_after NULL; after a release the grace would start
   from 0.
3. renew_lease works on a pre-V45 table (acquire already did).
"""
from __future__ import annotations

import sqlite3
import time

import pytest

from app.db import Database
from app.services.autonomous_execution_service import _SUPERVISOR_LEASE_OWNER

KEY = "projectflow-supervisor"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "pf.db")
    d.init()
    return d


# --- 1. v2 fence requires a matching takeover grace ---------------------------------

@pytest.mark.parametrize("grace", [0.0, 10.0, 34.9, float("nan"), float("inf"), True, "35"])
def test_v2_fence_refused_without_sufficient_grace(client, grace):
    service = client.app.state.autonomous_execution_service
    service.supervisor_fence_v2 = True
    service.supervisor_takeover_grace_seconds = grace
    assert service.db.acquire_lease_generation(KEY, "tick-1", 120) == 1
    token = _SUPERVISOR_LEASE_OWNER.set("tick-1")
    try:
        assert service.supervisor_fence() is None
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)


def test_v2_fence_issued_with_sufficient_grace_and_v1_unaffected(client):
    service = client.app.state.autonomous_execution_service
    assert service.db.acquire_lease_generation(KEY, "tick-1", 120) == 1
    token = _SUPERVISOR_LEASE_OWNER.set("tick-1")
    try:
        assert set(service.supervisor_fence()) == {"authority", "generation", "holder"}  # v1 default
        service.supervisor_fence_v2 = True
        service.supervisor_takeover_grace_seconds = 35.0
        fence = service.supervisor_fence()
        assert set(fence) == {"authority", "generation", "holder", "not_after"}
        # Ported to #143's API (lane B): the floor is derived from the receivers'
        # skew and send budget. A larger floor or a corrupt config is not "no floor".
        service.supervisor_receiver_skew_seconds = 6.0  # floor 37 s > grace 35 s
        assert service.supervisor_fence() is None
        service.supervisor_receiver_skew_seconds = float("nan")  # corrupt -> refused
        assert service.supervisor_fence() is None
        service.supervisor_receiver_skew_seconds = -1.0
        assert service.supervisor_fence() is None
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)


def test_g0_release_then_successor_is_exactly_what_guard_1_prevents(db):
    """Guard 1 on #143's API (ported by lane B): a timed fence needs an explicit
    grace >= the floor, and issuing it records that grace on the row, so a
    successor asking for G=0 right after a release is refused while the old
    holder's bound is still valid."""
    db.acquire_lease_generation(KEY, "old", 120)
    assert db.lease_fence(KEY, "old", with_not_after=True) is None  # no grace -> no timed fence
    old = db.lease_fence(KEY, "old", with_not_after=True, takeover_grace_seconds=35)
    assert old is not None and old["not_after"] > time.time() + 60
    assert db.release_lease(KEY, "old")
    assert db.acquire_lease_generation(KEY, "new", 120, takeover_grace_seconds=0) is None


# --- 2. timed fence only for a durably recorded bound -------------------------------

def test_lease_live_across_v45_migration_gets_no_timed_fence(tmp_path):
    path = tmp_path / "legacy.db"
    Database(path).init()
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE orchestration_leases DROP COLUMN fence_not_after")
        conn.execute("ALTER TABLE orchestration_leases DROP COLUMN fence_grace_seconds")  # #143's V45 adds both
        conn.execute("DELETE FROM schema_migrations WHERE version=45")
    pre = Database(path)
    assert pre.acquire_lease_generation(KEY, "a", 120) == 1  # V44 acquire (no bound column)
    db = Database(path)
    db.init()  # V45 applied while "a" is live: fence_not_after NULL
    assert db.lease_fence(KEY, "a") is not None  # v1 fence unaffected
    # Guard 2 on #143's API (ported by lane B): the timed fence records its bound
    # and grace durably on issue, inside BEGIN IMMEDIATE ...
    timed = db.lease_fence(KEY, "a", with_not_after=True, takeover_grace_seconds=35)
    assert timed is not None and timed["not_after"] > time.time() + 60
    recorded = db.one("SELECT fence_not_after b FROM orchestration_leases WHERE lease_key=?", (KEY,))["b"]
    assert recorded >= timed["not_after"]
    # ... so a release cannot shorten the successor's wait below that bound.
    assert db.release_lease(KEY, "a")
    assert db.acquire_lease_generation(KEY, "b", 120, takeover_grace_seconds=35) is None


@pytest.mark.parametrize("bound", [None, 0.0, "x"])
def test_unrecorded_or_corrupt_bound_gets_no_timed_fence(db, bound):
    db.acquire_lease_generation(KEY, "a", 120)
    db.execute("UPDATE orchestration_leases SET fence_not_after=? WHERE lease_key=?", (bound, KEY))
    assert db.lease_fence(KEY, "a", with_not_after=True) is None
    assert db.lease_fence(KEY, "a") is not None


def test_pre_v45_table_never_issues_timed_fence_and_renews(tmp_path):
    path = tmp_path / "pre45.db"
    Database(path).init()
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE orchestration_leases DROP COLUMN fence_not_after")
    db = Database(path)  # no init: the table stays pre-V45
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    assert db.lease_fence(KEY, "a", with_not_after=True) is None
    # --- 3. renew on a pre-V45 table no longer raises -------------------------------
    assert db.renew_lease(KEY, "a", 1, 120) is True
    assert db.lease_fence(KEY, "a")["generation"] == 1
