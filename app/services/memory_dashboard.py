"""Memory Dashboard adapter over the memanto-pilot governance gateway (dev pilot).

Boundaries, by design:
- Feature flag PROJECTFLOW_MEMORY_DASHBOARD must be exactly "on"; anything
  else (default) hides every route (404) -- that is also the rollback.
- Reads use a read-only gateway principal. Admin review (conflict resolution,
  quarantine release/reject) uses a separate admin principal token file and is
  only offered when that file is configured; the gateway re-checks the role.
- Memory is shown as history with provenance, never as live truth. Nothing
  here dispatches, edits code or grants permissions.
- Gateway text is untrusted data: rendered through Jinja autoescape only; links
  are emitted only for https://github.com/<owner>/<repo>/(pull|issues)/<n>.
- Bounded: 3 s timeout, no retry loops in the request path; on failure the
  page renders a degraded banner instead of hanging.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FLAG = "PROJECTFLOW_MEMORY_DASHBOARD"
MODE_ON = "on"
URL_ENV = "PROJECTFLOW_MEMORY_GATEWAY_URL"
READ_TOKEN_ENV = "PROJECTFLOW_MEMORY_READ_TOKEN_FILE"
ADMIN_TOKEN_ENV = "PROJECTFLOW_MEMORY_ADMIN_TOKEN_FILE"
TIMEOUT = 3.0
PROJECT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}\Z")
ID_RE = re.compile(r"[cm]_[0-9a-f]{8,32}\Z")
GH_LINK_RE = re.compile(r"https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/(?:pull|issues)/\d{1,7}\Z")


class GatewayError(Exception):
    def __init__(self, code: str, status: int = 503):
        super().__init__(code)
        self.code = code
        self.status = status


def mode() -> str:
    return MODE_ON if os.environ.get(FLAG, "").strip() == MODE_ON else "off"


def _token(env: str) -> str | None:
    path = os.environ.get(env, "").strip()
    if not path:
        return None
    try:
        tok = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return tok or None


def configured() -> bool:
    return bool(os.environ.get(URL_ENV, "").strip()) and _token(READ_TOKEN_ENV) is not None


ADMIN_NOAUTH_DEV_ENV = "PROJECTFLOW_MEMORY_ADMIN_NOAUTH_DEV"
USERS_ENV = "PROJECTFLOW_MEMORY_DASHBOARD_USERS"


def user_allowed(email: str | None) -> bool:
    """AUTH_MODE=required: memory spans every project/org, so only users explicitly listed
    (comma-separated emails, case-insensitive) may open it. Empty/unset = nobody (secure default)."""
    allowed = {e.strip().lower() for e in os.getenv(USERS_ENV, "").split(",") if e.strip()}
    return bool(email) and email.strip().lower() in allowed


def admin_enabled(auth_required: bool = False) -> bool:
    """Admin review acts with the gateway ADMIN token, so it needs a real login
    (AUTH_MODE=required). Without auth it is only allowed by an explicit dev override
    (PROJECTFLOW_MEMORY_ADMIN_NOAUTH_DEV=loopback); the route then also requires a
    loopback client. The typed-id confirmation is NOT access control."""
    if not (configured() and _token(ADMIN_TOKEN_ENV) is not None):
        return False
    return auth_required or os.getenv(ADMIN_NOAUTH_DEV_ENV, "").strip() == "loopback"


def valid_project(p: str | None) -> bool:
    return bool(p) and bool(PROJECT_RE.match(p))


def _call(method: str, path: str, *, admin: bool = False, body: dict | None = None,
          query: dict | None = None) -> dict:
    base = os.environ.get(URL_ENV, "").strip().rstrip("/")
    tok = _token(ADMIN_TOKEN_ENV if admin else READ_TOKEN_ENV)
    if not base or not tok:
        raise GatewayError("NOT_CONFIGURED", 503)
    url = base + path + ("?" + urllib.parse.urlencode(query) if query else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        code = {401: "GATEWAY_UNAUTHORIZED", 403: "GATEWAY_DENIED", 404: "NOT_FOUND"}.get(e.code, "GATEWAY_ERROR")
        raise GatewayError(code, e.code if e.code in (403, 404) else 502)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise GatewayError("GATEWAY_UNREACHABLE", 503)


def safe_link(ref: str | None) -> str | None:
    return ref if ref and GH_LINK_RE.match(ref) else None


def overview(project: str | None, admin: bool = False) -> dict:
    """Everything the page needs in one bounded pass. Never raises."""
    out: dict = {"status": "ok", "health": None, "projects": [], "project": None, "admin": bool(admin)}  # caller decides: token + mode + client eligibility
    try:
        out["health"] = _call("GET", "/v1/health")
        out["projects"] = _call("GET", "/v1/projects").get("projects", [])
    except GatewayError as e:
        out.update(status="degraded", error=e.code)
        return out
    if not project and out["projects"]:
        project = out["projects"][0]["project"]
    if not valid_project(project):
        return out
    out["project"] = project
    try:
        q = {"project": project}
        mems = _call("GET", "/v1/memories", query={**q, "limit": 300}).get("items", [])
        out["current"] = [m for m in mems if m["state"] == "active" and m["kind"] in ("decision", "fact")]
        out["history"] = [m for m in mems if m["state"] in ("superseded", "rejected", "expired")]
        out["checkpoints"] = [m for m in mems if m["kind"] == "checkpoint" and m["state"] == "active"][:20]
        out["work"] = [m for m in mems if m["kind"] in ("bug", "fix", "test", "next_step") and m["state"] == "active"][:50]
        out["quarantined"] = [m for m in mems if m["state"] == "quarantined"]
        out["pending"] = [m for m in mems if m["state"] == "pending_review"]
        out["conflicts"] = _call("GET", "/v1/conflicts", query=q).get("items", [])
        out["audit"] = _call("GET", "/v1/audit", query={**q, "limit": 50}).get("items", [])
    except GatewayError as e:
        out.update(status="degraded", error=e.code)
    for group in ("current", "history", "checkpoints", "work", "quarantined", "pending"):
        for m in out.get(group, []):
            m["link"] = safe_link((m.get("provenance") or {}).get("source_ref"))
    return out


def resolve_conflict(conflict_id: str, winner: str, note: str) -> dict:
    if not ID_RE.match(conflict_id or "") or winner not in ("current", "candidate"):
        raise GatewayError("INVALID", 400)
    return _call("POST", f"/v1/conflicts/{conflict_id}/resolve", admin=True,
                 body={"winner": winner, "note": (note or "")[:300]})


def review_quarantine(memory_id: str, action: str, note: str) -> dict:
    if not ID_RE.match(memory_id or "") or action not in ("release", "reject"):
        raise GatewayError("INVALID", 400)
    return _call("POST", f"/v1/quarantine/{memory_id}/{action}", admin=True, body={"note": (note or "")[:300]})
