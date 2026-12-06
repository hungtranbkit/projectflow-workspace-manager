"""PF -> Terminal MCP bridge, slice 1 (flag OFF, fail closed).

Codex review dt_050f969d0b064717 FIX_REQUIRED regressions:
- lease lost AFTER the final local check still sent input -> now only a
  receiver-enforced fence (pf-fence-v1) permits input; no capability = no call;
- base SHA checked by length only -> now hex + git object + ancestry of the task branch;
- DONE pinned to whatever HEAD was -> now identity-matched report + attributed
  commit on the branch + independent TMCP execution evidence.

`FakeReceiver` mirrors TMCP direct-task behaviour verified on TMCP main 5af5c0a
(persist-first, UNIQUE idempotency_key, get_by_key / UNKNOWN_IDEMPOTENCY_KEY)
PLUS the proposed pf-fence-v1 contract (not implemented in any TMCP PR yet).
Every test uses a disposable git repo and ledger under tmp_path.
"""
from __future__ import annotations

import asyncio
import subprocess

import pytest

from app.services.git_workspace import GitWorkspaceService
from app.services.tmcp_dispatch_bridge import (ATTRIBUTION_TRAILER, BLOCKED, DISPATCHED, DONE, FAILED,
                                               FENCE_CAPABILITY, PIN_CAPABILITY, PREPARED, UNCERTAIN,
                                               DispatchLedger, RepoGitEvidence, TmcpDispatchBridge,
                                               bridge_enabled, request_key)

AUTH = "projectflow-supervisor"
BRANCH = "agent/claude/task-7"
KEY = "pf:7:3:0"
TARGET = "dell-linux/harness-pf-7"


def run(coro):
    return asyncio.run(coro)


def git(repo, *args) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


class Repo:
    def __init__(self, root):
        self.path = root / "repo"
        self.path.mkdir()
        git(self.path, "init", "-q", "-b", "main")
        git(self.path, "config", "user.email", "t@example.invalid")
        git(self.path, "config", "user.name", "t")
        self.base = self.commit("base")
        git(self.path, "checkout", "-q", "-b", BRANCH)
        self.svc = GitWorkspaceService(root)

    def commit(self, msg: str, trailer: str | None = None) -> str:
        (self.path / "f.txt").write_text(msg)
        git(self.path, "add", "f.txt")
        body = msg + (f"\n\n{ATTRIBUTION_TRAILER}: {trailer}" if trailer else "")
        git(self.path, "commit", "-q", "-m", body)
        return git(self.path, "rev-parse", "HEAD")


class FakeReceiver:
    def __init__(self, ledger, *, caps=(FENCE_CAPABILITY, PIN_CAPABILITY)):
        self.ledger = ledger
        self.caps = frozenset(caps)
        self.max_gen: dict[str, int] = {}
        self.tasks: dict[str, dict] = {}
        self.by_key: dict[str, str] = {}
        self.sends: list[tuple[str, int | None]] = []
        self.calls: list[str] = []
        self.before_supervise = None      # deterministic interleaving hook
        self.ignore_fence = False         # a receiver that claims the cap but ignores it
        self.fail_after_persist = False
        self.fail_before_persist = False
        self.lookup_error = None
        self.answer_target = None
        self.start_state = "RUNNING"

    async def capabilities(self):
        return self.caps

    def observe_generation(self, authority, generation):
        self.max_gen[authority] = max(self.max_gen.get(authority, 0), generation)

    async def __call__(self, args):
        self.calls.append(args["action"])
        if args["action"] == "supervise":
            row = self.ledger.get(args["idempotency_key"])
            assert row is not None and row["state"] == PREPARED, "ledger row must exist before the call"
            if self.before_supervise:
                hook, self.before_supervise = self.before_supervise, None
                hook()
            if self.fail_before_persist:
                raise ConnectionError("lost before receiver")
            fence = (args.get("args") or {}).get("fence")
            if not self.ignore_fence:
                if fence["generation"] < self.max_gen.get(fence["authority"], 0):
                    return {"status": "FAILED", "error": "FENCE_STALE"}  # nothing persisted
                self.observe_generation(fence["authority"], fence["generation"])
            key = args["idempotency_key"]
            if key in self.by_key:
                task = self.tasks[self.by_key[key]]
                resp = {"status": "OK", "deduplicated": True, "task": dict(task)}
            else:
                tid = f"dt_{len(self.tasks):016x}"
                task = {"task_id": tid, "target": self.answer_target or args["target"], "state": self.start_state,
                        "receipts": {"input_sent_at": 1.0, "execution_accepted_at": 2.0}}
                self.tasks[tid] = task
                self.by_key[key] = tid
                self.sends.append((args["target"], fence["generation"] if fence else None))
                resp = {"status": "BLOCKED" if task["state"] == "DISPATCH_UNCERTAIN" else "OK", "task": dict(task)}
            if not self.ignore_fence:
                resp["fence"] = {"authority": fence["authority"], "accepted": fence["generation"]}
            if self.fail_after_persist:
                raise TimeoutError("response lost")
            return resp
        if args["action"] == "supervise_status":
            if self.lookup_error:
                raise self.lookup_error
            if args.get("idempotency_key"):
                tid = self.by_key.get(args["idempotency_key"])
                if tid is None:
                    return {"status": "FAILED", "error": "UNKNOWN_IDEMPOTENCY_KEY"}
            else:
                tid = args["task_id"]
            return {"status": "OK", "task": dict(self.tasks[tid])}
        raise AssertionError(args["action"])


