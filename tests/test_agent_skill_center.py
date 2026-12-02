import json
from pathlib import Path
import shutil

import pytest

from app.services.agent_skill_center import (
    EVENT, catalog_view, delivery_receipt, recent_delivery_receipts, record_delivery_receipt,
)
from app.services.agent_skill_routing import FLAG, ROOT, builder_skill_lines


def test_catalog_and_flag(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    v = catalog_view()
    assert v["available"] and not v["pilot_enabled"]
    assert len(v["skills"]) == 6
    assert {r["id"] for r in v["skills"] if r["pilot_route"]} == {"fix-blocker", "esp32-acceptance"}
    monkeypatch.setenv(FLAG, "1")
    assert catalog_view()["pilot_enabled"]


def test_catalog_unavailable(tmp_path):
    assert not catalog_view(tmp_path)["available"]
    assert catalog_view(tmp_path)["skills"] == []


def test_catalog_rejects_symlink(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    skills = tmp_path / ".agents/skills"
    skills.mkdir(parents=True)
    for name in ("fix-blocker", "esp32-acceptance", "session-cleanup", "merge-deploy", "knowledge-save", "wayfinder"):
        shutil.copytree(ROOT / ".agents/skills" / name, skills / name)
    p = skills / "fix-blocker/SKILL.md"
    external = tmp_path / "external.md"
    p.rename(external)
    p.symlink_to(external)
    assert not catalog_view(tmp_path)["available"]


def test_receipt_matches_actual_guidance_and_prompt(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    metadata = {}
    assert builder_skill_lines("Sửa lỗi ESP32", "codex", receipt=metadata)
    assert metadata["skill_id"] == "esp32-acceptance"
    class DB:
        def event(self, kind, sid, action, details):
            assert (kind, sid, action) == ("agent_session", 4, EVENT)
            self.details = details
    db = DB()
    record_delivery_receipt(db, 4, metadata, "actual prompt")
    data = json.loads(db.details)
    row = {"details": db.details, "session_id": 4, "workspace_id": 3,
           "repo_name": "test", "agent": "codex", "session_status": "IDLE",
           "prompt_status": "DELIVERED", "delivered_at": "2026-12-01",
           "prompt_sha256": data["prompt_sha256"]}
    assert delivery_receipt(row)["skill_id"] == "esp32-acceptance"
    assert delivery_receipt({**row, "prompt_sha256": "a"*64}) is None
    assert delivery_receipt({**row, "prompt_status": "FAILED"}) is None
    assert delivery_receipt({**row, "details": "Skill: fix-blocker v1.0.0"}) is None
    assert delivery_receipt({**row, "details": json.dumps({**data, "match_reason": "<script>"})}) is None


def test_empty_scope_never_queries():
    class DB:
        def all(self, *args):
            raise AssertionError("must not query")
    assert recent_delivery_receipts(DB(), set()) == []


def test_query_filters_scope_before_limit():
    class DB:
        def all(self, sql, args):
            assert "w.repository_id IN (?,?)" in sql
            assert sql.index("w.repository_id IN") < sql.index("LIMIT 100")
            assert args == (EVENT, EVENT, 4, 8)
            return []
    assert recent_delivery_receipts(DB(), {8, 4}) == []


def test_center_route_has_real_catalog_and_empty_receipts(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    r = client.get("/skills")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert "projectflow-ops" in r.text
    assert "fix-blocker" in r.text and "knowledge-save" in r.text
    assert "Pilot OFF" in r.text
    assert "Chưa có receipt giao skill được xác minh" in r.text
