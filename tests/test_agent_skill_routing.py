import json
import shutil

import pytest

from app.services.agent_skill_routing import (
    FLAG, ROOT, builder_skill_lines, select_builder_skill,
)


def test_disabled_by_default_and_exact_opt_in(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    assert builder_skill_lines("fix blocker", "codex") == []
    monkeypatch.setenv(FLAG, "true")
    assert builder_skill_lines("fix blocker", "codex") == []


@pytest.mark.parametrize("title,provider,expected", [
    ("Fix blocker B09", "codex", "fix-blocker"),
    ("Sửa lỗi lặp lại", "claude", "fix-blocker"),
    ("Sửa lỗi ESP32 GM65", "codex", "esp32-acceptance"),
    ("UART regression", "claude", "esp32-acceptance"),
    ("blockersome unrelated", "codex", None),
    ("metadata import", "codex", None),
    ("Deploy release", "codex", None),
    ("Session cleanup", "claude", None),
    ("Save runbook", "codex", None),
    ("fix blocker", "gemini", None),
    ("../../etc/passwd", "codex", None),
])
def test_routing(title, provider, expected):
    chosen = select_builder_skill(title, provider)
    assert (chosen[0] if chosen else None) == expected


def test_enabled_contains_reviewed_workflow_and_boundaries(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    text = "\n".join(builder_skill_lines("Sửa lỗi ESP32", "codex"))
    assert "esp32-acceptance v1.0.0" in text
    assert "Source SHA-256:" in text
    assert "selected, not execution evidence" in text
    assert "must not merge, deploy, delete sessions, flash devices" in text
    assert "Verify which node physically hosts" in text


@pytest.fixture
def checkout(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copyfile(ROOT / "config/agent_skills_registry.json", tmp_path / "config/agent_skills_registry.json")
    dest = tmp_path / ".agents/skills/fix-blocker"
    dest.mkdir(parents=True)
    shutil.copyfile(ROOT / ".agents/skills/fix-blocker/SKILL.md", dest / "SKILL.md")
    return tmp_path


@pytest.mark.parametrize("corruption", ["version", "duplicate", "path", "provider", "malformed"])
def test_fail_safe_catalog(monkeypatch, checkout, corruption):
    monkeypatch.setenv(FLAG, "1")
    path = checkout / "config/agent_skills_registry.json"
    data = json.loads(path.read_text())
    row = next(row for row in data["skills"] if row["id"] == "fix-blocker")
    if corruption == "version":
        row["version"] = "9.0.0"
    elif corruption == "duplicate":
        data["skills"].append(row)
    elif corruption == "path":
        row["id"] = "../../outside"
    elif corruption == "provider":
        row["providers"] = []
    path.write_text("{" if corruption == "malformed" else json.dumps(data))
    assert builder_skill_lines("Fix blocker", "codex", root=checkout) == []


def test_fail_safe_symlink(monkeypatch, checkout):
    monkeypatch.setenv(FLAG, "1")
    source = checkout / ".agents/skills/fix-blocker/SKILL.md"
    outside = checkout / "outside.md"
    source.rename(outside)
    source.symlink_to(outside)
    assert builder_skill_lines("Fix blocker", "codex", root=checkout) == []
