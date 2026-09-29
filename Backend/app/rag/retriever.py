"""Question -> relevant passages. The middle stage of the RAG pipeline.

Same shape as `embedder.py` and `generator.py`: no web framework imported. Two
sources sit behind one interface:

  * recipes, by pgvector cosine search over `recipe_embeddings` (vectors written
    by `indexer.py`, from the same `recipe_to_passage` text shown here);
  * nutrition facts, by keyword search against the USDA FoodData Central API.

The tables are referenced with SQLAlchemy Core rather than the Flask models, so
this module stays importable without an app. `test_models_match_migrations`
still catches a model drifting from the migrations; if a column here is renamed,
the `db` tests in `test_retriever.py` are what break.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Sequence

from pgvector.sqlalchemy import Vector
from sqlalchemy import Integer, String, Text, column, create_engine, select, table
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ._env import _env_float, _env_int  # importing this also loads `.env`
from .embedder import DEFAULT_DIM, BaseEmbedder, get_embedder

DEFAULT_RECIPE_K = 4
DEFAULT_USDA_K = 3
DEFAULT_FDC_TIMEOUT = 10.0

FDC_SEARCH_URL = "https://api.nal.usda.gov/fdc/v1/foods/search"
FDC_DEMO_KEY = "DEMO_KEY"
# Generic foods only. Their values are per 100 g, which makes every passage
# comparable; Branded adds thousands of near-duplicate products per query.
FDC_DATA_TYPES = ("Foundation", "SR Legacy")

recipes = table(
    "recipes",
    column("id", Integer),
    column("title", String),
    column("ingredients", Text),
    column("directions", Text),
    column("link", Text),
)
recipe_embeddings = table(
    "recipe_embeddings",
    column("recipe_id", Integer),
    column("embedding", Vector(DEFAULT_DIM)),
)
recipe_metadata = table(
    "recipe_metadata",
    column("recipe_id", Integer),
    column("canonical_ingredients", ARRAY(Text)),
)


class RetrievalError(RuntimeError):
    """Any failure retrieving passages.

    Callers catch this rather than a SQLAlchemy or urllib exception type, so
    swapping a source never ripples outward. `EmbeddingError` from embedding the
    query is not wrapped: it already is ours.
    """


@dataclass(frozen=True)
class RetrievedChunk:
    """One passage, plus enough to cite it.

    `text` is what the generator sees. The rest is for the caller: `link` and
    `source_id` let the frontend turn a `[2]` citation into a real link.
    `score` is only comparable within one source -- cosine distance for
    recipes (lower is closer), FDC's search score for USDA (higher is better).
    """

    source: str  # "recipe" or "usda"
    source_id: int
    title: str
    text: str
    score: float
    link: str | None = None


class BaseRetriever:
    """The whole interface. Keep it this small."""

    def retrieve(self, query: str, k: int | None = None) -> list[RetrievedChunk]:
        """Up to `k` passages for `query`, best first. `[]` when nothing matched."""
        raise NotImplementedError

    def status(self) -> str:
        """One-line health string, for a /health endpoint to surface."""
        return "ok"


def _as_lines(raw: str) -> list[str]:
    """The recipe CSV stores ingredients and directions as JSON lists in text.

    Anything that isn't one is kept as a single line rather than dropped: a
    malformed row should still be searchable by what it does say.
    """
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        return [raw.strip()] if raw and raw.strip() else []
    if isinstance(items, list):
        return [str(s).strip() for s in items if str(s).strip()]
    return [str(items).strip()] if str(items).strip() else []


def recipe_to_passage(title: str, ingredients: str, directions: str) -> str:
    """A recipe as text. The single definition, used on both sides of the index.

    The indexer embeds exactly this string and the retriever hands exactly this
    string to the generator, so what was matched is what gets read. Change it
    and every recipe needs re-embedding (`python -m app.rag.indexer --reindex`).
    """
    parts = [f"Recipe: {title.strip()}"]
    ingredient_lines = _as_lines(ingredients)
    if ingredient_lines:
        parts.append("Ingredients: " + "; ".join(ingredient_lines))
    direction_lines = _as_lines(directions)
    if direction_lines:
        parts.append("Directions: " + " ".join(direction_lines))
    return "\n".join(parts)


def _check_query(query: str) -> str:
    query = (query or "").strip()
    if not query:
        raise RetrievalError("Cannot retrieve passages for an empty query.")
    return query


class PgVectorRecipeRetriever(BaseRetriever):
    """Nearest recipes by cosine distance, via pgvector's HNSW index.

    Sessions: with no `session_factory`, each search opens its own session on
    DATABASE_URL and closes it, so nothing is shared between threads and a
    failed query can't poison the next one. A Flask route passes
    `session_factory=lambda: db.session` instead; that session is then the
    caller's to manage, and is neither closed nor rolled back here.
    """

    def __init__(
        self,
        session_factory: Callable[[], Session] | None = None,
        embedder: BaseEmbedder | None = None,
        *,
        k: int | None = None,
        max_distance: float | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._own_sessions: sessionmaker | None = None
        self._lock = threading.Lock()
        self._embedder = embedder
        self.k = max(1, k or _env_int("RETRIEVAL_RECIPE_K", DEFAULT_RECIPE_K))
        # A negative sentinel means "unset": 0.0 is a legitimate, strict cutoff.
        self.max_distance = (
            max_distance if max_distance is not None
            else _env_float("RETRIEVAL_MAX_DISTANCE", -1.0)
        )
        if self.max_distance < 0:
            self.max_distance = None

    @property
    def embedder(self) -> BaseEmbedder:
        return self._embedder or get_embedder()

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        *,
        ingredients: Sequence[str] | None = None,
    ) -> list[RetrievedChunk]:
        """Up to `k` recipes nearest `query`.

        `ingredients` restricts results to recipes containing all of them, by
        their cleaned names in `recipe_metadata` -- the "what can I make" query.
        """
        query = _check_query(query)
        k = max(1, k or self.k)
        vector = self.embedder.embed_query(query)

        # `.cosine_distance()` compiles to `<=>`, the operator the HNSW index was
        # built for (`vector_cosine_ops`). Any other metric here is a full scan.
        distance = recipe_embeddings.c.embedding.cosine_distance(vector).label("distance")
        stmt = (
            select(
                recipes.c.id, recipes.c.title, recipes.c.ingredients,
                recipes.c.directions, recipes.c.link, distance,
            )
            .select_from(recipe_embeddings.join(
                recipes, recipes.c.id == recipe_embeddings.c.recipe_id))
            .order_by(distance)
            .limit(k)
        )
        if ingredients:
            stmt = stmt.join(
                recipe_metadata, recipe_metadata.c.recipe_id == recipes.c.id
            ).where(recipe_metadata.c.canonical_ingredients.contains(list(ingredients)))

        try:
            if self._session_factory is not None:
                rows = self._session_factory().execute(stmt).all()
            else:
                with self._sessions()() as session:
                    rows = session.execute(stmt).all()
        except SQLAlchemyError as exc:
            raise RetrievalError(f"Recipe search failed: {exc}") from exc

        return [
            RetrievedChunk(
                source="recipe",
                source_id=row.id,
                title=row.title,
                text=recipe_to_passage(row.title, row.ingredients, row.directions),
                score=float(row.distance),
                link=row.link or None,
            )
            for row in rows
            if self.max_distance is None or row.distance <= self.max_distance
        ]

    def status(self) -> str:
        cutoff = "none" if self.max_distance is None else self.max_distance
        return f"ok: pgvector recipes, k={self.k}, max_distance={cutoff}"

    def _sessions(self) -> sessionmaker:
        """The session maker over DATABASE_URL, built on first use."""
        if self._own_sessions is None:
            with self._lock:
                if self._own_sessions is None:
                    self._own_sessions = default_sessionmaker()
        return self._own_sessions


# Which FDC nutrients make it into a passage, in order. Keyed by nutrientId,
# which is stable where names are not ("Energy" vs "Energy (Atwater General
# Factors)"). Foundation foods often report energy only under the Atwater ids.
_ENERGY_IDS = (1008, 2047, 2048)
_NUTRIENTS = (
    (1003, "protein"),
    (1004, "fat"),
    (1005, "carbohydrate"),
    (1079, "fiber"),
    (2000, "sugars"),
    (1093, "sodium"),
)

# FDC search is keyword search: question words only dilute the match.
_FILLER = frozenset("""
    a an and are as at be by can do does for from give has have how i in is it
    its me much many my of on or per please show tell than that the there this
    to what whats which with would you your about any
