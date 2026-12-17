#!/usr/bin/env bash
# حذف پنل PlanAsli از سرور (با پرسش درباره نگه داشتن داده‌ها)
set -euo pipefail

APP_DIR="/opt/planasli-panel"
SERVICE="planasli-panel"

[ "$(id -u)" -eq 0 ] || { echo "با دسترسی root اجرا کنید: sudo bash uninstall.sh"; exit 1; }

read -r -p "پنل PlanAsli حذف شود؟ (y/n) " ANSWER || true
case "$ANSWER" in y|Y|yes|YES) ;; *) echo "لغو شد."; exit 0;; esac

systemctl stop "$SERVICE" 2>/dev/null || true
systemctl disable "$SERVICE" 2>/dev/null || true
rm -f "/etc/systemd/system/${SERVICE}.service"
systemctl daemon-reload

rm -f "/etc/nginx/sites-enabled/${SERVICE}" "/etc/nginx/sites-available/${SERVICE}"
if command -v nginx >/dev/null 2>&1; then
  nginx -t >/dev/null 2>&1 && systemctl reload nginx 2>/dev/null || true
fi

read -r -p "داده‌ها و ربات‌ها هم حذف شوند؟ (y = حذف کامل / n = نگه داشتن در $APP_DIR/data) " KEEP || true
case "$KEEP" in
  y|Y|yes|YES)
    rm -rf "$APP_DIR"
    echo "پنل و همه داده‌ها حذف شدند."
    ;;
  *)
    rm -rf "$APP_DIR/app" "$APP_DIR/static" "$APP_DIR/venv" \
           "$APP_DIR/requirements.txt" "$APP_DIR/VERSION" "$APP_DIR/run.py"
    echo "پنل حذف شد؛ داده‌ها در $APP_DIR/data باقی ماندند."
    ;;
esac
