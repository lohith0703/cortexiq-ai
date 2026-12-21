import argparse
import json
import random
import re
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from sqlalchemy import select

from app import llm_service
from app.database import SessionLocal, engine
from app.hybrid_search import hybrid_search
from app.models import User
from app.rag_service import NO_ANSWER, answer_question

BENCHMARK_EMAIL = "benchmark@cortexiq.invalid"
QUESTIONS_PATH = Path(
    "benchmark_data/evaluation_1000/heldout_questions.json"
)


def validate_environment():
    url = engine.url

    if (
        url.host != "127.0.0.1"
        or url.port != 5433
        or url.database != "cortexiq_benchmark"
    ):
        raise RuntimeError("Benchmark database required.")

    if (
        llm_service.LLM_PROVIDER != "ollama"
        or llm_service.OLLAMA_URL != "http://127.0.0.1:11434"
        or llm_service.OLLAMA_MODEL != "qwen2.5:3b"
    ):
        raise RuntimeError("Local Ollama configuration required.")


def load_questions(answerable, unanswerable):
    questions = json.loads(
        QUESTIONS_PATH.read_text(encoding="utf-8")
    )

    selected = random.Random(2026).sample(
        questions, answerable
    )

    cases = [
        {**question, "answerable": True}
        for question in selected
    ]

    for index in range(1, unanswerable + 1):
        policy = f"OPS-{9000 + index:04d}"

        cases.append({
            "id": f"UNKNOWN-{index:04d}",
            "question": (
                f"What is the data retention period "
                f"specified in {policy}?"
            ),
            "answer": NO_ANSWER,
            "answerable": False,
        })

    return cases


def calibrated_search(*args, **kwargs):
    kwargs["semantic_weight"] = 0.1
    return hybrid_search(*args, **kwargs)


def evaluate_question(db, user_id, case):
    started = perf_counter()

    with patch(
        "app.rag_service.hybrid_search",
        side_effect=calibrated_search,
    ):
        response = answer_question(
            db=db,
            question=case["question"],
            user_id=user_id,
            top_k=5,
            verify_evidence=False,
        )

    elapsed = (perf_counter() - started) * 1000

    answer = response["answer"]
    sources = response["sources"]
    validation = response["citation_validation"]

    refused = answer.strip() == NO_ANSWER

    cited_markers = {
        f"[{number}]"
        for number in re.findall(r"\[(\d+)\]", answer)
    }

    cited_sources = [
        source
        for source in sources
        if source["citation"] in cited_markers
    ]

    evidence_cited = False

    if case["answerable"]:
        evidence_cited = any(
            source["filename"] == case["filename"]
            and case["evidence"] in source["text"]
            for source in cited_sources
        )

    return {
        "id": case["id"],
        "question": case["question"],
        "answerable": case["answerable"],
        "expected_answer": case["answer"],
        "generated_answer": answer,
        "expected_evidence": case.get("evidence"),
        "refused": refused,
        "references_valid": validation["references_valid"],
        "expected_evidence_cited": evidence_cited,
        "cited_sources": cited_sources,
        "retrieved_sources": sources,
        "latency_ms": round(elapsed, 2),
        "manual_review": None,
    }


def run_evaluation(answerable, unanswerable, output):
    validate_environment()

    if output.exists():
        raise FileExistsError(output)

    cases = load_questions(answerable, unanswerable)
    results = []

    output.parent.mkdir(parents=True, exist_ok=True)

    with SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == BENCHMARK_EMAIL)
        )

        if user is None:
            raise RuntimeError("Benchmark user not found.")

        for index, case in enumerate(cases, start=1):
            result = evaluate_question(db, user.id, case)
            results.append(result)

            print(
                f"\n[{index}/{len(cases)}] {result['id']}",
                flush=True,
            )
            print("Question:", result["question"])
            print("Expected:", result["expected_answer"])
            print("Generated:", result["generated_answer"])
            print("Valid references:", result["references_valid"])
            print(
                "Expected evidence cited:",
                result["expected_evidence_cited"],
            )
            print("Refused:", result["refused"])
            print("Latency:", result["latency_ms"], "ms")

            output.write_text(
                json.dumps({
                    "model": llm_service.OLLAMA_MODEL,
                    "semantic_weight": 0.1,
                    "top_k": 5,
                    "planned_questions": len(cases),
                    "completed_questions": len(results),
                    "results": results,
                }, indent=2),
                encoding="utf-8",
            )

    positive = [
        result for result in results
        if result["answerable"]
    ]

    negative = [
        result for result in results
        if not result["answerable"]
    ]

    print("\nEvaluation summary")
    print("Completed:", len(results))

    print(
        "Expected evidence cited:",
        sum(r["expected_evidence_cited"] for r in positive),
        "/",
        len(positive),
    )

    print(
        "Answerable questions refused:",
        sum(r["refused"] for r in positive),
        "/",
        len(positive),
    )

    print(
        "Unanswerable questions refused:",
        sum(r["refused"] for r in negative),
        "/",
        len(negative),
    )

    print("Manual answer review: pending")
    print("Results saved:", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--answerable", type=int, default=3
    )
    parser.add_argument(
        "--unanswerable", type=int, default=2
    )
    parser.add_argument(
        "--output", type=Path, required=True
    )

    args = parser.parse_args()

    if not 1 <= args.answerable <= 200:
        parser.error("Answerable count must be between 1 and 200.")

    if not 1 <= args.unanswerable <= 100:
        parser.error("Unanswerable count must be between 1 and 100.")

    run_evaluation(
        args.answerable,
        args.unanswerable,
        args.output,
    )