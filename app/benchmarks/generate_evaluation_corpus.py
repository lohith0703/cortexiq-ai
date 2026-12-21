
import argparse
import json
import random
from pathlib import Path

from app.chunking import chunk_text


DEPARTMENTS = [
    "Cloud Infrastructure",
    "Data Engineering",
    "Machine Learning",
    "Applied AI",
    "Security",
    "Platform Engineering",
    "Finance",
    "Customer Operations",
    "Compliance",
    "Product Engineering",
]

SYSTEMS = [
    "Payments API",
    "Analytics Platform",
    "Identity Service",
    "Fraud Detection",
    "Recommendation Engine",
    "Data Warehouse",
    "Document Processing",
    "Customer Portal",
    "Model Registry",
    "Event Processing",
]


def create_document(index):
    rng = random.Random(42 + index)

    policy_id = f"OPS-{index:04d}"
    department = rng.choice(DEPARTMENTS)
    system = rng.choice(SYSTEMS)

    retention = rng.choice([30, 60, 90, 120, 180, 365])
    rate_limit = rng.randrange(100, 5001, 50)
    incident_minutes = rng.randint(5, 30)
    deployment_percent = rng.choice([5, 10, 15, 20, 25])
    backup_hours = rng.choice([4, 6, 8, 12, 24])
    review_days = rng.choice([30, 60, 90])

    facts = {
        "retention": (
            f"Under policy {policy_id}, operational records "
            f"must be retained for {retention} days."
        ),
        "rate_limit": (
            f"Policy {policy_id} permits a maximum of "
            f"{rate_limit} API requests per minute."
        ),
        "incident": (
            f"Policy {policy_id} requires critical incidents "
            f"to be acknowledged within {incident_minutes} minutes."
        ),
        "deployment": (
            f"Under policy {policy_id}, initial deployments "
            f"receive {deployment_percent} percent of production traffic."
        ),
    }

    sections = [
        f"NOVATECH SOLUTIONS - {policy_id}",
        (
            f"Ownership and scope\n"
            f"The {department} department owns the {system}. "
            f"This policy defines operational responsibilities "
            f"for service owners, engineers and incident responders. "
            f"Exceptions require approval from the department lead."
        ),
        (
            f"Data lifecycle\n"
            f"{facts['retention']} "
            f"Expired records are removed through scheduled "
            f"maintenance workflows. Legal holds override normal "
            f"deletion schedules. Access to archived records "
            f"requires an approved business justification."
        ),
        (
            f"Service capacity\n"
            f"{facts['rate_limit']} "
            f"Clients exceeding the configured limit receive "
            f"an HTTP 429 response. Consumers should implement "
            f"exponential backoff and avoid immediate retries. "
            f"Capacity changes require load testing."
        ),
        (
            f"Incident management\n"
            f"{facts['incident']} "
            f"The assigned responder investigates service health, "
            f"documents customer impact and coordinates mitigation. "
            f"Incident reviews identify root causes and corrective "
            f"actions after normal operations resume."
        ),
        (
            f"Release management\n"
            f"{facts['deployment']} "
            f"Engineers monitor error rates and service latency "
            f"before increasing traffic. Failed health checks "
            f"trigger rollback to the previous stable release. "
            f"Release decisions are recorded for audit purposes."
        ),
        (
            f"Backup and recovery\n"
            f"Backups for {policy_id} run every {backup_hours} hours. "
            f"Recovery procedures must be tested before major "
            f"infrastructure changes. Backup failures generate "
            f"alerts for the responsible operations team."
        ),
        (
            f"Security and compliance\n"
            f"Access permissions are reviewed every {review_days} days "
            f"under policy {policy_id}. Service accounts follow "
            f"least privilege principles. Privileged actions "
            f"must be recorded in the audit trail."
        ),
    ]

    questions = [
        {
            "question": (
                f"What is the data retention period "
                f"specified in {policy_id}?"
            ),
            "answer": f"{retention} days",
            "evidence": facts["retention"],
            "category": "retention",
            "type": "direct",
        },
        {
            "question": (
                f"How quickly must an urgent service failure "
                f"be acknowledged under {policy_id}?"
            ),
            "answer": f"{incident_minutes} minutes",
            "evidence": facts["incident"],
            "category": "incident",
            "type": "paraphrased",
        },
        {
            "question": (
                f"What is the maximum number of API calls "
                f"allowed per minute by {policy_id}?"
            ),
            "answer": f"{rate_limit} requests per minute",
            "evidence": facts["rate_limit"],
            "category": "rate_limit",
            "type": "direct",
        },
        {
            "question": (
                f"When rolling out a new release under {policy_id}, "
                f"what share of live traffic receives it initially?"
            ),
            "answer": f"{deployment_percent} percent",
            "evidence": facts["deployment"],
            "category": "deployment",
            "type": "paraphrased",
        },
    ]

    return "\n\n".join(sections), questions


def generate_corpus(document_count, question_count, output_dir):
    if document_count < 1:
        raise ValueError("Document count must be positive.")

    if not 1 <= question_count <= document_count * 4:
        raise ValueError("Invalid question count.")

    documents_dir = output_dir / "documents"
    documents_dir.mkdir(parents=True, exist_ok=True)

    manifest = []
    candidates = []
    total_chunks = 0

    for index in range(1, document_count + 1):
        content, questions = create_document(index)

        filename = f"evaluation_policy_{index:04d}.txt"
        path = documents_dir / filename

        if path.exists() and path.read_text(encoding="utf-8") != content:
            raise RuntimeError(f"Existing document differs: {filename}")

        path.write_text(content, encoding="utf-8")

        chunks = chunk_text(content)
        total_chunks += len(chunks)

        manifest.append({
            "filename": filename,
            "word_count": len(content.split()),
            "expected_chunks": len(chunks),
        })

        for question in questions:
            relevant_chunks = [
                chunk.index
                for chunk in chunks
                if question["evidence"] in chunk.text
            ]

            if not relevant_chunks:
                raise RuntimeError(
                    f"Evidence crosses chunk boundaries: {filename}"
                )

            candidates.append({
                **question,
                "filename": filename,
                "relevant_chunk_indexes": relevant_chunks,
            })

    expected_files = {item["filename"] for item in manifest}
    actual_files = {path.name for path in documents_dir.glob("*.txt")}

    if actual_files != expected_files:
        raise RuntimeError("Output directory contains unexpected documents.")

    questions = random.Random(42).sample(candidates, question_count)

    for index, question in enumerate(questions, start=1):
        question["id"] = f"Q{index:04d}"

    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )

    (output_dir / "questions.json").write_text(
        json.dumps(questions, indent=2),
        encoding="utf-8",
    )

    print(f"Documents: {document_count}")
    print(f"Estimated chunks: {total_chunks}")
    print(f"Evaluation questions: {len(questions)}")
    print(f"Evidence validation: PASS")
    print(f"Output: {output_dir.resolve()}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--documents", type=int, default=100)
    parser.add_argument("--questions", type=int, default=40)
    parser.add_argument("--output-dir", type=Path, required=True)

    args = parser.parse_args()

    generate_corpus(
        args.documents,
        args.questions,
        args.output_dir,
    )


if __name__ == "__main__":
    main()
