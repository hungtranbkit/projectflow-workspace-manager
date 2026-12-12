"""PR lifecycle governance (#133): stale/unowned PRs, duplicate tasks, CI
failure, conflicts, branch protection, false DONE, stale artifacts,
approval, recovery, and the read-only MESFlow inventory acceptance fixture."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from app.services import pr_governance as g
from scripts import pr_governance as cli

FIXTURE = Path(__file__).parent / "fixtures/governance/mesflow-20261204"
ROOT = Path(__file__).resolve().parents[1]
MESFLOW = ["hungtranbkit/mesflow", "hungtranbkit/mesflow-esp32-kiosk", "hungtranbkit/mesflow-qa-center",
           "hungtranbkit/mesflow-agent", "hungtranbkit/mesflow-workspace"]
PF = "hungtranbkit/projectflow-workspace-manager"
CAPTURED = g.parse_ts("2026-12-04T12:41:38Z")
H1, H2, M1 = "a" * 40, "b" * 40, "c" * 40
PROTECTED = {"protected": True, "required_checks": ["local-ci/verify"], "required_approvals": 0, "strict": True}
GREEN = [{"__typename": "StatusContext", "context": "local-ci/verify", "state": "SUCCESS"}]


def pr(number=1, head=H1, **kw):
    base = {"number": number, "title": f"PR {number}", "url": f"https://github.com/{PF}/pull/{number}",
            "isDraft": False, "createdAt": "2026-12-04T00:00:00Z", "updatedAt": "2026-12-04T00:00:00Z",
            "headRefOid": head, "headRefName": f"agent/claude/t{number}", "baseRefName": "main",
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "reviewDecision": "",
            "statusCheckRollup": GREEN, "assignees": [], "body": ""}
    base.update(kw)
    return base


NOW = g.parse_ts("2026-12-04T06:00:00Z")


def assess(p, **kw):
    kw.setdefault("protection", PROTECTED)
    kw.setdefault("now", NOW)
    kw.setdefault("merge_scope", {PF})
    return g.assess_pr(p, repository=PF, **kw)


def passed_review(head=H1):
    return [{"head_sha": head, "verdict": "PASS"}]


@pytest.fixture
def ledger(tmp_path):
    return g.Ledger(tmp_path / "gov" / "ledger.sqlite3").init()


# ------------------------------------------------------------------ classification
def test_stale_and_unowned_pr_is_flagged_and_aged_from_creation():
    a = assess(pr(createdAt="2026-12-02T00:00:00Z"), now=NOW)
    assert {"AGED", "UNOWNED", "UNREVIEWED"} <= set(a["flags"])
    assert a["age_hours"] == 54.0 and a["next_action"]["kind"] == "REVIEW"
    owned = assess(pr(assignees=[{"login": "someone"}]))
    assert owned["owner"] == "github:someone" and "UNOWNED" not in owned["flags"]


def test_merge_eligible_only_with_every_gate():
    ok = assess(pr(), reviews=passed_review())
    assert ok["merge_eligible"] and ok["next_action"]["kind"] == "MERGE" and ok["merge_blockers"] == []
    # Review at an older head does not count for the new head.
    stale = assess(pr(head=H2), reviews=passed_review(H1))
    assert not stale["merge_eligible"] and "REVIEW_NONE" in stale["merge_blockers"]


@pytest.mark.parametrize("protection,blocker", [
    (None, "PROTECTION_UNKNOWN"),
    ({"protected": False, "required_checks": []}, "BRANCH_UNPROTECTED"),
    ({"protected": True, "required_checks": []}, "NO_REQUIRED_CHECKS"),
])
def test_branch_protection_is_required_for_automatic_merge(protection, blocker):
    a = assess(pr(), protection=protection, reviews=passed_review())
    assert blocker in a["merge_blockers"] and not a["merge_eligible"]
    assert a["next_action"]["kind"] == "ESCALATE_MERGE"


def test_ci_failure_and_failing_non_required_check():
    red = assess(pr(statusCheckRollup=[{"context": "local-ci/verify", "state": "FAILURE"}]))
    assert red["next_action"]["kind"] == "FIX_CI" and "CI_FAILURE" in red["merge_blockers"]
    extra = assess(pr(statusCheckRollup=GREEN + [{"__typename": "CheckRun", "name": "lint", "status": "COMPLETED",
                                                  "conclusion": "FAILURE"}]))
    assert "CI_FAILING" in extra["flags"] and extra["next_action"]["kind"] == "FIX_CI"
    missing = assess(pr(statusCheckRollup=[]))
    assert missing["ci"]["state"] == "MISSING" and missing["next_action"]["kind"] == "RUN_CI"
    running = assess(pr(statusCheckRollup=[{"__typename": "CheckRun", "name": "local-ci/verify", "status": "IN_PROGRESS"}]))
    assert running["next_action"]["kind"] == "WAIT_CI" and not running["actionable"]


def test_conflict_and_behind():
    c = assess(pr(mergeable="CONFLICTING", mergeStateStatus="DIRTY"), reviews=passed_review())
    assert c["next_action"]["kind"] == "RESOLVE_CONFLICT" and "CONFLICTING" in c["flags"]
    b = assess(pr(mergeStateStatus="BEHIND"), reviews=passed_review())
    assert b["next_action"]["kind"] == "UPDATE_BRANCH" and not b["merge_eligible"]


def test_review_changes_requested_and_outside_scope():
    a = assess(pr(reviewDecision="CHANGES_REQUESTED"))
    assert a["next_action"]["kind"] == "ADDRESS_REVIEW"
    out = assess(pr(), reviews=passed_review(), merge_scope=set())
    assert out["technically_merge_ready"] and not out["merge_eligible"]
    assert out["merge_blockers"] == ["OUTSIDE_MERGE_SCOPE"] and out["next_action"]["kind"] == "ESCALATE_MERGE"


def test_stacked_pr_waits_for_open_parent_or_retargets():
    parent = pr(1, headRefName="agent/claude/parent")
    child = pr(2, baseRefName="agent/claude/parent")
    a = assess(child, open_prs={1: parent, 2: child})
    assert a["depends_on"] == 1 and a["next_action"]["kind"] == "WAIT_DEPENDENCY" and not a["actionable"]
    orphan = assess(child, open_prs={2: child})
    assert orphan["next_action"]["kind"] == "RETARGET"


def test_superseded_needs_evidence():
    claimed = assess(pr(body="Superseded by #9"), reviews=passed_review())
    assert "SUPERSEDE_CLAIMED_UNVERIFIED" in claimed["flags"] and not claimed["merge_eligible"]
    assert claimed["next_action"]["kind"] != "CLOSE_SUPERSEDED"
    recorded = assess(pr(), supersede={"successor": 9})
    assert recorded["next_action"]["kind"] == "CLOSE_SUPERSEDED" and recorded["superseded_by"] == 9


def test_supersede_record_requires_real_successor(ledger):
    with pytest.raises(g.GovernanceError, match="SUCCESSOR_NOT_FOUND"):
        ledger.record_supersede(repository=PF, number=1, successor=9, evidence="x", recorded_by="claude@dell",
                                successor_exists=False)
    with pytest.raises(g.GovernanceError, match="EVIDENCE_REQUIRED"):
        ledger.record_supersede(repository=PF, number=1, successor=9, evidence=" ", recorded_by="claude@dell",
                                successor_exists=True)
    ledger.record_supersede(repository=PF, number=1, successor=9, evidence="#9 contains a1b2 + tests",
                            recorded_by="claude@dell", successor_exists=True)
    assert ledger.supersede_for(PF, 1)["successor"] == 9


# ------------------------------------------------------------------ ledger / queue
def test_reconcile_is_idempotent_and_one_item_per_pr(ledger):
    prs = [pr(1), pr(2, mergeable="CONFLICTING", mergeStateStatus="DIRTY")]
    s1 = ledger.reconcile(PF, prs, protection=PROTECTED, now=NOW, merge_scope={PF})
    assert s1["new_items"] == 2
    events = ledger.rows("SELECT count(*) n FROM events")[0]["n"]
    s2 = ledger.reconcile(PF, prs, protection=PROTECTED, now=NOW + 60, merge_scope={PF})
    assert s2["new_items"] == 0 and s2["unchanged"] == 2
    assert ledger.rows("SELECT count(*) n FROM events")[0]["n"] == events, "unchanged state must not add events"
    assert len(ledger.queue()) == 2
    with pytest.raises(sqlite3.IntegrityError):
        with ledger.connect() as db:
            db.execute("INSERT INTO work_items(dedupe_key,repository,number,kind,state,max_attempts,actionable,created_at,updated_at)"
                       " VALUES ('x',?,1,'FIX_CI','OPEN',3,1,0,0)", (PF,))


def test_next_action_change_resolves_old_item_and_carries_owner(ledger):
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW, merge_scope={PF})
    item = ledger.queue()[0]["item"]
    ledger.claim(item, "codex@hp/s1", now=NOW)
    red = pr(1, head=H2, statusCheckRollup=[{"context": "local-ci/verify", "state": "FAILURE"}])
    ledger.reconcile(PF, [red], protection=PROTECTED, now=NOW + 10, merge_scope={PF})
    q = ledger.queue(now=NOW + 10)
    assert len(q) == 1 and q[0]["kind"] == "FIX_CI" and q[0]["owner"] == "codex@hp/s1"
    old = ledger.rows("SELECT state, resolution FROM work_items WHERE id=?", (item,))[0]
    assert old == {"state": "RESOLVED", "resolution": "NEXT_ACTION:FIX_CI"}
    assert ledger.rows("SELECT reason FROM handoffs ORDER BY id DESC LIMIT 1")[0]["reason"] == "NEXT_ACTION_CHANGED"


def test_missing_owner_gets_default_assignment_with_lease(ledger):
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW, merge_scope={PF}, default_owner="lane:pf")
    q = ledger.queue(now=NOW)
    assert q[0]["owner"] == "lane:pf" and q[0]["state"] == "CLAIMED" and q[0]["attempts"] == 1


def test_claim_is_exclusive_and_retries_are_bounded(ledger):
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW, merge_scope={PF}, max_attempts=2)
    item = ledger.queue()[0]["item"]
    ledger.claim(item, "claude@dell/a", now=NOW, lease_seconds=100)
    with pytest.raises(g.GovernanceError, match="ITEM_OWNED"):
        ledger.claim(item, "codex@hp/b", now=NOW + 1)
    ledger.claim(item, "codex@hp/b", now=NOW + 200)  # lease expired -> second attempt
    out = ledger.claim(item, "chatgpt@m910/c", now=NOW + 99999)  # third claim, no progress
    assert out["escalated"] and out["state"] == "ESCALATED"
    assert json.loads(out["escalation"])["code"] == "RETRY_EXHAUSTED"
    with pytest.raises(g.GovernanceError, match="ITEM_ESCALATED"):
        ledger.claim(item, "claude@dell/d", now=NOW + 99999)
    assert ledger.queue(now=NOW)[0]["state"] == "ESCALATED"
    # A new head is progress: the reconcile reopens it with a fresh retry budget.
    ledger.reconcile(PF, [pr(1, head=H2)], protection=PROTECTED, now=NOW + 99999, merge_scope={PF}, max_attempts=2)
    row = ledger.queue(now=NOW + 99999)[0]
    assert row["state"] == "OPEN" and row["attempts"] == 0 and row["escalation"] is None


def test_wait_states_cannot_be_claimed(ledger):
    running = pr(1, statusCheckRollup=[{"__typename": "CheckRun", "name": "local-ci/verify", "status": "QUEUED"}])
    ledger.reconcile(PF, [running], protection=PROTECTED, now=NOW, merge_scope={PF})
    with pytest.raises(g.GovernanceError, match="NOT_ACTIONABLE"):
        ledger.claim(ledger.queue()[0]["item"], "claude@dell/a", now=NOW)


def test_recovery_lease_expiry_and_checkpoint_handoff(ledger):
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW, merge_scope={PF})
    item = ledger.queue()[0]["item"]
    ledger.claim(item, "claude@dell/s1", now=NOW, lease_seconds=60)
    with pytest.raises(g.GovernanceError, match="CHECKPOINT_INCOMPLETE"):
        ledger.release(item, "claude@dell/s1", reason="QUOTA", checkpoint={"branch": "agent/claude/t1"})
    with pytest.raises(g.GovernanceError, match="NOT_OWNER"):
        ledger.release(item, "codex@hp/x", reason="QUOTA", checkpoint={"branch": "b", "head_sha": H1, "next_step": "n"})
    cp = {"branch": "agent/claude/t1", "head_sha": H1, "next_step": "address review comment 3", "node": "dell-linux"}
    ledger.release(item, "claude@dell/s1", reason="PROVIDER_QUOTA", checkpoint=cp, now=NOW + 1)
    resumed = ledger.claim(item, "codex@hp/s2", now=NOW + 2)
    assert resumed["resume_checkpoint"] == cp and resumed["owner"] == "codex@hp/s2"
    # Session dies without a handoff: the reconcile expires the lease durably.
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW + 2 + g.DEFAULT_LEASE_SECONDS + 1, merge_scope={PF})
    row = ledger.queue(now=NOW + 2 + g.DEFAULT_LEASE_SECONDS + 1)[0]
    assert row["state"] == "OPEN" and row["owner"] is None
    reasons = [r["reason"] for r in ledger.rows("SELECT reason FROM handoffs WHERE item_id=? ORDER BY id", (item,))]
    assert reasons[-1] == "LEASE_EXPIRED" and "PROVIDER_QUOTA" in reasons
    # The checkpoint survives a fresh process opening the same file.
    again = g.Ledger(ledger.path).claim(item, "claude@hp/s3", now=NOW + 3 * g.DEFAULT_LEASE_SECONDS)
    assert again["resume_checkpoint"] == cp


def test_merged_pr_resolves_its_item(ledger):
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW, merge_scope={PF})
    s = ledger.reconcile(PF, [], protection=PROTECTED, now=NOW + 5, merge_scope={PF},
                         closed_lookup=lambda n: {"state": "MERGED", "merge_commit": M1})
    assert s["resolved_items"] == 1 and ledger.queue() == []
    assert ledger.rows("SELECT state, merge_commit FROM pr_snapshots")[0] == {"state": "MERGED", "merge_commit": M1}
    # Unknown outcome never silently resolves.
    ledger.reconcile(PF, [pr(2)], protection=PROTECTED, now=NOW, merge_scope={PF})
    ledger.reconcile(PF, [], protection=PROTECTED, now=NOW + 5, merge_scope={PF}, closed_lookup=lambda n: None)
    assert len(ledger.queue()) == 1


def test_self_review_is_refused(ledger):
    ledger.reconcile(PF, [pr(1)], protection=PROTECTED, now=NOW, merge_scope={PF})
    ledger.claim(ledger.queue()[0]["item"], "claude@dell/s1", now=NOW)
    with pytest.raises(g.GovernanceError, match="SELF_REVIEW"):
        ledger.record_review(repository=PF, number=1, head_sha=H1, reviewer="claude@dell/s1", verdict="PASS",
                             evidence="x", author_agent="claude")
    with pytest.raises(g.GovernanceError, match="SELF_REVIEW"):
        ledger.record_review(repository=PF, number=7, head_sha=H1, reviewer="claude@hp", verdict="PASS",
                             evidence="x", author_agent="claude")
    ledger.record_review(repository=PF, number=1, head_sha=H1, reviewer="codex@hp/r1", verdict="PASS",
                         evidence="https://github.com/x/y/pull/1#issuecomment-1", author_agent="claude")
    assert ledger.reviews_for(PF, 1)[0]["reviewer"] == "codex@hp/r1"


# ------------------------------------------------------------------ completion gate
def task(**kw):
    base = {"task_id": "t-1", "kind": "CODE", "scope": "app/services/x.py", "owner": "claude@dell/s1",
            "repository": PF, "pr": 1, "head_sha": H1, "claimed_status": "DONE"}
    base.update(kw)
    return base


def facts(**kw):
    base = {"pr": {"state": "MERGED", "head_sha": H1, "merge_commit": M1, "required_checks": {"local-ci/verify": "SUCCESS"},
                   "protection_required": ["local-ci/verify"], "review": "PASS"},
            "merge_commit_on_base": True, "post_merge": {"commit": M1, "exit_code": 0}}
    base.update(kw)
    return base


def test_task_envelope_requires_scope_owner_repo_pr_sha():
    problems = g.validate_task_envelope({"task_id": "x", "kind": "CODE"})
    assert {"missing scope", "missing owner", "missing repository", "missing pr", "missing head_sha"} <= set(problems)
    assert "head_sha must be the full 40-hex SHA" in g.validate_task_envelope(task(head_sha="abc"))
    assert g.evaluate_completion({"task_id": "x"}, facts())["status"] == "INVALID"


def test_pr_created_is_not_done_and_false_done_is_recorded():
    open_pr = facts(pr={**facts()["pr"], "state": "OPEN", "merge_commit": None})
    v = g.evaluate_completion(task(), open_pr)
    assert v["status"] == "FALSE_DONE" and "PR_NOT_MERGED" in v["reasons"]
    assert g.evaluate_completion(task(claimed_status="IN_PROGRESS"), open_pr)["status"] == "IN_PROGRESS"
    assert g.evaluate_completion(task(), facts())["status"] == "DONE"


@pytest.mark.parametrize("change,reason", [
    ({"pr": {**facts()["pr"], "head_sha": H2}}, "HEAD_SHA_MISMATCH"),
    ({"pr": {**facts()["pr"], "review": "NONE"}}, "REVIEW_NONE"),
    ({"pr": {**facts()["pr"], "required_checks": {"local-ci/verify": "FAILURE"}}}, "REQUIRED_CHECK_local-ci/verify_FAILURE"),
    ({"pr": {**facts()["pr"], "protection_required": []}}, "NO_REQUIRED_CHECKS_DECLARED"),
    ({"post_merge": None}, "POST_MERGE_CHECK_MISSING"),
    ({"post_merge": {"commit": H2, "exit_code": 0}}, "POST_MERGE_CHECK_STALE"),
    ({"post_merge": {"commit": M1, "exit_code": 1}}, "POST_MERGE_CHECK_FAILED"),
    ({"merge_commit_on_base": False}, "MERGE_COMMIT_NOT_ON_BASE"),
])
def test_false_done_reasons(change, reason):
    v = g.evaluate_completion(task(), facts(**change))
    assert v["status"] == "FALSE_DONE" and reason in v["reasons"]


def test_blocked_must_be_explicit():
    assert "BLOCKED needs blocker.code and blocker.owner_action" in g.validate_task_envelope(task(claimed_status="BLOCKED"))
    v = g.evaluate_completion(task(claimed_status="BLOCKED", blocker={"code": "OWNER_LOGIN", "owner_action": "gh auth login"}),
                              facts(pr={**facts()["pr"], "state": "OPEN"}))
    assert v["status"] == "BLOCKED"


def test_duplicate_task_for_same_pr_is_refused(ledger):
    assert ledger.register_task(task())["created"]
    assert not ledger.register_task(task())["created"]  # same id is an update, not a duplicate
    with pytest.raises(g.GovernanceError, match="DUPLICATE_TASK"):
        ledger.register_task(task(task_id="t-2"))
    ledger.register_task(task(task_id="t-3", pr=2))


def test_verified_done_is_not_downgraded_by_a_later_failed_recheck(ledger):
    ledger.register_task(task())
    ledger.record_completion("t-1", "DONE", g.evaluate_completion(task(), facts()), facts())
    bad = g.evaluate_completion(task(), facts(post_merge=None))
    ledger.record_completion("t-1", "DONE", bad, facts(post_merge=None))
    assert ledger.rows("SELECT status FROM tasks")[0]["status"] == "DONE"
    kinds = [r["kind"] for r in ledger.rows("SELECT kind FROM events ORDER BY id")]
    assert "DONE_RECHECK_FAILED" in kinds and "COMPLETION_FALSE_DONE" in kinds


# ------------------------------------------------------------------ release manifest / deploy approval
def manifest(**kw):
    base = {"schema": g.MANIFEST_SCHEMA, "product": "mesflow-esp32-kiosk", "version": "1.2.3", "commit": M1,
            "build_profile": "esp32s3-release", "artifacts": [{"name": "fw.bin", "sha256": "d" * 64, "built_from_commit": M1}],
            "test_evidence": [{"suite": "unit", "commit": M1, "result": "PASS", "receipt": "e" * 64}],
            "rollback": {"commit": H2, "procedure": "flash previous fw.bin"},
            "required_fixes": [{"ref": "#63", "commit": H1}],
            "physical_acceptance": {"required": True, "status": "VERIFIED", "evidence": ["bench receipt"], "commit": M1}}
    base.update(kw)
    return base


def yes(fix, commit):
    return True


def test_valid_release_manifest_is_ready():
    r = g.validate_release_manifest(manifest(), is_ancestor=yes)
    assert r == {**r, "valid": True, "ready_for_release": True, "errors": [], "pending": []}


@pytest.mark.parametrize("change,error", [
    ({"artifacts": [{"name": "fw.bin", "sha256": "d" * 64, "built_from_commit": H2}]}, "STALE_ARTIFACT:fw.bin"),
    ({"test_evidence": [{"suite": "unit", "commit": H2, "result": "PASS", "receipt": "r"}]}, "STALE_TEST_EVIDENCE:unit"),
    ({"test_evidence": [{"suite": "unit", "commit": M1, "result": "FAIL", "receipt": "r"}]}, "TEST_NOT_PASSED:unit"),
    ({"rollback": {}}, "ROLLBACK_MISSING"),
    ({"hardware_claims": ["verified on kiosk"], "physical_acceptance": {"required": True, "status": "PENDING"}},
     "UNVERIFIED_HARDWARE_CLAIM"),
    ({"physical_acceptance": {"required": True, "status": "VERIFIED"}}, "PHYSICAL_ACCEPTANCE_EVIDENCE_MISSING"),
    ({"physical_acceptance": {"status": "VERIFIED", "evidence": ["x"], "commit": H2}}, "PHYSICAL_ACCEPTANCE_STALE"),
    ({"commit": "main"}, "COMMIT_INVALID"),
])
def test_release_manifest_refusals(change, error):
    r = g.validate_release_manifest(manifest(**change), is_ancestor=yes)
    assert error in r["errors"] and not r["ready_for_release"]


def test_missing_or_unverifiable_required_fix_blocks_release():
    assert "MISSING_REQUIRED_FIX:#63" in g.validate_release_manifest(manifest(), is_ancestor=lambda f, c: False)["errors"]
    assert "REQUIRED_FIX_UNVERIFIED:#63" in g.validate_release_manifest(manifest(), is_ancestor=lambda f, c: None)["errors"]
    assert "REQUIRED_FIX_UNVERIFIED:#63" in g.validate_release_manifest(manifest())["errors"]


def test_pending_physical_acceptance_is_a_valid_candidate_not_a_release():
    r = g.validate_release_manifest(manifest(physical_acceptance={"required": True, "status": "PENDING"}), is_ancestor=yes)
    assert r["valid"] and not r["ready_for_release"] and r["pending"] == ["PHYSICAL_ACCEPTANCE_PENDING"]


def test_artifact_hash_is_checked_against_the_real_file(tmp_path):
    (tmp_path / "fw.bin").write_bytes(b"firmware")
    good = hashlib.sha256(b"firmware").hexdigest()
    art = {"name": "fw.bin", "path": "fw.bin", "built_from_commit": M1}
    ok = g.validate_release_manifest(manifest(artifacts=[{**art, "sha256": good}]), is_ancestor=yes, artifact_root=tmp_path)
    assert ok["ready_for_release"]
    bad = g.validate_release_manifest(manifest(artifacts=[{**art, "sha256": "0" * 64}]), is_ancestor=yes, artifact_root=tmp_path)
    assert "ARTIFACT_HASH_MISMATCH:fw.bin" in bad["errors"]
    esc = g.validate_release_manifest(manifest(artifacts=[{**art, "path": "../x", "sha256": good}]), is_ancestor=yes,
                                      artifact_root=tmp_path)
    assert "ARTIFACT_PATH_OUTSIDE_ROOT:fw.bin" in esc["errors"]


def test_deploy_task_needs_verified_approval_release_and_acceptance():
    # Envelope claims alone never satisfy the gate: only CLI-read facts count.
    env = task(kind="DEPLOY", release_manifest="m.json", approval={"reference": "claimed"},
               acceptance={"readback_url": "https://x", "evidence": "claimed"})
    release = g.validate_release_manifest(manifest(), is_ancestor=yes)
    v = g.evaluate_completion(env, facts(release=release))
    assert v["status"] == "FALSE_DONE"
    assert {"DEPLOY_APPROVAL_MISSING", "DEPLOYED_REVISION_UNVERIFIED", "ACCEPTANCE_EVIDENCE_MISSING"} <= set(v["reasons"])
    ok = facts(release=release, deployed_revision=M1, approval_verified=True, acceptance_verified=True)
    assert g.evaluate_completion(env, ok)["status"] == "DONE"
    assert "DEPLOYED_REVISION_UNVERIFIED" in g.evaluate_completion(env, {**ok, "deployed_revision": H2})["reasons"]
    pending = g.validate_release_manifest(manifest(physical_acceptance={"required": True, "status": "PENDING"}), is_ancestor=yes)
    v = g.evaluate_completion(env, {**ok, "release": pending})
    assert v["status"] == "FALSE_DONE" and "RELEASE_PHYSICAL_ACCEPTANCE_PENDING" in v["reasons"]


@pytest.mark.parametrize("state", ["SKIPPED", "NEUTRAL"])
def test_required_check_must_be_success_not_skipped_or_neutral(state):
    a = assess(pr(statusCheckRollup=[{"__typename": "CheckRun", "name": "local-ci/verify", "status": "COMPLETED",
                                      "conclusion": state}]), reviews=passed_review())
    assert not a["merge_eligible"] and a["ci"]["state"] == "FAILURE"
    v = g.evaluate_completion(task(), facts(pr={**facts()["pr"], "required_checks": {"local-ci/verify": state}}))
    assert v["status"] == "FALSE_DONE" and f"REQUIRED_CHECK_local-ci/verify_{state}" in v["reasons"]
    # A non-required neutral check is fine when nothing is required.
    assert g.ci_state({"lint": state}, None)["state"] == "SUCCESS"


# ------------------------------------------------------------------ CLI executor
class FakeGH:
    def __init__(self, prs, protection=PROTECTED, merge_exit=0, fresh=None, comments=None, trees=None,
                 protections=None):
        self.calls = []
        self.prs, self.prot, self.merge_exit = prs, protection, merge_exit
        self.fresh = fresh
        self.comments = comments or {}
        self.trees = trees or {}
        self.protections = list(protections or [])  # successive answers, then self.prot

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[:2] == ["gh", "api"] and "/issues/comments/" in argv[2]:
            c = self.comments.get(argv[2].rsplit("/", 1)[1])
            return (0, json.dumps(c), "") if c else (1, "", "404")
        if argv[:2] == ["gh", "api"] and "/git/commits/" in argv[2]:
            t = self.trees.get(argv[2].rsplit("/", 1)[1])
            return (0, t + "\n", "") if t else (1, "", "404")
        if argv[:2] == ["gh", "api"] and "/compare/" in argv[2]:
            return 0, "ahead\n", ""  # target branch contains the commit
        if argv[:2] == ["gh", "api"] and argv[2].endswith("/status"):
            return 0, json.dumps({"statuses": []}), ""
        if argv[:2] == ["gh", "api"] and argv[2].endswith("/protection") and self.protections:
            nxt = self.protections.pop(0)
            if nxt is None:
                return 1, "", "HTTP 403"
            raw = {"required_status_checks": {"contexts": nxt["required_checks"], "strict": True}} if nxt["protected"] else None
            return (0, json.dumps(raw), "") if raw else (1, "", "gh: Branch not protected (HTTP 404)")
        if argv[:3] == ["gh", "pr", "list"]:
            return 0, json.dumps(self.prs), ""
        if argv[:3] == ["gh", "pr", "view"]:
            n = int(argv[3])
            data = (self.fresh or {}).get(n) or next((p for p in self.prs if p["number"] == n), None)
            return (0, json.dumps({**data, "state": data.get("state", "OPEN")}), "") if data else (1, "", "not found")
        if argv[:3] == ["gh", "pr", "merge"]:
            return self.merge_exit, "", "" if self.merge_exit == 0 else "head moved"
        if argv[:2] == ["gh", "api"] and argv[2].endswith("/protection"):
            if self.prot is None:
                return 1, "", "HTTP 403"
            raw = {"required_status_checks": {"contexts": self.prot["required_checks"], "strict": True}} if self.prot["protected"] else None
            return (0, json.dumps(raw), "") if raw else (1, "", "gh: Branch not protected (HTTP 404)")
        if argv[:2] == ["gh", "api"] and "--jq" in argv and argv[-1].startswith("{b:"):
            return 0, json.dumps({"b": "main"}), ""
        return 1, "", "unexpected"


def run_cli(tmp_path, gh, *args, policy=None):
    pol = tmp_path / "policy.json"
    pol.write_text(json.dumps(policy or {"repositories": [PF], "merge_scope": [PF]}))
    return cli.main(["--db", str(tmp_path / "l.db"), "--policy", str(pol), *args], gh=cli.GitHub(gh))


def test_cli_merges_only_reviewed_eligible_exact_head(tmp_path):
    fake = FakeGH([pr(1), pr(2)])
    led = g.Ledger(tmp_path / "l.db").init()
    led.record_review(repository=PF, number=1, head_sha=H1, reviewer="codex@hp/r", verdict="PASS", evidence="link")
    assert run_cli(tmp_path, fake, "reconcile", "--apply-merge") == 0
    merges = [c for c in fake.calls if c[:3] == ["gh", "pr", "merge"]]
    assert merges == [["gh", "pr", "merge", "1", "-R", PF, "--merge", "--match-head-commit", H1]]
    assert not any(f in c for c in fake.calls for f in ("--admin", "--auto", "--force"))
    assert led.rows("SELECT kind FROM events WHERE kind='MERGE_EXECUTED'")


def test_cli_refuses_merge_when_head_moved_or_out_of_scope(tmp_path):
    moved = FakeGH([pr(1)], fresh={1: pr(1, head=H2)})
    g.Ledger(tmp_path / "l.db").init().record_review(repository=PF, number=1, head_sha=H1, reviewer="codex@hp/r",
                                                       verdict="PASS", evidence="link")
    run_cli(tmp_path, moved, "reconcile", "--apply-merge")
    assert not [c for c in moved.calls if c[:3] == ["gh", "pr", "merge"]]
    out_of_scope = FakeGH([pr(1)])
    run_cli(tmp_path, out_of_scope, "reconcile", "--apply-merge", policy={"repositories": [PF], "merge_scope": []})
    assert not [c for c in out_of_scope.calls if c[:3] == ["gh", "pr", "merge"]]
    unreadable = FakeGH([pr(1)], protection=None)
    run_cli(tmp_path, unreadable, "reconcile", "--apply-merge")
    assert not [c for c in unreadable.calls if c[:3] == ["gh", "pr", "merge"]]


def test_cli_rereads_protection_before_merging(tmp_path):
    # Protection is readable at reconcile time but removed before the merge decision.
    fake = FakeGH([pr(1)], protections=[PROTECTED, {"protected": False, "required_checks": []}])
    fake.prot = {"protected": False, "required_checks": []}
    g.Ledger(tmp_path / "l.db").init().record_review(repository=PF, number=1, head_sha=H1, reviewer="codex@hp/r",
                                                       verdict="PASS", evidence="link")
    run_cli(tmp_path, fake, "reconcile", "--apply-merge")
    assert not [c for c in fake.calls if c[:3] == ["gh", "pr", "merge"]]
    refused = g.Ledger(tmp_path / "l.db").rows("SELECT detail FROM events WHERE kind='MERGE_REFUSED'")
    assert "BRANCH_UNPROTECTED" in refused[0]["detail"]


def comment_url(n, cid):
    return f"https://github.com/{PF}/pull/{n}#issuecomment-{cid}"


def test_cli_review_receipt_must_be_a_real_exact_head_comment(tmp_path):
    good = {"issue_url": f"https://api.github.com/repos/{PF}/issues/1",
            "body": f"Review of {H1}\nReviewer: codex@hp/r1\nVERDICT: PASS"}
    fake = FakeGH([pr(1)], comments={"11": good, "12": {**good, "body": "VERDICT: PASS"},
                                     "13": {**good, "issue_url": f"https://api.github.com/repos/{PF}/issues/2"}})
    base = ["review", "--repo", PF, "--pr", "1", "--head-sha", H1, "--reviewer", "codex@hp/r1", "--verdict", "PASS"]
    assert run_cli(tmp_path, fake, *base, "--evidence", "free text") == 2
    assert run_cli(tmp_path, fake, *base, "--evidence", comment_url(1, 12)) == 2  # no head SHA / reviewer in body
    assert run_cli(tmp_path, fake, *base, "--evidence", comment_url(1, 13)) == 2  # comment belongs to another PR
    assert run_cli(tmp_path, fake, *base, "--evidence", comment_url(1, 99)) == 2  # not fetchable
    assert g.Ledger(tmp_path / "l.db").init().reviews_for(PF, 1) == []
    assert run_cli(tmp_path, fake, *base, "--evidence", comment_url(1, 11)) == 0
    assert g.Ledger(tmp_path / "l.db").reviews_for(PF, 1)[0]["evidence"] == comment_url(1, 11)


def test_cli_done_needs_github_post_merge_proof_not_envelope_receipt(tmp_path):
    merged = pr(1, state="MERGED", mergeCommit={"oid": M1})
    review = {"issue_url": f"https://api.github.com/repos/{PF}/issues/1",
              "body": f"{H1} Reviewer: codex@hp/r1 VERDICT: PASS"}
    led = g.Ledger(tmp_path / "l.db").init()
    led.record_review(repository=PF, number=1, head_sha=H1, reviewer="codex@hp/r1", verdict="PASS",
                      evidence=comment_url(1, 11))
    env = tmp_path / "task.json"
    env.write_text(json.dumps(task(post_merge={"commit": M1, "exit_code": 0})))  # an agent claim: ignored
    diverged = FakeGH([merged], comments={"11": review}, trees={M1: "1" * 40, H1: "2" * 40})
    assert run_cli(tmp_path, diverged, "task", "complete", str(env)) == 4
    same = FakeGH([merged], comments={"11": review}, trees={M1: "1" * 40, H1: "1" * 40})
    assert run_cli(tmp_path, same, "task", "complete", str(env)) == 0
    assert led.rows("SELECT status FROM tasks")[0]["status"] == "DONE"


def test_cli_deploy_facts_are_fetched_not_claimed(tmp_path, monkeypatch):
    merged = pr(1, state="MERGED", mergeCommit={"oid": M1})
    trees = {M1: "1" * 40, H1: "1" * 40}
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest()))
    policy = {"repositories": [PF], "merge_scope": [PF], "readback_hosts": ["kiosk.example.invalid"]}
    issue1, issue5 = (f"https://api.github.com/repos/{PF}/issues/{n}" for n in (1, 5))
    seen = []

    def readback(url, hosts):
        seen.append((url, tuple(hosts)))
        return M1

    monkeypatch.setattr(cli.GitHub, "readback", staticmethod(readback))

    def complete(task_id, approval_body, approval_issue=issue1, accept_issue=issue1):
        led = g.Ledger(tmp_path / f"{task_id}.db").init()
        led.record_review(repository=PF, number=1, head_sha=H1, reviewer="codex@hp/r1", verdict="PASS", evidence="x")
        env = task(task_id=task_id, kind="DEPLOY", release_manifest=str(mpath),
                   approval={"reference": comment_url(1, 21)},
                   acceptance={"readback_url": "https://kiosk.example.invalid/version", "evidence": comment_url(1, 22)})
        path = tmp_path / f"{task_id}.json"
        path.write_text(json.dumps(env))
        comments = {"21": {"issue_url": approval_issue, "body": approval_body},
                    "22": {"issue_url": accept_issue, "body": f"ACCEPTANCE: PASS {M1}"}}
        pol = tmp_path / "policy.json"
        pol.write_text(json.dumps(policy))
        return cli.main(["--db", str(tmp_path / f"{task_id}.db"), "--policy", str(pol), "task", "complete", str(path)],
                        gh=cli.GitHub(FakeGH([merged], comments=comments, trees=trees)))

    assert complete("d1", "looks fine") == 4  # no APPROVE DEPLOY <commit>
    assert complete("d2", f"APPROVE DEPLOY {M1}", approval_issue=issue5) == 4  # approval on another PR
    assert complete("d3", f"APPROVE DEPLOY {M1}", accept_issue=issue5) == 4  # acceptance on another PR
    assert complete("d4", f"APPROVE DEPLOY {M1}") == 0
    assert seen[-1] == ("https://kiosk.example.invalid/version", ("kiosk.example.invalid",))
    monkeypatch.setattr(cli.GitHub, "readback", staticmethod(lambda url, hosts: H2))  # target reports another revision
    assert complete("d5", f"APPROVE DEPLOY {M1}") == 4


def test_readback_refuses_unlisted_hosts_and_non_exact_revisions(monkeypatch):
    calls = []

    class Res:
        def __init__(self, body):
            self.body = body

        def read(self, n):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    bodies = {"https://ok.example.invalid/a": json.dumps({"revision": M1}).encode(),
              "https://ok.example.invalid/b": f"deployed {M1} soon".encode(),
              "https://ok.example.invalid/c": json.dumps({"note": M1}).encode()}

    def urlopen(url, timeout):
        calls.append(url)
        return Res(bodies[url])

    monkeypatch.setattr(cli._NO_REDIRECT, "open", urlopen)
    hosts = ["ok.example.invalid"]
    assert cli.GitHub.readback("https://internal.example.invalid/a", hosts) is None
    assert cli.GitHub.readback("http://ok.example.invalid/a", hosts) is None
    assert calls == []  # nothing outside the allowlist / https is ever fetched
    assert cli.GitHub.readback("https://ok.example.invalid/a", hosts) == M1
    assert cli.GitHub.readback("https://ok.example.invalid/b", hosts) is None  # SHA in free text is not a revision
    assert cli.GitHub.readback("https://ok.example.invalid/c", hosts) is None
    assert cli.GitHub.readback("https://ok.example.invalid/a", []) is None


def test_readback_never_follows_redirects():
    """A real local HTTP 302 to another host must not be followed."""
    import http.server
    import threading

    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/internal")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    try:
        with pytest.raises(urllib_error()):
            cli._NO_REDIRECT.open(f"http://127.0.0.1:{srv.server_port}/v", timeout=5)
    finally:
        t.join(5)
        srv.server_close()
    assert hits == ["/v"]


def urllib_error():
    import urllib.error
    return urllib.error.URLError


def test_review_source_is_labelled():
    assert assess(pr(), reviews=passed_review())["review_source"] == "ATTESTED"
    assert assess(pr(reviewDecision="APPROVED"))["review_source"] == "GITHUB"
    blocked = assess(pr(reviewDecision="APPROVED"), reviews=[{"head_sha": H1, "verdict": "FAIL"}])
    assert blocked["review"] == "CHANGES_REQUESTED"


def test_cli_offline_inventory_cannot_merge(tmp_path):
    code = cli.main(["--db", str(tmp_path / "l.db"), "--inventory-dir", str(FIXTURE), "reconcile", "--apply-merge"])
    assert code == 5


def test_cli_task_complete_exit_codes(tmp_path):
    merged = pr(1, state="MERGED", mergeCommit={"oid": M1})
    fake = FakeGH([merged])
    env = tmp_path / "task.json"
    env.write_text(json.dumps(task()))
    assert run_cli(tmp_path, fake, "task", "complete", str(env)) == 4  # no review, no post-merge proof
    led = g.Ledger(tmp_path / "l.db")
    assert led.rows("SELECT verdict FROM completions")[0]["verdict"] == "FALSE_DONE"
    dup = tmp_path / "dup.json"
    dup.write_text(json.dumps(task(task_id="t-other")))
    assert run_cli(tmp_path, fake, "task", "register", str(dup)) == 5


def test_policy_file_keeps_mesflow_read_only():
    policy = g.load_policy(ROOT / "config/governance/policy.json")
    assert set(MESFLOW) <= set(policy["repositories"])
    assert not set(MESFLOW) & set(policy["merge_scope"])
    with pytest.raises(g.GovernanceError, match="POLICY_INVALID"):
        bad = ROOT / "config/governance/policy.json"
        data = json.loads(bad.read_text())
        data["merge_scope"].append("hungtranbkit/mesflow")
        tmp = Path(pytest.importorskip("tempfile").mkdtemp()) / "p.json"
        tmp.write_text(json.dumps(data))
        g.load_policy(tmp)


def test_templates_carry_the_enforced_contract():
    contract = (ROOT / "templates/agent-task-contract.md").read_text(encoding="utf-8")
    for field in g.TASK_REQUIRED_FIELDS + g.DEPLOY_REQUIRED_FIELDS:
        assert f'"{field}"' in contract, field
    assert "PR created is not DONE" in contract and "FALSE_DONE" in contract
    handoff = (ROOT / "templates/agent-handoff.md").read_text(encoding="utf-8")
    assert all(f'"{k}"' in handoff for k in ("branch", "head_sha", "next_step"))
    assert "pr_governance.py task complete" in (ROOT / "templates/agent-completion-report.md").read_text(encoding="utf-8")


# ------------------------------------------------------------------ MESFlow read-only acceptance fixture
def test_mesflow_inventory_acceptance(tmp_path):
    """Real MESFlow open-PR inventory (2026-12-04, read-only, sanitized)."""
    source = json.loads((FIXTURE / "SOURCE.json").read_text())
    led = g.Ledger(tmp_path / "l.db").init()
    gh = cli._offline_reader(FIXTURE)
    for repo in MESFLOW:
        led.reconcile(repo, gh.open_prs(repo), protection=gh.protection(repo), now=CAPTURED, merge_scope=frozenset())
    q = led.queue(now=CAPTURED)
    assert len(q) == sum(source["open_prs"].values()) == 21
    assert len({(r["repository"], r["number"]) for r in q}) == 21, "exactly one item per PR"
    by = {(r["repository"].split("/")[1], r["number"]): r for r in q}
    # Nothing is mergeable automatically: no MESFlow branch is protected and none is in scope.
    assert all("BRANCH_UNPROTECTED" in r["merge_blockers"] for r in q)
    assert not any(r["kind"] == "MERGE" for r in q)
    # Aged conflicting PRs from October are surfaced as conflicts.
    for n in (34, 46, 48):
        assert by[("mesflow", n)]["kind"] == "RESOLVE_CONFLICT" and "AGED" in by[("mesflow", n)]["flags"]
    # Stacked drafts wait for their open parent; an orphaned stack must be retargeted.
    assert by[("mesflow", 80)]["kind"] == by[("mesflow", 81)]["kind"] == "WAIT_DEPENDENCY"
    assert by[("mesflow", 80)]["depends_on"] == 79 and by[("mesflow", 86)]["depends_on"] == 85
    assert by[("mesflow", 29)]["kind"] == "RETARGET" and "CI_FAILING" in by[("mesflow", 29)]["flags"]
    # A green, non-draft PR still needs an independent review; never auto-merged.
    assert by[("mesflow", 71)]["kind"] == "REVIEW"
    summary = led.summary()
    assert summary["actionable"] == 17 and summary["unowned_actionable"] == 17 and summary["aged"] == 14
    # Second pass with identical inventory: no duplicates, no new items.
    for repo in MESFLOW:
        s = led.reconcile(repo, gh.open_prs(repo), protection=gh.protection(repo), now=CAPTURED + 120, merge_scope=frozenset())
        assert s["new_items"] == 0
    assert len(led.queue()) == 21


def test_fixture_is_sanitized():
    for f in FIXTURE.glob("mesflow*.json"):
        if f.name.endswith(".protection.json"):
            continue
        for p in json.loads(f.read_text()):
            assert p["title"].endswith(f"PR #{p['number']}")
            assert p["body"] in ("",) or p["body"].lower().startswith("superseded by")
            assert p["headRefName"].split("/")[-1].startswith("b-")


# ------------------------------------------------------------------ UI
def test_governance_page_empty_then_populated(client, monkeypatch, tmp_path):
    db = tmp_path / "gov.sqlite3"
    monkeypatch.setenv("PROJECTFLOW_GOVERNANCE_DB", str(db))
    r = client.get("/governance")
    assert r.status_code == 200 and 'id="governance-empty"' in r.text
    assert client.get("/api/governance/queue").status_code == 404
    led = g.Ledger(db).init()
    gh = cli._offline_reader(FIXTURE)
    led.reconcile("hungtranbkit/mesflow", gh.open_prs("hungtranbkit/mesflow"), protection=gh.protection("hungtranbkit/mesflow"),
                  now=CAPTURED, merge_scope=frozenset())
    page = client.get("/governance")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert 'data-kind="RESOLVE_CONFLICT"' in page.text and "https://github.com/hungtranbkit/mesflow/pull/34" in page.text
    assert 'data-kind="WAIT_DEPENDENCY"' not in page.text  # waiting items hidden by default
    assert 'data-kind="WAIT_DEPENDENCY"' in client.get("/governance?show=all").text
    api = client.get("/api/governance/queue?show=all").json()
    assert api["ok"] and len(api["queue"]) == 13 and api["summary"]["open_items"] == 13
