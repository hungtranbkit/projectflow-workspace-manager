#!/usr/bin/env bash
# Agentic Factory DEV preview: start|stop|status|mint|logs
#
# Two transient user units (never the production terminal-mcp-http / PF 8765):
#   af-dev-tmcp : TMCP /pf/mcp DEV receiver   127.0.0.1:${AF_DEV_TMCP_PORT:-18871}
#   af-dev-pf   : ProjectFlow DEV dashboard   127.0.0.1:${AF_DEV_PF_PORT:-18872}
# Everything (state, DBs, ledger, repos, token) lives under AF_DEV_ROOT; tmux uses
# the private socket af-dev-agentic-factory. Loopback only; no tunnel is opened.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PF_SRC="${AF_DEV_PF_SRC:-$(cd "$here/../.." && pwd)}"
TMCP_SRC="${AF_DEV_TMCP_SRC:-$HOME/worktrees/tmcp-pf-surface-dev-20261206}"
TMCP_PY="${AF_DEV_TMCP_PY:-$HOME/workspace/terminal-mcp/.venv/bin/python}"
PF_PY="${AF_DEV_PF_PY:-$HOME/.local/share/agentic-factory-dev/pf-venv/bin/python}"
ROOT="${AF_DEV_ROOT:-$HOME/.local/share/agentic-factory-dev/runtime}"
TMCP_PORT="${AF_DEV_TMCP_PORT:-18871}"
PF_PORT="${AF_DEV_PF_PORT:-18872}"
SOCKET="af-dev-agentic-factory"
PRINCIPAL="projectflow-supervisor-dev"
CREDS_DB="$ROOT/tmcp-state/terminal-mcp/pf-service-credentials.db"
TOKEN="$ROOT/secrets/pf-dev.token"

for p in "$TMCP_PORT" "$PF_PORT"; do
  case "$p" in 8765|8766|8767|8768) echo "REFUSED: production port $p" >&2; exit 2;; esac
done

mint() {
  mkdir -p "$ROOT/secrets" "$ROOT/tmcp-state/terminal-mcp"; chmod 700 "$ROOT/secrets"
  if [[ -s "$TOKEN" ]]; then echo "TOKEN_PRESENT $TOKEN (0600; use rotate to replace)"; return 0; fi
  (cd "$TMCP_SRC" && XDG_STATE_HOME="$ROOT/tmcp-state" PYTHONPATH="$TMCP_SRC" \
    "$TMCP_PY" -m terminal_mcp.pf_service_token mint "$PRINCIPAL" --out "$TOKEN" --db "$CREDS_DB")
  chmod 600 "$TOKEN"; echo "MINTED staging token for $PRINCIPAL -> $TOKEN (secret not printed)"
}

start() {
  mkdir -p "$ROOT"/{work,pf,tmcp-state,logs}
  [[ -s "$TOKEN" ]] || mint
  if ! systemctl --user is-active -q af-dev-tmcp; then
    systemd-run --user --unit=af-dev-tmcp --collect -p WorkingDirectory="$TMCP_SRC" \
      -E AF_DEV_ROOT="$ROOT" -E XDG_STATE_HOME="$ROOT/tmcp-state" -E TERMINAL_MCP_TMUX_SOCKET="$SOCKET" \
      -E TERMINAL_MCP_PF_SURFACE_PORT="$TMCP_PORT" -E TERMINAL_MCP_PF_SERVICE_CREDENTIALS_DB="$CREDS_DB" \
      -E TERMINAL_MCP_PF_SURFACE_PRINCIPALS="$PRINCIPAL=pf.supervise+pf.status" \
      -E TERMINAL_MCP_PF_FENCE=1 -E TERMINAL_MCP_PF_FENCE_AUTHORITIES="projectflow-supervisor=$PRINCIPAL" \
      -E PYTHONPATH="$TMCP_SRC" -E PATH="/usr/local/bin:/usr/bin:/bin" \
      "$TMCP_PY" "$PF_SRC/scripts/agentic_factory_dev/tmcp_dev_surface.py"
  fi
  if ! systemctl --user is-active -q af-dev-pf; then
    systemd-run --user --unit=af-dev-pf --collect -p WorkingDirectory="$PF_SRC" \
      -E WORKSPACE_MANAGER_ROOT="$ROOT/work" -E WORKSPACE_MANAGER_WORKTREE_ROOT="$ROOT/work/.worktrees" \
      -E WORKSPACE_MANAGER_DB="$ROOT/pf/projectflow-dev.db" -E WORKSPACE_MANAGER_STATE_DIR="$ROOT/pf/state" \
      -E WORKSPACE_MANAGER_HOST=127.0.0.1 -E WORKSPACE_MANAGER_PORT="$PF_PORT" \
      -E PROJECTFLOW_AGENTIC_FACTORY_DEV=1 -E AF_DEV_ROOT="$ROOT" \
      -E AF_DEV_TMCP_URL="http://127.0.0.1:$TMCP_PORT/pf/mcp" -E AF_DEV_TOKEN_FILE="$TOKEN" \
      -E AF_DEV_TMUX_SOCKET="$SOCKET" -E AF_DEV_NODE_LABEL="dell-linux (DEV TMCP 127.0.0.1:$TMCP_PORT)" \
      -E PATH="/usr/local/bin:/usr/bin:/bin" \
      "$PF_PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PF_PORT"
  fi
  for i in $(seq 1 60); do
    curl -fsS -o /dev/null "http://127.0.0.1:$PF_PORT/agentic-factory" 2>/dev/null && break; sleep 1
  done
  status
}

stop() {
  systemctl --user stop af-dev-pf af-dev-tmcp 2>/dev/null || true
  tmux -L "$SOCKET" kill-server 2>/dev/null || true
  echo "STOPPED (state kept under $ROOT)"
}

status() {
  for u in af-dev-tmcp af-dev-pf; do printf '%-12s %s\n' "$u" "$(systemctl --user is-active $u || true)"; done
  echo "dashboard: http://127.0.0.1:$PF_PORT/agentic-factory"
  echo "receiver : http://127.0.0.1:$TMCP_PORT/pf/mcp"
}

case "${1:-status}" in
  start) start;; stop) stop;; status) status;; mint) mint;;
  logs) journalctl --user -u af-dev-tmcp -u af-dev-pf -n "${2:-80}" --no-pager;;
  *) echo "usage: $0 start|stop|status|mint|logs [n]" >&2; exit 2;;
esac
