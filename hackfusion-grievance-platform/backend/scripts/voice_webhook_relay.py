"""Restricted loopback HTTPS-tunnel relay for integrated LokSuno Voice Bridge.

Exposes ONLY the exact integrated voice endpoints (all POST):
  - /api/v1/voice/tools/context
  - /api/v1/voice/tools/consent
  - /api/v1/voice/tools/intake
  - /api/v1/voice/tools/status
  - /api/v1/voice/tools/clarification
  - /api/v1/voice/tools/verification
  - /api/v1/voice/tools/whatsapp-handoff
  - /api/v1/voice/webhooks/callback

Security guarantees (defense-in-depth before placing cloudflared/ngrok in front):
  - Disables OpenAPI, Swagger UI, and ReDoc completely (`openapi_url=None`).
  - Rejects every other path (admin, citizen, officer, health, WhatsApp, standalone
    console, legacy `/voice/tools/*`) with HTTP 404 WITHOUT contacting upstream.
  - Rejects unsupported methods with HTTP 405 and non-JSON payloads with HTTP 415.
  - Rejects tool requests missing `X-Voice-Objective-Cap` / `X-Voice-Inbound-Cap`
    with HTTP 401 at the edge.
  - Rejects callback requests missing `ElevenLabs-Signature` with HTTP 401 at the edge.
  - Preserves EXACT raw request bytes so HMAC verification runs verbatim.
  - Strips `Authorization`, `Cookie`, and arbitrary proxy headers on forward.
  - Enforces strict POST body size cap (2 MiB, stream-bounded -> 413).
  - Never holds secrets and never logs tokens, signatures, or raw payloads.

Usage:
  python -m scripts.voice_webhook_relay --host 127.0.0.1 --port 8011
"""

from __future__ import annotations

import argparse
import logging

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response

VOICE_TOOL_PATHS = frozenset(
    {
        "/api/v1/voice/tools/context",
        "/api/v1/voice/tools/consent",
        "/api/v1/voice/tools/intake",
        "/api/v1/voice/tools/status",
        "/api/v1/voice/tools/clarification",
        "/api/v1/voice/tools/verification",
        "/api/v1/voice/tools/whatsapp-handoff",
    }
)
VOICE_CALLBACK_PATH = "/api/v1/voice/webhooks/callback"
ALLOWED_PATHS = VOICE_TOOL_PATHS | frozenset({VOICE_CALLBACK_PATH})
DEFAULT_UPSTREAM_BASE = "http://127.0.0.1:8000"
MAX_BODY_BYTES = 2_000_000  # Matches voice_provider_callback 2 MB limit

logger = logging.getLogger("loksuno.voice_webhook_relay")


def _apply_security_headers(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def create_voice_relay_app(
    *,
    upstream_base_url: str = DEFAULT_UPSTREAM_BASE,
    max_body_bytes: int = MAX_BODY_BYTES,
    timeout_seconds: float = 15.0,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create a hardened FastAPI relay exposing ONLY the integrated voice tool & callback routes."""
    base = upstream_base_url.rstrip("/")
    app = FastAPI(
        title="LokSuno Integrated Voice Relay",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def _strict_edge_guard(request: Request, call_next):
        raw_path = request.scope.get("raw_path") or request.url.path.encode("utf-8")
        decoded_path = raw_path.decode("utf-8", errors="replace")
        if decoded_path not in ALLOWED_PATHS:
            return _apply_security_headers(
                Response(content="Not Found", status_code=404, media_type="text/plain")
            )
        if request.url.query:
            return _apply_security_headers(
                Response(content="Query parameters not allowed", status_code=400, media_type="text/plain")
            )
        if request.method != "POST":
            resp = Response(
                content="Method Not Allowed",
                status_code=405,
                media_type="text/plain",
                headers={"Allow": "POST"},
            )
            return _apply_security_headers(resp)
        response = await call_next(request)
        return _apply_security_headers(response)

    async def _forward_post(request: Request, path: str) -> Response:
        ctype_hdr = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        if ctype_hdr != "application/json":
            return Response(
                content="Unsupported Media Type",
                status_code=415,
                media_type="text/plain",
            )

        fwd_headers: dict[str, str] = {
            "Content-Type": request.headers.get("content-type", "application/json"),
        }
        if path == VOICE_CALLBACK_PATH:
            sig = (request.headers.get("elevenlabs-signature") or "").strip()
            if not sig or len(sig) > 512:
                return Response(
                    content="Missing ElevenLabs-Signature",
                    status_code=401,
                    media_type="text/plain",
                )
            fwd_headers["ElevenLabs-Signature"] = sig
        else:
            obj_cap = (request.headers.get("x-voice-objective-cap") or "").strip()
            inb_cap = (request.headers.get("x-voice-inbound-cap") or "").strip()
            if not obj_cap and not inb_cap:
                return Response(
                    content="Missing scoped voice capability header",
                    status_code=401,
                    media_type="text/plain",
                )
            if obj_cap:
                fwd_headers["X-Voice-Objective-Cap"] = obj_cap[:512]
            if inb_cap:
                fwd_headers["X-Voice-Inbound-Cap"] = inb_cap[:512]

        cl_hdr = request.headers.get("content-length")
        if cl_hdr is not None:
            try:
                if int(cl_hdr) > max_body_bytes:
                    return Response(content="Payload Too Large", status_code=413, media_type="text/plain")
            except ValueError:
                return Response(content="Invalid Content-Length", status_code=400, media_type="text/plain")

        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > max_body_bytes:
                return Response(content="Payload Too Large", status_code=413, media_type="text/plain")
            chunks.append(chunk)
        raw_body = b"".join(chunks)

        ua = request.headers.get("user-agent")
        if ua:
            fwd_headers["User-Agent"] = ua[:200]

        try:
            async with httpx.AsyncClient(
                timeout=timeout_seconds,
                transport=http_transport,
                follow_redirects=False,
            ) as client:
                up = await client.post(f"{base}{path}", content=raw_body, headers=fwd_headers)
        except httpx.HTTPError:
            logger.warning("Upstream voice relay POST failed (path=%s)", path)
            return Response(content="Bad Gateway", status_code=502, media_type="text/plain")

        resp_ctype = (
            up.headers.get("content-type", "application/json").split(";", 1)[0].strip()
            or "application/json"
        )
        return Response(content=up.content, status_code=up.status_code, media_type=resp_ctype)

    for route_path in sorted(ALLOWED_PATHS):
        def _make_handler(bound_path: str):
            async def _handler(request: Request) -> Response:
                return await _forward_post(request, bound_path)

            return _handler

        app.add_api_route(route_path, _make_handler(route_path), methods=["POST"])

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run restricted integrated LokSuno Voice relay.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--upstream", default=DEFAULT_UPSTREAM_BASE)
    parser.add_argument("--max-body-bytes", type=int, default=MAX_BODY_BYTES)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = create_voice_relay_app(
        upstream_base_url=args.upstream,
        max_body_bytes=args.max_body_bytes,
    )
    uvicorn.run(app, host=args.host, port=args.port, server_header=False, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
