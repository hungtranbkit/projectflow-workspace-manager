"""Contract tests for public, read-only SSE service and detailed snapshots."""
import json
from pathlib import Path
import http.client
import socket
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_stream_server import Server, detailed_snapshot


def _dbs(tmp_path):
    nodes = tmp_path / "nodes.db"
    sessions = tmp_path / "sessions.db"
    with sqlite3.connect(nodes) as db:
        db.execute("CREATE TABLE nodes (id TEXT,last_known_status TEXT,last_heartbeat_at TEXT,capacity_status TEXT,execution_health_state TEXT,hostname TEXT,auth_token_ref TEXT)")
    with sqlite3.connect(sessions) as db:
        db.execute("CREATE TABLE session_records (node_id TEXT,agent_type TEXT,status TEXT,deleted_at TEXT,last_activity_at TEXT,last_seen_at TEXT,session_name TEXT,launch_command TEXT,last_known_state TEXT,last_checkpoint_at TEXT,last_commit TEXT,git_branch TEXT,stable_session_id TEXT,generation INTEGER DEFAULT 1)")
    return nodes,sessions


def test_snapshot_details_degraded_agents_and_privacy(tmp_path):
    now = datetime(2026,11,21,4,0,tzinfo=timezone.utc)
    recent = (now - timedelta(seconds=15)).isoformat()
    stale = (now - timedelta(minutes=9)).isoformat()
    nodes,sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.executemany("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",[
            ("secret-1","online",recent,"healthy","EXECUTION_OK","private-user-host","ghp_VERY_SECRET"),
            ("secret-2","online",recent,"overloaded","EXECUTION_DOWN","192.168.1.5","token"),
            ("secret-3","offline",stale,"healthy","EXECUTION_DOWN","private","token"),
        ])
    with sqlite3.connect(sessions) as db:
        db.executemany("INSERT INTO session_records(node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,session_name,launch_command) VALUES(?,?,?,?,?,?,?,?)",[
            ("secret-1","claude","ACTIVE",None,recent,recent,"PRIVATE_CUSTOMER_TASK","claude -p API_TOKEN_SECRET"),
            ("secret-1","codex","ACTIVE",None,stale,stale,"private investigation","codex secret"),
            ("secret-2","shell","ACTIVE",None,recent,recent,"MCP internal private","ssh sensitive"),
            ("secret-3","shell","KILLED",None,stale,stale,"old","secret"),
        ])
    d = detailed_snapshot(nodes,sessions,now=now)
    assert d["nodes"]["total"] == 3
    assert [n["status"] for n in d["nodes"]["items"]] == ["online","degraded","offline"]
    assert d["nodes"]["online"] == 1
    assert d["nodes"]["degraded"] == 1
    assert d["nodes"]["offline"] == 1
    assert d["nodes"]["items"][1]["capacity"] == "overloaded"
    assert d["sessions"]["open"] == 3
    assert d["sessions"]["recent_last_minute"] == 2
    assert d["sessions"]["agent_types"] == {"claude":1,"codex":1,"shell":1,"other":0}
    assert d["acceptance"]["percent"] is None
    assert d["sessions"]["running_verified"] is None
    assert len(d["sessions"]["items"]) == 3
    assert {x["activity_bucket"] for x in d["sessions"]["items"]} == {"under_1m","over_5m"}
    payload=json.dumps(d)
    for forbidden in ("secret-1","PRIVATE_CUSTOMER_TASK","API_TOKEN_SECRET",
                      "private-user-host","192.168.1.5","ghp_VERY_SECRET","MCP internal"):
        assert forbidden not in payload
    assert d["transport"]["poll_seconds"] == 3


def test_session_links_use_only_owner_approved_node_names(tmp_path):
    now = datetime(2026, 11, 21, 4, 0, tzinfo=timezone.utc)
    nodes, sessions = _dbs(tmp_path)
    ts = now.isoformat()
    with sqlite3.connect(nodes) as db:
        db.executemany("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)", [
            ("hp-linux", "online", ts, "healthy", "EXECUTION_OK", "PRIVATE_HOST", "PRIVATE_TOKEN"),
            ("m910", "online", ts, "healthy", "EXECUTION_OK", "PRIVATE_HOST", "PRIVATE_TOKEN"),
            ("secret-unregistered-node", "offline", ts, "healthy", "EXECUTION_DOWN", "PRIVATE_HOST", "PRIVATE_TOKEN"),
        ])
    with sqlite3.connect(sessions) as db:
        db.executemany("INSERT INTO session_records(node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,session_name,launch_command) VALUES(?,?,?,?,?,?,?,?)", [
            ("hp-linux", "claude", "ACTIVE", None, ts, ts, "SECRET_SESSION", "SECRET_COMMAND"),
            ("m910", "codex", "ACTIVE", None, ts, ts, "SECRET_SESSION", "SECRET_COMMAND"),
            ("secret-unregistered-node", "shell", "ACTIVE", None, ts, ts, "SECRET_SESSION", "SECRET_COMMAND"),
        ])
    d = detailed_snapshot(nodes, sessions, now=now)
    assert [n["label"] for n in d["nodes"]["items"]] == ["hp-linux", "m910", "Node 03"]
    assert sorted(s["node"] for s in d["sessions"]["items"]) == sorted(["hp-linux", "m910", "Node 03"])
    raw = json.dumps(d)
    assert "secret-unregistered-node" not in raw
    assert "SECRET_SESSION" not in raw and "SECRET_COMMAND" not in raw

