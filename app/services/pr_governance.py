"""PR lifecycle governance (#133): one durable ledger for PR state, an
actionable remediation queue, the task completion gate and release
manifest validation.

This module is policy *enforcement*, not documentation:

* ``assess_pr`` turns a GitHub PR snapshot plus the base branch protection
  into flags (AGED, UNOWNED, CI_FAILING, CONFLICTING, SUPERSEDED, ...) and
  exactly one next action. A PR may only be merged automatically when the
  repository is inside the configured merge scope, branch protection with
  required checks exists, every required check is SUCCESS on the exact head
  SHA, the exact head was reviewed independently and GitHub reports it
  mergeable and up to date. Anything else is a blocker, never a bypass.
* ``Ledger`` persists snapshots, one open work item per PR (deduplicated),
  ownership leases, bounded attempts, handoffs, review/supersede receipts,
  registered tasks and completion verdicts, all in one SQLite file with
  ``BEGIN IMMEDIATE`` transactions.
* ``evaluate_completion`` is the completion gate: a CODE task is DONE only
  after a reviewed merge of the exact head and a passing post-merge check
  bound to the merge commit; a DEPLOY task additionally needs an approval
  record, a valid release manifest and acceptance evidence for the exact
  revision. A claimed DONE that fails the gate is FALSE_DONE.
* ``validate_release_manifest`` refuses stale artifacts/evidence, missing
  required fixes and unverified hardware claims.

It never writes to GitHub itself; ``scripts/pr_governance.py`` is the only
executor, and it re-reads the PR and passes ``--match-head-commit`` so the
merge is refused by GitHub if the head moved. Existing ProjectFlow task
state (``TaskDecisionService``) and Terminal MCP dispatch are untouched:
this ledger covers fleet PRs, including repositories ProjectFlow does not
manage, and dispatches nothing.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

POLICY_VERSION = "PR_LIFECYCLE_V1"
AGE_LIMIT_HOURS = 24
MAX_ATTEMPTS = 3
DEFAULT_LEASE_SECONDS = 4 * 3600

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
OWNER_RE = re.compile(r"^[A-Za-z0-9_.:@/+-]{1,120}$")
SUPERSEDE_RE = re.compile(r"(?i)\bsuperseded\s+by\s+#(\d+)\b")

CHECK_OK = {"SUCCESS", "NEUTRAL", "SKIPPED"}  # acceptable for *reported* (non-required) checks only
REQUIRED_OK = {"SUCCESS"}  # a required check that is skipped/neutral is not a pass
CHECK_FAIL = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE"}

# Next-action kinds. ``actionable`` means a remediation owner can act now;
# WAIT_* items are tracked but nobody should be woken for them.
ACTIONS = {
    "CLOSE_SUPERSEDED": "Close with the documented successor link (evidence recorded).",
    "WAIT_DEPENDENCY": "Stacked on an open PR; integrate the parent first.",
    "RETARGET": "Parent branch is gone or merged; retarget this PR onto the default branch.",
    "RESOLVE_CONFLICT": "Rebase/merge the base branch in the PR's own branch; no force-push.",
    "FIX_CI": "A required or reported check failed on the exact head; fix and push.",
    "ADDRESS_REVIEW": "Review requested changes on this head; address them.",
    "FINISH_DRAFT": "Draft older than the age limit: finish and mark ready, or close with a reason.",
    "RUN_CI": "Required checks have not reported on the exact head.",
    "WAIT_CI": "Required checks are running on the exact head.",
    "UPDATE_BRANCH": "Branch is behind the protected base; update it (no force-push).",
    "REVIEW": "Needs an independent review receipt for the exact head SHA.",
    "MERGE": "Eligible: merge with --match-head-commit inside the authorized scope.",
    "ESCALATE_MERGE": "Merge-ready but outside the automatic merge scope or protection; owner/admin decision.",
    "ESCALATE": "Retries exhausted or genuine approval required; see escalation link.",
}
NOT_ACTIONABLE = {"WAIT_DEPENDENCY", "WAIT_CI"}
OPEN_STATES = ("OPEN", "CLAIMED", "ESCALATED")

TASK_KINDS = {"CODE", "DEPLOY"}
# Single source for the task envelope; templates/agent-task-contract.md is
# tested against this tuple.
TASK_REQUIRED_FIELDS = ("task_id", "kind", "scope", "owner", "repository", "pr", "head_sha")
DEPLOY_REQUIRED_FIELDS = ("release_manifest", "approval", "acceptance")
CLAIMABLE_STATUSES = {"DONE", "BLOCKED", "IN_PROGRESS"}


def utcnow() -> int:
    return int(time.time())


def parse_ts(value) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())


def iso(ts: int | None) -> str | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(obj) -> str:
    return hashlib.sha256(_canon(obj).encode()).hexdigest()


def branch_agent(head_ref: str | None) -> str | None:
    """``agent/<agent>/<task>`` (AGENTS.md naming) -> ``<agent>``."""
    parts = (head_ref or "").split("/")
    return parts[1] if len(parts) >= 3 and parts[0] in ("agent", "integration") and parts[1] else None


def identity_family(identity: str | None) -> str:
    """``claude@dell/session`` -> ``claude``; ``github:login`` -> ``github:login``."""
    text = (identity or "").strip().lower()
    return text if text.startswith("github:") else re.split(r"[@:/]", text, maxsplit=1)[0]


# --------------------------------------------------------------------------- checks / CI
def normalize_checks(rollup) -> dict[str, str]:
    """GitHub statusCheckRollup (CheckRun + StatusContext) -> {name: STATE}.
    The latest entry for a name wins when GitHub repeats it."""
    out: dict[str, str] = {}
    for item in rollup or []:
        name = item.get("name") or item.get("context")
        if not name:
            continue
        if item.get("__typename") == "StatusContext" or "context" in item:
            state = str(item.get("state") or "PENDING").upper()
        else:
            status = str(item.get("status") or "").upper()
            state = str(item.get("conclusion") or "").upper() if status in ("COMPLETED", "") else "PENDING"
            state = state or "PENDING"
        out[name] = state
    return out


def ci_state(checks: dict[str, str], required: list[str] | None) -> dict:
    """Required contexts decide when protection declares them; otherwise every
    reported check counts (a repo without checks is MISSING, never PASS)."""
    names = list(required) if required else sorted(checks)
    if not names:
        return {"state": "MISSING", "failing": [], "pending": [], "missing": [], "basis": "none"}
    failing = [n for n in names if checks.get(n) in CHECK_FAIL]
    missing = [n for n in names if n not in checks]
    ok = REQUIRED_OK if required else CHECK_OK
    # A required check reported as NEUTRAL/SKIPPED never counts as SUCCESS.
    failing += [n for n in names if required and checks.get(n) in CHECK_OK - REQUIRED_OK]
    pending = [n for n in names if n in checks and checks[n] not in ok and checks[n] not in CHECK_FAIL and n not in failing]
    # A failing non-required check is still a defect the owner must see.
    extra_failing = [n for n, s in checks.items() if s in CHECK_FAIL and n not in names]
    if failing:
        state = "FAILURE"
    elif missing:
        state = "MISSING"
    elif pending:
        state = "PENDING"
    else:
        state = "SUCCESS"
    return {"state": state, "failing": failing, "pending": pending, "missing": missing,
            "extra_failing": extra_failing, "basis": "required" if required else "reported"}


# --------------------------------------------------------------------------- assessment
def assess_pr(pr: dict, *, repository: str, protection: dict | None, now: int,
              owner: str | None = None, reviews: list[dict] | None = None,
              supersede: dict | None = None, open_prs: dict | None = None,
              default_branch: str = "main", merge_scope: set[str] | frozenset = frozenset(),
              age_limit_hours: int = AGE_LIMIT_HOURS) -> dict:
    """Pure classification of one open PR. ``protection`` is the normalized
    ``{"protected": bool, "required_checks": [...], "required_approvals": n,
    "strict": bool}`` or None when it could not be read (fail closed)."""
    number = int(pr["number"])
    head = str(pr.get("headRefOid") or "")
    open_prs = open_prs or {}
    created = parse_ts(pr.get("createdAt"))
    updated = parse_ts(pr.get("updatedAt"))
    age_h = round((now - created) / 3600, 1) if created else None
    idle_h = round((now - updated) / 3600, 1) if updated else None
    flags: list[str] = []
    blockers: list[str] = []

    prot = protection or {"protected": None, "required_checks": [], "required_approvals": 0, "strict": False}
    checks = normalize_checks(pr.get("statusCheckRollup"))
    ci = ci_state(checks, prot.get("required_checks") or None)
    mergeable = str(pr.get("mergeable") or "UNKNOWN").upper()
    merge_state = str(pr.get("mergeStateStatus") or "UNKNOWN").upper()
    draft = bool(pr.get("isDraft"))
    base = pr.get("baseRefName") or ""
    assignees = [a.get("login") for a in pr.get("assignees") or [] if a.get("login")]
    effective_owner = owner or (f"github:{assignees[0]}" if assignees else None)

    if age_h is not None and age_h > age_limit_hours:
        flags.append("AGED")
    if not effective_owner:
        flags.append("UNOWNED")
    if draft:
        flags.append("DRAFT")
    if mergeable == "CONFLICTING" or merge_state == "DIRTY":
        flags.append("CONFLICTING")
    if ci["state"] == "FAILURE" or ci.get("extra_failing"):
        flags.append("CI_FAILING")
    elif ci["state"] in ("MISSING", "PENDING"):
        flags.append("CI_" + ci["state"])
    if merge_state == "BEHIND":
        flags.append("BEHIND")

    # Stacked PRs: base is another PR's head branch.
    depends_on = None
    if base and base != default_branch:
        flags.append("STACKED")
        parent = next((p for p in open_prs.values() if p.get("headRefName") == base and int(p["number"]) != number), None)
        depends_on = int(parent["number"]) if parent else None

    # Supersede needs recorded evidence and a real successor.
    superseded_by = None
    claimed = SUPERSEDE_RE.search(pr.get("body") or "")
    if supersede:
        superseded_by = int(supersede["successor"])
        flags.append("SUPERSEDED")
    elif claimed:
        flags.append("SUPERSEDE_CLAIMED_UNVERIFIED")

    # Review: GitHub approval from a non-author, or a ledger receipt bound to
    # this exact head by an identity that never owned the PR.
    review_state, review_source = "NONE", None
    for r in reviews or []:
        if r.get("head_sha") != head:
            continue
        # Ledger receipts are attested, not authenticated (shared login, #127).
        review_state, review_source = ("CHANGES_REQUESTED" if r.get("verdict") == "FAIL" else "PASS"), "ATTESTED"
        if review_state == "CHANGES_REQUESTED":
            break
    gh_review = str(pr.get("reviewDecision") or "").upper()
    if gh_review == "CHANGES_REQUESTED":
        review_state, review_source = "CHANGES_REQUESTED", "GITHUB"
    elif gh_review == "APPROVED" and review_state != "CHANGES_REQUESTED":
        review_state, review_source = "PASS", "GITHUB"
    if review_state == "CHANGES_REQUESTED":
        flags.append("CHANGES_REQUESTED")
    elif review_state == "NONE":
        flags.append("UNREVIEWED")

    # Merge eligibility: every rule is a named blocker, nothing is waived.
    if draft:
        blockers.append("DRAFT")
    if base != default_branch:
        blockers.append("BASE_NOT_DEFAULT_BRANCH")
    if prot.get("protected") is None:
        blockers.append("PROTECTION_UNKNOWN")
    elif not prot.get("protected"):
        blockers.append("BRANCH_UNPROTECTED")
    elif not prot.get("required_checks"):
        blockers.append("NO_REQUIRED_CHECKS")
    if ci["state"] != "SUCCESS":
        blockers.append("CI_" + ci["state"])
    if mergeable != "MERGEABLE":
        blockers.append("NOT_MERGEABLE_" + mergeable)
    if merge_state not in ("CLEAN", "HAS_HOOKS"):
        blockers.append("MERGE_STATE_" + merge_state)
    if review_state != "PASS":
        blockers.append("REVIEW_" + review_state)
    if superseded_by or claimed:
        blockers.append("SUPERSEDED")
    if not SHA_RE.match(head):
        blockers.append("HEAD_SHA_INVALID")
    technically_ready = not blockers
    in_scope = repository in merge_scope
    if technically_ready and not in_scope:
        blockers.append("OUTSIDE_MERGE_SCOPE")
    merge_eligible = not blockers

    # Exactly one next action, highest priority first.
    if superseded_by:
        kind = "CLOSE_SUPERSEDED"
    elif "STACKED" in flags and depends_on:
        kind = "WAIT_DEPENDENCY"
    elif "STACKED" in flags:
        kind = "RETARGET"
    elif "CONFLICTING" in flags:
        kind = "RESOLVE_CONFLICT"
    elif "CI_FAILING" in flags:
        kind = "FIX_CI"
    elif review_state == "CHANGES_REQUESTED":
        kind = "ADDRESS_REVIEW"
    elif draft:
        kind = "FINISH_DRAFT"
    elif ci["state"] == "MISSING":
        kind = "RUN_CI"
    elif ci["state"] == "PENDING":
        kind = "WAIT_CI"
    elif merge_state == "BEHIND":
        kind = "UPDATE_BRANCH"
    elif review_state != "PASS":
        kind = "REVIEW"
    elif merge_eligible:
        kind = "MERGE"
    else:
        kind = "ESCALATE_MERGE"
    # A young, owned draft is ordinary work in progress, not backlog.
    actionable = kind not in NOT_ACTIONABLE and not (
        kind == "FINISH_DRAFT" and "AGED" not in flags and "UNOWNED" not in flags)

    return {
        "repository": repository, "number": number, "url": pr.get("url"),
        "title": pr.get("title") or "", "head_sha": head, "head_ref": pr.get("headRefName"),
        "base": base, "draft": draft, "created_at": iso(created), "updated_at": iso(updated),
        "age_hours": age_h, "idle_hours": idle_h, "owner": effective_owner,
        "author_agent": branch_agent(pr.get("headRefName")), "flags": flags,
        "ci": ci, "checks": checks, "mergeable": mergeable, "merge_state": merge_state,
        "review": review_state, "review_source": review_source, "protection": prot, "depends_on": depends_on,
        "superseded_by": superseded_by, "merge_blockers": blockers,
        "technically_merge_ready": technically_ready, "merge_eligible": merge_eligible,
        "next_action": {"kind": kind, "detail": ACTIONS[kind]}, "actionable": actionable,
        "policy": POLICY_VERSION,
    }


def normalize_protection(raw: dict | None, *, readable: bool) -> dict | None:
    """``gh api repos/O/R/branches/B/protection`` -> normalized dict. A 404
    ("Branch not protected") is ``protected: False``; an unreadable answer
    (auth/permission/network) is None, which blocks merging."""
    if not readable:
        return None
    if not raw:
        return {"protected": False, "required_checks": [], "required_approvals": 0, "strict": False, "enforce_admins": False}
    rsc = raw.get("required_status_checks") or {}
    contexts = list(rsc.get("contexts") or []) or [c.get("context") for c in rsc.get("checks") or [] if c.get("context")]
    reviews = raw.get("required_pull_request_reviews") or {}
    return {
        "protected": True,
        "required_checks": sorted(set(contexts)),
        "required_approvals": int(reviews.get("required_approving_review_count") or 0),
        "strict": bool(rsc.get("strict")),
        "enforce_admins": bool((raw.get("enforce_admins") or {}).get("enabled")),
    }


# --------------------------------------------------------------------------- ledger
SCHEMA = """
CREATE TABLE IF NOT EXISTS pr_snapshots (
  repository TEXT NOT NULL, number INTEGER NOT NULL, state TEXT NOT NULL,
  head_sha TEXT, assessment TEXT NOT NULL, digest TEXT NOT NULL,
  first_seen INTEGER NOT NULL, observed_at INTEGER NOT NULL,
  merge_commit TEXT, closed_at INTEGER,
  PRIMARY KEY (repository, number)
);
CREATE TABLE IF NOT EXISTS work_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dedupe_key TEXT NOT NULL, repository TEXT NOT NULL, number INTEGER NOT NULL,
  kind TEXT NOT NULL, head_sha TEXT, state TEXT NOT NULL,
  owner TEXT, lease_until INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL, actionable INTEGER NOT NULL,
  reason TEXT, escalation TEXT, created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL, resolved_at INTEGER, resolution TEXT
);
-- At most one open item per PR: the dedupe guarantee is in the schema.
CREATE UNIQUE INDEX IF NOT EXISTS work_items_one_open
  ON work_items(repository, number) WHERE state IN ('OPEN','CLAIMED','ESCALATED');
