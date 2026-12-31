"""Start the LokSuno API, workflow worker, web app, and optional webhook tunnels."""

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

ROOT = Path(__file__).resolve().parent
SOURCE_ROOT = ROOT / "01_Source_Code"
BACKEND = SOURCE_ROOT / "Backend"
FRONTEND = SOURCE_ROOT / "Frontend" / "Web"
MOBILE = SOURCE_ROOT / "Frontend" / "Mobile"
OTHER_FILES = SOURCE_ROOT / "Other_Files" / "hackfusion-grievance-platform"
ORIGINAL_PROJECT = ROOT.parent / "hackfusion-grievance-platform"

HOST = "127.0.0.1"
BACKEND_PORT = 8000
FRONTEND_PORT = 5173
MOBILE_PORT = 5174
META_RELAY_PORT = 8010
VOICE_RELAY_PORT = 8011
NGROK_API_URL = "http://127.0.0.1:4040/api/tunnels"
META_WEBHOOK_PATH = "/api/v1/whatsapp/webhooks/meta"
VOICE_CALLBACK_PATH = "/api/v1/voice/webhooks/callback"
TRY_CLOUDFLARE_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


def _python_executable() -> str:
    original_backend = ORIGINAL_PROJECT / "backend"
    candidates = (
        BACKEND / ".venv" / "Scripts" / "python.exe",
        BACKEND / ".venv" / "bin" / "python",
        original_backend / ".venv" / "Scripts" / "python.exe",
        original_backend / ".venv" / "bin" / "python",
        Path(sys.executable),
    )
    for candidate in candidates:
        if not candidate.is_file():
            continue
        result = subprocess.run(
            [str(candidate), "-c", "import uvicorn, dotenv, langgraph.graph"],
            cwd=BACKEND,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            return str(candidate)
    raise RuntimeError(
        "Backend dependencies are missing. Use Python 3.14 to create Backend/.venv "
        "and install the backend with pip install -e, as shown in the installation guide."
    )


def _find_command(names: tuple[str, ...]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found and not (os.name == "nt" and found.lower().endswith(".ps1")):
            return found
    return None


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _resolve_env_file(explicit: str | None) -> Path | None:
    override = explicit or os.environ.get("LOKSUNO_ENV_FILE", "").strip()
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Environment file not found: {path}")
        return path

    candidates = (ROOT / ".env", OTHER_FILES / ".env", BACKEND / ".env", ORIGINAL_PROJECT / ".env")
    return next((path.resolve() for path in candidates if path.is_file()), None)


def _is_port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex((HOST, port)) == 0


def _free_ports(ports: list[int]) -> None:
    if os.name == "nt":
        powershell = _find_command(("powershell.exe", "powershell"))
        if not powershell:
            raise RuntimeError("PowerShell is required to free ports on Windows.")
        port_list = ",".join(str(port) for port in ports)
        command = (
            f"$ports=@({port_list}); "
            "Get-NetTCPConnection -State Listen -LocalPort $ports "
            "-ErrorAction SilentlyContinue | "
            "Select-Object -ExpandProperty OwningProcess -Unique | "
            "Where-Object { $_ -gt 4 } | ForEach-Object { "
            "Write-Output ('Stopping listener PID ' + $_); "
            "Stop-Process -Id $_ -Force -ErrorAction Stop }"
        )
        result = subprocess.run(
            [powershell, "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.stdout.strip():
            print(result.stdout.strip())
        if result.returncode:
            raise RuntimeError(f"Could not free requested ports: {result.stderr.strip()}")
    else:
        lsof = shutil.which("lsof")
        if not lsof:
            raise RuntimeError("--free-ports requires lsof on macOS/Linux.")
        for port in ports:
            result = subprocess.run(
                [lsof, "-tiTCP:" + str(port), "-sTCP:LISTEN"],
                capture_output=True,
                text=True,
                check=False,
            )
            for pid_text in result.stdout.splitlines():
                pid = int(pid_text)
                print(f"Stopping listener PID {pid} on port {port}")
                os.kill(pid, signal.SIGTERM)

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        busy = [port for port in ports if _is_port_in_use(port)]
        if not busy:
            return
        time.sleep(0.2)
    raise RuntimeError(f"Could not free port(s): {busy}")


def _available_ports(ports: list[int]) -> None:
    busy = [port for port in ports if _is_port_in_use(port)]
    if busy:
        raise RuntimeError(
            f"Port(s) {busy} are already in use. Stop their processes or rerun with --free-ports."
        )


def _command_line(command: list[str]) -> list[str]:
    if os.name == "nt" and Path(command[0]).suffix.lower() in {".cmd", ".bat"}:
        return [
            os.environ.get("COMSPEC", "cmd.exe"),
            "/d",
            "/s",
            "/c",
            subprocess.list2cmdline(command),
        ]
    return command


def _stream_output(proc: subprocess.Popen[str], label: str, on_line=None) -> None:
    if proc.stdout is None:
        return
    for line in proc.stdout:
        if on_line:
            on_line(line)
        sys.stdout.write(f"[{label}] {line}")
        sys.stdout.flush()


def _start(
    processes: list[tuple[str, subprocess.Popen[str]]],
    label: str,
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    on_line=None,
) -> subprocess.Popen[str]:
    proc = subprocess.Popen(
        _command_line(command),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        start_new_session=os.name != "nt",
    )
    processes.append((label, proc))
    threading.Thread(
        target=_stream_output,
        args=(proc, label),
        kwargs={"on_line": on_line},
        daemon=True,
    ).start()
    return proc


def _stop_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        result = subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode and proc.poll() is None:
            proc.terminate()
    else:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        print(f"[LAUNCHER] Process {proc.pid} did not stop cleanly.")


def _http_ready(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _poll_ngrok(stop_event: threading.Event) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not stop_event.is_set():
        try:
            with urllib.request.urlopen(NGROK_API_URL, timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            for tunnel in payload.get("tunnels", []):
                url = str(tunnel.get("public_url", ""))
                address = tunnel.get("config", {}).get("addr", "")
                if url.startswith("https://") and address == f"http://{HOST}:{META_RELAY_PORT}":
                    print(f"\n[NGROK] Meta webhook: {url}{META_WEBHOOK_PATH}")
                    return
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            time.sleep(0.8)
    if not stop_event.is_set():
        print("[NGROK] Could not discover a public URL. Check the ngrok process output.")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace", line_buffering=True)
    parser = argparse.ArgumentParser(
        description="Run the LokSuno API, workflow worker, web app, and optional webhook tunnels."
    )
    parser.add_argument(
        "--free-ports",
        action="store_true",
        help="Stop existing listeners on this run's ports before starting.",
    )
    parser.add_argument(
        "--tunnel",
        action="store_true",
        help="Expose only the restricted Meta and Voice webhook relay endpoints.",
    )
    parser.add_argument("--no-worker", action="store_true", help="Do not start the workflow worker.")
    parser.add_argument("--mobile", action="store_true", help="Also start the mobile browser preview.")
    parser.add_argument("--no-reload", action="store_true", help="Disable backend auto-reload.")
    parser.add_argument("--env-file", help="Path to the application .env file.")
    args = parser.parse_args()

    try:
        if not (BACKEND / "app" / "main.py").is_file() or not (FRONTEND / "package.json").is_file():
            raise RuntimeError("Backend or web app files are missing from the STEELIX project layout.")
        python = _python_executable()
        clients = [("WEB", FRONTEND, FRONTEND_PORT)]
        if args.mobile:
            clients.append(("MOBILE", MOBILE, MOBILE_PORT))
        for label, directory, _port in clients:
            if not (directory / "node_modules" / "vite" / "bin" / "vite.js").is_file():
                raise RuntimeError(
                    f"{label} dependencies are missing. "
                    f"Run `pnpm install --frozen-lockfile` in {directory}."
                )
        env_file = _resolve_env_file(args.env_file)
        file_env = _parse_env_file(env_file) if env_file else {}
        backend_env = os.environ.copy()
        frontend_env = os.environ.copy()
        for key, value in file_env.items():
            backend_env.setdefault(key, value)
            if key.startswith("VITE_"):
                frontend_env.setdefault(key, value)
        if not args.no_worker and not backend_env.get("DATABASE_URL", "").strip():
            config_source = str(env_file) if env_file else "the launcher environment"
            raise RuntimeError(
                f"DATABASE_URL is empty in {config_source}. "
                "Set the restricted application database URL in STEELIX/.env, "
                "select a configured file with --env-file, or use --no-worker for a local preview."
            )
        backend_env.setdefault("LOKSUNO_BACKEND_BIND_HOST", HOST)
        backend_env.setdefault("PYTHONUNBUFFERED", "1")
        python_paths = [str(OTHER_FILES)]
        if backend_env.get("PYTHONPATH"):
            python_paths.append(backend_env["PYTHONPATH"])
        backend_env["PYTHONPATH"] = os.pathsep.join(python_paths)
        bind_host = backend_env["LOKSUNO_BACKEND_BIND_HOST"]
        api_host = HOST if bind_host in ("0.0.0.0", HOST) else bind_host
        upstream = f"http://{api_host}:{BACKEND_PORT}"
        frontend_env.setdefault("VITE_API_BASE_URL", upstream)

        node = _find_command(("node.exe", "node"))
        if not node:
            raise RuntimeError("Node.js was not found on PATH.")

        tunnel_commands: list[tuple[str, list[str]]] = []
        if args.tunnel:
            ngrok = _find_command(("ngrok.exe", "ngrok"))
            cloudflared = _find_command(("cloudflared.exe", "cloudflared"))
            if not ngrok or not cloudflared:
                missing = [
                    name for name, command in (("ngrok", ngrok), ("cloudflared", cloudflared))
                    if not command
                ]
                raise RuntimeError(
                    f"--tunnel requires these commands on PATH: {', '.join(missing)}."
                )
            tunnel_commands = [
                ("NGROK", [ngrok, "http", f"http://{HOST}:{META_RELAY_PORT}", "--log=stdout"]),
                (
                    "CLOUDFLARED",
                    [
                        cloudflared,
                        "tunnel",
                        "--protocol",
                        "http2",
                        "--url",
                        f"http://{HOST}:{VOICE_RELAY_PORT}",
                        "--no-autoupdate",
                    ],
                ),
            ]

        ports = [BACKEND_PORT, *(port for _, _, port in clients)]
        if args.tunnel:
            ports.extend((META_RELAY_PORT, VOICE_RELAY_PORT, 4040))
        if args.free_ports:
            _free_ports(ports)
        _available_ports([port for port in ports if port != 0])

        print("=" * 64)
        print("Starting LokSuno")
        print(f"Backend API : {upstream}  (docs: /docs)")
        print(f"Python      : {python}")
        print(f"Workflow worker: {'disabled' if args.no_worker else 'enabled'}")
        print(f"Web app     : http://{HOST}:{FRONTEND_PORT}")
        print(f"Environment : {env_file if env_file else 'not found; using process environment'}")
        if args.tunnel:
            print("Tunnels     : restricted Meta and Voice webhook relays only")
        print("Press Ctrl+C to stop all processes.")
        print("=" * 64)
    except (OSError, RuntimeError, UnicodeError) as exc:
        print(f"[LAUNCHER] {exc}", file=sys.stderr)
        return 1

    processes: list[tuple[str, subprocess.Popen[str]]] = []
    stop_event = threading.Event()
    stopping = threading.Event()

    def stop_handler(_signum, _frame) -> None:
        stopping.set()

    signal.signal(signal.SIGINT, stop_handler)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop_handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop_handler)

    def check_processes() -> None:
        for label, proc in processes:
            if proc.poll() is not None:
                raise RuntimeError(f"{label} exited with code {proc.returncode}.")

    def wait_until(check, label: str, timeout: int = 45) -> None:
        deadline = time.monotonic() + timeout
        while not stopping.is_set() and time.monotonic() < deadline:
            check_processes()
            if check():
                return
            stopping.wait(0.25)
        if stopping.is_set():
            raise KeyboardInterrupt
        raise RuntimeError(f"{label} did not become ready within {timeout} seconds.")

    def announce_cloudflared(line: str) -> None:
        match = TRY_CLOUDFLARE_URL.search(line)
        if match:
            print(f"\n[CLOUDFLARED] Voice callback: {match.group(0)}{VOICE_CALLBACK_PATH}")

    try:
        api_command = [
            python,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            bind_host,
            "--port",
            str(BACKEND_PORT),
        ]
        if not args.no_reload:
            api_command.append("--reload")
        if args.tunnel:
            api_command.append("--no-access-log")
        _start(processes, "API", api_command, BACKEND, backend_env)
        if not args.no_worker:
            _start(
                processes,
                "WORKER",
                [python, "-m", "app.jobs.workflow_worker"],
                BACKEND,
                backend_env,
            )
        for label, directory, port in clients:
            _start(
                processes,
                label,
                [node, "node_modules/vite/bin/vite.js", "--host", HOST, "--port", str(port),
                 "--strictPort"],
                directory,
                frontend_env,
            )

        wait_until(lambda: _http_ready(f"{upstream}/health"), "Backend /health")
        for label, _directory, port in clients:
            url = f"http://{HOST}:{port}"
            wait_until(lambda: _http_ready(url), label)
            print(f"[LAUNCHER] {label} ready at {url}")

        if args.tunnel:
            for label, port, module in (
                ("META-RELAY", META_RELAY_PORT, "scripts.meta_webhook_relay"),
                ("VOICE-RELAY", VOICE_RELAY_PORT, "scripts.voice_webhook_relay"),
            ):
                _start(
                    processes,
                    label,
                    [
                        python,
                        "-m",
                        module,
                        "--host",
                        HOST,
                        "--port",
                        str(port),
                        "--upstream",
                        upstream,
                    ],
                    BACKEND,
                    backend_env,
                )
            for port in (META_RELAY_PORT, VOICE_RELAY_PORT):
                # The relays deliberately return 404 at the root path.
                wait_until(lambda: _is_port_in_use(port), f"Webhook relay on port {port}")
            tunnel_env = os.environ.copy()
            if "NGROK_AUTHTOKEN" in backend_env:
                tunnel_env["NGROK_AUTHTOKEN"] = backend_env["NGROK_AUTHTOKEN"]
            for label, command in tunnel_commands:
                _start(
                    processes,
                    label,
                    command,
                    ROOT,
                    tunnel_env,
                    on_line=announce_cloudflared if label == "CLOUDFLARED" else None,
                )
            threading.Thread(target=_poll_ngrok, args=(stop_event,), daemon=True).start()

        while not stopping.is_set():
            check_processes()
            stopping.wait(0.4)
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError) as exc:
        print(f"[LAUNCHER] {exc}", file=sys.stderr)
        return_code = 1
    else:
        return_code = 0
    finally:
        stop_event.set()
        print("\n[LAUNCHER] Stopping started processes...")
        for _label, proc in reversed(processes):
            _stop_process(proc)
        print("[LAUNCHER] Stopped.")
    return locals().get("return_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
