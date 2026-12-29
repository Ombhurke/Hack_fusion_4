"""Dry-run-first multilingual retrieval evaluation & vector-index planning tool.

NEVER invokes paid embedding APIs unless BOTH `--live` AND `--approve-budget` are supplied.
Reports exact eligible corpus deduplication stats (`673 / 577 / 435 / 391 / 238`),
recall@k, MRR, and wrong-department / unrelated abstention rates honestly.

Usage:
    python scripts/eval_historical_retrieval.py --dry-run
    python scripts/eval_historical_retrieval.py --index-file data/generated/historical_embeddings.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.features.department_ai.historical_case_retrieval import (
    DEFAULT_MIN_LEXICAL_SCORE,
    DEFAULT_MIN_VECTOR_SIMILARITY,
    build_historical_embedding_index,
    load_historical_embedding_index,
    retrieve_historical_with_abstention,
)

# Balanced multilingual eval probes (unseen paraphrases, wrong-dept, unrelated).
EVAL_PROBES: tuple[dict[str, object], ...] = (
    {"id": "en-water", "query": "low water pressure and irregular supply", "dept": "D002", "expected_cat": "C004", "expect_abstain": False},
    {"id": "mr-water", "query": "पाणी पुरवठा अनियमित आणि कमी दाब", "dept": "D002", "expected_cat": "C004", "expect_abstain": False},
    {"id": "hi-water", "query": "पानी आपूर्ति अनियमित और कम दबाव", "dept": "D002", "expected_cat": "C004", "expect_abstain": False},
    {"id": "en-light", "query": "streetlight not working near bus stand", "dept": "D005", "expected_cat": "C009", "expect_abstain": False},
    {"id": "en-waste", "query": "garbage collection missed for days", "dept": "D003", "expected_cat": "C006", "expect_abstain": False},
    {"id": "en-wrong-dept", "query": "broken streetlight at market", "dept": "D002", "expected_cat": None, "expect_abstain": True},
    {"id": "hi-unrelated", "query": "मुझे दो हेडफोन और बर्गर खरीदना है", "dept": "D002", "expected_cat": None, "expect_abstain": True},
    {"id": "en-sensitive-blocked", "query": "exposed live wire hazard near school", "dept": "D005", "expected_cat": None, "expect_abstain": True},
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate historical retrieval (dry-run by default).")
    parser.add_argument("--dry-run", action="store_true", help="Plan corpus stats without paid calls.")
    parser.add_argument("--index-file", type=Path, default=None, help="Optional prebuilt vector JSON.")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--live", action="store_true", help="Use configured embedding transport.")
    parser.add_argument(
        "--approve-budget",
        action="store_true",
        help="Explicit approval latch required together with --live for any paid embedding call.",
    )
    args = parser.parse_args(argv)

    if args.live and not args.approve_budget:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "Paid embedding calls blocked: pass --approve-budget with --live.",
                },
                indent=2,
            )
        )
        return 2

    plan = build_historical_embedding_index(dry_run=True, max_records=600)
    index_entries = load_historical_embedding_index(args.index_file) if args.index_file else []

    transport = None
    if args.live and args.approve_budget:
        from app.core.config import get_settings
        from app.features.department_ai.embedding_client import HttpxEmbeddingTransport

        transport = HttpxEmbeddingTransport(get_settings())

    results: list[dict[str, object]] = []
    hits = 0
    mrr_sum = 0.0
    pos_count = 0
    abst_correct = 0
    abst_total = 0

    for probe in EVAL_PROBES:
        res = retrieve_historical_with_abstention(
            query=str(probe["query"]),
            department_id=str(probe["dept"]),
            index_entries=index_entries,
            transport=transport,
            top_k=args.top_k,
            min_vector_similarity=DEFAULT_MIN_VECTOR_SIMILARITY,
            min_lexical_score=DEFAULT_MIN_LEXICAL_SCORE,
            allow_cross_department_for_triage=False,
        )
        expected_cat = probe["expected_cat"]
        expect_abstain = bool(probe["expect_abstain"])
        hit_rank = None
        if expect_abstain:
            abst_total += 1
            if res.abstained:
                abst_correct += 1
        else:
            pos_count += 1
            for idx, r in enumerate(res.references, start=1):
                if r.category_id == expected_cat:
                    hit_rank = idx
                    break
            if hit_rank is not None:
                hits += 1
                mrr_sum += 1.0 / hit_rank
        results.append(
            {
                "id": probe["id"],
                "retrieval_mode": res.retrieval_mode,
                "abstained": res.abstained,
                "hit_rank": hit_rank,
                "refs": [(r.grievance_id, r.category_id, r.score) for r in res.references],
            }
        )

    output = {
        "dry_run": not args.live,
        "vector_index_loaded_entries": len(index_entries),
        "corpus_plan": {
            "total_rows": plan.total_scanned,
            "eligible_non_sensitive": plan.eligible_non_sensitive,
            "unique_eligible_texts_to_embed": plan.unique_eligible_texts,
            "eligible_resolved_closed": plan.eligible_resolved_closed,
            "unique_resolved_texts": plan.unique_resolved_texts,
            "eligible_open_classification_only": plan.eligible_open_classification_only,
            "skipped_sensitive_or_identity_hiding": plan.skipped_sensitive_or_identity_hiding,
        },
        "metrics": {
            f"recall_at_{args.top_k}": round(hits / max(1, pos_count), 3),
            "mrr": round(mrr_sum / max(1, pos_count), 3),
            "abstention_accuracy": round(abst_correct / max(1, abst_total), 3),
        },
        "probes": results,
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
