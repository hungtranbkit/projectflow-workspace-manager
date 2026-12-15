"""Nonprivileged E2E canary for ProjectFlow native Shell mode on THIS host.

Isolated: own temp root/DB/state, loopback port, own uvicorn process. Never
uses sudo; only signals processes this script started (the uvicorn child and
the shells it spawns, through the product's own stop route)."""
import asyncio, json, os, re, signal, subprocess, sys, tempfile, time, socket
from pathlib import Path
import httpx, websockets

BRANCH = Path(sys.argv[1]).resolve()
PY = sys.argv[2]
OUT = Path(sys.argv[3])
sys.path.insert(0, str(BRANCH))
from tests.workspace_contract import workspace_contract  # V2 TaskDispatchGate needs spec link + contract
PORT = int(os.environ.get("PF_SHELL_CANARY_PORT", "18765"))  # override if 18765 is taken
BASE = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": BASE}
work = Path(tempfile.mkdtemp(prefix="pf-shell-canary-"))
root = work / "root"; repo = root / "canary-repo"; repo.mkdir(parents=True)
for args in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "canary@example.invalid"],
             ["git", "config", "user.name", "Canary"]):
    subprocess.run(args, cwd=repo, check=True)
(repo / "README.md").write_text("canary\n")
(repo / "PROJECT.yaml").write_text("schema_version: 1\nproject: {code: canary}\nsource: {root: .}\ncommands:\n  preflight: {command: 'true'}\n  test: {command: 'true'}\nci: {required: [preflight, test]}\n")
subprocess.run(["git", "add", "."], cwd=repo, check=True)
subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
env = {**os.environ, "WORKSPACE_MANAGER_ROOT": str(root), "WORKSPACE_MANAGER_DB": str(work / "pf.db"),
       "WORKSPACE_MANAGER_STATE_DIR": str(work / "state"), "WORKSPACE_MANAGER_HOST": "127.0.0.1",
       "WORKSPACE_MANAGER_PORT": str(PORT), "PROJECTFLOW_SHELL_SESSIONS": "1", "PROJECTFLOW_SHELL_MAX_SESSIONS": "2",
       "PROJECTFLOW_NODE_ID": socket.gethostname(), "PYTHONPATH": str(BRANCH)}
evidence = {"host": socket.gethostname(), "uid": os.getuid(), "branch_dir": str(BRANCH),
            "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=BRANCH, capture_output=True, text=True).stdout.strip(),
            "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "checks": []}


def check(name, ok, detail=""):
    evidence["checks"].append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f" -- {detail}" if detail else ""), flush=True)


def serve():
    p = subprocess.Popen([PY, "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1", "--port", str(PORT)],
                         cwd=BRANCH, env=env, stdout=open(work / "server.log", "ab"), stderr=subprocess.STDOUT,
                         start_new_session=True)
    for _ in range(150):
        try:
            if httpx.get(BASE + "/health", timeout=1).status_code < 500:
                return p
        except httpx.HTTPError:
            time.sleep(0.2)
    raise SystemExit("server did not start")


def stop_server(p):
    os.killpg(p.pid, signal.SIGTERM)
    p.wait(timeout=20)


async def recv_until(ws, pred, timeout=15):
    end = time.monotonic() + timeout
    while True:
        msg = await asyncio.wait_for(ws.recv(), max(0.1, end - time.monotonic()))
        if pred(msg):
            return msg


def is_status(msg):
    return isinstance(msg, str) and '"exit_status"' in msg