""".split())


def usda_query(question: str) -> str:
    """Strip a question down to the words FDC can match on.

    Falls back to the original when nothing survives, so a query made only of
    filler still searches for *something* rather than sending an empty string.
    """
    words = re.findall(r"[a-z0-9]+", question.lower())
    kept = [w for w in words if w not in _FILLER]
    return " ".join(kept) or question.strip()


def _format_amount(value: float, unit: str) -> str:
    unit = unit.lower()
    if unit == "kcal":
        return f"{value:g} kcal"
    return f"{value:g} {unit}"


def food_to_passage(food: dict) -> str:
    """One FDC search hit as text. Values are per 100 g for the data types we ask for."""
    by_id = {n.get("nutrientId"): n for n in food.get("foodNutrients", [])}
    amounts = []

    energy = next(
        (by_id[i] for i in _ENERGY_IDS
         if i in by_id and str(by_id[i].get("unitName", "")).upper() == "KCAL"),
        None,
    )
    if energy is not None and energy.get("value") is not None:
        amounts.append(_format_amount(energy["value"], "kcal"))

    for nutrient_id, label in _NUTRIENTS:
        n = by_id.get(nutrient_id)
        if n is not None and n.get("value") is not None:
            amounts.append(f"{_format_amount(n['value'], n.get('unitName', ''))} {label}")

    facts = ", ".join(amounts) if amounts else "no nutrient values listed"
    return (
        f"USDA FoodData Central: {food.get('description', 'unknown food')} "
        f"({food.get('dataType', 'unknown source')}). Per 100 g: {facts}."
    )


class UsdaNutritionRetriever(BaseRetriever):
    """Nutrition facts from the USDA FoodData Central search API.

    Uses stdlib `urllib`, so it adds no dependency. The key goes in the URL
    because that is how FDC takes it; it is never put in an error message.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        k: int | None = None,
        timeout: float | None = None,
    ) -> None:
        self._api_key = api_key or os.getenv("FDC_API_KEY") or FDC_DEMO_KEY
        self.k = max(1, k or _env_int("RETRIEVAL_USDA_K", DEFAULT_USDA_K))
        self.timeout = timeout or _env_float("FDC_TIMEOUT", DEFAULT_FDC_TIMEOUT)

    def retrieve(self, query: str, k: int | None = None) -> list[RetrievedChunk]:
        query = _check_query(query)
        k = max(1, k or self.k)
        foods = self._search(usda_query(query), k).get("foods") or []

        return [
            RetrievedChunk(
                source="usda",
                source_id=int(food["fdcId"]),
                title=food.get("description", ""),
                text=food_to_passage(food),
                score=float(food.get("score") or 0.0),
                link=f"https://fdc.nal.usda.gov/food-details/{food['fdcId']}/nutrients",
            )
            for food in foods[:k]
            if "fdcId" in food
        ]

    def status(self) -> str:
        key = "DEMO_KEY (heavily rate-limited)" if self._api_key == FDC_DEMO_KEY else "FDC_API_KEY"
        return f"ok: USDA FoodData Central, key from {key}, k={self.k}"

    def _search(self, query: str, k: int) -> dict:
        """POST the search. Split out so tests can replace the network call."""
        url = f"{FDC_SEARCH_URL}?{urllib.parse.urlencode({'api_key': self._api_key})}"
        body = json.dumps(
            {"query": query, "dataType": list(FDC_DATA_TYPES), "pageSize": k}
        ).encode()
        request = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            # Not `str(exc)`: HTTPError's message carries the URL, and the URL
            # carries the key.
            if exc.code == 429:
                raise RetrievalError(
                    "USDA FoodData Central rate limit hit. Set FDC_API_KEY "
                    "(free at https://fdc.nal.usda.gov/api-key-signup); "
                    "DEMO_KEY allows very few requests."
                ) from None
            raise RetrievalError(f"USDA search failed with HTTP {exc.code}.") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise RetrievalError(f"USDA search could not connect: {reason}") from None
        except ValueError as exc:
            raise RetrievalError(f"USDA search returned invalid JSON: {exc}") from None


