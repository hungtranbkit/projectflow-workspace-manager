# PR backlog audit tracker (TMCP dt_a85efbea0be04f1e)

This is a durable tracker for the admin-requested audit and incremental resolution of every open PR owned by `hungtranbkit`.

**This repo is PUBLIC.** PRIVATE-repo rows are redacted to repo, number, head SHA and status. The full manifest (titles, branches, evidence) stays on Dell at `~/.local/share/pr-backlog-audit/` (`manifest-full.json`, `INVENTORY-full.md`, `decisions.json`, `analysis/<repo>.json`, bare mirrors in `mirrors/`). It is not committed.

## Files
- `INVENTORY.md`: per-PR table plus counts by class and repo (live refresh).
- `manifest.json`: machine-readable manifest: baseline, `resolved_by_audit`, counts, per-PR rows.
- `BATCH-01.md`: first audited batch: evidence, actions, blockers.
- `scripts/pr_backlog/inventory.py`: `gh api graphql` cursor pagination over all owner repos and open PRs.
- `scripts/pr_backlog/analyze.py`: read-only git evidence from a bare mirror (`refs/pull/*/head`). It checks ancestor-of-default, `merge-tree` no-op vs default/base, `git cherry` patch equivalence, stable patch-id duplicates, containment in other open PR heads, and containing branches.
- `scripts/pr_backlog/classify.py`: merges audited decisions with `TRIAGE:` heuristics and writes the manifest plus Markdown (`--redact` for public output).

## Refresh
```bash
A=~/.local/share/pr-backlog-audit; S=scripts/pr_backlog
python3 $S/inventory.py --private-out $A/inventory-full-current.json --public-out /dev/null
for r in $(python3 -c "import json;print(' '.join(sorted({p['repo'] for p in json.load(open('$A/inventory-full-current.json'))['prs']})))"); do
  [ -d $A/mirrors/$r.git ] || git clone -q --bare https://github.com/hungtranbkit/$r.git $A/mirrors/$r.git
  git -C $A/mirrors/$r.git fetch -q origin '+refs/heads/*:refs/heads/*' '+refs/pull/*/head:refs/pull/*/head'
  python3 $S/analyze.py --inventory $A/inventory-full-current.json --repo $r --mirror $A/mirrors/$r.git --out $A/analysis/$r.json
done
python3 $S/classify.py --inventory $A/inventory-full-current.json --analysis-dir $A/analysis --decisions $A/decisions.json \
  --out-json docs/pr-backlog/manifest.json --out-md docs/pr-backlog/INVENTORY.md --redact
```

## Rules this audit follows
- `TRIAGE:*` classes are automated hints, **not verdicts**. A PR counts as audited only when `decisions.json` has an entry for it.
- **Merge**: only with exact-head required checks green, CLEAN state, an independent verification naming the exact head, and `gh pr merge --match-head-commit`. Never `--admin`, never force-push, never delete branches.
- **Close**: only ALREADY_INTEGRATED (ancestry, or patch-id/tree equivalence plus tests) or SUPERSEDED (an explicit successor), always with an evidence comment. Branches are kept.
- **Hands off**: ACTIVE_OWNER repos and PRs are left to their owners. **zalo-group-hub is exclusively owned by TMCP dt_7d3135eedbd54499**; this audit makes no ZGH mutations.
- **No deploys and no credential changes.** Main ≠ runtime: merges change source only.
