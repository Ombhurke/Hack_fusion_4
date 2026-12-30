"""Security and forwarding tests for the restricted integrated voice relay."""

from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from scripts.voice_webhook_relay import (
    ALLOWED_PATHS,
    VOICE_CALLBACK_PATH,
    VOICE_TOOL_PATHS,
    create_voice_relay_app,
)


def _make_relay(handler, *, max_body_bytes: int = 1024) -> TestClient:
    app = create_voice_relay_app(
        upstream_base_url="http://127.0.0.1:8000",
        max_body_bytes=max_body_bytes,
        http_transport=httpx.MockTransport(handler),
    )
    return TestClient(app)


def test_voice_relay_blocks_all_disallowed_routes_and_methods() -> None:
    hits = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        return httpx.Response(200, text="should-never-happen")

    client = _make_relay(_handler)
    blocked = [
        "/",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/api/v1/health",
        "/api/v1/admin/me",
        "/api/v1/voice/readiness",
        "/api/v1/voice/citizen/session",
        "/api/v1/voice/officer/command",
        "/api/v1/voice/admin/operations",
        "/api/v1/whatsapp/webhooks/meta",
        "/voice/tools/context",
        "/voice/tools/clarification",
        "/voice/tools/verification",
        "/api/v1/voice/tools/context/",
        "/api/v1/voice/tools/context%2F..%2Fadmin",
    ]
    for path in blocked:
        assert client.post(path, content=b"{}", headers={"Content-Type": "application/json"}).status_code == 404, path
        assert client.get(path).status_code == 404, path
    for allowed in ALLOWED_PATHS:
        assert client.get(allowed).status_code == 405, allowed
        assert client.put(allowed).status_code == 405, allowed
        assert client.post(f"{allowed}?x=1", content=b"{}", headers={"Content-Type": "application/json"}).status_code == 400
    assert hits == 0


def test_voice_relay_forwards_exact_tool_caps_and_strips_auth_cookie() -> None:
    seen: list[httpx.Request] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=json.dumps({"ok": True}), headers={"content-type": "application/json"})

    client = _make_relay(_handler, max_body_bytes=512)
    for path in sorted(VOICE_TOOL_PATHS):
        # Missing capability header rejected at edge
        assert client.post(path, content=b"{}", headers={"Content-Type": "application/json"}).status_code == 401
        # Non-JSON rejected
        assert client.post(path, content=b"x", headers={"Content-Type": "text/plain", "X-Voice-Objective-Cap": "cap_1"}).status_code == 415
        # Valid POST forwards verbatim and strips Authorization/Cookie
        r = client.post(
            path,
            content=b'{"case_ref" : "LS-2026-TEST01"}',
            headers={
                "Content-Type": "application/json",
                "X-Voice-Objective-Cap": "cap_test_123",
                "Authorization": "Bearer spoofed",
                "Cookie": "sid=spoofed",
            },
        )
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff"
        last = seen[-1]
        assert last.url.path == path
        assert last.content == b'{"case_ref" : "LS-2026-TEST01"}'
        assert last.headers.get("x-voice-objective-cap") == "cap_test_123"
        assert last.headers.get("authorization") is None
        assert last.headers.get("cookie") is None

    # Oversized body blocked at edge
    big = b'{"pad":"' + b"x" * 1000 + b'"}'
    assert (
        client.post(
            "/api/v1/voice/tools/context",
            content=big,
            headers={"Content-Type": "application/json", "X-Voice-Inbound-Cap": "cap_inb"},
        ).status_code
        == 413
    )


def test_voice_relay_callback_preserves_raw_body_and_signature() -> None:
    raw = b'{ "type" : "post_call_transcription" , "data" : { "conversation_id" : "c1" } }'
    captured: dict[str, object] = {}

    def _handler(req: httpx.Request) -> httpx.Response:
        captured["body"] = req.content
        captured["sig"] = req.headers.get("elevenlabs-signature")
        captured["auth"] = req.headers.get("authorization")
        return httpx.Response(200, content=b'{"received":true}', headers={"content-type": "application/json"})

    client = _make_relay(_handler)
    assert client.post(VOICE_CALLBACK_PATH, content=raw, headers={"Content-Type": "application/json"}).status_code == 401
    r = client.post(
        VOICE_CALLBACK_PATH,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "ElevenLabs-Signature": "t=1700000000,v0=deadbeef",
            "Authorization": "Bearer spoofed",
        },
    )
    assert r.status_code == 200
    assert captured["body"] == raw
    assert captured["sig"] == "t=1700000000,v0=deadbeef"
    assert captured["auth"] is None
