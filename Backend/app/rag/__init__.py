"""The RAG pipeline: embed -> retrieve -> generate.

Two of the three stages exist. `retriever.py` (pgvector similarity search) is
the missing middle: until it lands, `generate` takes chunks directly, so it can
be exercised with hand-written passages.

Both stages sit behind their own small interfaces -- `BaseEmbedder` and
`BaseGenerator` -- so neither pins the project to a vendor.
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
from .generator import (
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_TEMPERATURE,
    BaseGenerator,
    GeminiGenerator,
    GenerationError,
    GeneratorUnavailable,
    RateLimited,
    build_prompt,
    get_generator,
    reset_generator,
)

# `DEFAULT_MODEL` is the embedder's. The generator's is `generator.DEFAULT_MODEL`
# -- both are re-exported under their own module, not flattened, because two
# constants with the same name and different meanings is how the wrong one gets
# imported.

__all__ = [
    # embed
    "DEFAULT_DIM",
    "DEFAULT_MODEL",
    "BaseEmbedder",
    "DimensionMismatch",
    "EmbeddingError",
    "ModelUnavailable",
    "SentenceTransformerEmbedder",
    "get_embedder",
    "reset_embedder",
    # generate
    "DEFAULT_MAX_OUTPUT_TOKENS",
    "DEFAULT_TEMPERATURE",
    "BaseGenerator",
    "GeminiGenerator",
    "GenerationError",
    "GeneratorUnavailable",
    "RateLimited",
    "build_prompt",
    "get_generator",
    "reset_generator",
]
