"""Fail-closed tests for the opt-in Terminal MCP public runtime probe."""
import json
from datetime import datetime, timedelta, timezone
import sqlite3

from terminal_proof import TerminalProofMonitor, read_explicit_task_label


def test_live_output_must_change_to_verify_running():
    clock = [100.0]
    output = ["reading"]
    def read(node, name):
        return {"state": "RUNNING", "exists": True, "allowed": True,
                "last_output": output[0]}
    monitor = TerminalProofMonitor(read, interval=1, clock=lambda: clock[0],
                                   task_reader=lambda *args: None)
    rows = [{"node_id": "hp-linux", "session_name": "projectflow-observability-01"}]
    now = datetime(2026, 11, 21, 10, 0, tzinfo=timezone.utc)
    assert monitor.snapshot(rows, now=now)[("hp-linux", "projectflow-observability-01")]["state"] == "BUSY_UNVERIFIED"
    clock[0] += 2
    output[0] = "reading\nwriting"
    current = monitor.snapshot(rows, now=now + timedelta(seconds=2))
    info = current[("hp-linux", "projectflow-observability-01")]
    assert info["state"] == "RUNNING_VERIFIED"
    assert info["evidence"] == "terminal_output_delta"
    assert "last_output" not in json.dumps(list(current.values()))
    clock[0] += 50
    assert monitor.snapshot(rows, now=now + timedelta(seconds=60))[("hp-linux", "projectflow-observability-01")]["state"] == "BUSY_UNVERIFIED"


def test_stale_output_and_idle_are_not_running():
    value = {"state": "RUNNING", "exists": True, "allowed": True, "last_output": "unchanged"}
    clock = [0.]
    def read(*args):
        return value.copy()
    monitor = TerminalProofMonitor(read, interval=1, clock=lambda: clock[0],
                                   task_reader=lambda *args: None)
    row = [{"node_id": "hp-linux", "session_name": "projectflow-agent-1"}]
    now = datetime(2026,11,21,10,tzinfo=timezone.utc)
    assert monitor.snapshot(row, now=now)[("hp-linux", "projectflow-agent-1")]["state"] == "BUSY_UNVERIFIED"
    clock[0] += 2
    assert monitor.snapshot(row, now=now + timedelta(seconds=2))[("hp-linux", "projectflow-agent-1")]["state"] == "BUSY_UNVERIFIED"
    value["state"] = "IDLE"
    clock[0] += 2
    result = monitor.snapshot(row, now=now + timedelta(seconds=4))
    assert result[("hp-linux","projectflow-agent-1")]["state"] == "IDLE"
    assert result[("hp-linux","projectflow-agent-1")]["evidence"] == "node_observed"


def test_waiting_input_and_failed_authorization_fail_closed():
    statuses = {"one": {"state":"RUNNING","input_required":True,"exists":True,"allowed":True,
                        "last_output":"password=secret"},
                "two": {"state":"RUNNING","exists":True,"allowed":False,"last_output":"secret"}}
    def read(node, name):
        return statuses["one" if name.endswith("one") else "two"]
    monitor=TerminalProofMonitor(read, interval=0, task_reader=lambda *args: None)
    now=datetime(2026,11,21,10,tzinfo=timezone.utc)
    rows=[{"node_id":"hp-linux","session_name":"projectflow-one"},
          {"node_id":"hp-linux","session_name":"projectflow-two"}]
    result=monitor.snapshot(rows,now=now)
    assert result[("hp-linux","projectflow-one")]["state"]=="WAITING_INPUT"
    assert ("hp-linux","projectflow-two") not in result
    assert "secret" not in json.dumps(list(result.values()))


def test_task_titles_are_curated_and_prompt_fallback_is_never_public(tmp_path):
    db_path=tmp_path/"audit.db"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE session_task_labels "
                   "(node_id TEXT, session TEXT, summary TEXT, source TEXT, updated_at TEXT)")
        db.execute("INSERT INTO session_task_labels VALUES(?,?,?,?,?)",
                   ("hp-linux","projectflow-proof","CrommaCode 123 / private token: abc","title",
                    "2026-11-21T10:00:00+00:00"))
        db.execute("INSERT INTO session_task_labels VALUES(?,?,?,?,?)",
                   ("hp-linux","zgh-private","Private customer prompt and credentials","prompt_fallback",
                    "2026-11-21T10:00:00+00:00"))
    a=read_explicit_task_label("hp-linux","projectflow-proof",db_path=db_path)
    assert a["title"]=="Xây dựng nguồn bằng chứng hoạt động agent"
    assert "private" not in json.dumps(a)
    assert read_explicit_task_label("hp-linux","zgh-private",db_path=db_path) is None
    assert read_explicit_task_label("hp-linux","../invalid",db_path=db_path) is None


