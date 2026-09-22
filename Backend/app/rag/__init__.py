"""The RAG pipeline: embed -> retrieve -> generate.

Only the embedder exists so far. `retriever.py` (pgvector similarity search)
and `generator.py` (prompt assembly + LLM call) are the next two pieces and
should land behind their own small interfaces, the way `BaseEmbedder` is set
up here, so neither one pins the project to a vendor.
"""

from .embedder import (
    DEFAULT_DIM,
    DEFAULT_MODEL,
    BaseEmbedder,
    DimensionMismatch,
    EmbeddingError,
    ModelUnavailable,
    SentenceTransformerEmbedder,
    get_embedder,
    reset_embedder,
)

__all__ = [
    "DEFAULT_DIM",
    "DEFAULT_MODEL",
    "BaseEmbedder",
    "DimensionMismatch",
    "EmbeddingError",
    "ModelUnavailable",
    "SentenceTransformerEmbedder",
    "get_embedder",
    "reset_embedder",
]
