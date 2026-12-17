"""هسته پنل PlanAsli: مسیرها، کانفیگ، دیتابیس و احراز هویت."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PLANASLI_DATA", ROOT / "data")).resolve()
BOTS_DIR = DATA_DIR / "bots"
DB_PATH = DATA_DIR / "panel.db"
CONFIG_PATH = DATA_DIR / "config.json"
STATIC_DIR = ROOT / "static"

DEFAULT_UPDATE_URL = "https://github.com/NekoAnimeT/installers/archive/refs/heads/main.zip"

DEFAULT_CONFIG = {
    "host": "127.0.0.1",
    "port": 8080,
    "domain": "",
    "secret_key": "",
    "update_url": DEFAULT_UPDATE_URL,
}


def version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "1.0.0"
    except OSError:
        return "1.0.0"


def load_config() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOTS_DIR.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if k in DEFAULT_CONFIG})
        except (OSError, ValueError):
            pass
    if not cfg.get("secret_key"):
        cfg["secret_key"] = secrets.token_hex(32)
        save_config(cfg)
    # متغیرهای محیطی بر کانفیگ اولویت دارند
    if os.environ.get("PLANASLI_HOST"):
        cfg["host"] = os.environ["PLANASLI_HOST"]
    if os.environ.get("PLANASLI_PORT"):
        try:
            cfg["port"] = int(os.environ["PLANASLI_PORT"])
        except ValueError:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    keep = {k: cfg.get(k, DEFAULT_CONFIG[k]) for k in DEFAULT_CONFIG}
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_PATH)


CONFIG = load_config()
SECRET = CONFIG["secret_key"].encode()


# ---------------- دیتابیس ----------------

def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BOTS_DIR.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admin (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                username TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                slug TEXT NOT NULL UNIQUE,
                entrypoint TEXT NOT NULL DEFAULT 'main.py',
                auto_restart INTEGER NOT NULL DEFAULT 1,
                desired_state TEXT NOT NULL DEFAULT 'stopped',
                pid INTEGER,
                restart_count INTEGER NOT NULL DEFAULT 0,
                last_exit_code INTEGER,
                created_at INTEGER NOT NULL,
                last_started_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS env_vars (
                bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
                key TEXT NOT NULL,
                value TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (bot_id, key)
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS bot_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_bot_events_bot_time
                ON bot_events(bot_id, created_at DESC);
            """
        )
        # مهاجرت امن نصب‌های قدیمی: ستون‌های منبع و دستورهای Build/Start
        columns = {row[1] for row in conn.execute("PRAGMA table_info(bots)")}
        migrations = {
            "source_type": "TEXT NOT NULL DEFAULT 'upload'",
            "source_url": "TEXT NOT NULL DEFAULT ''",
            "branch": "TEXT NOT NULL DEFAULT 'main'",
            "build_cmd": "TEXT NOT NULL DEFAULT 'pip install -r requirements.txt'",
            "start_cmd": "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in migrations.items():
            if column not in columns:
                conn.execute(
                    f"ALTER TABLE bots ADD COLUMN {column} {definition}")
        conn.execute(
            "UPDATE bots SET source_type='upload' "
            "WHERE source_type IS NULL OR source_type=''")
        conn.execute(
            "UPDATE bots SET branch='main' WHERE branch IS NULL OR branch=''")
        conn.execute(
            "UPDATE bots SET build_cmd='pip install -r requirements.txt' "
            "WHERE build_cmd IS NULL OR build_cmd=''")
        conn.execute(
            "UPDATE bots SET start_cmd='python3 ' || entrypoint "
            "WHERE start_cmd IS NULL OR start_cmd=''")
    # ادمین اولیه از متغیر محیطی (نصب‌کننده تنظیم می‌کند)
    admin_user = os.environ.get("PLANASLI_ADMIN_USER", "").strip()
    admin_pass = os.environ.get("PLANASLI_ADMIN_PASS", "")
    with db() as conn:
        row = conn.execute("SELECT id FROM admin WHERE id=1").fetchone()
        if row is None:
            username = admin_user or "admin"
            password = admin_pass or secrets.token_urlsafe(12)
            salt, pw_hash = hash_password(password)
            conn.execute(
                "INSERT INTO admin (id, username, password_hash, salt) VALUES (1, ?, ?, ?)",
                (username, pw_hash, salt),
            )
            if not admin_pass:
                # فقط برای اولین اجرا؛ نصب‌کننده همیشه رمز را خودش می‌دهد
                note = DATA_DIR / "initial-admin-password.txt"
                note.write_text(f"{username}\n{password}\n", encoding="utf-8")
                try:
                    note.chmod(0o600)
                except OSError:
                    pass


def get_setting(key: str, default: str = "") -> str:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


# ---------------- رمز عبور و سشن ----------------

def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), 240_000
    )
    return salt, digest.hex()


def verify_admin(username: str, password: str) -> bool:
    with db() as conn:
        row = conn.execute("SELECT * FROM admin WHERE id=1").fetchone()
    if row is None or not hmac.compare_digest(row["username"], username):
        # محاسبه ساختگی برای ثابت ماندن زمان پاسخ
        hash_password(password, "00" * 16)
        return False
    _, digest = hash_password(password, row["salt"])
    return hmac.compare_digest(digest, row["password_hash"])


def admin_username() -> str:
    with db() as conn:
        row = conn.execute("SELECT username FROM admin WHERE id=1").fetchone()
    return row["username"] if row else "admin"


def set_admin(username: str, password: str) -> None:
    salt, pw_hash = hash_password(password)
    with db() as conn:
        conn.execute(
            "INSERT INTO admin (id, username, password_hash, salt) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET username=excluded.username, "
            "password_hash=excluded.password_hash, salt=excluded.salt",
            (username, pw_hash, salt),
        )


def make_session_token(username: str, days: int = 7) -> str:
    payload = {"u": username, "exp": int(time.time()) + days * 86400,
               "n": secrets.token_hex(8)}
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    sig = hmac.new(SECRET, raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def parse_session_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(SECRET, raw.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (ValueError, UnicodeDecodeError):
        return None
    if payload.get("exp", 0) < time.time():
        return None
    if payload.get("u") != admin_username():
        return None
    return payload


def csrf_token(session_token: str) -> str:
    return hmac.new(SECRET, ("csrf:" + session_token).encode(),
                    hashlib.sha256).hexdigest()