class Authority:
    def __init__(self):
        self.generation = 1
        self.holder = "owner-1"

    def take_over(self, holder):
        self.generation += 1
        self.holder = holder

    def fence_for(self, generation, holder):
        return lambda: {"authority": AUTH, "generation": generation, "holder": holder}


@pytest.fixture
def env(tmp_path):
    repo = Repo(tmp_path)
    ledger = DispatchLedger(tmp_path / "bridge.db")
    receiver = FakeReceiver(ledger)
    authority = Authority()
    reports: dict[str, dict] = {}
    bridge = make_bridge(ledger, receiver, repo, authority.fence_for(1, "owner-1"), reports)
    return dict(repo=repo, ledger=ledger, rx=receiver, auth=authority, reports=reports, bridge=bridge)


def make_bridge(ledger, receiver, repo, fence, reports, **kw):
    return TmcpDispatchBridge(ledger, receiver, enabled=True, git=RepoGitEvidence(repo.svc, repo.path),
                              fence_authority=fence, receiver_capabilities=receiver.capabilities,
                              report_of=lambda row: reports.get(row["request_key"]),
                              lease_is_current=lambda: True, **kw)


def dispatch(bridge, repo, *, attempt=0, target=TARGET, base=None, branch=BRANCH, worktree=None):
    return run(bridge.dispatch(task_id=7, workspace_id=3, attempt=attempt, target=target, prompt="implement 7",
                               base_commit=repo.base if base is None else base, branch=branch,
                               worktree=worktree or str(repo.path)))


def report(env, commit, **over):
    row = env["ledger"].get(KEY)
    value = {"request_key": KEY, "pf_task_id": 7, "attempt": 0, "tmcp_task_id": row["tmcp_task_id"],
             "branch": BRANCH, "worktree": str(env["repo"].path), "commit": commit}
    value.update(over)
    env["reports"][KEY] = value


def finish(env):
    env["rx"].tasks[env["ledger"].get(KEY)["tmcp_task_id"]]["state"] = "DONE"
    return run(env["bridge"].observe(KEY))


# -- flag / gates -------------------------------------------------------------

def test_flag_defaults_off_and_production_defaults_block(tmp_path):
    assert bridge_enabled({}) is False and bridge_enabled({"PROJECTFLOW_TMCP_BRIDGE": "true"}) is False
    assert bridge_enabled({"PROJECTFLOW_TMCP_BRIDGE": "1"}) is True
    repo = Repo(tmp_path)
    ledger = DispatchLedger(tmp_path / "off.db")
    rx = FakeReceiver(ledger)
    assert dispatch(TmcpDispatchBridge(ledger, rx), repo) == {"outcome": "DISABLED"}
    # enabled but every production default left in place -> blocked, no call
    enabled_defaults = TmcpDispatchBridge(ledger, rx, enabled=True, git=RepoGitEvidence(repo.svc, repo.path),
                                          lease_is_current=lambda: True)
    assert dispatch(enabled_defaults, repo)["code"] == "FENCE_AUTHORITY_UNAVAILABLE"
    assert ledger.get(KEY) is None and rx.calls == []


