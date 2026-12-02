"""Read-only Wayfinder adapter over an existing GitHub checklist tracker.

Projects a tracker issue such as #97 (B01-B27) onto the Wayfinder map model
(mattpocock/skills, pinned in .agents/skills/wayfinder/UPSTREAM.json):
decisions so far, frontier, blocked tickets and the blocking graph.

Boundaries, by design:
- No tracker writes and no apply mode. #97 itself says it is "not 27 new
  dispatches, a second task store", so the adapter never plans to create
  a map issue, child issues or labels. ``writes`` is always empty.
- No dispatch. Readiness comes only from the existing ProjectFlow dispatch
  gate (``TaskDispatchGate.evaluate``) when that gate is present; without
  it every ticket is reported not dispatchable (fail closed).
- Every edge carries provenance: an alias in the ticket's own lane clause,
  or a reviewed overlay entry whose quote must still occur in the current
  body. A missing quote rejects the edge instead of guessing.
- Issue text is untrusted data. It is parsed with fixed patterns, bounded
  in size and never executed or followed.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
import os
from pathlib import Path
import re
import tempfile

from app.services.agent_skill_routing import select_builder_skill

ADAPTER = "projectflow-wayfinder"
ADAPTER_VERSION = "1.0.0"
FLAG = "PROJECTFLOW_WAYFINDER"
MODE_DRY_RUN = "dry-run"
ROOT = Path(__file__).resolve().parents[2]
UPSTREAM_PATH = ROOT / ".agents/skills/wayfinder/UPSTREAM.json"
OVERLAY_DIR = ROOT / "config/wayfinder"
MAX_BODY = 256 * 1024
MAX_OVERLAY = 64 * 1024
MAX_LINE = 8 * 1024  # longer lines are never parsed as tickets (integrity reports them missing)
# ensure_ascii=False plus JSON escaping of control characters bounds the file.
MAX_SNAPSHOT = MAX_BODY * 6 + 64 * 1024
SNAPSHOT_SCHEMA = 1
WRITE_POLICY = (
    "READ_ONLY: the tracker issue is the single source of truth. No map issue, "
    "child issues, labels, comments or checkbox changes are created. Tracker "
    "writes stay manual and owner-authorized."
)

REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
# Only an anchored, fixed-width prefix is matched by regex; the rest of the
# line is split with str.find so parsing stays linear on hostile input.
HEAD_RE = re.compile(r"- \[(?P<state>[ xX])\] \*\*(?P<id>B\d{2}) / (?P<priority>P\d)")
TITLE_SEP = " \u2014 "
ALIAS_RE = re.compile(r"\b(R\d-\d{2})\b")
BID_RE = re.compile(r"\bB(\d{2})\b")
ISSUE_RE = re.compile(r"(?<![\w/])#(\d{1,6})\b")


class WayfinderError(ValueError):
    pass


def mode() -> str:
    """Exact opt-in. Anything other than ``dry-run`` is OFF (fail closed)."""
    return MODE_DRY_RUN if os.getenv(FLAG, "") == MODE_DRY_RUN else "off"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def upstream_pin(path: Path = UPSTREAM_PATH) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {k: data[k] for k in ("repository", "commit", "path", "package_version", "license", "body_sha256")}
    except (OSError, ValueError, KeyError, TypeError):
        return {"error": "UPSTREAM_PIN_UNAVAILABLE"}


def _lane(rest: str) -> str:
    """The owner/lane clause: text after the bold title up to the first
    sentence end, before any bold acceptance evidence."""
    text = rest.strip().split("**", 1)[0]
    return text.split(". ", 1)[0]


def _match_item(line: str) -> dict | None:
    """``- [x] **B01 / P0<note> \u2014 <title>**<rest>`` in linear time."""
    if len(line) > MAX_LINE:
        return None
    head = HEAD_RE.match(line)
    if not head:
        return None
    tail = line[head.end():]
    sep = tail.find(TITLE_SEP)
    if sep < 0 or "*" in tail[:sep]:
        return None
    start = sep + len(TITLE_SEP)
    end = tail.find("**", start + 1)
    if end < 0:
        return None
    return {"state": head["state"], "id": head["id"], "priority": head["priority"],
            "priority_note": tail[:sep], "title": tail[start:end], "rest": tail[end + 2:]}


def parse_tracker(body: str) -> list[dict]:
    if not isinstance(body, str):
        raise WayfinderError("Tracker body must be text")
    if len(body.encode("utf-8")) > MAX_BODY:
        raise WayfinderError("Tracker body exceeds size bound")
    tickets: list[dict] = []
    section = None
    for number, line in enumerate(body.splitlines(), 1):
        if line.startswith("## "):
            section = line[3:].strip()[:120]
            continue
        match = _match_item(line.strip())
        if not match:
            continue
        title = match["title"].strip().rstrip(".")
        alias = ALIAS_RE.match(title)
        lane = _lane(match["rest"])
        tickets.append({
            "id": match["id"],
            "title": title[:300],
            "priority": match["priority"],
            "priority_note": match["priority_note"].strip()[:120] or None,
            "status": "closed" if match["state"] in "xX" else "open",
            "section": section,
            "alias": alias.group(1) if alias else None,
            "lane": lane[:300],
            "lane_issue_refs": sorted({int(n) for n in ISSUE_RE.findall(lane)}),
            "line": number,
            "line_sha256": sha256(line),
            "_text": line,
        })
    return tickets


def load_overlay(repository: str, issue: int, directory: Path = OVERLAY_DIR) -> tuple[dict | None, str | None]:
    name = f"{repository.replace('/', '__')}__{int(issue)}.json"
    path = directory / name
    try:
        if path.resolve(strict=True).parent != directory.resolve(strict=True) or not path.is_file():
            return None, None
        raw = path.read_bytes()
    except OSError:
        return None, None
    if len(raw) > MAX_OVERLAY:
        raise WayfinderError("Overlay exceeds size bound")
    data = json.loads(raw.decode("utf-8"))
    if data.get("repository") != repository or data.get("issue") != int(issue):
        raise WayfinderError("Overlay identity mismatch")
    return data, hashlib.sha256(raw).hexdigest()


def build_graph(body: str, overlay: dict | None = None) -> dict:
    parsed = parse_tracker(body)
    occurrences = Counter(t["id"] for t in parsed)
    # First occurrence wins; any duplicate fails integrity, which withholds
    # the frontier and dispatch evaluation below.
    by_id: dict[str, dict] = {}
    for t in parsed:
        by_id.setdefault(t["id"], t)
    tickets = list(by_id.values())
    ids = [t["id"] for t in tickets]
    aliases = {t["alias"]: t["id"] for t in tickets if t["alias"]}
    edges: list[dict] = []
    rejected: list[dict] = []
    unresolved: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(ticket: str, blocked_by: str, provenance: dict) -> None:
        key = (ticket, blocked_by)
        if ticket == blocked_by or key in seen:
            return
        seen.add(key)
        edges.append({"ticket": ticket, "blocked_by": blocked_by, **provenance})

    for t in tickets:
        for ref in ALIAS_RE.findall(t["lane"]):
            if ref == t["alias"]:
                continue
            if ref in aliases:
                add(t["id"], aliases[ref], {"basis": "lane_alias", "evidence": ref, "line": t["line"]})
            else:
                unresolved.append({"ticket": t["id"], "reference": ref, "line": t["line"]})
        for ref in BID_RE.findall(t["lane"]):
            target = "B" + ref
            if target != t["id"] and target in by_id:
                add(t["id"], target, {"basis": "lane_reference", "evidence": target, "line": t["line"]})

    for entry in (overlay or {}).get("edges", []):
        ticket, blocked_by = entry.get("ticket"), entry.get("blocked_by")
        quote, scope = entry.get("quote"), entry.get("scope", "ticket")
        reason = None
        if ticket not in by_id or blocked_by not in by_id:
            reason = "UNKNOWN_TICKET"
        elif not isinstance(quote, str) or len(quote) < 8:
            reason = "QUOTE_REQUIRED"
        elif scope == "ticket" and quote not in by_id[ticket]["_text"]:
            reason = "STALE_EVIDENCE"
        elif scope == "body" and quote not in body:
            reason = "STALE_EVIDENCE"
        elif scope not in ("ticket", "body"):
            reason = "INVALID_SCOPE"
        if reason:
            rejected.append({"ticket": ticket, "blocked_by": blocked_by, "reason": reason})
            continue
        add(ticket, blocked_by, {"basis": "reviewed_overlay", "evidence": quote[:200],
                                 "scope": scope, "rationale": str(entry.get("rationale", ""))[:300]})

    blockers: dict[str, list[str]] = {i: [] for i in ids}
    for e in edges:
        blockers[e["ticket"]].append(e["blocked_by"])
    cycles = _cycles(ids, blockers)
    cyclic = _cyclic_nodes(ids, blockers)
    depth = _depths(ids, blockers, cyclic)

    frontier, blocked = [], []
    for t in tickets:
        t.pop("_text")
        t["blocked_by"] = sorted(blockers[t["id"]])
        t["depth"] = depth.get(t["id"])
        waiting = [b for b in t["blocked_by"] if by_id[b]["status"] != "closed"]
        t["waiting_on"] = waiting
        if t["status"] == "closed":
            t["state"] = "decided"
        elif t["id"] in cyclic:
            t["state"] = "cycle"
        elif waiting:
            t["state"] = "blocked"
            blocked.append(t["id"])
        else:
            t["state"] = "frontier"
            frontier.append(t["id"])

    expected = (overlay or {}).get("expected_ids") or []
    integrity = {
        "expected": len(expected) or None,
        "parsed": len(ids),
        "missing": sorted(set(expected) - set(ids)),
        "unexpected": sorted(set(ids) - set(expected)) if expected else [],
        "duplicates": sorted(i for i, n in occurrences.items() if n > 1),
    }
    integrity["ok"] = bool(ids) and not (integrity["missing"] or integrity["unexpected"] or integrity["duplicates"] or cyclic)
    withheld = not integrity["ok"]
    if withheld:
        # Fail closed: a tracker that fails integrity yields no frontier,
        # so nothing is offered to the dispatch gate.
        for t in tickets:
            if t["state"] == "frontier":
                t["state"] = "withheld"
        frontier = []
    return {
        "tickets": tickets,
        "edges": edges,
        "rejected_edges": rejected,
        "unresolved_references": unresolved,
        "cycles": cycles,
        "frontier": frontier,
        "frontier_withheld": withheld,
        "blocked": blocked,
        "counts": {
            "total": len(tickets),
            "closed": sum(t["status"] == "closed" for t in tickets),
            "open": sum(t["status"] == "open" for t in tickets),
            "frontier": len(frontier),
            "blocked": len(blocked),
            "edges": len(edges),
        },
        "integrity": integrity,
    }


def _cycles(ids: list[str], blockers: dict[str, list[str]]) -> list[list[str]]:
    color: dict[str, int] = {}
    stack: list[str] = []
    found: list[list[str]] = []

    def visit(node: str) -> None:
        color[node] = 1
        stack.append(node)
        for nxt in blockers.get(node, []):
            if color.get(nxt) == 1:
                cycle = stack[stack.index(nxt):]
                if sorted(cycle) not in [sorted(c) for c in found]:
                    found.append(list(cycle))
            elif color.get(nxt) is None:
                visit(nxt)
        stack.pop()
        color[node] = 2

    for i in ids:
        if color.get(i) is None:
            visit(i)
    return found


def _cyclic_nodes(ids: list[str], blockers: dict[str, list[str]]) -> set[str]:
    """Every node that can reach itself (bounded: IDs are B00-B99)."""
    cyclic = set()
    for start in ids:
        seen, stack = set(), list(blockers.get(start, []))
        while stack:
            node = stack.pop()
            if node == start:
                cyclic.add(start)
                break
            if node not in seen:
                seen.add(node)
                stack.extend(blockers.get(node, []))
    return cyclic


def _depths(ids, blockers, cyclic) -> dict[str, int]:
    memo: dict[str, int] = {}

    def depth(node: str) -> int:
        if node in memo:
            return memo[node]
        memo[node] = 0
        memo[node] = 1 + max((depth(b) for b in blockers[node]), default=-1)
        return memo[node]

    return {i: depth(i) for i in ids if i not in cyclic}


def evaluate_dispatch(graph: dict, gate) -> dict:
    """Ask the existing dispatch gate about each frontier ticket.

    A ticket is a decision, not a coding Task, so the candidate carries no
    FeatureSpec or V2 contract and the real gate is expected to refuse it.
    That refusal is the correct, reported outcome, not an error to work
    around. Nothing is dispatched or persisted.
    """
    if gate is None or not callable(getattr(gate, "evaluate", None)):
        return {"gate": "UNAVAILABLE", "note": "Dispatch gate not present on this build; no ticket is dispatch-ready.",
                "results": {i: {"ready": False, "code": "DISPATCH_GATE_UNAVAILABLE"} for i in graph["frontier"]}}
    results = {}
    by_id = {t["id"]: t for t in graph["tickets"]}
    for i in graph["frontier"]:
        candidate = {"title": f"{i} {by_id[i]['title']}", "task_contract_version": "V2",
                     "spec_change_classification": "", "spec_feature_id": ""}
        try:
            verdict = gate.evaluate(candidate)
            results[i] = {"ready": verdict.get("ready") is True, "code": verdict.get("code")}
        except Exception as exc:  # fail closed; report the class only
            results[i] = {"ready": False, "code": "GATE_ERROR", "error": type(exc).__name__}
    return {"gate": type(gate).__name__, "results": results}


def render_map(graph: dict, destination: str, source: dict) -> str:
    """Upstream Wayfinder map body layout, referring to tickets by name."""
    by_id = {t["id"]: t for t in graph["tickets"]}

    def name(i: str) -> str:
        return f"{by_id[i]['title']} ({i})"

    url = source.get("url") or ""
    lines = ["## Destination", "", destination, "", "## Notes", "",
             f"Read-only projection of {url or 'the tracker issue'} (body SHA-256 {source.get('body_sha256', '')[:12]}). "
             "The checklist is the tracker; its boxes are the only resolution record. Dispatch readiness comes from the existing ProjectFlow dispatch gate.",
             "", "## Decisions so far", ""]
    lines += [f"- {name(t['id'])}" for t in graph["tickets"] if t["state"] == "decided"] or ["- (none)"]
    lines += ["", "## Frontier", ""]
    lines += [f"- {name(i)}" for i in graph["frontier"]] or ["- (none)"]
    lines += ["", "## Blocked", ""]
    lines += [f"- {name(i)}: waiting on " + ", ".join(name(b) for b in by_id[i]["waiting_on"]) for i in graph["blocked"]] or ["- (none)"]
    lines += ["", "## Not yet specified", ""]
    lines += [f"- {u['ticket']} references {u['reference']}, which is not a ticket in this tracker" for u in graph["unresolved_references"]] or ["- (none)"]
    lines += ["", "## Out of scope", "", "- Creating a second map issue, child issues or labels: the tracker forbids a second task store.", ""]
    return "\n".join(lines)


def dry_run(body: str, *, repository: str, issue: int, source: dict | None = None,
            gate=None, overlay_dir: Path = OVERLAY_DIR) -> dict:
    if not isinstance(repository, str) or not REPO_RE.fullmatch(repository):
        raise WayfinderError("Invalid repository")
    if not isinstance(issue, int) or issue <= 0:
        raise WayfinderError("Invalid issue number")
    overlay, overlay_sha = load_overlay(repository, issue, overlay_dir)
    graph = build_graph(body, overlay)
    for t in graph["tickets"]:
        hint = select_builder_skill(t["title"], "codex")
        t["builder_skill_hint"] = hint[0] if hint else None
    src = {k: v for k, v in (source or {}).items() if k != "body"}
    src.update(repository=repository, issue=issue, body_sha256=sha256(body))
    destination = (overlay or {}).get("destination") or "Every ticket in this tracker accepted on evidence per its own criterion."
    return {
        "adapter": ADAPTER,
        "adapter_version": ADAPTER_VERSION,
        "mode": MODE_DRY_RUN,
        "writes": [],
        "write_policy": WRITE_POLICY,
        "upstream": upstream_pin(),
        "source": src,
        "overlay": {"sha256": overlay_sha, "edges_declared": len((overlay or {}).get("edges", [])),
                    "edges_rejected": graph["rejected_edges"]} if overlay else None,
        "destination": destination,
        **graph,
        "dispatch": evaluate_dispatch(graph, gate),
        "map_markdown": render_map(graph, destination, src),
    }


# --- Snapshot store: the dashboard recomputes from the stored source body,
# never from a precomputed graph, and rejects anything that fails integrity.

def snapshot_path(state_dir: Path) -> Path:
    return Path(state_dir) / "wayfinder" / "latest.json"


def write_snapshot(state_dir: Path, *, repository: str, issue: int, body: str, url: str,
                   fetched_at: str, updated_at: str | None) -> Path:
    if (not isinstance(repository, str) or not REPO_RE.fullmatch(repository) or not isinstance(issue, int)
            or issue <= 0 or not isinstance(body, str) or len(body.encode("utf-8")) > MAX_BODY):
        raise WayfinderError("Invalid snapshot input")
    path = snapshot_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema": SNAPSHOT_SCHEMA, "repository": repository, "issue": issue, "url": url,
            "fetched_at": fetched_at, "issue_updated_at": updated_at, "body": body, "body_sha256": sha256(body)}
    fd, tmp = tempfile.mkstemp(prefix=".latest-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def read_snapshot(state_dir: Path) -> dict | None:
    path = snapshot_path(state_dir)
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SNAPSHOT:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get("schema") != SNAPSHOT_SCHEMA
            or not isinstance(data.get("body"), str) or len(data["body"].encode("utf-8")) > MAX_BODY
            or data.get("body_sha256") != sha256(data["body"])
            or not isinstance(data.get("repository"), str) or not REPO_RE.fullmatch(data["repository"])
            or not isinstance(data.get("issue"), int) or data["issue"] <= 0):
        return None
    return data
