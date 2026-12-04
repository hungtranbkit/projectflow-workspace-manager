# Batch 01: P0 security/dispatch + provable redundancy (2026-12-04)

Live baseline was taken at 2026-12-04T13:05:31Z: **454 open PRs in 34 repos** (the admin snapshot said 456). Re-inventory at 13:43:58Z: **369 open in 35 repos**. The difference is mostly other owners' work (see the counts below).

## Actions by this audit (exact SHAs)
| PR | head | result | evidence |
|---|---|---|---|
| [projectflow-workspace-manager#131](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/131) (P0 security: authenticate and origin-check `/ws/sessions/{sid}`) | `a2e706b0e9db5efbe535e5541a1adc2712e1ee64` | **MERGED** → `b1436f93980eacb13e7dbfdcf585f588649d08ae` | `local-ci/verify` SUCCESS on exact head; CLEAN. Independent run on merge tree `2d6ca58` (main `541370f` + head): ws_guard + control_plane 46 passed; all 23 `tests/test_b*.py` auth/tenant suites passed. `--match-head-commit`. Not deployed. **Post-merge: main `b1436f9` hosted `verify` = success** (run 47343566647, 14:01Z). |
| [projectflow-workspace-manager#109](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/109) | `b331796075278034a1b0b93b015ebdd3244f3d73` | **CLOSED: ALREADY_INTEGRATED** | Head is an ancestor of main; merge-tree is a no-op. It entered main via merged #129 (`541370f`); stack base #92 is MERGED; main `verify=success`. Branch kept. |
| screen-remote#69 (private) | `0681b82646c6cc1d91588caf2c47c5e97a7b86f0` | **CLOSED: ALREADY_INTEGRATED** | Ancestor of main via merged #83 (`2990d1c`); main `3ed9bb7` relay-v2 tests 41/41. Branch kept. |
| screen-remote#76 (private) | `e66cd7b322525e85cddaae8d6695ceec6a88a5c2` | **CLOSED: ALREADY_INTEGRATED** | Same as #69. |

## Blocked
| PR | head | class | blocker → exact next action |
|---|---|---|---|
| [terminal-mcp#141](https://github.com/hungtranbkit/terminal-mcp/pull/141) (B02: require the Chromium sandbox) | `1c31c0a2cffed2755daea724bb98a6000652ce99` | READY | Checks green: `memory` ubuntu/macos SUCCESS. Independent GO names this exact head. My run on merge tree `b42d68b` (main `5af5c0a`): 96 passed. **This session's `gh pr merge` was denied by the permission classifier; no workaround was tried.** Approved route: the admin runs `gh pr merge 141 -R hungtranbkit/terminal-mcp --merge --match-head-commit 1c31c0a2cffed2755daea724bb98a6000652ce99` (or uses the GitHub UI) if main has not moved past `5af5c0a`. Otherwise re-verify first. Merging implies no deploy. |
| screen-remote#49 (private) | `1af2107b455a41d682838d5b1ccb4382c443a026` | ALREADY_INTEGRATED (content), kept open | **Governance flag:** the PR is marked HELD until a G0–G4 physical PASS, but its landing wording is already byte-identical on main, brought in by integration merge `2b878aa` (#45). The owner must confirm the gate, then close as integrated or revert the wording. |

## Audited and kept open
| PR | class | evidence → next action |
|---|---|---|
| PF [#134](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/134) | ACTIVE_OWNER | The governance-133 session confirmed it will merge this after hosted `verify`. |
| PF [#105](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/105), [#106](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/106) | SUPERSEDED (pending) | [#108](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/108) is their main-target vehicle: same head `b2961d1` and the same patch-id as #106. Close both once #108 merges. |
| PF #108 | NEEDS_FIX | Conflicts with current main. It depends on TMCP [#144](https://github.com/hungtranbkit/terminal-mcp/pull/144), which also conflicts. Rebase both, then rerun `local-ci/verify` on the exact head. |
| PF [#85](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/85), [#87](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/87), [#88](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/88) | DESIGN/DRAFT | These are Task-83 canary deliveries (synthetic evidence files; #88 adds root-level scripts). Issue #83 is still OPEN. The #83 owner should decide whether to close all three together, citing the #83 acceptance record. Do not merge the root-level files. |
| TMCP [#102](https://github.com/hungtranbkit/terminal-mcp/pull/102) | NEEDS_FIX | [#167](https://github.com/hungtranbkit/terminal-mcp/pull/167) explicitly supersedes #102's `confirm` contract ("Please don't merge #102"). #102's idle-cleanup classifier is not covered, and #102 conflicts with main. The owner should narrow and rebase it, or close it. |
| TMCP #167 | NEEDS_FIX | Code head `295c839` passed CI 8/8. The exact head `785bcc6` is a docs-only `[skip ci]` commit with zero check runs. It needs checks bound to that exact head plus an independent review. |
| TMCP [#147](https://github.com/hungtranbkit/terminal-mcp/pull/147), [#134](https://github.com/hungtranbkit/terminal-mcp/pull/134), [#135](https://github.com/hungtranbkit/terminal-mcp/pull/135) | ACTIVE_OWNER (#128 lane) | #147 combines #135 and #146. #146 was superseded, and merged #157 put it on main (2026-12-02); only #135's SSH-Web half is unique. Release owner: close #147 as SUPERSEDED (successor #157 + #135) or rebuild it on main. |
| TMCP [#159](https://github.com/hungtranbkit/terminal-mcp/pull/159) | ACTIVE_OWNER (HP release) | Its content is already on main (merge-tree no-op; 5/6 commits patch-equivalent). It is staged on HP waiting for a second-account review. |
| TMCP #163–#166 | ACTIVE_OWNER | They are contained in `integration/p0-candidate-20261203`. Left to that P0 integration owner. |
| zalo-group-hub (all) | COMPLETE (owner) | **Exclusive owner: TMCP dt_7d3135eedbd54499.** It finished the admin-approved closure at 13:43Z: 82 PRs closed unmerged, branches kept, golden tag `zgh-golden-v290-qa-20261204` → `ad0584a5`. The ledger is on branch `docs/zgh-pr-closure-20261204` @ `edd9fa2d`. 10 PRs are retained (owned by that task): #74 #129 #132 #135 #137 #145 #149 #155 #156 #179. This audit independently confirmed #45, #122 and #125 as ALREADY_INTEGRATED: patch-equal on release `ad0584a`, where DATA05A 54/54, CustomerReplyTest 372 and the media-telemetry test 1/1 all pass. Those findings were handed to the owner; this audit made no ZGH mutation. The owner's disposition is on branch `docs/zgh-independent-audit-20261204` @ `5b936e97`. |

## Counts (no double counting)
| metric | value |
|---|---|
| live baseline open (13:05Z) | 454 |
| merged by this audit | 1 (PF#131) |
| closed by this audit (already integrated) | 3 (PF#109, SR#69, SR#76) |
| closed or merged by other owners in the window | 82 ZGH (dt_7d3135eedbd54499, complete), 4 mesflow (MESFlow owners) |
| newly opened in the window | 5 (PF#135, PF#136 = this tracker, TMCP#168, rag-engine#34, memanto-pilot#1) |
| current open (13:43:58Z) | **369** (454 − 1 − 3 − 82 − 4 + 5) |
| blocked (permission) | 1 (TMCP#141) |
| audited and still open | 19 (of 23 audited rows; ZGH excluded) |
| not yet audited (`TRIAGE:*` only) | see `INVENTORY.md` class counts |

Per-repo remaining counts are in `INVENTORY.md`. **Nowhere near all PRs are resolved.**

## Batch 02 plan (next)
1. **chatgpt-ai-gateway (21)**: **ON HOLD, repo-level ACTIVE_OWNER.** Codex task dt_d056f8b59f784fd1 is pushing `ops/aigw-restore-p0-20261204` today (no PR). `main` `0204a28` has been stale since 2026-10-20, so main ≠ runtime. #127 `6bdc255` and #132 `da54131` merge cleanly into main, but they must be compared with the runtime branch first. After the P0 restore hands off, audit the P0 security items #127 (public edge route gates) and #132 (fail-closed release gate), and the 7 conflicting PRs.
2. **terminal-mcp `TRIAGE:REVIEW_CANDIDATE`s** (#69 #74 #76 #94 #99 #110 #123 #124 #155 #161): exact-head CI plus independent verification. Merges of TMCP need the human-approved route (see #141).
3. **projectflow**: #130 (native shell, READY-like; the M910 canary passed 22/22, but rollout is plan-gated), #123, and the conflicting P0 #98 and #84.
4. **The 2 archived test repos** (claude-wm-*): the owner must unarchive them to close their PRs.
5. **Then facebook-sales-radar (44), offline-pos (34), startup-pixel (34) and rag-engine (26)**, using the same `TRIAGE:ALREADY_INTEGRATED_CANDIDATE` and dedup sweep first.
