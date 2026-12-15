"""D1 (PR #137 §5.1): monotonic `orchestration_leases.fence_generation`.

Every test uses a disposable SQLite file under tmp_path; nothing touches a live
ProjectFlow DB. Concurrency uses independent `Database` objects (one
connection per call, as in production) on the same file.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
import time

import pytest

from app.db import Database

KEY = "projectflow-supervisor"


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "pf.db")
    d.init()
    return d


def _expire(db, key=KEY):
    db.execute("UPDATE orchestration_leases SET expires_at=? WHERE lease_key=?", (time.time() - 1, key))


def _gen(db, key=KEY):
    return db.one("SELECT fence_generation g FROM orchestration_leases WHERE lease_key=?", (key,))["g"]


# --- migration / restart -----------------------------------------------------

def test_fresh_schema_has_generation_column(db):
    cols = {r["name"] for r in db.all("PRAGMA table_info(orchestration_leases)")}
    assert "fence_generation" in cols
    assert db.one("SELECT 1 x FROM schema_migrations WHERE version=44")


def test_v43_database_migrates_without_losing_a_live_legacy_lease(tmp_path):
    path = tmp_path / "legacy.db"
    Database(path).init()
    # Rebuild the pre-V44 shape with a live lease held by a pre-upgrade process.
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE orchestration_leases DROP COLUMN fence_generation")
        conn.execute("DELETE FROM schema_migrations WHERE version=44")
        conn.execute("INSERT INTO orchestration_leases(lease_key,owner_id,expires_at) VALUES(?,?,?)",
                     (KEY, "old-owner", time.time() + 60))
    db = Database(path)
    db.init()  # applies V44 only
    assert _gen(db) == 0
    # The legacy holder keeps its lease (backwards compatible) ...
    assert db.acquire_lease(KEY, "old-owner", 60) is True
    assert db.acquire_lease(KEY, "new-owner", 60) is False
    # ... but generation 0 is never a fence.
    assert db.lease_fence(KEY, "old-owner") is None
    _expire(db)
    assert db.acquire_lease_generation(KEY, "new-owner", 60) == 1
    assert db.lease_fence(KEY, "new-owner") == {"authority": KEY, "generation": 1, "holder": "new-owner"}


def test_generation_survives_restart_and_keeps_increasing(tmp_path):
    path = tmp_path / "pf.db"
    first = Database(path)
    first.init()
    assert first.acquire_lease_generation(KEY, "a", 60) == 1
    assert first.release_lease(KEY, "a") is True
    restarted = Database(path)
    restarted.init()  # idempotent: no migration re-run, no reset
    assert restarted.acquire_lease_generation(KEY, "b", 60) == 2
    assert restarted.lease_fence(KEY, "b")["generation"] == 2


# --- acquisition / release / reacquire ----------------------------------------

def test_every_acquisition_increments_and_release_never_resets(db):
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    assert db.release_lease(KEY, "a") is True
    assert db.one("SELECT COUNT(*) c FROM orchestration_leases")["c"] == 1  # expired, not deleted
    assert db.acquire_lease_generation(KEY, "a", 60) == 2  # same owner reacquire = new generation
    _expire(db)
    assert db.acquire_lease_generation(KEY, "b", 60) == 3  # takeover after expiry
    assert db.release_lease(KEY, "b") is True
    assert db.release_lease(KEY, "b") is False  # nothing left to release
    assert db.acquire_lease_generation(KEY, "c", 60) == 4


def test_live_same_owner_acquire_is_the_old_noop(db):
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    before = db.one("SELECT expires_at FROM orchestration_leases")["expires_at"]
    assert db.acquire_lease_generation(KEY, "a", 600) == 1  # no new generation, no extension
    assert db.one("SELECT expires_at FROM orchestration_leases")["expires_at"] == before
    assert db.acquire_lease_generation(KEY, "b", 60) is None


def test_lease_keys_have_independent_generations(db):
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    assert db.acquire_lease_generation("change-dispatch:1", "a", 60) == 1
    _expire(db)
    assert db.acquire_lease_generation(KEY, "b", 60) == 2
    assert _gen(db, "change-dispatch:1") == 1


# --- stale holder ----------------------------------------------------------------

def test_stale_holder_cannot_renew_release_or_fence(db):
    g1 = db.acquire_lease_generation(KEY, "a", 60)
    _expire(db)
    g2 = db.acquire_lease_generation(KEY, "b", 60)
    assert (g1, g2) == (1, 2)
    assert db.renew_lease(KEY, "a", g1, 60) is False
    assert db.release_lease(KEY, "a") is False
    assert db.release_lease(KEY, "a", g1) is False
    assert db.lease_fence(KEY, "a") is None
    assert db.lease_fence(KEY, "b") == {"authority": KEY, "generation": 2, "holder": "b"}


def test_same_owner_with_old_generation_is_stale_after_reacquire(db):
    g1 = db.acquire_lease_generation(KEY, "a", 60)
    assert db.release_lease(KEY, "a", g1) is True
    g2 = db.acquire_lease_generation(KEY, "a", 60)
    assert g2 == g1 + 1
    assert db.renew_lease(KEY, "a", g1, 60) is False  # owner id alone is not enough
    assert db.release_lease(KEY, "a", g1) is False
    assert db.release_lease(KEY, "a", g2) is True


# --- renew vs new generation ------------------------------------------------------

def test_renew_extends_without_new_generation(db):
    g = db.acquire_lease_generation(KEY, "a", 5)
    before = db.one("SELECT expires_at FROM orchestration_leases")["expires_at"]
    assert db.renew_lease(KEY, "a", g, 120) is True
    row = db.one("SELECT expires_at,fence_generation FROM orchestration_leases")
    assert row["fence_generation"] == g and row["expires_at"] > before


def test_renew_after_expiry_fails_and_reacquire_mints_new_generation(db):
    g = db.acquire_lease_generation(KEY, "a", 60)
    _expire(db)
    assert db.renew_lease(KEY, "a", g, 60) is False
    assert db.lease_fence(KEY, "a") is None
    assert db.acquire_lease_generation(KEY, "a", 60) == g + 1


@pytest.mark.parametrize("ttl", [0, -1, float("inf"), float("nan"), True, "60"])
def test_invalid_ttl_never_acquires_or_renews(db, ttl):
    assert db.acquire_lease_generation(KEY, "a", ttl) is None
    g = db.acquire_lease_generation(KEY, "a", 60)
    assert db.renew_lease(KEY, "a", g, ttl) is False


@pytest.mark.parametrize("gen", [0, -1, True, "1", None])
def test_renew_rejects_non_generation(db, gen):
    db.acquire_lease_generation(KEY, "a", 60)
    assert db.renew_lease(KEY, "a", gen, 60) is False


# --- concurrency ----------------------------------------------------------------------

def test_concurrent_acquisition_has_one_winner_per_generation(tmp_path):
    path = tmp_path / "pf.db"
    Database(path).init()
    seen: list[int] = []
    for rnd in range(5):
        barrier = threading.Barrier(8)
        wins: list[tuple[str, int]] = []
        lock = threading.Lock()

        def contend(i):
            mine = Database(path)  # independent connection per "process"
            barrier.wait()
            g = mine.acquire_lease_generation(KEY, f"r{rnd}-w{i}", 60)
            if g is not None:
                with lock:
                    wins.append((f"r{rnd}-w{i}", g))

        threads = [threading.Thread(target=contend, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert len(wins) == 1, wins
        holder, g = wins[0]
        seen.append(g)
        assert Database(path).lease_fence(KEY, holder)["generation"] == g
        _expire(Database(path))
    assert seen == [1, 2, 3, 4, 5]


def test_concurrent_takeover_and_renew_cannot_both_hold(tmp_path):
    path = tmp_path / "pf.db"
    Database(path).init()
    g1 = Database(path).acquire_lease_generation(KEY, "a", 60)
    _expire(Database(path))
    barrier = threading.Barrier(2)
    out = {}

    def renew():
        barrier.wait()
        out["renew"] = Database(path).renew_lease(KEY, "a", g1, 60)

    def take():
        barrier.wait()
        out["take"] = Database(path).acquire_lease_generation(KEY, "b", 60)

    ts = [threading.Thread(target=renew), threading.Thread(target=take)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert out == {"renew": False, "take": 2}  # expired lease is never renewed


# --- fail closed --------------------------------------------------------------------

def test_lease_fence_fails_closed(db):
    assert db.lease_fence(KEY, None) is None
    assert db.lease_fence(KEY, "") is None
    assert db.lease_fence(KEY, "a") is None  # no row
    db.acquire_lease_generation(KEY, "a", 60)
    db.execute("UPDATE orchestration_leases SET fence_generation='x'")
    assert db.lease_fence(KEY, "a") is None
    assert db.acquire_lease_generation(KEY, "b", 60) is None  # corrupt counter is not guessed
    db.execute("DROP TABLE orchestration_leases")
    assert db.lease_fence(KEY, "a") is None


@pytest.mark.parametrize("expires_at", [float("inf"), None, "soon"])
def test_non_finite_expiry_is_neither_live_nor_taken_over(db, expires_at):
    db.acquire_lease_generation(KEY, "a", 60)
    with db.connect() as conn:
        conn.execute("CREATE TABLE t AS SELECT * FROM orchestration_leases")
        conn.execute("DROP TABLE orchestration_leases")
        conn.execute("CREATE TABLE orchestration_leases(lease_key TEXT PRIMARY KEY, owner_id TEXT, "
                     "expires_at REAL, updated_at TEXT, fence_generation INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO orchestration_leases SELECT lease_key,owner_id,?,updated_at,fence_generation FROM t",
                     (expires_at,))
    assert db.lease_fence(KEY, "a") is None
    assert db.acquire_lease_generation(KEY, "b", 60) is None
    assert db.acquire_lease_generation(KEY, "a", 60) is None


# --- supervisor wiring (provider only; nothing dispatches) ----------------------------

def test_supervisor_fence_only_inside_a_live_leased_tick(client):
    from app.services.autonomous_execution_service import _SUPERVISOR_LEASE_OWNER

    service = client.app.state.autonomous_execution_service
    assert service.supervisor_fence() is None  # manual / legacy caller
    assert service._acquire_supervisor_lease("tick-1") is True
    token = _SUPERVISOR_LEASE_OWNER.set("tick-1")
    try:
        fence = service.supervisor_fence()
        assert fence["authority"] == KEY and fence["holder"] == "tick-1" and fence["generation"] >= 1
        _expire(service.db)
        assert service.db.acquire_lease(KEY, "tick-2", 60) is True
        assert service.supervisor_fence() is None  # deposed holder
    finally:
        _SUPERVISOR_LEASE_OWNER.reset(token)


# --- D1 alone never enables a dispatch (needs D2 pf-fence-v1 AND #154 session-pin-v1) ---

def test_d1_fence_without_receiver_capabilities_sends_nothing(db, tmp_path):
    bridge_mod = pytest.importorskip("app.services.tmcp_dispatch_bridge")  # PR #138; skipped on main
    assert db.acquire_lease_generation(KEY, "tick-1", 60) == 1
    calls = []

    async def turn(args):
        calls.append(args)
        return {"status": "FAILED", "error": "must not be called"}

    for caps in [frozenset(), frozenset({bridge_mod.FENCE_CAPABILITY}), frozenset({bridge_mod.PIN_CAPABILITY})]:
        async def receiver_caps(caps=caps):
            return caps

        bridge = bridge_mod.TmcpDispatchBridge(
            bridge_mod.DispatchLedger(tmp_path / f"ledger-{len(caps)}-{sorted(caps)}.db"), turn, enabled=True,
            fence_authority=lambda: db.lease_fence(KEY, "tick-1"), receiver_capabilities=receiver_caps,
            lease_is_current=lambda: True)
        out = asyncio.run(bridge.dispatch(task_id=7, workspace_id=3, attempt=0, target="dell-linux/x",
                                          prompt="p", base_commit="a" * 40, branch="b", worktree="/w"))
        assert out == {"outcome": "BLOCKED", "code": "RECEIVER_FENCING_UNSUPPORTED"}
    # A deposed holder has no fence at all, whatever the receiver claims.
    _expire(db)
    db.acquire_lease_generation(KEY, "tick-2", 60)

    async def both():
        return bridge_mod.REQUIRED_RECEIVER_CAPABILITIES

    bridge = bridge_mod.TmcpDispatchBridge(
        bridge_mod.DispatchLedger(tmp_path / "ledger-deposed.db"), turn, enabled=True,
        fence_authority=lambda: db.lease_fence(KEY, "tick-1"), receiver_capabilities=both,
        lease_is_current=lambda: True)
    out = asyncio.run(bridge.dispatch(task_id=7, workspace_id=3, attempt=0, target="dell-linux/x",
                                      prompt="p", base_commit="a" * 40, branch="b", worktree="/w"))
    assert out == {"outcome": "BLOCKED", "code": "FENCE_AUTHORITY_UNAVAILABLE"}
    assert calls == []


# --- lane B review r1 (Codex, #140 P1/P2): generation-bound supervisor release, bounded TTL ---

def test_stale_tick_cannot_release_a_same_owner_successor_generation(client):
    """P1: the supervisor release is bound to the generation the tick acquired,
    so a stale tick never expires a successor lease, even under the same owner."""
    service = client.app.state.autonomous_execution_service
    assert service._acquire_supervisor_lease("tick-x") is True
    first = _gen(service.db)
    _expire(service.db)
    successor = service.db.acquire_lease_generation(KEY, "tick-x", 60)  # same owner, new generation
    assert successor == first + 1
    assert service._release_supervisor_lease("tick-x") is False  # stale tick holds `first`
    assert service.db.lease_fence(KEY, "tick-x")["generation"] == successor  # still live


def test_supervisor_release_still_expires_its_own_generation(client):
    service = client.app.state.autonomous_execution_service
    assert service._acquire_supervisor_lease("tick-y") is True
    assert service._release_supervisor_lease("tick-y") is True
    assert service.db.lease_fence(KEY, "tick-y") is None
    assert service._release_supervisor_lease("tick-y") is False  # nothing left to release


@pytest.mark.parametrize("ttl", [10**400, 10**10, float(10**12)])
def test_oversized_ttl_fails_closed_without_raising(db, ttl):
    """P2: an absurd TTL is refused (None/False), never an OverflowError."""
    assert db.acquire_lease_generation(KEY, "a", ttl) is None
    assert db.acquire_lease(KEY, "a", ttl) is False
    assert db.acquire_lease_generation(KEY, "a", 60) == 1
    assert db.renew_lease(KEY, "a", 1, ttl) is False