CREATE TABLE IF NOT EXISTS handoffs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER NOT NULL,
  from_owner TEXT, to_owner TEXT, reason TEXT NOT NULL,
  checkpoint TEXT, at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS review_receipts (
  repository TEXT NOT NULL, number INTEGER NOT NULL, head_sha TEXT NOT NULL,
  reviewer TEXT NOT NULL, verdict TEXT NOT NULL, evidence TEXT NOT NULL,
  at INTEGER NOT NULL, PRIMARY KEY (repository, number, head_sha, reviewer)
);
CREATE TABLE IF NOT EXISTS supersedes (
  repository TEXT NOT NULL, number INTEGER NOT NULL, successor INTEGER NOT NULL,
  evidence TEXT NOT NULL, recorded_by TEXT NOT NULL, at INTEGER NOT NULL,
  PRIMARY KEY (repository, number)
);
CREATE TABLE IF NOT EXISTS tasks (
  task_id TEXT PRIMARY KEY, kind TEXT NOT NULL, repository TEXT NOT NULL,
  pr INTEGER NOT NULL, envelope TEXT NOT NULL, status TEXT NOT NULL,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS tasks_one_per_pr ON tasks(kind, repository, pr);
CREATE TABLE IF NOT EXISTS completions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
  claimed TEXT, verdict TEXT NOT NULL, reasons TEXT NOT NULL,
  facts_digest TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL,
  kind TEXT NOT NULL, repository TEXT, number INTEGER, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at INTEGER NOT NULL,
  finished_at INTEGER, repositories TEXT NOT NULL, summary TEXT
);
"""


class GovernanceError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _check_owner(owner: str) -> str:
    if not owner or not OWNER_RE.match(owner):
        raise GovernanceError("OWNER_INVALID", "owner must be a short identity like claude@dell/<session>")
    return owner


class Ledger:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def init(self) -> "Ledger":
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        self.path.chmod(0o600)
        return self

    # -- helpers ----------------------------------------------------------
    def _tx(self):
        db = self.connect()
        db.execute("BEGIN IMMEDIATE")
        return db

    @staticmethod
    def _event(db, event_kind, repository=None, number=None, now=None, **detail):
        db.execute("INSERT INTO events(at,kind,repository,number,detail) VALUES (?,?,?,?,?)",
                   (now or utcnow(), event_kind, repository, number, _canon(detail)))

    def _run(self, fn):
        db = self._tx()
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

    # -- receipts ---------------------------------------------------------
    def reviews_for(self, repository, number):
        return self.rows("SELECT * FROM review_receipts WHERE repository=? AND number=? ORDER BY at", (repository, number))

    def owners_of(self, db, repository, number) -> set[str]:
        owners = {r[0] for r in db.execute(
            "SELECT owner FROM work_items WHERE repository=? AND number=? AND owner IS NOT NULL", (repository, number))}
        owners |= {r[0] for r in db.execute(
            "SELECT h.from_owner FROM handoffs h JOIN work_items w ON w.id=h.item_id "
            "WHERE w.repository=? AND w.number=? AND h.from_owner IS NOT NULL", (repository, number))}
        owners |= {r[0] for r in db.execute(
            "SELECT json_extract(envelope,'$.owner') FROM tasks WHERE repository=? AND pr=?",
            (repository, number)) if r[0]}
        return owners

    def record_review(self, *, repository, number, head_sha, reviewer, verdict, evidence, author_agent=None, now=None):
        now = now or utcnow()
        if verdict not in ("PASS", "FAIL"):
            raise GovernanceError("VERDICT_INVALID", "verdict must be PASS or FAIL")
        if not SHA_RE.match(head_sha or ""):
            raise GovernanceError("HEAD_SHA_INVALID", "review must name the exact 40-hex head SHA")
        if not (evidence or "").strip():
            raise GovernanceError("EVIDENCE_REQUIRED", "a review receipt needs an evidence link or digest")
        _check_owner(reviewer)

        def fn(db):
            owners = self.owners_of(db, repository, number)
            # Independence: never a recorded owner/claimant/task owner. With no
            # recorded authorship the branch agent family is the only signal,
            # so a same-family reviewer is refused (fail closed).
            if reviewer in owners:
                raise GovernanceError("SELF_REVIEW", "reviewer owned this PR; an independent reviewer is required")
            if not owners and author_agent and identity_family(reviewer) == author_agent.lower():
                raise GovernanceError("SELF_REVIEW", "authorship unrecorded and reviewer shares the branch agent family")
            db.execute("INSERT OR REPLACE INTO review_receipts VALUES (?,?,?,?,?,?,?)",
                       (repository, number, head_sha, reviewer, verdict, evidence.strip(), now))
            self._event(db, "REVIEW_RECORDED", repository, number, now, head_sha=head_sha, reviewer=reviewer, verdict=verdict)
        self._run(fn)

    def record_supersede(self, *, repository, number, successor, evidence, recorded_by, successor_exists: bool, now=None):
        if not successor_exists:
            raise GovernanceError("SUCCESSOR_NOT_FOUND", f"successor #{successor} is not an open or merged PR")
        if int(successor) == int(number):
            raise GovernanceError("SUCCESSOR_INVALID", "a PR cannot supersede itself")
        if not (evidence or "").strip():
            raise GovernanceError("EVIDENCE_REQUIRED", "closing as superseded needs documented evidence")
        _check_owner(recorded_by)
        now = now or utcnow()

        def fn(db):
            db.execute("INSERT OR REPLACE INTO supersedes VALUES (?,?,?,?,?,?)",
                       (repository, number, int(successor), evidence.strip(), recorded_by, now))
            self._event(db, "SUPERSEDE_RECORDED", repository, number, now, successor=int(successor), by=recorded_by)
        self._run(fn)

    def supersede_for(self, repository, number):
        rows = self.rows("SELECT * FROM supersedes WHERE repository=? AND number=?", (repository, number))
        return rows[0] if rows else None

    # -- reconcile --------------------------------------------------------
    def reconcile(self, repository: str, prs: list[dict], *, protection: dict | None, now: int | None = None,
                  closed_lookup=None, default_branch="main", merge_scope=frozenset(),
                  default_owner: str | None = None, age_limit_hours=AGE_LIMIT_HOURS,
                  max_attempts=MAX_ATTEMPTS) -> dict:
        """Persist one repository's open-PR inventory. Idempotent: an
        unchanged PR produces no event and no new work item."""
        if not REPO_RE.match(repository):
            raise GovernanceError("REPOSITORY_INVALID", repository)
        now = now or utcnow()
        open_map = {int(p["number"]): p for p in prs}
        reviews = {n: self.reviews_for(repository, n) for n in open_map}
        supersedes = {n: self.supersede_for(repository, n) for n in open_map}
        summary = {"repository": repository, "open": len(prs), "new_items": 0, "changed_items": 0,
                   "resolved_items": 0, "unchanged": 0, "expired_leases": 0, "escalated": 0, "closed_prs": 0}

        def fn(db):
            # 1. Lease expiry -> durable handoff (session ended / provider changed).
            for row in db.execute("SELECT * FROM work_items WHERE repository=? AND state='CLAIMED' AND lease_until<?",
                                  (repository, now)).fetchall():
                db.execute("UPDATE work_items SET state='OPEN', owner=NULL, lease_until=NULL, updated_at=? WHERE id=?", (now, row["id"]))
                db.execute("INSERT INTO handoffs(item_id,from_owner,to_owner,reason,checkpoint,at) VALUES (?,?,?,?,?,?)",
                           (row["id"], row["owner"], None, "LEASE_EXPIRED", None, now))
                self._event(db, "LEASE_EXPIRED", repository, row["number"], now, item=row["id"], owner=row["owner"])
                summary["expired_leases"] += 1

            for number, pr in sorted(open_map.items()):
                current = db.execute("SELECT * FROM work_items WHERE repository=? AND number=? AND state IN ('OPEN','CLAIMED','ESCALATED')",
                                     (repository, number)).fetchone()
                owner = current["owner"] if current and current["state"] == "CLAIMED" else None
                a = assess_pr(pr, repository=repository, protection=protection, now=now, owner=owner,
                              reviews=reviews[number], supersede=supersedes[number], open_prs=open_map,
                              default_branch=default_branch, merge_scope=merge_scope, age_limit_hours=age_limit_hours)
                body = {k: v for k, v in a.items() if k not in ("age_hours", "idle_hours")}
                fp = digest(body)
                snap = db.execute("SELECT digest, first_seen FROM pr_snapshots WHERE repository=? AND number=?", (repository, number)).fetchone()
                db.execute("INSERT INTO pr_snapshots(repository,number,state,head_sha,assessment,digest,first_seen,observed_at) "
                           "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(repository,number) DO UPDATE SET state='OPEN', "
                           "head_sha=excluded.head_sha, assessment=excluded.assessment, digest=excluded.digest, "
                           "observed_at=excluded.observed_at, merge_commit=NULL, closed_at=NULL",
                           (repository, number, "OPEN", a["head_sha"], _canon(a), fp, snap["first_seen"] if snap else now, now))
                if not snap or snap["digest"] != fp:
                    self._event(db, "PR_STATE", repository, number, now, head_sha=a["head_sha"], flags=a["flags"],
                                next_action=a["next_action"]["kind"])
                kind = a["next_action"]["kind"]
                key = f"{repository}#{number}:{kind}"
                if current and current["kind"] == kind:
                    progressed = current["head_sha"] != a["head_sha"]
                    db.execute("UPDATE work_items SET head_sha=?, actionable=?, reason=?, updated_at=?, attempts=? WHERE id=?",
                               (a["head_sha"], int(a["actionable"]), _canon(a["merge_blockers"]), now,
                                0 if progressed else current["attempts"], current["id"]))
                    # A new head is progress: a retry-exhausted item is workable again.
                    if progressed and current["state"] == "ESCALATED" and \
                            json.loads(current["escalation"] or "{}").get("code") == "RETRY_EXHAUSTED":
                        db.execute("UPDATE work_items SET state='OPEN', escalation=NULL WHERE id=?", (current["id"],))
                        self._event(db, "DEESCALATED_ON_PROGRESS", repository, number, now, item=current["id"])
                    summary["unchanged" if not progressed else "changed_items"] += 1
                    continue
                carried = None
                if current:
                    db.execute("UPDATE work_items SET state='RESOLVED', resolved_at=?, resolution=?, updated_at=? WHERE id=?",
                               (now, f"NEXT_ACTION:{kind}", now, current["id"]))
                    carried = current["owner"] if current["state"] == "CLAIMED" else None
                    summary["changed_items"] += 1
                else:
                    summary["new_items"] += 1
                new_owner = carried or (default_owner if a["actionable"] else None)
                state = "CLAIMED" if new_owner else "OPEN"
                cur = db.execute("INSERT INTO work_items(dedupe_key,repository,number,kind,head_sha,state,owner,lease_until,"
                                 "attempts,max_attempts,actionable,reason,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (key, repository, number, kind, a["head_sha"], state, new_owner,
                                  now + DEFAULT_LEASE_SECONDS if new_owner else None, 1 if new_owner and not carried else 0,
                                  max_attempts, int(a["actionable"]), _canon(a["merge_blockers"]), now, now))
                if current:
                    db.execute("INSERT INTO handoffs(item_id,from_owner,to_owner,reason,checkpoint,at) VALUES (?,?,?,?,?,?)",
                               (cur.lastrowid, current["owner"], new_owner, "NEXT_ACTION_CHANGED",
                                _canon({"previous_item": current["id"], "previous_kind": current["kind"]}), now))
                elif new_owner:
                    db.execute("INSERT INTO handoffs(item_id,from_owner,to_owner,reason,checkpoint,at) VALUES (?,?,?,?,?,?)",
                               (cur.lastrowid, None, new_owner, "DEFAULT_ASSIGNMENT", None, now))
                self._event(db, "ITEM_OPENED", repository, number, now, item=cur.lastrowid, kind=kind, owner=new_owner)

            # 2. PRs that left the open list: resolve with the real outcome.
            for row in db.execute("SELECT * FROM work_items WHERE repository=? AND state IN ('OPEN','CLAIMED','ESCALATED')",
                                  (repository,)).fetchall():
                if row["number"] in open_map:
                    continue
                outcome = closed_lookup(row["number"]) if closed_lookup else None
                if not outcome or outcome.get("state") not in ("MERGED", "CLOSED"):
                    self._event(db, "PR_STATE_UNKNOWN", repository, row["number"], now, item=row["id"])
                    continue
                db.execute("UPDATE work_items SET state='RESOLVED', resolved_at=?, resolution=?, updated_at=? WHERE id=?",
                           (now, f"PR_{outcome['state']}", now, row["id"]))
                db.execute("UPDATE pr_snapshots SET state=?, merge_commit=?, closed_at=?, observed_at=? WHERE repository=? AND number=?",
                           (outcome["state"], outcome.get("merge_commit"), now, now, repository, row["number"]))
                self._event(db, "PR_" + outcome["state"], repository, row["number"], now, item=row["id"],
                            merge_commit=outcome.get("merge_commit"))
                summary["resolved_items"] += 1
                summary["closed_prs"] += 1
            return summary

        return self._run(fn)

    # -- ownership --------------------------------------------------------
    def claim(self, item_id: int, owner: str, *, lease_seconds=DEFAULT_LEASE_SECONDS, now=None) -> dict:
        """Atomic: one writer per item. Bounded: the (max_attempts+1)th claim
        without progress escalates instead of handing out another retry."""
        _check_owner(owner)
        now = now or utcnow()

        def fn(db):
            row = db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
            if not row:
                raise GovernanceError("ITEM_NOT_FOUND", str(item_id))
            if row["state"] == "RESOLVED":
                raise GovernanceError("ITEM_RESOLVED", f"item {item_id} is resolved ({row['resolution']})")
            if row["state"] == "ESCALATED":
                raise GovernanceError("ITEM_ESCALATED", row["escalation"] or "needs owner/admin decision")
            if row["state"] == "CLAIMED" and row["owner"] != owner and (row["lease_until"] or 0) >= now:
                raise GovernanceError("ITEM_OWNED", f"owned by {row['owner']} until {iso(row['lease_until'])}")
            if not row["actionable"]:
                raise GovernanceError("NOT_ACTIONABLE", f"{row['kind']} is a wait state")
            if row["owner"] == owner and row["state"] == "CLAIMED":
                db.execute("UPDATE work_items SET lease_until=?, updated_at=? WHERE id=?", (now + lease_seconds, now, item_id))
                return dict(db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone())
            if row["attempts"] >= row["max_attempts"]:
                esc = _canon({"code": "RETRY_EXHAUSTED", "attempts": row["attempts"], "kind": row["kind"],
                              "link": f"https://github.com/{row['repository']}/pull/{row['number']}"})
                db.execute("UPDATE work_items SET state='ESCALATED', owner=NULL, lease_until=NULL, escalation=?, updated_at=? WHERE id=?",
                           (esc, now, item_id))
                self._event(db, "ESCALATED", row["repository"], row["number"], now, item=item_id, code="RETRY_EXHAUSTED")
                return {"escalated": True, **dict(db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone())}
            db.execute("UPDATE work_items SET state='CLAIMED', owner=?, lease_until=?, attempts=attempts+1, updated_at=? WHERE id=?",
                       (owner, now + lease_seconds, now, item_id))
            last = db.execute("SELECT checkpoint FROM handoffs WHERE item_id=? AND checkpoint IS NOT NULL ORDER BY id DESC LIMIT 1",
                              (item_id,)).fetchone()
            db.execute("INSERT INTO handoffs(item_id,from_owner,to_owner,reason,checkpoint,at) VALUES (?,?,?,?,?,?)",
                       (item_id, row["owner"], owner, "CLAIM", None, now))
            self._event(db, "CLAIMED", row["repository"], row["number"], now, item=item_id, owner=owner)
            out = dict(db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone())
            out["resume_checkpoint"] = json.loads(last[0]) if last else None
            return out
        return self._run(fn)

    def release(self, item_id: int, owner: str, *, reason: str, checkpoint: dict, now=None) -> None:
        """Durable handoff: the leaving owner records branch/head/next step so
        the next owner (any session or provider) resumes instead of redoing."""
        _check_owner(owner)
        now = now or utcnow()
        required = ("branch", "head_sha", "next_step")
        missing = [k for k in required if not str(checkpoint.get(k) or "").strip()]
        if missing:
            raise GovernanceError("CHECKPOINT_INCOMPLETE", f"missing {missing}")
        if not SHA_RE.match(str(checkpoint["head_sha"])):
            raise GovernanceError("HEAD_SHA_INVALID", "checkpoint head_sha must be 40 hex")

        def fn(db):
            row = db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
            if not row or row["state"] != "CLAIMED" or row["owner"] != owner:
                raise GovernanceError("NOT_OWNER", "only the current lease holder can hand off")
            db.execute("UPDATE work_items SET state='OPEN', owner=NULL, lease_until=NULL, updated_at=? WHERE id=?", (now, item_id))
            db.execute("INSERT INTO handoffs(item_id,from_owner,to_owner,reason,checkpoint,at) VALUES (?,?,?,?,?,?)",
                       (item_id, owner, None, reason or "RELEASED", _canon(checkpoint), now))
            self._event(db, "HANDOFF", row["repository"], row["number"], now, item=item_id, owner=owner, reason=reason)
        self._run(fn)

    def escalate(self, item_id: int, *, code: str, message: str, link: str, now=None) -> None:
        now = now or utcnow()

        def fn(db):
            row = db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
            if not row or row["state"] == "RESOLVED":
                raise GovernanceError("ITEM_NOT_OPEN", str(item_id))
            db.execute("UPDATE work_items SET state='ESCALATED', owner=NULL, lease_until=NULL, escalation=?, updated_at=? WHERE id=?",
                       (_canon({"code": code, "message": message, "link": link}), now, item_id))
            self._event(db, "ESCALATED", row["repository"], row["number"], now, item=item_id, code=code)
        self._run(fn)

    def record_merge(self, item_id: int, *, merged: bool, detail: dict, now=None) -> None:
        now = now or utcnow()

        def fn(db):
            row = db.execute("SELECT * FROM work_items WHERE id=?", (item_id,)).fetchone()
            self._event(db, "MERGE_EXECUTED" if merged else "MERGE_REFUSED", row["repository"], row["number"], now,
                        item=item_id, **detail)
            if not merged:
                db.execute("UPDATE work_items SET attempts=attempts+1, updated_at=? WHERE id=?", (now, item_id))
        self._run(fn)

    # -- queue ------------------------------------------------------------
    def queue(self, *, now=None, include_waiting=True) -> list[dict]:
        now = now or utcnow()
        out = []
        for row in self.rows("SELECT w.*, s.assessment, s.first_seen FROM work_items w JOIN pr_snapshots s "
                             "ON s.repository=w.repository AND s.number=w.number WHERE w.state IN ('OPEN','CLAIMED','ESCALATED')"):
            a = json.loads(row.pop("assessment"))
            if not include_waiting and not row["actionable"]:
                continue
            lease_ok = row["state"] == "CLAIMED" and (row["lease_until"] or 0) >= now
            created = parse_ts(a.get("created_at"))
            out.append({
                "item": row["id"], "repository": row["repository"], "number": row["number"],
                "url": a.get("url"), "title": a.get("title"), "kind": row["kind"],
                "next_action": ACTIONS[row["kind"]], "state": row["state"],
                "owner": row["owner"] if lease_ok else None,
                "owner_hint": a.get("owner") if not lease_ok else None,
                "lease_until": iso(row["lease_until"]) if lease_ok else None,
                "attempts": row["attempts"], "max_attempts": row["max_attempts"],
                "actionable": bool(row["actionable"]),
                "age_hours": round((now - created) / 3600, 1) if created else None,
                "item_age_hours": round((now - row["created_at"]) / 3600, 1),
                "flags": a.get("flags", []), "ci": a.get("ci", {}).get("state"),
                "mergeable": a.get("mergeable"), "review": a.get("review"), "review_source": a.get("review_source"),
                "head_sha": row["head_sha"], "depends_on": a.get("depends_on"),
                "superseded_by": a.get("superseded_by"), "merge_blockers": a.get("merge_blockers", []),
                "escalation": json.loads(row["escalation"]) if row["escalation"] else None,
            })
        rank = {"ESCALATED": 0, "OPEN": 1, "CLAIMED": 2}
        out.sort(key=lambda r: (not r["actionable"], rank[r["state"]], -(r["age_hours"] or 0), r["repository"], r["number"]))
        return out

    def summary(self) -> dict:
        q = self.queue()
        runs = self.rows("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
        return {
            "open_items": len(q), "actionable": sum(1 for r in q if r["actionable"]),
            "unowned_actionable": sum(1 for r in q if r["actionable"] and not r["owner"] and r["state"] == "OPEN"),
            "escalated": sum(1 for r in q if r["state"] == "ESCALATED"),
            "aged": sum(1 for r in q if "AGED" in r["flags"]),
            "by_kind": {k: sum(1 for r in q if r["kind"] == k) for k in sorted({r["kind"] for r in q})},
            "last_run": runs[0] if runs else None,
        }

    def start_run(self, repositories, now=None) -> int:
        def fn(db):
            return db.execute("INSERT INTO runs(started_at,repositories) VALUES (?,?)",
                              (now or utcnow(), _canon(sorted(repositories)))).lastrowid
        return self._run(fn)

    def finish_run(self, run_id, summary, now=None) -> None:
        self._run(lambda db: db.execute("UPDATE runs SET finished_at=?, summary=? WHERE id=?",
                                        (now or utcnow(), _canon(summary), run_id)))

    # -- tasks ------------------------------------------------------------
    def register_task(self, envelope: dict, now=None) -> dict:
        problems = validate_task_envelope(envelope)
        if problems:
            raise GovernanceError("TASK_INVALID", "; ".join(problems))
        now = now or utcnow()

        def fn(db):
            dup = db.execute("SELECT task_id FROM tasks WHERE kind=? AND repository=? AND pr=?",
                             (envelope["kind"], envelope["repository"], int(envelope["pr"]))).fetchone()
            if dup and dup[0] != envelope["task_id"]:
                raise GovernanceError("DUPLICATE_TASK", f"{envelope['repository']}#{envelope['pr']} already tracked as {dup[0]}")
            if db.execute("SELECT 1 FROM tasks WHERE task_id=?", (envelope["task_id"],)).fetchone():
                db.execute("UPDATE tasks SET envelope=?, updated_at=? WHERE task_id=?", (_canon(envelope), now, envelope["task_id"]))
                return {"task_id": envelope["task_id"], "created": False}
            db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?)",
                       (envelope["task_id"], envelope["kind"], envelope["repository"], int(envelope["pr"]),
                        _canon(envelope), "IN_PROGRESS", now, now))
            self._event(db, "TASK_REGISTERED", envelope["repository"], int(envelope["pr"]), now, task=envelope["task_id"])
            return {"task_id": envelope["task_id"], "created": True}
        return self._run(fn)

    def record_completion(self, task_id: str, claimed: str | None, verdict: dict, facts: dict, now=None) -> None:
        now = now or utcnow()

        def fn(db):
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if not row:
                raise GovernanceError("TASK_NOT_REGISTERED", task_id)
            if row["status"] == "DONE" and verdict["status"] != "DONE":
                # A verified DONE is terminal; a later failing re-check is an event, not a downgrade race.
                self._event(db, "DONE_RECHECK_FAILED", row["repository"], row["pr"], now, task=task_id, reasons=verdict["reasons"])
            else:
                db.execute("UPDATE tasks SET status=?, updated_at=? WHERE task_id=?", (verdict["status"], now, task_id))
            db.execute("INSERT INTO completions(task_id,claimed,verdict,reasons,facts_digest,at) VALUES (?,?,?,?,?,?)",
                       (task_id, claimed, verdict["status"], _canon(verdict["reasons"]), digest(facts), now))
            self._event(db, "COMPLETION_" + verdict["status"], row["repository"], row["pr"], now, task=task_id, claimed=claimed)
        self._run(fn)


# --------------------------------------------------------------------------- completion gate
def validate_task_envelope(envelope: dict) -> list[str]:
    problems = []
    for field in TASK_REQUIRED_FIELDS:
        if envelope.get(field) in (None, "", []):
            problems.append(f"missing {field}")
    kind = str(envelope.get("kind") or "")
    if kind and kind not in TASK_KINDS:
        problems.append(f"kind must be one of {sorted(TASK_KINDS)}")
    if envelope.get("repository") and not REPO_RE.match(str(envelope["repository"])):
        problems.append("repository must be owner/name")
    if envelope.get("head_sha") and not SHA_RE.match(str(envelope["head_sha"])):
        problems.append("head_sha must be the full 40-hex SHA")
    if envelope.get("owner") and not OWNER_RE.match(str(envelope["owner"])):
        problems.append("owner invalid")
    try:
        if envelope.get("pr") not in (None, "") and int(envelope["pr"]) <= 0:
            problems.append("pr must be a positive number")
    except (TypeError, ValueError):
        problems.append("pr must be a number")
    if kind == "DEPLOY":
        for field in DEPLOY_REQUIRED_FIELDS:
            if not envelope.get(field):
                problems.append(f"DEPLOY task missing {field}")
    claimed = envelope.get("claimed_status")
    if claimed and claimed not in CLAIMABLE_STATUSES:
        problems.append(f"claimed_status must be one of {sorted(CLAIMABLE_STATUSES)}")
    if claimed == "BLOCKED" and not (envelope.get("blocker") or {}).get("code"):
        problems.append("BLOCKED needs blocker.code and blocker.owner_action")
    return problems


def evaluate_completion(envelope: dict, facts: dict) -> dict:
    """``facts`` are read by the CLI from GitHub / the deployed target, never
    taken from the agent's envelope: ``{"pr": {state, head_sha,
    merge_commit, required_checks: {name: state}, protection_required:
    [...], review: PASS|...}, "post_merge": {commit, exit_code, source} |
    None, "merge_commit_on_base": bool, "release": validate_release_manifest
    (...) | None, "approval_verified": bool, "deployed_revision": sha |
    None, "acceptance_verified": bool}``.
    Returns status DONE / BLOCKED / IN_PROGRESS / FALSE_DONE / INVALID."""
    problems = validate_task_envelope(envelope)
    if problems:
        return {"status": "INVALID", "reasons": problems}
    claimed = envelope.get("claimed_status")
    reasons: list[str] = []
    pr = facts.get("pr") or {}
    if not pr:
        reasons.append("PR_FACTS_UNAVAILABLE")
    else:
        if pr.get("state") != "MERGED":
            reasons.append("PR_NOT_MERGED" if pr.get("state") == "OPEN" else f"PR_{pr.get('state') or 'UNKNOWN'}")
        if pr.get("head_sha") != envelope["head_sha"]:
            reasons.append("HEAD_SHA_MISMATCH")
        required = pr.get("protection_required") or []
        checks = pr.get("required_checks") or {}
        if not required:
            reasons.append("NO_REQUIRED_CHECKS_DECLARED")
        for name in required:
            if checks.get(name) not in REQUIRED_OK:
                reasons.append(f"REQUIRED_CHECK_{name}_{checks.get(name) or 'MISSING'}")
        if pr.get("review") != "PASS":
            reasons.append("REVIEW_" + str(pr.get("review") or "NONE"))
        merge_commit = pr.get("merge_commit")
        if pr.get("state") == "MERGED":
            if not facts.get("merge_commit_on_base"):
                reasons.append("MERGE_COMMIT_NOT_ON_BASE")
            post = facts.get("post_merge") or {}
            if not post:
                reasons.append("POST_MERGE_CHECK_MISSING")
            elif post.get("commit") != merge_commit:
                reasons.append("POST_MERGE_CHECK_STALE")
            elif post.get("exit_code") != 0:
                reasons.append("POST_MERGE_CHECK_FAILED")
    if envelope["kind"] == "DEPLOY":
        if not facts.get("approval_verified"):
            reasons.append("DEPLOY_APPROVAL_MISSING")
        release = facts.get("release")
        if not release:
            reasons.append("RELEASE_MANIFEST_NOT_VALIDATED")
        elif not release.get("ready_for_release"):
            reasons.extend("RELEASE_" + e for e in release.get("errors", []) + release.get("pending", []))
        manifest_commit = (release or {}).get("commit")
        if facts.get("deployed_revision") != manifest_commit or not manifest_commit:
            reasons.append("DEPLOYED_REVISION_UNVERIFIED")
        if not facts.get("acceptance_verified"):
            reasons.append("ACCEPTANCE_EVIDENCE_MISSING")
    if not reasons:
        status = "DONE"
    elif claimed == "DONE":
        status = "FALSE_DONE"
    elif claimed == "BLOCKED":
        status = "BLOCKED"
    else:
        status = "IN_PROGRESS"
    return {"status": status, "reasons": reasons, "claimed": claimed, "policy": POLICY_VERSION}


# --------------------------------------------------------------------------- release manifest
MANIFEST_SCHEMA = "projectflow.release-manifest/v1"
PHYSICAL_STATES = {"VERIFIED", "PENDING", "NOT_REQUIRED", "FAILED"}


def validate_release_manifest(manifest: dict, *, is_ancestor=None, artifact_root: Path | None = None) -> dict:
    """``is_ancestor(fix_commit, release_commit) -> bool | None`` (None =
    unknown, which fails closed). Returns errors (release refused),
    pending (valid candidate, not yet releasable) and ready_for_release."""
    errors: list[str] = []
    pending: list[str] = []
    if manifest.get("schema") != MANIFEST_SCHEMA:
        errors.append("SCHEMA_INVALID")
    for field in ("product", "version", "build_profile"):
        if not str(manifest.get(field) or "").strip():
            errors.append(f"{field.upper()}_MISSING")
    commit = str(manifest.get("commit") or "")
    if not SHA_RE.match(commit):
        errors.append("COMMIT_INVALID")
    artifacts = manifest.get("artifacts") or []
    if not artifacts:
        errors.append("ARTIFACTS_MISSING")
    for art in artifacts:
        name = art.get("name") or "?"
        if not SHA256_RE.match(str(art.get("sha256") or "")):
            errors.append(f"ARTIFACT_SHA256_INVALID:{name}")
        if art.get("built_from_commit") != commit:
            errors.append(f"STALE_ARTIFACT:{name}")
        if art.get("path"):
            root = (artifact_root or Path(".")).resolve()
            path = (root / art["path"]).resolve()
            if root not in path.parents and path != root:
                errors.append(f"ARTIFACT_PATH_OUTSIDE_ROOT:{name}")
            elif not path.is_file():
                errors.append(f"ARTIFACT_MISSING:{name}")
            elif hashlib.sha256(path.read_bytes()).hexdigest() != art.get("sha256"):
                errors.append(f"ARTIFACT_HASH_MISMATCH:{name}")
    tests = manifest.get("test_evidence") or []
    if not tests:
        errors.append("TEST_EVIDENCE_MISSING")
    for t in tests:
        suite = t.get("suite") or "?"
        if t.get("commit") != commit:
            errors.append(f"STALE_TEST_EVIDENCE:{suite}")
        if t.get("result") != "PASS":
            errors.append(f"TEST_NOT_PASSED:{suite}")
        if not (t.get("receipt") or t.get("url")):
            errors.append(f"TEST_RECEIPT_MISSING:{suite}")
    rollback = manifest.get("rollback") or {}
    if not ((rollback.get("commit") or rollback.get("version")) and rollback.get("procedure")):
        errors.append("ROLLBACK_MISSING")
    if rollback.get("commit") and rollback.get("commit") == commit:
        errors.append("ROLLBACK_IS_RELEASE")
    for fix in manifest.get("required_fixes") or []:
        ref = fix.get("ref") or fix.get("commit") or "?"
        if not SHA_RE.match(str(fix.get("commit") or "")):
            errors.append(f"REQUIRED_FIX_COMMIT_INVALID:{ref}")
            continue
        verdict = is_ancestor(fix["commit"], commit) if is_ancestor and SHA_RE.match(commit) else None
        if verdict is None:
            errors.append(f"REQUIRED_FIX_UNVERIFIED:{ref}")
        elif not verdict:
            errors.append(f"MISSING_REQUIRED_FIX:{ref}")
    physical = manifest.get("physical_acceptance") or {}
    status = physical.get("status")
    if status not in PHYSICAL_STATES:
        errors.append("PHYSICAL_ACCEPTANCE_STATUS_INVALID")
    if status == "VERIFIED" and not physical.get("evidence"):
        errors.append("PHYSICAL_ACCEPTANCE_EVIDENCE_MISSING")
    if status == "VERIFIED" and physical.get("commit") not in (None, commit):
        errors.append("PHYSICAL_ACCEPTANCE_STALE")
    if status == "FAILED":
        errors.append("PHYSICAL_ACCEPTANCE_FAILED")
    if manifest.get("hardware_claims") and status != "VERIFIED":
        errors.append("UNVERIFIED_HARDWARE_CLAIM")
    if physical.get("required") and status in ("PENDING", "NOT_REQUIRED"):
        pending.append("PHYSICAL_ACCEPTANCE_PENDING")
    return {"valid": not errors, "ready_for_release": not errors and not pending, "errors": errors,
            "pending": pending, "commit": commit if SHA_RE.match(commit) else None, "policy": POLICY_VERSION}


# --------------------------------------------------------------------------- policy file
DEFAULT_POLICY = {
    "repositories": [],
    "merge_scope": [],
    "default_owner": {},
    "age_limit_hours": AGE_LIMIT_HOURS,
    "max_attempts": MAX_ATTEMPTS,
    "readback_hosts": [],
}


def load_policy(path: Path | None) -> dict:
    policy = dict(DEFAULT_POLICY)
    if path and Path(path).is_file():
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        unknown = set(data) - set(DEFAULT_POLICY) - {"$comment", "read_only"}
        if unknown:
            raise GovernanceError("POLICY_INVALID", f"unknown keys {sorted(unknown)}")
        policy.update(data)
    for repo in policy["repositories"] + policy["merge_scope"]:
        if not REPO_RE.match(repo):
            raise GovernanceError("POLICY_INVALID", f"bad repository {repo}")
    read_only = set(policy.get("read_only") or [])
    if read_only & set(policy["merge_scope"]):
        raise GovernanceError("POLICY_INVALID", "a read-only repository cannot be in the merge scope")
    return policy