def test_get_snapshot_health_and_mutations_are_readonly(tmp_path):
    now=datetime.now(timezone.utc).isoformat()
    nodes,sessions=_dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("ID_SECRET","online",now,"healthy","EXECUTION_OK","PRIVATE_HOST","PRIVATE_TOKEN"))
    server=Server(("127.0.0.1",0),nodes,sessions)
    thr=threading.Thread(target=server.serve_forever,daemon=True)
    thr.start()
    try:
        port=server.server_address[1]
        con=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
        con.request("GET","/projectflow-live/health")
        r=con.getresponse();assert r.status==200; assert json.loads(r.read())["ok"] is True;con.close()
        con=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
        con.request("GET","/projectflow-live/snapshot",headers={"Origin":"https://hungtranbkit.github.io"})
        r=con.getresponse();assert r.status==200
        assert r.getheader("Access-Control-Allow-Origin")=="https://hungtranbkit.github.io"
        assert "no-store" in r.getheader("Cache-Control")
        body=r.read();d=json.loads(body)
        assert d["nodes"]["online"]==1 and d["nodes"]["degraded"]==0
        assert b"PRIVATE" not in body;con.close()
        con=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
        con.request("POST","/projectflow-live/snapshot")
        r=con.getresponse();assert r.status==405;r.read();con.close()
        con=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
        con.request("GET","/private/admin")
        r=con.getresponse();assert r.status==404;r.read();con.close()
        con=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
        con.request("GET","/projectflow-live/events")
        r=con.getresponse();assert r.status==200
        assert "text/event-stream" in r.getheader("Content-Type")
        first=r.readline()
        assert first.startswith(b"retry:")
        line=r.readline()
        assert line.strip()==b""
        line=r.readline()
        assert line.strip()==b"event: status"
        data_line=r.readline()
        assert data_line.startswith(b"data: ")
        payload=json.loads(data_line[6:])
        assert payload["nodes"]["total"]==1
        assert "PRIVATE" not in data_line.decode()
        con.close()
    finally:
        server.shutdown()
        server.server_close()
        thr.join(timeout=3)


def test_named_session_project_task_and_commit_reference_are_not_fabricated(tmp_path):
    now = datetime(2026,11,21,4,0,tzinfo=timezone.utc)
    ts=now.isoformat()
    nodes,sessions=_dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux","online",ts,"healthy","EXECUTION_OK","PRIVATE_HOST","PRIVATE_TOKEN"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command,last_known_state,last_checkpoint_at,last_commit,git_branch)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("hp-linux","codex","ACTIVE",None,ts,ts,
                    "zgh-photo-capacity-fix-20261121","secret command",
                    None,None,"abcdef1234567890","feat/photo-fix"))
    d=detailed_snapshot(nodes,sessions,now=now)
    ss=d["sessions"]["items"]
    assert len(ss)==1
    x=ss[0]
    assert x["project"]=="Zalo Group Hub"
    assert x["session"] is None
    assert "ảnh" in x["task_hint"]
    assert x["task_source"]=="session_name_hint"
    assert x["execution_state"]=="OPEN_UNVERIFIED"
    assert x["running_verified"] is None
    assert x["evidence"]=="registry_only"
    assert x["commit_ref"] is None
    assert x["branch_ref"] is None
    assert d["sessions"]["proven_running"]==0
    raw=json.dumps(d)
    assert all(value not in raw for value in ("secret command", "PRIVATE_HOST",
        "zgh-photo-capacity-fix-20261121", "feat/photo-fix", "abcdef123456"))


