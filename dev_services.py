"""
dev_services.py
===============
Development-only helper: automatically start Redis, Celery Worker, and
Celery Beat when Django's development server launches.

Called from manage.py ONLY when the command is ``runserver`` and the
current process is the PARENT of Django's autoreloader
(RUN_MAIN env var is absent or not "true").

Nothing in this module is imported during normal application startup —
no AppConfig.ready(), no middleware, no view import.
"""

from __future__ import annotations

import atexit
import logging
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

# ── Logging ─────────────────────────────────────────────────────────────────
# Use a plain print-based logger before Django logging is fully configured.
logging.basicConfig(
    format="[dev_services] %(levelname)s %(message)s",
    level=logging.INFO,
    stream=sys.stdout,
)
logger = logging.getLogger("dev_services")

# ── Constants ────────────────────────────────────────────────────────────────
IS_WINDOWS = platform.system() == "Windows"
BASE_DIR = Path(__file__).resolve().parent   # project root (where manage.py lives)
LOGS_DIR = BASE_DIR / "logs"

WINGET_REDIS_PATH = (
    Path(os.environ.get("LOCALAPPDATA", "C:/Users/Public"))
    / "Microsoft" / "WinGet" / "Packages"
    / "taizod1024.redis-windows-fork_Microsoft.Winget.Source_8wekyb3d8bbwe"
    / "Redis-8.10.1-Windows-x64-msys2"
    / "redis-server.exe"
)

# Registry of processes THIS invocation started (not pre-existing ones)
_OWNED: dict[str, subprocess.Popen] = {}


# ═══════════════════════════════════════════════════════════════════════════
# PID file helpers  (detect already-running services across re-runs)
# ═══════════════════════════════════════════════════════════════════════════

def _pid_path(name: str) -> Path:
    return LOGS_DIR / f"dev_{name}.pid"


def _read_pid(name: str) -> Optional[int]:
    try:
        return int(_pid_path(name).read_text().strip())
    except Exception:
        return None


def _write_pid(name: str, pid: int) -> None:
    _pid_path(name).write_text(str(pid))


def _clear_pid(name: str) -> None:
    _pid_path(name).unlink(missing_ok=True)


def _process_alive(pid: int) -> bool:
    """Return True if a process with this PID is still running."""
    try:
        if IS_WINDOWS:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            return str(pid) in out
        else:
            os.kill(pid, 0)
            return True
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════════
# Process launch helper
# ═══════════════════════════════════════════════════════════════════════════

def _launch(name: str, cmd: list[str]) -> subprocess.Popen:
    """Start a subprocess, redirect stdout+stderr to logs/<name>.log."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_fh = open(LOGS_DIR / f"{name}.log", "ab")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WINDOWS else 0
    proc = subprocess.Popen(
        cmd,
        cwd=str(BASE_DIR),
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    _write_pid(name, proc.pid)
    return proc


# ═══════════════════════════════════════════════════════════════════════════
# Redis
# ═══════════════════════════════════════════════════════════════════════════

def _find_redis_exe() -> Optional[Path]:
    if WINGET_REDIS_PATH.exists():
        return WINGET_REDIS_PATH
    tool = "where" if IS_WINDOWS else "which"
    try:
        r = subprocess.run([tool, "redis-server"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return Path(r.stdout.strip().splitlines()[0])
    except Exception:
        pass
    return None


def _ping_redis(host: str, port: int, password: Optional[str], timeout: float = 2.0) -> bool:
    try:
        import redis as _redis
        url = (
            f"redis://:{password}@{host}:{port}/0"
            if password
            else f"redis://{host}:{port}/0"
        )
        c = _redis.from_url(url, socket_timeout=timeout, socket_connect_timeout=timeout)
        return bool(c.ping())
    except Exception:
        return False


def ensure_redis(host: str, port: int, password: Optional[str]) -> bool:
    """Start Redis if not running. Return True when Redis is available."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    if _ping_redis(host, port, password):
        logger.info("Redis already running on %s:%s — reusing.", host, port)
        return True

    exe = _find_redis_exe()
    if not exe:
        logger.error(
            "Redis is NOT running and redis-server was not found.\n"
            "  Install: winget install taizod1024.redis-windows-fork"
        )
        return False

    logger.info("Starting Redis on %s:%s ...", host, port)
    cmd = [str(exe), "--port", str(port), "--bind", host, "--tcp-keepalive", "300"]
    if password:
        cmd += ["--requirepass", password]

    proc = _launch("redis", cmd)
    _OWNED["redis"] = proc

    for attempt in range(1, 16):
        time.sleep(1)
        if _ping_redis(host, port, password):
            logger.info("Redis online after %ds (PID %s).", attempt, proc.pid)
            return True
        if proc.poll() is not None:
            logger.error("Redis process exited early. Check logs/redis.log")
            _OWNED.pop("redis", None)
            _clear_pid("redis")
            return False

    logger.error("Redis did not respond within 15s. Check logs/redis.log")
    return False


# ═══════════════════════════════════════════════════════════════════════════
# Celery Worker
# ═══════════════════════════════════════════════════════════════════════════

