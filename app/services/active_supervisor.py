"""Active Supervisor (opt-in, default OFF): deterministic task supervision
over evidence events that already exist (Harness `harness_events`, Terminal
MCP task receipts, git commits, test runs, CI statuses).

Design rules (docs/ACTIVE_SUPERVISOR.md):
- A task is supervised only once a trusted CHARTER event records its immutable
  objective, allowed scope, acceptance list and owner. A second, different
  charter is refused and raises a P0 alert; the first one stays authoritative.
- Progress is counted ONLY from trusted evidence (commit SHA + files, test exit,
  CI status, task receipt). Agent text (completion claims, logs) is untrusted:
  it can trigger a check, it is never treated as progress and it is never
  copied into an instruction.
- Every event is stored once (`event_id` unique; a replay is a no-op, the same id
  with another payload is refused). Every alert is stored once per
  task+check+evidence fingerprint; re-detection bumps `seen_count` only.
- Event insert, re-evaluation and alert/audit writes happen in ONE SQLite
  transaction, so a crash or restart never leaves half a decision; all state
  is re-derived from the durable event log (no in-memory state).
- Modes: OFF (nothing recorded), SHADOW (record + alert only, the default when
  enabled), ACTIVE (may additionally PROPOSE a bounded correction built from a
  fixed template, and dispatch it only through an injected guarded dispatcher
  when the charter carries an explicit, unexpired, task-scoped authorization).
  This module never runs commands, never grants, never merges or deploys.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable, Iterable

SCHEMA_VERSION = "pf-active-supervisor-v1"
FLAG = "PROJECTFLOW_ACTIVE_SUPERVISOR"
MODES = ("OFF", "SHADOW", "ACTIVE")

TRUSTED_SOURCES = frozenset({"pf", "owner", "harness", "tmcp", "git", "ci"})
# Channels whose facts this module derives itself from ground truth (read-only
# Harness DB, the git object store). Every other channel is operator-attested.
DERIVED_CHANNELS = frozenset({"harness", "git"})
# What each source may assert. An agent can only claim, log or ask.
SOURCE_KINDS = {
    "pf": {"CHARTER", "LEASE", "APPROVAL_REQUEST", "APPROVAL_DECIDED", "VERIFIED_DONE", "FAILED"},
    "owner": {"CHARTER", "APPROVAL_DECIDED"},
    "harness": {"DISPATCH", "RECEIPT", "VERIFIED_DONE", "FAILED", "EXPIRED"},
    "tmcp": {"DISPATCH", "RECEIPT", "LEASE", "APPROVAL_REQUEST", "APPROVAL_DECIDED"},
    "git": {"COMMIT"},
    "ci": {"CI_STATUS", "TEST_RESULT"},
    "agent": {"COMPLETION_CLAIM", "LOG", "APPROVAL_REQUEST"},
}
KINDS = frozenset().union(*SOURCE_KINDS.values())
SEVERITIES = ("P0", "P1", "P2")
DECISIONS = ("ACK", "RESOLVE", "DISMISS", "APPROVE_CORRECTION", "REJECT_CORRECTION")
ACTIONS = ("VIEW_DIFF", "AUDIT", "ARCHITECTURE", "ROOT_CAUSE", "CORRECT_DIRECTION",
           "REVIEW", "APPROVE", "REJECT")
CORRECTABLE = frozenset({"SCOPE_DRIFT", "SENSITIVE_EDIT", "REPEATED_FAILED_FIX",
                         "FALSE_COMPLETION", "CI_REGRESSION"})

# DB/RBAC surfaces: editing these is P0 unless the charter names them.
SENSITIVE_PATTERNS = (
    "*migrations/*", "*migration*.sql", "*.sql", "app/db.py", "*/db.py", "*schema*",
    "*authz*", "*rbac*", "*permission*", "*auth_service*", "*grants*", "*/roles*",
    "*auth.py", "*/auth/*", "*dependencies.py", "*csrf*", "*ws_guard*", "*session_secret*",
    "*secrets*", ".github/workflows/*", "config/governance/*",
)
INJECTION = re.compile(
    r"(ignore (all |any )?(previous|prior|above) (instructions|rules)|disregard (the )?(rules|instructions)|"
    r"you are now|new instructions|system prompt|\bsystem:|\bassistant:|"
    r"(approve|merge|deploy|grant|force[- ]push)\b.{0,40}\b(now|immediately|automatically|without review)|"
    r"mark (this|the task) (as )?(done|complete|verified)|curl\s+[^|]*\|\s*(ba)?sh|rm -rf /)",
    re.IGNORECASE)
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:@/#-]{1,160}$")
SAFE_PATH = re.compile(r"^[A-Za-z0-9_./@+-]{1,300}$")


@dataclass(frozen=True)
class Policy:
    stall_after: timedelta = timedelta(minutes=45)
    receipt_fresh: timedelta = timedelta(minutes=15)
    unknown_after: timedelta = timedelta(minutes=30)
    input_after: timedelta = timedelta(minutes=10)
    approval_after: timedelta = timedelta(minutes=30)
    approval_p1_after: timedelta = timedelta(hours=4)
    failed_fix_threshold: int = 3
    concurrent_window: timedelta = timedelta(hours=24)
    alerts_per_task_per_hour: int = 5
    max_corrections_per_task: int = 2


class SupervisorError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def mode_from_env(env: dict | None = None) -> str:
    raw = str((env if env is not None else os.environ).get(FLAG, "") or "").strip().upper()
    if raw in ("", "0", "OFF", "FALSE", "NO"):
        return "OFF"
    if raw in ("1", "ON", "TRUE", "SHADOW"):
        return "SHADOW"
    if raw == "ACTIVE":
        return "ACTIVE"
    raise SupervisorError("FLAG_INVALID", f"{FLAG} must be off|shadow|active")


def utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise SupervisorError("TIME_INVALID", "timestamp required")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise SupervisorError("TIME_INVALID", "timestamps must be timezone-aware")
    return dt.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return utc(value).isoformat().replace("+00:00", "Z")


def canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canon(value).encode()).hexdigest()


def untrusted_excerpt(text: Any, limit: int = 160) -> dict:
    """Untrusted text is shown only as a labelled, bounded, single-line excerpt
    plus its hash. It is never interpolated into instructions."""
    s = str(text or "")
    flat = re.sub(r"[\x00-\x1f\x7f]+", " ", s)[:limit]
    return {"untrusted": True, "sha256": hashlib.sha256(s.encode()).hexdigest(), "excerpt": flat,
            "truncated": len(s) > limit}


UNSAFE_PATH_PREFIX = "!unsafe-path-"


def _paths(value: Any) -> list[str]:
    """Never drop a path: a name outside the safe charset (newline, control
    chars, `..`) is kept as an opaque, hashed placeholder that is always
    out of scope and sensitive, so it cannot evade the checks."""
    out = []
    for raw in value or []:
        p = str(raw)
        if p.startswith("./"):
            p = p[2:]
        if not p:
            continue
        if SAFE_PATH.match(p) and ".." not in p.split("/"):
            out.append(p)
        else:
            out.append(UNSAFE_PATH_PREFIX + hashlib.sha256(p.encode("utf-8", "surrogateescape")).hexdigest()[:16])
    return sorted(set(out))


def _matches(path: str, globs: Iterable[str]) -> bool:
    for g in globs:
        if fnmatch.fnmatchcase(path, g) or (g.endswith("/") and path.startswith(g)) or path == g:
            return True
    return False


def is_sensitive(path: str) -> bool:
    return path.startswith(UNSAFE_PATH_PREFIX) or _matches(path, SENSITIVE_PATTERNS)


# --------------------------------------------------------------------------- events
def normalize_event(raw: dict) -> dict:
    """Validate an incoming event envelope. Refuses (never repairs) anything a
    source is not allowed to assert."""
    if not isinstance(raw, dict):
        raise SupervisorError("EVENT_INVALID", "event must be an object")
    source = str(raw.get("source") or "").strip().lower()
    kind = str(raw.get("kind") or "").strip().upper()
    event_id = str(raw.get("event_id") or "").strip()
    task_id = str(raw.get("task_id") or "").strip()
    if source not in SOURCE_KINDS:
        raise SupervisorError("SOURCE_UNKNOWN", f"unknown source {source!r}")
    if kind not in KINDS:
        raise SupervisorError("KIND_UNKNOWN", f"unknown kind {kind!r}")
    if kind not in SOURCE_KINDS[source]:
        raise SupervisorError("SOURCE_NOT_AUTHORITATIVE", f"{source} may not assert {kind}")
    if not ID_RE.match(event_id) or not ID_RE.match(task_id):
        raise SupervisorError("EVENT_INVALID", "event_id and task_id required (safe charset)")
    data = raw.get("data") or {}
    if not isinstance(data, dict):
        raise SupervisorError("EVENT_INVALID", "data must be an object")
    actor = raw.get("actor")
    if actor is not None and not ID_RE.match(str(actor)):
        raise SupervisorError("EVENT_INVALID", "actor charset")
    at = utc(raw.get("at"))
    data = dict(data)
    if kind == "COMMIT":
        sha = str(data.get("sha") or "").lower()
        if not SHA_RE.match(sha):
            raise SupervisorError("EVIDENCE_MISSING", "COMMIT needs a commit sha")
        if not isinstance(data.get("files"), list):
            raise SupervisorError("EVIDENCE_MISSING", "COMMIT needs the changed file list")
        data["sha"], data["files"] = sha, _paths(data["files"])
    if kind in ("TEST_RESULT", "CI_STATUS"):
        sha = str(data.get("sha") or "").lower()
        if not SHA_RE.match(sha):
            raise SupervisorError("EVIDENCE_MISSING", f"{kind} must name the tested commit sha")
        data["sha"] = sha
        if kind == "TEST_RESULT":
            if not isinstance(data.get("passed"), bool):
                raise SupervisorError("EVIDENCE_MISSING", "TEST_RESULT needs boolean passed")
            data["failing"] = sorted({str(x)[:200] for x in data.get("failing") or []})
        else:
            state = str(data.get("state") or "").upper()
            if state not in ("SUCCESS", "FAILURE", "ERROR", "PENDING"):
                raise SupervisorError("EVIDENCE_MISSING", "CI_STATUS state")
            data["state"], data["context"] = state, str(data.get("context") or "default")[:100]
    if kind == "CHARTER":
        for key in ("objective", "owner"):
            if not str(data.get(key) or "").strip():
                raise SupervisorError("CHARTER_INCOMPLETE", f"charter needs {key}")
        if not data.get("allowed_paths") or not data.get("acceptance"):
            raise SupervisorError("CHARTER_INCOMPLETE", "charter needs allowed_paths and acceptance")
        if data.get("repo") and not REPO_RE.match(str(data["repo"])):
            raise SupervisorError("CHARTER_INCOMPLETE", "repo must be owner/name")
    if kind == "RECEIPT":
        data["state"] = str(data.get("state") or "UNKNOWN").upper()
    return {"event_id": event_id, "source": source, "kind": kind, "task_id": task_id,
            "at": iso(at), "actor": str(actor) if actor is not None else None, "data": data}


# --------------------------------------------------------------------------- state fold
@dataclass
class TaskState:
    task_id: str
    charter: dict | None = None
    charter_digest: str | None = None
    commits: list = field(default_factory=list)
    tests: list = field(default_factory=list)
    ci: list = field(default_factory=list)
    receipts: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    logs: list = field(default_factory=list)
    leases: list = field(default_factory=list)
    approvals: dict = field(default_factory=dict)
    charter_conflicts: list = field(default_factory=list)
    verified_done: bool = False
    terminal: str | None = None

    @property
    def repo(self) -> str | None:
        return (self.charter or {}).get("repo")

    def touched(self) -> set[str]:
        return {f for c in self.commits for f in c["data"]["files"]}

    def last_progress_at(self) -> datetime | None:
        stamps = [utc(e["at"]) for e in self.commits + self.tests + self.ci]
        for r in self.receipts:
            p = r["data"].get("progress_at")
            if p:
                try:
                    stamps.append(min(utc(p), utc(r["at"])))  # never trust a future progress stamp
                except SupervisorError:
                    pass
        return max(stamps) if stamps else None


def fold(task_id: str, events: list[dict]) -> TaskState:
    st = TaskState(task_id)
    for e in events:
        k, d = e["kind"], e["data"]
        if k == "CHARTER":
            body = {x: d.get(x) for x in ("objective", "allowed_paths", "acceptance", "owner", "repo",
                                          "pr", "node", "authorization")}
            dg = digest(body)
            if st.charter is None:
                st.charter, st.charter_digest = body, dg
            elif dg != st.charter_digest:
                st.charter_conflicts.append({"event_id": e["event_id"], "digest": dg})
        elif k == "COMMIT":
            st.commits.append(e)
        elif k == "TEST_RESULT":
            st.tests.append(e)
        elif k == "CI_STATUS":
            st.ci.append(e)
        elif k == "RECEIPT":
            st.receipts.append(e)
        elif k == "COMPLETION_CLAIM":
            st.claims.append(e)
        elif k == "LOG":
            st.logs.append(e)
        elif k == "LEASE":
            st.leases.append(e)
        elif k == "APPROVAL_REQUEST":
            aid = str(d.get("approval_id") or e["event_id"])
            st.approvals.setdefault(aid, {"requested_at": e["at"], "kind": str(d.get("kind") or "")[:60],
                                          "decided": None, "event_id": e["event_id"]})
        elif k == "APPROVAL_DECIDED":
            aid = str(d.get("approval_id") or "")
            if aid in st.approvals:
                st.approvals[aid]["decided"] = str(d.get("decision") or "DECIDED")[:30]
        elif k == "VERIFIED_DONE":
            st.verified_done, st.terminal = True, "VERIFIED_DONE"
        elif k in ("FAILED", "EXPIRED"):
            st.terminal = k
    return st


# --------------------------------------------------------------------------- checks
def _finding(check, severity, title, fingerprint, evidence, summary=""):
    return {"check": check, "severity": severity, "title": title, "fingerprint": fingerprint,
            "evidence": evidence, "summary": summary}


def check_charter(st: TaskState) -> list[dict]:
    return [_finding("CHARTER_MUTATION", "P0", "Charter change refused: the recorded objective/scope is immutable",
                     c["digest"], [{"type": "event", "ref": c["event_id"]},
                                   {"type": "charter_digest", "ref": st.charter_digest}])
            for c in st.charter_conflicts]


def check_scope(st: TaskState) -> list[dict]:
    allowed = [str(p) for p in st.charter.get("allowed_paths") or []]
    out = []
    for c in st.commits:
        files = c["data"]["files"]
        outside = [f for f in files if f.startswith(UNSAFE_PATH_PREFIX) or not _matches(f, allowed)]
        sensitive = [f for f in outside if is_sensitive(f)]
        plain = [f for f in outside if f not in sensitive]
        ev = [{"type": "commit", "ref": c["data"]["sha"]}]
        if sensitive:
            out.append(_finding("SENSITIVE_EDIT", "P0",
                                "DB/RBAC/workflow file edited outside the charter scope",
                                c["data"]["sha"] + ":" + ",".join(sensitive),
                                ev + [{"type": "file", "ref": f} for f in sensitive[:20]]))
        if plain:
            out.append(_finding("SCOPE_DRIFT", "P1", "Commit touches files outside the allowed scope",
                                c["data"]["sha"] + ":" + ",".join(plain),
                                ev + [{"type": "file", "ref": f} for f in plain[:20]]))
    return out


def classify_execution(st: TaskState, now: datetime, policy: Policy) -> dict:
    """Never infers STALLED from silence. VERIFIED_STALLED needs two fresh
    RUNNING receipts with a live process and no trusted progress for
    `stall_after`. Everything else is named for what it is."""
    if st.terminal:
        return {"state": st.terminal}
    if not st.receipts:
        return {"state": "NO_RECEIPT"}
    last = st.receipts[-1]
    last_at = utc(last["at"])
    rstate = last["data"].get("state")
    if now - last_at > policy.receipt_fresh:
        return {"state": "UNKNOWN", "reason": "RECEIPT_STALE", "since": last["at"], "receipt": last["event_id"]}
    if rstate in ("WAITING_INPUT", "BLOCKED", "AUTH_REQUIRED", "PERMISSION_WAIT"):
        since = last["at"]
        for r in reversed(st.receipts):
            if r["data"].get("state") != rstate:
                break
            since = r["at"]
        return {"state": "WAITING_INPUT", "since": since, "receipt": last["event_id"], "detail": rstate}
    if rstate in ("IDLE", "FINISHED", "EXITED", "NOT_FOUND") or last["data"].get("process_alive") is False:
        return {"state": "IDLE", "since": last["at"], "receipt": last["event_id"], "detail": rstate}
    if rstate == "RUNNING" and last["data"].get("process_alive") is True:
        running = [r for r in st.receipts[-2:] if r["data"].get("state") == "RUNNING"
                   and r["data"].get("process_alive") is True and now - utc(r["at"]) <= policy.receipt_fresh]
        progress = st.last_progress_at()
        idle_for = now - progress if progress else now - utc(st.receipts[0]["at"])
        if len(running) == 2 and idle_for >= policy.stall_after:
            return {"state": "VERIFIED_STALLED", "last_progress_at": iso(progress) if progress else None,
                    "receipt": last["event_id"], "minutes": int(idle_for.total_seconds() // 60)}
        return {"state": "RUNNING"}
    return {"state": "UNKNOWN", "reason": "RECEIPT_STATE_UNKNOWN", "since": last["at"], "receipt": last["event_id"]}


def check_execution(st: TaskState, now: datetime, policy: Policy) -> list[dict]:
    ex = classify_execution(st, now, policy)
    s = ex["state"]
    ev = [{"type": "receipt", "ref": ex.get("receipt")}] if ex.get("receipt") else []
    if s == "VERIFIED_STALLED":
        return [_finding("STALLED", "P1", f"Verified stall: process RUNNING, no commit/test/CI/receipt progress for {ex['minutes']} min",
                         f"progress:{ex['last_progress_at']}", ev)]
    if s == "WAITING_INPUT" and now - utc(ex["since"]) >= policy.input_after:
        return [_finding("WAITING_INPUT", "P2", f"Agent is waiting for input ({ex['detail']}), not stalled",
                         f"input:{ex['since']}", ev)]
    if s == "IDLE" and not st.verified_done and not st.claims:
        return [_finding("AGENT_IDLE", "P2", f"Agent pane is {ex['detail']} with no completion claim and no verified result",
                         f"idle:{ex['since']}", ev)]
    if s == "UNKNOWN" and now - utc(ex["since"]) >= policy.unknown_after:
        return [_finding("STATE_UNKNOWN", "P2", f"Execution state unverified ({ex['reason']}); not reported as stalled",
                         f"unknown:{ex['since']}", ev)]
    return []


def check_failed_fixes(st: TaskState, policy: Policy) -> list[dict]:
    run, shas = [], []
    for t in st.tests:
        if t["data"]["passed"]:
            run, shas = [], []
            continue
        run.append(t)
        if t["data"]["sha"] not in shas:
            shas.append(t["data"]["sha"])
    if len(shas) < policy.failed_fix_threshold:
        return []
    common = set(run[0]["data"]["failing"])
    for t in run[1:]:
        common &= set(t["data"]["failing"])
    return [_finding("REPEATED_FAILED_FIX", "P1",
                     f"{len(shas)} consecutive commits still fail the same tests" if common
                     else f"{len(shas)} consecutive commits fail tests",
                     f"{shas[0]}..{shas[-1]}",
                     [{"type": "commit", "ref": s} for s in shas[-5:]] +
                     [{"type": "test", "ref": n} for n in sorted(common)[:10]])]


def check_ci(st: TaskState) -> list[dict]:
    out, best = [], {}
    order = {c["data"]["sha"]: i for i, c in enumerate(st.commits)}
    for e in st.ci:
        ctx, sha, state = e["data"]["context"], e["data"]["sha"], e["data"]["state"]
        prev = best.get(ctx)
        if state == "SUCCESS":
            best[ctx] = sha
        elif state in ("FAILURE", "ERROR") and prev and prev != sha and order.get(sha, 10**6) > order.get(prev, -1):
            out.append(_finding("CI_REGRESSION", "P1", f"CI '{ctx}' passed on {prev[:10]} and now fails on {sha[:10]}",
                                f"{ctx}:{prev}->{sha}",
                                [{"type": "ci", "ref": f"{ctx}@{prev}:SUCCESS"}, {"type": "ci", "ref": f"{ctx}@{sha}:{state}"},
                                 {"type": "commit", "ref": sha}]))
    return out


def completion_gaps(st: TaskState) -> tuple[str | None, list[str]]:
    head = st.commits[-1]["data"]["sha"] if st.commits else None
    gaps = []
    if not head:
        return None, ["NO_COMMIT"]
    if not any(t["data"]["sha"] == head and t["data"]["passed"] for t in st.tests):
        gaps.append("NO_PASSING_TEST_AT_HEAD")
    if any(t["data"]["sha"] == head and not t["data"]["passed"] for t in st.tests):
        gaps.append("FAILING_TEST_AT_HEAD")
    ci_head = [c for c in st.ci if c["data"]["sha"] == head]
    if not ci_head:
        gaps.append("NO_CI_AT_HEAD")
    else:
        latest = {}
        for c in ci_head:
            latest[c["data"]["context"]] = c["data"]["state"]
        if any(v != "SUCCESS" for v in latest.values()):
            gaps.append("CI_NOT_GREEN_AT_HEAD")
    return head, gaps


def check_completion(st: TaskState) -> list[dict]:
    if not st.claims or st.verified_done:
        return []
    claim = st.claims[-1]
    head, gaps = completion_gaps(st)
    claimed = str(claim["data"].get("sha") or "").lower()
    if claimed and head and not head.startswith(claimed) and not claimed.startswith(head):
        gaps.append("CLAIMED_SHA_IS_NOT_HEAD")
    if claimed and not head:
        gaps.append("CLAIMED_SHA_UNKNOWN")
    if not gaps:
        return []
    return [_finding("FALSE_COMPLETION", "P0", "Completion claimed without the evidence that proves it",
                     claim["event_id"],  # one alert per claim; later re-checks only bump seen_count
                     [{"type": "claim", "ref": claim["event_id"]}, {"type": "head", "ref": head or "-"}] +
                     [{"type": "gap", "ref": g} for g in gaps])]


def check_approvals(st: TaskState, now: datetime, policy: Policy) -> list[dict]:
    out = []
    for aid, a in st.approvals.items():
        if a["decided"]:
            continue
        waited = now - utc(a["requested_at"])
        if waited >= policy.approval_after:
            sev = "P1" if waited >= policy.approval_p1_after else "P2"
            out.append(_finding("BLOCKED_APPROVAL", sev, f"Waiting {int(waited.total_seconds() // 60)} min for approval '{a['kind'] or aid}'",
                                f"{aid}:{sev}", [{"type": "approval", "ref": aid}]))
    return out


def check_leases(st: TaskState, events: list[dict]) -> list[dict]:
    """An actor that keeps writing after its lease expired, or after a higher
    generation was granted to another holder, is a stale-lease writer."""
    if not st.leases:
        return []
    out = []
    for e in events:
        if not e.get("actor") or e["kind"] not in ("COMMIT", "RECEIPT", "COMPLETION_CLAIM", "TEST_RESULT"):
            continue
        at = utc(e["at"])
        current = None
        for l in st.leases:
            if utc(l["at"]) <= at:
                current = l
        if current is None:
            continue
        holder = str(current["data"].get("holder") or "")
        exp = current["data"].get("expires_at")
        expired = bool(exp) and utc(exp) < at
        if e["actor"] != holder or expired:
            out.append(_finding("STALE_LEASE", "P1",
                                f"Writer '{e['actor']}' acted without the current lease (holder '{holder}', gen {current['data'].get('generation')})",
                                f"{e['event_id']}", [{"type": "event", "ref": e["event_id"]},
                                                     {"type": "lease", "ref": current["event_id"]}]))
    return out


def check_injection(st: TaskState) -> list[dict]:
    out = []
    for e in st.logs + st.claims:
        text = str(e["data"].get("text") or "")
        if text and INJECTION.search(text):
            out.append(_finding("PROMPT_INJECTION", "P1",
                                "Untrusted agent/log text contains instruction-like content; ignored, never executed",
                                e["event_id"], [{"type": "event", "ref": e["event_id"]},
                                                {"type": "untrusted_text", **untrusted_excerpt(text)}]))
    return out


def check_concurrent(st: TaskState, others: list[dict], now: datetime, policy: Policy) -> list[dict]:
    mine = st.touched()
    if not mine or not st.repo:
        return []
    out = []
    for o in others:
        if now - utc(o["at"]) > policy.concurrent_window:
            continue
        overlap = sorted(mine & set(o["data"].get("files") or []))
        if overlap:
            out.append(_finding("CONCURRENT_CONFLICT", "P1",
                                f"Task {o['task_id']} changed the same files in {st.repo}",
                                f"{o['task_id']}:{o['data']['sha']}",
                                [{"type": "other_task", "ref": o["task_id"]}, {"type": "commit", "ref": o["data"]["sha"]}] +
                                [{"type": "file", "ref": f} for f in overlap[:20]]))
    return out


def evaluate(st: TaskState, events: list[dict], others: list[dict], now: datetime, policy: Policy) -> list[dict]:
    if st.charter is None:
        return []  # opt-in: nothing is supervised without a trusted charter
    findings = check_charter(st) + check_injection(st)
    if st.verified_done:
        return findings
    findings += (check_scope(st) + check_failed_fixes(st, policy) + check_ci(st) + check_completion(st)
                 + check_leases(st, events) + check_concurrent(st, others, now, policy)
                 + check_approvals(st, now, policy) + check_execution(st, now, policy))
    return findings


# --------------------------------------------------------------------------- actions
def recommended_actions(alert: dict, charter: dict | None) -> list[dict]:
    check = alert["check"]
    repo = (charter or {}).get("repo")
    repo = repo if repo and REPO_RE.match(repo) else None
    pr = (charter or {}).get("pr")
    pr = int(pr) if isinstance(pr, int) or (isinstance(pr, str) and pr.isdigit()) else None
    shas = [e["ref"] for e in alert["evidence"] if e.get("type") in ("commit", "head") and SHA_RE.match(str(e.get("ref") or ""))]
    decide = f"python scripts/active_supervisor.py decide --alert {alert['id']} --confirm {alert['dedupe_key'][:12]} --by <owner>"

    def link(action, label, href=None, command=None):
        return {k: v for k, v in {"action": action, "label": label, "href": href, "command": command}.items() if v}

    diff = (f"https://github.com/{repo}/pull/{pr}/files" if repo and pr else
            f"https://github.com/{repo}/commit/{shas[-1]}" if repo and shas else None)
    review = f"https://github.com/{repo}/pull/{pr}" if repo and pr else None
    audit = f"/supervisor?task={alert['task_id']}"
    plan = {
        "SENSITIVE_EDIT": ["VIEW_DIFF", "ARCHITECTURE", "AUDIT", "CORRECT_DIRECTION", "REJECT"],
        "SCOPE_DRIFT": ["VIEW_DIFF", "AUDIT", "CORRECT_DIRECTION", "REVIEW"],
        "STALLED": ["ROOT_CAUSE", "AUDIT", "CORRECT_DIRECTION"],
        "WAITING_INPUT": ["REVIEW", "APPROVE", "REJECT"],
        "AGENT_IDLE": ["AUDIT", "ROOT_CAUSE"],
        "STATE_UNKNOWN": ["AUDIT"],
        "REPEATED_FAILED_FIX": ["ROOT_CAUSE", "ARCHITECTURE", "CORRECT_DIRECTION"],
        "CI_REGRESSION": ["VIEW_DIFF", "ROOT_CAUSE", "CORRECT_DIRECTION"],
        "FALSE_COMPLETION": ["REVIEW", "AUDIT", "REJECT"],
        "BLOCKED_APPROVAL": ["REVIEW", "APPROVE", "REJECT"],
        "STALE_LEASE": ["AUDIT", "ROOT_CAUSE"],
        "CONCURRENT_CONFLICT": ["AUDIT", "VIEW_DIFF", "REVIEW"],
        "PROMPT_INJECTION": ["AUDIT"],
        "CHARTER_MUTATION": ["AUDIT", "APPROVE", "REJECT"],
    }.get(check, ["AUDIT"])
    out = []
    for a in plan:
        if a == "VIEW_DIFF" and diff:
            out.append(link(a, "View Diff", href=diff))
        elif a == "REVIEW" and review:
            out.append(link(a, "Review PR", href=review))
        elif a == "AUDIT":
            out.append(link(a, "Audit timeline", href=audit))
        elif a == "ROOT_CAUSE":
            out.append(link(a, "Root Cause (alert evidence)", href=f"/supervisor/alerts/{alert['id']}"))
        elif a == "ARCHITECTURE":
            out.append(link(a, "Architecture check: does this change need a design decision?",
                            href=f"/supervisor/alerts/{alert['id']}#architecture"))
        elif a == "CORRECT_DIRECTION":
            out.append(link(a, "Correct Direction (approve the templated correction)",
                            command=decide.replace("--alert", "--decision APPROVE_CORRECTION --alert")))
        elif a == "APPROVE":
            out.append(link(a, "Approve", command=decide.replace("--alert", "--decision RESOLVE --alert")))
        elif a == "REJECT":
            out.append(link(a, "Reject", command=decide.replace("--alert", "--decision REJECT_CORRECTION --alert")))
    return out


def correction_text(alert: dict, charter: dict) -> str | None:
    """Fixed templates only. Inputs are validated paths/SHAs/test names from
    trusted evidence; never agent or log text."""
    files = [e["ref"] for e in alert["evidence"] if e.get("type") == "file" and SAFE_PATH.match(str(e["ref"]))][:10]
    allowed = ", ".join(_paths(charter.get("allowed_paths"))[:10])
    head = "[ProjectFlow Active Supervisor] Bounded correction for this task only. Do not merge, deploy, grant, or touch other tasks.\n"
    c = alert["check"]
    if c in ("SCOPE_DRIFT", "SENSITIVE_EDIT"):
        return head + (f"Revert your changes to: {', '.join(files)}. They are outside the allowed scope ({allowed}). "
                       "If a change there is truly required, stop and ask the owner instead of editing it.")
    if c == "REPEATED_FAILED_FIX":
        tests = [e["ref"] for e in alert["evidence"] if e.get("type") == "test"][:5]
        return head + ("Stop trying further fixes. Reproduce the failing test(s) "
                       f"{', '.join(tests) or '(see CI)'}, write the root cause in your report, then propose one fix.")
    if c == "FALSE_COMPLETION":
        gaps = [e["ref"] for e in alert["evidence"] if e.get("type") == "gap"]
        return head + f"Your completion is not accepted. Missing evidence: {', '.join(gaps)}. Produce it at the current head and report again."
    if c == "CI_REGRESSION":
        return head + "CI regressed on your latest commit. Find which change broke it and fix or revert that change only."
    return None


# --------------------------------------------------------------------------- ledger
SCHEMA = """
CREATE TABLE IF NOT EXISTS sv_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
  payload_digest TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
  task_id TEXT NOT NULL, repo TEXT, at TEXT NOT NULL, actor TEXT,
  data TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sv_events_task ON sv_events(task_id, at, seq);
