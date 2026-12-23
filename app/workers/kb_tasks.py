import logging
from pathlib import Path

from celery import shared_task

from app.config import settings
from app.db.connection import get_conn
from app.rag.chunker import chunk_blocks
from app.rag.embedder import get_embedder
from app.utils.docx_parser import parse_docx_blocks

logger = logging.getLogger(__name__)

EMBED_BATCH_SIZE = 32


def _batched(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _set_doc_status(doc_id: str, status: str, error_message: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE kb_documents
            SET status = %s, error_message = %s, updated_at = NOW()
            WHERE doc_id = %s
            """,
            (status, error_message, doc_id),
        )
        conn.commit()


@shared_task(
    name="kb.ingest_document",
    bind=True,
    max_retries=2,
    default_retry_delay=5,
)
def ingest_kb_document(
    self,
    doc_id: str,
    file_path: str,
    filename: str,
    doc_type: str,
    content_hash: str,
    version: int,
) -> dict:
    """Parse, chunk, embed, and atomically index a KB document with model metadata."""
    path = Path(file_path)
    if not path.exists():
        msg = f"Uploaded file not found on disk: {file_path}"
        _set_doc_status(doc_id, "FAILED", msg)
        raise FileNotFoundError(msg)

    try:
        blocks = parse_docx_blocks(path)
        chunks = chunk_blocks(blocks, doc_id, filename, doc_type, version)

        if not chunks:
            msg = "No extractable text chunks found in document."
            _set_doc_status(doc_id, "FAILED", msg)
            return {"status": "FAILED", "doc_id": doc_id, "error": msg}

        embedder = get_embedder()
        rows_to_insert = []
        actual_dim = None

        for batch in _batched(chunks, EMBED_BATCH_SIZE):
            texts = [c["content"] for c in batch]
            vectors = list(embedder.embed(texts))
            for c, vec in zip(batch, vectors):
                vec_list = vec.tolist()
                if actual_dim is None:
                    actual_dim = len(vec_list)
                    if actual_dim != settings.EMBEDDING_DIM:
                        raise ValueError(
                            f"Embedding dim mismatch: model produced {actual_dim}, "
                            f"expected {settings.EMBEDDING_DIM}"
                        )
                rows_to_insert.append(
                    (c["chunk_id"], doc_id, c["section_path"], c["content"], vec_list)
                )

        # Atomic swap inside a single DB transaction
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO kb_documents (
                    doc_id, filename, doc_type, content_hash, version,
                    status, error_message, embedding_model, embedding_dim, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, 'INDEXED', NULL, %s, %s, NOW())
                ON CONFLICT (doc_id) DO UPDATE SET
                    content_hash = EXCLUDED.content_hash,
                    version = EXCLUDED.version,
                    status = 'INDEXED',
                    error_message = NULL,
                    embedding_model = EXCLUDED.embedding_model,
                    embedding_dim = EXCLUDED.embedding_dim,
                    updated_at = NOW()
                """,
                (
                    doc_id,
                    filename,
                    doc_type,
                    content_hash,
                    version,
                    settings.EMBEDDING_MODEL,
                    actual_dim,
                ),
            )
            conn.execute("DELETE FROM kb_chunks WHERE doc_id = %s", (doc_id,))
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO kb_chunks (chunk_id, doc_id, section_path, content, embedding)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    rows_to_insert,
                )
            conn.commit()

        logger.info(
            "Indexed %s (v%s): %d chunks [%s, dim=%d]",
            doc_id,
            version,
            len(rows_to_insert),
            settings.EMBEDDING_MODEL,
            actual_dim,
        )
        return {
            "status": "INDEXED",
            "doc_id": doc_id,
            "version": version,
            "chunks": len(rows_to_insert),
            "embedding_model": settings.EMBEDDING_MODEL,
            "embedding_dim": actual_dim,
        }

    except Exception as exc:
        logger.exception("Failed to index %s", doc_id)
        if self.request.retries >= self.max_retries:
            _set_doc_status(doc_id, "FAILED", str(exc)[:500])
            raise
        raise self.retry(exc=exc)