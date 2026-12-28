"""Restricted loopback webhook-only relay for Meta WhatsApp Cloud API.

Exposes ONLY:
  - GET  /api/v1/whatsapp/webhooks/meta  (subscription challenge verification)
  - POST /api/v1/whatsapp/webhooks/meta  (raw-body X-Hub-Signature-256 events)

Security guarantees (defense-in-depth before placing ngrok in front):
  - Disables OpenAPI, Swagger UI, and ReDoc completely (`openapi_url=None`).
  - Rejects every other path (admin, citizen, officer, health, status, Twilio)
    with HTTP 404 WITHOUT contacting the upstream development backend.
  - Rejects unsupported methods with HTTP 405.
  - Preserves EXACT raw request bytes and `X-Hub-Signature-256` header so HMAC
    verification runs verbatim against the bytes Meta signed.
  - Strips `Authorization`, `Cookie`, and arbitrary proxy headers on forward.
  - Enforces strict POST body size cap (1 MiB, including chunked streams -> 413),
    Content-Type check (`application/json` -> 415), and GET query cap (2 KiB -> 400).
  - Never holds secrets and never logs tokens, signatures, or raw payloads.

Usage (DO NOT expose publicly until approved):
  python -m scripts.meta_webhook_relay --host 127.0.0.1 --port 8010
"""

from __future__ import annotations

import argparse
import logging
from urllib.parse import urlencode

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response

WEBHOOK_PATH = "/api/v1/whatsapp/webhooks/meta"
DEFAULT_UPSTREAM_BASE = "http://127.0.0.1:8000"
MAX_BODY_BYTES = 1_048_576  # 1 MiB (Meta webhook payloads are normally a few KiB)
MAX_QUERY_BYTES = 2_048
ALLOWED_GET_PARAMS = frozenset({"hub.mode", "hub.verify_token", "hub.challenge"})

logger = logging.getLogger("loksuno.meta_webhook_relay")


def _apply_security_headers(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def create_relay_app(
    *,
    upstream_base_url: str = DEFAULT_UPSTREAM_BASE,
    max_body_bytes: int = MAX_BODY_BYTES,
    timeout_seconds: float = 10.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create a hardened FastAPI relay exposing ONLY the Meta webhook route."""
    upstream_url = f"{upstream_base_url.rstrip('/')}{WEBHOOK_PATH}"
    app = FastAPI(
        title="LokSuno Meta Webhook Relay",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def _strict_edge_guard(request: Request, call_next):
        raw_path = request.scope.get("raw_path") or request.url.path.encode("utf-8")
        decoded_path = raw_path.decode("utf-8", errors="replace")
        # Enforce exact path equality (blocks trailing slashes, encoded '..' segments, etc.).
        if decoded_path != WEBHOOK_PATH:
            return _apply_security_headers(
                Response(content="Not Found", status_code=404, media_type="text/plain")
            )
        if request.method not in {"GET", "POST"}:
            resp = Response(
                content="Method Not Allowed",
                status_code=405,
                media_type="text/plain",
                headers={"Allow": "GET, POST"},
            )
            return _apply_security_headers(resp)
        response = await call_next(request)
        return _apply_security_headers(response)

    @app.get(WEBHOOK_PATH)
    async def relay_meta_get(request: Request) -> Response:
        raw_qs = request.url.query
        if len(raw_qs.encode("utf-8")) > MAX_QUERY_BYTES:
            return Response(content="Query string too large", status_code=400, media_type="text/plain")

        filtered = {
            k: v
            for k, v in request.query_params.items()
            if k in ALLOWED_GET_PARAMS
        }
        target_url = f"{upstream_url}?{urlencode(filtered)}" if filtered else upstream_url
        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                transport=http_transport,
                follow_redirects=False,
            ) as client:
                up = await client.get(target_url)
        except httpx.HTTPError:
            logger.warning("Upstream Meta webhook GET failed (network error)")
            return Response(content="Bad Gateway", status_code=502, media_type="text/plain")

        ctype = up.headers.get("content-type", "text/plain").split(";", 1)[0].strip() or "text/plain"
        return Response(content=up.content, status_code=up.status_code, media_type=ctype)

    @app.post(WEBHOOK_PATH)
    async def relay_meta_post(request: Request) -> Response:
        ctype_hdr = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        if ctype_hdr != "application/json":
            return Response(
                content="Unsupported Media Type",
                status_code=415,
                media_type="text/plain",
            )

        sig_hdr = (request.headers.get("x-hub-signature-256") or "").strip()
        if not sig_hdr.startswith("sha256=") or len(sig_hdr) != 71:
            return Response(
                content="Missing or malformed X-Hub-Signature-256",
                status_code=403,
                media_type="text/plain",
            )

        cl_hdr = request.headers.get("content-length")
        if cl_hdr is not None:
            try:
                if int(cl_hdr) > max_body_bytes:
                    return Response(
                        content="Payload Too Large",
                        status_code=413,
                        media_type="text/plain",
                    )
            except ValueError:
                return Response(content="Invalid Content-Length", status_code=400, media_type="text/plain")

        # Stream-bound exact raw bytes so chunked uploads cannot bypass the cap.
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_body_bytes:
                return Response(
                    content="Payload Too Large",
                    status_code=413,
                    media_type="text/plain",
                )
            chunks.append(chunk)
        raw_body = b"".join(chunks)

        fwd_headers = {
            "Content-Type": request.headers.get("content-type", "application/json"),
            "X-Hub-Signature-256": sig_hdr,
        }
        ua = request.headers.get("user-agent")
        if ua:
            fwd_headers["User-Agent"] = ua[:200]

        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                transport=http_transport,
                follow_redirects=False,
            ) as client:
                up = await client.post(upstream_url, content=raw_body, headers=fwd_headers)
        except httpx.HTTPError:
            logger.warning("Upstream Meta webhook POST failed (network error)")
            return Response(content="Bad Gateway", status_code=502, media_type="text/plain")

        resp_ctype = (
            up.headers.get("content-type", "application/json").split(";", 1)[0].strip()
            or "application/json"
        )
        return Response(content=up.content, status_code=up.status_code, media_type=resp_ctype)

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run restricted Meta WhatsApp webhook-only relay.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--upstream", default=DEFAULT_UPSTREAM_BASE)
    parser.add_argument("--max-body-bytes", type=int, default=MAX_BODY_BYTES)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = create_relay_app(
        upstream_base_url=args.upstream,
        max_body_bytes=args.max_body_bytes,
    )
    uvicorn.run(app, host=args.host, port=args.port, server_header=False, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
