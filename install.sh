#!/usr/bin/env bash
# PlanAsli Panel installer / updater -- run as root on Debian/Ubuntu.
#
# Fresh install or update of an existing install, both with one command:
#   bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/install.sh)
#
# If the panel is already installed in /opt/planasli-panel, the same command
# updates it: the code is replaced but data/ (config, admin, bots, envs) and
# the domain/SSL settings are left untouched, and no questions are asked.
# To be asked for the settings again (port/domain/admin):  install.sh --reconfigure
set -euo pipefail

APP_DIR="${PLANASLI_APP_DIR:-/opt/planasli-panel}"
SERVICE="${PLANASLI_SERVICE:-planasli-panel}"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_TARBALL="${PLANASLI_REPO_TARBALL:-https://github.com/NekoAnimeT/installers/archive/refs/heads/main.tar.gz}"
UPDATE_ZIP_URL="https://github.com/NekoAnimeT/installers/archive/refs/heads/main.zip"
# Test hook (no root/systemd needed): PLANASLI_SKIP_SYSTEM=1
SKIP_SYSTEM="${PLANASLI_SKIP_SYSTEM:-0}"

# ---------------------------------------------------------------------------
# Colored output (only when attached to a terminal), 3x-ui installer style
# ---------------------------------------------------------------------------
if [ -t 1 ]; then
  C_RED=$'\033[0;31m'; C_GREEN=$'\033[0;32m'; C_YELLOW=$'\033[0;33m'
  C_BLUE=$'\033[0;36m'; C_BOLD=$'\033[1m'; C_RESET=$'\033[0m'
else
  C_RED=""; C_GREEN=""; C_YELLOW=""; C_BLUE=""; C_BOLD=""; C_RESET=""
fi

say()   { printf '\n%s==> %s%s\n' "$C_BLUE" "$1" "$C_RESET"; }
info()  { printf '%s[INFO]%s %s\n' "$C_BLUE" "$C_RESET" "$1"; }
ok()    { printf '%s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$1"; }
warn()  { printf '%s[WARN]%s %s\n' "$C_YELLOW" "$C_RESET" "$1"; }
fail()  { printf '\n%s[ERROR]%s %s\n' "$C_RED" "$C_RESET" "$1" >&2; exit 1; }

banner() {
  echo "==============================================="
  printf '%s  PlanAsli Panel -- Telegram Bot Hosting%s\n' "$C_BOLD" "$C_RESET"
  echo "==============================================="
}

MODE="auto"   # auto | update | reconfigure
for arg in "$@"; do
  case "$arg" in
    --update)      MODE="update" ;;
    --reconfigure) MODE="reconfigure" ;;
    --help|-h)
      echo "Usage: install.sh [--update|--reconfigure]"
      echo "  (no arguments)  Fresh install, or automatic update if already installed."
      echo "  --update        Update an existing install only (no questions)."
      echo "  --reconfigure   Install / set up again, asking for port, domain and"
      echo "                  admin credentials (existing data is preserved)."
      exit 0 ;;
    *) fail "Unknown argument: $arg (see --help)" ;;
  esac
done

# ---------------------------------------------------------------------------
# apt handling: wait for dpkg/apt locks (e.g. unattended-upgrades) instead of
# dying with "Could not get lock /var/lib/dpkg/lock-frontend", then retry.
# The lock holder is never killed automatically.
# ---------------------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
APT_LOCKS="${PLANASLI_APT_LOCKS:-/var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock}"
APT_LOCK_TIMEOUT="${PLANASLI_APT_LOCK_TIMEOUT:-300}"
APT_LOCK_INTERVAL="${PLANASLI_APT_LOCK_INTERVAL:-5}"

