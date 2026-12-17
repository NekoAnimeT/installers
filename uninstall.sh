#!/usr/bin/env bash
# Uninstall the PlanAsli Panel from the server (asks about keeping the data).
set -euo pipefail

APP_DIR="${PLANASLI_APP_DIR:-/opt/planasli-panel}"
SERVICE="${PLANASLI_SERVICE:-planasli-panel}"

if [ -t 1 ]; then
  C_RED=$'\033[0;31m'; C_GREEN=$'\033[0;32m'; C_RESET=$'\033[0m'
else
  C_RED=""; C_GREEN=""; C_RESET=""
fi

[ "$(id -u)" -eq 0 ] || { printf '%s[ERROR]%s Please run as root: sudo bash uninstall.sh\n' "$C_RED" "$C_RESET" >&2; exit 1; }

read -r -p "Uninstall the PlanAsli Panel? (y/n) " ANSWER || true
case "$ANSWER" in y|Y|yes|YES) ;; *) echo "Cancelled."; exit 0;; esac

systemctl stop "$SERVICE" 2>/dev/null || true
systemctl disable "$SERVICE" 2>/dev/null || true
rm -f "/etc/systemd/system/${SERVICE}.service"
systemctl daemon-reload

rm -f "/etc/nginx/sites-enabled/${SERVICE}" "/etc/nginx/sites-available/${SERVICE}"
if command -v nginx >/dev/null 2>&1; then
  nginx -t >/dev/null 2>&1 && systemctl reload nginx 2>/dev/null || true
fi

read -r -p "Also delete all data and bots? (y = delete everything / n = keep $APP_DIR/data) " KEEP || true
case "$KEEP" in
  y|Y|yes|YES)
    rm -rf "$APP_DIR"
    printf '%s[OK]%s Panel and all data deleted.\n' "$C_GREEN" "$C_RESET"
    ;;
  *)
    rm -rf "$APP_DIR/app" "$APP_DIR/static" "$APP_DIR/tests" "$APP_DIR/venv" \
           "$APP_DIR/requirements.txt" "$APP_DIR/VERSION" "$APP_DIR/run.py" \
           "$APP_DIR/install.sh" "$APP_DIR/update.sh" "$APP_DIR/uninstall.sh" \
           "$APP_DIR/README.md" "$APP_DIR/README-fa.md"
    printf '%s[OK]%s Panel uninstalled; data kept in %s/data\n' "$C_GREEN" "$C_RESET" "$APP_DIR"
    ;;
esac