def test_unknown_foreground_with_real_output_delta_is_verified():
    state = {"state": "UNKNOWN", "reason": "current command is 'python3'; activity age is old",
             "exists": True, "allowed": True, "last_output": "one"}
    clock = [0.]
    monitor = TerminalProofMonitor(lambda *args: state.copy(), interval=1,
                                   clock=lambda: clock[0], task_reader=lambda *args: None)
    row = [{"node_id": "hp-linux", "session_name": "projectflow-active-foreground"}]
    now = datetime(2026, 11, 21, 10, tzinfo=timezone.utc)
    assert monitor.snapshot(row, now=now) == {}
    clock[0] += 2
    state["last_output"] = "one\ntwo"
    result = monitor.snapshot(row, now=now + timedelta(seconds=2))
    assert result[("hp-linux","projectflow-active-foreground")]["state"] == "RUNNING_VERIFIED"
    # Generic changes are still activity, but cannot prove progress when
    # the trusted node reports a shell/unknown foreground.
    state["reason"] = "current command is 'bash'; activity age is old"
    state["last_output"] = "one\ntwo\nthree"
    clock[0] += 2
    result = monitor.snapshot(row, now=now + timedelta(seconds=4))[("hp-linux","projectflow-active-foreground")]
    assert result["state"] == "BUSY_UNVERIFIED"
    assert result["evidence"] == "terminal_content_delta"
    assert "checkpoint_at" not in result


def test_session_recreated_with_same_name_cannot_reuse_execution_proof():
    step = {"state": "RUNNING", "exists": True, "allowed": True,
            "last_output": "first"}
    clock = [0.]
    monitor = TerminalProofMonitor(lambda *args: step.copy(), interval=1,
                                   clock=lambda: clock[0], task_reader=lambda *args: None)
    row = [{"node_id": "hp-linux", "session_name": "projectflow-proof",
            "stable_session_id": "instance-one", "generation": 1}]
    at = datetime(2026, 11, 21, 10, tzinfo=timezone.utc)
    assert monitor.snapshot(row, now=at)[("hp-linux", "projectflow-proof")]["state"] == "BUSY_UNVERIFIED"
    clock[0] += 2
    step["last_output"] = "first-second"
    assert monitor.snapshot(row, now=at + timedelta(seconds=2))[
        ("hp-linux", "projectflow-proof")]["state"] == "RUNNING_VERIFIED"
    # Restart with the SAME output and name but a different instance.
    row[0]["stable_session_id"] = "instance-two"
    clock[0] += 2
    assert monitor.snapshot(row, now=at + timedelta(seconds=4))[("hp-linux", "projectflow-proof")]["state"] == "BUSY_UNVERIFIED"
    # A new output event in instance two is now fresh evidence.
    step["last_output"] = "first-second-third"
    clock[0] += 2
    assert monitor.snapshot(row, now=at + timedelta(seconds=6))[
        ("hp-linux", "projectflow-proof")]["state"] == "RUNNING_VERIFIED"
    # A KILLED/reopened registry row can retain a stable ID while
    # generation changes; old proof must not cross that boundary.
    row[0]["generation"] = 2
    clock[0] += 2
    assert monitor.snapshot(row, now=at + timedelta(seconds=8))[("hp-linux", "projectflow-proof")]["state"] == "BUSY_UNVERIFIED"


def test_idle_clears_old_output_baseline():
    step = {"state": "RUNNING", "exists": True, "allowed": True, "last_output": "A"}
    clock = [0.]
    monitor = TerminalProofMonitor(lambda *args: step.copy(), interval=1,
                                   clock=lambda: clock[0], task_reader=lambda *args: None)
    row = [{"node_id": "hp-linux", "session_name": "projectflow-proof",
            "stable_session_id": "instance-one", "generation": 1}]
    at = datetime(2026, 11, 21, 10, tzinfo=timezone.utc)
    monitor.snapshot(row, now=at)
    clock[0] += 2
    step["last_output"] = "AB"
    assert monitor.snapshot(row, now=at + timedelta(seconds=2))[
        ("hp-linux", "projectflow-proof")]["state"] == "RUNNING_VERIFIED"
    step["state"] = "IDLE"
    clock[0] += 2
    assert monitor.snapshot(row, now=at + timedelta(seconds=4))[
        ("hp-linux", "projectflow-proof")]["state"] == "IDLE"
    step["state"] = "RUNNING"
    clock[0] += 2
    assert monitor.snapshot(row, now=at + timedelta(seconds=6))[("hp-linux", "projectflow-proof")]["state"] == "BUSY_UNVERIFIED"


def test_remote_node_never_inherits_hp_local_task_label(tmp_path):
    db_path = tmp_path / "audit.db"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE session_task_labels "
                   "(node_id TEXT, session TEXT, summary TEXT, source TEXT, updated_at TEXT)")
        db.execute("INSERT INTO session_task_labels VALUES(?,?,?,?,?)",
                   ("local", "projectflow-session", "CrommaCode private client alpha",
                    "title", "2026-11-21T10:00:00+00:00"))
    # The node-local mirror belongs to HP; a similarly named remote
    # session cannot claim that title, even if the task text is curated.
    assert read_explicit_task_label("m910", "projectflow-session", db_path=db_path) is None
    owned = read_explicit_task_label("hp-linux", "projectflow-session", db_path=db_path)
    assert owned["title"] == "Xây dựng nguồn bằng chứng hoạt động agent"


