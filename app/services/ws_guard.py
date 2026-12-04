"""Admission checks for the agent-session WebSocket (/ws/sessions/{sid}).

The socket forwards keystrokes into a real agent PTY, so it needs the same
protection as a state-changing HTTP route, applied *before* the handshake is
accepted:

* Origin: a browser always sends Origin on a WebSocket handshake. If one is
  sent it must name exactly the Host the request reached (scheme http/https).
  A cross-site page can therefore never attach (cross-site WebSocket
  hijacking). A client that sends no Origin is not a browser page and cannot
  be driven cross-site; it still has to pass authentication below.
* DNS rebinding (AUTH_MODE=none only): with no login, Origin==Host is not
  enough, because a page on a rebound name sends a matching pair. The Host
  must be an IP literal, ``localhost``, a single-label name (``dell``) or a
  Tailscale MagicDNS name (``*.ts.net``) -- names whose DNS an outside page
  cannot point at this host -- or a name the operator lists in
  PROJECTFLOW_WS_ALLOWED_HOSTS (comma separated), e.g. a tunnel hostname. Checked only when
  an Origin is sent: rebinding needs a browser, and a browser sends one. Under
  AUTH_MODE=required the session cookie is the boundary and a rebound name
  never carries it.

Pure functions only; the route decides what to do with the verdict.
"""
from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit


def _split_host(value: str) -> tuple[str, str]:
    """'Host' header -> (hostname lower-cased, port or '')."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return "", ""
        host, rest = value[1:end], value[end + 1:]
        return host, rest[1:] if rest.startswith(":") else ""
    if value.count(":") == 1:
        host, port = value.split(":", 1)
        return host, port
    return value, ""


def origin_verdict(origin: str | None, host: str | None) -> str | None:
    """None when acceptable, else a refusal code."""
    if origin is None:
        return None
    if not host:
        return "HOST_MISSING"
    try:
        parts = urlsplit(origin.strip())
    except ValueError:
        return "CROSS_ORIGIN_REFUSED"
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return "CROSS_ORIGIN_REFUSED"
    if parts.netloc.lower() != host.strip().lower():
        return "CROSS_ORIGIN_REFUSED"
    return None


def _allowed_names() -> set[str]:
    raw = os.getenv("PROJECTFLOW_WS_ALLOWED_HOSTS", "")
    return {item.strip().lower().rstrip(".") for item in raw.split(",") if item.strip()}


def host_verdict_without_login(host: str | None) -> str | None:
    """AUTH_MODE=none rebinding guard. None when acceptable."""
    name, _port = _split_host(host or "")
    name = name.rstrip(".")
    if not name:
        return "HOST_NOT_ALLOWED"
    if name == "localhost" or "." not in name or name.endswith(".ts.net"):
        return None
    try:
        ipaddress.ip_address(name)
        return None
    except ValueError:
        pass
    return None if name in _allowed_names() else "HOST_NOT_ALLOWED"


_AUDIT_EVERY_SECONDS = 60.0
_last_audit: dict[tuple[int, str], float] = {}


def should_audit(sid: int, reason: str, now: float) -> bool:
    """At most one refusal event per (session, reason) per minute, so an
    unauthenticated client cannot flood workspace_events."""
    key = (sid, reason)
    if now - _last_audit.get(key, float("-inf")) < _AUDIT_EVERY_SECONDS:
        return False
    if len(_last_audit) > 4096:
        _last_audit.clear()
    _last_audit[key] = now
    return True
