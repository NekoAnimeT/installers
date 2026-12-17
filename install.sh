#!/usr/bin/env bash
# نصب‌کننده و به‌روزرساننده پنل PlanAsli — روی Debian/Ubuntu با دسترسی root اجرا شود.
#
# نصب تازه یا آپدیت نصب موجود، هر دو با یک دستور:
#   bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/install.sh)
#
# اگر پنل قبلا در /opt/planasli-panel نصب شده باشد، همین دستور آن را آپدیت
# می‌کند: کد جدید جایگزین می‌شود ولی data/ (کانفیگ، ادمین، ربات‌ها، envها)
# و تنظیمات دامنه/SSL دست نمی‌خورند و هیچ سوالی پرسیده نمی‌شود.
# برای پرسیدن دوباره تنظیمات (پورت/دامنه/ادمین):  install.sh --reconfigure
set -euo pipefail

APP_DIR="${PLANASLI_APP_DIR:-/opt/planasli-panel}"
SERVICE="${PLANASLI_SERVICE:-planasli-panel}"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_TARBALL="${PLANASLI_REPO_TARBALL:-https://github.com/NekoAnimeT/installers/archive/refs/heads/main.tar.gz}"
UPDATE_ZIP_URL="https://github.com/NekoAnimeT/installers/archive/refs/heads/main.zip"
# برای تست بدون root/systemd: PLANASLI_SKIP_SYSTEM=1
SKIP_SYSTEM="${PLANASLI_SKIP_SYSTEM:-0}"

MODE="auto"   # auto | update | reconfigure
for arg in "$@"; do
  case "$arg" in
    --update)      MODE="update" ;;
    --reconfigure) MODE="reconfigure" ;;
    --help|-h)
      echo "استفاده: install.sh [--update|--reconfigure]"
      echo "  بدون آرگومان: نصب تازه، یا آپدیت خودکار اگر پنل از قبل نصب باشد."
      echo "  --update:      فقط آپدیت نصب موجود (بدون پرسش)."
      echo "  --reconfigure: نصب/تنظیم دوباره با پرسش پورت، دامنه و ادمین (داده‌ها حفظ می‌شوند)."
      exit 0 ;;
    *) echo "آرگومان ناشناخته: $arg (راهنما: --help)" >&2; exit 1 ;;
  esac
done

say()  { printf '\n==> %s\n' "$1"; }
fail() { printf '\nخطا: %s\n' "$1" >&2; exit 1; }

if [ "$SKIP_SYSTEM" != "1" ]; then
  [ "$(id -u)" -eq 0 ] || fail "این اسکریپت باید با دسترسی root اجرا شود."
  command -v apt-get >/dev/null 2>&1 || fail "این نصب‌کننده برای Debian/Ubuntu است."
fi

# ---------- حالت تک‌خطی (curl) ----------
# اگر فایل‌های پنل کنار اسکریپت نیستند، یعنی با دستور curl اجرا شده؛
# سورس را از گیت‌هاب دانلود و نصب‌کننده واقعی را با همان آرگومان‌ها اجرا می‌کنیم.
if [ ! -f "$SRC_DIR/app/main.py" ]; then
  say "دانلود سورس پنل از گیت‌هاب..."
  command -v curl >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq curl ca-certificates; }
  command -v tar  >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq tar; }
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  curl -fLs "$REPO_TARBALL" -o "$TMP_DIR/panel.tar.gz" \
    || fail "دانلود سورس از گیت‌هاب ناموفق بود. اتصال سرور و وجود ریپو را بررسی کنید."
  tar -xzf "$TMP_DIR/panel.tar.gz" -C "$TMP_DIR"
  EXTRACTED="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  [ -n "$EXTRACTED" ] && [ -f "$EXTRACTED/install.sh" ] \
    || fail "ساختار فایل دانلودشده معتبر نیست."
  exec bash "$EXTRACTED/install.sh" "$@"
fi