@pytest.mark.parametrize("caps", [(), (PIN_CAPABILITY,), (FENCE_CAPABILITY,)])
def test_receiver_without_both_capabilities_is_never_called(env, caps):
    env["rx"].caps = frozenset(caps)
    assert dispatch(env["bridge"], env["repo"])["code"] == "RECEIVER_FENCING_UNSUPPORTED"
    assert env["rx"].calls == [] and env["ledger"].get(KEY) is None


def test_stable_key_and_validation():
    assert request_key(7, 3, 0) == KEY
    with pytest.raises(ValueError):
        request_key(7, 3, -1)
    with pytest.raises(ValueError):
        request_key(True, 3, 0)


# -- fencing regressions --------------------------------------------------------

def test_lease_lost_after_final_check_receiver_rejects_stale_fence(env):
    """Old owner passed its final local check (lease_is_current -> True), then
    a new owner took over (generation 2) and reached the receiver first. The
    old owner's input must be refused by the receiver, not by a local check."""
    rx, auth = env["rx"], env["auth"]

    def takeover():
        auth.take_over("owner-2")
        rx.observe_generation(AUTH, auth.generation)

    rx.before_supervise = takeover
    result = dispatch(env["bridge"], env["repo"])
    assert result["code"] == "FENCE_STALE" and rx.sends == []
    assert env["ledger"].get(KEY)["state"] == PREPARED
    # the new owner (generation 2) reconciles the same attempt: one send, same key
    new_owner = make_bridge(env["ledger"], rx, env["repo"], auth.fence_for(2, "owner-2"), env["reports"])
    again = dispatch(new_owner, env["repo"])
    assert again["outcome"] == DISPATCHED and rx.sends == [(TARGET, 2)]
    # the deposed owner retrying later is still refused and never sends
    assert dispatch(env["bridge"], env["repo"])["outcome"] == DISPATCHED  # found by key, no send
    assert rx.sends == [(TARGET, 2)]


def test_legacy_receiver_with_lease_lost_after_check_gets_no_call(env):
    env["rx"].caps = frozenset()  # today's TMCP: no pf-fence-v1
    env["rx"].before_supervise = lambda: env["auth"].take_over("owner-2")
    assert dispatch(env["bridge"], env["repo"])["code"] == "RECEIVER_FENCING_UNSUPPORTED"
    assert env["rx"].calls == []


def test_stale_fence_from_older_generation_after_newer_seen(env):
    env["rx"].observe_generation(AUTH, 5)
    assert dispatch(env["bridge"], env["repo"])["code"] == "FENCE_STALE"
    assert env["rx"].sends == [] and env["rx"].tasks == {}


def test_receiver_that_ignores_fence_is_uncertain_and_never_resent(env):
    env["rx"].ignore_fence = True
    result = dispatch(env["bridge"], env["repo"])
    assert result["code"] == "FENCE_NOT_ACKNOWLEDGED" and result["outcome"] == UNCERTAIN
    env["rx"].by_key.clear()  # even if the receiver later "forgets" the key
    assert run(env["bridge"].reconcile(KEY, prompt="implement 7"))["code"] == "FENCE_NOT_ACKNOWLEDGED"
    assert len(env["rx"].sends) == 1


def test_invalid_fence_shapes_block(env):
    for bad in (None, {"authority": AUTH, "generation": 0, "holder": "x"},
                {"authority": AUTH, "generation": True, "holder": "x"}, {"authority": "", "generation": 1, "holder": "x"}):
        env["bridge"].fence_authority = lambda bad=bad: bad
        assert dispatch(env["bridge"], env["repo"])["code"] == "FENCE_AUTHORITY_UNAVAILABLE"
    assert env["rx"].calls == []


# -- base commit ------------------------------------------------------------------

