"""Wayfinder integration acceptance: pinned upstream provenance, existing
skills registry, read-only adapter over the real #97 B01-B27 tracker,
existing dispatch gate (fail closed when absent), feature flag/rollback and
the dashboard surface."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import pytest

from app.services import wayfinder_adapter as wf
from app.services.agent_skill_center import catalog_view
from app.services.agent_skill_routing import FLAG as BUILDER_FLAG, ROOT, builder_skill_lines, select_builder_skill
from scripts.build_agent_skills_plugin import build_plugin, read_catalog

SKILL_DIR = ROOT / ".agents/skills/wayfinder"
FIXTURE = Path(__file__).parent / "fixtures/wayfinder/issue-97-body.md"
FIXTURE_SHA = "2c27d098d3abf019e07f92ec32bbc42cc525e0c4aa7f83a0618b24550e93f29e"
REPO = "hungtranbkit/projectflow-workspace-manager"
PIN = "fe3b143d813e0d9f0b22531e4e4c5f239745d643"


def body97() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def h(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- upstream pin
def test_vendored_upstream_is_byte_exact_and_pinned():
    meta = json.loads((SKILL_DIR / "UPSTREAM.json").read_text())
    assert meta["repository"] == "https://github.com/mattpocock/skills"
    assert meta["commit"] == PIN and meta["license"] == "MIT"
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    start, end = "<!-- BEGIN UPSTREAM BODY -->\n", "<!-- END UPSTREAM BODY -->"
    body = skill.split(start, 1)[1].split(end, 1)[0]
    assert h(body) == meta["body_sha256"]
    # Reconstruct the exact upstream file from its recorded front matter.
    assert h("---\n" + meta["front_matter"] + "---\n" + body) == meta["file_sha256"]
    lic = (SKILL_DIR / "LICENSE.upstream").read_text(encoding="utf-8")
    assert h(lic) == meta["license_sha256"] and lic.startswith("MIT License")
    assert lic in skill  # MIT notice travels with the packaged SKILL.md
    yaml = (SKILL_DIR / "agents/openai.yaml").read_bytes()
    assert hashlib.sha256(yaml).hexdigest() == meta["agents_openai_yaml_sha256"]
    assert b"allow_implicit_invocation: false" in yaml


def test_skill_is_operator_invoked_only():
    header = (SKILL_DIR / "SKILL.md").read_text().split("---\n", 2)[1]
    assert "disable-model-invocation: true\n" in header
    assert 'version: "1.0.0"\n' in header


# ---------------------------------------------------------------- existing registry
def test_registered_in_existing_catalog_not_routed(monkeypatch):
    monkeypatch.delenv(BUILDER_FLAG, raising=False)
    view = catalog_view()
    assert view["available"]
    row = next(r for r in view["skills"] if r["id"] == "wayfinder")
    assert row["pilot_route"] is False
    catalog = json.loads((ROOT / "config/agent_skills_registry.json").read_text())
    entry = next(e for e in catalog["skills"] if e["id"] == "wayfinder")
    assert entry["upstream"]["commit"] == PIN
    for title in ("wayfinder", "Wayfinder chart blockers", "decision map for B01-B27"):
        hit = select_builder_skill(title, "codex")
        assert hit is None or hit[0] != "wayfinder"
    monkeypatch.setenv(BUILDER_FLAG, "1")
    assert builder_skill_lines("wayfinder decision map", "codex") == []


def test_portable_plugin_includes_wayfinder(tmp_path):
    _, sources = read_catalog()
    assert "wayfinder" in sources
    out = build_plugin(tmp_path / "pkg")
    assert (out / "skills/wayfinder/SKILL.md").read_bytes() == (SKILL_DIR / "SKILL.md").read_bytes()
    alias = ROOT / ".claude/skills/wayfinder"
    assert alias.is_symlink() and (alias / "SKILL.md").resolve() == (SKILL_DIR / "SKILL.md").resolve()


# ---------------------------------------------------------------- adapter on the real 27 blockers
def test_real_issue_97_dry_run():
    body = body97()
    assert h(body) == FIXTURE_SHA
    plan = wf.dry_run(body, repository=REPO, issue=97)
    assert plan["writes"] == [] and plan["mode"] == "dry-run"
    assert plan["integrity"] == {"expected": 27, "parsed": 27, "missing": [], "unexpected": [],
                                 "duplicates": [], "ok": True}
    assert plan["counts"] == {"total": 27, "closed": 15, "open": 12, "frontier": 8, "blocked": 4, "edges": 7}
    assert plan["frontier"] == ["B06", "B09", "B10", "B14", "B18", "B21", "B22", "B25"]
    assert plan["blocked"] == ["B11", "B24", "B26", "B27"]
    assert plan["cycles"] == [] and plan["overlay"]["edges_rejected"] == []
    by = {t["id"]: t for t in plan["tickets"]}
    assert by["B26"]["blocked_by"] == ["B25"]  # R1-04 alias in its own lane
    assert by["B24"]["waiting_on"] == ["B22"]  # B23 is already decided
    assert by["B27"]["waiting_on"] == ["B25", "B26"]
    assert by["B21"]["alias"] == "R0-04" and by["B25"]["alias"] == "R1-04"
    # B13's acceptance evidence mentions B12/B16/B20; evidence is not a dependency.
    assert by["B13"]["blocked_by"] == []
    assert {"ticket": "B26", "reference": "R1-06", "line": by["B26"]["line"]} in plan["unresolved_references"]
    edge = next(e for e in plan["edges"] if e["ticket"] == "B11" and e["blocked_by"] == "B10")
    assert edge["basis"] == "reviewed_overlay" and edge["evidence"] in body
    assert plan["source"]["body_sha256"] == FIXTURE_SHA
    assert plan["upstream"]["commit"] == PIN
    md = plan["map_markdown"]
    for heading in ("## Destination", "## Notes", "## Decisions so far", "## Not yet specified", "## Out of scope"):
        assert heading in md
    assert "independent review incomplete (B10)" in md  # refer by name, id rides inside


def test_stale_overlay_quote_is_rejected(tmp_path):
    overlay = json.loads((ROOT / "config/wayfinder/hungtranbkit__projectflow-workspace-manager__97.json").read_text())
    (tmp_path / "hungtranbkit__projectflow-workspace-manager__97.json").write_text(json.dumps(overlay))
    body = body97().replace("after contract/manifest review", "after review")
    plan = wf.dry_run(body, repository=REPO, issue=97, overlay_dir=tmp_path)
    rejected = {(r["ticket"], r["blocked_by"], r["reason"]) for r in plan["overlay"]["edges_rejected"]}
    assert ("B24", "B22", "STALE_EVIDENCE") in rejected and ("B24", "B23", "STALE_EVIDENCE") in rejected
    assert "B24" in plan["frontier"]  # no guessed edge survives


SYNTH = """## A
- [x] **B01 / P0 — R1-01 schema (done).** #5. text
- [ ] **B02 / P1 — mapper.** #5 R1-01 and B03. **Accepted** mentions B01 as evidence.
- [ ] **B03 / P1 — adapter.** B02.
- [ ] **B04 / P0 — lone.** #7.
"""


def test_cycle_and_integrity_fail_closed():
    g = wf.build_graph(SYNTH, {"expected_ids": ["B01", "B02", "B03", "B04", "B05"]})
    assert g["cycles"] and set(g["cycles"][0]) == {"B02", "B03"}
    states = {t["id"]: t["state"] for t in g["tickets"]}
    # Integrity failed (cycle + missing B05), so the frontier is withheld.
    assert states == {"B01": "decided", "B02": "cycle", "B03": "cycle", "B04": "withheld"}
    assert g["integrity"]["missing"] == ["B05"] and g["integrity"]["ok"] is False
    assert g["frontier"] == [] and g["frontier_withheld"] is True


def test_untrusted_input_bounds():
    with pytest.raises(wf.WayfinderError):
        wf.parse_tracker("x" * (wf.MAX_BODY + 1))
    with pytest.raises(wf.WayfinderError):
        wf.dry_run(SYNTH, repository="../../etc", issue=1)
    with pytest.raises(wf.WayfinderError):
        wf.dry_run(SYNTH, repository=REPO, issue=0)


# ---------------------------------------------------------------- existing dispatch gate
def test_dispatch_fails_closed_without_gate():
    d = wf.dry_run(body97(), repository=REPO, issue=97)["dispatch"]
    assert d["gate"] == "UNAVAILABLE"
    assert all(r == {"ready": False, "code": "DISPATCH_GATE_UNAVAILABLE"} for r in d["results"].values())


def test_dispatch_uses_gate_verdict_and_contains_errors():
    seen = []

    class Gate:
        def evaluate(self, task):
            seen.append(task["title"])
            if task["title"].startswith("B09"):
                raise RuntimeError("boom")
            return {"ready": False, "code": "SPEC_REQUIRED"}

    d = wf.dry_run(body97(), repository=REPO, issue=97, gate=Gate())["dispatch"]
    assert d["gate"] == "Gate" and len(seen) == 8
    assert d["results"]["B09"] == {"ready": False, "code": "GATE_ERROR", "error": "RuntimeError"}
    assert d["results"]["B06"] == {"ready": False, "code": "SPEC_REQUIRED"}


def test_real_task_dispatch_gate_refuses_decision_tickets(client):
    gate_mod = pytest.importorskip("app.services.task_dispatch_gate")
    gate = gate_mod.TaskDispatchGate(client.app.state.spec_gate)
    d = wf.dry_run(body97(), repository=REPO, issue=97, gate=gate)["dispatch"]
    assert d["gate"] == "TaskDispatchGate"
    assert d["results"] and not any(r["ready"] for r in d["results"].values())


# ---------------------------------------------------------------- flag, CLI, snapshot
def test_flag_is_exact_opt_in(monkeypatch):
    for value in ("", "1", "true", "apply", "DRY-RUN", " dry-run"):
        monkeypatch.setenv(wf.FLAG, value)
        assert wf.mode() == "off"
    monkeypatch.setenv(wf.FLAG, "dry-run")
    assert wf.mode() == "dry-run"


def test_cli_body_file_is_offline_and_stores_snapshot(tmp_path, monkeypatch, capsys):
    import scripts.wayfinder_dry_run as cli

    def no_network(*a, **k):
        raise AssertionError("must not call gh with --body-file")

    monkeypatch.setattr(cli.subprocess, "run", no_network)
    rc = cli.main(["--repo", REPO, "--issue", "97", "--body-file", str(FIXTURE), "--state-dir", str(tmp_path)])
    assert rc == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["counts"]["total"] == 27 and plan["writes"] == []
    snap = wf.read_snapshot(tmp_path)
    assert snap["body_sha256"] == FIXTURE_SHA and snap["issue"] == 97


def test_tampered_snapshot_is_rejected(tmp_path):
    path = wf.write_snapshot(tmp_path, repository=REPO, issue=97, body=body97(), url="u",
                             fetched_at="2026-12-02T00:00:00Z", updated_at=None)
    data = json.loads(path.read_text())
    data["body"] = data["body"].replace("- [ ] **B09", "- [x] **B09")
    path.write_text(json.dumps(data))
    assert wf.read_snapshot(tmp_path) is None
    path.unlink()
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    path.symlink_to(target)
    assert wf.read_snapshot(tmp_path) is None


# ---------------------------------------------------------------- dashboard
def test_dashboard_hidden_when_flag_off(client, monkeypatch):
    monkeypatch.delenv(wf.FLAG, raising=False)
    assert client.get("/skills/wayfinder").status_code == 404
    assert client.get("/api/wayfinder/dry-run").status_code == 404
    assert "/skills/wayfinder" not in client.get("/skills").text


def test_dashboard_renders_real_tracker(client, monkeypatch):
    monkeypatch.setenv(wf.FLAG, "dry-run")
    state_dir = client.app.state.settings.state_dir
    empty = client.get("/skills/wayfinder")
    assert empty.status_code == 200 and 'id="wayfinder-empty"' in empty.text
    assert client.get("/api/wayfinder/dry-run").json()["code"] == "NO_VALID_SNAPSHOT"
    assert state_dir is not None
    wf.write_snapshot(state_dir, repository=REPO, issue=97, body=body97(),
                      url=f"https://github.com/{REPO}/issues/97", fetched_at="2026-12-02T10:00:00Z",
                      updated_at="2026-12-02T09:12:44Z")
    page = client.get("/skills/wayfinder")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert page.text.count('data-ticket="B') == 27
    assert page.text.count('data-state="frontier"') == 8
    assert 'id="wayfinder-frontier-count">8<' in page.text
    assert "/skills/wayfinder" in client.get("/skills").text
    api = client.get("/api/wayfinder/dry-run").json()
    assert api["ok"] and api["plan"]["writes"] == [] and api["plan"]["source"]["body_sha256"] == FIXTURE_SHA
    # The service wires the real TaskDispatchGate (#110). Decision tickets
    # carry no FeatureSpec or V2 contract, so every frontier ticket is
    # refused, and the dry-run creates no Task or session.
    dispatch = api["plan"]["dispatch"]
    assert dispatch["gate"] == "TaskDispatchGate"
    assert sorted(dispatch["results"]) == ["B06", "B09", "B10", "B14", "B18", "B21", "B22", "B25"]
    assert {r["ready"] for r in dispatch["results"].values()} == {False}
    assert {r["code"] for r in dispatch["results"].values()} == {"SPEC_REQUIRED"}
    db = client.app.state.db
    assert db.one("SELECT COUNT(*) n FROM tasks")["n"] == 0
    assert db.one("SELECT COUNT(*) n FROM agent_sessions")["n"] == 0


def test_dashboard_requires_login_in_auth_mode(git_repo, tmp_path, monkeypatch):
    from tests.test_b03_authz import auth_client
    monkeypatch.setenv(wf.FLAG, "dry-run")
    root, _ = git_repo
    c = auth_client(root, tmp_path)
    r = c.get("/skills/wayfinder", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/auth/login"
    assert c.get("/api/wayfinder/dry-run").status_code == 401


# ---------------------------------------------------------------- review regressions
def test_hostile_lines_parse_in_linear_time():
    import time
    for body in ("- [ ] **B01 / P1" + " \u2014 " * 52000, "x \u2014 " * 52000,
                 "- [ ] **B01 / P1 \u2014 " + "a" * (wf.MAX_BODY - 64)):
        start = time.monotonic()
        wf.build_graph(body[: wf.MAX_BODY // 3])
        assert time.monotonic() - start < 2.0
    dup = "\n".join("- [ ] **B01 / P1 \u2014 dup.** #1." for _ in range(8000))
    start = time.monotonic()
    g = wf.build_graph(dup)
    assert time.monotonic() - start < 2.0 and g["integrity"]["duplicates"] == ["B01"]


def test_parser_matches_previous_semantics_on_real_tracker():
    tickets = wf.parse_tracker(body97())
    assert len(tickets) == 27
    b26 = next(t for t in tickets if t["id"] == "B26")
    assert b26["priority"] == "P0" and b26["priority_note"] == "at private API boundary"
    assert b26["title"].startswith("authorization/source/sensitive data proof missing")
    assert wf._match_item("- [ ] **B01 / P1 *x \u2014 t**") is None  # '*' before separator
    assert wf._match_item("- [ ] **B01 / P1 \u2014 no close") is None


def test_non_ascii_snapshot_round_trips(tmp_path):
    body = "\u01b0" * (wf.MAX_BODY // 2 - 16)  # ~2 bytes each in UTF-8
    wf.write_snapshot(tmp_path, repository=REPO, issue=97, body=body, url="u", fetched_at="t", updated_at=None)
    assert wf.read_snapshot(tmp_path)["body"] == body
    assert not list((tmp_path / "wayfinder").glob("*.tmp"))
    with pytest.raises(wf.WayfinderError):
        wf.write_snapshot(tmp_path, repository=REPO, issue=0, body="x", url="u", fetched_at="t", updated_at=None)


def test_duplicate_ids_withhold_frontier_and_dispatch():
    body = """- [ ] **B01 / P1 \u2014 first.** B02.
