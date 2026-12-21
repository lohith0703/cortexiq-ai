
import argparse
import time
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select

from app.database import SessionLocal, engine
from app.document_service import extract_text
from app.indexing_service import index_document
from app.models import Document, DocumentChunk, User


BENCHMARK_EMAIL = "benchmark@cortexiq.invalid"


def validate_database():
    url = engine.url

    if (
        url.host != "127.0.0.1"
        or url.port != 5433
        or url.database != "cortexiq_benchmark"
    ):
        raise RuntimeError("Benchmark requires the isolated local database.")


def ingest_corpus(directory: Path):
    validate_database()

    files = sorted(directory.glob("*.txt"))

    if not files:
        raise ValueError(f"No text documents found in {directory}")

    started = time.perf_counter()

    with SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.email == BENCHMARK_EMAIL)
        )

        if user is None:
            user = User(
                id=str(uuid4()),
                email=BENCHMARK_EMAIL,
                password_hash="disabled-benchmark-account",
            )
            db.add(user)
            db.commit()

        existing = {
            document.filename: document
            for document in db.scalars(
                select(Document).where(Document.owner_id == user.id)
            )
        }

        processed = 0
        skipped = 0

        for path in files:
            content = path.read_bytes()
            extracted = extract_text(path.name, content)

            document = existing.get(path.name)

            if document is not None:
                chunk_count = db.scalar(
                    select(func.count(DocumentChunk.id)).where(
                        DocumentChunk.document_id == document.id
                    )
                )

                if document.extracted_text != extracted:
                    raise RuntimeError(
                        f"Existing document has changed: {path.name}"
                    )

                if chunk_count:
                    skipped += 1
                    continue
            else:
                document = Document(
                    owner_id=user.id,
                    filename=path.name,
                    file_type="txt",
                    size_bytes=len(content),
                    word_count=len(extracted.split()),
                    extracted_text=extracted,
                    status="processed",
                )

                db.add(document)
                db.flush()

            result = index_document(db, document.id)
            processed += 1

            print(
                f"[{processed + skipped}/{len(files)}] "
                f"{path.name}: {result['indexed_chunks']} chunks"
            )

        document_count = db.scalar(
            select(func.count(Document.id)).where(
                Document.owner_id == user.id
            )
        )

        chunk_count = db.scalar(
            select(func.count(DocumentChunk.id))
            .join(Document)
            .where(Document.owner_id == user.id)
        )

        elapsed = time.perf_counter() - started

        print("\nCorpus summary")
        print(f"Owner ID: {user.id}")
        print(f"Documents: {document_count}")
        print(f"Indexed chunks: {chunk_count}")
        print(f"Processed: {processed}")
        print(f"Skipped: {skipped}")
        print(f"Elapsed: {elapsed:.2f} seconds")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path("benchmark_data/documents"),
    )

    args = parser.parse_args()
    ingest_corpus(args.directory)


if __name__ == "__main__":
    main()