@pytest.mark.parametrize("base,code", [
    ("main", "EXACT_BASE_COMMIT_REQUIRED"),
    ("A" * 40, "EXACT_BASE_COMMIT_REQUIRED"),
    ("g" * 40, "EXACT_BASE_COMMIT_REQUIRED"),
    ("0" * 40, "BASE_COMMIT_NOT_FOUND"),
])
def test_base_commit_validated_against_git(env, base, code):
    assert dispatch(env["bridge"], env["repo"], base=base)["code"] == code
    assert env["rx"].calls == []


def test_base_must_be_ancestor_of_task_branch(env):
    repo = env["repo"]
    git(repo.path, "checkout", "-q", "main")
    other = repo.commit("unrelated on main")
    git(repo.path, "checkout", "-q", BRANCH)
    assert dispatch(env["bridge"], repo, base=other)["code"] == "BASE_NOT_ANCESTOR_OF_BRANCH"
    assert dispatch(env["bridge"], repo, branch="agent/claude/missing")["code"] == "TASK_BRANCH_NOT_FOUND"
    assert env["rx"].calls == []


def test_no_git_evidence_blocks(env):
    env["bridge"].git = None
    assert dispatch(env["bridge"], env["repo"])["code"] == "GIT_EVIDENCE_REQUIRED"


# -- dispatch / retry / dedup / reconcile ------------------------------------------

def test_persist_before_call_then_dispatched_with_fence(env):
    result = dispatch(env["bridge"], env["repo"])
    assert result["outcome"] == DISPATCHED
    row = env["ledger"].get(KEY)
    assert row["fence_generation"] == 1 and row["tmcp_task_id"] == result["tmcp_task_id"]
    assert [e["event"] for e in env["ledger"].events(KEY)] == [PREPARED, DISPATCHED]


def test_retry_same_attempt_dedups_to_one_send(env):
    first = dispatch(env["bridge"], env["repo"])
    second = dispatch(env["bridge"], env["repo"])
    assert second["tmcp_task_id"] == first["tmcp_task_id"] and len(env["rx"].sends) == 1


def test_lost_response_then_restart_reconciles_without_resend(env, tmp_path):
    env["rx"].fail_after_persist = True
    assert dispatch(env["bridge"], env["repo"])["outcome"] == UNCERTAIN
    env["rx"].fail_after_persist = False
    reopened = DispatchLedger(tmp_path / "bridge.db")
    env["rx"].ledger = reopened
    restarted = make_bridge(reopened, env["rx"], env["repo"], env["auth"].fence_for(1, "owner-1"), env["reports"])
    assert run(restarted.reconcile(KEY, prompt="implement 7"))["outcome"] == DISPATCHED
    assert len(env["rx"].sends) == 1


def test_crash_before_receiver_resends_once_with_same_key(env):
    env["rx"].fail_before_persist = True
    assert dispatch(env["bridge"], env["repo"])["outcome"] == UNCERTAIN
    env["rx"].fail_before_persist = False
    assert dispatch(env["bridge"], env["repo"])["outcome"] == DISPATCHED
    assert dispatch(env["bridge"], env["repo"])["outcome"] == DISPATCHED
    assert len(env["rx"].sends) == 1


def test_lookup_failure_stays_uncertain_no_send(env):
    env["rx"].fail_before_persist = True
    dispatch(env["bridge"], env["repo"])
    env["rx"].fail_before_persist = False
    env["rx"].lookup_error = TimeoutError("slow")
    assert run(env["bridge"].reconcile(KEY, prompt="implement 7"))["code"].startswith("LOOKUP_FAILED")
    assert env["rx"].sends == []


def test_reconcile_resend_needs_current_fence(env):
    env["rx"].fail_before_persist = True
    dispatch(env["bridge"], env["repo"])
    env["rx"].fail_before_persist = False
    env["rx"].caps = frozenset()
    assert run(env["bridge"].reconcile(KEY, prompt="implement 7"))["code"] == "RECEIVER_FENCING_UNSUPPORTED"
    assert run(env["bridge"].reconcile(KEY))["code"] == "RESEND_NEEDS_PROMPT"
    assert env["rx"].sends == []


def test_dispatch_uncertain_is_never_resent(env):
    env["rx"].start_state = "DISPATCH_UNCERTAIN"
    assert dispatch(env["bridge"], env["repo"])["outcome"] == UNCERTAIN
    assert run(env["bridge"].reconcile(KEY, prompt="implement 7"))["outcome"] == UNCERTAIN
    assert len(env["rx"].sends) == 1


