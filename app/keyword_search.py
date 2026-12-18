
import math

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import Document, DocumentChunk


def keyword_search(
    db: Session,
    query: str,
    user_id: str,
    limit: int = 5,
) -> list[dict]:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A valid user_id is required.")

    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty.")

    if not 1 <= limit <= 80:
        raise ValueError("Limit must be between 1 and 80.")

    terms = db.scalar(
        select(
            func.tsvector_to_array(
                func.to_tsvector("english", query)
            )
        )
    )

    if not terms:
        return []

    rows = db.execute(
        text("""
            SELECT
                c.id,
                c.document_id,
                d.filename,
                c.chunk_index,
                c.text,
                tsvector_to_array(
                    to_tsvector('english', c.text)
                ) AS terms
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE d.owner_id = :user_id
        """),
        {"user_id": user_id},
    ).mappings().all()

    if not rows:
        return []

    query_terms = set(terms)
    frequencies = dict.fromkeys(query_terms, 0)
    candidates = []

    for row in rows:
        matched = query_terms.intersection(row["terms"])

        if not matched:
            continue

        for term in matched:
            frequencies[term] += 1

        candidates.append((row, matched))

    weights = {
        term: math.log(
            (len(rows) + 1) / (frequency + 1)
        ) + 1
        for term, frequency in frequencies.items()
    }

    results = []

    for row, matched in candidates:
        score = sum(weights[term] for term in matched)

        results.append({
            "chunk_id": row["id"],
            "document_id": row["document_id"],
            "filename": row["filename"],
            "chunk_index": row["chunk_index"],
            "text": row["text"],
            "keyword_score": score,
        })

    results.sort(
        key=lambda item: (
            -item["keyword_score"],
            item["chunk_id"],
        )
    )

    return results[:limit]