def test_remote_node_explicit_task_returns_only_public_curated_title():
    from terminal_proof import _read_authenticated_task_label
    seen = []
    class Remote:
        def get_task_label(self, session, *, timeout_seconds=None):
            seen.append((session, timeout_seconds))
            return {"status": "OK", "label": {
                "source": "title", "updated_at": "2026-11-22T05:00:00+00:00",
                "summary": "CrommaCode internal customer invoice password=hidden",
                "task_id": "internal-task-123", "request_key": "private-receipt",
            }}
    projected = _read_authenticated_task_label(Remote(), "projectflow-proof")
    assert projected == {
        "title": "Xây dựng nguồn bằng chứng hoạt động agent",
        "at": "2026-11-22T05:00:00+00:00",
    }
    assert seen == [("projectflow-proof", 1.5)]
    assert "hidden" not in json.dumps(projected)
    assert "task-123" not in json.dumps(projected)


def test_remote_task_label_denials_unsupported_and_non_explicit_fail_closed():
    from terminal_proof import _read_authenticated_task_label
    class Old:  # older authenticated node without GET task-label
        pass
    assert _read_authenticated_task_label(Old(), "projectflow-proof") is None
    class Denied:
        def get_task_label(self, *_a, **_k):
            raise PermissionError("not authorized")
    assert _read_authenticated_task_label(Denied(), "projectflow-proof") is None
    class Prompt:
        def get_task_label(self, *_a, **_k):
            return {"status": "OK", "label": {
                "source": "prompt_fallback", "summary": "CrommaCode private prompt",
                "updated_at": "2026-11-22T05:00:00+00:00",
            }}
    assert _read_authenticated_task_label(Prompt(), "projectflow-proof") is None
    assert _read_authenticated_task_label(Prompt(), "../private") is None


def test_monitor_uses_authenticated_remote_title_without_inferring_running():
    from terminal_proof import TerminalProofMonitor
    class Readable:
        def __call__(self, _node, _name):
            return {"exists": True, "allowed": True, "state": "IDLE"}
        def task_label(self, _node, _name):
            return {"title": "Hoàn thiện giám sát hoạt động agent",
                    "at": "2026-11-22T05:00:00+00:00"}
    rows = [{"node_id": "m910", "session_name": "projectflow-observability-test",
             "stable_session_id": "unique", "generation": 1}]
    now = datetime(2026, 11, 22, 5, tzinfo=timezone.utc)
    monitor = TerminalProofMonitor(Readable())
    data = monitor.snapshot(rows, now=now)
    detail = data[("m910", "projectflow-observability-test")]
    assert detail["state"] == "IDLE"
    assert detail["task_source"] == "trusted_task_label"
    assert detail["task_hint"] == "Hoàn thiện giám sát hoạt động agent"
    assert detail.get("checkpoint_at") is None


def test_authenticated_assignment_survives_unknown_execution_without_running():
    from terminal_proof import TerminalProofMonitor
    class Reader:
        def __call__(self, *_):
            return {"exists": True, "allowed": True, "state": "UNKNOWN",
                    "reason": "no trustworthy execution progress"}
        def task_label(self, *_):
            return {"title": "Điều phối công việc ProjectFlow",
                    "at": "2026-11-22T06:00:05+00:00"}
    now = datetime(2026, 11, 22, 6, 0, 7, tzinfo=timezone.utc)
    row = [{"node_id": "m910", "session_name": "projectflow-unknown",
            "stable_session_id": "unique|1795327200", "generation": 1}]
    result = TerminalProofMonitor(Reader()).snapshot(row, now=now)
    obj = result[("m910", "projectflow-unknown")]
    assert obj["state"] == "OPEN_UNVERIFIED"
    assert obj["task_source"] == "trusted_task_label"
    assert obj["task_hint"] == "Điều phối công việc ProjectFlow"
    assert "checkpoint_at" not in obj


def test_previous_instance_title_is_not_reused():
    from terminal_proof import _label_is_current_instance
    label = {"title": "Hoàn thiện giám sát hoạt động agent",
             "at": "2026-11-22T06:00:00+00:00"}
    now = datetime(2026, 11, 22, 6, tzinfo=timezone.utc).timestamp()
    assert _label_is_current_instance(label, "unique|" + str(now)) is True
    assert _label_is_current_instance(label, "unique|" + str(now + 500)) is False
    assert _label_is_current_instance(label, "unique|not-an-epoch") is False


def test_legacy_node_falls_back_only_when_task_label_endpoint_unsupported():
    from terminal_proof import _read_authenticated_task_label
    fallback_calls = []
    def fallback():
        fallback_calls.append(1)
        return {"title": "Hoàn thiện giám sát hoạt động agent",
                "at": "2026-11-22T05:00:00+00:00"}
    class Old:
        pass
    assert _read_authenticated_task_label(Old(), "projectflow-safe",
                                          on_unsupported=fallback)["title"] == "Hoàn thiện giám sát hoạt động agent"
    class Unsupported:
        def get_task_label(self, *_a, **_k):
            class Http404(Exception):
                http_status = 404
            raise Http404()
    assert _read_authenticated_task_label(Unsupported(), "projectflow-safe",
                                          on_unsupported=fallback)["title"] == "Hoàn thiện giám sát hoạt động agent"
    class Denied:
        def get_task_label(self, *_a, **_k):
            class Http403(Exception):
                http_status = 403
            raise Http403()
    assert _read_authenticated_task_label(Denied(), "projectflow-safe",
                                          on_unsupported=fallback) is None
    class UnknownTask:
        def get_task_label(self, *_a, **_k):
            return {"status": "OK", "label": None}
    assert _read_authenticated_task_label(UnknownTask(), "projectflow-safe",
                                          on_unsupported=fallback) is None
    assert len(fallback_calls) == 2


