#!/usr/bin/env python3
"""Live inventory of all OPEN PRs owned by the authenticated GitHub user.

Uses `gh api graphql` with cursor pagination (repos and PRs). Writes the full
manifest (may include private-repo titles/branches) to --private-out, and a
redacted manifest safe for a PUBLIC repo to --public-out.
No tokens are read or printed by this script; gh handles auth.
"""
import argparse, datetime as dt, json, subprocess, sys

REPOS_Q = """query($cursor:String){viewer{login repositories(first:100, after:$cursor, ownerAffiliations:OWNER){
 pageInfo{hasNextPage endCursor} nodes{name visibility isArchived defaultBranchRef{name}
 pullRequests(states:OPEN){totalCount}}}}}"""

PRS_Q = """query($owner:String!,$name:String!,$cursor:String){repository(owner:$owner,name:$name){
 pullRequests(states:OPEN, first:50, after:$cursor, orderBy:{field:CREATED_AT,direction:ASC}){
 pageInfo{hasNextPage endCursor}
 nodes{number title url isDraft createdAt updatedAt headRefName headRefOid baseRefName
  isCrossRepository author{login} mergeable mergeStateStatus reviewDecision
  additions deletions changedFiles
  labels(first:10){nodes{name}} assignees(first:5){nodes{login}}
  reviews(last:5){nodes{state author{login}}}
  closingIssuesReferences(first:5){nodes{number}}
  commits(last:1){nodes{commit{statusCheckRollup{state}}}}}}}}"""


def gql(query, **vars_):
    cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
    for k, v in vars_.items():
        if v is not None:
            cmd += ["-F" if not isinstance(v, str) else "-f", f"{k}={v}"]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    data = json.loads(out)
    if data.get("errors"):
        raise RuntimeError(data["errors"])
    return data["data"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--private-out", required=True)
    ap.add_argument("--public-out", required=True)
    a = ap.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    repos, cursor, login = [], None, None
    while True:
        d = gql(REPOS_Q, cursor=cursor)["viewer"]
        login = d["login"]
        repos += d["repositories"]["nodes"]
        pi = d["repositories"]["pageInfo"]
        if not pi["hasNextPage"]:
            break
        cursor = pi["endCursor"]
    prs = []
    for r in repos:
        if r["pullRequests"]["totalCount"] == 0:
            continue
        cursor = None
        while True:
            d = gql(PRS_Q, owner=login, name=r["name"], cursor=cursor)["repository"]["pullRequests"]
            for p in d["nodes"]:
                roll = (p["commits"]["nodes"] or [{}])[0].get("commit", {}).get("statusCheckRollup")
                created = dt.datetime.fromisoformat(p["createdAt"].replace("Z", "+00:00"))
                prs.append({
                    "repo": r["name"], "visibility": r["visibility"], "archived": r["isArchived"],
                    "default_branch": (r["defaultBranchRef"] or {}).get("name"),
                    "number": p["number"], "url": p["url"], "title": p["title"],
                    "head": p["headRefName"], "head_sha": p["headRefOid"], "base": p["baseRefName"],
                    "cross_repo": p["isCrossRepository"], "draft": p["isDraft"],
                    "author": (p["author"] or {}).get("login"),
                    "created": p["createdAt"], "updated": p["updatedAt"],
                    "age_days": (now - created).days,
                    "checks": roll["state"] if roll else "NONE",
                    "review_decision": p["reviewDecision"],
                    "reviews": [x["state"] for x in p["reviews"]["nodes"]],
                    "mergeable": p["mergeable"], "merge_state": p["mergeStateStatus"],
                    "labels": [x["name"] for x in p["labels"]["nodes"]],
                    "assignees": [x["login"] for x in p["assignees"]["nodes"]],
                    "closes_issues": [x["number"] for x in p["closingIssuesReferences"]["nodes"]],
                    "size": {"add": p["additions"], "del": p["deletions"], "files": p["changedFiles"]},
                    "stacked_on_pr_branch": p["baseRefName"] != (r["defaultBranchRef"] or {}).get("name"),
                })
            if not d["pageInfo"]["hasNextPage"]:
                break
            cursor = d["pageInfo"]["endCursor"]
    meta = {"generated_at": now.isoformat(timespec="seconds"), "owner": login,
            "repos_scanned": len(repos), "repos_with_open_prs": len({p["repo"] for p in prs}),
            "open_prs": len(prs)}
    # dependency: base branch equals another open PR's head in same repo
    heads = {(p["repo"], p["head"]): p["number"] for p in prs}
    for p in prs:
        p["depends_on_pr"] = heads.get((p["repo"], p["base"]))
    with open(a.private_out, "w") as f:
        json.dump({"meta": meta, "prs": prs}, f, indent=1)
    pub = []
    for p in prs:
        if p["visibility"] == "PUBLIC":
            pub.append(p)
        else:
            pub.append({k: p[k] for k in ("repo", "visibility", "number", "head_sha", "draft",
                        "created", "age_days", "checks", "review_decision", "mergeable",
                        "merge_state", "depends_on_pr", "stacked_on_pr_branch", "archived")})
    with open(a.public_out, "w") as f:
        json.dump({"meta": meta, "redaction": "PRIVATE repos: no title/branch/author/url fields",
                   "prs": pub}, f, indent=1)
    print(json.dumps(meta))


if __name__ == "__main__":
    sys.exit(main())
