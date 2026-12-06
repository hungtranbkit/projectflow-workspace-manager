"""Serve the ProjectFlow DEV dashboard on loopback, plus (optionally) this
host's own Tailscale address for private iPhone access.

Refused unless: the extra bind is a tailnet (100.64.0.0/10) address that is
actually assigned to this host, never 0.0.0.0/::, and AUTH_MODE=required
(session sign-in + CSRF) whenever anything beyond loopback is bound.
The TMCP /pf/mcp receiver is never exposed: it stays on its own loopback port.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import sys

TAILNET = ipaddress.ip_network("100.64.0.0/10")
PRODUCTION_PORTS = {8765, 8766, 8767, 8768}


_SECRET_QUERY = re.compile(r"((?:token|nonce|csrf_token)=)[^&\s\"']+", re.I)


class RedactQuerySecrets(logging.Filter):
    """Access-log redaction: single-use sign-in tokens arrive as ?token=..."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(_SECRET_QUERY.sub(r"\1<redacted>", a) if isinstance(a, str) else a
                                for a in record.args)
        if isinstance(record.msg, str):
            record.msg = _SECRET_QUERY.sub(r"\1<redacted>", record.msg)
        return True


def _refuse(msg: str) -> None:
    print(f"REFUSED: {msg}", file=sys.stderr)
    sys.exit(2)


def _bound(host: str, port: int) -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((host, port))
    s.listen(128)
    s.set_inheritable(True)
    return s


def main() -> int:
    port = int(os.environ.get("WORKSPACE_MANAGER_PORT", "0"))
    if port in PRODUCTION_PORTS or not 1024 <= port <= 65535:
        _refuse("non-production WORKSPACE_MANAGER_PORT required")
    extra = os.environ.get("AF_DEV_TAILNET_BIND", "").strip()
    hosts = ["127.0.0.1"]
    if extra:
        try:
            addr = ipaddress.ip_address(extra)
        except ValueError:
            _refuse("AF_DEV_TAILNET_BIND must be an IP address")
        if addr not in TAILNET:
            _refuse("AF_DEV_TAILNET_BIND must be a tailnet 100.64.0.0/10 address (never 0.0.0.0 / LAN / public)")
        if os.environ.get("WORKSPACE_MANAGER_AUTH_MODE", "none").strip().lower() != "required":
            _refuse("a tailnet bind needs WORKSPACE_MANAGER_AUTH_MODE=required (sign-in + CSRF)")
        hosts.append(str(addr))
    socks = [_bound(h, port) for h in hosts]  # fails (and systemd retries) until the tailnet IP exists

    import uvicorn
    config = uvicorn.Config("app.main:app", log_level="info", proxy_headers=False)
    server = uvicorn.Server(config)
    config.load()  # configures uvicorn loggers; attach the filter after
    for name in ("uvicorn.access", "uvicorn.error", ""):
        logging.getLogger(name).addFilter(RedactQuerySecrets())
    print(f"AF_DEV_PF_READY {' '.join(f'http://{h}:{port}' for h in hosts)}", flush=True)
    server.run(sockets=socks)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
