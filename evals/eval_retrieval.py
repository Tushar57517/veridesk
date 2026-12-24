import json
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.config import settings
from app.rag.retriever import retrieve_hybrid

EVALS_DIR = ROOT_DIR / "evals"
RESULTS_DIR = EVALS_DIR / "results"
QUESTIONS_PATH = EVALS_DIR / "golden_questions.json"


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    idx = (len(sorted_vals) - 1) * (p / 100.0)
    low = int(idx)
    high = min(low + 1, len(sorted_vals) - 1)
    frac = idx - low
    return sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * frac


def recall_at_k(retrieved: list[str], expected: list[str], k: int) -> float:
    if not expected:
        return 1.0
    exp_set = set(expected)
    ret_set = set(retrieved[:k])
    return len(ret_set & exp_set) / len(exp_set)


def hit_at_k(retrieved: list[str], expected: list[str], k: int) -> float:
    if not expected:
        return 1.0
    return 1.0 if set(retrieved[:k]) & set(expected) else 0.0


def reciprocal_rank(retrieved: list[str], expected: list[str]) -> float:
    exp_set = set(expected)
    for rank, item_id in enumerate(retrieved, start=1):
        if item_id in exp_set:
            return 1.0 / rank
    return 0.0


def main():
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # Warm up embedder + reranker so first-query cold start doesn't skew p95 latency
    print("Warming up embedder and cross-encoder reranker...")
    _ = retrieve_hybrid("AES-256 encryption at rest", top_k=1)

    top_k = 8
    records = []
    latencies_ms = []
    by_category: dict[str, list[dict]] = defaultdict(list)

    print(f"Evaluating {len(questions)} questions against retrieve_hybrid(top_k={top_k})...\n")

    for q in questions:
        query = q["question_text"]
        exp_chunks = q["expected_chunk_ids"]
        exp_docs = q["expected_doc_ids"]
        category = q["category"]

        t0 = time.perf_counter()
        results = retrieve_hybrid(query=query, top_k=top_k)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed_ms)

        ret_chunks = [r["chunk_id"] for r in results]
        # Preserve rank order while deduplicating doc_ids
        ret_docs = list(dict.fromkeys(r["doc_id"] for r in results))

        rec = {
            "rfp_id": q["rfp_id"],
            "q_id": q["q_id"],
            "category": category,
            "latency_ms": round(elapsed_ms, 2),
            "returned_count": len(results),
            "chunk_recall_5": recall_at_k(ret_chunks, exp_chunks, 5),
            "chunk_recall_8": recall_at_k(ret_chunks, exp_chunks, 8),
            "chunk_hit_5": hit_at_k(ret_chunks, exp_chunks, 5),
            "chunk_hit_8": hit_at_k(ret_chunks, exp_chunks, 8),
            "chunk_mrr": reciprocal_rank(ret_chunks, exp_chunks),
            "doc_recall_5": recall_at_k(ret_docs, exp_docs, 5),
            "doc_recall_8": recall_at_k(ret_docs, exp_docs, 8),
            "doc_hit_5": hit_at_k(ret_docs, exp_docs, 5),
            "doc_hit_8": hit_at_k(ret_docs, exp_docs, 8),
            "expected_chunk_ids": exp_chunks,
            "retrieved_chunk_ids": ret_chunks,
            "missing_chunk_ids": [c for c in exp_chunks if c not in ret_chunks],
            "top_scores": [r["score"] for r in results],
        }
        records.append(rec)
        by_category[category].append(rec)

    def avg(items: list[dict], key: str) -> float:
        return round(statistics.mean(r[key] for r in items), 4) if items else 0.0

    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_questions": len(records),
        "top_k": top_k,
        "rag_confidence_threshold": settings.rag_confidence_threshold,
        "metrics": {
            "chunk_recall_5": avg(records, "chunk_recall_5"),
            "chunk_recall_8": avg(records, "chunk_recall_8"),
            "chunk_hit_5": avg(records, "chunk_hit_5"),
            "chunk_hit_8": avg(records, "chunk_hit_8"),
            "chunk_mrr": avg(records, "chunk_mrr"),
            "doc_recall_5": avg(records, "doc_recall_5"),
            "doc_recall_8": avg(records, "doc_recall_8"),
            "doc_hit_5": avg(records, "doc_hit_5"),
            "doc_hit_8": avg(records, "doc_hit_8"),
        },
        "latency_ms": {
            "mean": round(statistics.mean(latencies_ms), 2),
            "p50": round(percentile(latencies_ms, 50), 2),
            "p95": round(percentile(latencies_ms, 95), 2),
            "min": round(min(latencies_ms), 2),
            "max": round(max(latencies_ms), 2),
        },
        "by_category": {
            cat: {
                "count": len(items),
                "chunk_recall_5": avg(items, "chunk_recall_5"),
                "chunk_recall_8": avg(items, "chunk_recall_8"),
                "chunk_mrr": avg(items, "chunk_mrr"),
                "doc_recall_8": avg(items, "doc_recall_8"),
            }
            for cat, items in sorted(by_category.items())
        },
        "missed_queries": [
            {
                "rfp_id": r["rfp_id"],
                "q_id": r["q_id"],
                "category": r["category"],
                "chunk_recall_8": round(r["chunk_recall_8"], 3),
                "missing_chunk_ids": r["missing_chunk_ids"],
                "retrieved_chunk_ids": r["retrieved_chunk_ids"],
            }
            for r in records
            if r["chunk_recall_8"] < 1.0
        ],
        "per_question": records,
    }

    out_path = RESULTS_DIR / "retrieval_v1_threshold.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Console Summary
    m = summary["metrics"]
    lat = summary["latency_ms"]
    print("=== RETRIEVAL BASELINE v0 ===")
    print(f"Questions: {summary['total_questions']} | top_k: {top_k} | threshold: {summary['rag_confidence_threshold']}")
    print(f"Chunk  -> Recall@5: {m['chunk_recall_5']:.4f} | Recall@8: {m['chunk_recall_8']:.4f} | Hit@5: {m['chunk_hit_5']:.4f} | Hit@8: {m['chunk_hit_8']:.4f} | MRR: {m['chunk_mrr']:.4f}")
    print(f"Doc    -> Recall@5: {m['doc_recall_5']:.4f} | Recall@8: {m['doc_recall_8']:.4f} | Hit@5: {m['doc_hit_5']:.4f} | Hit@8: {m['doc_hit_8']:.4f}")
    print(f"Latency-> p50: {lat['p50']} ms | p95: {lat['p95']} ms | mean: {lat['mean']} ms (min {lat['min']}, max {lat['max']})")

    print("\n--- By Category ---")
    print(f"{'Category':<12} {'N':>3} {'R@5':>8} {'R@8':>8} {'MRR':>8} {'DocR@8':>8}")
    for cat, stats in summary["by_category"].items():
        print(f"{cat:<12} {stats['count']:>3} {stats['chunk_recall_5']:>8.4f} {stats['chunk_recall_8']:>8.4f} {stats['chunk_mrr']:>8.4f} {stats['doc_recall_8']:>8.4f}")

    missed = summary["missed_queries"]
    print(f"\nMissed / Partial Queries (chunk_recall_8 < 1.0): {len(missed)}/{len(records)}")
    for mq in missed[:10]:
        print(f"  - {mq['rfp_id']} {mq['q_id']} [{mq['category']}] R@8={mq['chunk_recall_8']} | missing={mq['missing_chunk_ids']}")
    if len(missed) > 10:
        print(f"  ... and {len(missed) - 10} more (see {out_path.relative_to(ROOT_DIR)})")

    print(f"\nSaved full report to {out_path.relative_to(ROOT_DIR)}")


if __name__ == "__main__":
    main()