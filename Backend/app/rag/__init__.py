"""The RAG pipeline: embed -> retrieve -> generate.

All three stages exist, and `answer()` in `pipeline.py` runs them end to end.
Retrieval draws on two sources: recipes by pgvector similarity search, and
nutrition facts from the USDA FoodData Central API.

Each stage sits behind its own small interface -- `BaseEmbedder`,
`BaseRetriever` and `BaseGenerator` -- so none pins the project to a vendor.

`indexer.py` (fills `recipe_embeddings`) is not re-exported: it is run as
`python -m app.rag.indexer`, and importing it here would load it twice.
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
from .retriever import (
    BaseRetriever,
    CompositeRetriever,
    PgVectorRecipeRetriever,
    RetrievalError,
    RetrievedChunk,
    UsdaNutritionRetriever,
    get_retriever,
    recipe_to_passage,
    reset_retriever,
)
from .pipeline import Answer, answer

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
    # retrieve
    "BaseRetriever",
    "CompositeRetriever",
    "PgVectorRecipeRetriever",
    "RetrievalError",
    "RetrievedChunk",
    "UsdaNutritionRetriever",
    "get_retriever",
    "recipe_to_passage",
    "reset_retriever",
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
    # end to end
    "Answer",
    "answer",
]
