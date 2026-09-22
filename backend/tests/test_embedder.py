"""Embedder tests, run against hand-written chunks.

No database and no ingested data: the point is that the embedder can be proven
correct today, while the real corpus is still being built. The chunks below are
written to look like what chunking will eventually produce -- a short prose
line per food or recipe -- so the semantic tests exercise realistic text.

The model weights download on first run, so every test here skips cleanly when
the model can't be loaded rather than failing a CI job that has no network.
"""

from __future__ import annotations

import math

import pytest

from app.rag.embedder import (
    DEFAULT_DIM,
    DimensionMismatch,
    ModelUnavailable,
    SentenceTransformerEmbedder,
)

pytestmark = pytest.mark.slow


FOOD_CHICKEN = "Chicken breast, roasted, skinless: 165 calories and 31 g protein per 100 g."
FOOD_SALMON = "Atlantic salmon, cooked: 206 calories, 22 g protein and 12 g fat per 100 g."
FOOD_SPINACH = "Spinach, raw: 23 calories, 2.9 g protein and 2.2 g fiber per 100 g."
RECIPE_CAKE = "Chocolate fudge cake: flour, cocoa powder, butter, eggs and sugar, with buttercream frosting."
RECIPE_STIRFRY = "Garlic chicken stir fry: sliced chicken breast, broccoli, soy sauce and ginger over rice."
UNRELATED = "The parking garage on the north side of campus closes at eleven on weeknights."

CHUNKS = [
    FOOD_CHICKEN,
    FOOD_SALMON,
    FOOD_SPINACH,
    RECIPE_CAKE,
    RECIPE_STIRFRY,
    UNRELATED,
]


@pytest.fixture(scope="module")
def embedder() -> SentenceTransformerEmbedder:
    """One embedder for the whole module, warmed up so the load cost is paid once."""
    instance = SentenceTransformerEmbedder()
    try:
        instance.embed_query("warm up")
    except ModelUnavailable as exc:
        pytest.skip(f"embedding model unavailable: {exc}")
    return instance


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity. A plain dot product, since vectors come back normalized."""
    return sum(x * y for x, y in zip(a, b))


def test_returns_one_vector_of_the_right_width_per_text(embedder):
    vectors = embedder.embed_documents(CHUNKS)

    assert len(vectors) == len(CHUNKS)
    assert all(len(vector) == DEFAULT_DIM for vector in vectors)
    assert embedder.dim == DEFAULT_DIM


def test_vectors_are_plain_floats(embedder):
    # numpy scalars pass an `== float` style check but break json.dumps and
    # psycopg parameter binding, so assert the concrete type.
    vector = embedder.embed_query(FOOD_CHICKEN)

    assert isinstance(vector, list)
    assert all(type(value) is float for value in vector)


def test_vectors_are_normalized(embedder):
    """Unit norm is what lets cosine distance and inner product agree in pgvector."""
    for vector in embedder.embed_documents(CHUNKS):
        norm = math.sqrt(sum(value * value for value in vector))
        assert norm == pytest.approx(1.0, abs=1e-5)


def test_embedding_is_deterministic(embedder):
    first = embedder.embed_query(FOOD_CHICKEN)
    second = embedder.embed_query(FOOD_CHICKEN)

    assert first == pytest.approx(second, abs=1e-6)


def test_query_and_document_paths_agree(embedder):
    """embed_query must not drift from embed_documents, or retrieval breaks silently."""
    from_query = embedder.embed_query(FOOD_SALMON)
    from_documents = embedder.embed_documents([FOOD_SALMON])[0]

    assert from_query == pytest.approx(from_documents, abs=1e-6)


def test_relevant_chunk_outranks_irrelevant_one(embedder):
    """The test that actually proves the model works.

    A stub returning zeros or random vectors passes every check above and fails
    this one.
    """
    query = embedder.embed_query("how much protein is in chicken breast?")
    vectors = dict(zip(CHUNKS, embedder.embed_documents(CHUNKS)))

    chicken = cosine(query, vectors[FOOD_CHICKEN])

    assert chicken > cosine(query, vectors[RECIPE_CAKE])
    assert chicken > cosine(query, vectors[UNRELATED])
    assert chicken > cosine(query, vectors[FOOD_SPINACH])


def test_nearest_chunk_is_the_right_one_for_a_recipe_query(embedder):
    query = embedder.embed_query("what can I cook with chicken and broccoli?")
    vectors = embedder.embed_documents(CHUNKS)

    nearest = max(zip(CHUNKS, vectors), key=lambda pair: cosine(query, pair[1]))[0]

    assert nearest == RECIPE_STIRFRY


def test_unrelated_text_is_not_a_near_match(embedder):
    """Guards against a collapsed model, where everything looks similar to everything."""
    query = embedder.embed_query("how much protein is in chicken breast?")
    unrelated = cosine(query, embedder.embed_query(UNRELATED))

    assert unrelated < 0.5


def test_empty_input_returns_empty_list(embedder):
    assert embedder.embed_documents([]) == []


def test_mismatched_dimension_is_reported_clearly():
    """A wrong EMBEDDING_DIM must fail here, not later inside a database insert."""
    misconfigured = SentenceTransformerEmbedder(dim=768)

    try:
        with pytest.raises(DimensionMismatch) as exc_info:
            misconfigured.embed_query(FOOD_CHICKEN)
    except ModelUnavailable as exc:  # pragma: no cover - no network
        pytest.skip(f"embedding model unavailable: {exc}")

    message = str(exc_info.value)
    assert "384" in message and "768" in message


def test_status_names_the_model(embedder):
    status = embedder.status()

    assert "all-MiniLM-L6-v2" in status
    assert "384" in status
