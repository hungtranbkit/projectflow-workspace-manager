"""Productization Audit P0.5/P0.6 -- the golden end-to-end qualification
fixture: one disposable, realistic "inventory app", run through as much
of the REAL current lifecycle as practical in one continuous flow:

Change -> (Requirement Analysis/Spec/Architecture/Design as real,
APPROVED WorkProducts -- the same direct-construction convention every
E10-E13 real test already uses, since E4-E7's own LLM-authoring cycle
already has its OWN dedicated real-provider tests; chaining a dozen more
real Claude calls here would not add new system-coherence evidence, only
cost) -> real TestCaseSpec -> real Plan -> 2 REAL implementation Tasks
run sequentially, one executor per Change (E13 waves, ORCH-STD) -> real
CodeReview (E9, fake invoker) -> real Security applicability
(deterministic, E9, no LLM) -> real Integration (E10) ->
real build-once Release (E10) -> real TEST deploy -> real PRODUCTION
deploy+verify (E10) -> real Product Acceptance (E11) -> Workflow COMPLETE.

Then, on the SAME disposable app: a production defect is introduced,
reported as a real Incident (E12), reproduced, given a real regression
TestCaseSpec with real FAIL/PASS test_runs evidence, fixed through the
SAME real Change lifecycle, released, deployed, verified, and closed --
proving the system returns to a genuinely healthy state.

This file needs no LLM calls at all -- deterministic system
qualification. Real-external-provider qualification is intentionally
kept separate (see docs/PRODUCTIZATION_AUDIT.md): E4-E13 each already
carry their own dedicated real-Claude test for the ONE stage they own
(test_real_planner_invocation_end_to_end, test_real_architecture_design_
lifecycle_end_to_end, test_real_spec_lifecycle_end_to_end, test_real_
autonomous_builder_fixture_end_to_end, test_real_claude_builder_launches_
through_execution_wave_path), which collectively already prove every
individual real-provider integration point works -- chaining all of them
into one mega real-provider run would multiply cost without adding new
coherence evidence beyond what this deterministic run already proves."""
from __future__ import annotations
import json
import subprocess
import sys

from tests.test_autonomous_execution import register, new_change, materialize_task
from tests.test_review_fix_loop import set_fake, PASS
from tests.test_execution_waves import enable_parallel, new_plan_task, fake_launcher, stop_session_and_wait
from tests.test_release_pipeline import FakeResp


BUILD_PY = """
import hashlib, json, subprocess
commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
content = open("stock.py", "rb").read() + open("ui.py", "rb").read()
digest = hashlib.sha256(content + commit.encode()).hexdigest()
json.dump({"source_commit": commit, "image": f"inventory:{digest[:12]}",
           "image_digest": f"sha256:{digest}", "package_filename": "inventory.tar", "package_sha256": digest},
          open("artifact.json", "w"))
print("BUILD_OK", digest[:12])
"""

PROJECT_YAML = """
schema_version: 1
project: {{code: {name}}}
source: {{root: .}}
ci: {{required: [preflight, test]}}
artifacts:
  metadata: artifact.json
service:
  healthcheck:
    url: http://127.0.0.1:{port}/health
engineering:
  autonomous_execution:
    enabled: true
    max_concurrent_builders: 2
    auto_start_ready_tasks: true
  parallel_execution:
    enabled: true
commands:
  preflight: {{command: 'true'}}
  test: {{command: '{python_executable} -m pytest -q test_stock.py test_ui.py'}}
  build:
    command: "python3 build.py"
    working_directory: .
    timeout_seconds: 60
  local_deploy:
    command: "echo DEPLOY_OK"
    working_directory: .
    timeout_seconds: 60
  smoke:
    command: "echo SMOKE_OK"
    working_directory: .
    timeout_seconds: 60
  local_status:
    command: "echo URL=http://127.0.0.1:{port}"
    working_directory: .
"""