lock_is_held() { # $1 = lock file path; returns 0 if some process holds it
  local lock="$1"
  [ -e "$lock" ] || return 1
  if command -v fuser >/dev/null 2>&1; then
    fuser "$lock" >/dev/null 2>&1
    return $?
  fi
  if command -v lsof >/dev/null 2>&1; then
    lsof "$lock" >/dev/null 2>&1
    return $?
  fi
  # Fallback: apt/dpkg use POSIX fcntl locks; probe with python3 if present.
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$lock" <<'PY' >/dev/null 2>&1
import fcntl, sys
try:
    fh = open(sys.argv[1], "r+")
except OSError:
    sys.exit(1)
try:
    fcntl.lockf(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(0)          # held by another process
fcntl.lockf(fh, fcntl.LOCK_UN)
sys.exit(1)              # free
PY
    return $?
  fi
  return 1
}

apt_lock_holder() { # prints the process holding a lock, if identifiable
  local lock
  for lock in $APT_LOCKS; do
    if lock_is_held "$lock"; then
      if command -v fuser >/dev/null 2>&1; then
        local pid
        pid="$(fuser "$lock" 2>/dev/null | awk '{print $1}')"
        if [ -n "$pid" ]; then
          echo "$lock (pid $pid: $(ps -p "$pid" -o comm= 2>/dev/null || echo unknown))"
          return 0
        fi
      fi
      echo "$lock"
      return 0
    fi
  done
  return 1
}

wait_for_apt_lock() {
  local waited=0 holder=""
  while holder="$(apt_lock_holder)"; do
    if [ "$waited" -ge "$APT_LOCK_TIMEOUT" ]; then
      printf '\n%s[ERROR]%s apt/dpkg is still locked after %s seconds: %s\n' \
        "$C_RED" "$C_RESET" "$APT_LOCK_TIMEOUT" "$holder" >&2
      echo "Another package operation (usually unattended-upgrades) is running." >&2
      echo "Wait for it to finish and run the installer again, or stop it yourself:" >&2
      echo "  systemctl stop unattended-upgrades" >&2
      echo "  bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/install.sh)" >&2
      exit 1
    fi
    info "Waiting for apt lock ($holder) ... ${waited}s/${APT_LOCK_TIMEOUT}s"
    sleep "$APT_LOCK_INTERVAL"
    waited=$((waited + APT_LOCK_INTERVAL))
  done
}

apt_update() {
  local attempt
  for attempt in 1 2 3; do
    wait_for_apt_lock
    if apt-get update -qq; then
      return 0
    fi
    warn "apt-get update failed (attempt $attempt/3); retrying in 5 seconds..."
    sleep 5
  done
  fail "apt-get update failed after 3 attempts. Check the server network and apt sources, then run the installer again."
}

apt_install() { # $@ = packages
  local attempt
  for attempt in 1 2 3; do
    wait_for_apt_lock
    if apt-get install -y -qq "$@"; then
      return 0
    fi
    warn "apt-get install $* failed (attempt $attempt/3); retrying in 5 seconds..."
    sleep 5
  done
  fail "Failed to install packages: $*. Run 'apt-get install -y $*' manually to see the error, fix it, then run the installer again."
}

# ---------------------------------------------------------------------------
# System checks
# ---------------------------------------------------------------------------
if [ "$SKIP_SYSTEM" != "1" ]; then
  [ "$(id -u)" -eq 0 ] || fail "Please run this installer as root (sudo -i, then run the command again)."
  command -v apt-get >/dev/null 2>&1 \
    || fail "This installer supports Debian/Ubuntu only (apt-get not found)."
  if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    OS_ID="$(. /etc/os-release && echo "${ID:-}")"
    OS_LIKE="$(. /etc/os-release && echo "${ID_LIKE:-}")"
    OS_NAME="$(. /etc/os-release && echo "${PRETTY_NAME:-$OS_ID}")"
    case " $OS_ID $OS_LIKE " in
      *" debian "*|*" ubuntu "*) ;;
      *) fail "Unsupported OS: $OS_NAME. This installer supports Debian/Ubuntu only." ;;
    esac
    info "Detected OS: $OS_NAME"
  fi
  info "Architecture: $(uname -m)"
fi

# ---------------------------------------------------------------------------
# One-liner (curl) mode: if the panel files are not next to this script, it
# was started via curl -- download the source from GitHub and re-run the
# real installer with the same arguments.
# ---------------------------------------------------------------------------
if [ ! -f "$SRC_DIR/app/main.py" ]; then
  say "Downloading panel source from GitHub..."
  if ! command -v curl >/dev/null 2>&1; then
    apt_update
    apt_install curl ca-certificates
  fi
  if ! command -v tar >/dev/null 2>&1; then
    apt_update
    apt_install tar
  fi
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  curl -fLs "$REPO_TARBALL" -o "$TMP_DIR/panel.tar.gz" \
    || fail "Failed to download the panel source from GitHub. Check the server connection and that the repository exists."
  tar -xzf "$TMP_DIR/panel.tar.gz" -C "$TMP_DIR"
  EXTRACTED="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  [ -n "$EXTRACTED" ] && [ -f "$EXTRACTED/install.sh" ] \
    || fail "The downloaded archive has an unexpected structure."
  exec bash "$EXTRACTED/install.sh" "$@"