def test_slow_task_readbacks_do_not_serialize_across_node_sessions():
    import threading
    from terminal_proof import TerminalProofMonitor
    meeting = threading.Barrier(2)
    rows = [
        {"node_id": "hp-linux", "session_name": "projectflow-first"},
        {"node_id": "m910", "session_name": "projectflow-second"},
    ]
    def state(_node, _session):
        return {"exists": True, "allowed": True, "state": "IDLE"}
    def task(_node, _session):
        meeting.wait(timeout=4)
        return {"title": "Hoàn thiện giám sát hoạt động agent",
                "at": "2026-11-22T06:00:00+00:00"}
    now = datetime(2026, 11, 22, 6, tzinfo=timezone.utc)
    observed = TerminalProofMonitor(state, task_reader=task).snapshot(rows, now=now)
    assert len(observed) == 2
    assert all(v["task_source"] == "trusted_task_label" for v in observed.values())


def test_iso_created_timestamp_is_accepted_for_current_task():
    from terminal_proof import _label_is_current_instance
    label = {"title": "Hoàn thiện giám sát hoạt động agent",
             "at": "2026-11-22T05:55:00+00:00"}
    assert _label_is_current_instance(label, "uuid|2026-11-22T05:45:00+00:00")
    assert not _label_is_current_instance(label, "uuid|2026-11-22T06:10:00+00:00")


def test_agent_busy_footer_without_new_output_is_not_progress():
    """A live CLI busy footer is not evidence of task progress."""
    from terminal_proof import TerminalProofMonitor
    status = {"state": "RUNNING", "agent_type": "claude", "exists": True, "allowed": True,
              "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 1; current command is 'claude'",
              "last_output": "no content changed"}
    reader = lambda *args: status.copy()
    monitor = TerminalProofMonitor(reader, interval=1, task_reader=lambda *a: None)
    row = [{"node_id": "hp-linux", "session_name": "projectflow-claude-ui"}]
    now = datetime(2026, 11, 22, 2, tzinfo=timezone.utc)
    result = monitor.snapshot(row, now=now)
    state = result[("hp-linux", "projectflow-claude-ui")]
    assert state["state"] == "BUSY_UNVERIFIED"
    assert state["evidence"] == "agent_ui_busy"
    assert "checkpoint_at" not in state
    status["state"], status["reason"] = "IDLE", "claude is back at its composer; the turn has finished"
    monitor.clock = lambda: 42
    monitor.last_poll = 0
    state = monitor.snapshot(row, now=now + timedelta(seconds=3))[("hp-linux", "projectflow-claude-ui")]
    assert state["state"] == "IDLE"
    assert state["evidence"] == "node_observed"


def test_busy_footer_requires_matching_actual_agent_and_not_a_dialog():
    from terminal_proof import _agent_ui_busy
    text = "agent CLI busy footer matched 'esc to interrupt' at bottom offset 1; current command is 'claude'"
    valid = {"state": "RUNNING", "agent_type": "claude",
             "reason": text, "input_required": False}
    assert _agent_ui_busy(valid) is True
    assert _agent_ui_busy({**valid, "agent_type": "shell"}) is False
    assert _agent_ui_busy({**valid, "input_required": True}) is False
    assert _agent_ui_busy({**valid, "state": "IDLE"}) is False
    assert _agent_ui_busy({**valid, "reason": text.replace("'claude'", "'bash'")}) is False
    assert _agent_ui_busy({**valid, "reason": "current command is 'claude'; tmux activity age is 3s"}) is False
    assert _agent_ui_busy({**valid, "reason": "claude adapter reports a turn in flight; current command is 'claude'"}) is True
    assert _agent_ui_busy({**valid, "reason": "Claude is thinking about a task; current command is 'claude'"}) is False


