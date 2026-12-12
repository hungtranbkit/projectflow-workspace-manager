# Wayfinder integration (read-only dry-run)

Status: merged behind a default-OFF flag (#122 `b26fff7`; `TaskDispatchGate` from #110 `f1fb773`). Not deployed yet: see issue #128 for the deployment request and exact commands.

## What it is

[Wayfinder](https://github.com/mattpocock/skills/tree/fe3b143d813e0d9f0b22531e4e4c5f239745d643/skills/engineering/wayfinder) plans a large effort as a map of decision tickets: decisions so far, a frontier of open, unblocked tickets, and fog. ProjectFlow uses it to look at an **existing** checklist tracker, such as #97 (B01-B27), without creating a second one.

| Piece | Where | Reuses |
|---|---|---|
| Skill (operator-invoked only) | `.agents/skills/wayfinder/` (+ `.claude/skills/wayfinder` alias) | `config/agent_skills_registry.json`, plugin build (#114) |
| Upstream pin and license | `.agents/skills/wayfinder/UPSTREAM.json`, `LICENSE.upstream` | - |
| Tracker adapter and task graph | `app/services/wayfinder_adapter.py` | `select_builder_skill` for hints only |
| Reviewed edge overlay | `config/wayfinder/<owner>__<repo>__<issue>.json` | - |
| CLI dry-run | `scripts/wayfinder_dry_run.py` | `gh issue view` (read) |
| Dashboard | `GET /skills/wayfinder`, `GET /api/wayfinder/dry-run` | Skills Center (#115), auth, existing dispatch gate |

## Upstream pin (verified 2026-12-02)

- Repository `mattpocock/skills`, commit `fe3b143d813e0d9f0b22531e4e4c5f239745d643` (package `mattpocock-skills` 1.3.2; the last change to the skill is `7739eaed7f8f`).
- `skills/engineering/wayfinder/SKILL.md` SHA-256 `0c9fa96791aebf3b7d654cf35c6aadde97d81f57c17b07d13b27c14d9c46561f`. Upstream sets `disable-model-invocation: true` and `allow_implicit_invocation: false`, and ProjectFlow keeps both.
- License: MIT, copyright 2026 Matt Pocock. The notice ships inside the packaged `SKILL.md` and as `LICENSE.upstream`.
- `tests/test_wayfinder.py` rebuilds the exact upstream file from the vendored body and front matter and checks every hash. To update the pin, fetch the new commit, regenerate `SKILL.md`/`UPSTREAM.json`, review the diff and rerun the tests.

## Rules the adapter enforces

1. **No tracker writes, no apply mode.** `writes` is always `[]`. #97 says it is "not 27 new dispatches, a second task store", so no map issue, child issues or labels are planned.
2. **Edges need provenance.** An edge comes either from a `R<n>-<nn>`/`Bnn` reference in the ticket's own lane clause (`lane_alias`/`lane_reference`), or from a reviewed overlay entry whose quote must still occur in the current body. A missing quote rejects the edge (`STALE_EVIDENCE`). References in acceptance evidence, which is text after the bold marker, are not dependencies.
3. **Integrity fails closed.** It checks the expected IDs (B01-B27), duplicates and cycles. On any failure `integrity.ok=false` and the CLI exits 2.
4. **Dispatch readiness only from the existing gate.** The dashboard passes `decision.dispatch_gate` (`TaskDispatchGate`, on main since #110) to `evaluate_dispatch`. A build without a gate reports `UNAVAILABLE` and nothing is ready. A decision ticket has no FeatureSpec or V2 contract, so the real gate refuses it (`SPEC_REQUIRED`). That refusal is the intended result. Nothing is dispatched.
5. Issue text is treated as untrusted data. Bodies are bounded at 256 KiB and lines at 8 KiB. Parsing uses only an anchored fixed-width regex plus `str.find`, so it runs in linear time. Output is autoescaped, and only `https://github.com/` URLs are rendered as links.
6. **Integrity failure withholds the frontier.** A duplicate ID (the first occurrence wins), a missing or unexpected ID, or any cycle member gives `frontier=[]` and `frontier_withheld=true`, and the dispatch gate is never asked.
7. **Single-user mode only.** The snapshot is service-wide and bound to no ProjectFlow repository, so it has no tenant scope. With `WORKSPACE_MANAGER_AUTH_MODE=required`, both routes return 404 to every user, owner included. A cross-org test in `tests/test_b1_read_isolation.py` covers this.

## Feature flag and rollback

- `PROJECTFLOW_WAYFINDER=dry-run` (an exact match) enables the dashboard and the API. Any other value or an unset variable means OFF, and both routes return 404.
- Rollback: unset the variable and restart the service. There is no DB migration and no tracker state. The only stored file is `<state_dir>/wayfinder/latest.json`, which is safe to delete. A code rollback is a plain revert of this PR.
- The flag is independent of `PROJECTFLOW_BUILDER_SKILLS`. Wayfinder is never added to Builder routing.

## Operating it

```bash
# read-only, prints JSON (or --format markdown); exit 2 if integrity fails
python scripts/wayfinder_dry_run.py --repo hungtranbkit/projectflow-workspace-manager --issue 97
# store the source snapshot for the dashboard (service state dir)
python scripts/wayfinder_dry_run.py --repo hungtranbkit/projectflow-workspace-manager --issue 97 \
  --state-dir ~/.local/state/projectflow-workspace-manager --format markdown
```

The dashboard recomputes the plan from the stored body on every request and rejects a snapshot whose hash, schema or path is wrong.

## Dry-run evidence: real #97 (2026-12-02)

Source: `gh issue view 97` at `updatedAt 2026-12-02T09:12:44Z`, body SHA-256 `2c27d098d3abf019e07f92ec32bbc42cc525e0c4aa7f83a0618b24550e93f29e` (fixture `tests/fixtures/wayfinder/issue-97-body.md`).

- Parsed 27/27, integrity OK, no cycles, no rejected overlay edges. 15 closed and 12 open, which matches an independent `grep` of the checkboxes.
- Frontier (8): B06, B09, B10, B14, B18, B21, B22, B25.
- Blocked (4): B11 ← B09, B10; B24 ← B22 (B23 already decided); B26 ← B25 (R1-04, lane alias); B27 ← B25, B26.
- One unresolved reference: B26 cites R1-06, which is not a ticket in #97. It is listed under "Not yet specified".
- Dispatch: every frontier ticket is refused by `TaskDispatchGate` with `SPEC_REQUIRED`, so nothing is ready or dispatched.

Re-verified on main `f1fb773` (2026-12-03, staging with a throwaway DB): the same 27/8/4 graph from a fresh `gh issue view 97` (unchanged body hash); `TaskDispatchGate` returned `SPEC_REQUIRED` for all 8; `writes: []`; 0 tasks and 0 sessions created. With the flag unset, both routes return 404. Desktop and mobile layouts have no horizontal overflow.

These are planning facts about the tracker, not acceptance of any blocker.