fi

NEW_VERSION="$(cat "$SRC_DIR/VERSION" 2>/dev/null || echo "?")"

# ---------------------------------------------------------------------------
# Detect an existing installation
# ---------------------------------------------------------------------------
EXISTING=0
OLD_VERSION=""
if [ -f "$APP_DIR/data/config.json" ] && [ -f "$APP_DIR/app/main.py" ]; then
  EXISTING=1
  OLD_VERSION="$(cat "$APP_DIR/VERSION" 2>/dev/null || echo "?")"
fi

if [ "$MODE" = "update" ] && [ "$EXISTING" != "1" ]; then
  fail "No existing installation found in $APP_DIR; install the panel first."
fi

# Code files (everything except data/ and venv/; data is never overwritten)
CODE_ITEMS="app static tests requirements.txt VERSION run.py install.sh update.sh uninstall.sh README-fa.md README.md"

copy_code() {
  mkdir -p "$APP_DIR/data"
  if [ "$SRC_DIR" != "$APP_DIR" ]; then
    for item in $CODE_ITEMS; do
      if [ -e "$SRC_DIR/$item" ]; then
        rm -rf "$APP_DIR/$item"
        cp -r "$SRC_DIR/$item" "$APP_DIR/$item"
      fi
    done
  fi
  [ -f "$APP_DIR/app/main.py" ] \
    || fail "Panel files not found; run this script from inside the project folder."
}

ensure_venv_and_deps() { # $1 = "always" | "if-changed", $2 = old requirements hash
  local mode="$1" old_hash="${2:-}" new_hash=""
  if [ ! -x "$APP_DIR/venv/bin/python" ]; then
    say "Creating virtual environment..."
    python3 -m venv "$APP_DIR/venv"
    mode="always"
  fi
  if [ -f "$APP_DIR/requirements.txt" ]; then
    new_hash="$(sha256sum "$APP_DIR/requirements.txt" 2>/dev/null | awk '{print $1}')"
  fi
  if [ "$mode" = "always" ] || [ "$new_hash" != "$old_hash" ]; then
    say "Installing panel dependencies..."
    "$APP_DIR/venv/bin/pip" install -q --disable-pip-version-check --upgrade pip
    "$APP_DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$APP_DIR/requirements.txt"
  else
    info "Dependencies unchanged; skipping reinstall."
  fi
}

restart_service() {
  if [ "$SKIP_SYSTEM" = "1" ]; then
    info "(test mode: service restart skipped)"
    return 0
  fi
  systemctl daemon-reload
  systemctl enable "$SERVICE" >/dev/null 2>&1 || true
  systemctl restart "$SERVICE"
  sleep 2
  if systemctl is-active --quiet "$SERVICE"; then
    ok "Panel service is running."
  else
    fail "The panel service did not start. Check the log: journalctl -u $SERVICE -n 50"
  fi
}

read_config_field() { # $1 = field name
  python3 - "$APP_DIR/data/config.json" "$1" <<'PY' 2>/dev/null || true
import json, sys
try:
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    print(cfg.get(sys.argv[2], ""))
except Exception:
    print("")
PY
}

port_in_use() { # $1 = port; returns 0 if something is listening on it
  if command -v ss >/dev/null 2>&1; then
    ss -tlnH "sport = :$1" 2>/dev/null | grep -q .
    return $?
  fi
  return 1
}