def test_full_terminal_screen_delta_detects_active_foreground_above_bottom_rows():
    """The old last-20-lines hash misses changes elsewhere on the same pane."""
    import hashlib
    from terminal_proof import TerminalProofMonitor
    state = {"state": "UNKNOWN", "exists": True, "allowed": True,
             "reason": "current command is 'node'; activity age is 420s",
             "last_output": "identical static 20-line footer"}
    screen = ["full upper pane output initially"]
    class Reader:
        def __call__(self, *_a):
            return state.copy()
        def screen_digest(self, *_a):
            return hashlib.sha256(screen[0].encode()).digest()
    tick = [0.]
    monitor = TerminalProofMonitor(Reader(), interval=1,
                                   clock=lambda: tick[0],
                                   task_reader=lambda *_a: None)
    rows = [{"node_id":"m910", "session_name":"projectflow-foreground-node"}]
    now = datetime(2026, 11, 22, 8, 30, tzinfo=timezone.utc)
    assert monitor.snapshot(rows, now=now) == {}
    tick[0] += 2
    screen[0] = "full upper pane changed, footer identical"
    evidence = monitor.snapshot(rows, now=now + timedelta(seconds=2))
    entry = evidence[("m910", "projectflow-foreground-node")]
    assert entry["state"] == "RUNNING_VERIFIED"
    assert entry["evidence"] == "terminal_screen_delta"
    assert "full upper pane" not in json.dumps(list(evidence.values()))
    tick[0] += 2
    state["state"], state["reason"] = "IDLE", "shell prompt is back"
    finished = monitor.snapshot(rows, now=now+timedelta(seconds=4))
    assert finished[("m910", "projectflow-foreground-node")]["state"] == "IDLE"


def test_screen_digest_source_change_does_not_manufacture_progress():
    """Full-screen read failures must not turn into a false output delta."""
    import hashlib
    from terminal_proof import TerminalProofMonitor
    state = {"state":"RUNNING", "exists":True, "allowed":True,
             "agent_type":"shell", "reason":"current command is 'python3'; tmux activity age is 1s",
             "last_output":"tail stayed stable"}
    digest = [hashlib.sha256(b"upper pane static").digest()]
    class Reader:
        def __call__(self,*_a): return state.copy()
        def screen_digest(self,*_a): return digest[0]
    tick=[0.]
    monitor=TerminalProofMonitor(Reader(),interval=1,clock=lambda:tick[0],
                                  task_reader=lambda *_a: None)
    rows=[{"node_id":"hp-linux","session_name":"projectflow-source-switch"}]
    now=datetime(2026,11,22,8,30,tzinfo=timezone.utc)
    assert monitor.snapshot(rows, now=now)[("hp-linux", "projectflow-source-switch")]["state"] == "BUSY_UNVERIFIED"
    tick[0]+=2
    digest[0]=None
    assert monitor.snapshot(rows, now=now+timedelta(seconds=2))[("hp-linux", "projectflow-source-switch")]["state"] == "BUSY_UNVERIFIED"
    tick[0]+=2
    assert monitor.snapshot(rows, now=now+timedelta(seconds=4))[("hp-linux", "projectflow-source-switch")]["state"] == "BUSY_UNVERIFIED"
    tick[0]+=2
    digest[0]=hashlib.sha256(b"upper pane static").digest()
    assert monitor.snapshot(rows, now=now+timedelta(seconds=6))[("hp-linux", "projectflow-source-switch")]["state"] == "BUSY_UNVERIFIED"


def test_idle_redrawing_screen_never_counts_as_running():
    import hashlib
    from terminal_proof import TerminalProofMonitor
    state = {"state":"IDLE", "exists":True, "allowed":True,
             "reason":"codex is back at its composer; the turn has finished",
             "agent_type":"codex", "last_output":"progress spinner"}
    class Reader:
        def __call__(self,*_a): return state.copy()
        def screen_digest(self,*_a):
            raise AssertionError("idle screen must never trigger extra sampling")
    tick=[0.]
    monitor=TerminalProofMonitor(Reader(),interval=1,clock=lambda:tick[0],
                                  task_reader=lambda *_a:None)
    rows=[{"node_id":"nec1","session_name":"projectflow-idle-redraw"}]
    for i in (0,2,4):
        tick[0]=i
        result=monitor.snapshot(rows,now=datetime(2026,11,22,8,30,tzinfo=timezone.utc)+timedelta(seconds=i))
        assert result[("nec1","projectflow-idle-redraw")]["state"]=="IDLE"


def test_safe_activity_preview_only_uses_fixed_labels_from_last_eight_lines():
    from terminal_proof import safe_recent_activity, PUBLIC_ACTIVITY_LABELS
    raw = ("PRIVATE_PASSWORD=abc01234\n"
           "Running tests for /private/client-a.csv token=sk-secret-123\n"
           "Reading code at /home/user/private-repo\n"
           "27 passed in 3.50s\n"
           "Building client-ui with /home/user/token.txt\n"
           "Error: secret path /home/user/private-data\n")
    hints = safe_recent_activity(raw)
    assert 1 <= len(hints) <= 3
    assert set(hints).issubset(PUBLIC_ACTIVITY_LABELS)
    assert "Có dòng thông báo lỗi cần kiểm tra" in hints
    assert all("secret" not in x and "private" not in x and "sk-" not in x for x in hints)
    assert "PRIVATE_PASSWORD" not in str(hints)
    assert safe_recent_activity("SECRET=sk-test-123\nCUSTOMER=private") == []
    assert safe_recent_activity(None) == []
    assert safe_recent_activity("Running tests\n" + "ignored output\n" * 9) == []