async def ws_probe(sid, token):
    url = f"ws://127.0.0.1:{PORT}/ws/shell/{sid}"
    async with websockets.connect(url, additional_headers=ORIGIN, subprotocols=["pf-shell.v1", f"pf-token.{token}"]) as ws:
        hello = json.loads(await ws.recv())
        check("ws hello", hello["type"] == "hello" and hello["session_id"] == sid, json.dumps(hello))
        await ws.send(b"echo canary-$((6*7)) uid=$(id -u) cwd=$(pwd) tty=$(tty)\r")
        out = await recv_until(ws, lambda m: isinstance(m, bytes) and b"canary-42" in m and b"uid=" in m)
        check("native bash I/O", True, re.search(rb"canary-42 uid=\d+ cwd=\S+", out).group(0).decode())
        evidence["tty"] = re.search(rb"tty=(\S+)", out).group(1).decode() if re.search(rb"tty=(\S+)", out) else None
        st = json.loads(await recv_until(ws, is_status)); check("exit status 0", st["rc"] == 0, str(st))
        await ws.send(b"(exit 3)\r")
        st = json.loads(await recv_until(ws, is_status)); check("exit status 3", st["rc"] == 3, str(st))
        await ws.send(json.dumps({"type": "input", "id": 7, "data": "false\r"}))
        await recv_until(ws, lambda m: isinstance(m, str) and '"ack"' in m)
        st = json.loads(await recv_until(ws, is_status)); check("mobile input frame + status 1", st["rc"] == 1, str(st))
        await ws.send(b"sleep 30\r"); await asyncio.sleep(0.7)
        await ws.send(json.dumps({"type": "cancel"}))
        c = json.loads(await recv_until(ws, lambda m: isinstance(m, str) and '"cancelled"' in m))
        st = json.loads(await recv_until(ws, is_status))
        check("cancel -> SIGINT 130", c["method"] == "SIGINT_FOREGROUND" and st["rc"] == 130, f"{c} {st}")
        await ws.send(b"sleep 1000 & echo BG=$!\r")
        bg = await recv_until(ws, lambda m: isinstance(m, bytes) and re.search(rb"BG=\d+", m))
        await recv_until(ws, is_status)
        return int(re.search(rb"BG=(\d+)", bg).group(1))


async def refused(url, headers, token):
    try:
        async with websockets.connect(url, additional_headers=headers, subprotocols=["pf-shell.v1", f"pf-token.{token}"]) as ws:
            await asyncio.wait_for(ws.recv(), 5)
        return None
    except websockets.exceptions.ConnectionClosed as e:
        return e.rcvd.code if e.rcvd else None
    except websockets.exceptions.InvalidStatus as e:
        return e.response.status_code


def gone(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] == "X"
    except FileNotFoundError:
        return True


