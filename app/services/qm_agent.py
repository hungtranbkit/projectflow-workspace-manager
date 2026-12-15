from __future__ import annotations

import http.client
import ipaddress
import re
from urllib.parse import urlsplit


_DNS_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_NON_PUBLIC_SUFFIXES = (".localhost", ".local", ".internal", ".test", ".invalid", ".example")


def normalize_authorized_qm_origin(value: str | None) -> str | None:
    """Accept only an operator-configured HTTPS origin, never an arbitrary URL."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() != "https" or not host or port not in (None, 443):
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if parsed.netloc.endswith(":"):
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    host = host.lower()
    if host.endswith(".") or "." not in host or host.endswith(_NON_PUBLIC_SUFFIXES):
        return None
    try:
        host.encode("ascii")
        ipaddress.ip_address(host)
    except UnicodeEncodeError:
        return None
    except ValueError:
        pass
    else:
        return None
    labels = host.split(".")
    if any(not _DNS_LABEL.fullmatch(label) for label in labels):
        return None
    if len(labels[-1]) < 2:
        return None
    return f"https://{host}"


def qm_local_health_ok() -> bool:
    """Probe only QM's loopback web health endpoint; never follow redirects."""
    connection = http.client.HTTPConnection("127.0.0.1", 28082, timeout=1.5)
    try:
        connection.request("GET", "/healthz", headers={"Host": "127.0.0.1", "Connection": "close"})
        response = connection.getresponse()
        return response.status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        try:
            connection.close()
        except OSError:
            pass
