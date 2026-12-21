# CortexIQ — Local benchmark report

## Environment and scope

December 2026; Apple Silicon MacBook Air, Python 3.14, local PostgreSQL 16 with pgvector, CPU ONNX embedding and reranking models, Ollama Qwen2.5 3B. The isolated `cortexiq_benchmark` database was used. No additional paid services were used. Measurements are sequential local runs, not cloud service SLAs.

## Retrieval

The pilot used 100 generated policies and 40 questions. The scale run used 1,000 generated policies, 30 legacy synthetic distractor documents, 2,180 chunks and 200 held-out questions from policy IDs outside the pilot. Question templates are shared across splits.

| Method | Pilot original Recall@5 | Held-out Recall@5 | Held-out MRR@5 | Held-out NDCG@5 | Held-out p95 (ms) |
|---|---:|---:|---:|---:|---:|
| Keyword | 0% | 100% | 0.8625 | 0.8985 | 161.44 |
| Dense | 35% | 3.5% | 0.0258 | 0.0282 | 12.54 |
| Hybrid | 35% | 100% | 0.6875 | 0.7654 | 180.88 |
| Reranked | 45% | 100% | 0.8667 | 0.9015 | 376.05 |

Original pilot strict AND keyword matching was replaced with weighted lexical overlap using inverse document frequency. Weighted reciprocal rank fusion was calibrated on the pilot; semantic weight 0.1 was selected. Pilot hybrid recall rose from 35% to 100% at that weight. The scale run is a different split, not a paired baseline comparison. Keyword retrieval scans user-owned chunks and is not BM25. Reranking improves ordering over hybrid alone in this scale run; lexical-only remains competitive.

## Answer reliability

The local single-identifier path filters candidates by identifier, asks Ollama to select a numbered evidence sentence, and returns the selected source sentence with its citation. The general generation path checks citation references and retries invalid references before abstaining. Reference validity is not factual correctness.

The five-question smoke test improved from 1/3 correct answers and 0/2 correct abstentions to 3/3 and 2/2. The final run used 50 answerable and 20 nonexistent-policy questions, including the smoke questions.

| Outcome | Count |
|---|---:|
| Correct answer | 44 |
| Irrelevant selected sentence | 4 |
| Incorrect abstention | 2 |
| Correct abstention | 20 |

Answer accuracy: 88%. Overall task success: 91.43%. Expected evidence chunk citation: 96% (48/50). Relevant correct answers among non-abstaining responses: 91.67% (44/48). The automated evidence check does not validate sentence relevance. The four irrelevant responses constitute 5.71% of all questions (8.33% of returned answers); the broader 5% unsupported-answer target and 95% relevant-citation target were not achieved. All 20 nonexistent-policy questions were correctly rejected, but these use a single negative template.

Failures: OPS-0636 and OPS-0367 abstained incorrectly; OPS-0103, OPS-0742, OPS-0701 and OPS-0536 returned an unrelated archive-access sentence.

## Regression

111 backend tests passed in 4.81 seconds; 12 targeted isolation tests passed in 0.44 seconds. Six dependency warnings concern SWIG and TorchScript/Python 3.14. These tests are not an independent security audit.

## Reproduction

Use an existing local Docker PostgreSQL instance and installed local ONNX model artifacts and Ollama model. Never use a production database for these commands.

```bash
docker compose up -d
export DATABASE_URL="postgresql+psycopg://cortexiq:$(docker exec cortexiq-postgres printenv POSTGRES_PASSWORD)@127.0.0.1:5433/cortexiq_benchmark"
export LLM_PROVIDER=ollama
export OLLAMA_URL=http://127.0.0.1:11434
export OLLAMA_MODEL=qwen2.5:3b
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
```

The database must already exist and contain the indexed benchmark corpus. The original run used `create_tables.py`, `app.benchmarks.generate_evaluation_corpus` and `app.benchmarks.ingest_corpus`; consult their `--help` for arguments. The exact original distractor corpus and held-out questions are needed for identical reproduction. Generated documents are not necessarily included in version control. Use new output filenames to avoid overwriting historical results.

```bash
python -m app.benchmarks.evaluate_retrieval \
  --questions benchmark_data/evaluation_1000/heldout_questions.json \
  --output benchmark_data/results/reproduced_retrieval.json \
  --candidates 10 --semantic-weight 0.1

python -m app.benchmarks.evaluate_answers \
  --answerable 50 --unanswerable 20 \
  --output benchmark_data/results/reproduced_answers.json

python -m pytest tests/ -q --tb=short
```

Raw reports are in `benchmark_data/results/`. Answer evaluation uses a benchmark-only override of semantic weight 0.1 and top-k 5; default application settings differ. No claim of equivalent cloud performance, general factual accuracy, or production readiness is made.
