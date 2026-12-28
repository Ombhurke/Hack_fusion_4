"""Safety preflight ensuring local compliance runs never target hosted services.

Validates database, auth, API, storage, and webhook endpoints strictly against
loopback hosts (`127.0.0.1`, `localhost`, `::1`) and rejects any hosted Supabase
project ref or domain. Never prints credentials, tokens, or raw connection URIs.

Usage:
    python scripts/check_local_target.py --env-file ../.env.compliance.local
    python scripts/check_local_target.py --check-current-env
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
BLOCKED_PROJECT_REFS = frozenset({"derkqrxjvjwyhkpbugsf"})
BLOCKED_HOST_SUFFIXES = (
    ".supabase.co",
    ".supabase.com",
    ".pooler.supabase.com",
    ".supabase.in",
)

URL_KEYS = (
    "DATABASE_URL",
    "SUPABASE_MIGRATION_DATABASE_URL",
    "SUPABASE_URL",
    "VITE_SUPABASE_URL",
    "VITE_API_BASE_URL",
    "STORAGE_ENDPOINT_URL",
)

OPTIONAL_URL_KEYS = (
    "N8N_DISPATCH_WEBHOOK_URL",
    "LOKSUNO_AI_SUPPORT_OLLAMA_BASE_URL",
)

_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")


@dataclass
class PreflightResult:
    """Sanitized result returned by local-target validation (zero secrets)."""

    ok: bool
    source: str
    checked_keys: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv-style file without mutating os.environ."""
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_LINE_RE.match(raw_line)
        if not match:
            continue
        key, val = match.group(1), match.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        values[key] = val
    return values


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    if normalized in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _extract_host(raw_value: str) -> str | None:
    stripped = raw_value.strip()
    if not stripped:
        return None
    candidate = stripped if "://" in stripped else f"http://{stripped}"
    parsed = urlparse(candidate)
    return parsed.hostname


def _check_url_value(key: str, raw_value: str, *, required: bool, errors: list[str]) -> None:
    val = (raw_value or "").strip()
    if not val:
        if required:
            errors.append(f"{key} is missing or empty; explicit local override required.")
        return

    lowered = val.lower()
    for ref in BLOCKED_PROJECT_REFS:
        if ref in lowered:
            errors.append(f"{key} references blocked hosted project ref '{ref}'.")
            return

    host = _extract_host(val)
    if not host:
        errors.append(f"{key} does not contain a parseable host.")
        return

    host_lower = host.lower()
    for suffix in BLOCKED_HOST_SUFFIXES:
        if host_lower == suffix.lstrip(".") or host_lower.endswith(suffix):
            errors.append(f"{key} targets blocked hosted domain '{host_lower}'.")
            return

    if not _is_loopback_host(host_lower):
        errors.append(
            f"{key} targets non-loopback host '{host_lower}'; only 127.0.0.1/localhost/::1 allowed."
        )


def _check_truthy(val: str | None) -> bool:
    return (val or "").strip().lower() in {"1", "true", "yes", "on"}


def evaluate_local_compliance_target(
    env: Mapping[str, str],
    *,
    source: str = "environment",
    require_all_url_keys: bool = True,
) -> PreflightResult:
    """Validate that an env mapping targets exclusively isolated local resources."""
    errors: list[str] = []
    warnings: list[str] = []
    checked: list[str] = []

    proj_ref = (env.get("SUPABASE_PROJECT_REF") or "").strip().lower()
    if proj_ref in BLOCKED_PROJECT_REFS:
        errors.append(f"SUPABASE_PROJECT_REF matches blocked hosted project '{proj_ref}'.")
    elif proj_ref and proj_ref not in {"local", "hackfusion-grievance-platform"}:
        warnings.append(f"SUPABASE_PROJECT_REF is '{proj_ref}'; expected local project id.")

    for key in URL_KEYS:
        checked.append(key)
        _check_url_value(
            key,
            env.get(key, ""),
            required=require_all_url_keys,
            errors=errors,
        )

    for key in OPTIONAL_URL_KEYS:
        val = (env.get(key) or "").strip()
        if val:
            checked.append(key)
            _check_url_value(key, val, required=False, errors=errors)

    email_mode = (env.get("EMAIL_DELIVERY_MODE") or "disabled").strip().lower()
    if email_mode != "disabled":
        errors.append(
            f"EMAIL_DELIVERY_MODE must be 'disabled' for local baseline runs (got '{email_mode}')."
        )

    if _check_truthy(env.get("PHONE_OTP_SEND_ENABLED")):
        errors.append("PHONE_OTP_SEND_ENABLED must be false for local baseline runs.")

    if _check_truthy(env.get("N8N_DISPATCH_ENABLED")):
        warnings.append(
            "N8N_DISPATCH_ENABLED is true; keep disabled until SOUL verifies webhook contract."
        )

    if _check_truthy(env.get("LOKSUNO_AI_SUPPORT_PUBLIC_INFORMATION_LOOKUP_ENABLED")):
        warnings.append("Public web lookup is enabled; disable for offline local compliance runs.")

    return PreflightResult(
        ok=len(errors) == 0,
        source=source,
        checked_keys=checked,
        errors=errors,
        warnings=warnings,
    )


def assert_local_compliance_target(env: Mapping[str, str], *, source: str = "environment") -> None:
    """Raise RuntimeError when any configured endpoint violates local-only isolation."""
    result = evaluate_local_compliance_target(env, source=source)
    if not result.ok:
        raise RuntimeError(
            "Local compliance target preflight FAILED:\n- " + "\n- ".join(result.errors)
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify local-only compliance target isolation.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--env-file",
        type=Path,
        help="Path to isolated local env override file (e.g., .env.compliance.local).",
    )
    group.add_argument(
        "--check-current-env",
        action="store_true",
        help="Validate current process environment variables only (does not read .env).",
    )
    args = parser.parse_args(argv)

    if args.env_file is not None:
        if not args.env_file.exists():
            print(
                json.dumps(
                    {
                        "ok": False,
                        "source": str(args.env_file),
                        "errors": [f"Env file not found: {args.env_file}"],
                        "warnings": [],
                    },
                    indent=2,
                )
            )
            return 2
        env_map = parse_env_file(args.env_file)
        result = evaluate_local_compliance_target(env_map, source=str(args.env_file))
    else:
        result = evaluate_local_compliance_target(dict(os.environ), source="process_env")

    print(json.dumps(asdict(result), indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
