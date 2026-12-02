"""Read-only Wayfinder dry-run over an existing GitHub checklist tracker.

Reads the issue body (``gh issue view``, or --body-file), prints the
Wayfinder map/graph as JSON or Markdown and optionally stores the source
snapshot for the ProjectFlow dashboard. It never writes to GitHub and has no
apply mode. The dispatch gate is not loaded here; the dashboard evaluates
frontier tickets against the running service's gate.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.wayfinder_adapter import REPO_RE, dry_run, write_snapshot  # noqa: E402


def fetch_issue(repository: str, issue: int) -> dict:
    result = subprocess.run(
        ["gh", "issue", "view", str(issue), "-R", repository, "--json", "body,url,updatedAt,title"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"gh issue view failed (exit {result.returncode})")
    return json.loads(result.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--issue", required=True, type=int)
    parser.add_argument("--body-file", type=Path, help="Use this body instead of fetching with gh")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--state-dir", type=Path, help="Store the source snapshot for the dashboard here")
    args = parser.parse_args(argv)
    if not REPO_RE.fullmatch(args.repo):
        parser.error("invalid --repo")
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if args.body_file:
        body = args.body_file.read_text(encoding="utf-8")
        meta = {"url": f"https://github.com/{args.repo}/issues/{args.issue}", "updatedAt": None, "fetched_by": "body-file"}
    else:
        data = fetch_issue(args.repo, args.issue)
        body = data["body"]
        meta = {"url": data["url"], "updatedAt": data.get("updatedAt"), "fetched_by": "gh issue view"}
    source = {"url": meta["url"], "fetched_at": fetched_at, "issue_updated_at": meta["updatedAt"], "fetched_by": meta["fetched_by"]}
    plan = dry_run(body, repository=args.repo, issue=args.issue, source=source)
    if args.state_dir:
        write_snapshot(args.state_dir, repository=args.repo, issue=args.issue, body=body,
                       url=meta["url"], fetched_at=fetched_at, updated_at=meta["updatedAt"])
    if args.format == "markdown":
        print(plan["map_markdown"])
    else:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0 if plan["integrity"]["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
