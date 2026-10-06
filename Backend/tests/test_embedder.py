"""Embedder tests, using short hand-written food and recipe texts.

No database needed. The model downloads on the first run; if it can't
load (e.g. no internet), these tests are skipped instead of failing.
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
    """Load the model once and share it with every test in this file."""
    instance = SentenceTransformerEmbedder()
    try:
        instance.embed_query("warm up")
    except ModelUnavailable as exc:
        pytest.skip(f"embedding model unavailable: {exc}")
    return instance


def cosine(a: list[float], b: list[float]) -> float:
    """How similar two vectors are (1 = same meaning, 0 = unrelated)."""
    return sum(x * y for x, y in zip(a, b))


def test_returns_one_vector_of_the_right_width_per_text(embedder):
    vectors = embedder.embed_documents(CHUNKS)

    assert len(vectors) == len(CHUNKS)
    assert all(len(vector) == DEFAULT_DIM for vector in vectors)
    assert embedder.dim == DEFAULT_DIM


def test_vectors_are_plain_floats(embedder):
    # Must be plain Python floats, or the database and JSON can't use them.
    vector = embedder.embed_query(FOOD_CHICKEN)

    assert isinstance(vector, list)
    assert all(type(value) is float for value in vector)


def test_vectors_are_normalized(embedder):
    """Every vector should have length 1."""
    for vector in embedder.embed_documents(CHUNKS):
        norm = math.sqrt(sum(value * value for value in vector))
        assert norm == pytest.approx(1.0, abs=1e-5)


def test_embedding_is_deterministic(embedder):
    first = embedder.embed_query(FOOD_CHICKEN)
    second = embedder.embed_query(FOOD_CHICKEN)

    assert first == pytest.approx(second, abs=1e-6)


def test_query_and_document_paths_agree(embedder):
    """A question and a document with the same text must get the same vector."""
    from_query = embedder.embed_query(FOOD_SALMON)
    from_documents = embedder.embed_documents([FOOD_SALMON])[0]

    assert from_query == pytest.approx(from_documents, abs=1e-6)


def test_relevant_chunk_outranks_irrelevant_one(embedder):
    """Proves the model understands meaning: the chicken text should win."""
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
    """Unrelated text should not look similar to food text."""
    query = embedder.embed_query("how much protein is in chicken breast?")
    unrelated = cosine(query, embedder.embed_query(UNRELATED))

    assert unrelated < 0.5


def test_empty_input_returns_empty_list(embedder):
    assert embedder.embed_documents([]) == []


def test_mismatched_dimension_is_reported_clearly():
    """A wrong EMBEDDING_DIM should give a clear error right away."""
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