- [ ] **B02 / P1 \u2014 open.** #1.
- [x] **B02 / P1 \u2014 forged closed copy.** #1.
"""
    seen = []

    class Gate:
        def evaluate(self, task):
            seen.append(task)
            return {"ready": True}

    plan = wf.dry_run(body, repository=REPO, issue=5, gate=Gate())
    by = {t["id"]: t for t in plan["tickets"]}
    assert by["B02"]["status"] == "open" and by["B02"]["title"] == "open"  # first occurrence wins
    assert by["B01"]["state"] == "blocked"
    assert plan["integrity"]["ok"] is False and plan["frontier_withheld"] is True
    assert plan["frontier"] == [] and plan["dispatch"]["results"] == {} and seen == []


def test_every_cycle_member_is_marked():
    body = """- [ ] **B01 / P1 \u2014 a.** B02 B04.
- [ ] **B02 / P1 \u2014 b.** B03.
- [ ] **B03 / P1 \u2014 c.** B01.
- [ ] **B04 / P1 \u2014 d.** B02.
- [ ] **B05 / P1 \u2014 e.** B04.
"""
    g = wf.build_graph(body)
    states = {t["id"]: t["state"] for t in g["tickets"]}
    assert states["B04"] == "cycle" and {states[i] for i in ("B01", "B02", "B03")} == {"cycle"}
    assert states["B05"] == "blocked" and g["integrity"]["ok"] is False and g["frontier"] == []


def test_dashboard_link_only_for_github(client, monkeypatch):
    monkeypatch.setenv(wf.FLAG, "dry-run")
    wf.write_snapshot(client.app.state.settings.state_dir, repository=REPO, issue=97, body=body97(),
                      url="javascript:alert(1)", fetched_at="t", updated_at=None)
    page = client.get("/skills/wayfinder").text
    assert 'href="javascript:' not in page