def test_key_reuse_with_different_input_and_target_mismatch_block(env):
    dispatch(env["bridge"], env["repo"])
    assert dispatch(env["bridge"], env["repo"], target="hp-linux/x")["code"] == "KEY_REUSED_WITH_DIFFERENT_INPUT"
    env2 = env["rx"]
    env2.answer_target = "hp-linux/someone-else"
    r = dispatch(env["bridge"], env["repo"], attempt=1)
    assert r["code"] == "TARGET_MISMATCH"


def test_blocked_and_failed_surface(env):
    dispatch(env["bridge"], env["repo"])
    task = env["rx"].tasks[env["ledger"].get(KEY)["tmcp_task_id"]]
    task.update(state="BLOCKED", reason="needs credentials")
    assert run(env["bridge"].observe(KEY))["outcome"] == BLOCKED
    assert env["ledger"].get(KEY)["reason"] == "needs credentials"
    task.update(state="CANCELLED")
    assert run(env["bridge"].observe(KEY))["outcome"] == FAILED


# -- completion evidence ------------------------------------------------------------

def test_verified_completion_pins_reported_commit_then_goes_stale(env):
    dispatch(env["bridge"], env["repo"])
    work = env["repo"].commit("task work", trailer=KEY)
    report(env, work)
    done = finish(env)
    assert done["outcome"] == DONE and done["evidence"] == "CURRENT" and done["completed_commit"] == work
    env["repo"].commit("later unrelated commit")
    stale = env["bridge"].evidence(KEY)
    assert stale["evidence"] == "STALE" and stale["completed_commit"] == work


def test_done_without_report_is_not_done(env):
    dispatch(env["bridge"], env["repo"])
    env["repo"].commit("task work", trailer=KEY)
    assert finish(env)["code"] == "COMPLETION_REPORT_MISSING"
    assert env["ledger"].get(KEY)["state"] == DISPATCHED


def test_head_is_never_inferred_external_commit_spoof(env):
    """Someone else commits on the branch (HEAD moves) without attribution;
    the agent's report points at that commit. Not DONE."""
    dispatch(env["bridge"], env["repo"])
    external = env["repo"].commit("external commit, no trailer")
    report(env, external)
    assert finish(env)["code"] == "COMMIT_NOT_ATTRIBUTED"
    spoof = env["repo"].commit("claims another task", trailer="pf:8:3:0")
    report(env, spoof)
    assert run(env["bridge"].observe(KEY))["code"] == "COMMIT_NOT_ATTRIBUTED"
    assert env["ledger"].get(KEY)["state"] == DISPATCHED


@pytest.mark.parametrize("field,value", [
    ("request_key", "pf:7:3:1"), ("pf_task_id", 8), ("attempt", 1), ("tmcp_task_id", "dt_other"),
    ("branch", "agent/claude/other"), ("worktree", "/elsewhere"),
])
def test_report_identity_mismatch_is_not_done(env, field, value):
    dispatch(env["bridge"], env["repo"])
    work = env["repo"].commit("task work", trailer=KEY)
    report(env, work, **{field: value})
    assert finish(env)["code"] == f"REPORT_MISMATCH:{field}"


def test_report_commit_checks(env):
    dispatch(env["bridge"], env["repo"])
    report(env, "Z" * 40)
    assert finish(env)["code"] == "REPORT_COMMIT_INVALID"
    report(env, "1" * 40)
    assert run(env["bridge"].observe(KEY))["code"] == "REPORT_COMMIT_NOT_FOUND"
    report(env, env["repo"].base)
    assert run(env["bridge"].observe(KEY))["code"] == "REPORT_COMMIT_NOT_AFTER_BASE"
    git(env["repo"].path, "checkout", "-q", "-b", "agent/claude/side")
    side = env["repo"].commit("off-branch", trailer=KEY)
    git(env["repo"].path, "checkout", "-q", BRANCH)
    report(env, side)
    assert run(env["bridge"].observe(KEY))["code"] == "REPORT_COMMIT_NOT_ON_BRANCH"
    assert env["ledger"].get(KEY)["state"] == DISPATCHED


