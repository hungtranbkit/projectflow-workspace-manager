"""Parallel Multi-Agent Execution & Integration Waves (Phase E13).

Reuses AutonomousExecutionService.evaluate_task()/list_auto_ready_tasks()/
launch_reserved() (E8, the ONE Supervisor launch path -- add_task_workspace
+ _start_builder_session, unchanged), WorktreeManager (E8.5, real isolated
worktrees), E9's review/fix, E10's IntegrationService.integrate_task()
(unchanged, called once per sibling), and the app.launchers.AgentLauncher
fake-bash-launcher trick E8's own test suite already established for real
(non-Claude) subprocess/session proof -- E13 needs no LLM calls for its
scheduler mechanics, so "real" here means real git/subprocess/session/DB
evidence, never fake stand-ins for those."""
from __future__ import annotations
import json
import subprocess
import threading
import time
import os
import sys

import pytest

from tests.test_autonomous_execution import register, new_change, materialize_task, tid_seq
from tests.pfs_test_helpers import install_fake_agent_launchers


def _db(client):
    return client.app.state.db


def _pss(client):
    return client.app.state.parallel_safety_service


def _ews(client):
    return client.app.state.execution_wave_service


def git_show(repo_path, ref, file_path):
    r = subprocess.run(["git", "show", f"{ref}:{file_path}"], cwd=repo_path, capture_output=True, text=True, check=True)
    return r.stdout


def enable_parallel(repo, max_concurrent=2, enabled=True, provider_caps=None, repository_serial=False,
                     parallel_test_safe=None):
    provider_caps = provider_caps or {}
    providers_yaml = ""
    if provider_caps:
        providers_yaml = "  providers:\n" + "".join(
            f"    {name}:\n      max_concurrent_sessions: {cap}\n" for name, cap in provider_caps.items())
    test_safe_line = f"\n    parallel_test_safe: {str(parallel_test_safe).lower()}" if parallel_test_safe is not None else ""
    (repo / "PROJECT.yaml").write_text(
        "schema_version: 1\nproject: {code: demo}\nsource: {root: .}\n"
        "commands:\n  preflight: {command: 'true'}\n  test: {command: 'true'}\n"
        "ci: {required: [preflight, test]}\n"
        "engineering:\n  autonomous_execution:\n"
        f"    enabled: true\n    max_concurrent_builders: {max_concurrent}\n    auto_start_ready_tasks: true\n"
        "  parallel_execution:\n"
        f"    enabled: {str(enabled).lower()}\n    repository_serial: {str(repository_serial).lower()}{test_safe_line}\n"
        + providers_yaml)
    subprocess.run(["git", "add", "PROJECT.yaml"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "enable parallel execution"], cwd=repo, check=True, capture_output=True)


def fake_launcher(client, name="claude"):
    """The exact real-subprocess/pty trick E8's own test suite already
    established (a real `bash -c 'echo READY; cat'` process, never a
    real Claude/Codex call) -- reused here, unchanged, to prove real
    overlapping session lifetimes (E13.42) without needing real
    external-provider concurrency."""
    install_fake_agent_launchers(client.app.state.agent_sessions)


def stop_session_and_wait(client, session_id, timeout=15.0):
    """AgentSessionManager.stop() only sends SIGTERM; the session row
    leaves the live statuses once the PTY reader observes the exit.
    Waits (bounded) for that real completion -- never edits the row."""
    client.app.state.agent_sessions.stop(session_id)
    deadline = time.time() + timeout
    status = None
    while time.time() < deadline:
        status = _db(client).one("SELECT status FROM agent_sessions WHERE id=?", (session_id,))["status"]
        if status not in ("STARTING", "RUNNING", "WAITING_FOR_INPUT"):
            return status
        time.sleep(0.1)
    raise AssertionError(f"session {session_id} still {status} after stop()")


