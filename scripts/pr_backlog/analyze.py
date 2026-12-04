#!/usr/bin/env python3
"""Git-level integration evidence for open PRs, using a local bare mirror.

For each open PR in --repo: verifies the mirrored refs/pull/N/head equals the
inventory head SHA, then computes
  * ancestor_of_default: head is already reachable from the default branch
  * noop_vs_default: 3-way merge of head into default yields default's tree
    exactly (every change already integrated, possibly via squash/cherry-pick)
  * noop_vs_base: same vs the PR's own base branch
  * ahead/behind vs default, branches (incl. release/deploy) containing head
  * patch_id of merge-base(default)..head diff, for duplicate detection
Read-only: never writes refs other than via `git merge-tree --write-tree`
(objects only, no refs).
"""
import argparse, json, subprocess


def git(mirror, *args, check=True):
    r = subprocess.run(["git", "-C", mirror, *args], capture_output=True, text=True, errors="replace")
    if check and r.returncode not in (0, 1):
        raise RuntimeError(f"git {args}: {r.stderr.strip()}")
    return r


def tree(mirror, rev):
    return git(mirror, "rev-parse", f"{rev}^{{tree}}").stdout.strip()


def merge_noop(mirror, target, head):
    r = git(mirror, "merge-tree", "--write-tree", "--no-messages", target, head, check=False)
    if r.returncode != 0:
        return None  # conflict
    return r.stdout.split("\n")[0].strip() == tree(mirror, target)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--mirror", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    prs = [p for p in json.load(open(a.inventory))["prs"] if p["repo"] == a.repo]
    m = a.mirror
    res = []
    for p in prs:
        n, sha = p["number"], p["head_sha"]
        default = p["default_branch"]
        ref = git(m, "rev-parse", f"refs/pull/{n}/head", check=False).stdout.strip()
        e = {"number": n, "head_sha": sha, "mirror_ref_matches": ref == sha}
        if git(m, "cat-file", "-e", sha, check=False).returncode != 0:
            e["error"] = "head sha missing in mirror"
            res.append(e)
            continue
        e["ancestor_of_default"] = git(m, "merge-base", "--is-ancestor", sha, default, check=False).returncode == 0
        e["noop_vs_default"] = merge_noop(m, default, sha)
        base_ok = git(m, "rev-parse", "--verify", "-q", f"refs/heads/{p['base']}", check=False).returncode == 0
        e["base_exists"] = base_ok
        e["noop_vs_base"] = merge_noop(m, p["base"], sha) if base_ok else None
        lr = git(m, "rev-list", "--left-right", "--count", f"{default}...{sha}").stdout.split()
        e["behind_default"], e["ahead_default"] = int(lr[0]), int(lr[1])
        mb = git(m, "merge-base", default, sha).stdout.strip()
        diff = git(m, "diff", mb, sha).stdout
        pid = subprocess.run(["git", "patch-id", "--stable"], input=diff, capture_output=True, text=True, errors="replace").stdout.split()
        e["patch_id"] = pid[0] if pid else None
        e["files_vs_default"] = git(m, "diff", "--name-only", mb, sha).stdout.split()
        e["containing_branches"] = [b for b in git(m, "for-each-ref", "--format=%(refname:short)", "--contains", sha, "refs/heads").stdout.split() if b != p["head"]]
        for tgt, key in ((default, "cherry_default"), (p["base"] if base_ok else None, "cherry_base")):
            if tgt is None:
                e[key] = None
                continue
            lines = git(m, "cherry", tgt, sha).stdout.split("\n")
            lines = [x for x in lines if x.strip()]
            e[key] = {"commits": len(lines), "equivalent_upstream": sum(x.startswith("-") for x in lines)}
        e["head_last_commit"] =git(m, "log", "-1", "--format=%cI %s", sha).stdout.strip()
        res.append(e)
    # duplicates by patch-id
    by = {}
    for e in res:
        if e.get("patch_id"):
            by.setdefault(e["patch_id"], []).append(e["number"])
    for e in res:
        e["same_patch_as"] = [x for x in by.get(e.get("patch_id"), []) if x != e["number"]]
    # descendants among other open PR heads (stack successors)
    shas = {e["number"]: e["head_sha"] for e in res}
    for e in res:
        e["contained_in_open_prs"] = [o for o, s in shas.items() if o != e["number"] and s != e["head_sha"]
                                      and git(m, "merge-base", "--is-ancestor", e["head_sha"], s, check=False).returncode == 0]
    json.dump(res, open(a.out, "w"), indent=1)
    print(a.repo, len(res), "ancestor", sum(bool(e.get("ancestor_of_default")) for e in res),
          "noop_default", sum(e.get("noop_vs_default") is True for e in res),
          "conflict_default", sum(e.get("noop_vs_default") is None for e in res if "error" not in e),
          "dup_patch", sum(bool(e["same_patch_as"]) for e in res), "ref_mismatch", sum(not e["mirror_ref_matches"] for e in res))


if __name__ == "__main__":
    main()