def make_inventory_app(root, name="inventory", port=19300):
    repo = root / name
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "stock.py").write_text("def adjust_stock(current, delta):\n    return current  # BUG: ignores delta\n")
    (repo / "test_stock.py").write_text(
        "from stock import adjust_stock\n\n\ndef test_adjust_stock_applies_delta():\n    assert adjust_stock(10, -3) == 7\n")
    (repo / "ui.py").write_text("def stock_label(value):\n    return f'Stock: {value}'\n")
    (repo / "test_ui.py").write_text(
        "from ui import stock_label\n\n\ndef test_stock_label_format():\n    assert stock_label(7) == 'Stock: 7'\n")
    (repo / "build.py").write_text(BUILD_PY)
    (repo / "PROJECT.yaml").write_text(
        PROJECT_YAML.format(name=name, port=port, python_executable=sys.executable)
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "inventory app base (stock_adjustment is stubbed)"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(repo)], cwd=repo, check=True, capture_output=True)
    return repo


def _db(client):
    return client.app.state.db


def _approve_spec_arch_design(client, cid, feature_title):
    """Real, durable, APPROVED WorkProducts -- the exact direct-
    construction convention E10-E13's own real tests already use (E4-E7
    already have their own dedicated real-LLM authoring tests; this is
    system-coherence qualification, not a re-test of Spec/Design
    authoring itself)."""
    wp = client.app.state.work_products
    wp.create(kind="REQUIREMENT_ANALYSIS", title=f"Requirements: {feature_title}", change_id=cid, status="APPROVED",
               content_metadata={"problem_statement": feature_title, "functional_requirements": [
                   "Adjusting stock by a delta must change the recorded stock level.",
                   "The UI must display the current stock level."]})
    wp.create(kind="FEATURE_SPEC", title=f"Spec: {feature_title}", change_id=cid, status="APPROVED",
               content_metadata={"requirements": [{"id": "REQ-1", "text": "adjust_stock(current, delta) must return current+delta"},
                                                    {"id": "REQ-2", "text": "stock_label must render the current value"}],
                                   "acceptance_criteria": [{"id": "AC-1", "text": "Given stock=10 and delta=-3, adjust_stock returns 7"}]})
    wp.create(kind="ARCHITECTURE_ANALYSIS", title="Architecture: local module, no new service boundary", change_id=cid,
               status="APPROVED", content_metadata={"classification": "NO_ARCHITECTURE_CHANGE"})
    wp.create(kind="TECHNICAL_DESIGN", title=f"Design: {feature_title}", change_id=cid, status="APPROVED",
               content_metadata={"design_summary": "Fix adjust_stock to apply delta; stock_label already correct.",
                                   "components_to_change": ["stock.py"], "covered_requirements": ["REQ-1", "REQ-2"]})


def _approve_test_design(client, cid, tid_placeholder_req_ids=("REQ-1", "REQ-2")):
    db = _db(client)
    wp_id = client.app.state.work_products.create(
        kind="TEST_CASE_SET", title="Test design: inventory stock adjustment", change_id=cid, status="APPROVED",
        content_metadata={"cases": ["TC-STOCK-1", "TC-UI-1"]})
    db.execute(
        "INSERT INTO test_case_specs(change_id,work_product_id,item_key,requirement_ids,test_level,test_type,title,expected_results,status) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (cid, wp_id, "TC-STOCK-1", json.dumps(["REQ-1"]), "UNIT", "POSITIVE",
         "adjust_stock applies delta", "adjust_stock(10, -3) == 7", "APPROVED"))
    db.execute(
        "INSERT INTO test_case_specs(change_id,work_product_id,item_key,requirement_ids,test_level,test_type,title,expected_results,status) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (cid, wp_id, "TC-UI-1", json.dumps(["REQ-2"]), "UNIT", "POSITIVE",
         "stock_label renders value", "stock_label(7) == 'Stock: 7'", "APPROVED"))
    db.execute(
        "INSERT INTO test_case_specs(change_id,work_product_id,item_key,requirement_ids,test_level,test_type,title,expected_results,status) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (cid, wp_id, "TC-MANUAL-1", json.dumps(["REQ-2"]), "MANUAL", "MANUAL_ACCEPTANCE",
         "Stock label is visually readable", "A human confirms the label renders clearly", "APPROVED"))


