#!/usr/bin/env python3
"""Active Supervisor CLI: the only writer of the supervisor ledger.

  ingest  --file events.jsonl | -          store events + event-triggered checks
  harness --harness-db harness-mvp.db      replay the existing Harness ledger (read-only)
  git --repo PATH --range A..B --task T    derive COMMIT events from the repository itself
  tick                                     time-based checks (stall/input/approval)
  decide  --alert N --decision D --confirm <key prefix> --by <owner>
  dispatch                                 ACTIVE only; no guarded dispatcher is wired
                                           in this build, so it reports NOT_DISPATCHED
  alerts | packet | audit                  read-only JSON (packet = ChatGPT/owner review)

Mode comes from PROJECTFLOW_ACTIVE_SUPERVISOR (off|shadow|active, default
off). With the flag off every write command exits 0 with status DISABLED and
touches nothing.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import active_supervisor as sv  # noqa: E402

DEFAULT_DB = Path(os.getenv("PROJECTFLOW_SUPERVISOR_DB") or
                  Path.home() / ".local/state/projectflow-workspace-manager/supervisor/ledger.sqlite3")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def _events(path: str):
    stream = sys.stdin if path == "-" else open(path, encoding="utf-8")
    with stream:
        for n, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                yield {"_invalid_line": n}


def main(argv=None, *, dispatcher=None, lookup=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest"); p.add_argument("--file", required=True)
    # The channel this feed is bound to; every event's `source` must equal it.
    # "harness" is reserved for the read-only `harness` adapter command.
    p.add_argument("--source", required=True, choices=sorted(set(sv.SOURCE_KINDS) - sv.DERIVED_CHANNELS))
    p = sub.add_parser("harness"); p.add_argument("--harness-db", required=True)
    # Commits are only ever derived from the repository itself.
    p = sub.add_parser("git"); p.add_argument("--repo", required=True); p.add_argument("--range", required=True)
    p.add_argument("--task", required=True)
    sub.add_parser("tick")
    p = sub.add_parser("decide")
    p.add_argument("--alert", type=int, required=True); p.add_argument("--decision", required=True)
    p.add_argument("--confirm", required=True); p.add_argument("--by", required=True); p.add_argument("--note", default="")
    sub.add_parser("dispatch")
    p = sub.add_parser("alerts"); p.add_argument("--task"); p.add_argument("--all", action="store_true")
    p = sub.add_parser("packet"); p.add_argument("--task")
    p = sub.add_parser("audit"); p.add_argument("--task")
    a = ap.parse_args(argv)

    try:
        mode = sv.mode_from_env()
    except sv.SupervisorError as exc:
        _print({"ok": False, "code": exc.code}); return 2
    writes = a.cmd in ("ingest", "harness", "git", "tick", "decide", "dispatch")
    if writes and mode == "OFF":
        _print({"ok": True, "status": "DISABLED", "flag": sv.FLAG}); return 0
    db = Path(a.db)
    if not writes and not db.is_file():
        _print({"ok": False, "code": "NO_LEDGER"}); return 1
    ledger = sv.Ledger(db).init() if writes else sv.Ledger(db)
    try:
        if a.cmd == "ingest":
            results = [ledger.ingest(e, mode=mode, channel=a.source) for e in _events(a.file)]
            _print({"ok": True, "mode": mode, "results": results})
        elif a.cmd == "harness":
            results = [ledger.ingest(e, mode=mode, channel="harness") for e in sv.harness_events(a.harness_db)]
            _print({"ok": True, "mode": mode, "stored": sum(r["status"] == "STORED" for r in results),
                    "duplicates": sum(r["status"] == "DUPLICATE" for r in results),
                    "alerts": [x for r in results for x in r["alerts"]]})
        elif a.cmd == "git":
            results = [ledger.ingest(e, mode=mode, channel="git") for e in sv.git_commit_events(a.repo, a.range, a.task)]
            _print({"ok": True, "mode": mode, "stored": sum(r["status"] == "STORED" for r in results),
                     "duplicates": sum(r["status"] == "DUPLICATE" for r in results),
                     "alerts": [x for r in results for x in r["alerts"]]})
        elif a.cmd == "tick":
            _print({"ok": True, "mode": mode, "alerts": ledger.tick(mode=mode)})
        elif a.cmd == "decide":
            _print({"ok": True, **ledger.decide(a.alert, decision=a.decision, by=a.by, confirm=a.confirm, note=a.note,
                                                os_user=getpass.getuser())})
        elif a.cmd == "dispatch":
            _print({"ok": True, "mode": mode, "results": ledger.dispatch_corrections(mode=mode, dispatcher=dispatcher, lookup=lookup)})
        elif a.cmd == "alerts":
            _print({"ok": True, "alerts": ledger.alerts(task_id=a.task, include_closed=a.all)})
        elif a.cmd == "packet":
            _print(ledger.review_packet(task_id=a.task))
        elif a.cmd == "audit":
            _print({"ok": True, "audit": ledger.audit(task_id=a.task)})
    except sv.SupervisorError as exc:
        _print({"ok": False, "code": exc.code, "message": str(exc)}); return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
