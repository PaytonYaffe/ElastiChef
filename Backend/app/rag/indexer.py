"""Recipes -> `recipe_embeddings`. Fills the table the retriever searches.

`Data Loading/load_recipes.py` loads recipe text but no vectors; this is the
step after it. Each recipe is embedded as `recipe_to_passage(...)` -- the same
string the retriever later hands the generator -- and upserted by `recipe_id`.

Resumable: by default only recipes without an embedding are processed, and each
batch commits on its own, so an interrupted run picks up where it stopped.

    python -m app.rag.indexer              # embed recipes that have no vector yet
    python -m app.rag.indexer --limit 2000 # a trial run
    python -m app.rag.indexer --reindex    # re-embed everything (after a model or
                                           # recipe_to_passage change)

The full dataset is ~2M recipes; on CPU that is hours. `EMBEDDING_DEVICE=cuda`
helps by roughly an order of magnitude.
"""

from __future__ import annotations

import argparse
import time
from typing import Callable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ._env import _env_int  # importing this also loads `.env`
from .embedder import DEFAULT_BATCH_SIZE, BaseEmbedder, get_embedder
from .retriever import default_sessionmaker, recipe_embeddings, recipe_to_passage, recipes


def index_recipes(
    session: Session,
    embedder: BaseEmbedder | None = None,
    *,
    batch_size: int | None = None,
    reindex: bool = False,
    limit: int | None = None,
    progress: Callable[[int], None] | None = None,
) -> int:
    """Embed recipes and upsert their vectors. Returns how many were written.

    Walks recipes in id order with keyset pagination (`id > last_id`) rather
    than OFFSET, which gets slower with every page on a table this size.
    """
    embedder = embedder or get_embedder()
    batch_size = max(1, batch_size or _env_int("EMBEDDING_BATCH_SIZE", DEFAULT_BATCH_SIZE))

    written = 0
    last_id = 0
    while limit is None or written < limit:
        take = batch_size if limit is None else min(batch_size, limit - written)
        stmt = (
            select(recipes.c.id, recipes.c.title, recipes.c.ingredients, recipes.c.directions)
            .where(recipes.c.id > last_id)
            .order_by(recipes.c.id)
            .limit(take)
        )
        if not reindex:
            stmt = stmt.where(
                ~select(recipe_embeddings.c.recipe_id)
                .where(recipe_embeddings.c.recipe_id == recipes.c.id)
                .exists()
            )

        rows = session.execute(stmt).all()
        if not rows:
            break

        vectors = embedder.embed_documents(
            [recipe_to_passage(r.title, r.ingredients, r.directions) for r in rows]
        )
        upsert = insert(recipe_embeddings).values(
            [{"recipe_id": r.id, "embedding": v} for r, v in zip(rows, vectors)]
        )
        session.execute(upsert.on_conflict_do_update(
            index_elements=["recipe_id"],
            set_={"embedding": upsert.excluded.embedding},
        ))
        session.commit()

        written += len(rows)
        last_id = rows[-1].id
        if progress is not None:
            progress(written)

    return written


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Embed recipes into recipe_embeddings.")
    parser.add_argument("--reindex", action="store_true",
                        help="re-embed recipes that already have a vector")
    parser.add_argument("--limit", type=int, help="stop after N recipes, for a trial run")
    parser.add_argument("--batch-size", type=int,
                        help="recipes per model call and commit (default: EMBEDDING_BATCH_SIZE)")
    args = parser.parse_args(argv)

    start = time.time()

    def report(n: int) -> None:
        rate = n / max(time.time() - start, 1e-9)
        print(f"Embedded {n:,} recipes ({rate:.0f}/s)", flush=True)

    with default_sessionmaker()() as session:
        total = index_recipes(
            session,
            batch_size=args.batch_size,
            reindex=args.reindex,
            limit=args.limit,
            progress=report,
        )
    print(f"Done: {total:,} recipes embedded in {time.time() - start:.0f}s.")


if __name__ == "__main__":
    main()
