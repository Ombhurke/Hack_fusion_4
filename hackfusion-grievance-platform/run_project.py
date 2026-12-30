"""Single-command Python launcher for the entire LokSuno platform (Backend + Worker + Frontend + optional tunnel).

The worker processes every new grievance. Without it nothing moves after submission.

Usage:
    python run_project.py
    python run_project.py --free-ports
    python run_project.py --free-ports --tunnel
    python run_project.py --no-worker      (another computer already runs the worker)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
EXTENSION_DIR = REPO_ROOT / "extension"

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8000
FRONTEND_HOST = "127.0.0.1"
FRONTEND_PORT = 5173
_CLOUDFLARE_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


def _find_cloudflared() -> str | None:
    found = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
    if found:
        return found
    candidates = [
        Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
        Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "cloudflared" / "cloudflared.exe",
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _stream_cloudflared_output(proc: subprocess.Popen[str]) -> None:
    if proc.stdout is None:
        return
    announced = False
    try:
        for line in proc.stdout:
            sys.stdout.write(f"[TUNNEL] {line}")
            sys.stdout.flush()
            if not announced:
                match = _CLOUDFLARE_URL_RE.search(line)
                if match:
                    announced = True
                    public_url = match.group(0).rstrip("/")
                    print("=" * 64)
                    print("[TUNNEL] Cloudflare Tunnel is LIVE!")
                    print(f"  Public API Base     : {public_url}")
                    print(f"  Meta WhatsApp Hook  : {public_url}/api/v1/whatsapp/webhooks/meta")
                    print(f"  Voice Callback Hook : {public_url}/api/v1/voice/webhooks/callback")
                    print(f"  Twilio WA Inbound   : {public_url}/api/v1/whatsapp/webhooks/inbound")
                    print(f"  Twilio WA Status    : {public_url}/api/v1/whatsapp/webhooks/status")
                    print("  Tip: Copy the webhook URL(s) into Meta / Voice dashboard.")
                    print("=" * 64)
                    sys.stdout.flush()
    except ValueError:
        pass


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


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def _free_windows_ports(ports: tuple[int, ...]) -> None:
    if os.name != "nt":
        return
    port_list = ",".join(str(p) for p in ports)
    cmd = (
        f"Get-NetTCPConnection -LocalPort {port_list} -ErrorAction SilentlyContinue "
        "| Select-Object -ExpandProperty OwningProcess -Unique "
        "| ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", cmd], check=False)
    time.sleep(0.4)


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


def _backend_code_version() -> tuple[int, int]:
    """Number of backend source files and the newest change, to notice an edit or a git pull."""
    stamps = []
    for path in (BACKEND_DIR / "app").rglob("*.py"):
        try:
            stamps.append(path.stat().st_mtime_ns)
        except FileNotFoundError:  # removed between listing and reading, for example by git
            continue
    return len(stamps), max(stamps, default=0)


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


def _inspect_extension_manifest() -> tuple[bool, str]:
    manifest_path = EXTENSION_DIR / "manifest.json"
    if not manifest_path.exists():
        return False, f"manifest.json not found at {EXTENSION_DIR}"
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        name = data.get("name", "LokSuno Extension")
        version = data.get("version", "0.0.0")
        return True, f"{name} v{version} ({EXTENSION_DIR})"
    except Exception as exc:
        return False, f"Invalid manifest.json: {exc}"


def _probe_extension_api(timeout_seconds: int = 30) -> None:
    url = f"http://{BACKEND_HOST}:{BACKEND_PORT}/api/v1/extension/health"
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    llm = payload.get("llm_provider") or "none"
                    print(
                        f"[EXTENSION] API ready at {url} "
                        f"(zero_retention={payload.get('zero_retention')}, "
                        f"llm_configured={payload.get('llm_configured')}, provider={llm})"
                    )
                    return
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            time.sleep(0.8)
    print(f"[EXTENSION] Warning: {url} did not respond within {timeout_seconds}s.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run LokSuno backend and frontend together with extension API checks and optional Cloudflare tunnel."
    )
    parser.add_argument(
        "--free-ports",
        action="store_true",
        help="Stop any existing processes listening on ports 8000/5173 before starting.",
    )
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Start a Cloudflare Quick Tunnel (cloudflared) to expose port 8000 for WhatsApp and Voice webhooks.",
    )
    parser.add_argument(
        "--no-worker",
        action="store_true",
        help="Do not start the background worker (use when another computer runs it on the same database).",
    )
    args = parser.parse_args()

    venv_python = _find_venv_python()
    pnpm_bin = _find_pnpm()

    if args.free_ports:
        _free_windows_ports((BACKEND_PORT, FRONTEND_PORT))

    busy = [
        p
        for p in (BACKEND_PORT, FRONTEND_PORT)
        if _is_port_in_use("127.0.0.1", p)
    ]
    if busy:
        print(
            f"Port(s) {busy} already in use. Close old terminals or run:\n"
            "  python run_project.py --free-ports"
        )
        return 1

    backend_env = _prepare_backend_env()
    if not (REPO_ROOT / ".env").exists():
        print("Warning: .env not found in repo root. Auth/DB endpoints may return 503.")

    ext_ok, ext_info = _inspect_extension_manifest()
    cloudflared_bin = _find_cloudflared() if args.tunnel else None

    print("=" * 64)
    print("Starting LokSuno Full Platform (Backend + Worker + Frontend + Extension)")
    print(f"  Backend API : http://{BACKEND_HOST}:{BACKEND_PORT} (docs: http://{BACKEND_HOST}:{BACKEND_PORT}/docs)")
    print(f"  Frontend UI : http://{FRONTEND_HOST}:{FRONTEND_PORT}")
    print(f"  Worker      : {'Off (--no-worker)' if args.no_worker else 'On - processes grievances and messages'}")
    print(f"  Ext API     : http://{BACKEND_HOST}:{BACKEND_PORT}/api/v1/extension/health")
    print(f"  Extension   : {'OK - ' + ext_info if ext_ok else 'MISSING - ' + ext_info}")
    print(f"  Load Chrome : chrome://extensions -> Load unpacked -> {EXTENSION_DIR}")
    if args.tunnel:
        if cloudflared_bin:
            print(f"  Tunnel      : Starting Cloudflare Quick Tunnel ({cloudflared_bin})")
        else:
            print("  Tunnel      : cloudflared NOT found. Install with:")
            print("                winget install --id Cloudflare.cloudflared")
    else:
        print("  Tunnel      : Off (add --tunnel to expose WhatsApp/Voice webhooks)")
    print("Press Ctrl+C to stop servers.")
    print("=" * 64)

    backend_cmd = [
        str(venv_python),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        BACKEND_HOST,
        "--port",
        str(BACKEND_PORT),
    ]
    frontend_cmd = [
        pnpm_bin,
        "dev",
        "--host",
        FRONTEND_HOST,
        "--port",
        str(FRONTEND_PORT),
    ]

    def _start_python(cmd: list[str], name: str) -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            cmd,
            cwd=str(BACKEND_DIR),
            env=backend_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        threading.Thread(target=_stream_output, args=(proc, name), daemon=True).start()
        return proc

    def _start_worker() -> subprocess.Popen[str] | None:
        if args.no_worker:
            return None
        return _start_python([str(venv_python), "-m", "app.jobs.workflow_worker"], "WORKER")

    code_version = _backend_code_version()
    backend_proc = _start_python(backend_cmd, "BACKEND")
    worker_proc = _start_worker()
    frontend_proc = subprocess.Popen(
        frontend_cmd,
        cwd=str(FRONTEND_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    threading.Thread(target=_stream_output, args=(frontend_proc, "FRONTEND"), daemon=True).start()

    tunnel_proc: subprocess.Popen[str] | None = None
    if args.tunnel and cloudflared_bin:
        tunnel_cmd = [
            cloudflared_bin,
            "tunnel",
            "--no-autoupdate",
            "--url",
            f"http://{BACKEND_HOST}:{BACKEND_PORT}",
        ]
        tunnel_proc = subprocess.Popen(
            tunnel_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        threading.Thread(
            target=_stream_cloudflared_output, args=(tunnel_proc,), daemon=True
        ).start()

    if ext_ok:
        threading.Thread(target=_probe_extension_api, daemon=True).start()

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
            if worker_proc is not None and worker_proc.poll() is not None:
                print(f"[LAUNCHER] Worker exited with code {worker_proc.returncode}. Starting it again in 5 s.")
                time.sleep(5)
                worker_proc = _start_worker()
            # uvicorn's own reload hangs on Windows and never covers the worker, so both restart here.
            latest = _backend_code_version()
            if latest != code_version:
                time.sleep(1)  # an editor or git may still be writing
                code_version = _backend_code_version()
                print("[LAUNCHER] Backend code changed. Restarting backend and worker...")
                _terminate_process(backend_proc)
                if worker_proc is not None:
                    _terminate_process(worker_proc)
                backend_proc = _start_python(backend_cmd, "BACKEND")
                worker_proc = _start_worker()
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        print("\n[LAUNCHER] Stopping worker, backend, frontend, and tunnel...")
        if worker_proc is not None:
            _terminate_process(worker_proc)
        if tunnel_proc is not None:
            _terminate_process(tunnel_proc)
        _terminate_process(backend_proc)
        _terminate_process(frontend_proc)
        print("[LAUNCHER] Stopped.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