def test_unapproved_session_is_not_published_as_raw_title(tmp_path):
    now = datetime(2026,11,21,4,0,tzinfo=timezone.utc)
    ts=now.isoformat()
    nodes,sessions=_dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("m910","online",ts,"healthy","EXECUTION_OK","PRIVATE_HOST","PRIVATE_TOKEN"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command,last_known_state,last_checkpoint_at,last_commit,git_branch)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("m910","claude","ACTIVE",None,ts,ts,
                    "secret-client-private-work","hidden token=secret",
                    None,None,None,None))
    d=detailed_snapshot(nodes,sessions,now=now)
    x=d["sessions"]["items"][0]
    assert x["session"] is None
    assert x["project"]=="Chưa phân loại"
    assert x["execution_state"]=="OPEN_UNVERIFIED"
    assert "secret-client" not in json.dumps(d)


def test_stale_checkpoint_cannot_fake_verified_running(tmp_path):
    now = datetime(2026,11,21,4,0,tzinfo=timezone.utc)
    ts=now.isoformat()
    old=(now-timedelta(hours=2)).isoformat()
    nodes,sessions=_dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux","online",ts,"healthy","EXECUTION_OK","PRIVATE_HOST","PRIVATE_TOKEN"))
    with sqlite3.connect(sessions) as db:
        db.executemany("INSERT INTO session_records("
                       "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                       "session_name,launch_command,last_known_state,last_checkpoint_at,last_commit,git_branch)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", [
            ("hp-linux","codex","ACTIVE",None,ts,ts,
             "projectflow-regression-20261121","hidden","RUNNING_VERIFIED",old,None,None),
            ("hp-linux","claude","ACTIVE",None,ts,ts,
             "projectflow-observability-20261121","hidden","RUNNING_VERIFIED",ts,None,None),
        ])
    d=detailed_snapshot(nodes,sessions,now=now)
    assert d["sessions"]["proven_running"]==1
    by_agent = {item["agent_type"]: item for item in d["sessions"]["items"]}
    stale = by_agent["codex"]
    recent = by_agent["claude"]
    assert stale["execution_state"]=="OPEN_UNVERIFIED"
    assert stale["running_verified"] is None
    assert recent["execution_state"]=="RUNNING_VERIFIED"
    assert recent["running_verified"] is True

def test_running_prioritized_across_more_than_24_sessions(tmp_path):
    """The 31st row must be promoted before the public display cap."""
    now = datetime(2026, 11, 21, 9, 40, tzinfo=timezone.utc)
    recent = (now - timedelta(seconds=12)).isoformat()
    stale = (now - timedelta(hours=2)).isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("nec1", "online", recent, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        for i in range(30):
            db.execute("INSERT INTO session_records("
                       "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                       "session_name,launch_command,last_known_state,last_checkpoint_at,"
                       "last_commit,git_branch) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("nec1", "codex", "ACTIVE", None, recent, recent,
                        "projectflow-observability-%02d" % i, "secret command",
                        "RUNNING_VERIFIED" if i == 0 else None,
                        stale if i == 0 else None, None, None))
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command,last_known_state,last_checkpoint_at,"
                   "last_commit,git_branch) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("nec1", "codex", "ACTIVE", None, recent, recent,
                    "zgh-photo-capacity-fix-zzlast", "secret command",
                    "RUNNING_VERIFIED", recent, None, None))
    data = detailed_snapshot(nodes, sessions, now=now)
    assert data["sessions"]["open"] == 31
    assert data["sessions"]["displayed_count"] == 31
    assert data["sessions"]["hidden_count"] == 0
    assert data["sessions"]["proven_running"] == 1
    first = data["sessions"]["items"][0]
    assert first["project"] == "Zalo Group Hub"
    assert first["session"] is None
    assert first["execution_state"] == "RUNNING_VERIFIED"
    assert first["running_verified"] is True
    assert first["label"] == "Session 01"
    assert data["sessions"]["items"][1]["execution_state"] == "OPEN_UNVERIFIED"
    assert "secret command" not in json.dumps(data)

def test_node_readback_and_curated_title_override_unverified_registry(tmp_path):
    now = datetime(2026, 11, 21, 10, 0, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux", "online", ts, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command,last_known_state,last_checkpoint_at,"
                   "last_commit,git_branch) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("hp-linux", "codex", "ACTIVE", None, ts, ts,
                    "projectflow-observability-20261121", "SECRET_COMMAND", None, None, None, None))
    class Witness:
        def snapshot(self, rows, *, now):
            assert len(rows) == 1
            return {("hp-linux", "projectflow-observability-20261121"): {
                "state": "IDLE", "evidence": "node_observed",
                "observed_at": ts, "task_hint": "Hoàn thiện giám sát hoạt động agent",
                "task_source": "trusted_task_label",
            }}
    d = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    s = d["sessions"]["items"][0]
    assert s["execution_state"] == "IDLE"
    assert s["running_verified"] is None
    assert s["task_source"] == "trusted_task_label"
    assert s["task_hint"] == "Hoàn thiện giám sát hoạt động agent"
    assert d["sessions"]["proven_running"] == 0
    assert d["sessions"]["observation_source"] == "terminal_mcp_authenticated_status"
    assert "SECRET_COMMAND" not in json.dumps(d)


