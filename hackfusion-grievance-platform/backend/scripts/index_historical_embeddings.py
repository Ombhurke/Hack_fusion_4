"""Resumable, dry-run-first pgvector indexer wrapper reusing `historical_case_retrieval.py`.

Defaults to `--dry-run` (zero paid API calls, zero DB writes). Requires BOTH `--live` and
`--approve-budget` before invoking Gemini `gemini-embedding-001` (768 dims) and upserting
vectors into `app.historical_embeddings` (`pgvector 0.8.2`).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from pathlib import Path

from app.core.config import get_settings
from app.features.department_ai.historical_case_retrieval import (
    _DEFAULT_HISTORY_CSV,
    _normalize_complaint_key,
    _parse_bool,
)


def _load_unique_eligible(csv_path: Path) -> tuple[int, int, dict[str, tuple[str, list[str]]]]:
    # Exclude ANY category marked sensitive or identity_hiding in V1 OR active V4 policy master
    # (e.g. C005 is false in V1 CSV but true/true in V2-V4!).
    protected_cat_ids: set[str] = set()
    try:
        from app.features.versioned_policy.evaluator import load_policy_snapshot

        v4_snap = load_policy_snapshot("V4")
        for c in v4_snap.categories.values():
            if bool(c.sensitive) or bool(c.identity_hiding):
                protected_cat_ids.add(str(c.category_id).strip().upper())
    except Exception:
        pass

    total_eligible = 0
    resolved_eligible = 0
    by_hash: dict[str, tuple[str, list[str]]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            cid = (row.get("category_id") or "").strip().upper()
            if (
                _parse_bool(row.get("sensitive"))
                or _parse_bool(row.get("identity_hiding"))
                or cid in protected_cat_ids
            ):
                continue
            gid = (row.get("grievance_id") or "").strip()
            txt = (row.get("complaint_text") or "").strip()
            if not gid or not txt:
                continue
            total_eligible += 1
            if (row.get("status") or "").strip() in {"Resolved", "Closed"}:
                resolved_eligible += 1
            h = hashlib.sha256(_normalize_complaint_key(txt).encode("utf-8")).hexdigest()
            if h not in by_hash:
                by_hash[h] = (txt, [gid])
            else:
                by_hash[h][1].append(gid)
    return total_eligible, resolved_eligible, by_hash


def _resolve_db_url(settings_url: str) -> str:
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("SUPABASE_MIGRATION_DATABASE_URL="):
                val = line.strip().split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    return settings_url


def _parse_retry_info(resp_text: str) -> tuple[float, bool]:
    """Extract sanitized retry delay (seconds) and whether quota is daily-exhausted."""
    is_daily = "PerDay" in resp_text or "per day" in resp_text.lower()
    delay = 65.0
    try:
        payload = json.loads(resp_text)
        err = payload.get("error") or {}
        for detail in err.get("details") or []:
            rd = str(detail.get("retryDelay") or "").strip()
            if rd.endswith("s"):
                try:
                    delay = max(2.0, min(90.0, float(rd[:-1]) + 2.0))
                except ValueError:
                    pass
            for v in detail.get("violations") or []:
                qid = str(v.get("quotaId") or "")
                if "PerDay" in qid:
                    is_daily = True
    except Exception:
        pass
    return delay, is_daily


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build/resume app.historical_embeddings vector index.")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--approve-budget", action="store_true")
    parser.add_argument("--batch-size", type=int, default=80)
    parser.add_argument("--pace-seconds", type=float, default=2.0)
    parser.add_argument("--max-budget-usd", type=float, default=0.05)
    args = parser.parse_args(argv)

    settings = get_settings()
    model = (settings.embedding_model or "gemini-embedding-001").strip()
    version = (settings.embedding_version or "v1beta").strip()
    dims = int(settings.embedding_dimensions or 768)

    csv_path = _DEFAULT_HISTORY_CSV
    total_eligible, resolved_eligible, by_hash = _load_unique_eligible(csv_path)
    unique_texts = len(by_hash)
    est_tokens = sum(max(1, len(txt.split()) * 2) for txt, _ in by_hash.values())
    est_bytes = unique_texts * dims * 4
    # Conservative paid-tier estimate ($0.15 / 1M tokens for gemini-embedding-001)
    est_cost_usd = round((est_tokens / 1_000_000) * 0.15, 6)

    print(
        json.dumps(
            {
                "mode": "live" if (args.live and args.approve_budget) else "dry_run",
                "model_name": model,
                "model_version": version,
                "dimensions": dims,
                "eligible_rows": total_eligible,
                "resolved_precedent_rows": resolved_eligible,
                "open_classification_only_rows": total_eligible - resolved_eligible,
                "unique_texts_to_embed": unique_texts,
                "estimated_tokens": est_tokens,
                "estimated_raw_vector_mb": round(est_bytes / (1024 * 1024), 2),
                "estimated_api_cost_usd": est_cost_usd,
                "budget_cap_usd": args.max_budget_usd,
                "api_key_configured": bool(
                    (settings.embedding_api_key or settings.gemini_api_key or settings.llm_api_key or "").strip()
                ),
                "target_table": "app.historical_embeddings (pgvector 0.8.2)",
            },
            indent=2,
        )
    )

    if not args.live:
        return 0
    if not args.approve_budget:
        print("BLOCKED: --live requires explicit --approve-budget approval.", file=sys.stderr)
        return 2
    if est_cost_usd > args.max_budget_usd:
        print(
            f"BLOCKED: estimated cost ${est_cost_usd:.6f} exceeds cap ${args.max_budget_usd:.6f}.",
            file=sys.stderr,
        )
        return 4

    import httpx
    import psycopg

    from app.features.department_ai.embedding_client import HttpxEmbeddingTransport

    transport = HttpxEmbeddingTransport(settings)
    if not transport.is_configured():
        print("ERROR: Embedding API key not configured.", file=sys.stderr)
        return 3

    api_key = (
        settings.embedding_api_key or settings.gemini_api_key or settings.llm_api_key or ""
    ).strip()
    db_url = _resolve_db_url(settings.database_url)
    batch_size = max(1, min(int(args.batch_size or 32), 100))

    started = time.monotonic()
    with psycopg.connect(db_url, autocommit=True) as conn:
        existing_rows = conn.execute(
            """
            SELECT historical_grievance_id, content_sha256, dimensions
            FROM app.historical_embeddings
            WHERE model_name = %s AND model_version = %s
            """,
            (transport.model_name, transport.model_version),
        ).fetchall()
        existing_by_gid: dict[str, tuple[str, int]] = {
            str(r[0]): (str(r[1]), int(r[2])) for r in existing_rows
        }

        pending_hashes: list[str] = []
        skipped_hashes = 0
        for h, (_txt, gids) in by_hash.items():
            if all(existing_by_gid.get(gid) == (h, dims) for gid in gids):
                skipped_hashes += 1
            else:
                pending_hashes.append(h)

        print(
            json.dumps(
                {
                    "already_indexed_rows": len(existing_by_gid),
                    "skipped_unchanged_unique_texts": skipped_hashes,
                    "pending_unique_texts": len(pending_hashes),
                }
            )
        )

        embedded_unique = 0
        upserted_rows = 0
        total_api_calls = 0

        if transport.provider_name == "google_gemini":
            batch_url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{transport.model_name}:batchEmbedContents"
            )
            timeout = float(settings.embedding_timeout_seconds or 20.0)
            with httpx.Client(timeout=max(timeout, 30.0)) as client:
                for i in range(0, len(pending_hashes), batch_size):
                    chunk_hashes = pending_hashes[i : i + batch_size]
                    requests_payload = [
                        {
                            "model": f"models/{transport.model_name}",
                            "content": {"parts": [{"text": by_hash[h][0][:6000]}]},
                            "taskType": "RETRIEVAL_DOCUMENT",
                            "outputDimensionality": dims,
                        }
                        for h in chunk_hashes
                    ]
                    resp = None
                    for attempt in range(4):
                        total_api_calls += 1
                        resp = client.post(
                            batch_url,
                            headers={"x-goog-api-key": api_key},
                            json={"requests": requests_payload},
                        )
                        if resp.status_code == 429:
                            wait_s, is_daily = _parse_retry_info(resp.text)
                            if is_daily:
                                print(
                                    "STOP: Gemini daily embedding quota reached (progress saved in Supabase).",
                                    file=sys.stderr,
                                    flush=True,
                                )
                                return 42
                            if attempt < 3:
                                print(
                                    f"Retry {attempt + 1}/3 after HTTP 429 (per-minute window); sleeping {wait_s:.0f}s",
                                    flush=True,
                                )
                                time.sleep(wait_s)
                                continue
                        if resp.status_code in {500, 502, 503, 504} and attempt < 3:
                            wait_s = min(30.0, 2.0 ** (attempt + 1))
                            print(
                                f"Retry {attempt + 1}/3 after HTTP {resp.status_code}; sleeping {wait_s:.0f}s",
                                flush=True,
                            )
                            time.sleep(wait_s)
                            continue
                        break
                    if resp is None or resp.status_code >= 400:
                        status_code = resp.status_code if resp is not None else "NO_RESP"
                        err_summary = ""
                        if resp is not None:
                            try:
                                err_summary = str((resp.json().get("error") or {}).get("message") or "")[:240]
                            except Exception:
                                err_summary = resp.text[:160]
                        print(
                            f"ERROR: batchEmbedContents failed (HTTP {status_code}): {err_summary}",
                            file=sys.stderr,
                        )
                        return 5
                    embeddings_list = resp.json().get("embeddings") or []
                    if len(embeddings_list) != len(chunk_hashes):
                        print(
                            f"ERROR: embedding count mismatch ({len(embeddings_list)} != {len(chunk_hashes)}).",
                            file=sys.stderr,
                        )
                        return 6
                    upsert_batch = []
                    for h, emb_obj in zip(chunk_hashes, embeddings_list, strict=True):
                        values = emb_obj.get("values") or []
                        if len(values) != dims:
                            print(
                                f"ERROR: vector dim mismatch ({len(values)} != {dims}).",
                                file=sys.stderr,
                            )
                            return 7
                        vec_lit = "[" + ",".join(f"{float(x):.7f}" for x in values) + "]"
                        for gid in by_hash[h][1]:
                            upsert_batch.append(
                                (gid, transport.model_name, transport.model_version, dims, vec_lit, h)
                            )
                        embedded_unique += 1
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO app.historical_embeddings (
                                historical_grievance_id, model_name, model_version,
                                dimensions, embedding, content_sha256
                            ) VALUES (%s, %s, %s, %s, %s::vector, %s)
                            ON CONFLICT (historical_grievance_id, model_name, model_version)
                            DO UPDATE SET embedding = EXCLUDED.embedding,
                                          dimensions = EXCLUDED.dimensions,
                                          content_sha256 = EXCLUDED.content_sha256
                            """,
                            upsert_batch,
                        )
                    upserted_rows += len(upsert_batch)
                    print(
                        f"Progress: {embedded_unique}/{len(pending_hashes)} unique embedded, {upserted_rows} rows upserted",
                        flush=True,
                    )
                    if i + batch_size < len(pending_hashes) and args.pace_seconds > 0:
                        time.sleep(float(args.pace_seconds))
        else:
            for i in range(0, len(pending_hashes), batch_size):
                chunk_hashes = pending_hashes[i : i + batch_size]
                total_api_calls += 1
                vecs = transport.embed_texts(
                    [by_hash[h][0] for h in chunk_hashes],
                    task_type="RETRIEVAL_DOCUMENT",
                )
                for h, vec in zip(chunk_hashes, vecs, strict=True):
                    vec_lit = "[" + ",".join(f"{float(x):.7f}" for x in vec.values) + "]"
                    for gid in by_hash[h][1]:
                        conn.execute(
                            """
                            INSERT INTO app.historical_embeddings (
                                historical_grievance_id, model_name, model_version,
                                dimensions, embedding, content_sha256
                            ) VALUES (%s, %s, %s, %s, %s::vector, %s)
                            ON CONFLICT (historical_grievance_id, model_name, model_version)
                            DO UPDATE SET embedding = EXCLUDED.embedding,
                                          dimensions = EXCLUDED.dimensions,
                                          content_sha256 = EXCLUDED.content_sha256
                            """,
                            (gid, vec.model_name, vec.model_version, vec.dimensions, vec_lit, h),
                        )
                        upserted_rows += 1
                    embedded_unique += 1

    elapsed_s = round(time.monotonic() - started, 2)
    print(
        json.dumps(
            {
                "status": "DONE",
                "embedded_unique_texts": embedded_unique,
                "skipped_unchanged_unique_texts": skipped_hashes,
                "upserted_rows": upserted_rows,
                "total_api_calls": total_api_calls,
                "elapsed_seconds": elapsed_s,
                "estimated_api_cost_usd": est_cost_usd,
                "budget_cap_usd": args.max_budget_usd,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
