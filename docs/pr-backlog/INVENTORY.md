# Open PR inventory — live 2026-12-04T13:30:09+00:00

Owner `hungtranbkit`: 75 repos scanned, 35 with open PRs, **404 open PRs**.

Classes prefixed `TRIAGE:` are automated git/metadata hints, **not audit verdicts**. Only rows marked audited carry a verdict.

## Counts by class

| class | open PRs |
|---|---|
| TRIAGE:BLOCKED_DEPENDENCY | 140 |
| TRIAGE:DESIGN_DRAFT | 116 |
| ACTIVE_OWNER | 55 |
| TRIAGE:NEEDS_FIX | 46 |
| TRIAGE:REVIEW_CANDIDATE | 35 |
| DESIGN/DRAFT | 3 |
| NEEDS_FIX | 3 |
| SUPERSEDED | 2 |
| TRIAGE:BLOCKED_ARCHIVED | 2 |
| READY | 1 |
| ALREADY_INTEGRATED | 1 |

## Counts by repo

| repo | open | audited | ACTIVE_OWNER | TRIAGE:ALREADY_INTEGRATED_CANDIDATE |
|---|---|---|---|---|
| terminal-mcp | 57 | 11 | 8 | 0 |
| zalo-group-hub | 46 | 0 | 46 | 0 |
| facebook-sales-radar | 44 | 0 | 0 | 0 |
| projectflow-workspace-manager | 34 | 7 | 1 | 0 |
| offline-pos | 34 | 0 | 0 | 0 |
| startup-pixel | 34 | 0 | 0 | 0 |
| rag-engine | 27 | 0 | 0 | 0 |
| chatgpt-ai-gateway | 21 | 0 | 0 | 0 |
| mesflow-parseflow | 19 | 0 | 0 | 0 |
| chon-do-thong-minh-platform | 17 | 0 | 0 | 0 |
| screen-remote | 13 | 1 | 0 | 0 |
| novafactory | 6 | 0 | 0 | 0 |
| mesflow | 5 | 0 | 0 | 0 |
| property-intelligence-vn | 5 | 0 | 0 | 0 |
| rag-business-web | 5 | 0 | 0 | 0 |
| routerflow | 5 | 0 | 0 | 0 |
| mesflow-esp32-kiosk | 4 | 0 | 0 | 0 |
| novaretail-web | 4 | 0 | 0 | 0 |
| so-tro | 4 | 0 | 0 | 0 |
| brandagent | 4 | 0 | 0 | 0 |
| brandagent-mcp | 2 | 0 | 0 | 0 |
| mesflow-workspace | 1 | 0 | 0 | 0 |
| claude-wm-real-merge-test-1787932214 | 1 | 0 | 0 | 0 |
| claude-wm-integration-push-test-1787963796 | 1 | 0 | 0 | 0 |
| project-standards | 1 | 0 | 0 | 0 |
| jobradar | 1 | 0 | 0 | 0 |
| ai-marketing-manager | 1 | 0 | 0 | 0 |
| esp32-usb-approval-bridge | 1 | 0 | 0 | 0 |
| quan-ly-xuong | 1 | 0 | 0 | 0 |
| cloudflare-tunnel-publisher | 1 | 0 | 0 | 0 |
| so-tro-landing | 1 | 0 | 0 | 0 |
| routerflow-landing | 1 | 0 | 0 | 0 |
| mesflow-remote-support | 1 | 0 | 0 | 0 |
| android-autotouch-core | 1 | 0 | 0 | 0 |
| memanto-pilot | 1 | 0 | 0 | 0 |

## All open PRs

Private repos are redacted: number, head SHA and status only, no title or branch.

