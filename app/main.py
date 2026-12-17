"""PlanAsli Panel — پنل مدیریت ربات‌های تلگرام پایتون روی سرور شخصی."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import core, manager

app = FastAPI(title="PlanAsli Panel", docs_url=None, redoc_url=None,
              openapi_url=None)
STARTED_AT = int(time.time())
SESSION_COOKIE = "planasli_session"
MAX_UPLOAD = 200 * 1024 * 1024  # 200MB


@app.on_event("startup")
def _startup() -> None:
    core.init_db()
    manager.reconcile_on_startup()


# ---------------- احراز هویت و CSRF ----------------

def _session(request: Request) -> dict | None:
    return core.parse_session_token(request.cookies.get(SESSION_COOKIE))


def _unauthorized() -> JSONResponse:
    return JSONResponse({"detail": "ابتدا وارد پنل شوید."}, status_code=401)


def _check_csrf(request: Request) -> bool:
    token = request.cookies.get(SESSION_COOKIE, "")
    sent = request.headers.get("x-csrf-token", "")
    return bool(sent) and sent == core.csrf_token(token)


def guard(request: Request, csrf: bool = True) -> JSONResponse | None:
    if _session(request) is None:
        return _unauthorized()
    if csrf and request.method not in ("GET", "HEAD") and not _check_csrf(request):
        return JSONResponse({"detail": "توکن امنیتی نامعتبر است؛ صفحه را "
                                       "تازه‌سازی کنید."}, status_code=403)
    return None


class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(body: LoginBody, request: Request):
    if not core.verify_admin(body.username.strip(), body.password):
        return JSONResponse({"detail": "نام کاربری یا رمز عبور اشتباه است."},
                            status_code=401)
    token = core.make_session_token(body.username.strip())
    resp = JSONResponse({"ok": True, "username": body.username.strip(),
                         "csrf": core.csrf_token(token)})
    resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax",
                    max_age=7 * 86400, path="/",
                    secure=request.url.scheme == "https")
    return resp


@app.post("/api/logout")
def logout(request: Request):
    if (err := guard(request)) is not None:
        return err
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@app.get("/api/me")
def me(request: Request):
    session = _session(request)
    if session is None:
        return _unauthorized()
    token = request.cookies.get(SESSION_COOKIE, "")
    return {"username": session["u"], "csrf": core.csrf_token(token),
            "version": core.version()}


# ---------------- آمار سرور ----------------

_STATS_LOCK = threading.Lock()
_STATS_PREV: dict = {}


def _read_cpu_times() -> tuple[int, int] | None:
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("cpu "):
                parts = [int(x) for x in line.split()[1:]]
                idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
                return idle, sum(parts)
    except (OSError, ValueError, IndexError):
        pass
    return None


def _read_meminfo() -> tuple[int, int] | None:
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            info[key.strip()] = int(rest.split()[0]) * 1024  # kB -> bytes
        total = info["MemTotal"]
        available = info.get("MemAvailable", info.get("MemFree", 0))
        return total - available, total
    except (OSError, ValueError, KeyError, IndexError):
        return None


def _read_net_dev() -> tuple[int, int] | None:
    rx = tx = 0
    found = False
    try:
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            iface, _, rest = line.partition(":")
            if iface.strip() == "lo":
                continue
            fields = rest.split()
            rx += int(fields[0])
            tx += int(fields[8])
            found = True
    except (OSError, ValueError, IndexError):
        return None
    return (rx, tx) if found else None


def _read_uptime() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


@app.get("/api/server/stats")
def server_stats(request: Request):
    if (err := guard(request)) is not None:
        return err
    now = time.time()
    cpu_now = _read_cpu_times()
    net_now = _read_net_dev()
    with _STATS_LOCK:
        prev = dict(_STATS_PREV)
        _STATS_PREV.update({"time": now, "cpu": cpu_now, "net": net_now})

    cpu_percent = None
    if cpu_now and prev.get("cpu"):
        idle_delta = cpu_now[0] - prev["cpu"][0]
        total_delta = cpu_now[1] - prev["cpu"][1]
        if total_delta > 0:
            cpu_percent = round(max(0.0, min(100.0,
                                100.0 * (1 - idle_delta / total_delta))), 1)

    net_rx_rate = net_tx_rate = None
    if net_now and prev.get("net") and prev.get("time"):
        elapsed = now - prev["time"]
        if elapsed > 0:
            net_rx_rate = max(0.0, (net_now[0] - prev["net"][0]) / elapsed)
            net_tx_rate = max(0.0, (net_now[1] - prev["net"][1]) / elapsed)

    mem = _read_meminfo()
    ram_used, ram_total = mem if mem else (None, None)
    try:
        disk = shutil.disk_usage(core.DATA_DIR)
        disk_used, disk_total = disk.used, disk.total
    except OSError:
        disk_used = disk_total = None
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        load = [None, None, None]
    bots = [manager.bot_status(b) for b in manager.list_bots()]
    return {
        "cpu_percent": cpu_percent,
        "cpu_cores": os.cpu_count(),
        "ram_used": ram_used,
        "ram_total": ram_total,
        "ram_percent": (round(100.0 * ram_used / ram_total, 1)
                        if ram_used is not None and ram_total else None),
        "disk_used": disk_used,
        "disk_total": disk_total,
        "disk_percent": (round(100.0 * disk_used / disk_total, 1)
                         if disk_used is not None and disk_total else None),
        "load": load,
        "uptime_seconds": _read_uptime(),
        "net_rx_rate": net_rx_rate,
        "net_tx_rate": net_tx_rate,
        "bots_total": len(bots),
        "bots_running": sum(1 for b in bots if b.get("status") == "running"),
        "version": core.version(),
    }


# ---------------- ربات‌ها ----------------

class BotCreate(BaseModel):
    name: str
    source_type: str = "upload"
    source_url: str = ""
    branch: str = "main"
    build_cmd: str = manager.DEFAULT_BUILD_CMD
    start_cmd: str = "python3 main.py"


@app.get("/api/bots")
def bots_list(request: Request):
    if (err := guard(request)) is not None:
        return err
    return {"bots": [manager.bot_status(b) for b in manager.list_bots()]}


@app.post("/api/bots")
def bots_create(body: BotCreate, request: Request):
    if (err := guard(request)) is not None:
        return err
    name = body.name.strip()
    if not name or len(name) > 80:
        return JSONResponse({"detail": "نام ربات معتبر نیست."}, status_code=400)
    source_type = body.source_type.strip().lower()
    if source_type not in ("github", "upload"):
        return JSONResponse({"detail": "نوع منبع معتبر نیست."}, status_code=400)
    source_url = body.source_url.strip()
    branch = body.branch.strip() or "main"
    if source_type == "github":
        ok, value = manager.validate_repo_url(source_url)
        if not ok:
            return JSONResponse({"detail": value}, status_code=400)
        source_url = value
        ok, value = manager.validate_branch(branch)
        if not ok:
            return JSONResponse({"detail": value}, status_code=400)
        branch = value
    build_cmd = body.build_cmd.strip()[:500] or manager.DEFAULT_BUILD_CMD
    start_cmd = body.start_cmd.strip()[:500] or "python3 main.py"
    slug = manager.slugify(name)
    with core.db() as conn:
        base, suffix = slug, 2
        while conn.execute("SELECT 1 FROM bots WHERE slug=?",
                           (slug,)).fetchone():
            slug = f"{base}-{suffix}"
            suffix += 1
        cur = conn.execute(
            "INSERT INTO bots (name, slug, created_at, source_type, "
            "source_url, branch, build_cmd, start_cmd) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (name, slug, int(time.time()), source_type, source_url,
             branch, build_cmd, start_cmd))
        bot_id = cur.lastrowid
    manager.ensure_dirs(slug)
    manager.record_event(bot_id, "create", "سرویس ساخته شد.")
    detail = "ربات ساخته شد."
    if source_type == "github":
        ok, detail = manager.start_bot(bot_id, install_deps=True, deploy=True)
        if not ok:
            return JSONResponse({"detail": detail}, status_code=400)
        detail = "استقرار از گیت‌هاب شروع شد."
    return {"ok": True, "detail": detail,
            "bot": manager.bot_status(manager.get_bot(bot_id))}

def _bot_or_404(bot_id: int):
    bot = manager.get_bot(bot_id)
    if bot is None:
        return None, JSONResponse({"detail": "ربات پیدا نشد."}, status_code=404)
    return bot, None


@app.get("/api/bots/{bot_id}")
def bot_detail(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    with core.db() as conn:
        env = conn.execute(
            "SELECT key, value FROM env_vars WHERE bot_id=? ORDER BY key",
            (bot_id,)).fetchall()
    detail = manager.bot_status(bot)
    detail["env"] = [{"key": r["key"], "value": r["value"]} for r in env]
    detail["events"] = manager.list_events(bot_id)
    return {"bot": detail}


@app.delete("/api/bots/{bot_id}")
def bot_delete(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    manager.stop_bot(bot_id)
    with core.db() as conn:
        conn.execute("DELETE FROM env_vars WHERE bot_id=?", (bot_id,))
        conn.execute("DELETE FROM bots WHERE id=?", (bot_id,))
    shutil.rmtree(manager.bot_dir(bot["slug"]), ignore_errors=True)
    return {"ok": True}


@app.post("/api/bots/{bot_id}/start")
def bot_start(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    ok, msg = manager.start_bot(bot_id)
    return JSONResponse({"ok": ok, "detail": msg},
                        status_code=200 if ok else 400)


@app.post("/api/bots/{bot_id}/stop")
def bot_stop(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    ok, msg = manager.stop_bot(bot_id)
    return {"ok": ok, "detail": msg}


@app.post("/api/bots/{bot_id}/restart")
def bot_restart(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    manager.stop_bot(bot_id)
    ok, msg = manager.start_bot(bot_id)
    return JSONResponse({"ok": ok, "detail": msg},
                        status_code=200 if ok else 400)


@app.post("/api/bots/{bot_id}/redeploy")
def bot_redeploy(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    ok, msg = manager.redeploy_bot(bot_id)
    return JSONResponse({"ok": ok, "detail": msg},
                        status_code=200 if ok else 400)


@app.post("/api/bots/{bot_id}/install-deps")
def bot_install_deps(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    if bot_id in manager._installing:
        return JSONResponse({"detail": "نصب در حال انجام است."}, status_code=409)
    manager._installing.add(bot_id)

    def _run():
        try:
            manager.install_dependencies(
                bot, lambda t: manager._append_log(bot["slug"], t))
        finally:
            manager._installing.discard(bot_id)

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "detail": "نصب وابستگی‌ها شروع شد؛ لاگ را ببینید."}


class BotSettings(BaseModel):
    entrypoint: str | None = None
    auto_restart: bool | None = None
    name: str | None = None
    source_type: str | None = None
    source_url: str | None = None
    branch: str | None = None
    build_cmd: str | None = None
    start_cmd: str | None = None


@app.put("/api/bots/{bot_id}/settings")
def bot_settings(bot_id: int, body: BotSettings, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    fields = {}
    if body.entrypoint is not None:
        entry = body.entrypoint.strip().lstrip("/")
        if not entry or ".." in Path(entry).parts:
            return JSONResponse({"detail": "فایل اجرایی معتبر نیست."},
                                status_code=400)
        fields["entrypoint"] = entry
    if body.auto_restart is not None:
        fields["auto_restart"] = 1 if body.auto_restart else 0
    if body.name is not None and body.name.strip():
        fields["name"] = body.name.strip()[:80]
    if body.source_type is not None:
        source_type = body.source_type.strip().lower()
        if source_type not in ("github", "upload"):
            return JSONResponse({"detail": "نوع منبع معتبر نیست."},
                                status_code=400)
        fields["source_type"] = source_type
    if body.source_url is not None:
        fields["source_url"] = body.source_url.strip()[:500]
    if body.branch is not None:
        ok, value = manager.validate_branch(body.branch)
        if not ok:
            return JSONResponse({"detail": value}, status_code=400)
        fields["branch"] = value
    effective_source = fields.get(
        "source_type", manager._field(bot, "source_type", "upload"))
    effective_url = fields.get(
        "source_url", manager._field(bot, "source_url", ""))
    if effective_source == "github":
        ok, value = manager.validate_repo_url(effective_url)
        if not ok:
            return JSONResponse({"detail": value}, status_code=400)
        fields["source_url"] = value
    if body.build_cmd is not None:
        fields["build_cmd"] = body.build_cmd.strip()[:500]
    if body.start_cmd is not None:
        if not body.start_cmd.strip():
            return JSONResponse({"detail": "دستور اجرا نمی‌تواند خالی باشد."},
                                status_code=400)
        fields["start_cmd"] = body.start_cmd.strip()[:500]
    if fields:
        manager._update(bot_id, **fields)
        manager.record_event(bot_id, "settings", "تنظیمات سرویس به‌روزرسانی شد.")
    return {"ok": True, "bot": manager.bot_status(manager.get_bot(bot_id))}


class EnvBody(BaseModel):
    vars: list[dict]


@app.put("/api/bots/{bot_id}/env")
def bot_env_save(bot_id: int, body: EnvBody, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    cleaned = []
    for item in body.vars:
        key = str(item.get("key", "")).strip()
        value = str(item.get("value", ""))
        if not key:
            continue
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            return JSONResponse(
                {"detail": f"نام متغیر «{key}» معتبر نیست."}, status_code=400)
        cleaned.append((key, value))
    with core.db() as conn:
        conn.execute("DELETE FROM env_vars WHERE bot_id=?", (bot_id,))
        conn.executemany(
            "INSERT INTO env_vars (bot_id, key, value) VALUES (?, ?, ?)",
            [(bot_id, k, v) for k, v in cleaned])
    manager.write_env_file(bot)
    manager.record_event(bot_id, "env",
                         "تنظیمات متغیرهای محیطی به‌روزرسانی شد.")
    return {"ok": True,
            "detail": "متغیرها ذخیره شدند؛ با ری‌استارت ربات اعمال می‌شوند."}


# ---------------- سورس ربات ----------------

def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> int:
    """استخراج امن زیپ با جلوگیری از خروج از پوشه مقصد."""
    dest = dest.resolve()
    count = 0
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        parts = [p for p in name.split("/") if p not in ("", ".", "..")]
        if not parts:
            continue
        target = (dest / Path(*parts)).resolve()
        if dest not in target.parents and target != dest:
            raise ValueError(f"مسیر ناامن در فایل زیپ: {info.filename}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        count += 1
    return count


def _strip_single_root(folder: Path) -> None:
    """اگر فایل اجرایی داخل یک پوشه ریشه واحد بود، محتوا را بالا می‌آورد."""
    if manager.detect_entrypoint_from(folder):
        return  # فایل اجرایی در ریشه هست
    subdirs = [p for p in folder.iterdir() if p.is_dir()]
    candidates = [d for d in subdirs if manager.detect_entrypoint_from(d)]
    if len(candidates) != 1:
        return
    root = candidates[0]
    for child in list(root.iterdir()):
        dest = folder / child.name
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        shutil.move(str(child), str(dest))
    root.rmdir()


@app.post("/api/bots/{bot_id}/upload")
async def bot_upload(bot_id: int, request: Request,
                     file: UploadFile = File(...)):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        return JSONResponse({"detail": "حجم فایل بیش از حد مجاز است."},
                            status_code=413)
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return JSONResponse({"detail": "فایل باید زیپ باشد."}, status_code=400)
    was_running = manager.bot_status(bot)["status"] == "running"
    if was_running:
        manager.stop_bot(bot_id)
    folder = manager.app_dir(bot["slug"])
    env_backup = None
    env_file = folder / ".env"
    if env_file.exists():
        env_backup = env_file.read_bytes()
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            count = _safe_extract(zf, folder)
    except (ValueError, zipfile.BadZipFile) as exc:
        return JSONResponse({"detail": f"استخراج زیپ ناموفق بود: {exc}"},
                            status_code=400)
    _strip_single_root(folder)
    if env_backup is not None:
        env_file.write_bytes(env_backup)
    manager.write_env_file(bot)
    detected = manager.detect_entrypoint(bot["slug"])
    if detected:
        manager._update(bot_id, entrypoint=detected)
    manager._update(bot_id, source_type="upload")
    manager._append_log(bot["slug"],
                        f"[panel] سورس جدید آپلود شد ({count} فایل).")
    manager.record_event(bot_id, "deploy", "سورس جدید با فایل ZIP آپلود شد.")
    return {"ok": True, "files": count, "entrypoint": detected,
            "detail": "سورس آپلود شد." + (" ربات متوقف شد؛ دوباره اجراش کنید."
                                          if was_running else "")}


@app.get("/api/bots/{bot_id}/files")
def bot_files(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    folder = manager.app_dir(bot["slug"])
    files = []
    if folder.exists():
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(folder)
            if "venv" in rel.parts or "__pycache__" in rel.parts:
                continue
            files.append({
                "path": str(rel),
                "dir": path.is_dir(),
                "size": path.stat().st_size if path.is_file() else None,
            })
            if len(files) >= 500:
                break
    return {"files": files}


def _zip_folder(folder: Path, skip_venv: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if folder.exists():
            for path in sorted(folder.rglob("*")):
                rel = path.relative_to(folder)
                if skip_venv and ("venv" in rel.parts
                                  or "__pycache__" in rel.parts):
                    continue
                if path.is_file():
                    zf.write(path, str(rel))
    return buf.getvalue()


@app.get("/api/bots/{bot_id}/download-source")
def bot_download_source(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    data = _zip_folder(manager.app_dir(bot["slug"]))
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition":
            f'attachment; filename="{bot["slug"]}-source.zip"'})


# ---------------- لاگ ----------------

@app.get("/api/bots/{bot_id}/logs")
def bot_logs(bot_id: int, request: Request, lines: int = 300):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    lines = max(10, min(lines, 2000))
    return {"logs": manager.tail_logs(bot["slug"], lines),
            "status": manager.bot_status(bot)["status"]}


@app.post("/api/bots/{bot_id}/logs/clear")
def bot_logs_clear(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    path = manager.log_path(bot["slug"])
    if path.exists():
        path.write_text("", encoding="utf-8")
    return {"ok": True}


@app.get("/api/bots/{bot_id}/logs/download")
def bot_logs_download(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    path = manager.log_path(bot["slug"])
    data = path.read_bytes() if path.exists() else b""
    return Response(data, media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition":
            f'attachment; filename="{bot["slug"]}.log"'})


# ---------------- بکاپ و ریستور ----------------

def _make_backup_zip(bot_id: int | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        meta = {"panel": "PlanAsli Panel", "version": core.version(),
                "created_at": int(time.time()),
                "scope": "bot" if bot_id else "full"}
        zf.writestr("backup-meta.json",
                    json.dumps(meta, ensure_ascii=False, indent=2))
        if bot_id is None:
            if core.DB_PATH.exists():
                # کپی سازگار از دیتابیس در حال استفاده
                tmp = core.DATA_DIR / ".backup-tmp.db"
                with core.db() as conn:
                    conn.execute("VACUUM INTO ?", (str(tmp),))
                zf.write(tmp, "data/panel.db")
                tmp.unlink(missing_ok=True)
            if core.CONFIG_PATH.exists():
                zf.write(core.CONFIG_PATH, "data/config.json")
            bots = manager.list_bots()
        else:
            bot = manager.get_bot(bot_id)
            bots = [bot] if bot else []
            if bot:
                with core.db() as conn:
                    env = conn.execute(
                        "SELECT key, value FROM env_vars WHERE bot_id=?",
                        (bot_id,)).fetchall()
                zf.writestr("bot.json", json.dumps({
                    "name": bot["name"], "slug": bot["slug"],
                    "entrypoint": bot["entrypoint"],
                    "source_type": manager._field(bot, "source_type", "upload"),
                    "source_url": manager._field(bot, "source_url", ""),
                    "branch": manager._field(bot, "branch", "main"),
                    "build_cmd": manager._field(
                        bot, "build_cmd", manager.DEFAULT_BUILD_CMD),
                    "start_cmd": manager._field(bot, "start_cmd", ""),
                    "auto_restart": bool(bot["auto_restart"]),
                    "env": [{"key": r["key"], "value": r["value"]}
                            for r in env],
                }, ensure_ascii=False, indent=2))
        for bot in bots:
            folder = manager.app_dir(bot["slug"])
            if folder.exists():
                for path in sorted(folder.rglob("*")):
                    rel = path.relative_to(manager.bot_dir(bot["slug"]))
                    if "venv" in rel.parts or "__pycache__" in rel.parts:
                        continue
                    if path.is_file():
                        zf.write(path, f"bots/{bot['slug']}/{rel}")
    return buf.getvalue()


@app.get("/api/backup")
def backup_download(request: Request):
    if (err := guard(request)) is not None:
        return err
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Response(_make_backup_zip(), media_type="application/zip",
                    headers={"Content-Disposition":
                             f'attachment; filename="planasli-backup-{stamp}.zip"'})


@app.get("/api/bots/{bot_id}/backup")
def bot_backup(bot_id: int, request: Request):
    if (err := guard(request)) is not None:
        return err
    bot, err = _bot_or_404(bot_id)
    if err:
        return err
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Response(_make_backup_zip(bot_id), media_type="application/zip",
                    headers={"Content-Disposition":
                             f'attachment; filename="{bot["slug"]}-backup-{stamp}.zip"'})


@app.post("/api/restore")
async def restore(request: Request, file: UploadFile = File(...)):
    if (err := guard(request)) is not None:
        return err
    data = await file.read()
    if len(data) > MAX_UPLOAD * 2:
        return JSONResponse({"detail": "حجم فایل بیش از حد مجاز است."},
                            status_code=413)
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return JSONResponse({"detail": "فایل بکاپ باید زیپ باشد."},
                            status_code=400)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        if "backup-meta.json" not in names:
            return JSONResponse(
                {"detail": "این فایل بکاپ معتبر پنل PlanAsli نیست."},
                status_code=400)
        meta = json.loads(zf.read("backup-meta.json").decode("utf-8"))
        # توقف همه ربات‌ها پیش از جایگزینی داده
        for bot in manager.list_bots():
            manager.stop_bot(bot["id"])
        if meta.get("scope") == "full" and "data/panel.db" in names:
            tmp = core.DATA_DIR / ".restore-tmp.db"
            tmp.write_bytes(zf.read("data/panel.db"))
            for suffix in ("", "-wal", "-shm"):
                Path(str(core.DB_PATH) + suffix).unlink(missing_ok=True)
            tmp.replace(core.DB_PATH)
            if "data/config.json" in names:
                try:
                    saved = json.loads(zf.read("data/config.json").decode())
                    cfg = dict(core.CONFIG)
                    for key in ("domain", "update_url"):
                        if key in saved:
                            cfg[key] = saved[key]
                    core.save_config(cfg)
                except (ValueError, UnicodeDecodeError):
                    pass
            # سورس ربات‌ها
            shutil.rmtree(core.BOTS_DIR, ignore_errors=True)
            core.BOTS_DIR.mkdir(parents=True, exist_ok=True)
            for info in zf.infolist():
                if info.filename.startswith("bots/") and not info.is_dir():
                    rel = Path(info.filename).relative_to("bots")
                    target = (core.BOTS_DIR / rel).resolve()
                    if core.BOTS_DIR.resolve() not in target.parents:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info.filename))
            core.init_db()
            return {"ok": True, "detail": "بکاپ کامل بازیابی شد. ربات‌ها "
                                          "متوقف‌اند؛ هر کدام را لازم دارید "
                                          "دوباره اجرا کنید."}
        if meta.get("scope") == "bot" and "bot.json" in names:
            info_bot = json.loads(zf.read("bot.json").decode("utf-8"))
            name = info_bot.get("name", "ربات بازیابی‌شده")
            slug = manager.slugify(info_bot.get("slug") or name)
            with core.db() as conn:
                base, suffix = slug, 2
                while conn.execute("SELECT 1 FROM bots WHERE slug=?",
                                   (slug,)).fetchone():
                    slug = f"{base}-{suffix}"
                    suffix += 1
                cur = conn.execute(
                    "INSERT INTO bots (name, slug, entrypoint, auto_restart,"
                    " created_at, source_type, source_url, branch, "
                    "build_cmd, start_cmd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (name, slug, info_bot.get("entrypoint", "main.py"),
                     1 if info_bot.get("auto_restart", True) else 0,
                     int(time.time()),
                     info_bot.get("source_type", "upload"),
                     info_bot.get("source_url", ""),
                     info_bot.get("branch", "main"),
                     info_bot.get("build_cmd", manager.DEFAULT_BUILD_CMD),
                     info_bot.get("start_cmd", "")))
                new_id = cur.lastrowid
                for item in info_bot.get("env", []):
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",
                                    item.get("key", "")):
                        conn.execute(
                            "INSERT OR REPLACE INTO env_vars VALUES (?, ?, ?)",
                            (new_id, item["key"], item.get("value", "")))
            manager.ensure_dirs(slug)
            prefix = f"bots/{info_bot.get('slug')}/"
            for info in zf.infolist():
                if info.filename.startswith(prefix) and not info.is_dir():
                    rel = Path(info.filename).relative_to(prefix.rstrip("/"))
                    target = (manager.bot_dir(slug) / rel).resolve()
                    if manager.bot_dir(slug).resolve() not in target.parents:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(info.filename))
            bot = manager.get_bot(new_id)
            manager.write_env_file(bot)
            return {"ok": True,
                    "detail": f"ربات «{name}» بازیابی شد و متوقف است."}
    return JSONResponse({"detail": "ساختار بکاپ شناخته نشد."}, status_code=400)


# ---------------- تنظیمات و آپدیت پنل ----------------

@app.get("/api/settings")
def settings_get(request: Request):
    if (err := guard(request)) is not None:
        return err
    cfg = core.load_config()
    return {
        "version": core.version(),
        "username": core.admin_username(),
        "domain": cfg.get("domain", ""),
        "port": cfg.get("port"),
        "host": cfg.get("host"),
        "update_url": core.get_setting("update_url",
                                       cfg.get("update_url",
                                               core.DEFAULT_UPDATE_URL)),
        "panel_uptime_seconds": int(time.time()) - STARTED_AT,
        "bots_total": len(manager.list_bots()),
    }


class SettingsBody(BaseModel):
    update_url: str | None = None


@app.put("/api/settings")
def settings_put(body: SettingsBody, request: Request):
    if (err := guard(request)) is not None:
        return err
    if body.update_url is not None:
        url = body.update_url.strip()
        if url and not url.startswith(("https://", "http://")):
            return JSONResponse({"detail": "آدرس منبع آپدیت معتبر نیست."},
                                status_code=400)
        core.set_setting("update_url", url)
    return {"ok": True}


class PasswordBody(BaseModel):
    current_password: str
    new_password: str
    username: str | None = None


@app.post("/api/settings/password")
def settings_password(body: PasswordBody, request: Request):
    if (err := guard(request)) is not None:
        return err
    if not core.verify_admin(core.admin_username(), body.current_password):
        return JSONResponse({"detail": "رمز فعلی اشتباه است."}, status_code=401)
    if len(body.new_password) < 8:
        return JSONResponse({"detail": "رمز جدید حداقل ۸ نویسه باشد."},
                            status_code=400)
    username = (body.username or core.admin_username()).strip()
    if not username:
        return JSONResponse({"detail": "نام کاربری معتبر نیست."},
                            status_code=400)
    core.set_admin(username, body.new_password)
    token = core.make_session_token(username)
    resp = JSONResponse({"ok": True, "username": username,
                         "csrf": core.csrf_token(token),
                         "detail": "اطلاعات ورود به‌روز شد."})
    resp.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax",
                    max_age=7 * 86400, path="/",
                    secure=request.url.scheme == "https")
    return resp


UPDATE_LOG = core.DATA_DIR / "update.log"


def _ulog(text: str) -> None:
    core.DATA_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(UPDATE_LOG, "a", encoding="utf-8") as fh:
        fh.write(f"[{stamp}] {text}\n")


def _find_update_root(folder: Path) -> Path | None:
    if (folder / "app" / "main.py").is_file():
        return folder
    for child in folder.iterdir():
        if child.is_dir() and (child / "app" / "main.py").is_file():
            return child
    return None


def _do_update(url: str) -> tuple[bool, str]:
    """دانلود و نصب نسخه جدید؛ داده‌ها و ربات‌ها دست‌نخورده می‌مانند."""
    tmp = core.DATA_DIR / "update-tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    archive = tmp / "update.zip"
    _ulog(f"شروع آپدیت از {url}")
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "PlanAsli-Panel-Updater"})
        with urllib.request.urlopen(req, timeout=120) as resp, \
                open(archive, "wb") as out:
            shutil.copyfileobj(resp, out)
    except Exception as exc:  # noqa: BLE001
        _ulog(f"دانلود ناموفق بود: {exc}")
        return False, "دانلود آپدیت ناموفق بود؛ نسخه فعلی سالم ماند."
    if not zipfile.is_zipfile(archive):
        _ulog("فایل دانلودشده زیپ معتبر نیست.")
        return False, "فایل آپدیت معتبر نیست؛ نسخه فعلی سالم ماند."
    extract = tmp / "extracted"
    extract.mkdir()
    try:
        with zipfile.ZipFile(archive) as zf:
            _safe_extract(zf, extract)
    except Exception as exc:  # noqa: BLE001
        _ulog(f"استخراج ناموفق بود: {exc}")
        return False, "استخراج آپدیت ناموفق بود؛ نسخه فعلی سالم ماند."
    root = _find_update_root(extract)
    if root is None:
        _ulog("ساختار بسته آپدیت شناخته نشد (app/main.py پیدا نشد).")
        return False, "ساختار بسته آپدیت معتبر نیست؛ نسخه فعلی سالم ماند."
    # پشتیبان از کد فعلی
    backup_dir = core.DATA_DIR / f"code-backup-{time.strftime('%Y%m%d-%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for item in ("app", "static", "requirements.txt", "VERSION", "run.py"):
        src = core.ROOT / item
        if src.is_dir():
            shutil.copytree(src, backup_dir / item)
        elif src.exists():
            shutil.copy2(src, backup_dir / item)
    _ulog(f"از کد فعلی پشتیبان گرفته شد: {backup_dir.name}")
    try:
        for item in ("app", "static"):
            src = root / item
            if src.is_dir():
                shutil.rmtree(core.ROOT / item, ignore_errors=True)
                shutil.copytree(src, core.ROOT / item)
        for item in ("requirements.txt", "VERSION", "run.py",
                     "install.sh", "uninstall.sh", "README-fa.md",
                     "README.md"):
            src = root / item
            if src.is_file():
                shutil.copy2(src, core.ROOT / item)
    except OSError as exc:
        _ulog(f"جایگزینی فایل‌ها ناموفق بود: {exc}؛ بازگردانی پشتیبان...")
        for item in ("app", "static"):
            if (backup_dir / item).is_dir():
                shutil.rmtree(core.ROOT / item, ignore_errors=True)
                shutil.copytree(backup_dir / item, core.ROOT / item)
        return False, "جایگزینی فایل‌ها ناموفق بود و نسخه قبلی برگشت."
    req = core.ROOT / "requirements.txt"
    if req.is_file():
        _ulog("نصب وابستگی‌های پنل...")
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install",
             "--disable-pip-version-check", "-q", "-r", str(req)],
            capture_output=True, text=True, timeout=600)
        if result.returncode != 0:
            _ulog("نصب وابستگی‌ها هشدار داد:\n"
                  + (result.stderr or "")[-1000:])
    new_version = core.version()
    _ulog(f"آپدیت نصب شد. نسخه جدید: {new_version}. ری‌استارت پنل...")
    shutil.rmtree(tmp, ignore_errors=True)
    return True, f"پنل به نسخه {new_version} آپدیت شد و ری‌استارت می‌شود."


def _restart_panel() -> None:
    time.sleep(2)
    if shutil.which("systemctl") and os.environ.get("INVOCATION_ID"):
        subprocess.Popen(["systemctl", "restart", "planasli-panel"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    os.execv(sys.executable, [sys.executable, "-m", "app.run"])


@app.post("/api/update")
def panel_update(request: Request):
    if (err := guard(request)) is not None:
        return err
    url = core.get_setting("update_url",
                           core.CONFIG.get("update_url",
                                           core.DEFAULT_UPDATE_URL))
    if not url:
        return JSONResponse({"detail": "منبع آپدیت تنظیم نشده است."},
                            status_code=400)
    ok, msg = _do_update(url)
    if ok:
        threading.Thread(target=_restart_panel, daemon=True).start()
    return JSONResponse({"ok": ok, "detail": msg},
                        status_code=200 if ok else 400)


@app.get("/api/update/log")
def panel_update_log(request: Request):
    if (err := guard(request)) is not None:
        return err
    text = UPDATE_LOG.read_text(encoding="utf-8", errors="replace") \
        if UPDATE_LOG.exists() else ""
    return {"log": "\n".join(text.splitlines()[-100:]),
            "version": core.version()}


@app.get("/api/health")
def health():
    return {"ok": True, "version": core.version()}


# ---------------- رابط کاربری ----------------

if core.STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=core.STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(core.STATIC_DIR / "index.html")
