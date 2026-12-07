#!/usr/bin/env bash
# Agentic Factory DEV preview: install|uninstall|start|stop|restart|status|logs|mint|login-link|register-project|update-units
#
# Persistent systemd USER units (never the production terminal-mcp-http / PF 8765):
#   af-dev-tmux : private tmux server, socket af-dev-agentic-factory (holds agent sessions)
#   af-dev-tmcp : TMCP /pf/mcp DEV receiver, 127.0.0.1:${AF_DEV_TMCP_PORT:-18871} (loopback only, never exposed)
#   af-dev-pf   : ProjectFlow DEV dashboard, 127.0.0.1:18872 + this host's tailnet IP :18872
#                 (AUTH_MODE=required: sign-in + CSRF on every Agentic Factory route)
# All state lives under AF_DEV_ROOT; secrets are 0600. No tunnel, no 0.0.0.0, no Access change.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PF_SRC="${AF_DEV_PF_SRC:-$(cd "$here/../.." && pwd)}"
TMCP_SRC="${AF_DEV_TMCP_SRC:-$HOME/worktrees/tmcp-pf-surface-dev-20261206}"
TMCP_PY="${AF_DEV_TMCP_PY:-$HOME/workspace/terminal-mcp/.venv/bin/python}"
PF_PY="${AF_DEV_PF_PY:-$HOME/.local/share/agentic-factory-dev/pf-venv/bin/python}"
ROOT="${AF_DEV_ROOT:-$HOME/.local/share/agentic-factory-dev/runtime}"
TMCP_PORT="${AF_DEV_TMCP_PORT:-18871}"
PF_PORT="${AF_DEV_PF_PORT:-18872}"
TAILNET_IP="${AF_DEV_TAILNET_BIND-$(tailscale ip -4 2>/dev/null | head -1 || true)}"
SOCKET="af-dev-agentic-factory"
PRINCIPAL="projectflow-supervisor-dev"
CREDS_DB="$ROOT/tmcp-state/terminal-mcp/pf-service-credentials.db"
TOKEN="$ROOT/secrets/pf-dev.token"
PF_ENV="$ROOT/secrets/pf-dev.env"
ADMIN_EMAIL="${AF_DEV_ADMIN_EMAIL:-admin@af-dev.invalid}"
UNIT_DIR="$HOME/.config/systemd/user"
UNITS=(af-dev-tmux af-dev-tmcp af-dev-pf)
PATH_ENV="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"

for p in "$TMCP_PORT" "$PF_PORT"; do
  case "$p" in 8765|8766|8767|8768) echo "REFUSED: production port $p" >&2; exit 2;; esac
done

secrets_init() {
  mkdir -p "$ROOT"/{work,pf,tmcp-state/terminal-mcp,logs,secrets}; chmod 700 "$ROOT/secrets"
  if [[ ! -s "$TOKEN" ]]; then
    (cd "$TMCP_SRC" && XDG_STATE_HOME="$ROOT/tmcp-state" PYTHONPATH="$TMCP_SRC" \
      "$TMCP_PY" -m terminal_mcp.pf_service_token mint "$PRINCIPAL" --out "$TOKEN" --db "$CREDS_DB")
  fi
  if [[ ! -s "$PF_ENV" ]]; then
    (umask 077; { printf 'WORKSPACE_MANAGER_SESSION_SECRET=%s\n' "$("$PF_PY" -c 'import secrets;print(secrets.token_urlsafe(48))')";
      printf 'WORKSPACE_MANAGER_SECRET_ENCRYPTION_KEYS=%s\n' "$("$PF_PY" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')"; } > "$PF_ENV")
  fi
  chmod 600 "$TOKEN" "$PF_ENV"
  # The DEV admin user exists before the first AUTH_MODE=required start, so the
  # app never generates (and logs) a first-user bootstrap token.
  (cd "$PF_SRC" && "$PF_PY" - "$ROOT/pf/projectflow-dev.db" "$ADMIN_EMAIL" <<'PY'
import sys
from app.db import Database
from app.services.auth_service import AuthService
from pathlib import Path
db = Database(Path(sys.argv[1])); db.init()
AuthService(db, email_sender=None).get_or_create_user(sys.argv[2])
PY
  )
}

