"""مدیریت فرایند ربات‌ها: اجرا، توقف، ری‌استارت خودکار، لاگ و منابع."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from . import core

MAX_RETRIES = 5
BACKOFF_BASE = 3  # ثانیه
DEFAULT_BUILD_CMD = "pip install -r requirements.txt"

_lock = threading.Lock()
_procs: dict[int, subprocess.Popen] = {}
_stopping: set[int] = set()
_installing: set[int] = set()
_cpu_samples: dict[int, tuple[float, int]] = {}


def _field(row, key, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


def record_event(bot_id: int, kind: str, message: str) -> None:
    """رویداد واقعی ربات را برای نمای کلی ذخیره می‌کند."""
    try:
        with core.db() as conn:
            conn.execute(
                "INSERT INTO bot_events (bot_id, kind, message, created_at) "
                "VALUES (?, ?, ?, ?)",
                (bot_id, kind, message, int(time.time())))
            conn.execute(
                "DELETE FROM bot_events WHERE bot_id=? AND id NOT IN "
                "(SELECT id FROM bot_events WHERE bot_id=? "
                "ORDER BY created_at DESC, id DESC LIMIT 100)",
                (bot_id, bot_id))
    except Exception:
        pass


def list_events(bot_id: int, limit: int = 20) -> list[dict]:
    with core.db() as conn:
        rows = conn.execute(
            "SELECT kind, message, created_at FROM bot_events "
            "WHERE bot_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
            (bot_id, limit)).fetchall()
    return [dict(row) for row in rows]


def bot_dir(slug: str) -> Path:
    return core.BOTS_DIR / slug


def app_dir(slug: str) -> Path:
    return bot_dir(slug) / "app"


def venv_dir(slug: str) -> Path:
    return bot_dir(slug) / "venv"


def log_path(slug: str) -> Path:
    return bot_dir(slug) / "logs" / "bot.log"


def ensure_dirs(slug: str) -> None:
    app_dir(slug).mkdir(parents=True, exist_ok=True)
    log_path(slug).parent.mkdir(parents=True, exist_ok=True)


def slugify(name: str, bot_id_hint: int = 0) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower()).strip("-_")
    if not slug:
        import secrets
        slug = f"bot-{secrets.token_hex(3)}"
    return slug[:48]


def get_bot(bot_id: int):
    with core.db() as conn:
        return conn.execute("SELECT * FROM bots WHERE id=?", (bot_id,)).fetchone()


def list_bots():
    with core.db() as conn:
        return conn.execute("SELECT * FROM bots ORDER BY id").fetchall()


def _update(bot_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    with core.db() as conn:
        conn.execute(f"UPDATE bots SET {cols} WHERE id=?",
                     (*fields.values(), bot_id))


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OverflowError):
        return False
    # زامبی را زنده حساب نکن
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        if stat.rsplit(") ", 1)[-1].startswith("Z"):
            return False
    except OSError:
        pass
    return True


def bot_status(bot) -> dict:
    bot_id = bot["id"]
    with _lock:
        proc = _procs.get(bot_id)
    pid = proc.pid if proc else bot["pid"]
    running = bool(proc and proc.poll() is None) or (
        proc is None and _pid_alive(bot["pid"]))
    if running:
        status = "running"
    elif bot["desired_state"] == "running":
        status = "crashed"
    else:
        status = "stopped"
    uptime = None
    if running and bot["last_started_at"]:
        uptime = max(0, int(time.time()) - bot["last_started_at"])
    return {
        "id": bot_id,
        "name": bot["name"],
        "slug": bot["slug"],
        "entrypoint": bot["entrypoint"],
        "source_type": _field(bot, "source_type", "upload"),
        "source_url": _field(bot, "source_url", ""),
        "branch": _field(bot, "branch", "main"),
        "build_cmd": _field(bot, "build_cmd", DEFAULT_BUILD_CMD),
        "start_cmd": _field(bot, "start_cmd", "") or f"python3 {bot['entrypoint']}",
        "auto_restart": bool(bot["auto_restart"]),
        "status": status,
        "pid": pid if running else None,
        "uptime_seconds": uptime,
        "restart_count": bot["restart_count"],
        "last_exit_code": bot["last_exit_code"],
        "created_at": bot["created_at"],
        "has_source": any(app_dir(bot["slug"]).iterdir())
        if app_dir(bot["slug"]).exists() else False,
        "installing": bot_id in _installing,
        "resources": resources(pid) if running else None,
    }


def _proc_cpu_ticks(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    # نام فرایند داخل پرانتز ممکن است فاصله داشته باشد؛ بعد از آخرین ) می‌خوانیم.
    rest = stat.rsplit(") ", 1)[-1].split()
    try:
        # rest[0]=state(field3)، utime=field14، stime=field15
        return int(rest[11]) + int(rest[12])
    except (IndexError, ValueError):
        return None


def resources(pid: int | None) -> dict | None:
    """مصرف رم و CPU از /proc بدون وابستگی اضافه.

    CPU از اختلاف utime+stime بین دو نمونه محاسبه می‌شود؛ در اولین نمونه
    مقدار صفر برگردانده می‌شود و نمونه بعدی درصد واقعی را نشان می‌دهد.
    """
    if not pid:
        return None
    try:
        status = Path(f"/proc/{pid}/status").read_text()
    except OSError:
        return None
    rss_kb = None
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            rss_kb = int(line.split()[1])
            break
    cpu_percent = 0.0
    ticks = _proc_cpu_ticks(pid)
    now = time.monotonic()
    if ticks is not None:
        previous = _cpu_samples.get(pid)
        _cpu_samples[pid] = (now, ticks)
        if previous is not None:
            elapsed = now - previous[0]
            tick_delta = ticks - previous[1]
            if elapsed > 0 and tick_delta >= 0:
                clk_tck = os.sysconf("SC_CLK_TCK")
                cpu_percent = (tick_delta / clk_tck) / elapsed * 100
                cpu_percent = round(min(cpu_percent, 100 * (os.cpu_count() or 1)), 1)
    return {
        "ram_mb": round(rss_kb / 1024, 1) if rss_kb else None,
        "cpu_percent": cpu_percent,
    }

def detect_entrypoint_from(folder: Path) -> str | None:
    for candidate in ("main.py", "bot.py", "app.py", "run.py", "index.py"):
        if (folder / candidate).is_file():
            return candidate
    return None


def detect_entrypoint(slug: str) -> str | None:
    folder = app_dir(slug)
    found = detect_entrypoint_from(folder)
    if found:
        return found
    py_files = sorted(p.name for p in folder.glob("*.py")) if folder.exists() else []
    return py_files[0] if py_files else None


def write_env_file(bot) -> Path:
    """متغیرهای محیطی را در app/.env می‌نویسد و دیکشنری محیط را برمی‌گرداند."""
    ensure_dirs(bot["slug"])
    with core.db() as conn:
        rows = conn.execute(
            "SELECT key, value FROM env_vars WHERE bot_id=? ORDER BY key",
            (bot["id"],)).fetchall()
    lines = []
    for row in rows:
        value = row["value"].replace("\\", "\\\\").replace('"', '\\"') \
            .replace("\n", "\\n")
        lines.append(f'{row["key"]}="{value}"')
    path = app_dir(bot["slug"]) / ".env"
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return {row["key"]: row["value"] for row in rows}


def venv_python(slug: str) -> Path:
    return venv_dir(slug) / "bin" / "python"


def validate_repo_url(url: str) -> tuple[bool, str]:
    """فقط آدرس HTTPS معتبر گیت را قبول می‌کند (بدون اطلاعات ورود در URL)."""
    url = (url or "").strip()
    if not url or any(ch.isspace() for ch in url):
        return False, "آدرس مخزن معتبر نیست."
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return False, "آدرس مخزن باید با https:// شروع شود."
    if parsed.username or parsed.password:
        return False, "نام کاربری یا رمز را داخل آدرس مخزن نگذارید."
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.hostname.lower() == "github.com" and len(parts) < 2:
        return False, "آدرس گیت‌هاب باید شامل نام کاربر و مخزن باشد."
    if not parts:
        return False, "آدرس مخزن معتبر نیست."
    return True, url


def validate_branch(branch: str) -> tuple[bool, str]:
    branch = (branch or "main").strip()
    if (not branch or branch.startswith(("-", ".", "/"))
            or branch.endswith(("/", ".lock")) or ".." in branch
            or not re.fullmatch(r"[A-Za-z0-9._/-]+", branch)):
        return False, "نام شاخه معتبر نیست."
    return True, branch


def clone_command(url: str, branch: str, dest: Path) -> list[str]:
    return ["git", "clone", "--depth", "1", "--branch", branch,
            "--single-branch", url, str(dest)]


def _run_logged(command, log, cwd: Path | None = None,
                env: dict | None = None, timeout: int = 900) -> bool:
    try:
        result = subprocess.run(
            command, cwd=str(cwd) if cwd else None, env=env,
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        log("[panel] اجرای دستور بیش از حد طول کشید و متوقف شد.")
        return False
    except OSError as exc:
        log(f"[panel] اجرای دستور ناموفق بود: {exc}")
        return False
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    for line in output.splitlines()[-60:]:
        log(line)
    return result.returncode == 0


def _sync_entrypoint_after_deploy(bot) -> None:
    detected = detect_entrypoint(bot["slug"])
    if not detected:
        return
    fields = {"entrypoint": detected}
    old_start = (_field(bot, "start_cmd", "") or "").strip()
    if old_start in ("", f"python3 {bot['entrypoint']}",
                     f"python {bot['entrypoint']}"):
        fields["start_cmd"] = f"python3 {detected}"
    _update(bot["id"], **fields)


def deploy_github(bot, log) -> bool:
    """کلون اولیه یا به‌روزرسانی مخزن گیت‌هاب در پوشه سورس ربات."""
    ok, url_or_error = validate_repo_url(_field(bot, "source_url", ""))
    if not ok:
        log(f"[panel] {url_or_error}")
        return False
    ok, branch_or_error = validate_branch(_field(bot, "branch", "main"))
    if not ok:
        log(f"[panel] {branch_or_error}")
        return False
    url, branch = url_or_error, branch_or_error
    if shutil.which("git") is None:
        log("[panel] گیت روی سرور نصب نیست. با دستور apt install git نصبش کنید.")
        return False
    slug = bot["slug"]
    ensure_dirs(slug)
    folder = app_dir(slug)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    record_event(bot["id"], "deploy", "دریافت سورس از گیت‌هاب شروع شد.")
    if (folder / ".git").exists():
        log(f"[panel] به‌روزرسانی مخزن ({branch})...")
        commands = [
            ["git", "-C", str(folder), "remote", "set-url", "origin", url],
            ["git", "-C", str(folder), "fetch", "--depth", "1", "origin", branch],
            ["git", "-C", str(folder), "checkout", "-B", branch, "FETCH_HEAD"],
            ["git", "-C", str(folder), "reset", "--hard", "FETCH_HEAD"],
            ["git", "-C", str(folder), "clean", "-fd", "-e", ".env"],
        ]
        for command in commands:
            if not _run_logged(command, log, env=env, timeout=600):
                log("[panel] به‌روزرسانی مخزن ناموفق بود.")
                record_event(bot["id"], "error", "به‌روزرسانی مخزن ناموفق بود.")
                return False
    else:
        log(f"[panel] کلون مخزن ({branch})...")
        tmp = bot_dir(slug) / ".clone-tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        if not _run_logged(clone_command(url, branch, tmp), log,
                           env=env, timeout=600):
            shutil.rmtree(tmp, ignore_errors=True)
            log("[panel] کلون مخزن ناموفق بود.")
            record_event(bot["id"], "error", "کلون مخزن ناموفق بود.")
            return False
        env_backup = None
        env_file = folder / ".env"
        if env_file.exists():
            env_backup = env_file.read_bytes()
        shutil.rmtree(folder, ignore_errors=True)
        shutil.move(str(tmp), str(folder))
        if env_backup is not None:
            (folder / ".env").write_bytes(env_backup)
    write_env_file(get_bot(bot["id"]) or bot)
    _sync_entrypoint_after_deploy(get_bot(bot["id"]) or bot)
    log("[panel] سورس از گیت‌هاب دریافت شد.")
    record_event(bot["id"], "deploy", "سورس از گیت‌هاب با موفقیت دریافت شد.")
    return True


def _venv_env(bot) -> dict:
    env = dict(os.environ)
    env.update(write_env_file(bot))
    venv_bin = venv_dir(bot["slug"]) / "bin"
    env["VIRTUAL_ENV"] = str(venv_dir(bot["slug"]))
    env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def ensure_venv(bot, log) -> bool:
    slug = bot["slug"]
    ensure_dirs(slug)
    py = venv_python(slug)
    if py.exists():
        return True
    log("[panel] ساخت محیط مجازی ربات...")
    result = subprocess.run(
        [sys.executable, "-m", "venv", str(venv_dir(slug))],
        capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        log("[panel] ساخت venv ناموفق بود:\n" + (result.stderr or "")[-2000:])
        return False
    return True


def run_build_command(bot, log) -> bool:
    """دستور Build را داخل venv ربات اجرا می‌کند.

    دستور با bash و PATH مقدم venv اجرا می‌شود؛ پس python و pip داخل دستور
    به باینری‌های venv اشاره می‌کنند.
    """
    if not ensure_venv(bot, log):
        return False
    command = (_field(bot, "build_cmd", DEFAULT_BUILD_CMD) or "").strip()
    if not command:
        log("[panel] دستور Build خالی است؛ رد شد.")
        return True
    if command == DEFAULT_BUILD_CMD and not (
            app_dir(bot["slug"]) / "requirements.txt").is_file():
        log("[panel] فایل requirements.txt وجود ندارد؛ نصب وابستگی رد شد.")
        return True
    log(f"[panel] اجرای دستور Build: {command}")
    record_event(bot["id"], "build", "اجرای دستور Build شروع شد.")
    ok = _run_logged(["/bin/bash", "-lc", command], log,
                     cwd=app_dir(bot["slug"]), env=_venv_env(bot),
                     timeout=900)
    if ok:
        log("[panel] دستور Build با موفقیت تمام شد.")
        record_event(bot["id"], "build", "دستور Build با موفقیت تمام شد.")
    else:
        log("[panel] دستور Build ناموفق بود.")
        record_event(bot["id"], "error", "دستور Build ناموفق بود.")
    return ok


def install_dependencies(bot, log) -> bool:
    """سازگاری با API قبلی: همان اجرای دستور Build ربات است."""
    return run_build_command(bot, log)

def _append_log(slug: str, text: str) -> None:
    ensure_dirs(slug)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path(slug), "a", encoding="utf-8") as fh:
        fh.write(f"[{stamp}] {text}\n")


def start_bot(bot_id: int, install_deps: bool = True,
              deploy: bool = False) -> tuple[bool, str]:
    bot = get_bot(bot_id)
    if bot is None:
        return False, "ربات پیدا نشد."
    status = bot_status(bot)
    if status["status"] == "running" and not deploy:
        return True, "ربات از قبل در حال اجراست."
    if bot_id in _installing:
        return False, "عملیات استقرار در حال انجام است؛ کمی صبر کنید."
    is_github = _field(bot, "source_type", "upload") == "github"
    if not is_github and not status["has_source"]:
        return False, "سورس ربات آپلود نشده است."
    if status["status"] == "running" and deploy:
        stop_bot(bot_id)
        bot = get_bot(bot_id)

    def _run() -> None:
        _installing.add(bot_id)
        try:
            current = get_bot(bot_id)
            if current is None:
                return
            needs_clone = is_github and not (
                app_dir(current["slug"]) / ".git").exists()
            if deploy and is_github or needs_clone:
                if not deploy_github(
                        current,
                        lambda t: _append_log(current["slug"], t)):
                    _update(bot_id, desired_state="stopped")
                    return
                current = get_bot(bot_id)
            if install_deps:
                ok = run_build_command(
                    current, lambda t: _append_log(current["slug"], t))
                if not ok:
                    _update(bot_id, desired_state="stopped")
                    return
            _spawn(bot_id)
        finally:
            _installing.discard(bot_id)

    _update(bot_id, desired_state="running", restart_count=0)
    threading.Thread(target=_run, daemon=True).start()
    return True, "در حال آماده‌سازی و اجرای ربات..."


def redeploy_bot(bot_id: int) -> tuple[bool, str]:
    """دریافت دوباره سورس (برای گیت‌هاب)، Build و اجرای مجدد."""
    bot = get_bot(bot_id)
    if bot is None:
        return False, "ربات پیدا نشد."
    if _field(bot, "source_type", "upload") != "github" and not bot_status(bot)["has_source"]:
        return False, "سورس ربات آپلود نشده است."
    record_event(bot_id, "deploy", "استقرار مجدد درخواست شد.")
    return start_bot(bot_id, install_deps=True, deploy=True)

def _spawn(bot_id: int) -> bool:
    bot = get_bot(bot_id)
    if bot is None:
        return False
    slug = bot["slug"]
    ensure_dirs(slug)
    env = _venv_env(bot)
    start_cmd = (_field(bot, "start_cmd", "") or "").strip() \
        or f"python3 {bot['entrypoint']}"
    # دستور ساده با exec جایگزین شل می‌شود تا PID و مصرف منابع دقیق باشد؛
    # دستور مرکب با bash و PATH مقدم venv اجرا می‌شود.
    shell_cmd = start_cmd if re.search(r"[|&;<>`$()]", start_cmd) \
        else f"exec {start_cmd}"
    log_fh = open(log_path(slug), "ab")
    _append_log(slug, f"[panel] اجرای ربات: {start_cmd}")
    try:
        proc = subprocess.Popen(
            ["/bin/bash", "-lc", shell_cmd],
            cwd=str(app_dir(slug)),
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        _append_log(slug, f"[panel] اجرا ناموفق بود: {exc}")
        record_event(bot_id, "error", "اجرای ربات ناموفق بود.")
        return False
    with _lock:
        _procs[bot_id] = proc
        _stopping.discard(bot_id)
    _cpu_samples.pop(proc.pid, None)
    _update(bot_id, pid=proc.pid, last_started_at=int(time.time()))
    record_event(bot_id, "start", "سرویس با موفقیت راه‌اندازی شد.")
    threading.Thread(target=_monitor, args=(bot_id, proc), daemon=True).start()
    return True

def _monitor(bot_id: int, proc: subprocess.Popen) -> None:
    code = proc.wait()
    with _lock:
        if _procs.get(bot_id) is proc:
            _procs.pop(bot_id, None)
        intentional = bot_id in _stopping
    bot = get_bot(bot_id)
    if bot is None:
        return
    _update(bot_id, pid=None, last_exit_code=code)
    _cpu_samples.pop(proc.pid, None)
    _append_log(bot["slug"], f"[panel] فرایند ربات با کد {code} پایان یافت.")
    if not intentional:
        record_event(bot_id, "crash",
                     f"فرایند ربات با کد {code} پایان یافت.")
    if intentional or bot["desired_state"] != "running" or not bot["auto_restart"]:
        if not intentional:
            _update(bot_id, desired_state="stopped")
        return
    retries = bot["restart_count"] + 1
    if retries > MAX_RETRIES:
        _append_log(bot["slug"],
                    "[panel] سقف تلاش مجدد تمام شد؛ ربات متوقف ماند.")
        _update(bot_id, desired_state="stopped", restart_count=retries)
        return
    delay = min(BACKOFF_BASE * (2 ** (retries - 1)), 60)
    _update(bot_id, restart_count=retries)
    _append_log(bot["slug"],
                f"[panel] ری‌استارت خودکار {retries} از {MAX_RETRIES} "
                f"پس از {delay} ثانیه...")
    time.sleep(delay)
    bot = get_bot(bot_id)
    if bot and bot["desired_state"] == "running" and bot_id not in _stopping:
        _spawn(bot_id)


def stop_bot(bot_id: int) -> tuple[bool, str]:
    bot = get_bot(bot_id)
    if bot is None:
        return False, "ربات پیدا نشد."
    _update(bot_id, desired_state="stopped")
    with _lock:
        proc = _procs.get(bot_id)
        _stopping.add(bot_id)
    pid = proc.pid if proc else bot["pid"]
    if not pid or not _pid_alive(pid):
        _update(bot_id, pid=None)
        return True, "ربات متوقف است."
    _append_log(bot["slug"], "[panel] توقف ربات به درخواست کاربر...")
    record_event(bot_id, "stop", "سرویس به درخواست کاربر متوقف شد.")
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(50):
        if not _pid_alive(pid):
            break
        time.sleep(0.1)
    if _pid_alive(pid):
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    _update(bot_id, pid=None)
    return True, "ربات متوقف شد."


def reconcile_on_startup() -> None:
    """پس از ری‌استارت پنل، وضعیت ربات‌ها را با PIDهای ثبت‌شده تطبیق می‌دهد."""
    for bot in list_bots():
        if bot["desired_state"] == "running" and not _pid_alive(bot["pid"]):
            _append_log(bot["slug"],
                        "[panel] پس از ری‌استارت پنل، ربات دوباره اجرا می‌شود.")
            _update(bot["id"], pid=None, restart_count=0)
            threading.Thread(target=lambda bid=bot["id"]: (
                time.sleep(1), _spawn(bid)), daemon=True).start()


def tail_logs(slug: str, lines: int = 300) -> str:
    path = log_path(slug)
    if not path.exists():
        return ""
    try:
        data = path.read_bytes()[-512 * 1024:]
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])
