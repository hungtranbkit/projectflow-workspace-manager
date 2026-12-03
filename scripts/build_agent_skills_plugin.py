"""Build a portable, skill-only plugin from the repository's reviewed catalog.

No installation, network, MCP configuration, hooks, or agent dispatch.
Run in a trusted checkout, not against arbitrary user-provided repositories.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
VERSION = re.compile(r"\d+\.\d+\.\d+\Z")
SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


def read_catalog(root: Path = ROOT) -> tuple[dict, dict[str, str]]:
    root = root.resolve()
    catalog = json.loads((root / "config/agent_skills_registry.json").read_text(encoding="utf-8"))
    if catalog["schema_version"] != 1:
        raise ValueError("Unsupported catalog version")
    plugin = catalog["plugin"]
    if not IDENTIFIER.fullmatch(plugin["name"]) or not VERSION.fullmatch(plugin["version"]):
        raise ValueError("Invalid plugin identity")
    if not plugin["description"].strip():
        raise ValueError("Missing plugin description")
    skill_root = root / ".agents/skills"
    if skill_root.resolve() != skill_root:
        raise ValueError("Unexpected skill root symlink")
    sources: dict[str, str] = {}
    for entry in catalog["skills"]:
        name = entry["id"]
        if not IDENTIFIER.fullmatch(name) or name in sources:
            raise ValueError("Invalid or duplicate skill ID")
        if not VERSION.fullmatch(entry["version"]):
            raise ValueError("Invalid skill version")
        if not entry["triggers"] or not entry["evidence"] or not entry["providers"]:
            raise ValueError("Incomplete skill contract")
        if not isinstance(entry["timeout_seconds"], int) or not 0 < entry["timeout_seconds"] <= 3600:
            raise ValueError("Invalid skill timeout")
        source = skill_root / name / "SKILL.md"
        if source.resolve() != source or not source.is_file():
            raise ValueError("Missing skill or unexpected symlink")
        content = source.read_text(encoding="utf-8")
        parts = content.split("---\n", 2)
        if len(parts) != 3 or parts[0] != "" or not parts[2].strip():
            raise ValueError("Missing skill front matter or instructions")
        header = parts[1]
        if f"name: {name}\n" not in header or f'version: "{entry["version"]}"\n' not in header:
            raise ValueError("Skill identity/version differs from catalog")
        if not re.search(r"^description: \S", header, re.MULTILINE):
            raise ValueError("Missing skill description")
        sources[name] = content
    if not sources:
        raise ValueError("Empty skill catalog")
    return plugin, sources


def build_plugin(destination: Path, root: Path = ROOT) -> Path:
    plugin, sources = read_catalog(root)
    # Never overwrite an existing path; the caller explicitly chooses a new
    # destination whose parent already exists.
    destination.mkdir(exist_ok=False)
    manifest = {"$schema": SCHEMA, **plugin}
    (destination / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    for name, content in sources.items():
        folder = destination / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(content, encoding="utf-8")
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New plugin directory (parent must exist)")
    parser.add_argument("--check", action="store_true", help="Validate only; write nothing")
    args = parser.parse_args()
    if args.check == bool(args.output):
        parser.error("choose exactly one of --check or --output")
    if args.check:
        plugin, sources = read_catalog()
        print(f"{plugin['name']} {plugin['version']}: {len(sources)} skills validated")
    else:
        print(build_plugin(args.output))


if __name__ == "__main__":
    main()
