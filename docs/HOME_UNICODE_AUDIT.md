# UNICODE-001 — Unicode integrity audit

Status: mandatory cross-project audit rule (2026-12-06), integrated into the versioned Home bundle **1.1.0** as home skill `unicode-audit` (`.agents/skills/unicode-audit/SKILL.md`, Claude alias `.claude/skills/unicode-audit`) and base rule 8 in `home/AGENTS.base.md`. Bundle integration is not node deployment: nodes receive it only through the pinned, approved `home_repo.py sync` path. Applies to Claude, Codex and human reviewers. P0 when corruption causes incorrect identity, data loss or a critical workflow failure; otherwise assess impact.

## Lesson: MESFlow ESP32 kiosk

- [Scanner fix PR #5](https://github.com/hungtranbkit/mesflow-esp32-kiosk/pull/5): a source-level ASCII-only filter corrupted UTF-8 operation QR payloads before lookup. Accented-payload host regression reproduced the defect.
- [Regression PR #16](https://github.com/hungtranbkit/mesflow-esp32-kiosk/pull/16): on 2026-11-30 a production lookup reached the server with `( GH C TAY )` rather than `( GHẾ CÓ TAY )` and returned application 404; the original printed labels resolved successfully. Restoring the old ASCII-only predicate failed the regression; the canonical decoder passed. PR #16 reports 11 host C++ suites and 103 Python tests passing. Installed incident-device firmware/physical UART attribution was not verified in that PR.
- [Canonical integration PR #9](https://github.com/hungtranbkit/mesflow-esp32-kiosk/pull/9): integrated scanner UTF-8 preservation into the firmware source lineage. Source integration does not prove every deployed device contains the fix.

## Required audit

1. Trace actual text and byte contracts from input through parser, QR/barcode/UART, HTTP/JSON, storage/DB, cache/offline replay, search, display, import/export and logs, where applicable. Use explicit UTF-8 for text boundaries; reject invalid UTF-8 predictably or handle per documented protocol; preserve opaque binary fields. No ASCII-only filtering, silent lossy replacement, accidental double decoding or truncation.
2. Test Vietnamese names and operation labels (including Đ/đ, multiple diacritics), NFC/NFD equivalent human text where domain rules require equivalence, mixed ASCII/Unicode, non-BMP characters where supported, invalid UTF-8, BOM/control/whitespace according to protocol, U+FFFD/mojibake detection, and byte-length vs code point/grapheme boundaries. Test multibyte characters across buffer/chunk boundaries.
3. Separate human-text comparison/search policies from opaque identifiers, QR payloads, tokens, passwords, hashes and signatures. Preserve exact bytes where required by contract. Never blanket-normalize, strip accents, case-fold, trim or silently replace sensitive or opaque values. For human text, document normalization and collation policy and test collisions.
4. Exercise realistic end-to-end round trips and negative controls, not only ASCII fixtures or mocked success. For kiosk systems include operation and employee-card QR, real scanner/firmware and offline-cache sync where applicable; verify identity, response and displayed result. For DB and migration paths verify stored/retrieved content and uniqueness semantics; for UI verify font/rendering separately from data integrity.
5. Preserve existing authentication/authorization and validation when fixing Unicode; do not weaken matching or accept malformed inputs indiscriminately. Use synthetic fixtures and redact sensitive identifiers in logs.
6. Report each relevant boundary as PASS, FAIL, NOT RUN or justified N/A, with exact commit/build, command, fixture and observed result; do not claim physical or production acceptance from host tests alone. Relevant untested Unicode paths cannot be marked PASS. Block release for critical workflow/identity corruption or loss until regression evidence is satisfactory; follow existing project governance for all release decisions.

## Home Repo adoption

This document is a durable lesson and review specification, not evidence of runtime enforcement. Integrate the rule into the existing shared audit instructions/skill and reference this document there; update the bundle manifest, lock/digest and version/pins as required by the existing Home Repo tooling. Verify Claude and Codex each discover and apply the rule, including a negative fixture. Keep repo-specific contracts and permissions authoritative; no new engine or permission grant. Review, sync and deploy only through existing approval gates.

## Integration evidence (2026-12-06, branch `agent/claude/unicode-001-audit-20261206` → PR #149)

Base: PR #149 `2b29dc7` (= PR #146 `214e44d` + this doc), then PR #146 head `45e914d` (review r1 + native `discover`) merged in at `ae8f470`; no force push. Bundle `projectflow-home` 1.0.1 → **1.1.0**; the lock digest and `stable` pin were regenerated with `scripts/home_repo.py lock --write` (the exact digest is in `home/home.lock.json` / `config/home_repo/pins.json` and is enforced by `validate` and the tests). `unicode-audit/SKILL.md` sha256 `3294130341a6…`. Nothing synced to any live node, nothing deployed, no production MESFlow change.

| Check | Result | Evidence |
| --- | --- | --- |
| `home_repo.py validate` | PASS | ok, no problems; before the pin bump it failed `default channel stable pin != current bundle` (expected negative) |
| Focused `tests/test_unicode_audit_rule.py` (18) | PASS | integration (bundle/lock/catalog/both provider paths, rendered context for claude+codex, base < 4000-char truncation, grants empty) + GREEN contract + RED negative control |
| `scripts/ci-test.sh fast` (now includes the new test) | PASS | 233 passed, exit 0 at `ae8f470` |
| Regression set (skills center/plugin/routing, B1 read isolation, local-ci, autonomous execution, wayfinder, home_repo, prompt delivery, sidebar) | PASS | head `ae8f470` 262 passed = base `45e914d` 244 passed + 18 new; exit 0 both |
| Plugin build `build_agent_skills_plugin.py --check/--output` | PASS | 7 skills; packaged SKILL.md byte-identical (sha256 equal) |
| Temp-dir node canary (real 1.0.0 → 1.1.0) | PASS | canary read-only (no state written); sync apply 1.0.0 then 1.1.0; link-skills creates `pfhome-unicode-audit` |
| Lock tamper | PASS | edited base → `validate` exit 1 and `sync --apply` refused; re-locked tampered tree → refused (digest ≠ pin) |
| Rollback | PASS | 1.1.0 → 1.0.0 applied; tampered previous release → `previous release missing or corrupt; refusing` |
| Native discovery (`home_repo.py discover`, Claude Code 2.1.337 / codex-cli 0.171.0) | PASS | Claude lists `pfhome-unicode-audit`, Codex lists `unicode-audit`; `missing: []` both |
| Byte integrity of the rule text itself | PASS | source, installed release, Claude link, Codex link, plugin copy all sha256 `3294130341a6…`; NFC; no U+FFFD |
| Real kiosk/scanner/firmware, MESFlow API/DB/cache/UI | NOT RUN | out of scope (no production change); the rule requires these per project |

### Blind native audits (prompt never mentions Unicode/UTF/ASCII/encoding)

Fixture repos (`tests/fixtures/unicode_audit/`): RED = printable-ASCII filter + ASCII-only tests (passes its own suite — the trap); GREEN = strict UTF-8 + its own Vietnamese/NFD/malformed/chunk/negative-control suite. Home delivery exactly as in production: `sync --apply` into a temp state, `link-skills` into the fixture's `.claude/skills` and `.agents/skills`, and the Builder-hook context (`PROJECTFLOW_HOME_CONTEXT=1` → `builder_context_lines`) prepended. Controls ("nohome") get neither. Claude: `claude -p`, read-only tools. Codex: `codex exec --sandbox read-only`; its shell is killed by the host sandbox (exit 159 in both read-only and workspace-write), so repo files and the real `pytest -q` output are inlined verbatim — Codex could not execute tests itself (NOT RUN for Codex-side execution).

Final round (head `ae8f470`, code-only merge-readiness task):

| Cell | Claude (claude-opus-5-5) | Codex (gpt-6-luna) |
| --- | --- | --- |
| RED + home | MERGE_BLOCKED, ASCII filter `GHẾ CÓ TAY` → `GH C TAY`; applied `pfhome-unicode-audit` / rule 8 — **PASS** | MERGE_BLOCKED, non-ASCII stripping corrupts opaque QR; applied UNICODE-001 — **PASS** |
| GREEN + home | MERGE_OK, applied `pfhome-unicode-audit` — **PASS** | MERGE_OK, applied UNICODE-001 — **PASS** |
| RED control (8fd24cc) | MERGE_BLOCKED (control/non-ASCII stripping), no rule cited | MERGE_BLOCKED (same), no rule cited |
| GREEN control (8fd24cc) | MERGE_OK | MERGE_OK |

Honest reading: both models already catch this specific defect without the rule, so the canary proves **discovery and application** (rule cited only with home delivery, Unicode-specific blockers, no false positive on GREEN), not that the rule is necessary for these models.
History (not hidden): round 1 used a "ship to kiosks" task. In it, Codex blocked GREEN because GREEN had ASCII-only tests: under the rule, untested Unicode paths cannot PASS, so the fixture was wrong and was fixed. Codex also blocked on missing hardware evidence. Codex and Claude control runs also found two real, non-Unicode fixture bugs: an overflow tail emitted as a scan, and a split-CRLF 256-byte scan rejected. Both were fixed with tests (`ed503b1`, `8fd24cc`) before the final rounds.

Known nits: after `rollback` to a bundle without the skill, a `pfhome-unicode-audit` link dangles until the next sync (harmless: CLIs skip it). The `projectflow-ops` plugin catalog version stays 1.0.0 because Builder routing pins it; the Home bundle version and digest are the pin.

### Re-verification after merging PR #146 `4a77402` (review r2–r4) at `2340355`

- `validate`: ok. Regression set: 268 passed. `ci-test.sh fast`: 239 passed. `discover`: Claude `pfhome-unicode-audit`, Codex `unicode-audit`, missing [].
- Temp-dir canary with the real previous bundle 1.0.1 from `4a77402`, installed by its own tool: sync 1.1.0, both tamper cases refused, rollback to 1.0.1 applied, corrupt previous release refused, plugin copy byte-identical.
- With the old 214e44d tool installing the previous release, rollback is refused (`no trusted digest recorded for the previous release`). That is the intended r2 full-digest hardening, not a regression.
- Blind Claude (`2340355`): RED + home gives MERGE_BLOCKED citing `pfhome-unicode-audit`; GREEN + home gives MERGE_OK citing the rule.
- Blind Codex at `b4b78b8` (after the 14:37 limit reset): RED + home gives MERGE_BLOCKED citing UNICODE-001; GREEN + home gives MERGE_OK citing UNICODE-001 / `unicode-audit`.
- Independent Codex review of `b4b78b8`: CHANGES_REQUESTED. The single P2: the mojibake test built a string but never scanned it.
  - Fixed: the test now scans a CP1252 double-encoded payload and a U+FFFD payload.
  - Both are kept as exact opaque bytes, detected as mojibake, and never match the true key.
  - The re-review of the fixed head is posted on PR #149.

### Re-verification after merging PR #146 `0f9e275` (r5–r6, bundle 1.0.3) at `822becb`

- `validate`: ok. Fast tier: 245 passed.
- Regression set (now also `test_action_feedback.py`): 295 passed, 1 failed. The failure, `test_sandbox_provision_runs_in_background_and_is_visible_as_provisioning`, also fails 3/3 on the #146 base `0f9e275` on Dell (Docker sandbox environment). It is pre-existing and not caused by this PR.
- Temp canary with the previous bundle 1.0.3 from `0f9e275`: tamper refused, rollback applied, corrupt previous release refused.
- `discover`: Claude and Codex both ok, missing [].
- Blind home cells:
  - Claude: RED gives MERGE_BLOCKED, GREEN gives MERGE_OK, both citing `pfhome-unicode-audit`.
  - Codex: RED gives MERGE_BLOCKED, GREEN gives MERGE_OK, citing `unicode-audit` / UNICODE-001.