NEW_VERSION="$(cat "$SRC_DIR/VERSION" 2>/dev/null || echo "?")"

# ---------- تشخیص نصب موجود ----------
EXISTING=0
OLD_VERSION=""
if [ -f "$APP_DIR/data/config.json" ] && [ -f "$APP_DIR/app/main.py" ]; then
  EXISTING=1
  OLD_VERSION="$(cat "$APP_DIR/VERSION" 2>/dev/null || echo "?")"
fi

if [ "$MODE" = "update" ] && [ "$EXISTING" != "1" ]; then
  fail "نصب موجودی در $APP_DIR پیدا نشد؛ اول پنل را نصب کنید."
fi

# فایل‌های کد (هر چیزی جز data/ و venv؛ داده‌ها هرگز بازنویسی نمی‌شوند)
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
  [ -f "$APP_DIR/app/main.py" ] || fail "فایل‌های پنل پیدا نشدند؛ اسکریپت را از داخل پوشه پروژه اجرا کنید."
}

ensure_venv_and_deps() { # $1 = "always" | "if-changed"  (با هش قبلی requirements)
  local mode="$1" old_hash="${2:-}" new_hash=""
  if [ ! -x "$APP_DIR/venv/bin/python" ]; then
    say "ساخت محیط مجازی..."
    python3 -m venv "$APP_DIR/venv"
    mode="always"
  fi
  if [ -f "$APP_DIR/requirements.txt" ]; then
    new_hash="$(sha256sum "$APP_DIR/requirements.txt" 2>/dev/null | awk '{print $1}')"
  fi
  if [ "$mode" = "always" ] || [ "$new_hash" != "$old_hash" ]; then
    say "نصب وابستگی‌های پنل..."
    "$APP_DIR/venv/bin/pip" install -q --disable-pip-version-check --upgrade pip
    "$APP_DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$APP_DIR/requirements.txt"
  else
    say "وابستگی‌ها تغییری نکرده‌اند؛ نصب مجدد لازم نیست."
  fi
}

restart_service() {
  if [ "$SKIP_SYSTEM" = "1" ]; then
    echo "(حالت تست: ری‌استارت سرویس رد شد)"
    return 0
  fi
  systemctl daemon-reload
  systemctl enable "$SERVICE" >/dev/null 2>&1 || true
  systemctl restart "$SERVICE"
  sleep 2
  systemctl is-active --quiet "$SERVICE" \
    || fail "سرویس پنل بالا نیامد؛ لاگ: journalctl -u $SERVICE -n 50"
}

read_config_field() { # $1 = نام فیلد
  python3 - "$APP_DIR/data/config.json" "$1" <<'PY' 2>/dev/null || true
import json, sys
try:
    cfg = json.load(open(sys.argv[1], encoding="utf-8"))
    print(cfg.get(sys.argv[2], ""))
except Exception:
    print("")
PY
}

# =====================================================================
# حالت آپدیت: نصب موجود است و --reconfigure داده نشده
# =====================================================================
if [ "$EXISTING" = "1" ] && [ "$MODE" != "reconfigure" ]; then
  echo "==============================================="
  echo "  آپدیت پنل PlanAsli: نسخه $OLD_VERSION ← $NEW_VERSION"
  echo "==============================================="
  echo "داده‌ها، ربات‌ها، ادمین و تنظیمات دامنه/SSL حفظ می‌شوند."

  # بکاپ کد فعلی برای بازگشت دستی در صورت نیاز
  if command -v tar >/dev/null 2>&1; then
    mkdir -p "$APP_DIR/data/backups"
    BACKUP_FILE="$APP_DIR/data/backups/pre-update-${OLD_VERSION}-$(date +%Y%m%d-%H%M%S).tar.gz"
    (cd "$APP_DIR" && tar -czf "$BACKUP_FILE" \
      --exclude=data --exclude=venv . 2>/dev/null) \
      && echo "بکاپ کد فعلی: $BACKUP_FILE" \
      || echo "هشدار: بکاپ کد فعلی گرفته نشد؛ آپدیت ادامه می‌یابد."
  fi

  OLD_REQ_HASH=""
  if [ -f "$APP_DIR/requirements.txt" ]; then
    OLD_REQ_HASH="$(sha256sum "$APP_DIR/requirements.txt" 2>/dev/null | awk '{print $1}')"
  fi

  say "جایگزینی کد پنل در $APP_DIR (بدون دست زدن به data/)..."
  copy_code
  ensure_venv_and_deps "if-changed" "$OLD_REQ_HASH"

  # مهاجرت دیتابیس (ستون‌های جدید و...) با همان کد جدید
  PLANASLI_DATA="$APP_DIR/data" "$APP_DIR/venv/bin/python" - <<PY
