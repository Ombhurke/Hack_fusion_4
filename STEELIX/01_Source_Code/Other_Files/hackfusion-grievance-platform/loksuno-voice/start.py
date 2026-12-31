"""Run the private LokSuno Voice console and webhook receiver locally."""

import os
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn
from voice import Ledger, apps, load_settings


def main():
    cfg = load_settings()
    directory = Path(os.getenv("LOCALAPPDATA", Path.home())) / "LokSunoVoice"
    directory.mkdir(exist_ok=True)
    admin, hook, key = apps(cfg, Ledger(directory / "calls.sqlite3"))

    def server(app, port):
        return uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                access_log=False,
                limit_concurrency=16,
                proxy_headers=False,
            )
        )

    receiver = server(hook, 8766)
    console = server(admin, 8765)
    thread = threading.Thread(target=receiver.run, daemon=True)
    thread.start()
    for _ in range(100):
        if receiver.started:
            break
        time.sleep(0.05)
    if not receiver.started:
        raise SystemExit("Webhook listener failed. Check port 8766.")

    def launch():
        for _ in range(100):
            if console.started:
                webbrowser.open("http://127.0.0.1:8765/#" + key)
                return
            time.sleep(0.05)

    threading.Thread(target=launch, daemon=True).start()
    try:
        console.run()
    finally:
        receiver.should_exit = True
        thread.join(4)


if __name__ == "__main__":
    main()