def main():
    server = serve()
    try:
        c = httpx.Client(base_url=BASE, headers=ORIGIN, timeout=20)
        r = c.post("/api/repositories", data={"repo_path": str(repo), "repo_name": "canary", "default_branch": "main"})
        rid = [x for x in c.get("/api/repositories").json() if x["repo_name"] == "canary"][0]["id"]
        r = c.post("/api/tasks/create", data={"title": "shell canary", "repository_id": rid, "agent": "codex",
                                              "sandbox_profile": "NONE", "risk_profile": "LOW",
                                              **workspace_contract("shell canary")}, follow_redirects=False)
        assert r.status_code == 303, f"task create refused: {r.status_code} {r.text[:300]}"
        tid = int(r.headers["location"].rsplit("/", 1)[1])
        wid = c.get(f"/api/tasks/{tid}").json()["workspaces"][0]["id"]
        page = c.get(f"/workspaces/{wid}").text
        check("dashboard label + Open Shell button", "Open Shell" in page and "Native Shell" in page)
        check("Codex mode still offered", "Codex" in page)
        st = c.get(f"/api/workspaces/{wid}/shell/status").json()
        check("status: node + capacity", st["enabled"] and st["node_id"] == socket.gethostname() and not st["runs_as_root"],
              json.dumps({k: st[k] for k in ("node_id", "max_sessions", "mem_available_mb", "runs_as_root")}))
        r = c.post(f"/api/workspaces/{wid}/shell", headers={"accept": "application/json", "Origin": "http://evil.example"})
        check("cross-origin start refused", r.status_code == 403, r.text)
        r = c.post(f"/api/workspaces/{wid}/shell", data={"node": "m910"}, headers={"accept": "application/json"})
        check("other node refused (fail closed)", r.status_code == 400 and r.json()["code"] == "NODE_NOT_AVAILABLE", r.json()["code"])
        sid = c.post(f"/api/workspaces/{wid}/shell", headers={"accept": "application/json"}).json()["session_id"]
        html = c.get(f"/workspaces/{wid}/shell/{sid}").text
        token = re.search(r"'pf-token\.' \+ \"([^\"]+)\"", html).group(1)
        check("shell page: labels + mobile input", all(s in html for s in ("Native Shell", "Gửi + Enter", "Copy selection", "Cancel (Ctrl-C)")))
        bg = asyncio.run(ws_probe(sid, token))
        info = c.get(f"/api/workspaces/{wid}/shell/{sid}").json()
        check("disconnect keeps shell running", info["session"]["status"] == "RUNNING" and info["viewers"] == 0,
              json.dumps({k: info["session"][k] for k in ("status", "command_count", "last_command_exit", "cancel_count")}))
        wsurl = f"ws://127.0.0.1:{PORT}/ws/shell/{sid}"
        check("ws wrong token refused", asyncio.run(refused(wsurl, ORIGIN, "nope")) in (4403, 403))
        check("ws cross-origin refused", asyncio.run(refused(wsurl, {"Origin": "http://evil.example"}, token)) in (4403, 403))
        sid2 = c.post(f"/api/workspaces/{wid}/shell", headers={"accept": "application/json"}).json()["session_id"]
        r = c.post(f"/api/workspaces/{wid}/shell", headers={"accept": "application/json"})
        check("capacity cap 2 -> third refused 429", r.status_code == 429, r.json()["code"])
        shell_pids = [c.get(f"/api/workspaces/{wid}/shell/{s}").json()["session"]["pid"] for s in (sid, sid2)]
        stops = [c.post(f"/api/workspaces/{wid}/shell/{s}/stop", headers={"accept": "application/json"}).json() for s in (sid, sid2)]
        check("stop answers with final outcome", all(x["status"] == "EXITED" and x["stop_reason"] == "STOPPED_BY_USER" for x in stops), json.dumps(stops))
        deadline = time.time() + 10
        while time.time() < deadline and not all(gone(p) for p in shell_pids + [bg]):
            time.sleep(0.2)
        check("stop cleans shells + background job", all(gone(p) for p in shell_pids + [bg]), f"pids={shell_pids} bg={bg}")
        final = c.get(f"/api/workspaces/{wid}/shell/{sid}").json()["session"]
        if final["status"] != "EXITED":
            holders = []
            for pd in Path("/proc").iterdir():
                if not pd.name.isdigit():
                    continue
                try:
                    for f in (pd / "fd").iterdir():
                        t = os.readlink(f)
                        if t == evidence.get("tty") or t == "/dev/ptmx":
                            holders.append((int(pd.name), (pd / "comm").read_text().strip(), t, (pd / "stat").read_text().split()[5]))
                except OSError:
                    pass
            print("DIAG tty", evidence.get("tty"), "server pid", server.pid, "holders", sorted(set(holders)))
            try:
                print(subprocess.run(["py-spy", "dump", "--pid", str(server.pid)], capture_output=True, text=True).stdout[-3000:])
            except OSError:
                pass
        check("final row", final["status"] == "EXITED" and final["stop_reason"] == "STOPPED_BY_USER",
              json.dumps({k: final[k] for k in ("status", "exit_code", "stop_reason", "command_count", "last_command_exit")}))
        sid3 = c.post(f"/api/workspaces/{wid}/shell", headers={"accept": "application/json"}).json()["session_id"]
        pid3 = c.get(f"/api/workspaces/{wid}/shell/{sid3}").json()["session"]["pid"]
    finally:
        stop_server(server)
    deadline = time.time() + 10
    while time.time() < deadline and not gone(pid3):
        time.sleep(0.2)
    check("server shutdown leaves no shell behind", gone(pid3), f"pid={pid3}")
    server = serve()
    try:
        c = httpx.Client(base_url=BASE, headers=ORIGIN, timeout=20)
        row = c.get(f"/api/workspaces/{wid}/shell/{sid3}").json()["session"]
        check("restart reconciles to LOST (never RUNNING)", row["status"] == "LOST", row["status"])
    finally:
        stop_server(server)
    log = (work / "server.log").read_text(errors="replace")
    check("attach token never in access log", "pf-token" not in log and "token=" not in log)
    import sqlite3
    db = sqlite3.connect(work / "pf.db")
    evidence["audit_events"] = [r for r in db.execute(
        "SELECT entity_id, action, details FROM workspace_events WHERE entity_type='shell' ORDER BY id")]
    evidence["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    evidence["all_ok"] = all(c["ok"] for c in evidence["checks"])
    OUT.write_text(json.dumps(evidence, indent=2))
    print("ALL_OK" if evidence["all_ok"] else "SOME_FAILED", OUT)


main()