write_units() {
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/af-dev-tmux.service" <<EOF
[Unit]
Description=Agentic Factory DEV private tmux server (socket $SOCKET)

[Service]
Type=forking
Environment=PATH=$PATH_ENV
ExecStart=/usr/bin/tmux -L $SOCKET new-session -d -s af-dev-keepalive -c $ROOT/work
ExecStop=/usr/bin/tmux -L $SOCKET kill-server
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
  cat > "$UNIT_DIR/af-dev-tmcp.service" <<EOF
[Unit]
Description=Agentic Factory DEV TMCP /pf/mcp receiver (loopback :$TMCP_PORT)
Requires=af-dev-tmux.service
After=af-dev-tmux.service

[Service]
WorkingDirectory=$TMCP_SRC
Environment=AF_DEV_ROOT=$ROOT XDG_STATE_HOME=$ROOT/tmcp-state TERMINAL_MCP_TMUX_SOCKET=$SOCKET
Environment=TERMINAL_MCP_PF_SURFACE_PORT=$TMCP_PORT TERMINAL_MCP_PF_SERVICE_CREDENTIALS_DB=$CREDS_DB
Environment=TERMINAL_MCP_PF_SURFACE_PRINCIPALS=$PRINCIPAL=pf.supervise+pf.status
Environment=TERMINAL_MCP_PF_FENCE=1 TERMINAL_MCP_PF_FENCE_AUTHORITIES=projectflow-supervisor=$PRINCIPAL
Environment=PYTHONPATH=$TMCP_SRC PATH=$PATH_ENV
ExecStart=$TMCP_PY $PF_SRC/scripts/agentic_factory_dev/tmcp_dev_surface.py
ExecStartPost=/bin/sh -c 'for i in \$(seq 1 60); do curl -s -o /dev/null -X POST http://127.0.0.1:$TMCP_PORT/pf/mcp && exit 0; sleep 1; done; exit 1'
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
  cat > "$UNIT_DIR/af-dev-pf.service" <<EOF
[Unit]
Description=Agentic Factory DEV ProjectFlow dashboard (:$PF_PORT, loopback + tailnet, sign-in required)
Requires=af-dev-tmux.service
Wants=af-dev-tmcp.service
After=af-dev-tmux.service af-dev-tmcp.service

[Service]
WorkingDirectory=$PF_SRC
EnvironmentFile=$PF_ENV
Environment=WORKSPACE_MANAGER_ROOT=$ROOT/work WORKSPACE_MANAGER_WORKTREE_ROOT=$ROOT/work/.worktrees
Environment=WORKSPACE_MANAGER_DB=$ROOT/pf/projectflow-dev.db WORKSPACE_MANAGER_STATE_DIR=$ROOT/pf/state
Environment=WORKSPACE_MANAGER_HOST=127.0.0.1 WORKSPACE_MANAGER_PORT=$PF_PORT WORKSPACE_MANAGER_AUTH_MODE=required
Environment=AF_DEV_TAILNET_BIND=$TAILNET_IP
Environment=PROJECTFLOW_AGENTIC_FACTORY_DEV=1 AF_DEV_ROOT=$ROOT PYTHONPATH=$PF_SRC
Environment=AF_DEV_TMCP_URL=http://127.0.0.1:$TMCP_PORT/pf/mcp AF_DEV_TOKEN_FILE=$TOKEN
Environment=AF_DEV_TMUX_SOCKET=$SOCKET "AF_DEV_NODE_LABEL=dell-linux (DEV TMCP 127.0.0.1:$TMCP_PORT)"
Environment=PATH=$PATH_ENV
ExecStart=$PF_PY $PF_SRC/scripts/agentic_factory_dev/pf_dev_serve.py
ExecStartPost=/bin/sh -c 'for i in \$(seq 1 90); do curl -fs -o /dev/null http://127.0.0.1:$PF_PORT/auth/login && exit 0; sleep 1; done; exit 1'
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
}

install() {
  secrets_init
  # Replace the earlier transient units of the same names (DEV only).
  for u in af-dev-pf af-dev-tmcp; do
    if systemctl --user show -p FragmentPath "$u" 2>/dev/null | grep -q '/run/user/'; then systemctl --user stop "$u"; fi
  done
  tmux -L "$SOCKET" kill-server 2>/dev/null || true
  write_units
  systemctl --user enable "${UNITS[@]}"
  start
}

uninstall() {
  systemctl --user disable --now af-dev-pf af-dev-tmcp af-dev-tmux 2>/dev/null || true
  rm -f "$UNIT_DIR"/af-dev-{tmux,tmcp,pf}.service; systemctl --user daemon-reload
  echo "UNINSTALLED units (state kept under $ROOT)"
}

