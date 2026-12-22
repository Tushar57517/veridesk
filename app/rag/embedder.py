from functools import lru_cache
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
from app.config import settings


@lru_cache(maxsize=1)
def get_embedder() -> TextEmbedding:
    return TextEmbedding(
        model_name="BAAI/bge-small-en-v1.5",
        cache_dir=settings.fastembed_cache_path,
    )


@lru_cache(maxsize=1)
def get_reranker() -> TextCrossEncoder:
    return TextCrossEncoder(
        model_name="Xenova/ms-marco-MiniLM-L-6-v2",
        cache_dir=settings.fastembed_cache_path,
    )