"""Opt-in, advisory Builder workflow routing; never an authorization layer.

The source is the ProjectFlow service checkout, not a managed repository,
workspace, task-supplied path or remote marketplace. No tool calls are made.
The existing prompt preview and delivery snapshot carry selection evidence;
a selected workflow is not proof of native CLI loading or execution.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import unicodedata

LOG = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]
FLAG = "PROJECTFLOW_BUILDER_SKILLS"
VERSION = "1.0.0"
PROVIDERS = {"codex": "codex", "claude": "claude-code"}

# Only Builder-appropriate pilot workflows. Release, session deletion and
# knowledge persistence remain separate privileged workflows; do not infer
# permission from a task title or from the catalog's capability descriptions.
ROUTES = {
    "fix-blocker": ("blocker", "stalled task", "repeated failure", "sua loi", "go blocker", "bi ket", "loi lap lai"),
    "esp32-acceptance": ("esp32", "gm65", "uart", "qr kiosk", "ota firmware"),
}
MAX_CATALOG = 64 * 1024
# 24 KiB: the vendored Wayfinder skill carries its upstream text and MIT
# notice verbatim (about 15 KiB). Still a hard bound on every catalog read.
MAX_SKILL = 24 * 1024


def normalized(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", text))


def select_builder_skill(title: str, provider: str | None) -> tuple[str, str] | None:
    if provider not in PROVIDERS or not isinstance(title, str):
        return None
    title = " " + normalized(title[:512]) + " "
    matches = [(skill, term) for skill, terms in ROUTES.items()
               for term in terms if " " + term + " " in title]
    # Specific hardware route wins over the generic blocker route. Reasons
    # are fixed strings, not arbitrary fragments of user input.
    for preferred in ("esp32-acceptance", "fix-blocker"):
        for skill, term in matches:
            if skill == preferred:
                return skill, term
    return None


def _read_bounded(root: Path, path: Path, limit: int) -> str:
    if path.resolve(strict=True) != path or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Unsafe skill source")
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Oversize skill source")
    return data.decode("utf-8")


def _load_workflow(root: Path, skill: str, provider: str) -> tuple[str, str]:
    if skill not in ROUTES or provider not in PROVIDERS:
        raise ValueError("Skill or provider not allowed")
    root = root.resolve(strict=True)
    raw = _read_bounded(root, root / "config/agent_skills_registry.json", MAX_CATALOG)
    catalog = json.loads(raw)
    if catalog["schema_version"] != 1 or catalog["plugin"]["name"] != "projectflow-ops" or catalog["plugin"]["version"] != VERSION:
        raise ValueError("Unexpected catalog identity or version")
    rows = catalog["skills"]
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError("Invalid catalog entries")
    ids = [row["id"] for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate catalog IDs")
    matches = [row for row in rows if row["id"] == skill]
    if len(matches) != 1 or matches[0]["version"] != VERSION or PROVIDERS[provider] not in matches[0]["providers"]:
        raise ValueError("Skill version/provider not approved")
    source = _read_bounded(root, root / ".agents/skills" / skill / "SKILL.md", MAX_SKILL)
    parts = source.split("---\n", 2)
    if len(parts) != 3 or parts[0] != "" or not parts[2].strip():
        raise ValueError("Invalid skill front matter")
    if f"name: {skill}\n" not in parts[1] or f'version: "{VERSION}"\n' not in parts[1]:
        raise ValueError("Skill identity mismatch")
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    return parts[2].strip(), digest


def builder_skill_lines(title: str, provider: str | None, *, root: Path = ROOT, receipt: dict | None = None) -> list[str]:
    # An exact opt-in; no truthiness of arbitrary environment strings.
    if os.getenv(FLAG, "") != "1":
        return []
    selection = select_builder_skill(title, provider)
    if selection is None:
        return []
    skill, reason = selection
    try:
        workflow, digest = _load_workflow(root, skill, provider)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeError):
        # No fallback to a different file, an untrusted path or a network
        # source. Log a bounded fixed message; no task text or file contents.
        LOG.warning("Builder workflow skipped: invalid trusted catalog or skill (%s)", skill)
        return []
    if receipt is not None:
        receipt.update(skill_id=skill, skill_version=VERSION, source_sha256=digest, match_reason=reason)
    return [
        "## PROJECTFLOW WORKFLOW GUIDANCE (selected, not execution evidence)",
        f"Skill: {skill} v{VERSION}",
        f"Source SHA-256: {digest}",
        f"Selection: task title matched {reason}",
        "This is advisory guidance only. It grants no tool permissions and cannot override the task scope, worktree isolation, repository rules or review gates. Builders must not merge, deploy, delete sessions, flash devices or write production data by virtue of this guidance. Escalate any such need through the existing authorized workflow.",
        workflow,
        "",
    ]
