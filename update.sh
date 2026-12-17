#!/usr/bin/env bash
# PlanAsli Panel updater -- downloads the latest version from GitHub and
# updates the existing install without touching data, bots, admin
# credentials or domain/SSL settings.
#
#   bash <(curl -Ls https://raw.githubusercontent.com/NekoAnimeT/installers/main/update.sh)
#
# (Re-running install.sh does the same thing.)
set -euo pipefail

REPO_TARBALL="${PLANASLI_REPO_TARBALL:-https://github.com/NekoAnimeT/installers/archive/refs/heads/main.tar.gz}"

if [ -t 1 ]; then
  C_RED=$'\033[0;31m'; C_BLUE=$'\033[0;36m'; C_RESET=$'\033[0m'
else
  C_RED=""; C_BLUE=""; C_RESET=""
fi
say()  { printf '\n%s==> %s%s\n' "$C_BLUE" "$1" "$C_RESET"; }
info() { printf '%s[INFO]%s %s\n' "$C_BLUE" "$C_RESET" "$1"; }
fail() { printf '\n%s[ERROR]%s %s\n' "$C_RED" "$C_RESET" "$1" >&2; exit 1; }

if [ "${PLANASLI_SKIP_SYSTEM:-0}" != "1" ]; then
  [ "$(id -u)" -eq 0 ] || fail "Please run this script as root."
fi

# Wait for apt/dpkg locks (e.g. unattended-upgrades) instead of dying on them.
export DEBIAN_FRONTEND=noninteractive
wait_for_apt_lock() {
  local waited=0 lock held
  while :; do
    held=""
    for lock in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock \
                /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
      if [ -e "$lock" ] && command -v fuser >/dev/null 2>&1 \
         && fuser "$lock" >/dev/null 2>&1; then
        held="$lock"
        break
      fi
    done
    [ -z "$held" ] && return 0
    if [ "$waited" -ge 300 ]; then
      fail "apt/dpkg is still locked after 300 seconds ($held). Wait for the other package operation to finish (or run: systemctl stop unattended-upgrades), then try again."
    fi
    info "Waiting for apt lock ($held) ... ${waited}s/300s"
    sleep 5
    waited=$((waited + 5))
  done
}

ensure_pkg() { # $1 = command, rest = packages
  local cmd="$1"; shift
  if ! command -v "$cmd" >/dev/null 2>&1; then
    wait_for_apt_lock
    apt-get update -qq
    wait_for_apt_lock
    apt-get install -y -qq "$@"
  fi
}

say "Downloading the latest panel version from GitHub..."
ensure_pkg curl curl ca-certificates
ensure_pkg tar tar

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
curl -fLs "$REPO_TARBALL" -o "$TMP_DIR/panel.tar.gz" \
  || fail "Failed to download the panel source from GitHub. Check the server connection and that the repository exists."
tar -xzf "$TMP_DIR/panel.tar.gz" -C "$TMP_DIR"
EXTRACTED="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
[ -n "$EXTRACTED" ] && [ -f "$EXTRACTED/install.sh" ] \
  || fail "The downloaded archive has an unexpected structure."

exec bash "$EXTRACTED/install.sh" --update "$@"
