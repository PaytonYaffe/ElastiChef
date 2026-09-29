"""Indexer tests. Need the Postgres container (`docker compose up -d`); skip without it."""

from __future__ import annotations

import pytest

from app.rag.embedder import DEFAULT_DIM, BaseEmbedder
from app.rag.indexer import index_recipes
from app.rag.retriever import recipe_to_passage

pytestmark = pytest.mark.db


class CountingEmbedder(BaseEmbedder):
    """Every text becomes the same unit vector along `axis`; records what it saw."""

    def __init__(self, axis: int = 0):
        self.axis = axis
        self.seen: list[str] = []

    @property
    def dim(self) -> int:
        return DEFAULT_DIM

    def embed_documents(self, texts):
        self.seen.extend(texts)
        v = [0.0] * DEFAULT_DIM
        v[self.axis] = 1.0
        return [list(v) for _ in texts]


def add_recipes(session, n):
    from app.models.recipe import Recipe

    rows = [Recipe(title=f"R{i}", ingredients='["egg"]', directions='["Boil."]') for i in range(n)]
    session.add_all(rows)
    session.commit()
    return rows


def stored(session):
    from app.models.recipe import RecipeEmbedding

    return {e.recipe_id: list(e.embedding) for e in session.query(RecipeEmbedding)}


def test_embeds_every_recipe_in_batches_with_the_shared_passage(session):
    add_recipes(session, 5)
    embedder = CountingEmbedder()

    assert index_recipes(session, embedder, batch_size=2) == 5
    assert len(stored(session)) == 5
    assert embedder.seen[0] == recipe_to_passage("R0", '["egg"]', '["Boil."]')


def test_a_second_run_only_does_what_is_missing(session):
    add_recipes(session, 3)
    index_recipes(session, CountingEmbedder(), batch_size=10)
    add_recipes(session, 2)

    embedder = CountingEmbedder()
    assert index_recipes(session, embedder) == 2
    assert index_recipes(session, embedder) == 0


def test_limit_stops_early(session):
    add_recipes(session, 5)

    assert index_recipes(session, CountingEmbedder(), batch_size=2, limit=3) == 3
    assert len(stored(session)) == 3


def test_reindex_overwrites_existing_vectors(session):
    add_recipes(session, 2)
    index_recipes(session, CountingEmbedder(axis=0))

    assert index_recipes(session, CountingEmbedder(axis=1), reindex=True) == 2
    assert all(v[1] == 1.0 and v[0] == 0.0 for v in stored(session).values())
