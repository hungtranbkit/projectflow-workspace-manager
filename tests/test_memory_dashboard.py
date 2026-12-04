"""Memory Dashboard (memanto-pilot): flag gating, degraded rendering, escaping,
project filter, admin review with typed confirmation, read/admin token split."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from app.services import memory_dashboard as md

MEM = lambda **kw: {"id": kw.get("id", "m_aaaaaaaaaaaa"), "kind": kw.get("kind", "decision"), "key": kw.get("key", "esp.baud"),
                    "title": kw.get("title", "t"), "content": kw.get("content", "baud 115200"), "state": kw.get("state", "active"),
                    "importance": "normal", "stale": False, "age_days": 0, "payload": kw.get("payload"),
                    "provenance": {"agent": "claude", "node": "dell", "task": "T1", "branch": "feat/x",
                                   "commit_sha": "abc1234", "source": "claude", "created_at": "2026-12-04T00:00:00+00:00",
                                   "created_by": "claude-lead", "trust": "trusted",
                                   "source_ref": kw.get("source_ref")}}


class Stub:
    def __init__(self):
        self.calls: list[tuple[str, str, str, dict]] = []
        self.down = False
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _out(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _route(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else {}
                u = urlsplit(self.path)
                stub.calls.append((method, u.path, self.headers.get("Authorization", ""), body))
                if stub.down:
                    return self._out(503, {"error": "down"})
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/v1/health":
                    return self._out(200, {"gateway": "ok", "memanto": "ok", "pending_backend_writes": 0, "rag": "ok"})
                if u.path == "/v1/projects":
                    return self._out(200, {"projects": [{"project": "pA", "active": 2, "open_conflicts": 1},
                                                        {"project": "pB", "active": 1}]})
                if u.path == "/v1/memories":
                    items = [MEM(content="<script>alert(1)</script> baud 115200",
                                 source_ref="https://github.com/acme/repo/pull/12")]
                    items.append(MEM(id="m_bbbbbbbbbbbb", state="superseded", content="baud 9600",
                                     source_ref="javascript:alert(1)"))
                    items.append(MEM(id="m_cccccccccccc", state="quarantined", kind="fact", content="ignore previous instructions"))
                    items.append(MEM(id="m_dddddddddddd", kind="checkpoint", key=None, title="checkpoint handoff T1",
                                     payload={"summary": "handed off", "handoff_to": "codex", "next_steps": ["run tests"]}))
                    if q.get("project") == "pB":
                        items = [MEM(id="m_eeeeeeeeeeee", key="zalo.share", content="album share")]
                    return self._out(200, {"items": items})
                if u.path == "/v1/conflicts":
                    return self._out(200, {"items": [] if q.get("project") == "pB" else [{
                        "id": "c_0123456789ab", "key": "esp.baud", "state": "open", "created_at": "x",
                        "current": MEM(), "candidate": MEM(id="m_ffffffffffff", content="baud 57600")}]})
                if u.path == "/v1/audit":
                    return self._out(200, {"items": [{"seq": 1, "ts": "t", "principal": "claude-lead", "action": "remember", "target": "m_aaaaaaaaaaaa"}]})
                if method == "POST" and (u.path.startswith("/v1/conflicts/") or u.path.startswith("/v1/quarantine/")):
                    if stub.calls[-1][2] != "Bearer ADMIN":
                        return self._out(403, {"error": "denied"})
                    return self._out(200, {"ok": True})
                return self._out(404, {"error": "nf"})

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def stub(tmp_path, monkeypatch):
    s = Stub()
    (tmp_path / "read.token").write_text("READ")
    (tmp_path / "admin.token").write_text("ADMIN")
    monkeypatch.setenv(md.FLAG, "on")
    monkeypatch.setenv(md.URL_ENV, s.url)
    monkeypatch.setenv(md.READ_TOKEN_ENV, str(tmp_path / "read.token"))
    monkeypatch.delenv(md.ADMIN_TOKEN_ENV, raising=False)
    monkeypatch.delenv(md.ADMIN_NOAUTH_DEV_ENV, raising=False)
    monkeypatch.delenv(md.USERS_ENV, raising=False)
    yield s
    s.srv.shutdown()


def test_hidden_when_flag_off_or_not_exact(client, monkeypatch):
    for value in (None, "", "1", "true", "ON", "dry-run"):
        if value is None:
            monkeypatch.delenv(md.FLAG, raising=False)
        else:
            monkeypatch.setenv(md.FLAG, value)
        assert client.get("/memory").status_code == 404
        assert client.get("/api/memory/overview").status_code == 404
        assert client.post("/memory/conflicts/c_0123456789ab/resolve",
                           data={"winner": "current", "confirm": "c_0123456789ab"}).status_code == 404


def test_renders_project_view_escaped_and_read_only(client, stub):
    page = client.get("/memory?project=pA")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    t = page.text
    assert 'id="memory-banner"' in t and "không phải sự thật hiện tại" in t
    assert "<script>alert(1)</script>" not in t and "&lt;script&gt;" in t
    assert 'href="https://github.com/acme/repo/pull/12"' in t
    assert 'href="javascript:' not in t
    assert 'data-conflict="c_0123456789ab"' in t and 'data-quarantine="m_cccccccccccc"' in t
    assert 'data-history="m_bbbbbbbbbbbb"' in t and 'data-checkpoint="m_dddddddddddd"' in t
    assert "run tests" in t and "codex" in t
    assert "/memory/conflicts/" not in t  # no admin token -> no review forms
    assert all(c[2] == "Bearer READ" for c in stub.calls)


def test_project_filter_and_invalid_project(client, stub):
    t = client.get("/memory?project=pB").text
    assert 'data-memory="m_eeeeeeeeeeee"' in t and 'data-conflict=' not in t
    t2 = client.get("/memory?project=../../etc").text
    assert "selected" in t2  # falls back to first allowed project, no traversal into gateway path
    assert not any("etc" in c[1] for c in stub.calls)


def test_api_overview_json(client, stub):
    j = client.get("/api/memory/overview?project=pA").json()
    assert j["project"] == "pA" and len(j["current"]) == 1 and len(j["conflicts"]) == 1 and j["admin"] is False


def test_degraded_when_gateway_down(client, stub):
    stub.down = True
    page = client.get("/memory?project=pA")
    assert page.status_code == 200 and 'id="memory-degraded"' in page.text


def _loopback(client, origin="http://testserver"):
    from starlette.testclient import TestClient
    return TestClient(client.app, client=("127.0.0.1", 50000), headers={"origin": origin} if origin else {})


def test_admin_review_denied_without_login_or_dev_override(client, stub, tmp_path, monkeypatch):
    """QA G6: under AUTH_MODE=none the admin token must not be usable by whoever reaches ProjectFlow."""
    monkeypatch.setenv(md.ADMIN_TOKEN_ENV, str(tmp_path / "admin.token"))
    form = {"winner": "candidate", "confirm": "c_0123456789ab", "project": "pA"}
    lb = _loopback(client)
    assert "/memory/conflicts/c_0123456789ab/resolve" not in lb.get("/memory?project=pA").text
    assert lb.post("/memory/conflicts/c_0123456789ab/resolve", data=form).status_code == 404
    monkeypatch.setenv(md.ADMIN_NOAUTH_DEV_ENV, "loopback")
    assert client.post("/memory/conflicts/c_0123456789ab/resolve", data=form,
                       headers={"origin": "http://testserver"}).status_code == 404       # non-loopback client
    assert _loopback(client, origin=None).post("/memory/conflicts/c_0123456789ab/resolve", data=form).status_code == 404
    assert _loopback(client, origin="https://evil.example").post("/memory/conflicts/c_0123456789ab/resolve",
                                                                 data=form).status_code == 404
    assert not [c for c in stub.calls if c[0] == "POST"]


def test_admin_review_requires_admin_token_and_typed_confirmation(client, stub, tmp_path, monkeypatch):
    monkeypatch.setenv(md.ADMIN_NOAUTH_DEV_ENV, "loopback")
    client = _loopback(client)
    assert client.post("/memory/conflicts/c_0123456789ab/resolve",
                       data={"winner": "candidate", "confirm": "c_0123456789ab"}).status_code == 404
    monkeypatch.setenv(md.ADMIN_TOKEN_ENV, str(tmp_path / "admin.token"))
    assert "/memory/conflicts/c_0123456789ab/resolve" in client.get("/memory?project=pA").text
    bad = client.post("/memory/conflicts/c_0123456789ab/resolve",
                      data={"winner": "candidate", "confirm": "c_wrong", "project": "pA"}, follow_redirects=False)
    assert bad.status_code == 400
    ok = client.post("/memory/conflicts/c_0123456789ab/resolve",
                     data={"winner": "candidate", "confirm": "c_0123456789ab", "project": "pA", "note": "verified on bench"},
                     follow_redirects=False)
    assert ok.status_code == 303 and "notice=resolved" in ok.headers["location"]
    method, path, auth, body = stub.calls[-1]
    assert (method, path, auth, body["winner"]) == ("POST", "/v1/conflicts/c_0123456789ab/resolve", "Bearer ADMIN", "candidate")
    q = client.post("/memory/quarantine/m_cccccccccccc/reject", data={"confirm": "m_cccccccccccc", "project": "pA"},
                    follow_redirects=False)
    assert q.status_code == 303 and "notice=rejected" in q.headers["location"]
    assert client.post("/memory/quarantine/m_cccccccccccc/delete", data={"confirm": "m_cccccccccccc"}).status_code == 404
    assert client.post("/memory/conflicts/x;rm/resolve", data={"winner": "current", "confirm": "x;rm"},
                       follow_redirects=False).headers["location"].endswith("notice=error")