# ===========================================================================
# Update mode: an install exists and --reconfigure was not given
# ===========================================================================
if [ "$EXISTING" = "1" ] && [ "$MODE" != "reconfigure" ]; then
  banner
  info "Updating PlanAsli Panel: v$OLD_VERSION -> v$NEW_VERSION"
  info "Data, bots, admin credentials and domain/SSL settings are preserved."

  # Back up the current code so it can be restored manually if needed
  if command -v tar >/dev/null 2>&1; then
    mkdir -p "$APP_DIR/data/backups"
    BACKUP_FILE="$APP_DIR/data/backups/pre-update-${OLD_VERSION}-$(date +%Y%m%d-%H%M%S).tar.gz"
    if (cd "$APP_DIR" && tar -czf "$BACKUP_FILE" --exclude=data --exclude=venv . 2>/dev/null); then
      ok "Current code backed up to: $BACKUP_FILE"
    else
      warn "Could not back up the current code; continuing with the update."
    fi
  fi

  OLD_REQ_HASH=""
  if [ -f "$APP_DIR/requirements.txt" ]; then
    OLD_REQ_HASH="$(sha256sum "$APP_DIR/requirements.txt" 2>/dev/null | awk '{print $1}')"
  fi

  say "Replacing panel code in $APP_DIR (data/ is not touched)..."
  copy_code
  ensure_venv_and_deps "if-changed" "$OLD_REQ_HASH"

  # Database migration (new columns, etc.) with the new code
  PLANASLI_DATA="$APP_DIR/data" "$APP_DIR/venv/bin/python" - <<PY
import sys
sys.path.insert(0, "$APP_DIR")
from app import core
core.init_db()
PY

  say "Restarting the panel service..."
  restart_service

  PANEL_DOMAIN="$(read_config_field domain)"
  PANEL_PORT="$(read_config_field port)"
  if [ -n "$PANEL_DOMAIN" ]; then
    FINAL_URL="https://$PANEL_DOMAIN"
  else
    SERVER_IP="$(curl -s --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')"
    FINAL_URL="http://${SERVER_IP}:${PANEL_PORT:-8080}"
  fi

  echo
  echo "==============================================="
  printf '%s  PlanAsli Panel updated: v%s -> v%s%s\n' "$C_BOLD" "$OLD_VERSION" "$NEW_VERSION" "$C_RESET"
  echo "==============================================="
  echo "  Panel URL:      $FINAL_URL"
  echo "  Login:          your existing admin username and password"
  echo "  Service status: systemctl status $SERVICE"
  echo "  Panel log:      journalctl -u $SERVICE -f"
  echo "==============================================="
  exit 0
fi

# ===========================================================================
# Fresh install (or --reconfigure; existing data is preserved)
# ===========================================================================
ask() { # ask "Prompt" "default" -> REPLY
  local prompt="$1" default="${2:-}" answer=""
  if [ -n "$default" ]; then
    read -r -p "$prompt [$default]: " answer < /dev/tty || true
    REPLY="${answer:-$default}"
  else
    read -r -p "$prompt: " answer < /dev/tty || true
    REPLY="$answer"
  fi
}

interactive() { { true < /dev/tty; } 2>/dev/null; }

banner
info "Installing PlanAsli Panel v$NEW_VERSION"

# Values preset via environment variables skip their prompts (automation/tests)
PORT_PRESET=0
if [ -n "${PANEL_PORT:-}" ]; then
  PORT_PRESET=1
  info "Panel port: $PANEL_PORT"
else
  ask "Panel port" "8080"; PANEL_PORT="$REPLY"
fi
case "$PANEL_PORT" in (*[!0-9]*|"") fail "Invalid port: $PANEL_PORT";; esac
if [ "$PANEL_PORT" -lt 1 ] || [ "$PANEL_PORT" -gt 65535 ]; then
  fail "Invalid port: $PANEL_PORT (must be between 1 and 65535)"
fi

if [ -z "${PANEL_DOMAIN+x}" ]; then
  ask "Panel domain (optional; required for SSL, e.g. panel.example.com)" ""
  PANEL_DOMAIN="$REPLY"
fi
PANEL_DOMAIN="$(echo "$PANEL_DOMAIN" | tr -d ' ' | sed 's|https\?://||; s|/.*||')"

