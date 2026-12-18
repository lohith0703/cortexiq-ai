
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.embedding_service import generate_embedding
from app.keyword_search import keyword_search
from app.models import Document, DocumentChunk


MIN_SEMANTIC_SIMILARITY = 0.35


def hybrid_search(
    db: Session,
    query: str,
    user_id: str,
    limit: int = 5,
    semantic_weight: float = 0.7,
) -> list[dict]:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A valid user_id is required.")

    if not isinstance(query, str) or not query.strip():
        raise ValueError("Search query cannot be empty.")

    if not 1 <= limit <= 20:
        raise ValueError("Limit must be between 1 and 20.")

    if not 0 <= semantic_weight <= 1:
        raise ValueError(
            "semantic_weight must be between 0 and 1."
        )

    candidate_limit = max(20, limit * 4)
    scores = {}
    metadata = {}
    similarities = {}
    rrf_k = 60

    if semantic_weight > 0:
        query_embedding = generate_embedding(query)

        distance = DocumentChunk.embedding.cosine_distance(
            query_embedding
        )
        similarity = 1.0 - distance

        statement = (
            select(
                DocumentChunk,
                Document.filename,
                similarity.label("similarity"),
            )
            .join(Document)
            .where(
                Document.owner_id == user_id,
                DocumentChunk.embedding.is_not(None),
                similarity >= MIN_SEMANTIC_SIMILARITY,
            )
            .order_by(
                distance.asc(),
                DocumentChunk.id.asc(),
            )
            .limit(candidate_limit)
        )

        rows = db.execute(statement).all()

        for rank, (chunk, filename, score) in enumerate(
            rows, start=1
        ):
            chunk_id = chunk.id

            scores[chunk_id] = (
                semantic_weight / (rrf_k + rank)
            )

            metadata[chunk_id] = {
                "chunk_id": chunk_id,
                "document_id": chunk.document_id,
                "filename": filename,
                "chunk_index": chunk.chunk_index,
                "text": chunk.text,
            }

            similarities[chunk_id] = float(score)

    keyword_weight = 1.0 - semantic_weight

    if keyword_weight > 0:
        keyword_results = keyword_search(
            db,
            query,
            user_id,
            limit=candidate_limit,
        )

        for rank, result in enumerate(
            keyword_results, start=1
        ):
            chunk_id = result["chunk_id"]

            scores[chunk_id] = (
                scores.get(chunk_id, 0.0)
                + keyword_weight / (rrf_k + rank)
            )

            metadata[chunk_id] = {
                "chunk_id": chunk_id,
                "document_id": result["document_id"],
                "filename": result["filename"],
                "chunk_index": result["chunk_index"],
                "text": result["text"],
            }

    ranked_ids = sorted(
        scores,
        key=lambda chunk_id: (
            -scores[chunk_id],
            chunk_id,
        ),
    )[:limit]

    return [
        {
            **metadata[chunk_id],
            "rrf_score": round(scores[chunk_id], 6),
            "semantic_similarity": (
                round(similarities[chunk_id], 4)
                if chunk_id in similarities
                else None
            ),
        }
        for chunk_id in ranked_ids
    ]
