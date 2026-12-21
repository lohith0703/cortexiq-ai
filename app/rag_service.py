import re

from sqlalchemy.orm import Session

from app import llm_service
from app.hybrid_search import hybrid_search
from app.llm_service import (
    generate_answer,
    rewrite_followup_question,
)
from app.reranking_service import rerank_results
from app.citation_service import validate_citations


MODEL_NAME = "qwen2.5:3b"

NO_ANSWER = (
    "I could not find that information "
    "in the uploaded documents."
)

IDENTIFIER_PATTERN = re.compile(
    r"\b[A-Z]{2,12}-\d{3,12}\b",
    re.IGNORECASE,
)


def get_identifiers(query):
    return {
        identifier.upper()
        for identifier in IDENTIFIER_PATTERN.findall(query)
    }


def filter_candidates(query, candidates):
    identifiers = get_identifiers(query)

    if len(identifiers) != 1:
        return candidates

    identifier = next(iter(identifiers))

    pattern = re.compile(
        rf"(?<![\w-]){re.escape(identifier)}(?![\w-])",
        re.IGNORECASE,
    )

    return [
        candidate
        for candidate in candidates
        if pattern.search(candidate["text"])
    ]


def build_sources(results):
    return [
        {
            "citation": f"[{index}]",
            "document_id": result["document_id"],
            "filename": result["filename"],
            "chunk_id": result["chunk_id"],
            "text": result["text"],
        }
        for index, result in enumerate(results, start=1)
    ]


def build_context(sources):
    return "\n\n".join(
        f"{source['citation']}\n"
        f"Document: {source['filename']}\n"
        f"Chunk ID: {source['chunk_id']}\n"
        f"Content:\n{source['text']}"
        for source in sources
    )


def empty_response(question):
    return {
        "question": question,
        "answer": NO_ANSWER,
        "sources": [],
        "model": MODEL_NAME,
        "citation_validation": validate_citations(
            NO_ANSWER, []
        ),
        "evidence_verification": None,
    }


def select_evidence(question, sources):
    sentences = []

    for source in sources:
        for sentence in re.split(
            r"(?<=[.!?])\s+", source["text"]
        ):
            sentence = sentence.strip()

            if sentence:
                sentences.append((sentence, source))

    if not sentences:
        return NO_ANSWER

    context = "\n".join(
        f"{index}. {sentence}"
        for index, (sentence, _) in enumerate(
            sentences, start=1
        )
    )

    response = llm_service._ollama_chat(
        [
            {
                "role": "system",
                "content": (
                    "Select the sentence that directly "
                    "answers the question. "
                    "Return only its number. "
                    "Return 0 if no sentence answers "
                    "the question."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Sentences:\n{context}\n\n"
                    f"Question: {question}\n"
                    "Sentence number:"
                ),
            },
        ],
        temperature=0.0,
        num_ctx=4096,
    ).strip()

    if not re.fullmatch(r"[0-9]{1,6}", response):
        return NO_ANSWER

    selected = int(response)

    if not 1 <= selected <= len(sentences):
        return NO_ANSWER

    sentence, source = sentences[selected - 1]

    if sentence not in source["text"]:
        return NO_ANSWER

    return f"{sentence} {source['citation']}"


def generate_cited_answer(question, context, sources):
    answer = generate_answer(
        question=question,
        context=context,
    ).strip()

    validation = validate_citations(answer, sources)

    if answer == NO_ANSWER:
        return answer, validation

    if validation["references_valid"]:
        return answer, validation

    retry_question = (
        f"{question}\n\n"
        "Answer briefly using only the supplied evidence. "
        "Include the supporting citation marker immediately "
        "after the factual statement. "
        "If the evidence does not support the answer, "
        f"respond exactly: {NO_ANSWER}"
    )

    answer = generate_answer(
        question=retry_question,
        context=context,
    ).strip()

    validation = validate_citations(answer, sources)

    if answer != NO_ANSWER and not validation["references_valid"]:
        answer = NO_ANSWER
        validation = validate_citations(answer, sources)

    return answer, validation


def answer_question(
    db: Session,
    question: str,
    user_id: str,
    top_k: int = 3,
    verify_evidence: bool = False,
    conversation_history: list[dict[str, str]] | None = None,
) -> dict:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A valid user_id is required.")

    if not isinstance(question, str) or not question.strip():
        raise ValueError("Question cannot be empty.")

    if not isinstance(top_k, int) or not 1 <= top_k <= 5:
        raise ValueError("top_k must be between 1 and 5.")

    original_question = question.strip()
    retrieval_query = original_question

    if conversation_history:
        retrieval_query = rewrite_followup_question(
            question=original_question,
            history=conversation_history,
        )

    candidates = hybrid_search(
        db=db,
        query=retrieval_query,
        user_id=user_id,
        limit=max(10, top_k),
        semantic_weight=0.7,
    )

    candidates = filter_candidates(
        retrieval_query,
        candidates,
    )

    if not candidates:
        return empty_response(original_question)

    results = rerank_results(
        query=retrieval_query,
        results=candidates,
        top_k=top_k,
    )

    if not results:
        return empty_response(original_question)

    sources = build_sources(results)

    use_extractive_answer = (
        llm_service.LLM_PROVIDER == "ollama"
        and len(get_identifiers(retrieval_query)) == 1
    )

    if use_extractive_answer:
        answer = select_evidence(
            retrieval_query,
            sources,
        )

        citation_validation = validate_citations(
            answer, sources
        )

        if (
            answer != NO_ANSWER
            and not citation_validation["references_valid"]
        ):
            answer = NO_ANSWER
            citation_validation = validate_citations(
                answer, sources
            )
    else:
        answer, citation_validation = generate_cited_answer(
            question=retrieval_query,
            context=build_context(sources),
            sources=sources,
        )

    evidence_verification = None

    if verify_evidence:
        try:
            from app.verification_pipeline import (
                run_verification_pipeline,
            )

            evidence_verification = run_verification_pipeline(
                answer=answer,
                sources=sources,
            )

        except Exception:
            evidence_verification = {
                "verification_type": "experimental_nli",
                "status": "error",
                "error": (
                    "Evidence verification could not "
                    "be completed."
                ),
            }

    return {
        "question": original_question,
        "answer": answer,
        "sources": sources,
        "model": MODEL_NAME,
        "citation_validation": citation_validation,
        "evidence_verification": evidence_verification,
    }