def new_plan_task(client, cid, key, title, scope_hints, depends_on_keys=None, resources=None):
    """All Tasks for the SAME Change share one Plan -- both because
    materialize_task()'s own dependency-wiring looks up sibling
    plan_items by (plan_id, item_key), and because plans.(change_id,
    revision) is UNIQUE (a second bare materialize_task() call for the
    same Change would collide on revision=1). Looked up per-DB (never a
    module-level cache -- each test gets a fresh DB where change ids
    restart at 1, so a Python-level cid->plan_id cache would leak
    between tests).

    A bare plan-item label such as "A" is not a task title under the V2
    task contract (TaskDispatchGate refuses a title with no meaningful
    words as NOT_TASK_SPECIFIC), so such a label is expanded to
    "Plan task <label>" before the compliant Task row is inserted."""
    if not any(len(word) > 2 for word in title.split()):
        title = f"Plan task {title}"
    existing = _db(client).one("SELECT id FROM plans WHERE change_id=? ORDER BY id DESC LIMIT 1", (cid,))
    plan_id = existing["id"] if existing else None
    tid, plan_id = materialize_task(client, cid, key=key, title=title, scope_hints=scope_hints,
                                      depends_on_keys=depends_on_keys, plan_id=plan_id)
    if resources:
        db = _db(client)
        pi = db.one("SELECT id FROM plan_items WHERE plan_id=? AND item_key=?", (plan_id, key))
        db.execute("UPDATE plan_items SET exclusive_resources=? WHERE id=?", (json.dumps(resources), pi["id"]))
    return tid, plan_id


# ================================================================ E13.1-5/E13.54: ParallelSafetyService

