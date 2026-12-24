import math
from app.config import settings
from app.db.connection import get_conn
from app.rag.embedder import get_embedder, get_reranker


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def retrieve_hybrid(query: str, top_k: int = 4) -> list[dict]:
    embedder = get_embedder()
    q_vec = list(embedder.embed([query]))[0].tolist()

    with get_conn() as conn:
        dense_rows = conn.execute(
            """
            SELECT c.chunk_id, c.doc_id, d.filename AS source_doc, c.section_path, c.content
            FROM kb_chunks c
            JOIN kb_documents d ON d.doc_id = c.doc_id
            ORDER BY c.embedding <=> %s::vector
            LIMIT 20
            """,
            (q_vec,),
        ).fetchall()

        sparse_rows = conn.execute(
            """
            SELECT c.chunk_id, c.doc_id, d.filename AS source_doc, c.section_path, c.content
            FROM kb_chunks c
            JOIN kb_documents d ON d.doc_id = c.doc_id
            WHERE c.search_tsv @@ plainto_tsquery('english', %s)
            ORDER BY ts_rank(c.search_tsv, plainto_tsquery('english', %s)) DESC
            LIMIT 20
            """,
            (query, query),
        ).fetchall()

    # Reciprocal Rank Fusion (RRF)
    rrf_k = 60
    scores: dict[str, float] = {}
    items: dict[str, dict] = {}
    for rows in (dense_rows, sparse_rows):
        for rank, row in enumerate(rows, start=1):
            cid = row["chunk_id"]
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)
            items[cid] = row

    if not items:
        return []

    fused_ids = sorted(scores, key=lambda cid: scores[cid], reverse=True)[:15]
    candidates = [items[cid] for cid in fused_ids]

    reranker = get_reranker()
    rerank_scores = list(reranker.rerank(query=query, documents=[c["content"] for c in candidates]))

    ranked = sorted(
        zip(candidates, rerank_scores),
        key=lambda pair: float(pair[1]),
        reverse=True,
    )

    results = []
    for doc, score in ranked[:top_k]:
        raw_logit = float(score)
        prob = _sigmoid(raw_logit)
        if prob >= settings.rag_confidence_threshold:
            results.append({
                **doc,
                "score": round(prob, 4),
                "raw_logit": round(raw_logit, 4),
            })
    return results