def test_missing_execution_evidence_is_not_done(env):
    dispatch(env["bridge"], env["repo"])
    work = env["repo"].commit("task work", trailer=KEY)
    report(env, work)
    task = env["rx"].tasks[env["ledger"].get(KEY)["tmcp_task_id"]]
    task["receipts"].pop("execution_accepted_at")
    assert finish(env)["code"] == "EXECUTION_EVIDENCE_MISSING"


def test_top_level_receipt_fields_are_not_execution_evidence(env):
    """Regression (combined-tree E2E): the real TMCP view nests receipt times
    under `receipts`; the old top-level reads never saw them. Fields outside
    the contract must not count either."""
    dispatch(env["bridge"], env["repo"])
    work = env["repo"].commit("task work", trailer=KEY)
    report(env, work)
    task = env["rx"].tasks[env["ledger"].get(KEY)["tmcp_task_id"]]
    task.update(task.pop("receipts"))  # input_sent_at/execution_accepted_at at top level only
    assert finish(env)["code"] == "EXECUTION_EVIDENCE_MISSING"


# -- TMCP #172 response shapes (contract run dt_8d19120bbb354dd2) -------------------

def _canned(env, response):
    async def turn(args):
        env["rx"].calls.append(args["action"])
        if args["action"] == "supervise":
            return dict(response)
        raise AssertionError(args)
    env["bridge"].turn = turn


def test_target_conflict_never_adopts_the_other_tasks_id(env):
    # Real TMCP shape: FAILED + the OTHER active task's view (+ fence echo under #172).
    _canned(env, {"status": "FAILED", "error": "TARGET_HAS_ACTIVE_SUPERVISED_TASK",
                  "task": {"task_id": "dt_someone_else", "target": TARGET, "state": "RUNNING"},
                  "fence": {"authority": AUTH, "accepted": 1}})
    out = dispatch(env["bridge"], env["repo"])
    assert out == {"outcome": BLOCKED, "code": "TARGET_HAS_ACTIVE_SUPERVISED_TASK", "request_key": KEY}
    assert env["ledger"].get(KEY)["tmcp_task_id"] is None


def test_idempotency_conflict_is_blocked_not_dispatched(env):
    _canned(env, {"status": "FAILED", "error": "IDEMPOTENCY_CONFLICT",
                  "fence": {"authority": AUTH, "accepted": 1}})
    out = dispatch(env["bridge"], env["repo"])
    assert out["outcome"] == BLOCKED and out["code"] == "IDEMPOTENCY_CONFLICT"
    assert env["ledger"].get(KEY)["tmcp_task_id"] is None


@pytest.mark.parametrize("error", ["FENCE_UNSUPPORTED", "INVALID_FENCE"])
def test_pre_persist_fence_rejection_is_definitive_and_keeps_row_prepared(env, error):
    _canned(env, {"status": "FAILED", "error": error})
    out = dispatch(env["bridge"], env["repo"])
    assert out == {"outcome": BLOCKED, "code": error, "request_key": KEY}
    assert env["ledger"].get(KEY)["state"] == PREPARED


def test_any_other_error_with_a_task_is_never_dispatched(env):
    _canned(env, {"status": "FAILED", "error": "SOMETHING_NEW",
                  "task": {"task_id": "dt_x", "target": TARGET, "state": "RUNNING"},
                  "fence": {"authority": AUTH, "accepted": 1}})
    out = dispatch(env["bridge"], env["repo"])
    assert out["outcome"] == UNCERTAIN
    assert env["ledger"].get(KEY)["tmcp_task_id"] is None


def test_reconcile_never_resends_a_changed_prompt_under_the_key(env):
    """Codex review of #150 (P2): an unknown key after a pre-persist failure is
    resent only with the exact request it was prepared for."""
    env["rx"].fail_before_persist = True
    dispatch(env["bridge"], env["repo"])
    env["rx"].fail_before_persist = False
    reply = run(env["bridge"].reconcile(KEY, prompt="implement 7 -- but something else"))
    assert reply["code"] == "RESEND_REQUEST_MISMATCH" and env["rx"].sends == []
    assert run(env["bridge"].reconcile(KEY, prompt="implement 7"))["outcome"] == "DISPATCHED"
    assert len(env["rx"].sends) == 1
