import json
from pathlib import Path
import shutil

import pytest

from scripts.build_agent_skills_plugin import ROOT, build_plugin, read_catalog


EXPECTED = {"fix-blocker", "session-cleanup", "merge-deploy", "esp32-acceptance", "knowledge-save", "wayfinder", "unicode-audit"}


def test_catalog_and_provider_aliases():
    plugin, sources = read_catalog()
    assert plugin["name"] == "projectflow-ops"
    assert set(sources) == EXPECTED
    for name, text in sources.items():
        canonical = ROOT / ".agents/skills" / name / "SKILL.md"
        alias = ROOT / ".claude/skills" / name
        assert alias.is_symlink()
        assert (alias / "SKILL.md").resolve() == canonical.resolve()
        assert (alias / "SKILL.md").read_text(encoding="utf-8") == text


def test_portable_package(tmp_path):
    output = build_plugin(tmp_path / "projectflow-ops")
    manifest = json.loads((output / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "projectflow-ops"
    assert manifest["version"] == "1.0.0"
    assert manifest["$schema"].startswith("https://agent-plugins.org/")
    assert {x.name for x in (output / "skills").iterdir()} == EXPECTED
    for name in EXPECTED:
        assert (output / "skills" / name / "SKILL.md").read_bytes() == (
            ROOT / ".agents/skills" / name / "SKILL.md"
        ).read_bytes()
    assert not (output / "mcp.json").exists()


def test_no_overwrite(tmp_path):
    target = tmp_path / "existing"
    target.mkdir()
    marker = target / "keep"
    marker.write_text("untouched")
    with pytest.raises(FileExistsError):
        build_plugin(target)
    assert marker.read_text() == "untouched"


@pytest.fixture
def checkout(tmp_path):
    (tmp_path / "config").mkdir()
    shutil.copyfile(ROOT / "config/agent_skills_registry.json", tmp_path / "config/agent_skills_registry.json")
    for name in EXPECTED:
        dest = tmp_path / ".agents/skills" / name
        dest.mkdir(parents=True)
        shutil.copyfile(ROOT / ".agents/skills" / name / "SKILL.md", dest / "SKILL.md")
    return tmp_path


@pytest.mark.parametrize("invalid_id", ["../outside", "/tmp/evil", "fix/blocker", ""])
def test_reject_invalid_skill_id(checkout, invalid_id):
    path = checkout / "config/agent_skills_registry.json"
    catalog = json.loads(path.read_text())
    catalog["skills"][0]["id"] = invalid_id
    path.write_text(json.dumps(catalog))
    with pytest.raises(ValueError):
        read_catalog(checkout)


def test_reject_duplicate(checkout):
    path = checkout / "config/agent_skills_registry.json"
    catalog = json.loads(path.read_text())
    catalog["skills"].append(catalog["skills"][0])
    path.write_text(json.dumps(catalog))
    with pytest.raises(ValueError):
        read_catalog(checkout)


def test_reject_version_mismatch(checkout):
    path = checkout / "config/agent_skills_registry.json"
    catalog = json.loads(path.read_text())
    catalog["skills"][0]["version"] = "9.9.9"
    path.write_text(json.dumps(catalog))
    with pytest.raises(ValueError):
        read_catalog(checkout)


def test_reject_symlink_source(checkout):
    source = checkout / ".agents/skills/fix-blocker/SKILL.md"
    outside = checkout / "outside.md"
    source.rename(outside)
    source.symlink_to(outside)
    with pytest.raises(ValueError):
        read_catalog(checkout)
