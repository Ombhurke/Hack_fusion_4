"""Single-command Python launcher for the entire LokSuno platform.

Starts Backend API, Workflow Worker, Frontend UI, and optionally the restricted
Meta WhatsApp & Voice webhook relays with ngrok + cloudflared HTTPS tunnels.

Usage:
    python run_project.py
    python run_project.py --free-ports
    python run_project.py --free-ports --tunnel
    python run_project.py --tunnel-only
    python run_project.py --free-ports --tunnel --no-reload
    python run_project.py --env-file "path/to/.env" --tunnel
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
_SOURCE_CODE_ROOT = REPO_ROOT.parent.parent
if (_SOURCE_CODE_ROOT / "Backend").is_dir() and (_SOURCE_CODE_ROOT / "Frontend" / "Web").is_dir():
    BACKEND_DIR = _SOURCE_CODE_ROOT / "Backend"
    FRONTEND_DIR = _SOURCE_CODE_ROOT / "Frontend" / "Web"
else:
    BACKEND_DIR = REPO_ROOT / "backend"
    FRONTEND_DIR = REPO_ROOT / "frontend"
EXTENSION_DIR = REPO_ROOT / "extension"

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8000
FRONTEND_HOST = "127.0.0.1"
FRONTEND_PORT = 5173
META_RELAY_HOST = "127.0.0.1"
META_RELAY_PORT = 8010
VOICE_RELAY_HOST = "127.0.0.1"
VOICE_RELAY_PORT = 8011
NGROK_API_URL = "http://127.0.0.1:4040/api/tunnels"
META_WEBHOOK_PATH = "/api/v1/whatsapp/webhooks/meta"
VOICE_CALLBACK_PATH = "/api/v1/voice/webhooks/callback"

_TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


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


def _find_frontend_runner() -> tuple[str, list[str]]:
    """Return (executable, base_args) safe for subprocess.Popen on Windows/POSIX."""
    candidates: list[tuple[tuple[str, ...], list[str]]] = [
        (("pnpm.cmd", "pnpm"), ["dev"]),
        (("npm.cmd", "npm"), ["run", "dev", "--"]),
    ]
    for names, base_args in candidates:
        for name in names:
            found = shutil.which(name)
            if not found:
                continue
            # Avoid PowerShell shims (.ps1) which CreateProcess cannot execute directly.
            if os.name == "nt" and found.lower().endswith(".ps1"):
                cmd_sibling = Path(found).with_suffix(".cmd")
                if cmd_sibling.exists():
                    return str(cmd_sibling), base_args
                continue
            return found, base_args
    raise SystemExit(
        "Neither pnpm nor npm was found on PATH. Install Node.js/pnpm and try again."
    )


def _find_executable(name: str) -> str | None:
    if os.name == "nt":
        found = shutil.which(f"{name}.exe") or shutil.which(name)
        if found:
            return found
        if name == "cloudflared":
            for candidate in (
                Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe"),
                Path(r"C:\Program Files\cloudflared\cloudflared.exe"),
                Path(os.environ.get("LOCALAPPDATA", "")) / "cloudflared" / "cloudflared.exe",
            ):
                if candidate.is_file():
                    return str(candidate)
        return None
    return shutil.which(name)


def _resolve_env_file(explicit_path: str | None) -> Path | None:
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser().resolve())
    env_override = os.environ.get("LOKSUNO_ENV_FILE", "").strip()
    if env_override:
        candidates.append(Path(env_override).expanduser().resolve())
    candidates.extend(
        [
            REPO_ROOT / ".env",
            BACKEND_DIR / ".env",
        ]
    )
    # In a git worktree, also look in the main checkout alongside .git.
    try:
        res = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0:
            common_dir = Path(res.stdout.strip())
            if not common_dir.is_absolute():
                common_dir = (REPO_ROOT / common_dir).resolve()
            main_parent = common_dir.resolve().parent
            candidates.append(main_parent / REPO_ROOT.name / ".env")
            candidates.append(main_parent / ".env")
    except Exception:
        pass

    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


def _parse_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def _free_windows_ports(ports: tuple[int, ...], *, stop_tunnels: bool = False) -> None:
    if os.name != "nt":
        return
    if ports:
        port_list = ",".join(str(p) for p in ports)
        cmd = (
            f"Get-NetTCPConnection -LocalPort {port_list} -ErrorAction SilentlyContinue "
            "| Select-Object -ExpandProperty OwningProcess -Unique "
            "| ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", cmd], check=False)
    if stop_tunnels:
        # Stop ONLY ngrok/cloudflared instances targeting LokSuno relay ports (8010/8011).
        tunnel_cmd = (
            "Get-CimInstance Win32_Process -Filter \"Name='ngrok.exe' OR Name='cloudflared.exe'\" "
            "-ErrorAction SilentlyContinue "
            "| Where-Object { $_.CommandLine -match ':(8010|8011)\\b' } "
            "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", tunnel_cmd], check=False)
    time.sleep(0.5)


def _prepare_backend_env(dotenv_values: dict[str, str]) -> dict[str, str]:
    env = os.environ.copy()
    # Explicit .env values populate defaults without clobbering manual shell overrides,
    # except always apply fresh file values when keys are absent or blank in parent shell.
    for key, val in dotenv_values.items():
        if not env.get(key):
            env[key] = val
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


def _prepare_frontend_env(dotenv_values: dict[str, str]) -> dict[str, str]:
    env = os.environ.copy()
    for key, val in dotenv_values.items():
        if key.startswith("VITE_") and not env.get(key):
            env[key] = val
    return env


def _stream_output(
    proc: subprocess.Popen[str],
    prefix: str,
    *,
    on_line=None,
) -> None:
    if proc.stdout is None:
        return
    try:
        for line in proc.stdout:
            if on_line is not None:
                try:
                    on_line(line)
                except Exception:
                    pass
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


def _spawn(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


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


def _wait_for_health(url: str, timeout_seconds: int = 30) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.5)
    return False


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


def _poll_ngrok_url(stop_event: threading.Event, timeout_seconds: int = 25) -> None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline and not stop_event.is_set():
        try:
            with urllib.request.urlopen(NGROK_API_URL, timeout=2) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    for tunnel in payload.get("tunnels", []):
                        pub = str(tunnel.get("public_url") or "")
                        if pub.startswith("https://"):
                            print("=" * 64)
                            print(f"[NGROK] Public URL    : {pub}")
                            print(f"[NGROK] Meta Callback : {pub}{META_WEBHOOK_PATH}")
                            print("=" * 64)
                            sys.stdout.flush()
                            return
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            pass
        time.sleep(0.8)
    if not stop_event.is_set():
        print("[NGROK] Warning: Could not discover HTTPS tunnel URL from 127.0.0.1:4040.")
        sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run LokSuno backend, worker, frontend, and optional webhook tunnels together."
    )
    parser.add_argument(
        "--free-ports",
        action="store_true",
        help="Stop existing listeners on the ports used by this run before starting.",
    )
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Also start restricted Meta (8010 + ngrok) and Voice (8011 + cloudflared) relays/tunnels.",
    )
    parser.add_argument(
        "--tunnel-only",
        action="store_true",
        help="Start only the restricted webhook relays (8010/8011) and ngrok/cloudflared tunnels.",
    )
    parser.add_argument(
        "--no-worker",
        action="store_true",
        help="Do not start the background workflow worker.",
    )
    parser.add_argument(
        "--no-reload",
        action="store_true",
        help="Disable uvicorn --reload for the backend API.",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Explicit path to .env file (auto-detected from repo/worktree if omitted).",
    )
    args = parser.parse_args()

    want_tunnels = bool(args.tunnel or args.tunnel_only)
    want_core = not args.tunnel_only
    want_worker = want_core and not args.no_worker

    venv_python = _find_venv_python()
    frontend_exe, frontend_base_args = _find_frontend_runner() if want_core else ("", [])
    ngrok_bin = _find_executable("ngrok") if want_tunnels else None
    cloudflared_bin = _find_executable("cloudflared") if want_tunnels else None

    ports_to_manage: list[int] = []
    if want_core:
        ports_to_manage.extend([BACKEND_PORT, FRONTEND_PORT])
    if want_tunnels:
        ports_to_manage.extend([META_RELAY_PORT, VOICE_RELAY_PORT])

    if args.free_ports:
        _free_windows_ports(tuple(ports_to_manage), stop_tunnels=want_tunnels)

    busy = [p for p in ports_to_manage if _is_port_in_use("127.0.0.1", p)]
    if busy:
        flag = " --tunnel" if args.tunnel else (" --tunnel-only" if args.tunnel_only else "")
        print(
            f"Port(s) {busy} already in use. Close old terminals or run:\n"
            f"  python run_project.py --free-ports{flag}"
        )
        return 1

    env_file = _resolve_env_file(args.env_file)
    dotenv_values = _parse_env_file(env_file) if env_file else {}
    backend_env = _prepare_backend_env(dotenv_values)
    frontend_env = _prepare_frontend_env(dotenv_values)

    ext_ok, ext_info = _inspect_extension_manifest()

    print("=" * 64)
    print("Starting LokSuno Full Platform")
    print(f"  Repo Root   : {REPO_ROOT}")
    if env_file:
        print(f"  Env File    : {env_file} ({len(dotenv_values)} keys loaded, values hidden)")
    else:
        print("  Env File    : NOT FOUND (using process environment only)")
    if want_core:
        print(f"  Backend API : http://{BACKEND_HOST}:{BACKEND_PORT} (docs: http://{BACKEND_HOST}:{BACKEND_PORT}/docs)")
        print(f"  Worker      : {'ENABLED' if want_worker else 'DISABLED (--no-worker)'}")
        print(f"  Frontend UI : http://{FRONTEND_HOST}:{FRONTEND_PORT}")
        print(f"  Extension   : {'OK - ' + ext_info if ext_ok else 'MISSING - ' + ext_info}")
    if want_tunnels:
        print(f"  Meta Relay  : http://{META_RELAY_HOST}:{META_RELAY_PORT}{META_WEBHOOK_PATH}")
        print(f"  ngrok       : {ngrok_bin or 'NOT FOUND (install ngrok to expose Meta webhook)'}")
        print(f"  Voice Relay : http://{VOICE_RELAY_HOST}:{VOICE_RELAY_PORT} (tools + callback)")
        print(f"  cloudflared : {cloudflared_bin or 'NOT FOUND (install cloudflared to expose Voice relay)'}")
    print("Press Ctrl+C to stop all started processes.")
    print("=" * 64)

    processes: list[tuple[str, subprocess.Popen[str], bool]] = []  # (label, proc, critical)
    stop_event = threading.Event()
    voice_url_announced = threading.Event()

    def _on_cloudflared_line(line: str) -> None:
        if voice_url_announced.is_set():
            return
        match = _TRYCLOUDFLARE_RE.search(line)
        if not match:
            return
        voice_url_announced.set()
        pub = match.group(0)
        print("=" * 64)
        print(f"[CLOUDFLARED] Public URL     : {pub}")
        print(f"[CLOUDFLARED] Voice Tools    : {pub}/api/v1/voice/tools/{{context,consent,intake,status,clarification,verification,whatsapp-handoff}}")
        print(f"[CLOUDFLARED] Voice Callback : {pub}{VOICE_CALLBACK_PATH}")
        print("[CLOUDFLARED] Note: Quick tunnel URLs change on restart; update ElevenLabs tool/webhook URLs if this URL differs.")
        print("=" * 64)
        sys.stdout.flush()

    def _start(label: str, cmd: list[str], *, cwd: Path, env: dict[str, str] | None, critical: bool, on_line=None) -> subprocess.Popen[str]:
        proc = _spawn(cmd, cwd=cwd, env=env)
        processes.append((label, proc, critical))
        threading.Thread(target=_stream_output, args=(proc, label), kwargs={"on_line": on_line}, daemon=True).start()
        return proc

    stopping = False

    def _handle_stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    try:
        if want_core:
            backend_cmd = [
                str(venv_python),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                os.environ.get("LOKSUNO_BACKEND_BIND_HOST", "0.0.0.0"),
                "--port",
                str(BACKEND_PORT),
            ]
            if not args.no_reload:
                backend_cmd.append("--reload")
            _start("BACKEND", backend_cmd, cwd=BACKEND_DIR, env=backend_env, critical=True)

            if want_worker:
                worker_cmd = [str(venv_python), "-m", "app.jobs.workflow_worker"]
                _start("WORKER", worker_cmd, cwd=BACKEND_DIR, env=backend_env, critical=False)

            frontend_cmd = [
                frontend_exe,
                *frontend_base_args,
                "--host",
                FRONTEND_HOST,
                "--port",
                str(FRONTEND_PORT),
            ]
            _start("FRONTEND", frontend_cmd, cwd=FRONTEND_DIR, env=frontend_env, critical=True)

            if ext_ok:
                threading.Thread(target=_probe_extension_api, daemon=True).start()

            if want_tunnels:
                _wait_for_health(f"http://{BACKEND_HOST}:{BACKEND_PORT}/health", timeout_seconds=25)

        if want_tunnels:
            upstream = f"http://{BACKEND_HOST}:{BACKEND_PORT}"
            meta_relay_cmd = [
                str(venv_python),
                "-m",
                "scripts.meta_webhook_relay",
                "--host",
                META_RELAY_HOST,
                "--port",
                str(META_RELAY_PORT),
                "--upstream",
                upstream,
            ]
            voice_relay_cmd = [
                str(venv_python),
                "-m",
                "scripts.voice_webhook_relay",
                "--host",
                VOICE_RELAY_HOST,
                "--port",
                str(VOICE_RELAY_PORT),
                "--upstream",
                upstream,
            ]
            _start("META-RELAY", meta_relay_cmd, cwd=BACKEND_DIR, env=backend_env, critical=args.tunnel_only)
            _start("VOICE-RELAY", voice_relay_cmd, cwd=BACKEND_DIR, env=backend_env, critical=args.tunnel_only)

            time.sleep(0.8)

            if ngrok_bin:
                ngrok_cmd = [
                    ngrok_bin,
                    "http",
                    f"http://{META_RELAY_HOST}:{META_RELAY_PORT}",
                    "--log=stdout",
                ]
                _start("NGROK", ngrok_cmd, cwd=REPO_ROOT, env=os.environ.copy(), critical=False)
                threading.Thread(target=_poll_ngrok_url, args=(stop_event,), daemon=True).start()
            else:
                print("[LAUNCHER] Skipping ngrok (binary not found on PATH).")

            if cloudflared_bin:
                cf_cmd = [
                    cloudflared_bin,
                    "tunnel",
                    "--protocol",
                    "http2",
                    "--url",
                    f"http://{VOICE_RELAY_HOST}:{VOICE_RELAY_PORT}",
                    "--no-autoupdate",
                ]
                _start(
                    "CLOUDFLARED",
                    cf_cmd,
                    cwd=REPO_ROOT,
                    env=os.environ.copy(),
                    critical=False,
                    on_line=_on_cloudflared_line,
                )
            else:
                print("[LAUNCHER] Skipping cloudflared (binary not found on PATH).")

        while not stopping:
            for label, proc, critical in processes:
                if proc.poll() is not None and critical:
                    print(f"[LAUNCHER] {label} exited with code {proc.returncode}.")
                    stopping = True
                    stop_event.set()
                    break
            time.sleep(0.4)
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        print("\n[LAUNCHER] Stopping all started processes...")
        for _label, proc, _critical in reversed(processes):
            _terminate_process(proc)
        print("[LAUNCHER] Stopped.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
