#!/usr/bin/env python3
"""Classify every open PR from inventory + git analysis + audited decisions.

Inputs : full inventory JSON, analysis/<repo>.json dir, decisions JSON
         (audited per-PR verdicts, the only source of non-heuristic classes).
Outputs: manifest JSON (redacted for PRIVATE repos when --redact) + Markdown.

Heuristic classes are prefixed `TRIAGE:` and are NOT audit verdicts.
"""
import argparse, collections, json, os

REDACT_KEEP = ("repo", "visibility", "number", "head_sha", "draft", "age_days", "checks",
               "merge_state", "depends_on_pr", "class", "audited", "outcome",
               "evidence_flags", "batch")


def triage(p, e, owners):
    if p["repo"] in owners:
        return "ACTIVE_OWNER", owners[p["repo"]]
    if p["archived"]:
        return "TRIAGE:BLOCKED_ARCHIVED", "repo archived (read-only); owner must unarchive to close"
    if e.get("ancestor_of_default") or e.get("noop_vs_default") is True:
        return "TRIAGE:ALREADY_INTEGRATED_CANDIDATE", "verify integrating PR + tests, then close with evidence"
    for k in ("cherry_default", "cherry_base"):
        c = e.get(k) or {}
        if c.get("commits") and c["equivalent_upstream"] == c["commits"]:
            return "TRIAGE:ALREADY_INTEGRATED_CANDIDATE", f"all commits patch-equivalent in {k[7:]}; verify"
    if e.get("contained_in_open_prs"):
        hint = f"head contained in open PR(s) {e['contained_in_open_prs'][:5]}"
    else:
        hint = ""
    if p["depends_on_pr"]:
        return "TRIAGE:BLOCKED_DEPENDENCY", f"stacked on open PR #{p['depends_on_pr']}. {hint}".strip()
    if p["draft"]:
        return "TRIAGE:DESIGN_DRAFT", ("draft; owner intent needed. " + hint).strip()
    if e.get("noop_vs_default") is None and "error" not in e:
        return "TRIAGE:NEEDS_FIX", "conflicts with current default branch; rebase needed"
    if p["checks"] == "FAILURE":
        return "TRIAGE:NEEDS_FIX", "failing checks on head"
    return "TRIAGE:REVIEW_CANDIDATE", "non-draft, merges cleanly; needs exact-head gates + review"


def flags(p, e):
    f = []
    if e.get("ancestor_of_default"): f.append("ancestor_of_default")
    if e.get("noop_vs_default") is True: f.append("noop_vs_default")
    if e.get("noop_vs_default") is None and "error" not in e: f.append("conflict_vs_default")
    if e.get("noop_vs_base") is True and p["base"] != p["default_branch"]: f.append("noop_vs_base")
    if e.get("same_patch_as"): f.append("same_patch_as:" + ",".join(map(str, e["same_patch_as"])))
    if e.get("contained_in_open_prs"): f.append("contained_in:" + ",".join(map(str, e["contained_in_open_prs"][:6])))
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--analysis-dir", required=True)
    ap.add_argument("--decisions", required=True)
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--out-md", required=True)
    ap.add_argument("--redact", action="store_true")
    a = ap.parse_args()
    inv = json.load(open(a.inventory))
    dec = json.load(open(a.decisions))
    owners = dec.get("repo_owners", {})
    verdicts = {(d["repo"], d["number"]): d for d in dec["decisions"]}
    ana = {}
    for fn in os.listdir(a.analysis_dir):
        for e in json.load(open(os.path.join(a.analysis_dir, fn))):
            ana[(fn[:-5], e["number"])] = e
    rows = []
    for p in inv["prs"]:
        e = ana.get((p["repo"], p["number"]), {})
        d = verdicts.get((p["repo"], p["number"]))
        cls, nxt = triage(p, e, owners)
        r = dict(p, evidence_flags=flags(p, e), audited=bool(d), batch=None, owner=None)
        if d:
            r.update({"class": d["class"], "next_action": d["next_action"], "batch": d.get("batch"),
                      "owner": d.get("owner"), "evidence": d.get("evidence"), "outcome": d.get("outcome")})
        else:
            r.update({"class": cls, "next_action": nxt,
                      "owner": owners.get(p["repo"]) and "repo owner task"})
        rows.append(r)
    # resolved-in-audit PRs that are no longer in the (fresh) inventory
    resolved = [d for d in dec["decisions"] if d.get("outcome") in ("MERGED", "CLOSED")]
    out_rows = rows
    if a.redact:
        out_rows = [r if r["visibility"] == "PUBLIC" else {k: r.get(k) for k in REDACT_KEEP} for r in rows]
        resolved = [d if d.get("visibility") == "PUBLIC" else
                    {k: d.get(k) for k in ("repo", "number", "head_sha", "class", "outcome", "result_sha", "batch")}
                    for d in resolved]
    by_cls = collections.Counter(r["class"] for r in rows)
    by_repo = collections.Counter(r["repo"] for r in rows)
    json.dump({"meta": inv["meta"], "baseline": dec["baseline"], "resolved_by_audit": resolved,
               "counts": {"open_now": len(rows), "by_class": by_cls, "by_repo": by_repo},
               "redacted_private": a.redact, "prs": out_rows}, open(a.out_json, "w"), indent=1)
    # Markdown
    L = [f"# Open PR inventory — live {inv['meta']['generated_at']}", "",
         f"Owner `{inv['meta']['owner']}`: {inv['meta']['repos_scanned']} repos scanned, "
         f"{inv['meta']['repos_with_open_prs']} with open PRs, **{len(rows)} open PRs**.", "",
         "Classes prefixed `TRIAGE:` are automated git/metadata hints, **not audit verdicts**. "
         "Only rows marked audited carry a verdict.", "", "## Counts by class", "",
         "| class | open PRs |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in sorted(by_cls.items(), key=lambda x: -x[1])]
    L += ["", "## Counts by repo", "", "| repo | open | audited | ACTIVE_OWNER | TRIAGE:ALREADY_INTEGRATED_CANDIDATE |",
          "|---|---|---|---|---|"]
    for repo, n in by_repo.most_common():
        rr = [r for r in rows if r["repo"] == repo]
        L.append(f"| {repo} | {n} | {sum(r['audited'] for r in rr)} | {sum(r['class']=='ACTIVE_OWNER' for r in rr)} "
                 f"| {sum(r['class']=='TRIAGE:ALREADY_INTEGRATED_CANDIDATE' for r in rr)} |")
    L += ["", "## All open PRs", "",
          "Private repos are redacted: number, head SHA and status only, no title or branch." if a.redact else "",
          "", "| repo | # | head | draft | age | checks | merge | class | next action |", "|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["repo"], r["number"])):
        na = r['next_action'] or ''
        if a.redact and r['visibility'] != 'PUBLIC' and r['audited']:
            na = 'private repo: details in local manifest'
        L.append(f"| {r['repo']} | {r['number']} | `{r['head_sha'][:10]}` | {'D' if r['draft'] else ''} | {r['age_days']}d "
                 f"| {r['checks']} | {r['merge_state']} | {r['class']}{' ✔' if r['audited'] else ''} "
                 f"| {na.replace('|', '/')[:140]} |")
    open(a.out_md, "w").write("\n".join(L) + "\n")
    print(json.dumps({"open": len(rows), "by_class": by_cls}, default=dict))


if __name__ == "__main__":
    main()