def test_live_output_delta_can_verify_running_without_registry_checkpoint(tmp_path):
    now = datetime(2026, 11, 21, 10, 0, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux", "online", ts, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command,last_known_state,last_checkpoint_at,"
                   "last_commit,git_branch) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("hp-linux", "codex", "ACTIVE", None, ts, ts,
                    "projectflow-observability-20261121", "SECRET_COMMAND", None, None, None, None))
    class Witness:
        def snapshot(self, rows, *, now):
            return {("hp-linux", "projectflow-observability-20261121"): {
                "state": "RUNNING_VERIFIED", "evidence": "terminal_output_delta",
                "observed_at": ts, "checkpoint_at": ts,
            }}
    d = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    s = d["sessions"]["items"][0]
    assert s["running_verified"] is True
    assert s["last_checkpoint_at"] == ts
    assert s["evidence"] == "terminal_output_delta"
    assert d["sessions"]["proven_running"] == 1
    assert "SECRET_COMMAND" not in json.dumps(d)


def test_live_fleet_replaces_duplicated_stale_registry_and_promotes_remote_running(tmp_path):
    now = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    recent = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        for node in ("hp-linux", "m910", "nec1"):
            db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                       (node, "online", recent, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        for node, session in (
            ("local", "ota-qa-hp-20261121"),
            ("hp-linux", "ota-qa-hp-20261121"),   # duplicate legacy alias
            ("hp-linux", "old-stale-20261101"),  # not actually open
            ("m910", "projectflow-observability-remote"),
        ):
            db.execute("INSERT INTO session_records (node_id,agent_type,status,deleted_at,"
                       "last_activity_at,last_seen_at,session_name,launch_command)"
                       " VALUES(?,?,?,?,?,?,?,?)",
                       (node, "shell", "ACTIVE", None, recent, recent, session,
                        "PRIVATE_COMMAND_TOKEN"))
    class FleetReader:
        def list_sessions(self):
            return {"covered_nodes": ["hp-linux", "m910", "nec1"],
                    "unreachable_nodes": [],
                    "sessions": [
                        {"node_id": "hp-linux", "session_name": "ota-qa-hp-20261121", "instance_hint": "11"},
                        {"node_id": "m910", "session_name": "projectflow-observability-remote", "instance_hint": "12"},
                        {"node_id": "nec1", "session_name": "zgh-autoreply-nec-20261122", "instance_hint": "13"},
                    ]}
    class Witness:
        reader = FleetReader()
        def snapshot(self, rows, *, now):
            assert len(rows) == 3
            return {("hp-linux", "ota-qa-hp-20261121"): {
                        "state": "IDLE", "evidence": "node_observed",
                        "observed_at": recent, "agent_type": "shell"},
                    ("m910", "projectflow-observability-remote"): {
                        "state": "RUNNING_VERIFIED", "evidence": "terminal_output_delta",
                        "observed_at": recent, "checkpoint_at": recent, "agent_type": "codex"},
                    ("nec1", "zgh-autoreply-nec-20261122"): {
                        "state": "WAITING_INPUT", "evidence": "node_observed",
                        "observed_at": recent, "agent_type": "claude"}}
    d = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    s = d["sessions"]
    assert s["open"] == 3 and s["displayed_count"] == 3
    assert s["hidden_count"] == 0 and s["proven_running"] == 1
    assert s["recent_activity_signals"] == 1 and s["recent_last_minute"] == 1
    assert [x["execution_state"] for x in s["items"]] == [
        "RUNNING_VERIFIED", "WAITING_INPUT", "IDLE"]
    assert s["items"][0]["node"] == "m910"
    assert s["items"][0]["session"] is None  # remotely discovered raw identity is private
    assert s["items"][0]["agent_type"] == "codex"
    assert s["observation_source"] == "terminal_mcp_authenticated_fleet"
    assert {i["label"]: i["open_sessions"] for i in d["nodes"]["items"]} == {
        "hp-linux": 1, "m910": 1, "nec1": 1}
    assert s["coverage"]["covered_nodes"] == ["hp-linux", "m910", "nec1"]
    assert "old-stale" not in json.dumps(d)
    assert "projectflow-observability-remote" not in json.dumps(d)
    assert "PRIVATE_COMMAND_TOKEN" not in json.dumps(d)


def test_incomplete_fleet_coverage_does_not_claim_old_remote_session_open(tmp_path):
    now = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        for node in ("hp-linux", "m910"):
            db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                       (node, "online", ts, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        for node, name in (("local", "ota-qa-hp-20261121"),
                           ("m910", "projectflow-observability-old")):
            db.execute("INSERT INTO session_records (node_id,agent_type,status,deleted_at,"
                       "last_activity_at,last_seen_at,session_name,launch_command)"
                       " VALUES(?,?,?,?,?,?,?,?)",
                       (node, "codex", "ACTIVE", None, ts, ts, name, "SECRET"))
    class Reader:
        def list_sessions(self):
            return {"covered_nodes": ["hp-linux"], "unreachable_nodes": ["m910"],
                    "sessions": [{"node_id": "hp-linux", "session_name": "ota-qa-hp-20261121"}]}
    class Monitor:
        reader = Reader()
        def snapshot(self, rows, *, now):
            return {("hp-linux", "ota-qa-hp-20261121"):
                    {"state":"IDLE","evidence":"node_observed","observed_at":ts}}
    d = detailed_snapshot(nodes, sessions, now=now, monitor=Monitor())
    assert d["sessions"]["open"] == 1
    assert d["sessions"]["proven_running"] == 0
    assert d["sessions"]["coverage"]["unreachable_nodes"] == ["m910"]
    assert "projectflow-observability-old" not in json.dumps(d)
    assert d["sessions"]["recent_activity_signals"] == 0  # heartbeat is not progress


def test_fleet_source_unavailable_does_not_count_stale_active_rows(tmp_path):
    now = datetime(2026, 11, 22, 0, 0, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux", "online", ts, "healthy", "EXECUTION_OK", "host", "ref"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records (node_id,agent_type,status,deleted_at,"
                   "last_activity_at,last_seen_at,session_name,launch_command)"
                   " VALUES(?,?,?,?,?,?,?,?)",
                   ("local", "codex", "ACTIVE", None, ts, ts,
                    "projectflow-observability-stale", "old command"))
    class UnreachableReader:
        def list_sessions(self):
            return {"covered_nodes": [], "unreachable_nodes": ["hp-linux"],
                    "sessions": []}
    class Monitor:
        reader = UnreachableReader()
        def snapshot(self, rows, *, now):
            assert not rows
            return {}
    data = detailed_snapshot(nodes, sessions, now=now, monitor=Monitor())
    assert data["sessions"]["open"] == 0
    assert data["sessions"]["coverage"]["unreachable_nodes"] == ["hp-linux"]
    assert data["sessions"]["proven_running"] == 0
    assert "projectflow-observability-stale" not in json.dumps(data)


def test_known_assignment_does_not_promote_unverified_execution(tmp_path):
    now = datetime(2026, 11, 22, 6, 0, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("m910", "online", ts, "healthy", "EXECUTION_OK", "host", "ref"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records (node_id,agent_type,status,deleted_at,"
                   "last_activity_at,last_seen_at,session_name,launch_command)"
                   " VALUES(?,?,?,?,?,?,?,?)",
                   ("m910", "codex", "ACTIVE", None, ts, ts, "projectflow-remote",
                    "internal command"))
    class Witness:
        def snapshot(self, rows, *, now):
            return {("m910", "projectflow-remote"): {
                "state": "OPEN_UNVERIFIED", "evidence": "registry_only",
                "observed_at": ts, "task_hint": "Hoàn thiện giám sát hoạt động agent",
                "task_source": "trusted_task_label"}}
    d = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    row = d["sessions"]["items"][0]
    assert row["task_hint"] == "Hoàn thiện giám sát hoạt động agent"
    assert row["task_source"] == "trusted_task_label"
    assert row["execution_state"] == "OPEN_UNVERIFIED"
    assert row["running_verified"] is None
    assert d["sessions"]["proven_running"] == 0
    assert "internal command" not in json.dumps(d)


def test_public_running_activity_hints_are_allowlisted_and_removed_on_idle(tmp_path):
    now = datetime(2026, 11, 22, 8, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux", "online", ts, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        for name in ("projectflow-running-proof", "projectflow-idle-proof"):
            db.execute("INSERT INTO session_records (node_id,agent_type,status,deleted_at,"
                       "last_activity_at,last_seen_at,session_name,launch_command)"
                       " VALUES(?,?,?,?,?,?,?,?)",
                       ("hp-linux", "codex", "ACTIVE", None, ts, ts, name,
                        "PRIVATE_COMMAND_TOKEN"))
    class Witness:
        def snapshot(self, rows, *, now):
            return {
                ("hp-linux", "projectflow-running-proof"): {
                    "state": "RUNNING_VERIFIED", "evidence": "agent_ui_busy",
                    "observed_at": ts, "checkpoint_at": ts,
                    "recent_actions": [
                        "Có dòng báo đang chạy kiểm thử",
                        "SECRET_PRIVATE_PASSWORD",
                        "Có dòng báo build hoặc biên dịch",
                    ]},
                ("hp-linux", "projectflow-idle-proof"): {
                    "state": "IDLE", "evidence": "node_observed",
                    "observed_at": ts, "recent_actions": [
                        "Có dòng báo đang chạy kiểm thử"
                    ]},
            }
    data = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    # Public session names may be masked; classify by verified state.
    run = next(x for x in data["sessions"]["items"]
               if x["execution_state"] == "RUNNING_VERIFIED")
    idle = next(x for x in data["sessions"]["items"]
                if x["execution_state"] == "IDLE")
    assert run["recent_actions"] == [
        "Có dòng báo đang chạy kiểm thử", "Có dòng báo build hoặc biên dịch"
    ]
    assert idle["recent_actions"] == []
    assert data["sessions"]["proven_running"] == 1
    assert "SECRET_PRIVATE_PASSWORD" not in json.dumps(data)
    assert "PRIVATE_COMMAND_TOKEN" not in json.dumps(data)


def test_visual_qa_cannot_be_mislabeled_novaretail_by_stale_task_binding(tmp_path):
    """Incident #75: task label from node must agree with known session project."""
    now = datetime(2026, 11, 23, 14, 10, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("dell-linux", "online", ts, "healthy", "EXECUTION_OK", "private", "secret"))
    name = "visual-fidelity-qa-p0-20261123"
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command) VALUES(?,?,?,?,?,?,?,?)",
                   ("dell-linux", "codex", "ACTIVE", None, ts, ts,
                    name, "PRIVATE_COMMAND_SECRET"))
    class Witness:
        def snapshot(self, rows, *, now):
            assert len(rows) == 1
            return {("dell-linux", name): {
                "state": "STALLED", "evidence": "node_observed",
                "observed_at": ts,
                "task_hint": "Kiểm thử NovaRetail",
                "task_source": "trusted_task_label",
            }}
    data = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    card = data["sessions"]["items"][0]
    assert card["project"] == "ProjectFlow"
    assert card["task_hint"] == "Đối chiếu độ chính xác giao diện theo thiết kế"
    assert card["task_source"] == "session_name_hint"
    assert card["task_conflict"] is True
    assert card["execution_state"] == "STALLED"
    assert card["running_verified"] is None
    assert data["sessions"]["proven_running"] == 0
    assert "Kiểm thử NovaRetail" not in json.dumps(data)
    assert "PRIVATE_COMMAND_SECRET" not in json.dumps(data)


def test_authenticated_dirty_worktree_only_reaches_public_as_boolean(tmp_path):
    now = datetime(2026,11,24,10,0,tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes,sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("dell-linux","online",ts,"healthy","EXECUTION_OK","PRIVATE_HOST","PRIVATE_TOKEN"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records(node_id,agent_type,status,deleted_at,"
                   "last_activity_at,last_seen_at,session_name,launch_command)"
                   " VALUES(?,?,?,?,?,?,?,?)",
                   ("dell-linux","claude","ACTIVE",None,ts,ts,
                    "zgh-s7-setup-kit-20261124","PRIVATE_COMMAND"))
    class Readback:
        def snapshot(self, rows, *, now):
            return {("dell-linux","zgh-s7-setup-kit-20261124"): {
              "state":"BUSY_UNVERIFIED","evidence":"agent_ui_busy","observed_at":ts,
              "agent_type":"claude","git_dirty":True,
              "resource":{"git":{"repo":"/PRIVATE/CUSTOMER","diff":"SECRET_DATA"}}}}
    d=detailed_snapshot(nodes,sessions,now=now,monitor=Readback())
    s=d["sessions"]["items"][0]
    assert s["execution_state"]=="BUSY_UNVERIFIED"
    assert s["git_dirty"] is True
    assert s["running_verified"] is None
    assert s["session"] is None  # unapproved raw session names stay private
    for forbidden in ("PRIVATE_COMMAND","PRIVATE/CUSTOMER","SECRET_DATA","PRIVATE_TOKEN"):
        assert forbidden not in json.dumps(d)



def test_generic_terminal_content_counts_as_activity_not_verified_progress(tmp_path):
    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    ts = now.isoformat()
    nodes, sessions = _dbs(tmp_path)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("hp-linux", "online", ts, "healthy", "EXECUTION_OK", "private", "secret"))
    with sqlite3.connect(sessions) as db:
        db.execute("INSERT INTO session_records("
                   "node_id,agent_type,status,deleted_at,last_activity_at,last_seen_at,"
                   "session_name,launch_command,last_known_state,last_checkpoint_at,"
                   "last_commit,git_branch) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("hp-linux", "codex", "ACTIVE", None, ts, ts,
                    "projectflow-observability-content-20261129", "SECRET_COMMAND", None, None, None, None))
    class Witness:
        def snapshot(self, rows, *, now):
            return {("hp-linux", "projectflow-observability-content-20261129"): {
                "state": "BUSY_UNVERIFIED", "evidence": "terminal_content_delta",
                "observed_at": ts, "activity_at": ts,
            }}
    d = detailed_snapshot(nodes, sessions, now=now, monitor=Witness())
    s = d["sessions"]["items"][0]
    assert s["execution_state"] == "BUSY_UNVERIFIED"
    assert s["running_verified"] is None
    assert s["last_checkpoint_at"] is None
    assert s["last_activity_at"] == ts
    assert s["evidence"] == "terminal_content_delta"
    assert d["sessions"]["proven_running"] == 0
    assert d["sessions"]["recent_activity_signals"] == 1
    assert d["sessions"]["recent_last_minute"] == 1
    assert "SECRET_COMMAND" not in json.dumps(d)


def test_m910_esp32_hardware_ota_running_is_visible_in_correct_project(tmp_path):
    """Live incident: Node-wrapped Codex was busy but misgrouped by its prefix."""
    from terminal_proof import TerminalProofMonitor
    now = datetime(2026, 11, 30, 4, 25, tzinfo=timezone.utc)
    nodes, sessions = _dbs(tmp_path)
    name = "m910-codex-esp32-ota-hw-acceptance-20261117"
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("m910", "online", now.isoformat(), "healthy",
                    "EXECUTION_OK", "private-host", "private-token"))
    class Reader:
        def list_sessions(self):
            return {"covered_nodes": ["m910"], "unreachable_nodes": [],
                    "sessions": [{"node_id": "m910", "session_name": name,
                                  "instance_hint": "123"}]}
        def __call__(self, node, session):
            assert (node, session) == ("m910", name)
            return {"state": "RUNNING", "allowed": True, "exists": True,
                    "input_required": False,
                    "reason": "agent CLI busy footer matched 'esc to interrupt' at bottom offset 4; current command is 'node'",
                    "last_output": "Private command output\n• Working (1m 47s • esc to interrupt)\n› Ask Codex to do anything\nGPT-6 default · workspace"}
    monitor = TerminalProofMonitor(Reader(), task_reader=lambda *_: None)
    d = detailed_snapshot(nodes, sessions, now=now, monitor=monitor)
    assert d["sessions"]["open"] == 1
    assert d["sessions"]["displayed_count"] == 1
    s = d["sessions"]["items"][0]
    assert s["node"] == "m910"
    assert s["project"] == "ESP32 Kiosk / OTA"
    assert s["task_hint"] == "Nghiệm thu OTA ESP32 trên phần cứng"
    assert s["task_source"] == "session_name_hint"
    assert s["execution_state"] == "BUSY_UNVERIFIED"
    assert s["agent_type"] == "codex"
    assert s["running_verified"] is None
    assert d["sessions"]["proven_running"] == 0
    assert s["session"] is None
    public = json.dumps(d)
    assert name not in public
    assert "Private command output" not in public


def test_esp32_m910_wrapped_agent_prefixes_and_specific_hint():
    from public_session_detail import classify_public_session
    for prefix in ("m910-codex-esp32-", "m910-claude-esp32-",
                   "m910-codex-esp-", "m910-claude-esp-", "esp32-"):
        item = classify_public_session(prefix + "ota-hw-acceptance-qa")
        assert item["project"] == "ESP32 Kiosk / OTA"
        assert item["task_hint"] == "Nghiệm thu OTA ESP32 trên phần cứng"
    private = classify_public_session("m910-codex-esp32-ota-private-token")
    assert private["session"] is None
    assert classify_public_session("unrelated-m910-codex-esp32-ota")["project"] == "Chưa phân loại"


def test_public_alias_follows_session_instance_across_sort_and_reuse(tmp_path, monkeypatch):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    nodes, sessions = _dbs(tmp_path)
    monkeypatch.setenv("PROJECTFLOW_PUBLIC_SESSION_ALIAS_KEY", "0123456789abcdef" * 4)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("dell-linux", "online", now.isoformat(), "healthy", "EXECUTION_OK", "", ""))
    with sqlite3.connect(sessions) as db:
        db.executemany(
            "INSERT INTO session_records(node_id,status,session_name,stable_session_id,last_activity_at) "
            "VALUES('dell-linux','ACTIVE',?,?,?)",
            [
                ("private-alpha", "private-instance-a", now.isoformat()),
                ("private-beta", "private-instance-b", (now - timedelta(seconds=5)).isoformat()),
            ],
        )

    def items():
        return detailed_snapshot(nodes, sessions, now=now)["sessions"]["items"]

    before = items()
    aliases = [row["session_alias"] for row in before]
    assert len(set(aliases)) == 2 and all(aliases)
    assert "private-" not in json.dumps(before)
    with sqlite3.connect(sessions) as db:
        db.execute("UPDATE session_records SET last_activity_at=? WHERE session_name='private-alpha'",
                   ((now - timedelta(seconds=10)).isoformat(),))
    assert [row["session_alias"] for row in items()] == aliases[::-1]
    with sqlite3.connect(sessions) as db:
        db.execute("UPDATE session_records SET generation=2 WHERE session_name='private-alpha'")
    assert items()[1]["session_alias"] not in aliases
    monkeypatch.delenv("PROJECTFLOW_PUBLIC_SESSION_ALIAS_KEY")
    assert all(row["session_alias"] is None for row in items())


def test_live_alias_requires_authenticated_pane_identity(tmp_path, monkeypatch):
    now = datetime(2026, 12, 2, tzinfo=timezone.utc)
    nodes, sessions = _dbs(tmp_path)
    monkeypatch.setenv("PROJECTFLOW_PUBLIC_SESSION_ALIAS_KEY", "0123456789abcdef" * 4)
    with sqlite3.connect(nodes) as db:
        db.execute("INSERT INTO nodes VALUES(?,?,?,?,?,?,?)",
                   ("dell-linux", "online", now.isoformat(), "healthy", "EXECUTION_OK", "", ""))

    class Reader:
        def list_sessions(self):
            return {"covered_nodes": ["dell-linux"], "sessions": [
                {"node_id": "dell-linux", "session_name": "private-live-pane", "instance_hint": "1796180000"},
            ]}

    class Monitor:
        reader = Reader()
        identity = None

        def snapshot(self, rows, now):
            return {("dell-linux", "private-live-pane"): {"_session_instance": self.identity}}

    monitor = Monitor()

    def item():
        return detailed_snapshot(nodes, sessions, now=now, monitor=monitor)["sessions"]["items"][0]

    assert item()["session_alias"] is None
    monitor.identity = "a" * 64
    before = item()
    assert before["session_alias"]
    assert monitor.identity not in json.dumps(before)
    monitor.identity = "b" * 64
    assert item()["session_alias"] != before["session_alias"]
    monitor.snapshot = lambda *args, **kwargs: {("dell-linux", "private-live-pane"): {
        "task_source": "trusted_task_label", "task_hint": "private arbitrary prompt",
    }}
    assert "private arbitrary prompt" not in json.dumps(item())



def test_public_link_contains_only_receipt_confidence_and_reviewed_private_route(tmp_path, monkeypatch):
    from terminal_proof import read_task_link

    nodes, sessions = _dbs(tmp_path)
    receipt_db = tmp_path / "receipts.db"
    instance = "c" * 64
    private_task = "dt_" + "a" * 16
    with sqlite3.connect(receipt_db) as db:
        db.execute("CREATE TABLE direct_tasks(session_instance TEXT, receipt TEXT, completed_at REAL, task_id TEXT)")
        db.execute("INSERT INTO direct_tasks VALUES (?, 'EXECUTION_ACCEPTED', NULL, ?)",
                   (instance, private_task))
    monkeypatch.setenv("PROJECTFLOW_STEWARD_TERMINAL_RECEIPTS_DB", str(receipt_db))
    assert read_task_link(instance) == "instance_matched"
    assert read_task_link("d" * 64) == "unlinked"
    with sqlite3.connect(receipt_db) as db:
        db.execute("UPDATE direct_tasks SET completed_at = 123")
    assert read_task_link(instance) == "unlinked"
    monkeypatch.setenv("PROJECTFLOW_STEWARD_PUBLIC_ORIGIN", "https://steward.example.com")
    rendered = detailed_snapshot(nodes, sessions)
    assert rendered["transport"]["private_task_view"] == "https://steward.example.com/steward/task-provenance"
    assert private_task not in json.dumps(rendered)
    monkeypatch.setenv("PROJECTFLOW_STEWARD_PUBLIC_ORIGIN", "https://steward.example.com?task=" + private_task)
    assert "private_task_view" not in detailed_snapshot(nodes, sessions)["transport"]