import sys
sys.path.insert(0, "$APP_DIR")
from app import core
core.init_db()
PY

  say "ری‌استارت سرویس پنل..."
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
  echo "  آپدیت پنل PlanAsli تمام شد: $OLD_VERSION ← $NEW_VERSION"
  echo "==============================================="
  echo "  آدرس پنل:      $FINAL_URL"
  echo "  ورود:          همان نام کاربری و رمز قبلی ادمین"
  echo "  وضعیت سرویس:   systemctl status $SERVICE"
  echo "  لاگ پنل:       journalctl -u $SERVICE -f"
  echo "==============================================="
  exit 0
fi

# =====================================================================
# نصب تازه (یا تنظیم دوباره با --reconfigure؛ داده‌های موجود حفظ می‌شوند)
# =====================================================================
ask() { # ask "متن" "پیش‌فرض" -> REPLY
  local prompt="$1" default="${2:-}" answer=""
  if [ -n "$default" ]; then
    read -r -p "$prompt [$default]: " answer < /dev/tty || true
    REPLY="${answer:-$default}"
  else
    read -r -p "$prompt: " answer < /dev/tty || true
    REPLY="$answer"
  fi
}

echo "==============================================="
echo "  نصب پنل PlanAsli — مدیریت ربات‌های تلگرام"
echo "==============================================="

# مقادیر از پیش تنظیم‌شده با متغیر محیطی، پرسش را رد می‌کنند (نصب خودکار/تست)
if [ -n "${PANEL_PORT:-}" ]; then
  echo "پورت پنل: $PANEL_PORT"
else
  ask "پورت پنل" "8080"; PANEL_PORT="$REPLY"
fi
case "$PANEL_PORT" in (*[!0-9]*|"") fail "پورت معتبر نیست.";; esac

if [ -z "${PANEL_DOMAIN+x}" ]; then
  ask "دامنه پنل (اختیاری؛ برای SSL لازم است، مثلا panel.example.com)" ""
  PANEL_DOMAIN="$REPLY"
fi
PANEL_DOMAIN="$(echo "$PANEL_DOMAIN" | tr -d ' ' | sed 's|https\?://||; s|/.*||')"

if [ -z "${ADMIN_USER:-}" ]; then
  ask "نام کاربری ادمین" "admin"; ADMIN_USER="$REPLY"
fi
[ -n "$ADMIN_USER" ] || fail "نام کاربری نمی‌تواند خالی باشد."

if [ -z "${ADMIN_PASS:-}" ]; then
  while true; do
    read -r -s -p "رمز عبور ادمین (حداقل ۸ نویسه؛ خالی = ساخت خودکار): " ADMIN_PASS < /dev/tty || true
    echo
    if [ -z "$ADMIN_PASS" ]; then
      ADMIN_PASS="$(head -c 18 /dev/urandom | base64 | tr -d '/+=' | head -c 16)"
      echo "رمز خودکار ساخته شد و در پایان نمایش داده می‌شود."
      break
    fi
    if [ "${#ADMIN_PASS}" -lt 8 ]; then
      echo "رمز باید حداقل ۸ نویسه باشد."
      continue
    fi
    read -r -s -p "تکرار رمز عبور: " ADMIN_PASS2 < /dev/tty || true
    echo
    [ "$ADMIN_PASS" = "$ADMIN_PASS2" ] || { echo "رمزها یکسان نیستند."; continue; }
    break
  done