| repo | # | head | draft | age | checks | merge | class | next action |
|---|---|---|---|---|---|---|---|---|
| ai-marketing-manager | 1 | `9474ce6b90` |  | 54d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| android-autotouch-core | 8 | `81ed017008` | D | 30d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| brandagent | 34 | `3ddbd2d1af` |  | 20d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| brandagent | 35 | `44d3c095f7` | D | 19d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #34. head contained in open PR(s) [37, 38] |
| brandagent | 37 | `9fb58a1fa9` | D | 6d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #35. head contained in open PR(s) [38] |
| brandagent | 38 | `4936a3d6a6` | D | 4d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #37. |
| brandagent-mcp | 34 | `c6d3e057f9` | D | 19d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [35] |
| brandagent-mcp | 35 | `b33a20ed79` | D | 6d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #34. |
| chatgpt-ai-gateway | 60 | `7db5a3c4b8` |  | 57d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chatgpt-ai-gateway | 63 | `501d99ce14` |  | 55d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chatgpt-ai-gateway | 70 | `73a1f2f117` | D | 54d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 82 | `0539472515` | D | 53d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 87 | `98d0cf4e4b` | D | 53d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 88 | `90c82e299f` | D | 53d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 92 | `60541892c7` | D | 52d | SUCCESS | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #87. |
| chatgpt-ai-gateway | 93 | `c5f4adf88e` | D | 52d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 100 | `1e046164aa` |  | 52d | SUCCESS | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #87. |
| chatgpt-ai-gateway | 101 | `74252ce285` | D | 52d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 104 | `8cb8321545` |  | 52d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chatgpt-ai-gateway | 107 | `dec4197411` | D | 52d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 121 | `52bd252a62` |  | 46d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chatgpt-ai-gateway | 122 | `ed1bd8543f` | D | 46d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 125 | `6e2c68f584` |  | 42d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chatgpt-ai-gateway | 127 | `6bdc255c1e` |  | 42d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chatgpt-ai-gateway | 129 | `9afdbfe854` | D | 42d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 130 | `a1d9940b86` | D | 40d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 131 | `d345a0d017` | D | 35d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 132 | `da5413119e` | D | 35d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chatgpt-ai-gateway | 133 | `5409fda8d9` | D | 33d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chon-do-thong-minh-platform | 27 | `032017e28c` |  | 63d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chon-do-thong-minh-platform | 79 | `a3ede8de94` |  | 61d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chon-do-thong-minh-platform | 80 | `8a2d0f4347` |  | 61d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chon-do-thong-minh-platform | 94 | `772f172d89` |  | 59d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chon-do-thong-minh-platform | 95 | `4fd8f275e6` |  | 59d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chon-do-thong-minh-platform | 97 | `327c89dffe` |  | 56d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chon-do-thong-minh-platform | 99 | `e37f2ee921` | D | 54d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chon-do-thong-minh-platform | 100 | `2e8a3e596b` |  | 54d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chon-do-thong-minh-platform | 101 | `6395f1b9eb` |  | 51d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| chon-do-thong-minh-platform | 103 | `656818ccaf` | D | 48d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chon-do-thong-minh-platform | 106 | `2e1f32260d` | D | 41d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [108] |
| chon-do-thong-minh-platform | 108 | `50646b9e5c` | D | 40d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #106. |
| chon-do-thong-minh-platform | 110 | `0e59b272df` | D | 22d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| chon-do-thong-minh-platform | 116 | `cd31ffd195` |  | 20d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chon-do-thong-minh-platform | 117 | `e47a7332d2` |  | 20d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chon-do-thong-minh-platform | 118 | `56b551a78e` |  | 9d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| chon-do-thong-minh-platform | 120 | `e7fc189f4c` | D | 6d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| claude-wm-integration-push-test-1787963796 | 1 | `814f4e4a55` |  | 97d | NONE | BLOCKED | TRIAGE:BLOCKED_ARCHIVED | repo archived (read-only); owner must unarchive to close |
| claude-wm-real-merge-test-1787932214 | 2 | `1483ce4674` |  | 97d | NONE | DIRTY | TRIAGE:BLOCKED_ARCHIVED | repo archived (read-only); owner must unarchive to close |
| cloudflare-tunnel-publisher | 2 | `ae68f653cd` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| esp32-usb-approval-bridge | 4 | `14c3e52874` |  | 53d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| facebook-sales-radar | 48 | `2d61d0203e` | D | 54d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| facebook-sales-radar | 71 | `b5af24b3f9` |  | 52d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| facebook-sales-radar | 86 | `e7bc5d6bf3` | D | 51d | FAILURE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| facebook-sales-radar | 105 | `2b566855bb` |  | 47d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| facebook-sales-radar | 106 | `99ad3e32ce` | D | 47d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #105. |
| facebook-sales-radar | 109 | `547f873841` | D | 42d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| facebook-sales-radar | 110 | `02ef100ba4` |  | 41d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| facebook-sales-radar | 111 | `bfdc3e6582` | D | 40d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| facebook-sales-radar | 135 | `25fc5d6e7f` | D | 39d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [144, 145, 146, 148, 150] |
| facebook-sales-radar | 138 | `05ebebef09` |  | 39d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| facebook-sales-radar | 142 | `96a7e7fb04` |  | 38d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| facebook-sales-radar | 144 | `2129764fa3` | D | 38d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #135. head contained in open PR(s) [145, 146, 148, 150, 152] |
| facebook-sales-radar | 145 | `a36b6166d7` | D | 38d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #144. head contained in open PR(s) [146, 148, 150, 152, 154] |
| facebook-sales-radar | 146 | `fbe592899c` | D | 37d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #145. |
| facebook-sales-radar | 148 | `13eb05565a` | D | 37d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #145. head contained in open PR(s) [150, 152, 154, 155, 156] |
| facebook-sales-radar | 150 | `ab38a7253f` | D | 37d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #148. head contained in open PR(s) [152, 154, 155, 156, 158] |
| facebook-sales-radar | 152 | `59ab65e80f` | D | 36d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #150. head contained in open PR(s) [154, 155, 156, 158, 159] |
| facebook-sales-radar | 154 | `529df765a0` | D | 36d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #152. head contained in open PR(s) [156, 158, 159, 160, 161] |
| facebook-sales-radar | 155 | `377caa0b42` | D | 35d | NONE | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #154. |
| facebook-sales-radar | 156 | `a1784f9f39` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #154. head contained in open PR(s) [158, 159, 160, 161, 162] |
| facebook-sales-radar | 158 | `68d1e9a982` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #156. head contained in open PR(s) [159, 160, 161, 162, 168] |
| facebook-sales-radar | 159 | `7b50434046` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #158. head contained in open PR(s) [160, 161, 162, 168, 169] |
| facebook-sales-radar | 160 | `86061c4fa6` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #159. head contained in open PR(s) [161, 162, 168, 169, 170] |
| facebook-sales-radar | 161 | `3a0db329f0` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #160. head contained in open PR(s) [162, 168, 169, 170, 171] |
| facebook-sales-radar | 162 | `5749f0b66f` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #161. head contained in open PR(s) [168, 169, 170, 171, 172] |
| facebook-sales-radar | 163 | `5108bd88a8` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #154. head contained in open PR(s) [164, 165, 166, 167] |
| facebook-sales-radar | 164 | `c60ada5e4b` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #163. head contained in open PR(s) [165, 166, 167] |
| facebook-sales-radar | 165 | `d007b65566` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #164. head contained in open PR(s) [166, 167] |
| facebook-sales-radar | 166 | `a20c673674` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #165. head contained in open PR(s) [167] |
| facebook-sales-radar | 167 | `5053b3cd81` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #166. |
| facebook-sales-radar | 168 | `bd52c79c54` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #162. head contained in open PR(s) [169, 170, 171, 172, 173] |
| facebook-sales-radar | 169 | `ac835f3d20` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #168. head contained in open PR(s) [170, 171, 172, 173, 174] |
| facebook-sales-radar | 170 | `fe01150226` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #169. head contained in open PR(s) [171, 172, 173, 174, 175] |
| facebook-sales-radar | 171 | `663ed1717b` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #170. head contained in open PR(s) [172, 173, 174, 175, 177] |
| facebook-sales-radar | 172 | `5f0b816d83` | D | 29d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #171. head contained in open PR(s) [173, 174, 175, 177, 178] |
| facebook-sales-radar | 173 | `032460bd30` | D | 29d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #172. head contained in open PR(s) [175, 177, 178, 180, 186] |
| facebook-sales-radar | 174 | `a00129652f` | D | 29d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #172. |
| facebook-sales-radar | 175 | `eeaac1fd68` | D | 29d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #173. head contained in open PR(s) [177, 178, 180, 186, 187] |
| facebook-sales-radar | 177 | `bf822930cb` | D | 29d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #175. |
| facebook-sales-radar | 178 | `6f44dc4cac` | D | 29d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #175. head contained in open PR(s) [180, 186, 187, 191] |
| facebook-sales-radar | 180 | `195897f590` | D | 28d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #178. |
| facebook-sales-radar | 186 | `43ae058283` | D | 28d | NONE | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #180. |
| facebook-sales-radar | 187 | `e1e0dc9945` | D | 28d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #180. head contained in open PR(s) [191] |
| facebook-sales-radar | 191 | `ca24149af5` | D | 28d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #187. |
| jobradar | 14 | `a41c06a9b6` | D | 46d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| memanto-pilot | 1 | `e85bc6b530` | D | 0d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow | 46 | `61ff1c17c0` |  | 55d | PENDING | UNSTABLE | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| mesflow | 48 | `57bb731bed` |  | 54d | PENDING | UNSTABLE | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| mesflow | 53 | `a88f185af8` | D | 15d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow | 71 | `3b0dd1aa80` |  | 1d | PENDING | UNSTABLE | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| mesflow | 88 | `67b7b32496` | D | 0d | PENDING | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-esp32-kiosk | 52 | `731656b2f4` | D | 1d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-esp32-kiosk | 67 | `8fcc398d45` | D | 1d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-esp32-kiosk | 68 | `b5f6741dab` | D | 1d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-esp32-kiosk | 70 | `00fa32a790` | D | 0d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-parseflow | 8 | `c6742af496` | D | 52d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-parseflow | 12 | `6395f471d6` | D | 52d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-parseflow | 17 | `62c9635643` |  | 51d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| mesflow-parseflow | 18 | `ee7c227581` | D | 51d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [19, 20, 21, 22, 23] |
| mesflow-parseflow | 19 | `725d95decc` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #18. head contained in open PR(s) [20, 21, 22, 23, 24] |
| mesflow-parseflow | 20 | `95b5e15e85` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #19. head contained in open PR(s) [21, 22, 23, 24, 25] |
| mesflow-parseflow | 21 | `d97c521dab` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #20. head contained in open PR(s) [22, 23, 24, 25, 26] |
| mesflow-parseflow | 22 | `09cc85ff44` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #21. head contained in open PR(s) [23, 24, 25, 26, 27] |
| mesflow-parseflow | 23 | `d683b5cef7` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #22. head contained in open PR(s) [24, 25, 26, 27, 28] |
| mesflow-parseflow | 24 | `115a003483` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #23. head contained in open PR(s) [25, 26, 27, 28, 29] |
| mesflow-parseflow | 25 | `a0959adc8c` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #24. head contained in open PR(s) [26, 27, 28, 29, 30] |
| mesflow-parseflow | 26 | `dfc6fdc716` | D | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #25. head contained in open PR(s) [27, 28, 29, 30, 35] |
| mesflow-parseflow | 27 | `faf5d0bb24` | D | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #26. head contained in open PR(s) [28, 29, 30, 35] |
| mesflow-parseflow | 28 | `0838d232b4` | D | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #27. head contained in open PR(s) [29, 30, 35] |
| mesflow-parseflow | 29 | `a0479e5938` | D | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #28. head contained in open PR(s) [30, 35] |
| mesflow-parseflow | 30 | `a7167651e5` | D | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. head contained in open PR(s) [35] |
| mesflow-parseflow | 33 | `18928ca505` |  | 50d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| mesflow-parseflow | 35 | `a06def44cd` | D | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #30. |
| mesflow-parseflow | 36 | `3ad9dbdbe1` | D | 42d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-remote-support | 2 | `ac3fab6949` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| mesflow-workspace | 5 | `24bdd09c10` | D | 45d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| novafactory | 221 | `4d59055511` | D | 53d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| novafactory | 236 | `6153137006` | D | 50d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| novafactory | 238 | `480174989d` | D | 50d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| novafactory | 239 | `7d71be12bb` |  | 49d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| novafactory | 244 | `0031661c68` |  | 41d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| novafactory | 249 | `6224cd6e51` |  | 0d | PENDING | UNSTABLE | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| novaretail-web | 157 | `7826c474a8` | D | 70d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| novaretail-web | 159 | `3bef1407f8` |  | 60d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| novaretail-web | 160 | `680dbd4340` | D | 10d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| novaretail-web | 164 | `041a96307d` | D | 10d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 16 | `decdaf033b` | D | 43d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [26] |
| offline-pos | 17 | `6126529baf` | D | 43d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [23, 24, 26] |
| offline-pos | 18 | `873675bbf0` | D | 43d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [25, 26, 27] |
| offline-pos | 21 | `d24d74ffe8` | D | 43d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 23 | `1877a3198e` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #17. head contained in open PR(s) [24, 26] |
| offline-pos | 24 | `288643b70d` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #23. head contained in open PR(s) [26] |
| offline-pos | 25 | `eb4e9eb745` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #18. head contained in open PR(s) [26, 27] |
| offline-pos | 26 | `e6cac1e35f` | D | 43d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 27 | `8af169e0b5` | D | 42d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #25. |
| offline-pos | 28 | `8b30479e58` | D | 35d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [29, 33, 35, 41, 42] |
| offline-pos | 29 | `debd478cf7` | D | 35d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [33, 35, 41, 42, 43] |
| offline-pos | 32 | `019577c92c` |  | 35d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| offline-pos | 33 | `877463f889` | D | 35d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. |
| offline-pos | 34 | `c70d66ffe5` | D | 35d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [39, 42, 43, 45, 46] |
| offline-pos | 35 | `19dbbce81d` |  | 35d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. head contained in open PR(s) [41, 42, 43, 45, 46] |
| offline-pos | 36 | `127ff8ac97` | D | 35d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [42, 43, 45, 46, 47] |
| offline-pos | 37 | `d97848285d` | D | 34d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 38 | `5a9340e578` | D | 34d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 39 | `1e021060da` | D | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #34. |
| offline-pos | 40 | `7c7aac2502` | D | 34d | NONE | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #36. |
| offline-pos | 41 | `be58cc0e62` | D | 34d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [42, 43, 45, 46, 47] |
| offline-pos | 42 | `c6207fc6e8` | D | 34d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 43 | `4462184052` | D | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #42. head contained in open PR(s) [45, 46, 47, 48, 50] |
| offline-pos | 44 | `8993a705d5` | D | 34d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| offline-pos | 45 | `9a34028590` | D | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #43. head contained in open PR(s) [46, 47, 48, 50, 52] |
| offline-pos | 46 | `710321b843` | D | 34d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [47, 48, 50, 52, 54] |
| offline-pos | 47 | `8168e3ff21` | D | 33d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #46. head contained in open PR(s) [48, 50, 52, 54, 55] |
| offline-pos | 48 | `8145fb7692` | D | 32d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #47. head contained in open PR(s) [50, 52, 54, 55, 56] |
| offline-pos | 50 | `a75942cfc5` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #48. head contained in open PR(s) [52, 54, 55, 56] |
| offline-pos | 52 | `423372f903` | D | 31d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #50. head contained in open PR(s) [54, 55, 56] |
| offline-pos | 54 | `19d6c58f21` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #52. |
| offline-pos | 55 | `ff2dfea892` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #52. head contained in open PR(s) [56] |
| offline-pos | 56 | `26c9dce566` | D | 30d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #55. |
| offline-pos | 57 | `349a1b41b0` | D | 20d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| project-standards | 8 | `1b9e739107` | D | 35d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 37 | `db7dbbb021` | D | 26d | FAILURE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 38 | `8537d9b9af` | D | 19d | FAILURE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 47 | `e0d2bceda8` |  | 17d | SUCCESS | UNKNOWN | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| projectflow-workspace-manager | 51 | `b2afeaa88b` |  | 17d | SUCCESS | UNKNOWN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| projectflow-workspace-manager | 53 | `63722f1f93` | D | 17d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 54 | `00a768c92b` | D | 16d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 58 | `34751aa6cd` | D | 13d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 66 | `b3a0692f23` |  | 12d | SUCCESS | UNKNOWN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| projectflow-workspace-manager | 71 | `ccdbe9e38e` |  | 12d | SUCCESS | UNKNOWN | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| projectflow-workspace-manager | 74 | `f6b0861820` | D | 11d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 82 | `653abdcda2` | D | 10d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 84 | `851c3d20d8` |  | 9d | SUCCESS | UNKNOWN | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| projectflow-workspace-manager | 85 | `8918c52c34` |  | 9d | SUCCESS | UNKNOWN | DESIGN/DRAFT ✔ | #83 owner: decide whether canary evidence belongs on main; if not, close #85/#87/#88 together citing #83 acceptance record |
| projectflow-workspace-manager | 87 | `4d548f2041` |  | 9d | SUCCESS | UNKNOWN | DESIGN/DRAFT ✔ | same as #85 |
| projectflow-workspace-manager | 88 | `129b171f43` |  | 9d | SUCCESS | UNKNOWN | DESIGN/DRAFT ✔ | same as #85; do not merge root-level canary files |
| projectflow-workspace-manager | 94 | `cb833344c4` |  | 9d | SUCCESS | UNKNOWN | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| projectflow-workspace-manager | 96 | `b28d8e73c7` | D | 9d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [99, 102, 107] |
| projectflow-workspace-manager | 98 | `06dfd385ab` | D | 8d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 99 | `707d96d20c` | D | 8d | NONE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [102, 107] |
| projectflow-workspace-manager | 101 | `0fc5005ae8` | D | 6d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 102 | `00d4b812a0` | D | 6d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #99. head contained in open PR(s) [107] |
| projectflow-workspace-manager | 105 | `3a363bc7ce` |  | 6d | SUCCESS | UNKNOWN | SUPERSEDED ✔ | keep until #108 merges; then close as integrated via #108 |
| projectflow-workspace-manager | 106 | `b2961d16d2` |  | 5d | SUCCESS | CLEAN | SUPERSEDED ✔ | keep until #108 merges; then close |
| projectflow-workspace-manager | 107 | `534ad5d005` | D | 5d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #102. |
| projectflow-workspace-manager | 108 | `b2961d16d2` |  | 5d | SUCCESS | UNKNOWN | NEEDS_FIX ✔ | rebase #108 (and TMCP #144) on current main, rerun local-ci/verify on exact head |
| projectflow-workspace-manager | 113 | `6dd449e0b0` |  | 4d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #47. |
| projectflow-workspace-manager | 116 | `1b9136e8c1` | D | 3d | FAILURE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 119 | `cdb57bc6d1` | D | 2d | FAILURE | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 120 | `8625404168` | D | 2d | FAILURE | UNSTABLE | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 123 | `151c07221d` |  | 2d | SUCCESS | UNKNOWN | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| projectflow-workspace-manager | 130 | `984f22e885` |  | 1d | SUCCESS | UNKNOWN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| projectflow-workspace-manager | 132 | `2402a00542` | D | 0d | SUCCESS | UNKNOWN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| projectflow-workspace-manager | 134 | `84f3e24bc8` |  | 0d | PENDING | BEHIND | ACTIVE_OWNER ✔ | leave to owner |
| projectflow-workspace-manager | 135 | `3c64dd23e2` | D | 0d | PENDING | BEHIND | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| property-intelligence-vn | 8 | `684c73fad1` |  | 56d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| property-intelligence-vn | 22 | `ebcc39e11d` |  | 54d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| property-intelligence-vn | 24 | `763f5265bc` |  | 46d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| property-intelligence-vn | 26 | `1e9f1fe111` | D | 44d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| property-intelligence-vn | 27 | `c97bd75ac9` | D | 42d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| quan-ly-xuong | 1 | `5c21a6e1b4` |  | 42d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| rag-business-web | 1 | `a09d42fabc` |  | 51d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| rag-business-web | 2 | `784a9a5acb` |  | 47d | NONE | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #1. head contained in open PR(s) [3, 4, 5] |
| rag-business-web | 3 | `26967e0d9d` |  | 47d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #2. |
| rag-business-web | 4 | `6342faa48c` | D | 45d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [3, 5] |
| rag-business-web | 5 | `c4488c17e6` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #4. |
| rag-engine | 1 | `ec99218dcb` |  | 51d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| rag-engine | 2 | `3834f6e2e0` |  | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #1. head contained in open PR(s) [3, 4, 5, 6, 7] |
| rag-engine | 3 | `4f440b321b` |  | 51d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #2. head contained in open PR(s) [4, 5, 6, 7, 9] |
| rag-engine | 4 | `c575f4cf00` |  | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #3. |
| rag-engine | 5 | `5c0f738537` |  | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #3. head contained in open PR(s) [6, 7, 9, 10, 11] |
| rag-engine | 6 | `ca292f45b8` |  | 50d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #5. |
| rag-engine | 7 | `0a8c4b11d4` |  | 47d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #5. head contained in open PR(s) [9, 10, 11, 15, 16] |
| rag-engine | 9 | `d32d1d5873` |  | 47d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #7. head contained in open PR(s) [10, 11, 15, 16, 17] |
| rag-engine | 10 | `9598346694` | D | 45d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [11, 15, 16, 17, 19] |
| rag-engine | 11 | `8ea616d12e` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #10. head contained in open PR(s) [15, 16, 17, 19, 23] |
| rag-engine | 15 | `04e67f1e90` | D | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #11. |
| rag-engine | 16 | `6d4491eadb` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #11. head contained in open PR(s) [17, 19, 23, 24, 25] |
| rag-engine | 17 | `a3282b111a` | D | 42d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #16. head contained in open PR(s) [19, 23, 24, 25, 26] |
| rag-engine | 19 | `6028e8715b` | D | 40d | NONE | DIRTY | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #23. |
| rag-engine | 20 | `30d92bc89a` |  | 39d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #3. |
| rag-engine | 22 | `107682fc7d` | D | 37d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #20. |
| rag-engine | 23 | `89c8bde7ef` |  | 35d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| rag-engine | 24 | `073785b0f3` |  | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #23. head contained in open PR(s) [25, 26, 27, 28, 29] |
| rag-engine | 25 | `c53e95f549` |  | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #24. head contained in open PR(s) [26, 27, 28, 29, 30] |
| rag-engine | 26 | `04e37ebab8` |  | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #25. head contained in open PR(s) [27, 28, 29, 30] |
| rag-engine | 27 | `94052ffc51` |  | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #26. head contained in open PR(s) [28, 29, 30] |
| rag-engine | 28 | `9c2bd1cc94` |  | 34d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #27. head contained in open PR(s) [29, 30] |
| rag-engine | 29 | `b28085ec06` | D | 33d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #28. head contained in open PR(s) [30] |
| rag-engine | 30 | `f525dfd6ba` | D | 33d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. |
| rag-engine | 31 | `6ec47eaf06` | D | 24d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #22. head contained in open PR(s) [33] |
| rag-engine | 33 | `46d6701f49` | D | 11d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #31. |
| rag-engine | 34 | `13d0aafce5` | D | 0d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #22. |
| routerflow | 29 | `b341445c65` |  | 38d | FAILURE | UNSTABLE | TRIAGE:NEEDS_FIX | failing checks on head |
| routerflow | 30 | `49ee753906` |  | 37d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. head contained in open PR(s) [32] |
| routerflow | 31 | `692e0f1086` |  | 37d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. head contained in open PR(s) [32] |
| routerflow | 32 | `f8ecc279bd` |  | 37d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #29. |
| routerflow | 33 | `e1fb054227` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| routerflow-landing | 1 | `23607aaa57` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 31 | `6789116d94` |  | 21d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| screen-remote | 36 | `154eb9bea6` |  | 21d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| screen-remote | 46 | `aa4f5c65fe` |  | 21d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| screen-remote | 48 | `ead598ccfd` | D | 20d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 49 | `1af2107b45` | D | 20d | NONE | CLEAN | ALREADY_INTEGRATED ✔ | private repo: details in local manifest |
| screen-remote | 50 | `adcd94514d` |  | 20d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| screen-remote | 63 | `959fd57679` | D | 20d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 64 | `ee2e67167a` | D | 20d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 75 | `8b6ece8e82` | D | 19d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 78 | `b41ad99e5c` |  | 19d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| screen-remote | 82 | `e945da0644` | D | 19d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 85 | `c14d2bbbb6` | D | 18d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| screen-remote | 87 | `ba4f7fa83b` | D | 8d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| so-tro | 58 | `9de0573da1` | D | 35d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| so-tro | 59 | `2af399fac0` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| so-tro | 60 | `4cfdae7f31` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [61] |
| so-tro | 61 | `fbf4bbea11` | D | 35d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #60. |
| so-tro-landing | 2 | `f339dbb1e9` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| startup-pixel | 105 | `9a28eecd6f` |  | 46d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| startup-pixel | 106 | `24053a212d` |  | 46d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #105. head contained in open PR(s) [107, 108, 110, 111, 112] |
| startup-pixel | 107 | `c9da53a96c` |  | 46d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #106. head contained in open PR(s) [108, 110, 111, 112, 113] |
| startup-pixel | 108 | `118377c54e` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #107. head contained in open PR(s) [110, 111, 112, 113, 114] |
| startup-pixel | 109 | `909ea56bf4` |  | 45d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| startup-pixel | 110 | `7de883b29b` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #108. head contained in open PR(s) [111, 112, 113, 114, 115] |
| startup-pixel | 111 | `4b1dfeb294` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #110. head contained in open PR(s) [112, 113, 114, 115, 116] |
| startup-pixel | 112 | `165cfe6a21` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #111. head contained in open PR(s) [113, 114, 115, 116, 117] |
| startup-pixel | 113 | `ed21923154` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #112. |
| startup-pixel | 114 | `cf3d0a0028` | D | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #112. head contained in open PR(s) [115, 116, 117, 119, 120] |
| startup-pixel | 115 | `8bb04813f0` | D | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #114. head contained in open PR(s) [116, 117, 119, 120, 121] |
| startup-pixel | 116 | `3c14bfb471` | D | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #115. head contained in open PR(s) [117, 119, 120, 121, 136] |
| startup-pixel | 117 | `769d7a0f58` | D | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #116. head contained in open PR(s) [119, 120, 121, 136, 137] |
| startup-pixel | 119 | `a148863742` | D | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #117. head contained in open PR(s) [120, 121, 136, 137, 138] |
| startup-pixel | 120 | `dc55414df9` |  | 45d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #119. head contained in open PR(s) [121, 136, 137, 138, 139] |
| startup-pixel | 121 | `4e993543c2` | D | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #120. head contained in open PR(s) [136, 137, 138, 139, 140] |
| startup-pixel | 136 | `de28637d87` | D | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #121. |
| startup-pixel | 137 | `7a2c995ccf` |  | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #121. head contained in open PR(s) [138, 139, 140, 142, 144] |
| startup-pixel | 138 | `f23dda4238` |  | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #137. head contained in open PR(s) [139, 140, 142, 144, 145] |
| startup-pixel | 139 | `6e8263ab07` | D | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #138. head contained in open PR(s) [140, 142, 144, 145, 146] |
| startup-pixel | 140 | `e63ae3da30` | D | 44d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #139. |
| startup-pixel | 142 | `3eda52be5b` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #140. head contained in open PR(s) [146, 150, 152, 153, 154] |
| startup-pixel | 144 | `1792a79c62` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #139. head contained in open PR(s) [147, 148, 150, 153, 154] |
| startup-pixel | 145 | `d0c893f808` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #139. head contained in open PR(s) [150, 153, 154] |
| startup-pixel | 146 | `7d5aced683` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #142. head contained in open PR(s) [150, 152, 153, 154, 155] |
| startup-pixel | 147 | `dc29a513e7` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #144. head contained in open PR(s) [148, 150, 153, 154] |
| startup-pixel | 148 | `2ed2aef438` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #147. head contained in open PR(s) [150, 153, 154] |
| startup-pixel | 150 | `f4adbe99bf` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #148. |
| startup-pixel | 151 | `30eded53c5` | D | 43d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #121. head contained in open PR(s) [153, 154] |
| startup-pixel | 152 | `ba966a56eb` | D | 42d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #146. |
| startup-pixel | 153 | `7cfb681cde` | D | 41d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| startup-pixel | 154 | `22f30ac4a1` | D | 41d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| startup-pixel | 155 | `0be6a0c095` | D | 41d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #146. head contained in open PR(s) [156] |
| startup-pixel | 156 | `1db9b75355` | D | 40d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #155. |
| terminal-mcp | 65 | `5a31280e5d` |  | 48d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 68 | `b7aabfea5d` |  | 48d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 69 | `50636a1ab1` |  | 48d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 72 | `a5c14dfef5` |  | 46d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 74 | `5963365bb9` |  | 46d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 75 | `882e1dcf47` |  | 46d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 76 | `767c78e30a` |  | 46d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 78 | `f670c9c9e8` | D | 43d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 79 | `0de5e99606` | D | 43d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 89 | `cb95c82712` | D | 41d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [108] |
| terminal-mcp | 90 | `a43d9e1706` |  | 41d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 91 | `59d8c94550` | D | 41d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 92 | `e99a7452d0` | D | 40d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 94 | `7467241f2b` |  | 40d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 95 | `df695ad7c2` | D | 40d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [98] |
| terminal-mcp | 97 | `53b3169f0e` | D | 40d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 98 | `9ea2cc176b` | D | 39d | NONE | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #95. |
| terminal-mcp | 99 | `5f078b6333` |  | 39d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 101 | `6eedb365d6` | D | 36d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 102 | `b88c914c51` |  | 35d | SUCCESS | DIRTY | NEEDS_FIX ✔ | owner: drop the confirm-contract part from #102 and rebase, or close #102 if #167 + main already cover idle cleanup |
| terminal-mcp | 103 | `8244ac338d` | D | 35d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 105 | `73c90f7023` |  | 34d | SUCCESS | CLEAN | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 107 | `b39d787c03` | D | 33d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. head contained in open PR(s) [122] |
| terminal-mcp | 108 | `fb689ca527` | D | 32d | FAILURE | UNSTABLE | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #89. |
| terminal-mcp | 110 | `7578f22ea8` | D | 26d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 111 | `dd05109a72` |  | 25d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 112 | `3db1072389` | D | 25d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 116 | `fa5ebe95d5` |  | 24d | NONE | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 120 | `a5cc2db09e` |  | 17d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 121 | `5947759817` | D | 16d | NONE | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 122 | `bad4760710` | D | 15d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #107. |
| terminal-mcp | 123 | `45b30cd4a9` |  | 12d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 124 | `5797c92e25` |  | 12d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 127 | `41ed981b0c` | D | 9d | NONE | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 132 | `173778cadf` |  | 9d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 134 | `aedc1bc2d4` |  | 8d | SUCCESS | CLEAN | ACTIVE_OWNER ✔ | release owner |
| terminal-mcp | 135 | `3f8595dddd` |  | 7d | SUCCESS | CLEAN | ACTIVE_OWNER ✔ | release owner |
| terminal-mcp | 136 | `a76dad35a8` |  | 7d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 137 | `9dbfe54d36` | D | 7d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #136. head contained in open PR(s) [140] |
| terminal-mcp | 139 | `71cff6f460` |  | 6d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 140 | `d4c69bad54` |  | 6d | SUCCESS | CLEAN | TRIAGE:BLOCKED_DEPENDENCY | stacked on open PR #137. |
| terminal-mcp | 141 | `1c31c0a2cf` |  | 6d | SUCCESS | CLEAN | READY ✔ | merge attempt was DENIED by this session's permission classifier (no workaround attempted). Approved route: admin runs `gh pr merge 141 -R h |
| terminal-mcp | 144 | `5153f7d0cb` |  | 5d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 145 | `226ff2c7ae` | D | 5d | SUCCESS | DIRTY | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 147 | `dcf5ebb4f2` |  | 5d | SUCCESS | DIRTY | ACTIVE_OWNER ✔ | release owner: close #147 as SUPERSEDED (successor = #157 + #135) or rebuild candidate on main |
| terminal-mcp | 154 | `a2830c767e` | D | 2d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 155 | `8b11a1ce46` |  | 2d | SUCCESS | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 156 | `a40b71a512` |  | 2d | SUCCESS | DIRTY | TRIAGE:NEEDS_FIX | conflicts with current default branch; rebase needed |
| terminal-mcp | 159 | `dffec7e9f0` |  | 1d | SUCCESS | CLEAN | ACTIVE_OWNER ✔ | leave to release owner |
| terminal-mcp | 161 | `6559306da3` |  | 1d | NONE | CLEAN | TRIAGE:REVIEW_CANDIDATE | non-draft, merges cleanly; needs exact-head gates + review |
| terminal-mcp | 162 | `27e24b4508` | D | 1d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| terminal-mcp | 163 | `a01ea4d42a` |  | 1d | SUCCESS | CLEAN | ACTIVE_OWNER ✔ | leave to P0 integration owner |
| terminal-mcp | 164 | `905a73db51` |  | 1d | SUCCESS | CLEAN | ACTIVE_OWNER ✔ | leave to P0 integration owner |
| terminal-mcp | 165 | `1bac1972a4` |  | 1d | SUCCESS | CLEAN | ACTIVE_OWNER ✔ | leave to P0 integration owner |
| terminal-mcp | 166 | `583436e3db` |  | 1d | NONE | CLEAN | ACTIVE_OWNER ✔ | leave to P0 integration owner |
| terminal-mcp | 167 | `785bcc6051` |  | 0d | NONE | CLEAN | NEEDS_FIX ✔ | obtain checks bound to exact head 785bcc6 (or confirm docs-only delta), independent review, then merge |
| terminal-mcp | 168 | `4d7604ebf4` | D | 0d | SUCCESS | CLEAN | TRIAGE:DESIGN_DRAFT | draft; owner intent needed. |
| zalo-group-hub | 74 | `e4af02d340` | D | 21d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 85 | `9aa37afa09` | D | 18d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 86 | `4280ded794` | D | 18d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 87 | `acf7fe3a3f` | D | 18d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 88 | `a2b98630da` | D | 18d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 89 | `c57ceaaf0f` | D | 18d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 90 | `d94f166e29` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 91 | `5c86d7b709` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 92 | `bae5989d9c` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 93 | `71a5c9c3ad` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 94 | `9e9e66ae94` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 95 | `6a7167b90e` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 96 | `84354f86de` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 97 | `1ed09abc3f` | D | 17d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 98 | `0189a032c6` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 99 | `be943eba4b` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 100 | `6c82b28280` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 101 | `6242e3b82d` | D | 16d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 102 | `93cc498cfe` | D | 16d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 103 | `8c370b5d67` | D | 16d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 104 | `ff5af12062` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 105 | `8a6af7a65b` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 106 | `01ade7e521` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 107 | `504ce8b99d` | D | 16d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 108 | `5c76cb3466` | D | 15d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 109 | `37f4c7a037` | D | 15d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 110 | `df0179c146` | D | 15d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 113 | `576dcbaedb` |  | 13d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 114 | `a2fd9e197d` |  | 13d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 115 | `21178d1c37` | D | 10d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 116 | `349a3b65bc` | D | 9d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 122 | `938deba729` | D | 7d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 123 | `bc02db373c` |  | 7d | FAILURE | UNSTABLE | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 124 | `266f303d26` |  | 7d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 125 | `5508b1dc0e` |  | 7d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 129 | `9be0330014` | D | 6d | NONE | DIRTY | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 132 | `c96f062360` | D | 6d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 135 | `45473e1885` | D | 6d | NONE | DIRTY | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 137 | `cad72e32ed` | D | 6d | NONE | DIRTY | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 145 | `0298116fb8` |  | 3d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 149 | `ee0a3c4f8f` |  | 3d | NONE | DIRTY | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 153 | `5974d9b0ee` |  | 2d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 155 | `8114d9d1ac` |  | 2d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 156 | `996c526eb8` |  | 2d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 163 | `98b73e9faf` | D | 1d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
| zalo-group-hub | 179 | `1bcedb09f0` |  | 0d | NONE | CLEAN | ACTIVE_OWNER | EXCLUSIVE owner TMCP dt_7d3135eedbd54499 (Dell); admin-approved closure of 82 PRs in progress by that owner; this audit makes NO ZGH mutatio |
