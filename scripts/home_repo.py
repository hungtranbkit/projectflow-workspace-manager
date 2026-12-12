#!/usr/bin/env python3
"""ProjectFlow Home Repo CLI (docs/HOME_REPO_PATTERN.md).

  lock [--write]                    check (or regenerate) home/home.lock.json
  validate                          manifest + lock + pins + registry/governance
  context REPO_PATH --provider P    task context for claude|codex [--json] [--memory]
  canary [--node N]                 read-only node sync preview (writes nothing)
  sync [--node N|--channel C] [--apply]   install pinned bundle, switch current
  rollback [--apply]                switch current back to the previous release
  link-skills --provider-home DIR [--apply]  pfhome-<id> symlinks via current
  discover --provider P --provider-home DIR  which home skills the real CLI loads (read-only)
  checkpoint FILE|-                 write a handoff checkpoint (+ Memanto if enabled)
  status                            read-only dashboard view as JSON

Writes happen only with --apply (sync/rollback/link-skills) or `checkpoint`/`lock --write`.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import home_repo as hr  # noqa: E402


def _out(data, code: int = 0) -> int:
    print(json.dumps(data, indent=1, sort_keys=True, default=str))
    return code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="home_repo")
    ap.add_argument("--root", type=Path, default=hr.ROOT, help="trusted ProjectFlow checkout (bundle source)")
    ap.add_argument("--state-dir", type=Path, default=None, help="node state (default ~/.local/share/projectflow-home)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lock"); p.add_argument("--write", action="store_true")
    sub.add_parser("validate")
    p = sub.add_parser("context"); p.add_argument("repo_path", type=Path)
    p.add_argument("--provider", choices=hr.PROVIDERS, required=True); p.add_argument("--repo-id")
    p.add_argument("--json", action="store_true"); p.add_argument("--memory", action="store_true")
    p = sub.add_parser("canary"); p.add_argument("--node")
    p = sub.add_parser("sync"); p.add_argument("--node"); p.add_argument("--channel"); p.add_argument("--apply", action="store_true")
    p = sub.add_parser("rollback"); p.add_argument("--apply", action="store_true")
    p = sub.add_parser("link-skills"); p.add_argument("--provider-home", type=Path, required=True)
    p.add_argument("--apply", action="store_true")
    p = sub.add_parser("discover"); p.add_argument("--provider", choices=hr.PROVIDERS, required=True)
    p.add_argument("--provider-home", type=Path, required=True)
    p = sub.add_parser("checkpoint"); p.add_argument("file")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    state = a.state_dir or hr.default_state_dir()
    try:
        if a.cmd == "lock":
            if a.write:
                lock = hr.write_lock(root)
                return _out({"written": hr.LOCK, "version": lock["version"], "bundle_sha256": lock["bundle_sha256"]})
            res = hr.check_lock(root)
            return _out(res, 0 if res["fresh"] else 1)
        if a.cmd == "validate":
            lock = hr.check_lock(root)
            problems = ([] if lock["fresh"] else ["lock stale: " + ",".join(lock.get("drift", [])[:5])])
            problems += hr.check_registry_against_governance(root)
            pins = hr.load_pins(root)
            for name, pin in pins["channels"].items():
                if name == pins.get("default_channel", "stable") and pin["bundle_sha256"] != lock.get("bundle_sha256"):
                    problems.append(f"default channel {name} pin != current bundle (bump pins.json)")
            hr.load_registry(root)  # includes local overlay validation when present
            return _out({"ok": not problems, "problems": problems, "version": lock.get("version"),
                         "bundle_sha256": lock.get("bundle_sha256")}, 0 if not problems else 1)
        if a.cmd == "context":
            memory = None
            if a.memory:
                mirror = hr.MemantoMirror.from_env()
                memory = mirror.brief(a.repo_id or a.repo_path.resolve().name) if mirror else {"status": "disabled"}
            ctx = hr.compose_context(a.repo_path, a.provider, root=root, repo_id=a.repo_id, memory=memory)
            if a.json:
                return _out(ctx)
            print(hr.render_context(ctx, root=root))
            return 0
        if a.cmd == "canary":
            res = hr.canary(root, state, a.node)
            return _out(res, 0 if res["ok"] else 1)
        if a.cmd == "sync":
            pin = hr.pin_for(root, a.node or socket.gethostname(), a.channel)
            res = hr.install(root, state, pin, apply=a.apply)
            return _out(res, 0 if res["ok"] else 1)
        if a.cmd == "rollback":
            res = hr.rollback(state, apply=a.apply)
            return _out(res, 1 if res.get("problem") else 0)
        if a.cmd == "link-skills":
            res = hr.link_skills(state, a.provider_home.expanduser(), apply=a.apply)
            return _out(res, 1 if res.get("problem") or res.get("conflicts") else 0)
        if a.cmd == "discover":
            res = hr.native_discovery(a.provider, a.provider_home.expanduser(), state_dir=state)
            return _out(res, 0 if res["ok"] else 1)
        if a.cmd == "checkpoint":
            raw = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
            try:
                mirror = hr.MemantoMirror.from_env()
            except Exception as exc:  # noqa: BLE001 - never lose the local checkpoint to mirror setup
                mirror = hr.FailedMirror(f"mirror setup failed: {type(exc).__name__}")
            res = hr.write_checkpoint(json.loads(raw), state, mirror=mirror)
            return _out(res)
        if a.cmd == "status":
            return _out(hr.status_view(root, state))
    except (hr.HomeRepoError, OSError, ValueError) as exc:
        return _out({"ok": False, "error": str(exc)}, 2)
    return 2


if __name__ == "__main__":
    sys.exit(main())