fi

if [ -n "$PANEL_DOMAIN" ]; then
  if [ -z "${SSL_EMAIL+x}" ]; then
    ask "ایمیل برای گواهی SSL (Let's Encrypt)" ""
    SSL_EMAIL="$REPLY"
  fi
  BIND_HOST="127.0.0.1"
else
  SSL_EMAIL=""
  BIND_HOST="0.0.0.0"
fi

# ---------- پیش‌نیازها ----------
if [ "$SKIP_SYSTEM" != "1" ]; then
  say "نصب پیش‌نیازها (python3، venv، pip)..."
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv python3-pip curl unzip git >/dev/null
fi
python3 - <<'PY' || fail "پایتون 3.10 یا بالاتر لازم است."
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY

# ---------- کپی فایل‌ها و وابستگی‌ها ----------
say "نصب فایل‌های پنل در $APP_DIR ..."
copy_code
ensure_venv_and_deps "always"

# ---------- کانفیگ ----------
say "نوشتن تنظیمات پنل..."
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

# ساخت ادمین (اگر از قبل هست، رمز به‌روز می‌شود)
PLANASLI_DATA="$APP_DIR/data" PLANASLI_ADMIN_USER="$ADMIN_USER" \
PLANASLI_ADMIN_PASS="$ADMIN_PASS" \
"$APP_DIR/venv/bin/python" - <<PY
import os, sys
sys.path.insert(0, "$APP_DIR")
from app import core
core.init_db()
core.set_admin(os.environ["PLANASLI_ADMIN_USER"], os.environ["PLANASLI_ADMIN_PASS"])
PY

# ---------- سرویس systemd ----------
if [ "$SKIP_SYSTEM" != "1" ]; then
  say "ساخت سرویس systemd..."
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
  # ---------- nginx و SSL ----------
  say "نصب nginx و گرفتن گواهی SSL برای $PANEL_DOMAIN ..."
  apt-get install -y -qq nginx certbot python3-certbot-nginx >/dev/null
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
  nginx -t >/dev/null || fail "تنظیم nginx معتبر نیست."
  systemctl reload nginx || systemctl restart nginx

  CERTBOT_ARGS=(--nginx -d "$PANEL_DOMAIN" --redirect --non-interactive --agree-tos)
  if [ -n "$SSL_EMAIL" ]; then
    CERTBOT_ARGS+=(-m "$SSL_EMAIL")
  else
    CERTBOT_ARGS+=(--register-unsafely-without-email)
  fi
  if certbot "${CERTBOT_ARGS[@]}"; then
    FINAL_URL="https://$PANEL_DOMAIN"
  else
    echo "هشدار: گرفتن گواهی SSL ناموفق بود. مطمئن شوید رکورد DNS دامنه به IP این سرور اشاره می‌کند،"
    echo "سپس دوباره اجرا کنید: certbot --nginx -d $PANEL_DOMAIN"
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
    echo "پورت $PANEL_PORT در فایروال ufw باز شد."
  fi
fi

echo
echo "==============================================="
echo "  نصب پنل PlanAsli تمام شد (نسخه $NEW_VERSION)"
echo "==============================================="
echo "  آدرس پنل:      $FINAL_URL"
echo "  نام کاربری:    $ADMIN_USER"
echo "  رمز عبور:      $ADMIN_PASS"
echo "  مسیر نصب:      $APP_DIR"
echo "  وضعیت سرویس:   systemctl status $SERVICE"
echo "  لاگ پنل:       journalctl -u $SERVICE -f"
echo "  آپدیت بعدی:    اجرای دوباره همین دستور نصب"
echo "==============================================="
echo "رمز را همین حالا در جای امن ذخیره کنید."
