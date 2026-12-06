"""PF client for TMCP /pf/mcp (AUTHENTICATED_WRITE_SURFACE_ABSENT): the bridge's
`turn(args)` maps to the surface's three tools; any other action never
reaches the transport. The real-HTTP E2E lives in scripts/e2e_pf_surface."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.services.tmcp_dispatch_bridge import PF_SURFACE_TOOLS, pf_surface_turn


class Client:
    def __init__(self):
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(isError=False, structuredContent={"status": "OK", "tool": name},
                               content=[SimpleNamespace(type="text", text=json.dumps({"status": "OK", "tool": name}))])


@pytest.mark.parametrize("action", sorted(PF_SURFACE_TOOLS))
def test_each_bridge_action_is_its_own_tool(action):
    client = Client()
    args = {"action": action, "idempotency_key": "pf:1:1:0", "target": "t", "text": "x", "args": {"fence": {}}}
    asyncio.run(pf_surface_turn(client)(args))
    name, sent = client.calls[0]
    assert name == action and "action" not in sent and sent["idempotency_key"] == "pf:1:1:0"


@pytest.mark.parametrize("action", ["send", "shell", "create_session", "send_keys", None])
def test_any_other_action_never_reaches_the_surface(action):
    client = Client()
    reply = asyncio.run(pf_surface_turn(client)({"action": action, "text": "rm -rf /"}))
    assert reply["error"] == "PF_SURFACE_ACTION_UNSUPPORTED" and client.calls == []
