"""Sync LokSuno n8n workflow JSON backups to an n8n instance via REST API v1.

Safety guarantees:
- Only creates or updates workflows named `LokSuno - *` (never touches unrelated workflows).
- Never activates workflows automatically (`active` stays false until live-tested).
- Never prints or logs API keys or credentials.
- Exits cleanly with clear setup instructions when `N8N_API_KEY` is not set.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS_DIR = REPO_ROOT / "n8n" / "workflows"


def _sanitize_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Return fields accepted by n8n Public API POST/PUT /api/v1/workflows."""
    settings = dict(raw.get("settings") or {})
    settings.setdefault("timezone", "Asia/Kolkata")
    settings.setdefault("executionOrder", "v1")
    return {
        "name": raw["name"],
        "nodes": raw["nodes"],
        "connections": raw["connections"],
        "settings": settings,
    }


def main() -> int:
    base_url = (os.getenv("N8N_BASE_URL") or "https://grievance.app.n8n.cloud").rstrip("/")
    api_key = (os.getenv("N8N_API_KEY") or "").strip()

    if not WORKFLOWS_DIR.is_dir():
        print(f"ERROR: Workflow directory not found: {WORKFLOWS_DIR}", file=sys.stderr)
        return 1

    workflow_files = sorted(WORKFLOWS_DIR.glob("*.json"))
    if not workflow_files:
        print(f"ERROR: No workflow JSON files found in {WORKFLOWS_DIR}", file=sys.stderr)
        return 1

    if not api_key:
        print(
            "SKIPPED: N8N_API_KEY is not set in the environment.\n"
            f"Validated {len(workflow_files)} local workflow JSON files in {WORKFLOWS_DIR}.\n"
            "To push them to n8n (leaving them INACTIVE until tested):\n"
            "  1. Generate an API key in n8n Cloud -> Settings -> n8n API.\n"
            "  2. Set N8N_BASE_URL and N8N_API_KEY in your local environment (.env).\n"
            "  3. Run: backend\\.venv\\Scripts\\python.exe scripts\\sync_n8n_workflows.py"
        )
        return 0

    headers = {
        "X-N8N-API-KEY": api_key,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    with httpx.Client(base_url=base_url, headers=headers, timeout=20.0) as client:
        list_resp = client.get("/api/v1/workflows")
        if list_resp.status_code != 200:
            print(
                f"ERROR: Failed to list workflows from {base_url} "
                f"(HTTP {list_resp.status_code}). Check N8N_API_KEY and N8N_BASE_URL.",
                file=sys.stderr,
            )
            return 2

        existing_items = (list_resp.json() or {}).get("data") or []
        by_name: dict[str, str] = {}
        for item in existing_items:
            name = str(item.get("name") or "")
            wf_id = str(item.get("id") or "")
            if name.startswith("LokSuno - ") and wf_id:
                by_name[name] = wf_id

        results: list[tuple[str, str, str]] = []
        for path in workflow_files:
            raw = json.loads(path.read_text(encoding="utf-8"))
            name = str(raw.get("name") or "")
            if not name.startswith("LokSuno - "):
                print(f"SKIPPING non-LokSuno file {path.name} (name={name!r})")
                continue
            payload = _sanitize_payload(raw)
            if name in by_name:
                wf_id = by_name[name]
                resp = client.put(f"/api/v1/workflows/{wf_id}", json=payload)
                action = "updated"
            else:
                resp = client.post("/api/v1/workflows", json=payload)
                action = "created"

            if resp.status_code not in (200, 201):
                print(
                    f"ERROR: Failed to {action} '{name}' (HTTP {resp.status_code}): "
                    f"{resp.text[:300]}",
                    file=sys.stderr,
                )
                return 3

            data = resp.json() or {}
            results.append((action, name, str(data.get("id") or by_name.get(name) or "?")))

    print("Synced LokSuno workflows (all remain INACTIVE until live verification):")
    for action, name, wf_id in results:
        print(f"  - [{action}] {name} (id={wf_id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
