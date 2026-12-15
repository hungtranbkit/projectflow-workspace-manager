"""HTTP/WebSocket surface for native Shell sessions and the privileged
operations gate. Kept out of app/main.py so the Codex/Claude routes stay
untouched. main.py only constructs the services and calls
register_shell_routes().

Authorization
- Every route is nested under /api/workspaces/{wid}/ (or the workspace page)
  and carries the existing require_role()/require_read_role() dependency,
  so the B0.3/B1 route sweeps see it. AUTH_MODE=required: ADMIN in the
  organization that owns the workspace (a shell is full service-user
  command execution, more than a MEMBER's Builder controls), plus the
  existing CSRF check on mutations.
- AUTH_MODE=none (single-user): allowed only when ProjectFlow is bound to
  loopback AND the request comes from loopback. A same-origin check stands
  in for the missing CSRF token. Anything else fails closed with
  SHELL_REQUIRES_AUTH.
- WebSocket: the same authorization, an Origin that must match Host
  (cross-site WebSocket hijacking), and a per-session attach token. The
  token is issued only inside the authorized same-origin page; only its
  SHA-256 is stored.
- AUTH_MODE=none also requires a loopback Host header (127.0.0.1, ::1 or
  localhost). Origin == Host alone does not stop DNS rebinding: a page on
  evil.example re-resolved to 127.0.0.1 sends Origin and Host that match.
- Ownership: a shell belongs to the actor that started it (started_by).
  Only that actor receives the attach token, attaches or cancels; stop is
  also open to an organization OWNER so a runaway shell can be ended.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import threading
from urllib.parse import urlsplit

from fastapi import Depends, Form, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.requests import HTTPConnection

from app.services.authz_service import ROLE_LEVEL
from app.services.privileged_ops import APPROVER_ROLE, REQUESTER_ROLE, PrivilegedError, PrivilegedOpsService
from app.services.shell_sessions import ShellError, ShellSessionService, strip_markers

SHELL_ROLE = "ADMIN"
MAX_FRAME = 64 * 1024
# Output sends queued to one viewer before it counts as stalled. PTY chunks
# are <= 4 KiB, so this bounds per-viewer pending output to about 1 MiB.
MAX_PENDING_SENDS = 256


class BoundedSender:
    """Schedules WebSocket sends from the PTY reader thread onto the event
    loop with a cap on sends that have not completed yet. A viewer that stops
    reading is disconnected (close 1013) instead of letting queued sends grow
    without bound; the shell itself keeps running and can be reattached."""

    def __init__(self, loop, close, limit: int = MAX_PENDING_SENDS):
        self._loop, self._close, self._limit = loop, close, limit
        self._lock = threading.Lock()
        self.pending = 0
        self.overflowed = False

    def _done(self, _fut) -> None:
        with self._lock:
            self.pending -= 1

    def submit(self, make_coro) -> bool:
        with self._lock:
            if self.overflowed:
                return False
            if self.pending >= self._limit:
                self.overflowed = True
                overflow = True
            else:
                self.pending += 1
                overflow = False
        if overflow:
            try:
                asyncio.run_coroutine_threadsafe(self._close(), self._loop)
            except RuntimeError:
                pass
            return False
        try:
            fut = asyncio.run_coroutine_threadsafe(make_coro(), self._loop)
        except RuntimeError:
            with self._lock:
                self.pending -= 1
            return False
        fut.add_done_callback(self._done)
        return True


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def host_is_loopback(conn: HTTPConnection) -> bool:
    """The Host header names a loopback address or localhost (any port)."""
    host = conn.headers.get("host") or ""
    if not host:
        return False
    try:
        name = urlsplit("//" + host).hostname
    except ValueError:
        return False
    return _is_loopback(name)


def origin_matches_host(conn: HTTPConnection) -> bool:
    """Origin (when sent) must name exactly this Host. Browsers always send
    Origin on WebSocket handshakes and cross-site POSTs."""
    origin = conn.headers.get("origin")
    host = conn.headers.get("host")
    if origin:
        if origin == "null" or not host:
            return False
        return urlsplit(origin).netloc.lower() == host.lower()
    return conn.headers.get("sec-fetch-site") in (None, "same-origin", "none")


WS_SUBPROTOCOL = "pf-shell.v1"
WS_TOKEN_PREFIX = "pf-token."


def attach_token_from(websocket: WebSocket) -> str | None:
    """The attach token travels as a Sec-WebSocket-Protocol entry
    ("pf-token.<token>"), never in the URL, so access logs never see it."""
    for item in (websocket.headers.get("sec-websocket-protocol") or "").split(","):
        item = item.strip()
        if item.startswith(WS_TOKEN_PREFIX):
            return item[len(WS_TOKEN_PREFIX):] or None
    return None


def register_shell_routes(app, *, settings, db, render, templates, current_user, authz_service, org_service,
                          agent_row, require_role, require_read_role,
                          shells: ShellSessionService, privileged: PrivilegedOpsService):

    # ---- authorization helpers -------------------------------------------
    # require_role()/require_read_role() (Depends on every route) do the
    # hosted-mode org/role/CSRF work and are no-ops under AUTH_MODE=none.
    # local_guard() is the extra single-user-mode gate on top of them.
    def local_guard(conn: HTTPConnection, *, mutation: bool) -> str:
        if settings.auth_mode == "required":
            user = current_user(conn)
            if not user:
                raise HTTPException(401, "AUTHENTICATION_REQUIRED")
            if not shells.policy.hosted_enabled:
                # A tenant ADMIN is not, by that role, trusted with the
                # service account; the host operator must opt in separately.
                raise ShellError("SHELL_HOSTED_DISABLED",
                                 "Shells run as the ProjectFlow service account; hosted mode needs the "
                                 "host operator's separate PROJECTFLOW_SHELL_HOSTED=1 opt-in", 403)
            return f"user:{user['id']}"
        client = conn.client.host if conn.client else None
        if not (_is_loopback(settings.host) and _is_loopback(client)):
            raise ShellError("SHELL_REQUIRES_AUTH",
                             "Without AUTH_MODE=required, shells are only available on a loopback-bound "
                             "ProjectFlow from the same machine", 403)
        if not host_is_loopback(conn):
            # DNS rebinding: the browser is on loopback but the page's origin
            # (and so Host) is a foreign name. Reads are refused too, because
            # the shell page carries the attach token.
            raise ShellError("HOST_NOT_LOOPBACK", "Host header must be a loopback address", 403)
        if mutation and not origin_matches_host(conn):
            raise ShellError("CROSS_ORIGIN_REFUSED", "cross-origin request refused", 403)
        return "local-single-user"

    def is_org_owner(conn: HTTPConnection, wid: int) -> bool:
        if settings.auth_mode != "required":
            return False
        user = current_user(conn)
        org_ids = authz_service.resolve_organization_ids("workspace", wid) if user else []
        return bool(org_ids) and all(
            (role := org_service.member_role(org_id, user["id"])) and ROLE_LEVEL[role] >= ROLE_LEVEL["OWNER"]
            for org_id in org_ids)

    def require_owner_of(row: dict, actor: str, *, conn: HTTPConnection | None = None,
                         allow_org_owner: bool = False) -> None:
        if row["started_by"] == actor:
            return
        if allow_org_owner and conn is not None and is_org_owner(conn, row["workspace_id"]):
            return
        raise ShellError("SHELL_NOT_OWNER", "This shell belongs to another user", 403)

    def ws_authorize(websocket: WebSocket, wid: int) -> str:
        """WebSockets get no Depends() guard in this app: same rules inline.
        Origin must match Host in every auth mode (cross-site WebSocket
        hijacking), not only in single-user mode."""
        if not origin_matches_host(websocket):
            raise ShellError("CROSS_ORIGIN_REFUSED", "cross-origin WebSocket refused", 403)
        actor = local_guard(websocket, mutation=True)
        if settings.auth_mode == "required":
            user = current_user(websocket)
            org_ids = authz_service.resolve_organization_ids("workspace", wid)
            if not org_ids:
                raise HTTPException(404)
            for org_id in org_ids:
                role = org_service.member_role(org_id, user["id"])
                if not role or ROLE_LEVEL[role] < ROLE_LEVEL[SHELL_ROLE]:
                    raise HTTPException(403, "INSUFFICIENT_ROLE")
        return actor

    def shell_row(wid: int, sid: int) -> dict:
        row = shells.row(sid)
        if not row or row["workspace_id"] != wid:
            raise HTTPException(404)
        return row

    def public_row(row: dict) -> dict:
        hidden = {"attach_token_sha256", "transcript_tail"}
        return {k: v for k, v in row.items() if k not in hidden}

    def wants_json(request: Request) -> bool:
        return "application/json" in (request.headers.get("accept") or "")

    @app.exception_handler(ShellError)
    async def _shell_error(request, exc: ShellError):
        return JSONResponse({"ok": False, "code": exc.code, "message": str(exc)}, status_code=exc.http_status)

    @app.exception_handler(PrivilegedError)
    async def _privileged_error(request, exc: PrivilegedError):
        return JSONResponse({"ok": False, "code": exc.code, "message": str(exc)}, status_code=exc.http_status)

    # Template helpers so workspace/live pages can show Shell sessions
    # without changing their route handlers.
    def _shell_ui(wid: int | None = None) -> dict:
        info = {"enabled": shells.policy.enabled and (settings.auth_mode != "required" or shells.policy.hosted_enabled), "node_id": shells.policy.node_id, "sessions": []}
        if wid is not None and info["enabled"]:
            info["sessions"] = shells.list_for_workspace(wid)
        return info

    templates.env.globals["shell_ui"] = _shell_ui
    # The Live Agents overview has no per-tenant filter for shells, so it
    # lists them only in single-user mode. Hosted users reach their shells
    # from the workspace page, which is authorized per organization.
    templates.env.globals["shell_live"] = lambda: [] if settings.auth_mode == "required" else shells.list_live()

    ADMIN_W = require_role("workspace", "wid", SHELL_ROLE)
    ADMIN_R = require_read_role("workspace", "wid", SHELL_ROLE)

    # ---- shell routes ----------------------------------------------------
    @app.get("/api/workspaces/{wid}/shell/status")
    def shell_status(request: Request, wid: int, _authz: None = Depends(ADMIN_R)):
        local_guard(request, mutation=False)
        return {"ok": True, **shells.status()}

    @app.post("/api/workspaces/{wid}/shell")
    async def start_shell(request: Request, wid: int, node: str = Form(""), _authz: None = Depends(ADMIN_W)):
        actor = local_guard(request, mutation=True)
        w = agent_row(wid)
        if w.get("status") == "CLOSED":
            raise ShellError("WORKSPACE_CLOSED", "Workspace is closed", 409)
        sid = shells.start(workspace_id=wid, task_id=w.get("task_id"), cwd=w["worktree_path"], actor=actor,
                           surface="web", client_addr=request.client.host if request.client else None,
                           node_id=node or None)
        db.event("agent", wid, "SHELL_SESSION_STARTED", f"shell={sid} actor={actor}")
        if wants_json(request):
            return {"ok": True, "session_id": sid, "url": f"/workspaces/{wid}/shell/{sid}"}
        return RedirectResponse(f"/workspaces/{wid}/shell/{sid}", 303)

    @app.get("/workspaces/{wid}/shell/{sid}")
    def shell_page(request: Request, wid: int, sid: int, _authz: None = Depends(ADMIN_R)):
        actor = local_guard(request, mutation=False)
        row = shell_row(wid, sid)
        w = agent_row(wid)
        live = shells.get(sid)
        # Only the starting actor's page carries the attach token.
        response = render(request, "shell_session.html", w=w, s=row,
                          attach_token=(live.attach_token if live and not live.closed
                                        and row["started_by"] == actor else None),
                          # A finished shell's transcript can hold typed or printed secrets:
                          # only its starter (or an org OWNER) may read it.
                          transcript=None if live or not (row["started_by"] == actor or is_org_owner(request, wid))
                          else strip_markers(row["transcript_tail"].encode()).decode("utf-8", "replace"))
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/api/workspaces/{wid}/shell/{sid}")
    def shell_api(request: Request, wid: int, sid: int, _authz: None = Depends(ADMIN_R)):
        local_guard(request, mutation=False)
        row = shell_row(wid, sid)
        live = shells.get(sid)
        return {"ok": True, "session": public_row(row), "viewers": live.viewer_count() if live else 0}

    @app.post("/api/workspaces/{wid}/shell/{sid}/cancel")
    async def shell_cancel(request: Request, wid: int, sid: int, _authz: None = Depends(ADMIN_W)):
        actor = local_guard(request, mutation=True)
        require_owner_of(shell_row(wid, sid), actor)
        return {"ok": True, "method": shells.cancel(sid, actor)}

    @app.post("/api/workspaces/{wid}/shell/{sid}/stop")
    async def shell_stop(request: Request, wid: int, sid: int, _authz: None = Depends(ADMIN_W)):
        actor = local_guard(request, mutation=True)
        require_owner_of(shell_row(wid, sid), actor, conn=request, allow_org_owner=True)
        stopped = shells.stop(sid, actor)
        # Bounded, non-blocking wait so the answer reflects the outcome
        # (SIGHUP, then SIGKILL after the grace period) rather than "asked".
        live = shells.get(sid)
        deadline = asyncio.get_running_loop().time() + shells.policy.stop_grace_seconds + 2.0
        while live is not None and not live.closed and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)
        # on_exit updates the row from the PTY reader thread; one event-loop
        # yield is not enough under load, so wait (bounded) for it to land.
        final = shells.row(sid)
        settle = asyncio.get_running_loop().time() + 2.0
        while (live is not None and live.closed and final["status"] in ("STARTING", "RUNNING")
               and asyncio.get_running_loop().time() < settle):
            await asyncio.sleep(0.02)
            final = shells.row(sid)
        if wants_json(request):
            return {"ok": True, "stopping": stopped, "status": final["status"], "exit_code": final["exit_code"],
                    "stop_reason": final["stop_reason"]}
        return RedirectResponse(f"/workspaces/{wid}/shell/{sid}", 303)

    @app.websocket("/ws/shell/{sid}")
    async def shell_ws(websocket: WebSocket, sid: int):
        row = shells.row(sid)
        try:
            if not row:
                raise HTTPException(404)
            actor = ws_authorize(websocket, row["workspace_id"])
            require_owner_of(row, actor)
        except (HTTPException, ShellError) as exc:
            if row:
                shells.audit(sid, "SHELL_ATTACH_REFUSED",
                             f"reason={getattr(exc, 'code', None) or getattr(exc, 'detail', 'DENIED')} "
                             f"client={websocket.client.host if websocket.client else '-'}")
            await websocket.close(code=4403)
            return
        if not shells.verify_attach_token(sid, attach_token_from(websocket)):
            shells.audit(sid, "SHELL_ATTACH_REFUSED", f"actor={actor} client={websocket.client.host if websocket.client else '-'}")
            await websocket.close(code=4403)
            return
        live = shells.get(sid)
        await websocket.accept(subprotocol=WS_SUBPROTOCOL)
        if not live or live.closed:
            await websocket.send_json({"type": "exit", "exit_code": row["exit_code"], "status": row["status"],
                                       "reason": row["stop_reason"]})
            await websocket.close()
            return
        loop = asyncio.get_running_loop()

        sender = BoundedSender(loop, lambda: websocket.close(code=1013))

        def send_chunk(chunk: bytes):
            sender.submit(lambda: websocket.send_bytes(chunk))

        def send_event(event: dict):
            text = json.dumps(event)
            sender.submit(lambda: websocket.send_text(text))

        client = websocket.client.host if websocket.client else "-"
        shells.audit(sid, "SHELL_ATTACHED", f"actor={actor} client={client}")
        tail = live.subscribe(send_chunk, send_event)
        try:
            await websocket.send_json({"type": "hello", "session_id": sid, "node_id": row["node_id"],
                                       "command_count": row["command_count"], "last_command_exit": row["last_command_exit"]})
            if tail:
                await websocket.send_bytes(tail)
            while True:
                msg = await websocket.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                if data is not None:
                    if len(data) > MAX_FRAME:
                        await websocket.send_json({"type": "error", "code": "FRAME_TOO_LARGE"})
                        continue
                    try:
                        live.write(data)
                        shells.record_input(sid)
                    except ShellError:
                        break
                    continue
                text = msg.get("text")
                if text is None:
                    continue
                try:
                    ctl = json.loads(text)
                except ValueError:
                    continue
                kind = ctl.get("type") if isinstance(ctl, dict) else None
                if kind == "resize":
                    try:
                        live.resize(int(ctl.get("rows", 24)), int(ctl.get("cols", 80)))
                    except (TypeError, ValueError):
                        pass
                elif kind == "cancel":
                    try:
                        await websocket.send_json({"type": "cancelled", "method": shells.cancel(sid, actor)})
                    except ShellError:
                        break
                elif kind == "input" and isinstance(ctl.get("data"), str):
                    payload = ctl["data"].encode("utf-8")
                    if len(payload) > MAX_FRAME:
                        await websocket.send_json({"type": "error", "code": "FRAME_TOO_LARGE", "id": ctl.get("id")})
                        continue
                    try:
                        live.write(payload)
                        shells.record_input(sid)
                        await websocket.send_json({"type": "ack", "id": ctl.get("id")})
                    except ShellError:
                        break
        except WebSocketDisconnect:
            pass
        finally:
            live.unsubscribe(send_chunk, send_event)
            shells.audit(sid, "SHELL_DETACHED", f"actor={actor} client={client}")

    # ---- privileged operations (default off, fail closed) ---------------
    def _privileged_user(request: Request, wid: int, min_role: str) -> dict:
        """Privileged requests need a real identity: under AUTH_MODE=none
        they are refused outright (no separate approver can exist)."""
        user = current_user(request) if settings.auth_mode == "required" else None
        if not user:
            raise PrivilegedError("PRIVILEGED_REQUIRES_AUTH",
                                  "Separate requester/approver identities need AUTH_MODE=required", 403)
        _require_hosted_opt_in()
        return user

    def _require_hosted_opt_in() -> None:
        """Privileged operations only exist in hosted mode; like shells they
        also need the host operator's PROJECTFLOW_SHELL_HOSTED=1 opt-in."""
        if not shells.policy.hosted_enabled:
            raise PrivilegedError("SHELL_HOSTED_DISABLED",
                                  "Hosted shells and privileged operations need the host operator's separate "
                                  "PROJECTFLOW_SHELL_HOSTED=1 opt-in", 403)

    def _privileged_row(wid: int, rid: int) -> dict:
        row = db.one("SELECT id,workspace_id FROM privileged_requests WHERE id=?", (rid,))
        if not row or row["workspace_id"] != wid:
            raise HTTPException(404)
        return row

    OWNER_W = require_role("workspace", "wid", APPROVER_ROLE)
    REQUESTER_W = require_role("workspace", "wid", REQUESTER_ROLE)

    @app.get("/api/workspaces/{wid}/privileged/status")
    def privileged_status(request: Request, wid: int, _authz: None = Depends(require_read_role("workspace", "wid", REQUESTER_ROLE))):
        if settings.auth_mode == "required" and not current_user(request):
            raise HTTPException(401, "AUTHENTICATION_REQUIRED")
        if settings.auth_mode == "required":
            _require_hosted_opt_in()
        return {"ok": True, **privileged.status(), "requests": privileged.list_for_workspace(wid)}

    @app.post("/api/workspaces/{wid}/privileged-requests")
    async def privileged_request(request: Request, wid: int, operation: str = Form(...), params: str = Form("{}"),
                                 reason: str = Form(""), _authz: None = Depends(REQUESTER_W)):
        user = _privileged_user(request, wid, REQUESTER_ROLE)
        agent_row(wid)
        try:
            parsed = json.loads(params)
        except ValueError:
            raise PrivilegedError("PARAMS_INVALID", "params must be a JSON object", 400)
        rid = privileged.request(workspace_id=wid, operation=operation, params=parsed, reason=reason, user_id=user["id"])
        return {"ok": True, "request_id": rid, "status": "PENDING"}

    @app.post("/api/workspaces/{wid}/privileged-requests/{rid}/approve")
    async def privileged_approve(request: Request, wid: int, rid: int, _authz: None = Depends(OWNER_W)):
        user = _privileged_user(request, wid, APPROVER_ROLE)
        _privileged_row(wid, rid)
        out = privileged.decide(rid, approve=True, user_id=user["id"])
        return {"ok": True, "status": out["status"], "expires_at": out["expires_at"]}

    @app.post("/api/workspaces/{wid}/privileged-requests/{rid}/deny")
    async def privileged_deny(request: Request, wid: int, rid: int, _authz: None = Depends(OWNER_W)):
        user = _privileged_user(request, wid, APPROVER_ROLE)
        _privileged_row(wid, rid)
        out = privileged.decide(rid, approve=False, user_id=user["id"])
        return {"ok": True, "status": out["status"]}

    @app.post("/api/workspaces/{wid}/privileged-requests/{rid}/execute")
    async def privileged_execute(request: Request, wid: int, rid: int, _authz: None = Depends(REQUESTER_W)):
        user = _privileged_user(request, wid, REQUESTER_ROLE)
        _privileged_row(wid, rid)
        out = privileged.execute(rid, user_id=user["id"])
        return {"ok": out["status"] == "EXECUTED", "status": out["status"], "exit_code": out["exit_code"],
                "output": out["output_redacted"], "output_sha256": out["output_sha256"]}
