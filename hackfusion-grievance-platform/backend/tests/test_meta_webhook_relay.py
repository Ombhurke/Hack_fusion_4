"""Security and forwarding tests for the restricted Meta webhook-only relay."""

from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from app.features.whatsapp.signature import compute_meta_signature
from scripts.meta_webhook_relay import WEBHOOK_PATH, create_relay_app


def _make_relay(handler, *, max_body_bytes: int = 1024) -> TestClient:
    app = create_relay_app(
        upstream_base_url="http://127.0.0.1:8000",
        max_body_bytes=max_body_bytes,
        http_transport=httpx.MockTransport(handler),
    )
    return TestClient(app)


def test_relay_blocks_all_non_webhook_routes_and_openapi() -> None:
    upstream_hits = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal upstream_hits
        upstream_hits += 1
        return httpx.Response(200, text="should-never-happen")

    client = _make_relay(_handler)
    blocked_paths = [
        "/",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/api/v1/health",
        "/api/v1/admin/overview",
        "/api/v1/whatsapp/status",
        "/api/v1/whatsapp/webhooks/inbound",
        "/api/v1/whatsapp/webhooks/status",
        f"{WEBHOOK_PATH}/",
        f"{WEBHOOK_PATH}/extra",
        "/api/v1/whatsapp/webhooks/meta%2F..%2Fstatus",
    ]
    for path in blocked_paths:
        resp = client.get(path)
        assert resp.status_code == 404, f"Expected 404 for {path}, got {resp.status_code}"
    assert upstream_hits == 0

    # Unsupported HTTP methods rejected with 405
    for method in ("PUT", "PATCH", "DELETE"):
        resp = client.request(method, WEBHOOK_PATH)
        assert resp.status_code == 405
    assert upstream_hits == 0


def test_relay_get_challenge_forwarding_and_query_filtering() -> None:
    captured: list[httpx.Request] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        assert req.url.path == WEBHOOK_PATH
        assert req.url.params.get("hub.verify_token") == "tok-123"
        assert req.url.params.get("extra") is None
        return httpx.Response(200, text=req.url.params["hub.challenge"], headers={"content-type": "text/plain"})

    client = _make_relay(_handler)
    r = client.get(
        WEBHOOK_PATH,
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "tok-123",
            "hub.challenge": "ch-9988",
            "extra": "drop-me",
        },
    )
    assert r.status_code == 200
    assert r.text == "ch-9988"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert len(captured) == 1

    # Oversized query string rejected before reaching upstream
    big = client.get(WEBHOOK_PATH, params={"hub.challenge": "a" * 3000})
    assert big.status_code == 400
    assert len(captured) == 1


def test_relay_post_preserves_exact_raw_bytes_and_hmac_strips_auth() -> None:
    # Intentionally irregular whitespace to prove relay never re-serializes JSON!
    raw_body = b'{ "object" : "whatsapp_business_account" , "entry" : [] }'
    secret = "relay-test-secret"
    valid_sig = compute_meta_signature(app_secret=secret, raw_body=raw_body)
    seen: dict[str, object] = {}

    def _handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = req.content
        seen["sig"] = req.headers.get("x-hub-signature-256")
        seen["auth"] = req.headers.get("authorization")
        seen["cookie"] = req.headers.get("cookie")
        return httpx.Response(200, content=json.dumps({"accepted": True}), headers={"content-type": "application/json"})

    client = _make_relay(_handler, max_body_bytes=256)

    # Missing or malformed signature blocked at edge
    assert client.post(WEBHOOK_PATH, content=raw_body, headers={"Content-Type": "application/json"}).status_code == 403
    assert client.post(WEBHOOK_PATH, content=raw_body, headers={"Content-Type": "application/json", "X-Hub-Signature-256": "bad"}).status_code == 403

    # Non-JSON Content-Type rejected with 415
    assert client.post(WEBHOOK_PATH, content=raw_body, headers={"Content-Type": "text/plain", "X-Hub-Signature-256": valid_sig}).status_code == 415

    # Oversized body rejected with 413
    oversized = b'{"pad":"' + b"x" * 512 + b'"}'
    assert client.post(WEBHOOK_PATH, content=oversized, headers={"Content-Type": "application/json", "X-Hub-Signature-256": valid_sig}).status_code == 413

    # Valid raw-body POST forwarded verbatim with spoofed auth/cookie stripped
    ok = client.post(
        WEBHOOK_PATH,
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": valid_sig,
            "Authorization": "Bearer spoofed",
            "Cookie": "session=spoofed",
        },
    )
    assert ok.status_code == 200
    assert seen["body"] == raw_body
    assert seen["sig"] == valid_sig
    assert seen["auth"] is None
    assert seen["cookie"] is None