def test_running_activity_hints_disappear_when_agent_becomes_idle():
    from terminal_proof import TerminalProofMonitor, PUBLIC_ACTIVITY_LABELS
    now = datetime(2026, 11, 22, 8, tzinfo=timezone.utc)
    observed = {"state": "RUNNING", "exists": True, "allowed": True,
                "agent_type": "claude",
                "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 1; current command is 'claude'",
                "last_output": "Reading code in /private/path\nRunning tests\n8 passed in 2.0s"}
    tick = [0.]
    monitor = TerminalProofMonitor(lambda *_: observed.copy(), interval=1,
                                   clock=lambda: tick[0], task_reader=lambda *_: None)
    row = [{"node_id": "hp-linux", "session_name": "projectflow-safe-hint"}]
    first = monitor.snapshot(row, now=now)[("hp-linux", "projectflow-safe-hint")]
    assert first["state"] == "BUSY_UNVERIFIED"
    assert "recent_actions" not in first
    tick[0] += 2
    observed["last_output"] = observed["last_output"].replace("8 passed", "9 passed")
    result = monitor.snapshot(row, now=now + timedelta(seconds=2))[("hp-linux", "projectflow-safe-hint")]
    assert result["state"] == "RUNNING_VERIFIED"
    assert result["evidence"] == "terminal_output_delta"
    assert set(result["recent_actions"]).issubset(PUBLIC_ACTIVITY_LABELS)
    assert len(result["recent_actions"]) >= 2
    assert "/private" not in str(result)
    observed.update(state="IDLE", reason="claude is back at its composer", last_output="9 passed in 2.0s")
    tick[0] += 2
    after = monitor.snapshot(row, now=now + timedelta(seconds=4))[("hp-linux", "projectflow-safe-hint")]
    assert after["state"] == "IDLE"
    assert "recent_actions" not in after


def test_running_without_safe_activity_text_returns_empty_list_not_raw_excerpt():
    from terminal_proof import TerminalProofMonitor
    now = datetime(2026, 11, 22, 8, tzinfo=timezone.utc)
    status = {"state": "RUNNING", "agent_type": "codex", "exists": True, "allowed": True,
              "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 1; current command is 'codex'",
              "last_output": "API_TOKEN=my-secret-value\nProcessed invoice-0034\n/Users/private"}
    monitor = TerminalProofMonitor(lambda *_: status, task_reader=lambda *_: None)
    result = monitor.snapshot([{"node_id":"macbook","session_name":"projectflow-sensitive-cli"}],now=now)
    record = result[("macbook","projectflow-sensitive-cli")]
    assert record["state"] == "BUSY_UNVERIFIED"
    assert record.get("recent_actions", []) == []
    assert "API_TOKEN" not in str(record)


def test_codex_background_wait_timer_cannot_fake_running_or_refresh_checkpoint():
    """Incident #75: elapsed terminal redraw must not upgrade an idle background job."""
    from terminal_proof import TerminalProofMonitor
    status = {
        "state": "RUNNING", "agent_type": "codex", "exists": True, "allowed": True,
        "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 5; current command is 'codex'",
        "last_output": "Waiting for background terminal (3h 50m 16s • esc to interrupt)\n"
                       "└ python3 - <<'PY'…",
    }
    class Reader:
        def __call__(self, *_): return status.copy()
        def screen_digest(self, *_):
            raise AssertionError("CLI spinner must never trigger full-screen progress sampling")
    tick = [0.]
    m = TerminalProofMonitor(Reader(), interval=1, clock=lambda: tick[0],
                             task_reader=lambda *args: None)
    row = [{"node_id": "dell-linux", "session_name": "visual-fidelity-qa-p0-20261123"}]
    now = datetime(2026, 11, 23, 14, 10, tzinfo=timezone.utc)
    first = m.snapshot(row, now=now)[("dell-linux", row[0]["session_name"])]
    assert first["state"] == "STALLED"
    assert first["evidence"] == "node_observed"
    assert "checkpoint_at" not in first
    tick[0] += 2
    status["last_output"] = status["last_output"].replace("50m 16s", "51m 17s")
    second = m.snapshot(row, now=now + timedelta(seconds=2))[("dell-linux", row[0]["session_name"])]
    assert second["state"] == "STALLED"
    assert "checkpoint_at" not in second
    assert "python3" not in json.dumps(second)


