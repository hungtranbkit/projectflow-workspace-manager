"""UNICODE-001: the shared Home audit rule is delivered to Claude and Codex,
and the reference fixture proves the rule's regression + negative control.

GREEN = strict UTF-8 scanner; RED = the original printable-ASCII filter
(MESFlow ESP32 kiosk lesson, docs/HOME_UNICODE_AUDIT.md). Both pass their
own ASCII-only unit tests, which is exactly the trap the rule targets."""
import json
import shutil
import subprocess
import sys
import types
import unicodedata
from pathlib import Path

import pytest

from app.services import home_repo as hr
from scripts.build_agent_skills_plugin import read_catalog

ROOT = hr.ROOT
FIX = Path(__file__).parent / "fixtures/unicode_audit"
SKILL = ROOT / ".agents/skills/unicode-audit/SKILL.md"
LABEL = "( GHẾ CÓ TAY )"
QR = ("OP-2207 " + LABEL).encode("utf-8")


def load(variant: str) -> types.ModuleType:
    mod = types.ModuleType(f"scanner_{variant}")
    exec(compile((FIX / variant / "scanner.py.txt").read_text(encoding="utf-8"), f"{variant}/scanner.py", "exec"), mod.__dict__)
    return mod


@pytest.fixture
def green():
    return load("green")


# ------------------------------------------------------------- integration
def test_skill_is_in_home_bundle_catalog_lock_and_both_provider_paths():
    manifest = hr.load_manifest(ROOT)
    assert "unicode-audit" in manifest["skills"]
    assert ".agents/skills/unicode-audit/SKILL.md" in hr.read_lock(ROOT)["files"]
    assert hr.check_lock(ROOT)["fresh"]
    alias = ROOT / ".claude/skills/unicode-audit"
    assert alias.is_symlink() and (alias / "SKILL.md").resolve() == SKILL.resolve()
    _, sources = read_catalog()
    assert sources["unicode-audit"] == SKILL.read_text(encoding="utf-8")
    entry = next(e for e in json.loads((ROOT / "config/agent_skills_registry.json").read_text())["skills"]
                 if e["id"] == "unicode-audit")
    assert set(entry["providers"]) == {"codex", "claude-code"}


def test_skill_carries_the_contract():
    text = SKILL.read_text(encoding="utf-8")
    for needle in ("UNICODE-001", "docs/HOME_UNICODE_AUDIT.md", "PASS, FAIL, NOT RUN", "release blocker",
                   "NFC", "NFD", "exact bytes", "negative control", "chunk boundaries", "Đ/đ",
                   "Repository contracts win", "not a permission grant"):
        assert needle in text, needle


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_rendered_home_context_delivers_rule_to_both_providers(provider, monkeypatch):
    monkeypatch.setenv("PROJECTFLOW_HOME_REPOS_LOCAL", "/nonexistent/overlay.json")
    ctx = hr.compose_context(ROOT, provider)
    text = hr.render_context(ctx)
    assert "unicode-audit" in text and "UNICODE-001" in text and "release blocker" in text
    assert "home/AGENTS.base.md" not in text  # base is inlined, not just referenced
    # render_context truncates the base at 4000 chars: rule 8 must survive whole.
    base = (ROOT / "home/AGENTS.base.md").read_text(encoding="utf-8")
    assert len(base) < 4000 and base.strip().endswith("`docs/HOME_UNICODE_AUDIT.md`.")


def test_rule_grants_nothing():
    for rel in hr.load_manifest(ROOT)["policies"]:
        assert json.loads((ROOT / rel).read_text())["grants"] == []


def test_lesson_doc_is_referenced_and_marked_integrated():
    doc = (ROOT / "docs/HOME_UNICODE_AUDIT.md").read_text(encoding="utf-8")
    assert "unicode-audit" in doc and "1.1.0" in doc


# ----------------------------------------------- reference fixture (GREEN)
def test_green_round_trip_preserves_exact_utf8(green):
    asm = green.LineAssembler()
    # split inside the 3-byte sequence for "Ế" (E1 BA BE) and the 2-byte "Ó"
    cut1, cut2 = QR.index("Ế".encode()) + 1, QR.index("Ó".encode()) + 1
    out = asm.feed(QR[:cut1]) + asm.feed(QR[cut1:cut2]) + asm.feed(QR[cut2:] + b"\r\n")
    assert out == [QR]
    payload = green.decode_payload(out[0])
    assert payload.endswith(LABEL) and payload.encode("utf-8") == QR
    body = green.operation_request(payload)
    assert json.loads(body.decode("utf-8"))["qr"] == payload and LABEL.encode() in body
    assert green.lookup(payload, {payload: "op-2207"}) == "op-2207"


def test_green_opaque_id_is_exact_bytes_but_human_label_is_nfc(green):
    nfd = unicodedata.normalize("NFD", "OP-2207 " + LABEL)
    assert nfd != "OP-2207 " + LABEL
    # opaque: an NFD-encoded scan must NOT silently match the NFC key
    assert green.lookup(nfd, {"OP-2207 " + LABEL: "op-2207"}) is None
    # human text: display/search policy composes to NFC (Đ/đ, stacked marks)
    for word in ("Đường", "đồng", "Nguyễn Thị Ánh", "Phước"):
        assert green.display_label(unicodedata.normalize("NFD", word)) == unicodedata.normalize("NFC", word)