# With a domain, nginx terminates HTTPS on 80/443 and proxies to the panel's
# internal port -- so the internal port must not be 80 or 443.
if [ -n "$PANEL_DOMAIN" ]; then
  while [ "$PANEL_PORT" = "80" ] || [ "$PANEL_PORT" = "443" ]; do
    warn "Port $PANEL_PORT cannot be used with a domain: nginx will listen on 80/443"
    warn "and proxy to the panel's internal port. Use an internal port instead (e.g. 8080)."
    if [ "$PORT_PRESET" = "1" ] || ! interactive; then
      PANEL_PORT=8080
      info "Panel internal port set to 8080. The panel will be at https://$PANEL_DOMAIN"
      break
    fi
    ask "Panel internal port" "8080"; PANEL_PORT="$REPLY"
    case "$PANEL_PORT" in (*[!0-9]*|"") fail "Invalid port: $PANEL_PORT";; esac
  done
  if [ "$SKIP_SYSTEM" != "1" ]; then
    for p in 80 443; do
      if port_in_use "$p"; then
        warn "Port $p is already in use on this server. nginx needs 80/443 for the"
        warn "domain and SSL; if another service (e.g. a proxy core) holds it, the"
        warn "SSL step may fail. Free port $p or use a different server/domain."
      fi
    done
  fi
elif [ "$PANEL_PORT" = "443" ]; then
  warn "No domain given: the panel will serve plain HTTP on port 443 (no TLS)."
  warn "For HTTPS, re-run with a domain so nginx + Let's Encrypt can be set up."
fi

if [ "$SKIP_SYSTEM" != "1" ] && port_in_use "$PANEL_PORT"; then
  if [ "$EXISTING" = "1" ]; then
    warn "Port $PANEL_PORT is already in use (probably the running panel itself)."
  else
    warn "Port $PANEL_PORT is already in use by another process."
    warn "The panel may fail to start; consider choosing a different port."
  fi
fi

if [ -z "${ADMIN_USER:-}" ]; then
  ask "Admin username" "admin"; ADMIN_USER="$REPLY"
fi
[ -n "$ADMIN_USER" ] || fail "Admin username must not be empty."

if [ -z "${ADMIN_PASS:-}" ]; then
  while true; do
    read -r -s -p "Admin password (min. 8 characters; empty = generate one): " ADMIN_PASS < /dev/tty || true
    echo
    if [ -z "$ADMIN_PASS" ]; then
      ADMIN_PASS="$(head -c 18 /dev/urandom | base64 | tr -d '/+=' | head -c 16)"
      info "A password was generated; it will be shown at the end."
      break
    fi
    if [ "${#ADMIN_PASS}" -lt 8 ]; then
      warn "Password must be at least 8 characters."
      continue
    fi
    read -r -s -p "Repeat password: " ADMIN_PASS2 < /dev/tty || true
    echo
    if [ "$ADMIN_PASS" != "$ADMIN_PASS2" ]; then
      warn "Passwords do not match."
      continue
    fi
    break
  done
fi

if [ -n "$PANEL_DOMAIN" ]; then
  if [ -z "${SSL_EMAIL+x}" ]; then
    ask "Email for the SSL certificate (Let's Encrypt)" ""
    SSL_EMAIL="$REPLY"
  fi
  BIND_HOST="127.0.0.1"
else
  SSL_EMAIL=""
  BIND_HOST="0.0.0.0"
fi

# ---------------------------------------------------------------------------
# Prerequisites
# ---------------------------------------------------------------------------
if [ "$SKIP_SYSTEM" != "1" ]; then
  say "Installing prerequisites (python3, venv, pip, curl, unzip, git)..."
  apt_update
  apt_install python3 python3-venv python3-pip curl unzip git
  ok "Prerequisites installed."
fi
python3 - <<'PY' || fail "Python 3.10 or newer is required."
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY

# ---------------------------------------------------------------------------
# Panel files and dependencies
# ---------------------------------------------------------------------------
say "Installing panel files to $APP_DIR ..."
copy_code
ensure_venv_and_deps "always"

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
say "Writing panel configuration..."
python3 - "$APP_DIR" "$BIND_HOST" "$PANEL_PORT" "$PANEL_DOMAIN" "$UPDATE_ZIP_URL" <<'PY'
import json, secrets, sys
from pathlib import Path
app_dir, host, port, domain, update_url = (
    sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5])
cfg_path = Path(app_dir) / "data" / "config.json"
cfg = {}
if cfg_path.exists():
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except ValueError:
        cfg = {}
