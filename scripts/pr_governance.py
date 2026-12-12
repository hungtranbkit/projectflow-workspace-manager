"""PR lifecycle governance runtime (#133).

Reads GitHub through the host's authenticated ``gh`` (read-only unless
``--apply-merge`` / ``close-superseded --apply``), persists the ledger and
prints the actionable queue. Exit codes: 0 ok/DONE, 2 usage/invalid,
3 not done (IN_PROGRESS/BLOCKED) or release not ready, 4 FALSE_DONE,
5 refused (scope/protection/ownership).

Merging is limited to repositories in the policy ``merge_scope`` (empty by
default), never uses ``--admin``/``--auto``/force, and always passes
``--match-head-commit`` so GitHub refuses the merge if the head moved after
the decision.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import pr_governance as g  # noqa: E402

PR_JSON = ("number,title,url,isDraft,createdAt,updatedAt,headRefOid,headRefName,baseRefName,"
           "mergeable,mergeStateStatus,reviewDecision,statusCheckRollup,assignees,body")
DEFAULT_DB = Path(os.getenv("PROJECTFLOW_GOVERNANCE_DB") or
                  Path.home() / ".local/state/projectflow-workspace-manager/governance/ledger.sqlite3")
DEFAULT_POLICY = Path(__file__).resolve().parents[1] / "config/governance/policy.json"
FORBIDDEN_MERGE_FLAGS = {"--admin", "--auto", "--force", "-f"}
COMMENT_URL = re.compile(r"^https://github\.com/(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(?:pull|issues)/(?P<num>\d+)"
                         r"#(?P<kind>issuecomment|pullrequestreview)-(?P<id>\d+)$")
READBACK_LIMIT = 65536


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise urllib.error.URLError("redirect refused")


_NO_REDIRECT = urllib.request.build_opener(_RefuseRedirect)


class GitHub:
    """Every GitHub call goes through ``run``; tests inject a fake."""

    def __init__(self, runner=None):
        self.runner = runner or self._run

    @staticmethod
    def _run(argv):
        res = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False)
        return res.returncode, res.stdout, res.stderr

    def _json(self, argv):
        code, out, err = self.runner(argv)
        if code != 0:
            raise g.GovernanceError("GITHUB_READ_FAILED", f"{' '.join(argv[:3])}: exit {code} {err.strip()[:200]}")
        return json.loads(out or "null")

    def open_prs(self, repo):
        return self._json(["gh", "pr", "list", "-R", repo, "--state", "open", "--limit", "200", "--json", PR_JSON])

    def pr(self, repo, number):
        return self._json(["gh", "pr", "view", str(number), "-R", repo, "--json",
                           PR_JSON + ",state,mergeCommit,mergedAt"])

    def protection(self, repo, branch="main"):
        code, out, err = self.runner(["gh", "api", f"repos/{repo}/branches/{branch}/protection"])
        if code == 0:
            return g.normalize_protection(json.loads(out), readable=True)
        if "Branch not protected" in (err + out):
            return g.normalize_protection(None, readable=True)
        return None  # unreadable -> fail closed

    def default_branch(self, repo):
        return self._json(["gh", "api", f"repos/{repo}", "--jq", "{b: .default_branch}"])["b"]

    def is_ancestor(self, repo, commit, target):
        code, out, _ = self.runner(["gh", "api", f"repos/{repo}/compare/{commit}...{target}", "--jq", ".status"])
        if code != 0:
            return None
        return out.strip() in ("ahead", "identical")

    def commit_checks(self, repo, sha):
        code, out, _ = self.runner(["gh", "api", f"repos/{repo}/commits/{sha}/status"])
        if code != 0:
            return {}
        return {s["context"]: str(s["state"]).upper() for s in json.loads(out).get("statuses", [])}

    def comment(self, url):
        """Fetch a GitHub issue comment or PR review named by its html URL.
        Returns {repo, number, body, commit_id?} or None (fail closed)."""
        m = COMMENT_URL.match(url or "")
        if not m:
            return None
        repo, number, kind, cid = m["repo"], int(m["num"]), m["kind"], m["id"]
        path = (f"repos/{repo}/issues/comments/{cid}" if kind == "issuecomment"
                else f"repos/{repo}/pulls/{number}/reviews/{cid}")
        code, out, _ = self.runner(["gh", "api", path])
        if code != 0:
            return None
        data = json.loads(out)
        if kind == "issuecomment" and not str(data.get("issue_url") or "").endswith(f"/{repo}/issues/{number}"):
            return None
        return {"repo": repo, "number": number, "kind": kind, "body": data.get("body") or "",
                "commit_id": data.get("commit_id"), "state": data.get("state")}

    def tree_of(self, repo, sha):
        code, out, _ = self.runner(["gh", "api", f"repos/{repo}/git/commits/{sha}", "--jq", ".tree.sha"])
        return out.strip() if code == 0 and g.SHA_RE.match(out.strip()) else None

    @staticmethod
    def readback(url, allowed_hosts=()):
        """GET the deployed target's https readback endpoint (bounded). Only
        hosts in the policy ``readback_hosts`` allowlist are ever fetched;
        the response must be JSON with an exact ``revision`` or ``commit``."""
        parsed = urllib.parse.urlsplit(str(url or ""))
        if parsed.scheme != "https" or not parsed.hostname or parsed.hostname not in set(allowed_hosts):
            return None
        try:
            # Redirects are refused: a 3xx could leave the allowlisted host.
            with _NO_REDIRECT.open(url, timeout=15) as res:  # noqa: S310 - https + allowlisted host
                data = json.loads(res.read(READBACK_LIMIT).decode("utf-8"))
        except Exception:
            return None
        value = data.get("revision") or data.get("commit") if isinstance(data, dict) else None
        return value if isinstance(value, str) and g.SHA_RE.match(value) else None

    def merge(self, repo, number, head_sha):
        argv = ["gh", "pr", "merge", str(number), "-R", repo, "--merge", "--match-head-commit", head_sha]
        assert not FORBIDDEN_MERGE_FLAGS & set(argv)
        return self.runner(argv)

    def close(self, repo, number, comment):
        return self.runner(["gh", "pr", "close", str(number), "-R", repo, "--comment", comment])


def _offline_reader(inventory_dir: Path):
    """Read a saved inventory (``<name>.json`` + ``<name>.protection.json``)."""
    class Offline(GitHub):
        def open_prs(self, repo):
            return json.loads((inventory_dir / f"{repo.split('/')[1]}.json").read_text(encoding="utf-8"))

        def protection(self, repo, branch="main"):
            p = inventory_dir / f"{repo.split('/')[1]}.protection.json"
            if not p.exists():
                return None
            data = json.loads(p.read_text(encoding="utf-8"))
            return g.normalize_protection(data or None, readable=True)

        def default_branch(self, repo):
            return "main"

        def pr(self, repo, number):
            return None
    return Offline(runner=lambda argv: (1, "", "offline"))


def cmd_reconcile(args, gh: GitHub) -> int:
    policy = g.load_policy(args.policy)
    repos = args.repo or policy["repositories"]
    if not repos:
        print("no repositories configured", file=sys.stderr)
        return 2
    ledger = g.Ledger(args.db).init()
    merge_scope = frozenset(policy["merge_scope"])
    run_id = ledger.start_run(repos, now=args.now)
    results, merges = [], []
    for repo in repos:
        try:
            branch = gh.default_branch(repo)
            prs = gh.open_prs(repo)
            protection = gh.protection(repo, branch)
        except g.GovernanceError as exc:
            results.append({"repository": repo, "error": exc.code})
            continue

        def closed_lookup(number, repo=repo):
            data = gh.pr(repo, number)
            if not data:
                return None
            return {"state": data.get("state"), "merge_commit": (data.get("mergeCommit") or {}).get("oid")}

        summary = ledger.reconcile(repo, prs, protection=protection, now=args.now, closed_lookup=closed_lookup,
                                   default_branch=branch, merge_scope=merge_scope,
                                   default_owner=policy["default_owner"].get(repo) if args.assign_default else None,
                                   age_limit_hours=policy["age_limit_hours"], max_attempts=policy["max_attempts"])
        summary["protection"] = protection
        results.append(summary)
        if args.apply_merge:
            merges += apply_merges(ledger, gh, repo, branch, protection, merge_scope)
    summary = {"run": run_id, "repositories": results, "merges": merges}
    ledger.finish_run(run_id, summary, now=args.now)
    print(json.dumps({**summary, "queue": ledger.summary()}, indent=2, sort_keys=True))
    return 0


def apply_merges(ledger, gh, repo, branch, protection, merge_scope) -> list[dict]:
    """Merge only items whose fresh re-assessment is still MERGE-eligible."""
    out = []
    if repo not in merge_scope:
        return out
    for item in ledger.queue():
        if item["repository"] != repo or item["kind"] != "MERGE":
            continue
        fresh = gh.pr(repo, item["number"])
        if not fresh or fresh.get("state") != "OPEN":
            continue
        # Protection is re-read right before the merge decision, never reused.
        a = g.assess_pr(fresh, repository=repo, protection=gh.protection(repo, branch), now=g.utcnow(),
                        reviews=ledger.reviews_for(repo, item["number"]),
                        supersede=ledger.supersede_for(repo, item["number"]),
                        default_branch=branch, merge_scope=merge_scope)
        if not a["merge_eligible"] or a["head_sha"] != item["head_sha"]:
            detail = {"head_sha": a["head_sha"], "blockers": a["merge_blockers"], "reason": "STATE_CHANGED"}
            ledger.record_merge(item["item"], merged=False, detail=detail)
            out.append({"number": item["number"], "merged": False, **detail})
            continue
        code, stdout, stderr = gh.merge(repo, item["number"], a["head_sha"])
        detail = {"head_sha": a["head_sha"], "exit": code, "stderr": stderr.strip()[:300]}
        ledger.record_merge(item["item"], merged=code == 0, detail=detail)
        out.append({"number": item["number"], "merged": code == 0, **detail})
    return out


def cmd_queue(args, gh) -> int:
    ledger = g.Ledger(args.db).init()
    rows = ledger.queue(include_waiting=not args.actionable)
    if args.format == "json":
        print(json.dumps({"summary": ledger.summary(), "queue": rows}, indent=2, sort_keys=True))
        return 0
    print("| item | PR | next action | owner | age h | CI | flags |\n|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['item']} | {r['repository']}#{r['number']} | {r['kind']} | {r['owner'] or r['owner_hint'] or 'UNOWNED'} "
              f"| {r['age_hours']} | {r['ci']} | {' '.join(r['flags'])} |")
    return 0


def cmd_claim(args, gh) -> int:
    out = g.Ledger(args.db).init().claim(args.item, args.owner, lease_seconds=args.lease_seconds)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 5 if out.get("escalated") else 0


def cmd_release(args, gh) -> int:
    checkpoint = json.loads(Path(args.checkpoint).read_text(encoding="utf-8"))
    g.Ledger(args.db).init().release(args.item, args.owner, reason=args.reason, checkpoint=checkpoint)
    return 0


def cmd_review(args, gh) -> int:
    pr = gh.pr(args.repo, args.pr)
    if not pr or pr.get("headRefOid") != args.head_sha:
        raise g.GovernanceError("HEAD_SHA_MISMATCH", "review receipt must match the PR's current head")
    c = gh.comment(args.evidence)
    if not c or c["repo"] != args.repo or c["number"] != args.pr:
        raise g.GovernanceError("EVIDENCE_UNVERIFIED", "evidence must be a fetchable comment/review URL on this PR")
    body = c["body"]
    if c["kind"] == "pullrequestreview" and c.get("commit_id") != args.head_sha:
        raise g.GovernanceError("EVIDENCE_STALE", "the GitHub review is for another commit")
    if args.head_sha not in body or f"Reviewer: {args.reviewer}" not in body or f"VERDICT: {args.verdict}" not in body:
        raise g.GovernanceError("EVIDENCE_UNVERIFIED",
                                "comment must contain the exact head SHA, 'Reviewer: <id>' and 'VERDICT: PASS|FAIL'")
    g.Ledger(args.db).init().record_review(repository=args.repo, number=args.pr, head_sha=args.head_sha,
                                           reviewer=args.reviewer, verdict=args.verdict, evidence=args.evidence,
                                           author_agent=g.branch_agent(pr.get("headRefName")))
    return 0


def cmd_supersede(args, gh) -> int:
    succ = gh.pr(args.repo, args.successor)
    exists = bool(succ and succ.get("state") in ("OPEN", "MERGED"))
    ledger = g.Ledger(args.db).init()
    ledger.record_supersede(repository=args.repo, number=args.pr, successor=args.successor, evidence=args.evidence,
                            recorded_by=args.recorded_by, successor_exists=exists)
    if args.apply:
        policy = g.load_policy(args.policy)
        if args.repo not in policy["merge_scope"]:
            print("refused: repository outside the authorized write scope", file=sys.stderr)
            return 5
        link = f"https://github.com/{args.repo}/pull/{args.successor}"
        code, _, err = gh.close(args.repo, args.pr, f"Superseded by #{args.successor} ({link}). Evidence: {args.evidence}")
        return 0 if code == 0 else 5
    return 0


def gather_facts(gh: GitHub, ledger: g.Ledger, envelope: dict, artifact_root: Path | None,
                 readback_hosts=()) -> dict:
    repo, number = envelope["repository"], int(envelope["pr"])
    data = gh.pr(repo, number) or {}
    branch = data.get("baseRefName") or "main"
    protection = gh.protection(repo, branch) or {}
    checks = g.normalize_checks(data.get("statusCheckRollup"))
    review = "NONE"
    for r in ledger.reviews_for(repo, number):
        if r["head_sha"] == data.get("headRefOid"):
            review = "PASS" if r["verdict"] == "PASS" else "CHANGES_REQUESTED"
    if str(data.get("reviewDecision") or "").upper() == "APPROVED" and review == "NONE":
        review = "PASS"
    merge_commit = (data.get("mergeCommit") or {}).get("oid")
    facts = {"pr": {"state": data.get("state"), "head_sha": data.get("headRefOid"), "merge_commit": merge_commit,
                    "required_checks": checks, "protection_required": protection.get("required_checks") or [],
                    "review": review}}
    if merge_commit:
        facts["merge_commit_on_base"] = bool(gh.is_ancestor(repo, merge_commit, branch))
        # Post-merge proof is read from GitHub, never from the envelope:
        # required statuses on the merge commit itself, or a merge commit
        # whose tree is byte-identical to the head that passed them.
        on_commit = gh.commit_checks(repo, merge_commit)
        required = protection.get("required_checks") or []
        head = data.get("headRefOid")
        if required and all(on_commit.get(n) == "SUCCESS" for n in required):
            facts["post_merge"] = {"commit": merge_commit, "exit_code": 0, "source": "github-status"}
        elif required and head and all(checks.get(n) == "SUCCESS" for n in required):
            merged_tree, head_tree = gh.tree_of(repo, merge_commit), gh.tree_of(repo, head)
            if merged_tree and merged_tree == head_tree:
                facts["post_merge"] = {"commit": merge_commit, "exit_code": 0, "source": "tested-tree-identical",
                                       "tree": merged_tree}
    if envelope.get("kind") == "DEPLOY":
        manifest = json.loads(Path(envelope["release_manifest"]).read_text(encoding="utf-8"))
        release = g.validate_release_manifest(
            manifest, artifact_root=artifact_root,
            is_ancestor=lambda fix, commit: gh.is_ancestor(repo, fix, commit))
        facts["release"] = release
        commit = release.get("commit") or ""
        def on_this_pr(c):  # never an approval/acceptance recorded on another PR or repo
            return bool(c and c["repo"] == repo and c["number"] == number)
        approval = gh.comment((envelope.get("approval") or {}).get("reference"))
        facts["approval_verified"] = bool(commit and on_this_pr(approval) and f"APPROVE DEPLOY {commit}" in approval["body"])
        acceptance = envelope.get("acceptance") or {}
        observed = gh.readback(acceptance.get("readback_url"), readback_hosts)
        facts["deployed_revision"] = observed if observed and observed == commit else None
        evidence = gh.comment(acceptance.get("evidence"))
        facts["acceptance_verified"] = bool(commit and on_this_pr(evidence) and commit in evidence["body"]
                                            and "ACCEPTANCE: PASS" in evidence["body"])
    return facts


def cmd_task(args, gh) -> int:
    envelope = json.loads(Path(args.envelope).read_text(encoding="utf-8"))
    ledger = g.Ledger(args.db).init()
    if args.action == "register":
        print(json.dumps(ledger.register_task(envelope)))
        return 0
    problems = g.validate_task_envelope(envelope)
    if problems:
        print(json.dumps({"status": "INVALID", "reasons": problems}))
        return 2
    ledger.register_task(envelope)
    policy = g.load_policy(args.policy)
    facts = gather_facts(gh, ledger, envelope, Path(args.artifact_root) if args.artifact_root else None,
                         readback_hosts=policy["readback_hosts"])
    verdict = g.evaluate_completion(envelope, facts)
    ledger.record_completion(envelope["task_id"], envelope.get("claimed_status"), verdict, facts)
    print(json.dumps({"verdict": verdict, "facts": facts}, indent=2, sort_keys=True))
    return {"DONE": 0, "FALSE_DONE": 4, "INVALID": 2}.get(verdict["status"], 3)


def cmd_release_validate(args, gh) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if args.git_dir:
        def is_ancestor(fix, commit):
            res = subprocess.run(["git", "-C", args.git_dir, "merge-base", "--is-ancestor", fix, commit],
                                 capture_output=True, timeout=60, check=False)
            return {0: True, 1: False}.get(res.returncode)
    elif args.repo:
        def is_ancestor(fix, commit):
            return gh.is_ancestor(args.repo, fix, commit)
    else:
        is_ancestor = None
    result = g.validate_release_manifest(manifest, is_ancestor=is_ancestor,
                                         artifact_root=Path(args.artifact_root) if args.artifact_root else None)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ready_for_release"] else (2 if result["errors"] else 3)


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    p.add_argument("--inventory-dir", type=Path, help="offline: read saved gh JSON instead of GitHub")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reconcile")
    r.add_argument("--repo", action="append")
    r.add_argument("--assign-default", action="store_true", help="assign policy default owners to unowned items")
    r.add_argument("--apply-merge", action="store_true", help="merge eligible PRs inside policy merge_scope only")
    r.add_argument("--now", type=int, help=argparse.SUPPRESS)
    q = sub.add_parser("queue")
    q.add_argument("--format", choices=("json", "markdown"), default="markdown")
    q.add_argument("--actionable", action="store_true")
    c = sub.add_parser("claim")
    c.add_argument("item", type=int)
    c.add_argument("--owner", required=True)
    c.add_argument("--lease-seconds", type=int, default=g.DEFAULT_LEASE_SECONDS)
    rl = sub.add_parser("release")
    rl.add_argument("item", type=int)
    rl.add_argument("--owner", required=True)
    rl.add_argument("--reason", required=True)
    rl.add_argument("--checkpoint", required=True, help="JSON file: branch, head_sha, next_step[, worktree, notes]")
    rv = sub.add_parser("review")
    rv.add_argument("--repo", required=True)
    rv.add_argument("--pr", type=int, required=True)
    rv.add_argument("--head-sha", required=True)
    rv.add_argument("--reviewer", required=True)
    rv.add_argument("--verdict", choices=("PASS", "FAIL"), required=True)
    rv.add_argument("--evidence", required=True)
    s = sub.add_parser("supersede")
    s.add_argument("--repo", required=True)
    s.add_argument("--pr", type=int, required=True)
    s.add_argument("--successor", type=int, required=True)
    s.add_argument("--evidence", required=True)
    s.add_argument("--recorded-by", required=True)
    s.add_argument("--apply", action="store_true", help="close on GitHub (merge_scope repositories only)")
    t = sub.add_parser("task")
    t.add_argument("action", choices=("register", "complete"))
    t.add_argument("envelope", help="task envelope JSON (templates/agent-task-contract.md)")
    t.add_argument("--artifact-root")
    rs = sub.add_parser("release-validate")
    rs.add_argument("manifest")
    rs.add_argument("--git-dir")
    rs.add_argument("--repo")
    rs.add_argument("--artifact-root")
    return p


COMMANDS = {"reconcile": cmd_reconcile, "queue": cmd_queue, "claim": cmd_claim, "release": cmd_release,
            "review": cmd_review, "supersede": cmd_supersede, "task": cmd_task, "release-validate": cmd_release_validate}


def main(argv=None, gh: GitHub | None = None) -> int:
    args = build_parser().parse_args(argv)
    if gh is None:
        gh = _offline_reader(args.inventory_dir) if args.inventory_dir else GitHub()
    if args.cmd == "reconcile" and args.apply_merge and args.inventory_dir:
        print("refused: --apply-merge needs live GitHub state", file=sys.stderr)
        return 5
    try:
        return COMMANDS[args.cmd](args, gh)
    except g.GovernanceError as exc:
        print(json.dumps({"error": exc.code, "message": str(exc)}), file=sys.stderr)
        return 5 if exc.code in ("ITEM_OWNED", "NOT_OWNER", "SELF_REVIEW", "ITEM_ESCALATED", "DUPLICATE_TASK") else 2


if __name__ == "__main__":
    raise SystemExit(main())
