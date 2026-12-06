# Cross-repo HTTP E2E: PF bridge -> TMCP `/pf/mcp` (real verifier) -> real tmux (disposable)

This is not collected by PF's suite. It runs from a TMCP checkout carrying #174, and it uses TMCP's `tests/conftest.py` for a private tmux socket and a temp `XDG_STATE_HOME`.

```
cp scripts/e2e_pf_surface/test_e2e_pf_surface_http.py <tmcp>/tests/
cd <tmcp> && PYTHONPATH=<tmcp>:<pf> python -m pytest -q tests/test_e2e_pf_surface_http.py
```

**What is real:**
- uvicorn on `127.0.0.1:<random>`, serving `/pf/mcp` (#174);
- `PfServiceTokenVerifier` over a staging `ServiceCredentialStore`, with random tokens minted by the admin CLI into 0600 files;
- the MCP SDK streamable-HTTP client sending `Authorization: Bearer`;
- PF `pf_surface_turn`, `TmcpDispatchBridge`, D1 leases on a real PF `Database`;
- the `build_mcp()` DirectTaskSupervisor and DirectTaskLoop;
- TerminalService on tmux, and git.

**What is injected:**
- response loss after the receiver acted, which happens in the client `turn`.

Nothing sets an auth context in process.

**Cases covered:**
- authenticated dispatch reaches DONE once, with exact commit evidence;
- missing, wrong or revoked tokens, a status-only scope and an unbound principal all fail to dispatch, with 0 commits;
- a lost ACK followed by a TMCP + `/pf/mcp` restart, then a reconcile, gives exactly one commit;
- takeover: the old holder is superseded, the deposed holder gets no fence, and a replay of the old generation gets `FENCE_STALE`.