def _venv_exe(name: str) -> Path:
    """Return path to a venv executable (celery, python, etc.)."""
    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        scripts = Path(venv) / ("Scripts" if IS_WINDOWS else "bin")
        candidate = scripts / (f"{name}.exe" if IS_WINDOWS else name)
        if candidate.exists():
            return candidate
    # Fall back: same directory as sys.executable
    exe_dir = Path(sys.executable).parent
    candidate = exe_dir / (f"{name}.exe" if IS_WINDOWS else name)
    if candidate.exists():
        return candidate
    return Path(name)  # rely on PATH


def ensure_celery_worker(app_name: str) -> bool:
    """Start Celery Worker if not already running (detected via PID file)."""
    pid = _read_pid("celery_worker")
    if pid and _process_alive(pid):
        logger.info("Celery Worker already running (PID %s) — reusing.", pid)
        return True
    _clear_pid("celery_worker")

    celery = _venv_exe("celery")
    logger.info("Starting Celery Worker (pool=solo) ...")
    proc = _launch("celery_worker", [str(celery), "-A", app_name, "worker", "--loglevel=info", "-P", "solo"])
    _OWNED["celery_worker"] = proc

    time.sleep(2)
    if proc.poll() is not None:
        logger.error(
            "Celery Worker exited immediately (code %s). Check logs/celery_worker.log",
            proc.returncode,
        )
        _OWNED.pop("celery_worker", None)
        _clear_pid("celery_worker")
        return False

    logger.info("Celery Worker started (PID %s). Logs -> logs/celery_worker.log", proc.pid)
    return True


# ═══════════════════════════════════════════════════════════════════════════
# Celery Beat
# ═══════════════════════════════════════════════════════════════════════════

def ensure_celery_beat(app_name: str) -> bool:
    """Start Celery Beat if not already running (detected via PID file)."""
    pid = _read_pid("celery_beat")
    if pid and _process_alive(pid):
        logger.info("Celery Beat already running (PID %s) — reusing.", pid)
        return True
    _clear_pid("celery_beat")

    celery = _venv_exe("celery")
    logger.info("Starting Celery Beat scheduler ...")
    proc = _launch("celery_beat", [str(celery), "-A", app_name, "beat", "--loglevel=info"])
    _OWNED["celery_beat"] = proc

    time.sleep(2)
    if proc.poll() is not None:
        logger.error(
            "Celery Beat exited immediately (code %s). Check logs/celery_beat.log",
            proc.returncode,
        )
        _OWNED.pop("celery_beat", None)
        _clear_pid("celery_beat")
        return False

    logger.info("Celery Beat started (PID %s). Logs -> logs/celery_beat.log", proc.pid)
    return True


# ═══════════════════════════════════════════════════════════════════════════
# Graceful shutdown
# ═══════════════════════════════════════════════════════════════════════════

def _shutdown_owned() -> None:
    """atexit handler: stop only services we started."""
    if not _OWNED:
        return
    logger.info("Shutting down dev services started by this runserver session ...")
    # Order: Beat -> Worker -> Redis
    for name in ("celery_beat", "celery_worker", "redis"):
        proc = _OWNED.pop(name, None)
        if not proc or proc.poll() is not None:
            continue
        logger.info("Stopping %s (PID %s) ...", name, proc.pid)
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        _clear_pid(name)
        logger.info("%s stopped.", name)


atexit.register(_shutdown_owned)


# ═══════════════════════════════════════════════════════════════════════════
# Main entry point (called from manage.py)
# ═══════════════════════════════════════════════════════════════════════════

def start_dev_services() -> None:
    """
    Orchestrate startup of Redis, Celery Worker, and Celery Beat.
    Reads configuration from environment variables (same values used by
    Django settings and the .env file).
    """
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")

    redis_host = os.environ.get("REDIS_HOST", "127.0.0.1")
    redis_port = int(os.environ.get("REDIS_PORT", 6379))
    redis_password = os.environ.get("REDIS_PASSWORD", "").strip() or None
    celery_app = "ai_invoice_assistant"

    print()
    print("=" * 62)
    print("  [dev_services] Starting development services")
    print("=" * 62)

    # 1. Redis
    print("[dev_services] [1/3] Ensuring Redis is running ...")
    redis_ok = ensure_redis(redis_host, redis_port, redis_password)
    if not redis_ok:
        print(
            "[dev_services] ERROR: Redis unavailable.\n"
            "  Django will start but background processing is disabled.\n"
            "  Install Redis: winget install taizod1024.redis-windows-fork"
        )
        print("=" * 62)
        print()
        return

    # 2. Celery Worker
    print("[dev_services] [2/3] Ensuring Celery Worker is running ...")
    worker_ok = ensure_celery_worker(celery_app)
    if not worker_ok:
        print("[dev_services] WARNING: Celery Worker could not start. Check logs/celery_worker.log")

    # 3. Celery Beat
    print("[dev_services] [3/3] Ensuring Celery Beat is running ...")
    beat_ok = ensure_celery_beat(celery_app)
    if not beat_ok:
        print("[dev_services] WARNING: Celery Beat could not start. Check logs/celery_beat.log")

    print("[dev_services] Dev services ready.")
    print("  Logs: logs/celery_worker.log | logs/celery_beat.log | logs/redis.log")
    print("=" * 62)
    print()
