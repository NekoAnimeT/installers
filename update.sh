#!/usr/bin/env bash
# به‌روزرساننده پنل PlanAsli — آخرین نسخه را از گیت‌هاب می‌گیرد و نصب موجود را
# آپدیت می‌کند، بدون دست زدن به داده‌ها، ربات‌ها، ادمین و تنظیمات دامنه/SSL.
#
#   bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/update.sh)
#
# (اجرای دوباره install.sh هم همین کار را می‌کند.)
set -euo pipefail

REPO_TARBALL="${PLANASLI_REPO_TARBALL:-https://github.com/NekoAnimeT/installers/archive/refs/heads/main.tar.gz}"

say()  { printf '\n==> %s\n' "$1"; }
fail() { printf '\nخطا: %s\n' "$1" >&2; exit 1; }

if [ "${PLANASLI_SKIP_SYSTEM:-0}" != "1" ]; then
  [ "$(id -u)" -eq 0 ] || fail "این اسکریپت باید با دسترسی root اجرا شود."
fi

say "دانلود آخرین نسخه پنل از گیت‌هاب..."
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

exec bash "$EXTRACTED/install.sh" --update "$@"