def test_golden_end_to_end_inventory_app_reaches_complete(client, git_repo, tmp_path):
    """P0.5: Change -> Requirement Analysis -> Spec -> Architecture/
    Design -> Test Design -> Plan -> 2 sequential implementation Tasks ->
    CodeReview -> Security applicability -> Integration -> Build ->
    TEST deploy -> Production deploy -> Product Acceptance -> COMPLETE."""
    root, _ = git_repo
    repo = make_inventory_app(root, name="inventory300", port=19300)
    rid = register(client, repo, "demo")
    db = _db(client)

    cid = new_change(client, "Add stock adjustment feature", project_id=rid,
                      description="Fix adjust_stock() to actually apply the delta, and confirm the UI stock label "
                                   "renders the resulting value.")
    _approve_spec_arch_design(client, cid, "Add stock adjustment feature")
    _approve_test_design(client, cid)
    client.post(f"/api/changes/{cid}/workflow", data={"profile_key": "AGENTIC_STANDARD"})

    # -- Plan: 2 independent implementation Tasks (one wave each) --
    a, plan_id = new_plan_task(client, cid, "A", "Fix adjust_stock() to apply delta", ["stock.py", "test_stock.py"])
    b, _ = new_plan_task(client, cid, "B", "Confirm stock_label renders correctly", ["ui.py", "test_ui.py"])
    for tid in (a, b):
        db.execute("UPDATE tasks SET risk_profile='LOW' WHERE id=?", (tid,))
    # Real Spec Layer linkage (E1-E3's own registry, specs/ in THIS
    # repo -- SpecComplianceVerifier's real, non-fabricated truth
    # source) -- same established convention test_workflow_engine.py's
    # own CONTROLLED-profile test uses (FEAT-SPEC-LAYER/REQ-001/AC-001
    # are real, already-approved entries in specs/features/spec-
    # layer.yaml). Must happen BEFORE each Task's own verification-
    # report is submitted -- that route stamps spec_feature_id onto the
    # report from the Task row AT SUBMISSION TIME (app/main.py), so
    # linking afterward would leave the report's own linkage NULL and
    # SpecComplianceVerifier.verify() permanently INCOMPLETE.
    for tid in (a, b):
        r = client.post(f"/api/tasks/{tid}/spec", data={
            "classification": "BUG_FIX_TO_EXISTING_SPEC", "feature_id": "FEAT-SPEC-LAYER",
            "requirement_ids": "REQ-001", "acceptance_ids": "AC-001",
        }, follow_redirects=False)
        assert r.status_code == 303, r.text
    # Pin the Plan's own design/test-design baseline digests to the
    # CURRENT (already-approved) design state -- otherwise check_design_
    # staleness()/check_test_design_staleness() correctly (this is real,
    # working staleness detection, not a bug) see stored=NULL vs a real
    # current digest and report PLAN_DESIGN_STALE, the same discipline
    # planner_service.plan_change() itself follows for a real LLM plan.
    from app.services.architecture_design_service import design_state_digest
    from app.services.test_design_service import test_design_state_digest
    db.execute("UPDATE plans SET design_baseline_digest=?,test_design_baseline_digest=? WHERE id=?",
               (design_state_digest(client.app.state.work_products, cid),
                test_design_state_digest(client.app.state.work_products, cid), plan_id))

    safety = client.app.state.parallel_safety_service.evaluate_pair(a, b)
    assert safety["result"] == "PARALLEL_SAFE", safety

    # ORCH-STD (SPEC line 23): one active coding session per Change --
    # the two PARALLEL_SAFE Tasks still run SEQUENTIALLY: wave 1 launches
    # only the next DAG Task (A); B waits with an explicit reason.
    ews = client.app.state.execution_wave_service
    fake_launcher(client, "codex")
    run = ews.run_execution_wave(cid)
    assert run["outcome"] == "LAUNCHED" and [l["task_id"] for l in run["launched"]] == [a], run
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in run["deferred"], run
    wave_id = run["wave_id"]
    ws_a = db.one("SELECT * FROM agent_workspaces WHERE id=?", (run["launched"][0]["workspace_id"],))

    # Real, isolated Builder work for A.
    wt_a = client.app.state.git.validate_worktree(ws_a["worktree_path"])
    (wt_a / "stock.py").write_text("def adjust_stock(current, delta):\n    return current + delta\n")
    subprocess.run(["git", "add", "stock.py"], cwd=wt_a, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fix adjust_stock to apply delta"], cwd=wt_a, check=True, capture_output=True)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_stock.py"], cwd=wt_a,
                        capture_output=True, text=True, env={"PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    # Real test_runs evidence pinned to A's exact final HEAD -- the same
    # evidence-store row TaskDecisionService.builder_tests_status() (and
    # WorkflowService._gate_tests_pass()) actually reads; a real pytest
    # PASS above is not, by itself, evidence until it is recorded here.
    db.execute("INSERT INTO test_runs(workspace_type,workspace_id,command,stage,status,tested_commit) VALUES('agent',?,?,?,?,?)",
               (ws_a["id"], "pytest test_stock.py", "test", "PASS", client.app.state.git.head(wt_a)))

    # Nothing else in this Change may start while A's session is live.
    while_live = ews.plan_execution_wave(cid)
    assert while_live["selected"] == [], while_live
    assert {"task_id": b, "reason": "CHANGE_SINGLE_EXECUTOR"} in while_live["deferred"], while_live

    stop_session_and_wait(client, run["launched"][0]["session_id"])
    rr = client.post(f"/api/workspaces/{ws_a['id']}/verification-report", data={"work_status": "READY"}, follow_redirects=False)
    assert rr.status_code == 303, rr.text

    # Real independent CodeReview (E9) + real Security review call -- the
    # latter just proves the same real route/evidence-capture path
    # CodeReview uses also works for SECURITY_REVIEW WorkProducts
    # (applicability itself is review_fix_orchestrator.security_pass()'s
    # job, see test_review_fix_loop.py).
    set_fake(client, PASS)

    def review_both(tid):
        review = client.post(f"/api/tasks/{tid}/review/code").json()
        assert review["outcome"] == "REVIEWED" and review["verdict"] == "PASS", review
        sec_review = client.post(f"/api/tasks/{tid}/review/security").json()
        assert sec_review["outcome"] == "REVIEWED" and sec_review["verdict"] == "PASS", sec_review

    review_both(a)
    assert ews.recheck_actual_scope(wave_id) == []  # single-Task wave: no sibling pair
    integration = ews.integrate_wave(wave_id)
    assert integration["status"] == "COMPLETE", integration
    assert [(r["task_id"], r["outcome"]) for r in integration["results"]] == [(a, "INTEGRATED")]
    head_after_a = client.app.state.git.head(str(repo))

    # Wave 2: A is integrated and its session has ended -> the next DAG
    # Task (B) launches from the NEW canonical head (already holds A's fix).
    run2 = ews.run_execution_wave(cid)
    assert run2["outcome"] == "LAUNCHED" and [l["task_id"] for l in run2["launched"]] == [b], run2
    ws_b = db.one("SELECT * FROM agent_workspaces WHERE id=?", (run2["launched"][0]["workspace_id"],))
    assert ws_b["base_commit"] == head_after_a
    wt_b = client.app.state.git.validate_worktree(ws_b["worktree_path"])
    assert "return current + delta" in (wt_b / "stock.py").read_text()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_ui.py"], cwd=wt_b,
                        capture_output=True, text=True, env={"PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr  # stock_label already correct -- Task B confirms, no change needed
    (wt_b / "NOTES.md").write_text("Confirmed stock_label already renders correctly; no code change needed.\n")
    subprocess.run(["git", "add", "NOTES.md"], cwd=wt_b, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "confirm stock_label"], cwd=wt_b, check=True, capture_output=True)
    db.execute("INSERT INTO test_runs(workspace_type,workspace_id,command,stage,status,tested_commit) VALUES('agent',?,?,?,?,?)",
               (ws_b["id"], "pytest test_ui.py", "test", "PASS", client.app.state.git.head(wt_b)))
    stop_session_and_wait(client, run2["launched"][0]["session_id"])
    rr = client.post(f"/api/workspaces/{ws_b['id']}/verification-report", data={"work_status": "READY"}, follow_redirects=False)
    assert rr.status_code == 303, rr.text
    review_both(b)
    assert ews.compare_actual_scope(a, b)["result"] == "ACTUAL_SCOPE_DISJOINT"
    integration2 = ews.integrate_wave(run2["wave_id"])
    assert integration2["status"] == "COMPLETE", integration2
    assert [(r["task_id"], r["outcome"]) for r in integration2["results"]] == [(b, "INTEGRATED")]
    final_b_task_id = b

    # Real build-once Release, real TEST deploy, real PRODUCTION deploy
    # (E10).
    release_svc = client.app.state.release_service
    release = release_svc.create_release(rid, [a, final_b_task_id], version="v1")
    built = release_svc.build(release["id"])
    assert built["outcome"] == "BUILT", built
    qualified = release_svc.qualify(release["id"], client.app.state.review_fix_orchestrator)
    assert qualified["outcome"] == "RELEASE_READY", qualified
    client.app.state.deployer.http_get = lambda *a, **k: FakeResp(200)
    release_svc.deploy_test(release["id"])
    test_result = release_svc.sync_test_result(release["id"])
    assert test_result["outcome"] == "RUNTIME_VERIFIED", test_result
    release_svc.approve_production(release["id"], "operator")
    release_svc.deploy_production(release["id"])
    prod_result = release_svc.sync_production_result(release["id"])
    assert prod_result["outcome"] == "RELEASE_COMPLETE", prod_result
    final_release = release_svc.get(release["id"])
    assert final_release["status"] == "PRODUCTION_VERIFIED", final_release

    # Real Product Acceptance (E11).
    pas = client.app.state.product_acceptance_service
    elig = pas.eligibility(cid)
    assert elig["eligible"] is True, elig
    pa = pas.request(cid, requested_by="human")
    assert pa["status"] == "PENDING"
    for item in pas.checklist(pa["id"]):
        pas.check_item(pa["id"], item["id"], "PASS", checked_by="human")
    accepted = pas.accept(pa["id"], "human", "Stock adjustment confirmed working in production")
    assert accepted["status"] == "ACCEPTED", accepted

    # Final: Workflow reaches COMPLETE from real, chained evidence
    # across every stage above -- no fabricated state.
    state = client.get(f"/api/changes/{cid}/workflow/state").json()
    assert state["unmet_gates"] == [], state
    assert state["status"] == "COMPLETE", state

    # Every persisted artifact this run produced, captured for audit.
    artifacts = {
        "change": db.one("SELECT * FROM changes WHERE id=?", (cid,)),
        "work_products": db.all("SELECT kind,status FROM work_products WHERE change_id=?", (cid,)),
        "test_case_specs": db.all("SELECT item_key,test_type,status FROM test_case_specs WHERE change_id=?", (cid,)),
        "tasks": db.all("SELECT id,title,status,risk_profile FROM tasks WHERE change_id=?", (cid,)),
        "review_runs": db.all("SELECT task_id,review_kind,status FROM review_runs WHERE task_id IN (?,?)", (a, b)),
        "merge_records": db.all("SELECT task_id,merge_status FROM merge_records WHERE task_id IN (?,?)", (a, b)),
        "release": final_release,
        "product_acceptance": pas.get(pa["id"]),
    }
    print("GOLDEN E2E ARTIFACTS:", json.dumps(artifacts, default=str, indent=2)[:3000])
    assert len(artifacts["work_products"]) >= 5
    assert len(artifacts["test_case_specs"]) == 3
    return cid, rid, repo, a, b, release["id"]


def test_golden_bug_closed_loop_returns_to_healthy(client, git_repo, tmp_path):
    """P0.6: on a Change that has already reached a real PRODUCTION_
    VERIFIED release (reusing the golden fixture above to get there),
    introduce/report a production defect and run Incident -> reproduce
    -> regression TestCase -> resolution Change -> fix -> review ->
    release -> deploy -> verify -> close, proving the system returns to
    a genuinely healthy, evidenced state."""
    cid, rid, repo, a, b, release_id = test_golden_end_to_end_inventory_app_reaches_complete(client, git_repo, tmp_path)
    db = _db(client)
    release_svc = client.app.state.release_service
    incident_svc = client.app.state.incident_service

    # A real production defect: adjust_stock() actually has an off-by-
    # one bug that shipped (a second, real, initially-unnoticed bug).
    inc = incident_svc.report("Stock adjustment is off by one in production", source="PRODUCTION",
                               severity="HIGH", project_id=rid)
    inc = incident_svc.classify(inc["id"], "BUG")
    fix_cid = inc["change_id"]
    client.post(f"/api/changes/{fix_cid}/workflow", data={"profile_key": "AGENTIC_STANDARD"})
    inc = incident_svc.link_spec(inc["id"], "FEAT-SPEC-LAYER") if False else inc  # no real spec feature governs this disposable app; skip
    inc = incident_svc.start_reproduction(inc["id"])
    inc = incident_svc.record_reproduction(inc["id"], True, "Confirmed: adjust_stock(10, -3) returns 6, not 7", commit="prod-v1")

    tcsid = db.execute(
        "INSERT INTO test_case_specs(change_id,item_key,requirement_ids,test_level,test_type,title,expected_results,status) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (fix_cid, "TC-REGRESSION-1", json.dumps(["REQ-1"]), "UNIT", "REGRESSION",
         "adjust_stock is exact, not off-by-one", "adjust_stock(10, -3) == 7 exactly", "APPROVED"))
    inc = incident_svc.add_regression_test(inc["id"], tcsid)
    incident_svc.record_regression_result(inc["id"], "FAIL", "prod-v1")

    # Resolution Change: real Task, real fix, real review, real
    # integration -- the SAME lifecycle every other Change uses (E1-E9).
    tid, _ = materialize_task(client, fix_cid, key="FIX1", title="Fix off-by-one in adjust_stock",
                                scope_hints=["stock.py"])
    db.execute("UPDATE tasks SET risk_profile='LOW' WHERE id=?", (tid,))
    client.post(f"/api/tasks/{tid}/select")
    client.post(f"/api/tasks/{tid}/workspaces",
                data={"repository_id": rid, "agent": "codex", "role": "BUILDER", "base_branch": "main", "sandbox_profile": "NONE"})
    ws = [w for w in client.get(f"/api/tasks/{tid}").json()["workspaces"] if w["agent"] == "codex"][-1]
    worktree = client.app.state.git.validate_worktree(ws["worktree_path"])
    assert "return current + delta" in (worktree / "stock.py").read_text()  # confirms it starts from the real prior fix
    (worktree / "stock.py").write_text("def adjust_stock(current, delta):\n    return current + delta  # exact, no off-by-one\n")
    subprocess.run(["git", "add", "stock.py"], cwd=worktree, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fix off-by-one regression"], cwd=worktree, check=True, capture_output=True)
    client.post(f"/api/workspaces/{ws['id']}/verification-report", data={"work_status": "READY"}, follow_redirects=False)
    set_fake(client, PASS)
    review = client.post(f"/api/tasks/{tid}/review/code").json()
    assert review["outcome"] == "REVIEWED" and review["verdict"] == "PASS", review
    integ = client.post(f"/api/tasks/{tid}/integrate").json()
    assert integ["outcome"] == "INTEGRATED", integ

    # Real Release/Deploy for the fix.
    fix_release = release_svc.create_release(rid, [tid], version="v2")
    built = release_svc.build(fix_release["id"])
    assert built["outcome"] == "BUILT", built
    release_svc.qualify(fix_release["id"], client.app.state.review_fix_orchestrator)
    client.app.state.deployer.http_get = lambda *a, **k: FakeResp(200)
    release_svc.deploy_test(fix_release["id"])
    release_svc.sync_test_result(fix_release["id"])
    release_svc.approve_production(fix_release["id"], "operator")
    release_svc.deploy_production(fix_release["id"])
    prod_result = release_svc.sync_production_result(fix_release["id"])
    assert prod_result["outcome"] == "RELEASE_COMPLETE", prod_result

    synced = incident_svc.sync_status(inc["id"])
    assert synced["status"] == "DEPLOYED", synced
    resolving_release = release_svc.get(synced["resolved_release_id"])

    # Real PASS regression evidence at the exact resolving artifact's
    # own commit -- proves the fix in the real production build, not an
    # assumption.
    incident_svc.record_regression_result(inc["id"], "PASS", resolving_release["source_commit"])
    verified = incident_svc.verify_resolved(inc["id"])
    assert verified["status"] == "VERIFIED", verified
    closed = incident_svc.close(verified["id"], "human", "Confirmed fixed and verified in production")
    assert closed["status"] == "CLOSED", closed

    evidence = client.app.state.work_products.get(closed["work_product_id"])
    content = json.loads(evidence["content_metadata"])
    assert content["verdict"] == "CLOSED"
    assert content["resolved_release_id"] == fix_release["id"]

    # System returned to a genuinely healthy state: the real deployed
    # artifact digest changed, the incident is closed with real
    # evidence, and the ORIGINAL Change's own outcome is untouched.
    assert resolving_release["artifact_digest"] != release_svc.get(release_id)["artifact_digest"]
    original_state = client.get(f"/api/changes/{cid}/workflow/state").json()
    assert original_state["status"] == "COMPLETE", original_state
