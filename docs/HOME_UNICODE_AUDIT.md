# UNICODE-001 — Unicode integrity audit

Status: proposed mandatory cross-project audit rule (2026-12-06); integrate into the versioned Home Repo audit instructions before declaring the rule active. Applies to Claude, Codex and human reviewers. P0 when corruption causes incorrect identity, data loss or a critical workflow failure; otherwise assess impact.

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
