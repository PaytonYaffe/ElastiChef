"""The RAG pipeline: embed -> retrieve -> generate.

  * embedder.py    - turns text into vectors
  * ingredients.py - finds ingredients in the question ("chicken but no garlic")
  * retriever.py   - finds passages (recipes + USDA nutrition)
  * generator.py   - Gemini writes the answer from those passages
  * pipeline.py    - `answer()` runs them all

indexer.py and ingredients.py also run as commands (`python -m app.rag.indexer`,
`python -m app.rag.ingredients --build`), so they aren't imported here.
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

# Note: DEFAULT_MODEL here is the embedder's model.
# The generator's model is generator.DEFAULT_MODEL.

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