def test_codex_recent_semantic_output_not_spinner_can_verify_progress():
    """Only new allowlisted output events can verify an active Codex turn."""
    from terminal_proof import TerminalProofMonitor
    status = {"state": "RUNNING", "agent_type": "codex", "exists": True, "allowed": True,
              "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 1; current command is 'codex'",
              "last_output": "17 passed in 1.2s\nWaiting for background terminal (2m 10s)"}
    tick = [0.]
    monitor = TerminalProofMonitor(lambda *_: status.copy(), interval=1,
                                   clock=lambda: tick[0], task_reader=lambda *_: None)
    row = [{"node_id": "dell-linux", "session_name": "visual-fidelity-qa-p0-20261123"}]
    now = datetime(2026,11,23,14,10,tzinfo=timezone.utc)
    first = monitor.snapshot(row, now=now)[("dell-linux", row[0]["session_name"])]
    assert first["state"] == "BUSY_UNVERIFIED"
    tick[0] += 2
    status["last_output"] = status["last_output"].replace("2m 10s", "2m 12s")
    only_timer = monitor.snapshot(row, now=now+timedelta(seconds=2))[("dell-linux", row[0]["session_name"])]
    assert only_timer["state"] == "BUSY_UNVERIFIED"
    tick[0] += 2
    status["last_output"] = status["last_output"].replace("17 passed", "18 passed")
    progressed = monitor.snapshot(row, now=now+timedelta(seconds=4))[("dell-linux", row[0]["session_name"])]
    assert progressed["state"] == "RUNNING_VERIFIED"
    assert progressed["evidence"] == "terminal_output_delta"
    assert progressed["checkpoint_at"] == (now+timedelta(seconds=4)).isoformat(timespec="seconds")
    assert "last_output" not in json.dumps(progressed)
    tick[0] += 2
    status["last_output"] = status["last_output"].replace("2m 12s", "2m 14s")
    maintained = monitor.snapshot(row, now=now+timedelta(seconds=6))[("dell-linux", row[0]["session_name"])]
    assert maintained["state"] == "RUNNING_VERIFIED"
    assert maintained["checkpoint_at"] == progressed["checkpoint_at"]
    tick[0] += 35
    expired = monitor.snapshot(row, now=now+timedelta(seconds=41))[("dell-linux", row[0]["session_name"])]
    assert expired["state"] == "BUSY_UNVERIFIED"


def test_authenticated_git_dirty_projects_only_boolean_without_private_metadata():
    import json
    from terminal_proof import TerminalProofMonitor
    status = {"state": "RUNNING", "agent_type": "claude", "allowed": True, "exists": True,
              "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 0; current command is 'claude'",
              "last_output": "Working (1m 11s • esc to interrupt)",
              "resource": {"git": {"repo": "/PRIVATE/CUSTOMER_PROJECT", "branch": "private-branch",
                                    "dirty": True, "diff": "SUPER_SECRET_TOKEN"}}}
    monitor = TerminalProofMonitor(lambda *_: status.copy(), interval=0, task_reader=lambda *_: None)
    now = datetime(2026,11,24,10,0,tzinfo=timezone.utc)
    observed = monitor.snapshot([{"node_id":"dell-linux","session_name":"zgh-s7-setup-kit-20261124"}],now=now)
    card = observed[("dell-linux","zgh-s7-setup-kit-20261124")]
    assert card["state"] == "BUSY_UNVERIFIED"
    assert card["git_dirty"] is True
    for secret in ("PRIVATE", "CUSTOMER_PROJECT", "private-branch", "SUPER_SECRET_TOKEN"):
        assert secret not in json.dumps(card)
    status["resource"]["git"]["dirty"] = "true"
    another = TerminalProofMonitor(lambda *_: status.copy(), interval=0, task_reader=lambda *_: None)
    observed = another.snapshot([{"node_id":"dell-linux","session_name":"zgh-s7-setup-kit-20261124"}],now=now)
    assert "git_dirty" not in observed[("dell-linux","zgh-s7-setup-kit-20261124")]


def test_authenticated_running_survives_missing_agent_metadata_without_screen_proof():
    status = {"state": "RUNNING", "exists": True, "allowed": True,
              "reason": "agent CLI busy footer matched 'esc to interrupt'; current command is 'codex'",
              "last_output": "Working (1m 2s • esc to interrupt)"}
    class Reader:
        def __call__(self, *_): return status.copy()
        def screen_digest(self, *_):
            raise AssertionError("agent redraw must not be sampled as work proof")
    clock = [0.]
    monitor = TerminalProofMonitor(Reader(), interval=1, clock=lambda: clock[0],
                                   task_reader=lambda *_: None)
    row = [{"node_id": "hp-linux", "session_name": "esp-wifi-regression"}]
    at = datetime(2026, 11, 29, 3, tzinfo=timezone.utc)
    key = ("hp-linux", "esp-wifi-regression")
    first = monitor.snapshot(row, now=at)[key]
    assert first["state"] == "BUSY_UNVERIFIED"
    assert first["agent_type"] == "codex"
    status["resource"] = {"agent": "codex"}
    status["last_output"] = "Working (1m 4s • esc to interrupt)"
    clock[0] += 2
    assert monitor.snapshot(row, now=at+timedelta(seconds=2))[key]["state"] == "BUSY_UNVERIFIED"
    status.update(reason="current command is 'codex'; tmux activity age is 4s")
    clock[0] += 2
    current = monitor.snapshot(row, now=at+timedelta(seconds=4))[key]
    assert current["state"] == "BUSY_UNVERIFIED"
    assert current["evidence"] == "node_observed"
    assert "checkpoint_at" not in current