class CompositeRetriever(BaseRetriever):
    """Several sources, each with its own `k`, concatenated in source order.

    No cross-ranking: a cosine distance and an FDC search score measure
    different things. A source that fails is skipped, so a USDA outage still
    leaves recipe answers; only when every source fails does this raise.
    """

    def __init__(self, retrievers: Sequence[BaseRetriever]) -> None:
        if not retrievers:
            raise ValueError("CompositeRetriever needs at least one retriever.")
        self.retrievers = list(retrievers)
        self.last_errors: list[str] = []

    def retrieve(self, query: str, k: int | None = None) -> list[RetrievedChunk]:
        """`k`, when given, applies to each source rather than to the total."""
        query = _check_query(query)
        chunks: list[RetrievedChunk] = []
        errors: list[str] = []

        for retriever in self.retrievers:
            try:
                chunks.extend(retriever.retrieve(query, k))
            except RetrievalError as exc:
                errors.append(f"{type(retriever).__name__}: {exc}")

        self.last_errors = errors
        if len(errors) == len(self.retrievers):
            raise RetrievalError("Every retrieval source failed. " + " | ".join(errors))
        return chunks

    def status(self) -> str:
        parts = [r.status() for r in self.retrievers]
        if self.last_errors:
            parts.append("last errors: " + " | ".join(self.last_errors))
        return "; ".join(parts)


def default_sessionmaker() -> sessionmaker:
    """Sessions on DATABASE_URL, built without Flask. Shared with `indexer.py`."""
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RetrievalError(
            "DATABASE_URL is not set. Add it to .env (see .env.example) and start "
            "Postgres with `docker compose up -d`."
        )
    return sessionmaker(bind=create_engine(url, pool_pre_ping=True))


_default: BaseRetriever | None = None
_default_lock = threading.Lock()


def get_retriever() -> BaseRetriever:
    """Return the process-wide retriever: recipes, then USDA nutrition."""
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = CompositeRetriever([
                    PgVectorRecipeRetriever(),
                    UsdaNutritionRetriever(),
                ])
    return _default


def reset_retriever() -> None:
    """Drop the cached retriever. For tests that change the environment."""
    global _default

    _default = None
