"""Read-only Skills Center view and server-generated delivery receipts.

Receipt means the existing Builder prompt delivery succeeded, NOT that the
native model loaded or executed a skill. No parsing of user prompt or logs,
no remote marketplace, no automatic actions, no new permission boundary.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from app.services.agent_skill_routing import (
    FLAG, MAX_CATALOG, MAX_SKILL, ROOT, ROUTES, VERSION, _read_bounded,
)

EVENT = "BUILDER_SKILL_GUIDANCE_DELIVERED"
KNOWN = {
    "fix-blocker", "session-cleanup", "merge-deploy",
    "esp32-acceptance", "knowledge-save", "wayfinder", "unicode-audit",
}
HEX = re.compile(r"[0-9a-f]{64}\Z")


def catalog_view(root: Path = ROOT) -> dict:
    view = {"available": False, "pilot_enabled": os.getenv(FLAG, "") == "1",
            "plugin_name": None, "plugin_version": None, "skills": []}
    try:
        root = root.resolve(strict=True)
        data = json.loads(_read_bounded(root, root / "config/agent_skills_registry.json", MAX_CATALOG))
        plugin = data["plugin"]
        if data["schema_version"] != 1 or plugin["name"] != "projectflow-ops" or plugin["version"] != VERSION:
            raise ValueError("Catalog identity mismatch")
        entries = data["skills"]
        if not isinstance(entries, list) or len(entries) != len(KNOWN) or {e["id"] for e in entries} != KNOWN:
            raise ValueError("Unexpected skill catalog")
        rows = []
        for entry in entries:
            skill = entry["id"]
            if entry["version"] != VERSION:
                raise ValueError("Skill version mismatch")
            providers = entry["providers"]
            if not isinstance(providers, list) or set(providers) != {"codex", "claude-code"}:
                raise ValueError("Unsupported provider metadata")
            evidence = entry["evidence"]
            if not isinstance(evidence, list) or not evidence or len(evidence) > 32 or not all(
                isinstance(v, str) and 0 < len(v) <= 128 for v in evidence
            ):
                raise ValueError("Invalid evidence metadata")
            source = _read_bounded(root, root / ".agents/skills" / skill / "SKILL.md", MAX_SKILL)
            parts = source.split("---\n", 2)
            if len(parts) != 3 or parts[0] != "" or not parts[2].strip():
                raise ValueError("Invalid skill source")
            if f"name: {skill}\n" not in parts[1] or f'version: "{VERSION}"\n' not in parts[1]:
                raise ValueError("Skill identity mismatch")
            description = re.search(r"^description: (.+)$", parts[1], re.MULTILINE)
            if not description:
                raise ValueError("Missing skill description")
            rows.append({
                "id": skill, "version": VERSION, "description": description.group(1),
                "providers": providers, "evidence": evidence,
                "source_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
                "pilot_route": skill in ROUTES,
            })
        view.update(available=True, plugin_name=plugin["name"],
                    plugin_version=plugin["version"], skills=rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, UnicodeError):
        # Missing/broken packaged data is shown as unavailable; never claim
        # installed, healthy or enabled based on a hardcoded catalog.
        pass
    return view


def _validated_metadata(data: dict) -> dict | None:
    if not isinstance(data, dict):
        return None
    skill = data.get("skill_id")
    if not isinstance(skill, str) or skill not in ROUTES or data.get("skill_version") != VERSION:
        return None
    if data.get("match_reason") not in ROUTES[skill]:
        return None
    digest = data.get("source_sha256")
    if not isinstance(digest, str) or not HEX.fullmatch(digest):
        return None
    return {k: data[k] for k in ("skill_id", "skill_version", "source_sha256", "match_reason")}


def record_delivery_receipt(db, session_id: int, metadata: dict, prompt: str) -> None:
    """Only called after the canonical server delivery reports success."""
    checked = _validated_metadata(metadata)
    if checked is None:
        return
    checked["prompt_sha256"] = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    db.event("agent_session", session_id, EVENT, json.dumps(checked, sort_keys=True))


def delivery_receipt(row: dict) -> dict | None:
    """Match the structured receipt against the session's persisted delivery.

    Unknown, stale and malformed rows do not count as confirmed. This does
    not parse prompt text or assert model invocation or execution.
    """
    if row.get("prompt_status") != "DELIVERED" or not row.get("delivered_at"):
        return None
    try:
        raw = row["details"]
        if not isinstance(raw, str) or len(raw) > 4096:
            return None
        data = json.loads(raw)
        checked = _validated_metadata(data)
        if checked is None:
            return None
        digest = data.get("prompt_sha256")
        if not isinstance(digest, str) or not HEX.fullmatch(digest) or digest != row.get("prompt_sha256"):
            return None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return {
        **checked, "prompt_sha256": digest, "session_id": row["session_id"],
        "workspace_id": row["workspace_id"], "agent": row["agent"],
        "repo_name": row["repo_name"], "session_status": row["session_status"],
        "delivered_at": row["delivered_at"],
    }


def recent_delivery_receipts(db, visible_repo_ids: set[int] | None) -> list[dict]:
    # None = single-user mode; empty set = fail closed. Scope before limit.
    if visible_repo_ids is not None and not visible_repo_ids:
        return []
    args = [EVENT, EVENT]
    scope = ""
    if visible_repo_ids is not None:
        ids = sorted(visible_repo_ids)
        scope = " AND w.repository_id IN (" + ",".join("?" for _ in ids) + ")"
        args.extend(ids)
    rows = db.all(
        "SELECT e.details,s.id session_id,s.workspace_id,s.status session_status,"
        "s.prompt_status,s.prompt_sha256,s.delivered_at,w.agent,r.repo_name "
        "FROM workspace_events e JOIN agent_sessions s ON s.id=e.entity_id "
        "JOIN agent_workspaces w ON w.id=s.workspace_id "
        "JOIN repositories r ON r.id=w.repository_id "
        "WHERE e.entity_type='agent_session' AND e.action=? "
        "AND e.id=(SELECT MAX(e2.id) FROM workspace_events e2 "
        "WHERE e2.entity_type='agent_session' AND e2.entity_id=s.id AND e2.action=?)"
        + scope + " ORDER BY e.id DESC LIMIT 100", tuple(args)
    )
    return [receipt for row in rows if (receipt := delivery_receipt(row)) is not None]