cfg.update({"host": host, "port": port, "domain": domain})
cfg.setdefault("secret_key", secrets.token_hex(32))
cfg.setdefault("update_url", update_url)
cfg_path.parent.mkdir(parents=True, exist_ok=True)
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
cfg_path.chmod(0o600)
PY

# Create the admin user (or update its password if it already exists)
PLANASLI_DATA="$APP_DIR/data" PLANASLI_ADMIN_USER="$ADMIN_USER" \
PLANASLI_ADMIN_PASS="$ADMIN_PASS" \
"$APP_DIR/venv/bin/python" - <<PY
import os, sys
sys.path.insert(0, "$APP_DIR")
from app import core
core.init_db()
core.set_admin(os.environ["PLANASLI_ADMIN_USER"], os.environ["PLANASLI_ADMIN_PASS"])
PY

# ---------------------------------------------------------------------------
# systemd service
# ---------------------------------------------------------------------------
if [ "$SKIP_SYSTEM" != "1" ]; then
  say "Creating systemd service..."
  cat > "/etc/systemd/system/${SERVICE}.service" <<EOF
[Unit]
Description=PlanAsli Panel
After=network.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
Environment=PLANASLI_DATA=$APP_DIR/data
ExecStart=$APP_DIR/venv/bin/python -m app.run
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
fi
restart_service

FINAL_URL=""
if [ -n "$PANEL_DOMAIN" ] && [ "$SKIP_SYSTEM" != "1" ]; then
  # -------------------------------------------------------------------------
  # nginx + SSL
  # -------------------------------------------------------------------------
  say "Installing nginx and obtaining an SSL certificate for $PANEL_DOMAIN ..."
  apt_install nginx certbot python3-certbot-nginx
  cat > "/etc/nginx/sites-available/${SERVICE}" <<EOF
server {
    listen 80;
    server_name $PANEL_DOMAIN;

    client_max_body_size 220M;

    location / {
        proxy_pass http://127.0.0.1:$PANEL_PORT;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 300s;
    }
}
EOF
  ln -sf "/etc/nginx/sites-available/${SERVICE}" "/etc/nginx/sites-enabled/${SERVICE}"
  rm -f /etc/nginx/sites-enabled/default
  nginx -t >/dev/null || fail "The generated nginx configuration is invalid."
  systemctl reload nginx || systemctl restart nginx

  CERTBOT_ARGS=(--nginx -d "$PANEL_DOMAIN" --redirect --non-interactive --agree-tos)
  if [ -n "$SSL_EMAIL" ]; then
    CERTBOT_ARGS+=(-m "$SSL_EMAIL")
  else
    CERTBOT_ARGS+=(--register-unsafely-without-email)
  fi
  if certbot "${CERTBOT_ARGS[@]}"; then
    ok "SSL certificate obtained."
    FINAL_URL="https://$PANEL_DOMAIN"
  else
    warn "Obtaining the SSL certificate failed. Make sure the domain's DNS A record"
    warn "points to this server's IP and ports 80/443 are free, then run:"
    warn "  certbot --nginx -d $PANEL_DOMAIN"
    FINAL_URL="http://$PANEL_DOMAIN"
  fi
elif [ -n "$PANEL_DOMAIN" ]; then
  FINAL_URL="https://$PANEL_DOMAIN"
else
  SERVER_IP="$(curl -s --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')"
  FINAL_URL="http://${SERVER_IP}:${PANEL_PORT}"
  if [ "$SKIP_SYSTEM" != "1" ] && command -v ufw >/dev/null 2>&1 \
     && ufw status | grep -q "Status: active"; then
    ufw allow "$PANEL_PORT/tcp" >/dev/null || true
    ok "Port $PANEL_PORT opened in the ufw firewall."
  fi
fi

echo
echo "==============================================="
printf '%s  PlanAsli Panel installed successfully (v%s)%s\n' "$C_BOLD" "$NEW_VERSION" "$C_RESET"
echo "==============================================="
echo "  Panel URL:      $FINAL_URL"
echo "  Username:       $ADMIN_USER"
echo "  Password:       $ADMIN_PASS"
echo "  Install path:   $APP_DIR"
echo "  Service status: systemctl status $SERVICE"
echo "  Panel log:      journalctl -u $SERVICE -f"
echo "  To update:      run this installer command again"
echo "==============================================="
warn "Save the password somewhere safe right now."