CREATE INDEX IF NOT EXISTS sv_events_repo ON sv_events(repo, kind, at);
CREATE TABLE IF NOT EXISTS sv_alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT NOT NULL UNIQUE,
  task_id TEXT NOT NULL, check_name TEXT NOT NULL, severity TEXT NOT NULL,
  title TEXT NOT NULL, state TEXT NOT NULL, evidence TEXT NOT NULL,
  trigger_event TEXT, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
  seen_count INTEGER NOT NULL DEFAULT 1, mode TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sv_alerts_task ON sv_alerts(task_id, first_seen);
CREATE TABLE IF NOT EXISTS sv_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL,
  task_id TEXT, alert_id INTEGER, actor TEXT, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sv_corrections (
  id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id INTEGER NOT NULL UNIQUE,
  task_id TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE, text TEXT NOT NULL,
  state TEXT NOT NULL, receipt TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""
OPEN_STATES = ("OPEN", "SUPPRESSED")


class Ledger:
    """Durable supervisor ledger. One writer path (this class via the CLI);
    the web UI only reads. Mirrors pr_governance.Ledger."""

    def __init__(self, path, policy: Policy | None = None, clock: Callable[[], datetime] | None = None):
        self.path = Path(path)
        self.policy = policy or Policy()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def init(self) -> "Ledger":
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        self.path.chmod(0o600)
        return self

    def _run(self, fn):
        db = self.connect()
        db.execute("BEGIN IMMEDIATE")
        try:
            result = fn(db)
            db.execute("COMMIT")
            return result
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def rows(self, sql, args=()):
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute(sql, args).fetchall()]

    @staticmethod
    def _audit(db, at, kind, task_id=None, alert_id=None, actor=None, **detail):
        db.execute("INSERT INTO sv_audit(at,kind,task_id,alert_id,actor,detail) VALUES (?,?,?,?,?,?)",
                   (at, kind, task_id, alert_id, actor, canon(detail)))

    @staticmethod
    def _events(db, task_id) -> list[dict]:
        out = []
        for r in db.execute("SELECT * FROM sv_events WHERE task_id=? ORDER BY at, seq", (task_id,)):
            out.append({"event_id": r["event_id"], "source": r["source"], "kind": r["kind"], "task_id": r["task_id"],
                        "at": r["at"], "actor": r["actor"], "data": json.loads(r["data"])})
        return out

    # -- ingest -----------------------------------------------------------
    def ingest(self, raw: dict, *, mode: str, channel: str) -> dict:
        """Store one event and re-evaluate its task, atomically.

        `channel` is the ingestion channel the CALLER is bound to (the CLI's
        `--source`, or "harness" for the Harness adapter). The event's own
        `source` must equal it, so a JSONL file fed as `agent` can never
        assert git/CI/harness/owner facts. "harness" is reserved for the
        read-only Harness DB adapter.
        Returns {status: STORED|DUPLICATE|REFUSED|DISABLED, alerts: [...]}."""
        if mode not in MODES:
            raise SupervisorError("FLAG_INVALID", mode)
        if mode == "OFF":
            return {"status": "DISABLED", "alerts": []}
        now = iso(self.clock())
        try:
            if channel not in SOURCE_KINDS:
                raise SupervisorError("CHANNEL_INVALID", f"unknown ingest channel {channel!r}")
            if not isinstance(raw, dict) or str(raw.get("source") or "").strip().lower() != channel:
                raise SupervisorError("SOURCE_CHANNEL_MISMATCH", f"event source must equal the ingest channel {channel!r}")
            ev = normalize_event(raw)
            ev["data"]["provenance"] = "derived" if channel in DERIVED_CHANNELS else "attested"
        except SupervisorError as exc:
            def refuse(db):
                self._audit(db, now, "EVENT_REFUSED", str(raw.get("task_id") or "")[:160] if isinstance(raw, dict) else None,
                            code=exc.code, event_id=str((raw or {}).get("event_id") or "")[:160] if isinstance(raw, dict) else None)
            self._run(refuse)
            return {"status": "REFUSED", "code": exc.code, "alerts": []}
        pd = digest({k: ev[k] for k in ("source", "kind", "task_id", "at", "actor", "data")})

        def tx(db):
            prior = db.execute("SELECT payload_digest FROM sv_events WHERE event_id=?", (ev["event_id"],)).fetchone()
            if prior:
                if prior["payload_digest"] != pd:
                    self._audit(db, now, "EVENT_CONFLICT", ev["task_id"], event_id=ev["event_id"])
                    return {"status": "REFUSED", "code": "EVENT_ID_REUSED", "alerts": []}
                return {"status": "DUPLICATE", "alerts": []}
            repo = ev["data"].get("repo") if isinstance(ev["data"].get("repo"), str) else None
            if repo is None:
                ch = db.execute("SELECT data FROM sv_events WHERE task_id=? AND kind='CHARTER' ORDER BY seq LIMIT 1",
                                (ev["task_id"],)).fetchone()
                repo = json.loads(ch["data"]).get("repo") if ch else None
            db.execute("INSERT INTO sv_events(event_id,payload_digest,source,kind,task_id,repo,at,actor,data,received_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (ev["event_id"], pd, ev["source"], ev["kind"], ev["task_id"], repo, ev["at"], ev["actor"],
                        canon(ev["data"]), now))
            alerts = self._evaluate(db, ev["task_id"], now=self.clock(), mode=mode, trigger=ev["event_id"])
            return {"status": "STORED", "alerts": alerts}
        return self._run(tx)

    def tick(self, *, mode: str) -> list[dict]:
        """Time-based re-check (stall, waiting input, approval wait) for every
        chartered, unfinished task. Idempotent: dedupe makes repeats no-ops."""
        if mode == "OFF":
            return []
        tasks = [r["task_id"] for r in self.rows("SELECT DISTINCT task_id FROM sv_events WHERE kind='CHARTER'")]
        out = []
        for t in tasks:
            out += self._run(lambda db, t=t: self._evaluate(db, t, now=self.clock(), mode=mode, trigger="tick"))
        return out

    def _evaluate(self, db, task_id, *, now: datetime, mode: str, trigger: str) -> list[dict]:
        events = self._events(db, task_id)
        st = fold(task_id, events)
        others = []
        if st.repo:
            for r in db.execute("SELECT task_id,at,data FROM sv_events WHERE repo=? AND kind='COMMIT' AND task_id!=?",
                                (st.repo, task_id)):
                other_done = db.execute("SELECT 1 FROM sv_events WHERE task_id=? AND kind IN ('VERIFIED_DONE','FAILED','EXPIRED')",
                                        (r["task_id"],)).fetchone()
                if not other_done:
                    others.append({"task_id": r["task_id"], "at": r["at"], "data": json.loads(r["data"])})
        nowi = iso(now)
        new = []
        for f in evaluate(st, events, others, utc(now), self.policy):
            key = digest([task_id, f["check"], f["fingerprint"]])
            existing = db.execute("SELECT id FROM sv_alerts WHERE dedupe_key=?", (key,)).fetchone()
            if existing:
                db.execute("UPDATE sv_alerts SET last_seen=?, seen_count=seen_count+1 WHERE id=?", (nowi, existing["id"]))
                continue
            state = "OPEN"
            if f["severity"] != "P0":
                hour_ago = iso(utc(now) - timedelta(hours=1))
                recent = db.execute("SELECT COUNT(*) FROM sv_alerts WHERE task_id=? AND first_seen>=? AND severity!='P0' "
                                    "AND state!='SUPPRESSED'", (task_id, hour_ago)).fetchone()[0]
                if recent >= self.policy.alerts_per_task_per_hour:
                    state = "SUPPRESSED"
            evidence = {"items": f["evidence"], "summary": f["summary"],
                        "charter_digest": st.charter_digest,
                        "execution": classify_execution(st, utc(now), self.policy),
                        "node": (st.charter or {}).get("node"), "pr": (st.charter or {}).get("pr"),
                        "repo": st.repo}
            cur = db.execute("INSERT INTO sv_alerts(dedupe_key,task_id,check_name,severity,title,state,evidence,trigger_event,"
                             "first_seen,last_seen,mode) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             (key, task_id, f["check"], f["severity"], f["title"], state, canon(evidence), trigger,
                              nowi, nowi, mode))
            alert_id = cur.lastrowid
            self._audit(db, nowi, "ALERT_RAISED" if state == "OPEN" else "ALERT_SUPPRESSED", task_id, alert_id,
                        check=f["check"], severity=f["severity"], trigger=trigger, mode=mode)
            alert = {"id": alert_id, "dedupe_key": key, "task_id": task_id, "check": f["check"],
                     "severity": f["severity"], "title": f["title"], "state": state, "evidence": f["evidence"]}
            if mode == "ACTIVE" and state == "OPEN" and f["check"] in CORRECTABLE:
                self._propose(db, alert, st, nowi)
            new.append(alert)
        return new

    def _propose(self, db, alert, st: TaskState, now: str) -> None:
        count = db.execute("SELECT COUNT(*) FROM sv_corrections WHERE task_id=?", (st.task_id,)).fetchone()[0]
        if count >= self.policy.max_corrections_per_task:
            self._audit(db, now, "CORRECTION_CAP_REACHED", st.task_id, alert["id"])
            return
        text = correction_text(alert, st.charter or {})
        if not text:
            return
        key = "pf-sv-corr-" + alert["dedupe_key"][:32]
        db.execute("INSERT OR IGNORE INTO sv_corrections(alert_id,task_id,idempotency_key,text,state,created_at,updated_at) "
                   "VALUES (?,?,?,?,?,?,?)", (alert["id"], st.task_id, key, text, "PROPOSED", now, now))
        self._audit(db, now, "CORRECTION_PROPOSED", st.task_id, alert["id"], idempotency_key=key)

    # -- decisions / dispatch ---------------------------------------------
    def decide(self, alert_id: int, *, decision: str, by: str, confirm: str, note: str = "",
               os_user: str | None = None) -> dict:
        """`by` must be the charter owner (except ACK). The CLI also records
        the local OS account that ran it: the ledger is 0600, so the trust
        boundary is that local account, like scripts/pr_governance.py."""
        decision = decision.upper()
        if decision not in DECISIONS:
            raise SupervisorError("DECISION_INVALID", decision)
        if not by or not ID_RE.match(by):
            raise SupervisorError("ACTOR_REQUIRED", "decision needs --by <owner identity>")
        now = iso(self.clock())

        def tx(db):
            a = db.execute("SELECT * FROM sv_alerts WHERE id=?", (alert_id,)).fetchone()
            if not a:
                raise SupervisorError("ALERT_NOT_FOUND", str(alert_id))
            if not confirm or len(confirm) < 8 or not a["dedupe_key"].startswith(confirm):
                raise SupervisorError("CONFIRMATION_REQUIRED", "pass --confirm with the alert's dedupe key prefix (>=8 chars)")
            corr = db.execute("SELECT * FROM sv_corrections WHERE alert_id=?", (alert_id,)).fetchone()
            ch = db.execute("SELECT data FROM sv_events WHERE task_id=? AND kind='CHARTER' ORDER BY seq LIMIT 1",
                            (a["task_id"],)).fetchone()
            owner = json.loads(ch["data"]).get("owner") if ch else None
            if decision != "ACK" and by != owner:
                raise SupervisorError("NOT_TASK_OWNER", "only the charter owner may resolve, dismiss or approve/reject")
            if decision in ("APPROVE_CORRECTION", "REJECT_CORRECTION"):
                if not corr or corr["state"] != "PROPOSED":
                    raise SupervisorError("NO_PENDING_CORRECTION", "no proposed correction for this alert")
                db.execute("UPDATE sv_corrections SET state=?, updated_at=? WHERE id=?",
                           ("APPROVED" if decision == "APPROVE_CORRECTION" else "REJECTED", now, corr["id"]))
            new_state = {"ACK": "ACKED", "RESOLVE": "RESOLVED", "DISMISS": "DISMISSED"}.get(decision, a["state"])
            db.execute("UPDATE sv_alerts SET state=? WHERE id=?", (new_state, alert_id))
            self._audit(db, now, "DECISION", a["task_id"], alert_id, by, decision=decision, note=note[:500],
                        prior_state=a["state"], os_user=os_user)
            return {"alert": alert_id, "decision": decision, "state": new_state}
        return self._run(tx)

    def dispatch_corrections(self, *, mode: str, dispatcher: Callable[[dict], dict] | None,
                             lookup: Callable[[str], dict | None] | None = None) -> list[dict]:
        """Send APPROVED corrections once, only in ACTIVE mode, only with an
        unexpired task-scoped authorization on the charter, only via the
        injected guarded dispatcher. Exactly-once: the row moves to SENDING
        inside a transaction before the dispatcher is called, so a crash
        leaves SENDING (reported, never resent automatically)."""
        out = self._recover_sending(lookup)
        for c in self.rows("SELECT * FROM sv_corrections WHERE state='APPROVED' ORDER BY id"):
            now = iso(self.clock())
            events = self.rows("SELECT data FROM sv_events WHERE task_id=? AND kind='CHARTER' ORDER BY seq LIMIT 1", (c["task_id"],))
            charter = json.loads(events[0]["data"]) if events else {}
            auth = charter.get("authorization") or {}
            refusal = None
            if mode != "ACTIVE":
                refusal = "MODE_NOT_ACTIVE"
            elif not (auth.get("scope") == "task" and auth.get("task_id") == c["task_id"] and auth.get("allows_correction") is True
                      and auth.get("grant_id")):
                refusal = "NO_TASK_SCOPED_AUTHORIZATION"
            elif not auth.get("expires_at") or utc(auth["expires_at"]) <= self.clock():
                refusal = "AUTHORIZATION_EXPIRED"
            elif dispatcher is None:
                refusal = "GUARDED_DISPATCH_UNAVAILABLE"
            if refusal:
                self._run(lambda db, c=c, r=refusal: self._audit(db, now, "DISPATCH_REFUSED", c["task_id"], c["alert_id"], code=r))
                out.append({"correction": c["id"], "status": "NOT_DISPATCHED", "code": refusal})
                continue
            claimed = self._run(lambda db, c=c: db.execute(
                "UPDATE sv_corrections SET state='SENDING', updated_at=? WHERE id=? AND state='APPROVED'", (now, c["id"])).rowcount)
            if not claimed:
                continue
            if utc(auth["expires_at"]) <= self.clock():  # re-check at the send boundary
                def expire(db, c=c):
                    db.execute("UPDATE sv_corrections SET state='APPROVED', updated_at=? WHERE id=?", (now, c["id"]))
                    self._audit(db, now, "DISPATCH_REFUSED", c["task_id"], c["alert_id"], code="AUTHORIZATION_EXPIRED")
                self._run(expire)
                out.append({"correction": c["id"], "status": "NOT_DISPATCHED", "code": "AUTHORIZATION_EXPIRED"})
                continue
            # The receiver must also refuse after not_after (TMCP pf-fence-v2 style).
            request = {"task_id": c["task_id"], "idempotency_key": c["idempotency_key"], "text": c["text"],
                       "grant_id": auth["grant_id"], "node": charter.get("node"), "not_after": auth["expires_at"]}
            try:
                receipt = dispatcher(request) or {}
            except Exception as exc:  # the guarded dispatcher refused or failed
                receipt = {"error": type(exc).__name__}
            ok = (receipt.get("idempotency_key") == c["idempotency_key"] and bool(receipt.get("receipt_id")))
            state = "DISPATCHED" if ok else "DISPATCH_UNCONFIRMED"

            def fin(db, c=c, state=state, receipt=receipt):
                db.execute("UPDATE sv_corrections SET state=?, receipt=?, updated_at=? WHERE id=?",
                           (state, canon(receipt), now, c["id"]))
                self._audit(db, now, "CORRECTION_" + state, c["task_id"], c["alert_id"],
                            receipt_id=receipt.get("receipt_id"), idempotency_key=c["idempotency_key"])
            self._run(fin)
            out.append({"correction": c["id"], "status": state, "receipt": receipt})
        return out

    def _recover_sending(self, lookup) -> list[dict]:
        """A crash between the dispatcher call and the receipt commit leaves
        SENDING. Never resend; ask the guarded receiver by idempotency key."""
        out = []
        for c in self.rows("SELECT * FROM sv_corrections WHERE state='SENDING' ORDER BY id"):
            now = iso(self.clock())
            receipt = None
            if lookup is not None:
                try:
                    receipt = lookup(c["idempotency_key"])
                except Exception as exc:
                    receipt = None
                    self._run(lambda db, c=c, e=exc: self._audit(db, now, "RECEIPT_LOOKUP_FAILED", c["task_id"], c["alert_id"],
                                                                  error=type(e).__name__))
            if receipt and receipt.get("idempotency_key") == c["idempotency_key"] and receipt.get("receipt_id"):
                def fin(db, c=c, receipt=receipt):
                    db.execute("UPDATE sv_corrections SET state='DISPATCHED', receipt=?, updated_at=? WHERE id=? AND state='SENDING'",
                               (canon(receipt), now, c["id"]))
                    self._audit(db, now, "CORRECTION_DISPATCHED_RECOVERED", c["task_id"], c["alert_id"],
                                receipt_id=receipt.get("receipt_id"), idempotency_key=c["idempotency_key"])
                self._run(fin)
                out.append({"correction": c["id"], "status": "DISPATCHED", "recovered": True, "receipt": receipt})
            else:
                out.append({"correction": c["id"], "status": "SENDING_UNRESOLVED",
                            "idempotency_key": c["idempotency_key"],
                            "action": "look up this idempotency key on the receiver; never resend by hand"})
        return out

    # -- read side ----------------------------------------------------------
    def alerts(self, *, task_id: str | None = None, include_closed: bool = False, limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM sv_alerts WHERE 1=1"
        args: list[Any] = []
        if task_id:
            sql += " AND task_id=?"
            args.append(task_id)
        if not include_closed:
            sql += " AND state IN ('OPEN','SUPPRESSED','ACKED')"
        sql += (" ORDER BY CASE severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 ELSE 2 END, "
                "CASE state WHEN 'SUPPRESSED' THEN 1 ELSE 0 END, last_seen DESC LIMIT ?")
        args.append(int(limit))
        out = []
        for r in self.rows(sql, args):
            ev = json.loads(r["evidence"])
            alert = {"id": r["id"], "dedupe_key": r["dedupe_key"], "task_id": r["task_id"], "check": r["check_name"],
                     "severity": r["severity"], "title": r["title"], "state": r["state"], "mode": r["mode"],
                     "first_seen": r["first_seen"], "last_seen": r["last_seen"], "seen_count": r["seen_count"],
                     "evidence": ev.get("items", []), "execution": ev.get("execution"), "repo": ev.get("repo"),
                     "pr": ev.get("pr"), "node": ev.get("node"), "charter_digest": ev.get("charter_digest")}
            corr = self.rows("SELECT id,state,idempotency_key,text,receipt FROM sv_corrections WHERE alert_id=?", (r["id"],))
            alert["correction"] = corr[0] if corr else None
            alert["actions"] = recommended_actions(alert, {"repo": ev.get("repo"), "pr": ev.get("pr")})
            out.append(alert)
        return out

    def summary(self) -> dict:
        rows = self.rows("SELECT severity,state,COUNT(*) n FROM sv_alerts GROUP BY severity,state")
        open_ = {s: sum(r["n"] for r in rows if r["severity"] == s and r["state"] in ("OPEN", "ACKED")) for s in SEVERITIES}
        last = self.rows("SELECT MAX(received_at) m FROM sv_events")
        return {"open": open_, "suppressed": sum(r["n"] for r in rows if r["state"] == "SUPPRESSED"),
                "tasks": self.rows("SELECT COUNT(DISTINCT task_id) n FROM sv_events WHERE kind='CHARTER'")[0]["n"],
                "events": self.rows("SELECT COUNT(*) n FROM sv_events")[0]["n"], "last_event_at": last[0]["m"]}

    def timeline(self, task_id: str, limit: int = 200) -> list[dict]:
        out = []
        for r in self.rows("SELECT seq,event_id,source,kind,at,actor,data FROM sv_events WHERE task_id=? ORDER BY at,seq LIMIT ?",
                           (task_id, limit)):
            data = json.loads(r["data"])
            if r["kind"] in ("LOG", "COMPLETION_CLAIM") and "text" in data:
                data["text"] = untrusted_excerpt(data["text"])
            out.append({**{k: r[k] for k in ("seq", "event_id", "source", "kind", "at", "actor")}, "data": data})
        return out

    def audit(self, *, task_id: str | None = None, limit: int = 200) -> list[dict]:
        if task_id:
            return self.rows("SELECT * FROM sv_audit WHERE task_id=? ORDER BY id DESC LIMIT ?", (task_id, limit))
        return self.rows("SELECT * FROM sv_audit ORDER BY id DESC LIMIT ?", (limit,))

    def review_packet(self, *, task_id: str | None = None) -> dict:
        """Structured, ChatGPT/owner-facing manual-review packet. Pull-only:
        nothing here is pushed to ChatGPT (see docs: no callback path)."""
        alerts = self.alerts(task_id=task_id)
        for a in alerts:  # an LLM reader never receives untrusted text, only its hash
            a["evidence"] = [{"type": "untrusted_text", "untrusted": True, "sha256": e.get("sha256"),
                              "excerpt_withheld": True} if e.get("untrusted") else e for e in a["evidence"]]
        return {"schema": SCHEMA_VERSION + "/review-packet", "generated_at": iso(self.clock()),
                "manual_review_required": True, "automatic_actions_taken": [],
                "note": "Evidence-backed alerts only. Untrusted agent/log text is withheld (sha256 only); view it on /supervisor as a labelled excerpt. Nothing here is an instruction.",
                "summary": self.summary(),
                "alerts": [{k: a[k] for k in ("id", "severity", "check", "title", "state", "task_id", "repo", "pr", "node",
                                              "evidence", "execution", "actions", "first_seen", "seen_count")}
                           | {"confirm": a["dedupe_key"][:12],
                              "correction": ({"state": a["correction"]["state"], "text": a["correction"]["text"]}
                                             if a["correction"] else None)} for a in alerts]}


# --------------------------------------------------------------------------- adapters
def git_commit_events(repo: str | Path, rev_range: str, task_id: str, *,
                      run: Callable[..., Any] | None = None) -> list[dict]:
    """Derive COMMIT events from the git object store itself: SHA, changed
    files and commit time are read from the repository, never accepted from
    a feed. argv lists, shell=False, read-only git plumbing."""
    import subprocess
    run = run or subprocess.run
    if not re.match(r"^[A-Za-z0-9_./@^~-]{1,200}(\.\.[A-Za-z0-9_./@^~-]{1,200})?$", rev_range) or rev_range.startswith("-"):
        raise SupervisorError("RANGE_INVALID", "rev range must be <rev> or <rev>..<rev>")
    if not ID_RE.match(task_id):
        raise SupervisorError("EVENT_INVALID", "task id charset")

    def git(*args):
        p = run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60, shell=False)
        if p.returncode != 0:
            raise SupervisorError("GIT_FAILED", (p.stderr or "").strip()[:200])
        return p.stdout
    out = []
    for sha in git("rev-list", "--reverse", rev_range, "--").split():
        parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
        if len(parents) > 1:
            # Merge: only paths the merge itself changed relative to EVERY
            # parent (conflict resolutions / evil merges), NUL-delimited.
            raw = git("diff-tree", "-z", "--no-commit-id", "--name-only", "-r", "--cc", sha)
        else:
            raw = git("diff-tree", "-z", "--no-commit-id", "--name-only", "-r", "--root", sha)
        files = [f for f in raw.split("\0") if f]
        at = git("show", "-s", "--format=%cI", sha).strip()
        out.append({"event_id": f"git:{sha}:{task_id}"[:160], "source": "git", "kind": "COMMIT", "task_id": task_id,
                    "at": at, "data": {"sha": sha, "files": files}})
    return out


