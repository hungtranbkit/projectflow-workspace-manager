"""P1 (docs/CORE_USABILITY_QUALIFICATION.md, final stability pass): a
REAL, reproduced defect found during a repo-wide audit for duplicate-
concurrent-execution -- GateWaiverService.start_reproduction() had no
duplicate-click guard at all. create_baseline_probe() reuses the SAME
on-disk worktree path for a given (repo, commit) pair; two real
concurrent calls raced onto that path, one of them failing with a
confusing raw `fatal: ... already exists` git error instead of being
cleanly blocked. Fixed with the same duplicate-click-guard convention
every other background-work route in this app already uses (reflect
the existing in-flight run back, never start a second one). Real
threads, real git, real worktree race -- not mocked."""
from __future__ import annotations
import threading

from tests.test_baseline_waivers import build_task_with_integration, run_integration_test_and_wait


def test_concurrent_reproduce_clicks_never_race_the_same_probe_worktree(client, git_repo, monkeypatch):
    root, _ = git_repo
    tid, iid = build_task_with_integration(client, root, "dup-click")
    run_integration_test_and_wait(client, iid)

    d = client.get(f"/api/tasks/{tid}/decision").json()
    repo_row = d["integration_repos"][0]
    failure = repo_row["gate_status"]["failures"][0]

    # Keep the real baseline probe runner in flight until the second
    # request reaches the duplicate guard. Fixed sleeps made this flaky:
    # the synthetic failing pytest can finish before a 200ms stagger on
    # a fast runner, turning the second click into a new reproduction.
    service = client.app.state.gate_waivers
    real_run = service.runner.run
    runner_entered = threading.Event()
    release_runner = threading.Event()

    def blocked_real_run(*args, **kwargs):
        runner_entered.set()
        if not release_runner.wait(timeout=10):
            raise TimeoutError("test did not release the baseline probe runner")
        return real_run(*args, **kwargs)

    monkeypatch.setattr(service.runner, "run", blocked_real_run)
    post_url = f"/api/integrations/{iid}/reproduce-baseline"
    post_data = {"gate": failure["stage"], "test_identifier": failure["test_identifier"]}
    first = client.post(post_url, data=post_data, follow_redirects=False)
    assert first.status_code == 303
    try:
        assert runner_entered.wait(timeout=10), "baseline probe never reached its real runner"
        second = client.post(post_url, data=post_data, follow_redirects=False)
        assert second.status_code == 303
    finally:
        release_runner.set()

    import time
    deadline = time.time() + 15
    while time.time() < deadline:
        rows = client.app.state.db.all(
            "SELECT * FROM test_runs WHERE workspace_type='baseline' AND workspace_id=? AND tested_commit=?",
            (repo_row["repository_id"], repo_row["base_commit"]))
        if rows and all(r["status"] not in ("QUEUED", "RUNNING") for r in rows):
            break
        time.sleep(0.1)

    # The real, reproduced defect: before the fix, a genuine race
    # produced a second row that failed with a raw git worktree
    # conflict ("already exists") -- never that message now.
    for r in rows:
        assert "already exists" not in (r["stderr_tail"] or ""), \
            f"duplicate-click race leaked a raw git worktree conflict into a test_runs row: {dict(r)}"

    # Exactly one real reproduction should have actually run (the
    # second click reflects the same in-flight/completed run back,
    # never starts a genuinely independent second one racing the
    # first).
    assert len(rows) == 1, f"expected exactly one test_runs row for this (repo, commit), got {len(rows)}: {[dict(r) for r in rows]}"
