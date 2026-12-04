#!/usr/bin/env python3
import json, sys
inv = {(p["repo"], p["number"]): p for p in json.load(open(sys.argv[1]))["prs"]}
repo = sys.argv[2]
for e in json.load(open(sys.argv[3])):
    p = inv[(repo, e["number"])]
    flags = []
    if e.get("ancestor_of_default"): flags.append("ANCESTOR")
    if e.get("noop_vs_default") is True: flags.append("NOOP@default")
    if e.get("noop_vs_default") is None: flags.append("CONFLICT@default")
    if e.get("noop_vs_base") is True and p["base"] != p["default_branch"]: flags.append("NOOP@base")
    if not e.get("base_exists", True): flags.append("BASE_GONE")
    if e.get("same_patch_as"): flags.append("DUP" + str(e["same_patch_as"]))
    if e.get("contained_in_open_prs"): flags.append("IN" + str(e["contained_in_open_prs"][:4]))
    if not e["mirror_ref_matches"]: flags.append("REF_MOVED")
    rel = [b for b in e.get("containing_branches", []) if not b.startswith(("agent/", "feat/", "fix/", "docs/"))]
    if rel: flags.append("BR" + str(rel[:3]))
    print(f"#{p['number']:<4} {'D' if p['draft'] else 'R'} {p['age_days']:>3}d {p['checks'][:4]:<4} +{e.get('ahead_default','?')}/-{e.get('behind_default','?')} base={p['base'][:28]:<28} {p['title'][:70]} | {' '.join(flags)}")
