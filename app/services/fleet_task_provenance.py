"""Read canonical Terminal MCP receipts for the private Steward only."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path


def supervised_receipt(path, task_id):
    if re.fullmatch(r"dt_[0-9a-f]{16}", task_id) is None:
        return {"source": "invalid_task_id"}
    if not path:
        return {"source": "source_unavailable", "reason": "controller_receipt_source_not_configured"}

    try:
        database = Path(path).resolve(strict=True)
        if not database.is_file():
            return {"source": "source_unavailable", "reason": "controller_receipt_source_unreadable"}
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM direct_tasks WHERE task_id = ? LIMIT 1", (task_id,)
            ).fetchone()
        if row is None:
            return {"source": "unlinked"}
        data = dict(row)
        steps = json.loads(data["steps"])
        objective = steps[0] if isinstance(steps, list) and steps and isinstance(steps[0], str) else None
    except (OSError, sqlite3.Error, KeyError, ValueError, TypeError):
        return {"source": "source_unavailable", "reason": "controller_receipt_source_unreadable"}

    return {
        "source": "terminal_mcp_supervised_receipt",
        "task_id": task_id,
        "title": data.get("title"),
        "objective": objective,
        "requester": data.get("verified_requester"),
        "dispatcher": data.get("dispatch_service"),
        "channel": data.get("dispatch_channel"),
        "assigned_at": data.get("created_at"),
        "submitted_at": data.get("submit_confirmed_at"),
        "execution_accepted_at": data.get("accepted_at"),
        "session_instance_recorded": bool(data.get("session_instance")),
        "state": data.get("state"),
        "receipt": data.get("receipt"),
        "completed_at": data.get("completed_at"),
        "current_source": "source_unavailable",
    }