def test_disjoint_scope_is_parallel_safe(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Safe pair change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Backend change", ["backend.py", "test_backend.py"])
    b, _ = new_plan_task(client, cid, "B", "Frontend change", ["frontend.py", "test_frontend.py"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_SAFE", result


def test_same_file_scope_is_parallel_conflict(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Conflict pair change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Change shared", ["shared.py"])
    b, _ = new_plan_task(client, cid, "B", "Also change shared", ["shared.py"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_CONFLICT" and "SCOPE_OVERLAP" in result["reasons"]


def test_direct_dependency_is_parallel_dependency(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Dep pair change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "First", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "Second", ["b.py"], depends_on_keys=["A"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_DEPENDENCY"


def test_transitive_dependency_is_parallel_dependency(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Transitive dep change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "First", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "Second", ["b.py"], depends_on_keys=["A"])
    c, _ = new_plan_task(client, cid, "C", "Third", ["c.py"], depends_on_keys=["B"])
    result = _pss(client).evaluate_pair(a, c)
    assert result["result"] == "PARALLEL_DEPENDENCY"


def test_both_touch_migration_is_conflict(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Migration change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Migrate 1", ["migrations/0001_a.sql"])
    b, _ = new_plan_task(client, cid, "B", "Migrate 2", ["migrations/0002_b.sql"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_CONFLICT" and "MIGRATION_CONFLICT" in result["reasons"]


def test_both_touch_manifest_is_conflict(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Manifest change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Add dep 1", ["src/x.py", "requirements.txt"])
    b, _ = new_plan_task(client, cid, "B", "Add dep 2", ["src/y.py", "requirements.txt"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_CONFLICT" and "MANIFEST_CONFLICT" in result["reasons"]


def test_both_touch_global_config_is_conflict(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Config change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Config 1", ["PROJECT.yaml"])
    b, _ = new_plan_task(client, cid, "B", "Config 2", ["PROJECT.yaml"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_CONFLICT"


def test_exclusive_resource_overlap_is_conflict(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Resource change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Uses port", ["a.py"], resources=["port:8080"])
    b, _ = new_plan_task(client, cid, "B", "Also uses port", ["b.py"], resources=["port:8080"])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_CONFLICT" and "EXCLUSIVE_RESOURCE_CONFLICT" in result["reasons"]
    assert "port:8080" in result["shared_resources"]


def test_weak_scope_is_parallel_unknown(client, git_repo):
    """E13.5's own example: broad/unspecified scope must never be
    guessed safe."""
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Unknown pair change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Implement backend changes", [])
    b, _ = new_plan_task(client, cid, "B", "Improve order processing", [])
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_UNKNOWN"


def test_repository_serial_policy_forces_conflict(client, git_repo):
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2, repository_serial=True)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Serial repo change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Backend", ["backend.py"])
    b, _ = new_plan_task(client, cid, "B", "Frontend", ["frontend.py"])
    # Give both a real managed worktree so _repo_for_task can resolve a
    # repository_id (evaluate_pair reads it from agent_workspaces).
    _select_workspace(client, a, rid)
    _select_workspace(client, b, rid)
    result = _pss(client).evaluate_pair(a, b)
    assert result["result"] == "PARALLEL_CONFLICT" and "REPOSITORY_SERIAL_EXECUTION" in result["reasons"]


def _select_workspace(client, tid, rid, agent="claude"):
    client.post(f"/api/tasks/{tid}/select")
    client.post(f"/api/tasks/{tid}/workspaces",
                data={"repository_id": rid, "agent": agent, "role": "BUILDER", "base_branch": "main", "sandbox_profile": "NONE"})
    return [w for w in client.get(f"/api/tasks/{tid}").json()["workspaces"] if w["agent"] == agent][-1]


# ================================================================ E13.6/35/54: wave planning

def test_candidate_set_selects_disjoint_deferred_conflicting(client, git_repo):
    root, repo = git_repo
    rid = register(client, repo, "demo")
    cid = new_change(client, "Set change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "B", ["b.py"])
    c, _ = new_plan_task(client, cid, "C", "C conflicts with A", ["a.py"])
    result = _pss(client).evaluate_candidate_set([a, b, c])
    assert result["selected"] == [a, b]
    assert any(d["task_id"] == c and d["reason"] == "PARALLEL_CONFLICT" for d in result["deferred"])


def test_plan_disabled_selects_at_most_one_legacy_behavior(client, git_repo):
    """E13.8/E13.9: parallel_execution.enabled absent/false -> AT MOST
    ONE Task selected, matching AutonomousExecutionService.run_change()'s
    own pre-E13 outcome exactly -- zero behavior change for a Project
    with no new config."""
    root, repo = git_repo
    from tests.test_autonomous_execution import enable_autonomous
    enable_autonomous(repo, max_concurrent=5)  # even a HIGH legacy cap
    rid = register(client, repo, "demo")
    cid = new_change(client, "Legacy change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "B", ["b.py"])
    plan = _ews(client).plan_execution_wave(cid)
    assert plan["parallel_enabled"] is False
    assert len(plan["selected"]) == 1
    legacy = client.app.state.autonomous_execution_service.list_auto_ready_tasks(cid)
    assert plan["selected"][0]["task_id"] == legacy[0]["task_id"]


def test_plan_enabled_selects_one_task_per_change_parallel_across_changes(client, git_repo):
    """ORCH-STD SPEC: at most one active coding session per Change, and
    only the next eligible DAG Task may launch -- even with parallel
    execution enabled and a genuinely PARALLEL_SAFE pair. Parallelism
    is across DIFFERENT Changes only."""
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Parallel change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "B", ["b.py"])
    other_cid = new_change(client, "Independent change", project_id=rid)
    c, _ = new_plan_task(client, other_cid, "C", "C", ["c.py"])
    assert _pss(client).evaluate_pair(a, b)["result"] == "PARALLEL_SAFE"  # safety is not the limiter

    plan = _ews(client).plan_execution_wave(cid)
    assert plan["parallel_enabled"] is True
    assert [s["task_id"] for s in plan["selected"]] == [a]
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in plan["deferred"], plan

    # While A's session is live, nothing in its Change is selected ...
    fake_launcher(client, "codex")
    run = _ews(client).run_execution_wave(cid)
    assert [l["task_id"] for l in run["launched"]] == [a], run
    while_live = _ews(client).plan_execution_wave(cid)
    assert while_live["selected"] == [], while_live
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in while_live["deferred"], while_live
    assert any(d["task_id"] == a and d["reason"] == "ALREADY_RUNNING" for d in while_live["deferred"]), while_live
    # ... while a DIFFERENT Change may still launch alongside it.
    other = _ews(client).run_execution_wave(other_cid)
    assert [l["task_id"] for l in other["launched"]] == [c], other
    live = _db(client).all("SELECT task_id FROM agent_sessions WHERE status IN ('STARTING','RUNNING','WAITING_FOR_INPUT')")
    assert sorted(r["task_id"] for r in live) == sorted([a, c])


def test_plan_dependency_defers_with_waiting_dependency(client, git_repo):
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Dep change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "B", ["b.py"], depends_on_keys=["A"])
    plan = _ews(client).plan_execution_wave(cid)
    selected_ids = {s["task_id"] for s in plan["selected"]}
    assert selected_ids == {a}
    assert any(d["task_id"] == b and d["reason"] == "WAITING_DEPENDENCY" for d in plan["deferred"])


def test_plan_unknown_scope_serializes_to_one(client, git_repo):
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Unknown scope change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Implement backend changes", [])
    b, _ = new_plan_task(client, cid, "B", "Improve order processing", [])
    plan = _ews(client).plan_execution_wave(cid)
    assert len(plan["selected"]) == 1
    assert any(d["reason"] == "PARALLEL_UNKNOWN" for d in plan["deferred"])


@pytest.mark.parametrize("max_concurrent", [1, 4])
def test_change_single_executor_cap_independent_of_project_capacity(client, git_repo, max_concurrent):
    """The per-Change cap is 1 whatever max_concurrent_builders says
    (ORCH-STD SPEC line 23): a higher project capacity never lets a
    second Task of the SAME Change be selected, and the deferral is the
    explicit CHANGE_SINGLE_EXECUTOR reason (which replaced
    PROJECT_CAPACITY_REACHED)."""
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=max_concurrent)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Capacity change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "B", ["b.py"])
    c, _ = new_plan_task(client, cid, "C", "C", ["c.py"])
    plan = _ews(client).plan_execution_wave(cid)
    assert [s["task_id"] for s in plan["selected"]] == [a]
    assert [d for d in plan["deferred"] if d["reason"] == "CHANGE_SINGLE_EXECUTOR"] == [
        {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"}, {"task_id": c, "reason": "CHANGE_SINGLE_EXECUTOR"}]
    assert not any(d["reason"] == "PROJECT_CAPACITY_REACHED" for d in plan["deferred"])


def test_provider_capacity_limits_selection(client, git_repo):
    root, repo = git_repo
    # settings.agents defaults to ("codex","claude",...) -- _default_provider()
    # picks the first LAUNCHABLE one, so "codex" is what evaluate_task()
    # actually assigns here.
    enable_parallel(repo, max_concurrent=4, provider_caps={"codex": 1})
    rid = register(client, repo, "demo")
    cid = new_change(client, "Provider capacity change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    b, _ = new_plan_task(client, cid, "B", "B", ["b.py"])
    other_cid = new_change(client, "Second provider capacity change", project_id=rid)
    c, _ = new_plan_task(client, other_cid, "C", "C", ["c.py"])

    # Inside one Change the single-executor cap is applied first, so B is
    # deferred for that reason, never for provider capacity.
    plan = _ews(client).plan_execution_wave(cid)
    assert [s["task_id"] for s in plan["selected"]] == [a]
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in plan["deferred"], plan
    assert not any(d["reason"] == "PROVIDER_CAPACITY_REACHED" for d in plan["deferred"])

    # Provider capacity is system-wide: once A holds the only codex slot,
    # a DIFFERENT Change (which has no live session of its own) is
    # deferred on PROVIDER_CAPACITY_REACHED.
    fake_launcher(client, "codex")
    run = _ews(client).run_execution_wave(cid)
    assert [l["task_id"] for l in run["launched"]] == [a], run
    other_plan = _ews(client).plan_execution_wave(other_cid)
    assert other_plan["selected"] == [], other_plan
    assert {"task_id": c, "reason": "PROVIDER_CAPACITY_REACHED", "provider": "codex"} in other_plan["deferred"], other_plan
    assert not any(d["reason"] == "CHANGE_SINGLE_EXECUTOR" for d in other_plan["deferred"])

    # Freeing the slot lets the other Change proceed.
    stop_session_and_wait(client, run["launched"][0]["session_id"])
    assert [s["task_id"] for s in _ews(client).plan_execution_wave(other_cid)["selected"]] == [c]


# ================================================================ E13.14/15/49/54: reservation & double-tick

def test_reservation_released_on_launch_failure(client, git_repo):
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Fail launch change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])

    def boom(ws):
        raise RuntimeError("simulated launch failure")
    client.app.state.autonomous_execution_service._start_builder_session = boom
    run = _ews(client).run_execution_wave(cid)
    assert run["outcome"] == "NO_TASKS_LAUNCHED"
    assert not _db(client).one("SELECT * FROM task_reservations WHERE task_id=?", (a,))
    wt = _db(client).one("SELECT * FROM execution_wave_tasks WHERE task_id=?", (a,))
    assert wt["reservation_state"] == "FAILED"


def test_double_tick_never_launches_same_task_twice(client, git_repo):
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Double tick change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A", ["a.py"])
    fake_launcher(client, "claude")

    results = []
    errors = []

    def run():
        try:
            results.append(_ews(client).run_execution_wave(cid))
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=run)
    t2 = threading.Thread(target=run)
    t1.start(); t2.start()
    t1.join(timeout=15); t2.join(timeout=15)
    assert not errors, errors

    sessions = _db(client).all("SELECT * FROM agent_sessions WHERE task_id=?", (a,))
    assert len(sessions) == 1, f"Task launched {len(sessions)} times, expected exactly once"
    launched_total = sum(len(r["launched"]) for r in results)
    assert launched_total == 1


# ================================================================ E13.52/54: failure isolation

def test_sibling_failure_does_not_stop_safe_sibling(client, git_repo):
    """E13.52 failure isolation under ORCH-STD's one-executor-per-Change
    rule: a failed launch in one Change neither blocks a DIFFERENT
    Change's Task from launching, nor leaves its own Change holding a
    phantom executor slot -- the same next DAG Task is simply retried
    by the next wave, and its own later sibling keeps waiting with an
    explicit reason (never launched out of DAG order)."""
    root, repo = git_repo
    enable_parallel(repo, max_concurrent=2)
    rid = register(client, repo, "demo")
    cid = new_change(client, "Failure isolation change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "A fails", ["a.py"])
    a2, _ = new_plan_task(client, cid, "A2", "A2 waits its turn", ["a2.py"])
    other_cid = new_change(client, "Safe sibling change", project_id=rid)
    b, _ = new_plan_task(client, other_cid, "B", "B succeeds", ["b.py"])

    real_start = client.app.state.autonomous_execution_service._start_builder_session
    calls = {"n": 0}

    def flaky(ws):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("Builder A failed to start")
        return real_start(ws)

    fake_launcher(client, "claude")
    client.app.state.autonomous_execution_service._start_builder_session = flaky
    failed = _ews(client).run_execution_wave(cid)
    assert failed["outcome"] == "NO_TASKS_LAUNCHED", failed
    assert {"task_id": a2, "reason": "CHANGE_SINGLE_EXECUTOR"} in failed["deferred"], failed
    failed_wave = _ews(client).get_wave(failed["wave_id"])
    assert failed_wave["status"] == "FAILED"
    assert {t["task_id"]: t["reservation_state"] for t in failed_wave["tasks"]} == {a: "FAILED"}
    assert not _db(client).one("SELECT * FROM task_reservations WHERE task_id=?", (a,))

    # The safe sibling (its own Change) launches regardless of A's failure.
    ok = _ews(client).run_execution_wave(other_cid)
    assert ok["outcome"] == "LAUNCHED", ok
    ok_wave = _ews(client).get_wave(ok["wave_id"])
    assert ok_wave["status"] == "RUNNING"
    assert {t["task_id"]: t["reservation_state"] for t in ok_wave["tasks"]} == {b: "LAUNCHED"}

    # A's Change holds no executor after the failure: the next wave retries
    # the same next DAG Task (A), concurrently with B's other Change; A2 waits.
    retry = _ews(client).run_execution_wave(cid)
    assert [l["task_id"] for l in retry["launched"]] == [a], retry
    assert {"task_id": a2, "reason": "CHANGE_SINGLE_EXECUTOR"} in retry["deferred"], retry
    live = _db(client).all("SELECT task_id FROM agent_sessions WHERE status IN ('STARTING','RUNNING','WAITING_FOR_INPUT')")
    assert sorted(r["task_id"] for r in live) == sorted([a, b])


# ================================================================ E13.41/42: real parallel-safe fixture (primary proof)

def test_real_two_task_wave_parallel_safe_full_closed_loop(client, git_repo):
    """The primary E13 closed-loop proof, under ORCH-STD's one-executor-
    per-Change rule (SPEC line 23): a disposable repo with two genuinely
    independent files, one Change with two independent Plan Tasks
    (disjoint scope_hints, no dependency, ParallelSafety(A,B) ==
    PARALLEL_SAFE). Even so, wave 1 launches ONLY the next DAG Task (A)
    through the real Supervisor path and defers B with
    CHANGE_SINGLE_EXECUTOR; A's real (simulated) work is confined to its
    own isolated worktree, real pytest passes there, the canonical
    checkout is never touched, CODE_CHANGE/Review exist, and A
    integrates. Only after A's session ends does wave 2 launch B -- cut
    from the NEW canonical head, so it already carries A's fix -- and B
    integrates cleanly too (no sibling staleness is possible any more).
    The final canonical HEAD contains both fixes."""
    root, repo = git_repo
    (repo / "backend.py").write_text("def backend_value():\n    return 0  # BUG: should be 42\n")
    (repo / "test_backend.py").write_text("from backend import backend_value\n\n\ndef test_backend_value():\n    assert backend_value() == 42\n")
    (repo / "frontend.py").write_text("def frontend_label():\n    return 'wrong'  # BUG: should be 'ready'\n")
    (repo / "test_frontend.py").write_text("from frontend import frontend_label\n\n\ndef test_frontend_label():\n    assert frontend_label() == 'ready'\n")
    subprocess.run(["git", "add", "backend.py", "test_backend.py", "frontend.py", "test_frontend.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "buggy backend+frontend"], cwd=repo, check=True, capture_output=True)
    enable_parallel(repo, max_concurrent=2, provider_caps={"codex": 2})

    rid = register(client, repo, "demo")
    cid = new_change(client, "Fix backend and frontend bugs", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Fix backend_value", ["backend.py", "test_backend.py"])
    b, _ = new_plan_task(client, cid, "B", "Fix frontend_label", ["frontend.py", "test_frontend.py"])

    safety = _pss(client).evaluate_pair(a, b)
    assert safety["result"] == "PARALLEL_SAFE", safety

    fake_launcher(client, "codex")
    canonical_head_before = client.app.state.git.head(str(repo))
    db = _db(client)
    live_sql = ("SELECT s.* FROM agent_sessions s JOIN tasks t ON t.id=s.task_id WHERE t.change_id=? "
                "AND s.status IN ('STARTING','RUNNING','WAITING_FOR_INPUT')")

    # ---- Wave 1: only A.
    run1 = _ews(client).run_execution_wave(cid)
    assert run1["outcome"] == "LAUNCHED", run1
    assert [l["task_id"] for l in run1["launched"]] == [a], run1
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in run1["deferred"], run1
    wave1_id = run1["wave_id"]
    session_a = db.one("SELECT * FROM agent_sessions WHERE id=?", (run1["launched"][0]["session_id"],))
    assert session_a["pid"] and session_a["status"] in ("STARTING", "RUNNING", "WAITING_FOR_INPUT"), session_a
    assert [s["id"] for s in db.all(live_sql, (cid,))] == [session_a["id"]]  # exactly one executor for the Change
    ws_a = db.one("SELECT * FROM agent_workspaces WHERE id=?", (run1["launched"][0]["workspace_id"],))
    assert ws_a["base_commit"] == canonical_head_before

    wt_a = client.app.state.git.validate_worktree(ws_a["worktree_path"])
    (wt_a / "backend.py").write_text("def backend_value():\n    return 42\n")
    subprocess.run(["git", "add", "backend.py"], cwd=wt_a, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fix backend_value"], cwd=wt_a, check=True, capture_output=True)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_backend.py"], cwd=wt_a, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, r.stdout + r.stderr

    # Canonical checkout untouched while the Builder works.
    assert client.app.state.git.head(str(repo)) == canonical_head_before
    assert client.app.state.git.status(str(repo)).strip() == ""

    from tests.test_review_fix_loop import set_fake, PASS
    rr = client.post(f"/api/workspaces/{ws_a['id']}/verification-report", data={"work_status": "READY"}, follow_redirects=False)
    assert rr.status_code == 303, rr.text
    set_fake(client, PASS)
    review = client.post(f"/api/tasks/{a}/review/code").json()
    assert review["outcome"] == "REVIEWED" and review["verdict"] == "PASS", review

    # A single-Task wave has no sibling pair to compare.
    assert _ews(client).recheck_actual_scope(wave1_id) == []
    integration1 = _ews(client).integrate_wave(wave1_id)
    assert integration1["status"] == "COMPLETE", integration1
    assert [(r["task_id"], r["outcome"]) for r in integration1["results"]] == [(a, "INTEGRATED")]
    assert "return 42" in git_show(repo, "main", "backend.py")
    head_after_a = client.app.state.git.head(str(repo))

    # B still may not start while A's session is live.
    while_live = _ews(client).plan_execution_wave(cid)
    assert while_live["selected"] == [], while_live
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in while_live["deferred"], while_live

    # ---- Wave 2: A's session completes; the next DAG Task (B) launches.
    stop_session_and_wait(client, session_a["id"])
    assert db.all(live_sql, (cid,)) == []
    run2 = _ews(client).run_execution_wave(cid)
    assert run2["outcome"] == "LAUNCHED", run2
    assert [l["task_id"] for l in run2["launched"]] == [b], run2  # integrated A is never relaunched
    wave2_id = run2["wave_id"]
    assert wave2_id != wave1_id
    ws_b = db.one("SELECT * FROM agent_workspaces WHERE id=?", (run2["launched"][0]["workspace_id"],))
    assert ws_b["worktree_path"] != ws_a["worktree_path"] and ws_b["branch"] != ws_a["branch"]
    assert ws_b["base_commit"] == head_after_a  # B starts from A's integrated result

    wt_b = client.app.state.git.validate_worktree(ws_b["worktree_path"])
    assert "return 42" in (wt_b / "backend.py").read_text()
    (wt_b / "frontend.py").write_text("def frontend_label():\n    return 'ready'\n")
    subprocess.run(["git", "add", "frontend.py"], cwd=wt_b, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fix frontend_label"], cwd=wt_b, check=True, capture_output=True)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_backend.py", "test_frontend.py"], cwd=wt_b, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert client.app.state.git.head(str(repo)) == head_after_a

    rr = client.post(f"/api/workspaces/{ws_b['id']}/verification-report", data={"work_status": "READY"}, follow_redirects=False)
    assert rr.status_code == 303, rr.text
    review = client.post(f"/api/tasks/{b}/review/code").json()
    assert review["outcome"] == "REVIEWED" and review["verdict"] == "PASS", review
    code_changes = db.all("SELECT * FROM work_products WHERE kind='CODE_CHANGE' AND change_id=?", (cid,))
    assert len(code_changes) == 2

    # Actual scopes stayed disjoint, and B integrates cleanly on top of A.
    assert _ews(client).compare_actual_scope(a, b)["result"] == "ACTUAL_SCOPE_DISJOINT"
    integration2 = _ews(client).integrate_wave(wave2_id)
    assert integration2["status"] == "COMPLETE", integration2
    assert [(r["task_id"], r["outcome"]) for r in integration2["results"]] == [(b, "INTEGRATED")]
    assert "return 42" in git_show(repo, "main", "backend.py")
    assert "return 'ready'" in git_show(repo, "main", "frontend.py")
    client.app.state.agent_sessions.stop(run2["launched"][0]["session_id"])


def test_execution_wave_2_uses_updated_base(client, git_repo):
    """E13.34: 'Wave 2 is recomputed from current truth' -- proven on a
    freshly-materialized Task (never re-derived Task-completion state,
    keeping this isolated from the legacy TaskDecisionService alignment
    noted above): once wave 1's own sibling integrates, a genuinely new
    Task's worktree is cut from the NOW-advanced canonical head, so its
    own base_commit already includes wave 1's real change."""
    root, repo = git_repo
    (repo / "backend.py").write_text("def backend_value():\n    return 0\n")
    subprocess.run(["git", "add", "backend.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add backend"], cwd=repo, check=True, capture_output=True)
    enable_parallel(repo, max_concurrent=2, provider_caps={"codex": 2})
    rid = register(client, repo, "demo")
    cid = new_change(client, "Wave 2 base change", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "First fix", ["backend.py"])
    b, _ = new_plan_task(client, cid, "B", "Second fix (next DAG Task, next wave)", ["other.py"])
    fake_launcher(client, "codex")

    # ORCH-STD: one active coding session per Change -- wave 1 launches
    # only the next eligible DAG Task (A); B waits with an explicit reason.
    run1 = _ews(client).run_execution_wave(cid)
    assert run1["outcome"] == "LAUNCHED", run1
    assert [l["task_id"] for l in run1["launched"]] == [a], run1
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in run1["deferred"], run1
    wave1_id = run1["wave_id"]
    ws_a = _db(client).one("SELECT * FROM agent_workspaces WHERE id=?", (run1["launched"][0]["workspace_id"],))
    wt_a = client.app.state.git.validate_worktree(ws_a["worktree_path"])
    (wt_a / "backend.py").write_text("def backend_value():\n    return 1\n")
    subprocess.run(["git", "add", "backend.py"], cwd=wt_a, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "first fix"], cwd=wt_a, check=True, capture_output=True)
    client.post(f"/api/workspaces/{ws_a['id']}/verification-report", data={"work_status": "READY"}, follow_redirects=False)
    from tests.test_review_fix_loop import set_fake, PASS
    set_fake(client, PASS)
    client.post(f"/api/tasks/{a}/review/code")
    integ1 = _ews(client).integrate_wave(wave1_id)
    assert integ1["status"] == "COMPLETE", integ1
    head_after_wave1 = client.app.state.git.head(str(repo))

    # While A's session is still live nothing else in this Change may launch.
    while_live = _ews(client).plan_execution_wave(cid)
    assert while_live["selected"] == [], while_live
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in while_live["deferred"], while_live

    stop_session_and_wait(client, run1["launched"][0]["session_id"])
    run2 = _ews(client).run_execution_wave(cid)
    assert run2["outcome"] == "LAUNCHED", run2
    assert run2["wave_id"] != wave1_id
    # The already-integrated A is never relaunched: wave 2 is exactly B.
    assert [l["task_id"] for l in run2["launched"]] == [b], run2
    ws_b = _db(client).one("SELECT * FROM agent_workspaces WHERE id=?", (run2["launched"][0]["workspace_id"],))
    assert ws_b["task_id"] == b
    # The new Task's own worktree base is the CURRENT canonical head --
    # which already includes wave 1's real, integrated commit.
    assert ws_b["base_commit"] == head_after_wave1
    wt_b = client.app.state.git.validate_worktree(ws_b["worktree_path"])
    assert "return 1" in (wt_b / "backend.py").read_text()  # wave 1's fix, inherited for free


# ================================================================ E13.42: real external-provider proof (single session, same path)

import dataclasses as _dataclasses
import pytest as _pytest

_pytestmark_real = _pytest.mark.native_acceptance


@_pytestmark_real
def test_real_claude_builder_launches_through_execution_wave_path(client, git_repo):
    """E13.42: 'run at least one real Claude Builder separately through
    the same path' -- run_execution_wave() (never a second launch
    mechanism) genuinely starts a real `claude --dangerously-skip-
    permissions` PTY process for a Task selected by the wave scheduler.
    Does not wait for the agent to actually finish fixing anything (that
    real end-to-end proof already exists, and is expensive/slow, in
    test_autonomous_execution_real.py) -- this test's own job is only to
    prove the SCHEDULER's own launch path is genuinely provider-agnostic
    and works with the real external provider, not a second copy of
    E8's own real-fix proof."""
    from tests.test_autonomous_execution_real import _trust_claude_dir, _restore_claude_dir
    from app.services.git_workspace import slugify

    root, repo = git_repo
    (repo / "calc.py").write_text("def answer():\n    return 41\n")
    (repo / "test_calc.py").write_text("from calc import answer\n\n\ndef test_answer_is_42():\n    assert answer() == 42\n")
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n*.pyc\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "seed buggy calc"], cwd=repo, check=True, capture_output=True)
    enable_parallel(repo, max_concurrent=1)  # single real Task -- no real concurrency claim here

    rid = register(client, repo, "demo")
    cid = new_change(client, "Fix answer() via real wave launch", project_id=rid)
    a, _ = new_plan_task(client, cid, "A", "Fix answer() to return 42", ["calc.py"])

    svc = client.app.state.autonomous_execution_service
    svc.settings = _dataclasses.replace(svc.settings, agents=("claude",))
    client.app.state.agent_sessions.prompt_ready_timeout = 25.0
    client.app.state.agent_sessions.prompt_quiet_window = 2.0

    task_slug = _db(client).one("SELECT slug FROM tasks WHERE id=?", (a,))["slug"]
    worktree_path_precomputed = root / ".worktrees" / f"{slugify('demo')}-{slugify('claude')}-{slugify(task_slug + '-demo')}"
    trust_key, trust_previous = _trust_claude_dir(worktree_path_precomputed)
    try:
        run = _ews(client).run_execution_wave(cid)
        assert run["outcome"] == "LAUNCHED", run
        session_id = run["launched"][0]["session_id"]
        db = _db(client)
        session = db.one("SELECT * FROM agent_sessions WHERE id=?", (session_id,))
        assert session["agent"] == "claude"
        assert session["pid"], "expected a real OS PID for the launched Claude process"
        print("REAL E13 TEST -- real claude session id:", session_id, "pid:", session["pid"])

        deadline = time.time() + 30
        status = session["status"]
        while time.time() < deadline and status == "STARTING":
            time.sleep(1)
            status = db.one("SELECT status FROM agent_sessions WHERE id=?", (session_id,))["status"]
        print("REAL E13 TEST -- session status after startup window:", status)
        assert status in ("RUNNING", "WAITING_FOR_INPUT"), \
            f"expected the real Claude session to reach a live state, got {status}"
    finally:
        try:
            client.app.state.agent_sessions.stop(session_id)
        except Exception:
            pass
        _restore_claude_dir(trust_key, trust_previous)