@pytest.mark.parametrize("bad", [b"\xff\xfe", "Ế".encode()[:2], b"\xc0\xaf", b"OP\x00-1", b"   "])
def test_green_rejects_malformed_or_control_input(green, bad):
    with pytest.raises(green.ScanError):
        green.decode_payload(bad)


def _has_mojibake(text: str) -> bool:
    """UTF-8 bytes mis-decoded as Latin-1/CP1252 leave these lead-byte artefacts."""
    return any(m in text for m in ("Ã", "Ä", "áº", "á»", "Æ", "\ufffd"))


def test_green_non_bmp_preserved_and_mojibake_never_matches(green):
    emoji = "OP-9 📦".encode("utf-8")
    assert green.decode_payload(emoji) == "OP-9 📦"
    good = green.decode_payload(QR)
    assert good.encode("utf-8") == QR and not _has_mojibake(good)  # single decode, exact bytes
    table = {good: "op-2207"}
    # An upstream boundary that double-encodes (UTF-8 bytes read as CP1252, re-encoded
    # as UTF-8) yields valid UTF-8 mojibake. The scanner keeps opaque bytes exactly
    # (no guessing/repair), so the corruption surfaces as a lookup miss, never a
    # silent match, and the mojibake is detectable in the decoded payload.
    double = QR.decode("cp1252").encode("utf-8")  # "GHẾ CÓ" -> "GHáº¾ CÃ“"
    seen = green.decode_payload(double)
    assert seen.encode("utf-8") == double and _has_mojibake(seen)
    assert green.lookup(seen, table) is None
    # an upstream lossy decode (U+FFFD) is likewise preserved, detected and never matches
    lossy = QR.replace("Ế".encode(), "\ufffd".encode())
    seen = green.decode_payload(lossy)
    assert seen.encode("utf-8") == lossy and _has_mojibake(seen) and green.lookup(seen, table) is None


def test_green_oversize_scan_dropped_by_bytes_not_code_points(green):
    asm = green.LineAssembler()
    assert asm.feed(("Ế" * 90).encode() + b"\n") == [] and asm.rejected == 1  # 90 cp = 270 B > 256
    assert asm.feed(("Ế" * 85).encode() + b"\n") == [("Ế" * 85).encode()]  # 255 B fits
    # overflow across chunks: the tail of an oversized scan is never emitted
    big = ("Ế" * 100).encode()
    assert asm.feed(big[:200]) == [] and asm.feed(big[200:]) == []
    assert asm.feed(b"\r\n" + QR + b"\n") == [QR] and asm.rejected == 2
    # a full 256-byte scan whose CRLF is split across chunks is accepted
    full = ("Ế" * 85).encode() + b"A"
    assert len(full) == 256 and asm.feed(full + b"\r") == [] and asm.feed(b"\n") == [full]


# ------------------------------------- negative control (RED must FAIL)
def test_red_ascii_filter_reproduces_production_corruption():
    red = load("red")
    payload = red.decode_payload(QR)
    assert payload == "OP-2207 ( GH C TAY )"  # the 2026-11-30 production 404 payload
    assert red.lookup(payload, {"OP-2207 " + LABEL: "op-2207"}) is None
    # malformed bytes are silently accepted instead of rejected
    assert red.decode_payload(b"OP\xff-1") == "OP-1"


def test_regression_suite_detects_reverting_to_ascii_filter():
    """Run the GREEN contract checks against RED; they must fail."""
    red = load("red")
    with pytest.raises(AssertionError):
        test_green_round_trip_preserves_exact_utf8(red)
    with pytest.raises(pytest.fail.Exception):
        test_green_rejects_malformed_or_control_input(red, b"OP\xff-1")


def _run_fixture_suite(tmp_path, code_variant: str, tests_variant: str) -> subprocess.CompletedProcess:
    d = tmp_path / f"{code_variant}-{tests_variant}"
    d.mkdir()
    shutil.copyfile(FIX / code_variant / "scanner.py.txt", d / "scanner.py")
    shutil.copyfile(FIX / tests_variant / "test_scanner.py.txt", d / "test_scanner.py")
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts=",
                           "--rootdir", str(d), str(d)], capture_output=True, text=True, cwd=d, timeout=120)


def test_fixture_suites_green_passes_and_red_ascii_suite_is_blind(tmp_path):
    assert _run_fixture_suite(tmp_path, "green", "green").returncode == 0
    # the trap: RED code passes its own ASCII-only tests
    assert _run_fixture_suite(tmp_path, "red", "red").returncode == 0
    # negative control: the GREEN regression suite fails on the ASCII filter
    res = _run_fixture_suite(tmp_path, "red", "green")
    assert res.returncode == 1 and "GH C TAY" in res.stdout
