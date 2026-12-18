
import argparse
import json
import math
import time
from pathlib import Path
from statistics import mean

import numpy as np
from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Document, DocumentChunk, User
from app.search_service import semantic_search
from app.keyword_search import keyword_search
from app.hybrid_search import hybrid_search
from app.reranking_service import rerank_results
from app.benchmarks.ingest_corpus import (
    BENCHMARK_EMAIL,
    validate_database,
)


def resolve_relevance(db, user_id, questions):
    rows = db.execute(
        select(
            Document.filename,
            DocumentChunk.id,
            DocumentChunk.chunk_index,
            DocumentChunk.text,
        )
        .join(Document)
        .where(Document.owner_id == user_id)
    ).all()

    chunks = {}

    for filename, chunk_id, index, text in rows:
        key = (filename, index)

        if key in chunks:
            raise ValueError(f"Duplicate chunk: {key}")

        chunks[key] = (chunk_id, text)

    labels = {}

    for item in questions:
        relevant = set()

        for index in item["relevant_chunk_indexes"]:
            key = (item["filename"], index)

            if key not in chunks:
                raise ValueError(f"Missing evidence chunk: {key}")

            chunk_id, text = chunks[key]

            if item["evidence"] not in text:
                raise ValueError(f"Evidence mismatch: {key}")

            relevant.add(chunk_id)

        if not relevant:
            raise ValueError(f"No relevance labels: {item['id']}")

        labels[item["id"]] = relevant

    return labels, len(chunks)


def calculate_metrics(results, relevant):
    k = 5

    ranked_ids = [
        result["chunk_id"] for result in results[:k]
    ]

    if len(ranked_ids) != len(set(ranked_ids)):
        raise ValueError("Duplicate retrieval results.")

    hits = [
        int(chunk_id in relevant)
        for chunk_id in ranked_ids
    ]

    dcg = sum(
        hit / math.log2(rank + 2)
        for rank, hit in enumerate(hits)
    )

    ideal_dcg = sum(
        1 / math.log2(rank + 2)
        for rank in range(min(k, len(relevant)))
    )

    reciprocal_rank = next(
        (
            1 / rank
            for rank, hit in enumerate(hits, start=1)
            if hit
        ),
        0.0,
    )

    return {
        "precision_at_5": sum(hits) / k,
        "recall_at_5": sum(hits) / len(relevant),
        "mrr_at_5": reciprocal_rank,
        "ndcg_at_5": dcg / ideal_dcg,
        "hit_rate_at_5": float(any(hits)),
    }


def evaluate_method(search, questions, labels):
    records = []

    for item in questions:
        started = time.perf_counter()
        results = search(item["question"])
        elapsed = (time.perf_counter() - started) * 1000

        metrics = calculate_metrics(
            results,
            labels[item["id"]],
        )

        records.append({
            "question_id": item["id"],
            "category": item["category"],
            "type": item["type"],
            "latency_ms": elapsed,
            "retrieved_count": len(results),
            "retrieved_chunk_ids": [
                result["chunk_id"] for result in results
            ],
            "relevant_chunk_ids": sorted(labels[item["id"]]),
            **metrics,
        })

    metric_names = [
        "precision_at_5",
        "recall_at_5",
        "mrr_at_5",
        "ndcg_at_5",
        "hit_rate_at_5",
    ]

    summary = {
        name: round(mean(row[name] for row in records), 4)
        for name in metric_names
    }

    latencies = [row["latency_ms"] for row in records]

    summary.update({
        "p50_ms": round(float(np.percentile(latencies, 50)), 2),
        "p95_ms": round(float(np.percentile(latencies, 95)), 2),
        "mean_ms": round(mean(latencies), 2),
        "empty_results": sum(
            row["retrieved_count"] == 0 for row in records
        ),
    })

    return {
        "summary": summary,
        "questions": records,
    }


def run_benchmark(
    questions_path,
    output_path,
    candidate_limit,
    semantic_weight,
):
    validate_database()

    questions = json.loads(
        questions_path.read_text(encoding="utf-8")
    )

    if not questions:
        raise ValueError("Question dataset is empty.")

    if len({item["id"] for item in questions}) != len(questions):
        raise ValueError("Duplicate question IDs.")

    if output_path.exists():
        raise FileExistsError(
            f"Benchmark result already exists: {output_path}"
        )

    with SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == BENCHMARK_EMAIL)
        )

        if user is None:
            raise RuntimeError("Benchmark owner not found.")

        user_id = user.id

        labels, chunk_count = resolve_relevance(
            db, user_id, questions
        )

        document_count = db.scalar(
            select(func.count(Document.id))
            .where(Document.owner_id == user_id)
        )

        def semantic(query):
            return semantic_search(
                db, query, user_id, limit=5
            )

        def keyword(query):
            return keyword_search(
                db, query, user_id, limit=5
            )

        def hybrid(query):
            return hybrid_search(
                db,
                query,
                user_id,
                limit=candidate_limit,
                semantic_weight=semantic_weight,
            )[:5]

        def hybrid_reranked(query):
            candidates = hybrid_search(
                db,
                query,
                user_id,
                limit=candidate_limit,
                semantic_weight=semantic_weight,
            )

            return rerank_results(
                query, candidates, top_k=5
            )

        methods = {
            "keyword": keyword,
            "semantic": semantic,
            "hybrid": hybrid,
            "hybrid_reranked": hybrid_reranked,
        }

        print(f"Documents: {document_count}")
        print(f"Chunks: {chunk_count}")
        print(f"Questions: {len(questions)}")
        print(f"Hybrid candidate limit: {candidate_limit}")
        print(f"Semantic weight: {semantic_weight}")
        print("Evidence verification: PASS")

        for search in methods.values():
            search("Operational policy and service availability")

        results = {}

        for name, search in methods.items():
            print(f"\nEvaluating {name}...")

            results[name] = evaluate_method(
                search, questions, labels
            )

            for metric, value in results[name]["summary"].items():
                print(f"{metric}: {value}")

        report = {
            "documents": document_count,
            "chunks": chunk_count,
            "question_count": len(questions),
            "top_k": 5,
            "hybrid_candidate_limit": candidate_limit,
            "semantic_weight": semantic_weight,
            "keyword_strategy": "weighted_lexical",
            "dataset": str(questions_path),
            "methods": results,
        }

    output_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    print(f"\nResults saved: {output_path}")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--questions", type=Path, required=True
    )

    parser.add_argument(
        "--output", type=Path, required=True
    )

    parser.add_argument(
        "--candidates",
        type=int,
        choices=range(5, 21),
        default=10,
    )

    parser.add_argument(
        "--semantic-weight",
        type=float,
        default=0.7,
    )

    args = parser.parse_args()

    if not 0 <= args.semantic_weight <= 1:
        parser.error("Semantic weight must be between 0 and 1.")

    run_benchmark(
        args.questions,
        args.output,
        args.candidates,
        args.semantic_weight,
    )


if __name__ == "__main__":
    main()