start() { systemctl --user start af-dev-tmux af-dev-tmcp af-dev-pf; status; }
stop() { systemctl --user stop af-dev-pf af-dev-tmcp af-dev-tmux; echo "STOPPED (state kept under $ROOT)"; }
restart() { systemctl --user restart af-dev-tmcp af-dev-pf; status; }

status() {
  for u in "${UNITS[@]}"; do
    printf '%-12s enabled=%-8s active=%s\n' "$u" "$(systemctl --user is-enabled $u 2>/dev/null || true)" "$(systemctl --user is-active $u || true)"
  done
  echo "linger   : $(loginctl show-user "$USER" -p Linger --value 2>/dev/null)"
  echo "dashboard: http://127.0.0.1:$PF_PORT/agentic-factory${TAILNET_IP:+  |  tailnet: http://$TAILNET_IP:$PF_PORT/agentic-factory}"
  echo "receiver : http://127.0.0.1:$TMCP_PORT/pf/mcp (loopback only)"
}

# Register a DEV project COPY (allowlisted root $ROOT/projects): a shallow,
# single-branch, local clone with no remote, so nothing can be pushed to the
# real repository. Linked to the DEV admin's organization (RBAC applies).
register_project() {
  local name="${1:?usage: register-project <name> <source-repo> [branch]}" src="${2:?source repo}" branch="${3:-main}"
  [[ "$name" =~ ^[a-z0-9][a-z0-9-]{0,40}$ ]] || { echo "REFUSED: name must be [a-z0-9-]" >&2; exit 2; }
  local dest="$ROOT/projects/$name"
  mkdir -p "$ROOT/projects"
  if [[ ! -d "$dest/.git" ]]; then
    git clone -q --depth 1 --single-branch -b "$branch" --no-local "file://$(cd "$src" && pwd)" "$dest"
    git -C "$dest" remote remove origin
  fi
  (cd "$PF_SRC" && "$PF_PY" - "$ROOT/pf/projectflow-dev.db" "$ADMIN_EMAIL" "$name" "$dest" "$branch" <<'PY'
import sys
from pathlib import Path
from app.db import Database
db = Database(Path(sys.argv[1])); db.init()
_, _, email, name, dest, branch = sys.argv
org = db.one("SELECT m.org_id FROM organization_members m JOIN users u ON u.id=m.user_id WHERE u.email=? "
             "AND m.role='OWNER' ORDER BY m.org_id LIMIT 1", (email,))
if not org:
    sys.exit("REFUSED: DEV admin has no organization (sign in once first)")
if not db.one("SELECT id FROM repositories WHERE repo_path=?", (dest,)):
    db.execute("INSERT INTO repositories(repo_name,repo_path,default_branch,organization_id) VALUES(?,?,?,?)",
               (name, dest, branch, org["org_id"]))
print("REGISTERED", dict(db.one("SELECT id,repo_name,default_branch,organization_id FROM repositories WHERE repo_path=?", (dest,))))
PY
  )
  du -sh "$dest"
}

# Point the units at this checkout and restart TMCP + PF WITHOUT killing the
# private tmux server (agent sessions survive). Rollback: run the previous
# checkout's dev.sh update-units.
update_units() { write_units; systemctl --user restart af-dev-tmcp af-dev-pf; status; }

login_link() {
  local base="${1:-http://${TAILNET_IP:-127.0.0.1}:$PF_PORT}"
  (cd "$PF_SRC" && PYTHONPATH="$PF_SRC" "$PF_PY" scripts/agentic_factory_dev/pf_login_link.py --db "$ROOT/pf/projectflow-dev.db" \
     --email "$ADMIN_EMAIL" --base-url "$base" --out "$ROOT/secrets/login-link.url")
}

case "${1:-status}" in
  install) install;; uninstall) uninstall;; start) start;; stop) stop;; restart) restart;; status) status;;
  mint) secrets_init;; login-link) login_link "${2:-}";;
  register-project) shift; register_project "$@";; update-units) update_units;;
  logs) journalctl --user -u af-dev-tmux -u af-dev-tmcp -u af-dev-pf -n "${2:-80}" --no-pager;;
  *) echo "usage: $0 install|uninstall|start|stop|restart|status|logs [n]|mint|login-link [base-url]|register-project <name> <src> [branch]|update-units" >&2; exit 2;;
esac