def test_node_wrapped_codex_busy_not_confused_with_idle_composer():
    status = {"state": "UNKNOWN", "exists": True, "allowed": True,
              "reason": "current command is 'node'; activity age is 400s",
              "last_output": "• Working (1m 2s • esc to interrupt)\n› Ask Codex to do anything\nmodel footer"}
    clock = [0.]
    monitor = TerminalProofMonitor(lambda *_: status.copy(), interval=1,
                                   clock=lambda: clock[0], task_reader=lambda *_: None)
    rows = [{"node_id": "m910", "session_name": "projectflow-wrapper"}]
    at = datetime(2026, 11, 29, 3, tzinfo=timezone.utc)
    key = ("m910", "projectflow-wrapper")
    assert monitor.snapshot(rows, now=at)[key]["state"] == "BUSY_UNVERIFIED"
    clock[0] += 2
    status["last_output"] = "› Ask Codex to do anything\nmodel footer"
    assert monitor.snapshot(rows, now=at+timedelta(seconds=2)) == {}
    clock[0] += 2
    status["last_output"] = "• Working (1m 2s • esc to interrupt)\n? 1 question\nshift + ← to answer\n› Ask Codex to do anything"
    assert monitor.snapshot(rows, now=at+timedelta(seconds=4)) == {}


def test_plain_content_changes_without_agent_metadata_are_running_not_progress():
    status = {"state": "UNKNOWN", "exists": True, "allowed": True,
              "last_output": "Đang xử lý đơn hàng 1\n• Working (1s • esc to interrupt)"}
    clock = [0.]
    m = TerminalProofMonitor(lambda *_: status.copy(), interval=1, clock=lambda: clock[0],
                             task_reader=lambda *_: None)
    row = [{"node_id": "m910", "session_name": "generic-unknown-agent", "generation": 1}]
    key = ("m910", "generic-unknown-agent")
    at = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    assert m.snapshot(row, now=at) == {}
    clock[0] += 2
    status["last_output"] = status["last_output"].replace("1s", "3s")
    assert m.snapshot(row, now=at+timedelta(seconds=2)) == {}
    clock[0] += 2
    status["last_output"] = status["last_output"].replace("hàng 1", "hàng 2")
    info = m.snapshot(row, now=at+timedelta(seconds=4))[key]
    assert info["state"] == "BUSY_UNVERIFIED"
    assert info["evidence"] == "terminal_content_delta"
    assert info["activity_at"] == (at+timedelta(seconds=4)).isoformat(timespec="seconds")
    assert "checkpoint_at" not in info and "recent_actions" not in info
    assert "đơn hàng" not in json.dumps(info, ensure_ascii=False)
    clock[0] += 10
    assert m.snapshot(row, now=at+timedelta(seconds=14))[key]["activity_at"] == info["activity_at"]
    clock[0] += 21
    assert m.snapshot(row, now=at+timedelta(seconds=35)) == {}


def test_generic_activity_does_not_survive_wait_idle_or_failed_read():
    status = {"state": "UNKNOWN", "exists": True, "allowed": True, "last_output": "alpha"}
    clock = [0.]
    m = TerminalProofMonitor(lambda *_: status.copy(), interval=1, clock=lambda: clock[0],
                             task_reader=lambda *_: None)
    row = [{"node_id": "nec1", "session_name": "generic-activity-clear", "generation": 1}]
    key = ("nec1", "generic-activity-clear")
    at = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)

    def sample():
        clock[0] += 2
        return m.snapshot(row, now=at+timedelta(seconds=clock[0]))

    assert sample() == {}
    status["last_output"] = "beta"
    assert sample()[key]["state"] == "BUSY_UNVERIFIED"
    for state in ("WAITING_INPUT", "IDLE", "BLOCKED"):
        status.update(state=state, last_output=state+" new content")
        entry = sample()[key]
        assert entry["state"] == state
        assert "activity_at" not in entry
        status.update(state="UNKNOWN", last_output=state+" first sample")
        assert sample() == {}
        status["last_output"] = state+" second sample"
        assert sample()[key]["state"] == "BUSY_UNVERIFIED"
    status["allowed"] = False
    assert sample() == {}
    status.update(allowed=True, last_output="after denied read")
    assert sample() == {}
    status["last_output"] = "next sample"
    assert sample()[key]["state"] == "BUSY_UNVERIFIED"
    row[0]["generation"] = 2
    status["last_output"] = "new session content"
    assert sample() == {}


def test_replaced_pane_and_generation_cannot_inherit_progress():
    tick = [0]
    status = {"state": "RUNNING", "last_output": "reading", "session_instance": "a" * 64}
    monitor = TerminalProofMonitor(lambda *args: dict(status), interval=1,
                                   clock=lambda: tick[0], task_reader=lambda *args: None)
    key = ("hp-linux", "projectflow-proof")
    row = {"node_id": key[0], "session_name": key[1], "stable_session_id": "same", "generation": 1}
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)

    def sample():
        return monitor.snapshot([row], now=now + timedelta(seconds=tick[0]))

    assert sample()[key]["state"] == "BUSY_UNVERIFIED"
    tick[0] = 2
    status["last_output"] = "writing"
    assert sample()[key]["state"] == "RUNNING_VERIFIED"
    tick[0] = 4
    status.update(session_instance="b" * 64, last_output="replacement")
    new = sample()[key]
    assert new["_session_instance"] == "b" * 64
    assert new["state"] == "BUSY_UNVERIFIED"
    assert not new.get("checkpoint_at")
    tick[0] = 6
    status["last_output"] = "worked"
    assert sample()[key]["state"] == "RUNNING_VERIFIED"
    row["generation"] = 2
    assert key not in sample()
