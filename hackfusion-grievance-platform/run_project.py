"""Single-command launcher for the entire LokSuno platform (Backend + Frontend).

Usage:
    python run_project.py
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
EXTENSION_DIR = REPO_ROOT / "extension"

BACKEND_URL = "http://127.0.0.1:8000"
FRONTEND_URL = "http://127.0.0.1:5173"


def _find_venv_python() -> Path:
    candidates = [
        BACKEND_DIR / ".venv" / "Scripts" / "python.exe",
        BACKEND_DIR / ".venv" / "bin" / "python",
    ]
    for path in candidates:
        if path.exists():
            return path
    raise SystemExit(
        "Backend virtual environment not found at backend/.venv.\n"
        "Create it first:\n"
        "  cd backend\n"
        "  python -m venv .venv\n"
        "  .\\.venv\\Scripts\\pip install -e ."
    )


def _find_pnpm() -> str:
    for name in ("pnpm", "pnpm.cmd"):
        found = shutil.which(name)
        if found:
            return found
    raise SystemExit(
        "pnpm was not found on PATH. Install pnpm (https://pnpm.io/installation) and try again."
    )


def _prepare_backend_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    if os.name == "nt" and not env.get("PSYCOPG_IMPL"):
        for pg_bin in (
            r"C:\Program Files\PostgreSQL\18\bin",
            r"C:\Program Files\PostgreSQL\19\bin",
            r"C:\Program Files\PostgreSQL\17\bin",
        ):
            if Path(pg_bin, "libpq.dll").exists():
                current_path = env.get("PATH", "")
                if pg_bin.lower() not in current_path.lower():
                    env["PATH"] = f"{pg_bin};{current_path}"
                env["PSYCOPG_IMPL"] = "python"
                break
    return env


def _stream_output(proc: subprocess.Popen[str], prefix: str) -> None:
    if proc.stdout is None:
        return
    try:
        for line in proc.stdout:
            sys.stdout.write(f"[{prefix}] {line}")
            sys.stdout.flush()
    except ValueError:
        pass


def _terminate_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            proc.terminate()
            proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def main() -> int:
    venv_python = _find_venv_python()
    pnpm_bin = _find_pnpm()
    backend_env = _prepare_backend_env()

    if not (REPO_ROOT / ".env").exists():
        print("Warning: .env not found in repo root. Auth/DB endpoints may return 503.")

    print("=" * 64)
    print("Starting LokSuno Full Platform")
    print(f"  Backend API : {BACKEND_URL} (docs: {BACKEND_URL}/docs)")
    print(f"  Frontend UI : {FRONTEND_URL}")
    print(f"  Extension   : Load unpacked in chrome://extensions -> {EXTENSION_DIR}")
    print("Press Ctrl+C to stop both servers.")
    print("=" * 64)

    backend_cmd = [
        str(venv_python),
        "-m",
        "uvicorn",
        "app.main:app",
        "--reload",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
    ]
    frontend_cmd = [
        pnpm_bin,
        "dev",
        "--host",
        "127.0.0.1",
        "--port",
        "5173",
    ]

    backend_proc = subprocess.Popen(
        backend_cmd,
        cwd=str(BACKEND_DIR),
        env=backend_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    frontend_proc = subprocess.Popen(
        frontend_cmd,
        cwd=str(FRONTEND_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    threads = [
        threading.Thread(target=_stream_output, args=(backend_proc, "BACKEND"), daemon=True),
        threading.Thread(target=_stream_output, args=(frontend_proc, "FRONTEND"), daemon=True),
    ]
    for t in threads:
        t.start()

    stopping = False

    def _handle_stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    try:
        while not stopping:
            if backend_proc.poll() is not None:
                print(f"[LAUNCHER] Backend exited with code {backend_proc.returncode}.")
                break
            if frontend_proc.poll() is not None:
                print(f"[LAUNCHER] Frontend exited with code {frontend_proc.returncode}.")
                break
            time.sleep(0.4)
    except KeyboardInterrupt:
        pass
    finally:
        print("\n[LAUNCHER] Stopping backend and frontend...")
        _terminate_process(backend_proc)
        _terminate_process(frontend_proc)
        print("[LAUNCHER] Stopped.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