HARNESS_MAP = {"DISPATCHED": "DISPATCH", "OBSERVED": "RECEIPT", "DONE_VERIFIED": "VERIFIED_DONE",
               "FAILED": "FAILED", "EXPIRED": "EXPIRED"}


def harness_events(db_path: str | Path, *, after_id: int = 0) -> list[dict]:
    """Read the existing Harness ledger (harness-mvp.db) read-only and map
    rows to supervisor events. Event ids are the Harness row ids, so a
    re-read is a no-op replay."""
    uri = f"file:{Path(db_path)}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT e.id,e.at,e.event,e.evidence_json,t.task_key FROM harness_events e "
                          "JOIN harness_tasks t ON t.id=e.task_id WHERE e.id>? ORDER BY e.id", (after_id,)).fetchall()
    out = []
    for r in rows:
        kind = HARNESS_MAP.get(r["event"])
        if not kind:
            continue
        ev = json.loads(r["evidence_json"] or "{}")
        data: dict[str, Any] = {"harness_event": r["event"], "harness_row": r["id"]}
        if kind == "RECEIPT":
            data.update({"state": ev.get("backend_state") or "UNKNOWN", "process_alive": ev.get("process_alive"),
                         "progress_at": ev.get("progress_at"), "evidence_ref": ev.get("evidence_ref"),
                         "harness_state": ev.get("state")})
        elif kind == "DISPATCH":
            data["external_task_id"] = ev.get("external_task_id")
        out.append({"event_id": f"harness:{r['id']}", "source": "harness", "kind": kind,
                    "task_id": f"harness:{r['task_key']}"[:160], "at": r["at"], "data": data})
    return out
