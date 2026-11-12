"""Retriever: finds the passages that answer a question.

Two sources:
  * recipes from our Postgres database, found by vector similarity (pgvector)
  * nutrition facts from the USDA FoodData Central API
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
from sqlalchemy import Integer, String, Text, column, create_engine, or_, select, table, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ._env import _env_float, _env_int  # also loads .env
from .embedder import DEFAULT_DIM, BaseEmbedder, get_embedder

DEFAULT_RECIPE_K = 4
DEFAULT_TASTE_WEIGHT = 0.3
DEFAULT_USDA_K = 3
DEFAULT_FDC_TIMEOUT = 10.0

FDC_SEARCH_URL = "https://api.nal.usda.gov/fdc/v1/foods/search"
FDC_DEMO_KEY = "DEMO_KEY"
# Generic foods only (values per 100 g). Branded foods add lots of duplicates.
FDC_DATA_TYPES = ("Foundation", "SR Legacy")

# The database tables we read. Written here directly so this file
# doesn't need the Flask app to run.
recipes = table(
    "recipes",
    column("id", Integer),
    column("owner_id", Integer),  # null = shared dataset recipe; else a user's private recipe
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
    """Raised when a search fails (database down, USDA unreachable, etc.)."""


@dataclass(frozen=True)
class RetrievedChunk:
    """One passage found by a search.

    `text` is what Gemini reads. The other fields let the frontend show
    and link the source. `score` means different things per source:
    cosine distance for recipes (lower = closer), USDA's own score for
    nutrition (higher = better).
    """

    source: str  # "recipe" or "usda"
    source_id: int
    title: str
    text: str
    score: float
    link: str | None = None


class BaseRetriever:
    """What every retriever must do."""

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        *,
        include: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
    ) -> list[RetrievedChunk]:
        """Return up to `k` passages for `query`, best first.

        `include` / `exclude` are ingredient names found in the question
        (see ingredients.py). Sources that can't filter by them may ignore them.
        """
        raise NotImplementedError

    def status(self) -> str:
        """Short health message."""
        return "ok"


def _as_lines(raw: str) -> list[str]:
    """Turn the dataset's JSON list text into a Python list of lines."""
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        # Not JSON: keep the text as one line instead of losing it.
        return [raw.strip()] if raw and raw.strip() else []
    if isinstance(items, list):
        return [str(s).strip() for s in items if str(s).strip()]
    return [str(items).strip()] if str(items).strip() else []


def recipe_to_passage(title: str, ingredients: str, directions: str) -> str:
    """Turn one recipe into a paragraph of text.

    The indexer embeds this text, and Gemini reads this same text,
    so search and answer always see the same thing. If you change it,
    re-run the indexer with --reindex.
    """
    parts = [f"Recipe: {title.strip()}"]
    ingredient_lines = _as_lines(ingredients)
    if ingredient_lines:
        parts.append("Ingredients: " + "; ".join(ingredient_lines))
    direction_lines = _as_lines(directions)
    if direction_lines:
        parts.append("Directions: " + " ".join(direction_lines))
    return "\n".join(parts)


def full_link(link: str | None) -> str | None:
    """Make a dataset link clickable.

    The dataset stores links like "www.cookbooks.com/...", without "http://".
    A browser would treat that as a page on our own site, so we add it.
    (http, not https: some old recipe sites don't support https.)
    """
    link = (link or "").strip()
    if not link:
        return None
    if link.startswith(("http://", "https://")):
        return link
    return "http://" + link


def blend(vector: Sequence[float], other: Sequence[float], weight: float) -> list[float]:
    """(1 - weight) * vector + weight * other, scaled back to length 1."""
    mixed = [(1 - weight) * a + weight * b for a, b in zip(vector, other)]
    length = sum(x * x for x in mixed) ** 0.5
    return [x / length for x in mixed] if length else list(vector)


def _check_query(query: str) -> str:
    query = (query or "").strip()
    if not query:
        raise RetrievalError("Cannot retrieve passages for an empty query.")
    return query


class PgVectorRecipeRetriever(BaseRetriever):
    """Finds the recipes whose vectors are closest to the question's vector.

    By default each search opens and closes its own database session.
    You can pass `session_factory` to use an existing session instead
    (for example Flask's `db.session`).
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
        # -1 means "no cutoff". (0.0 is a real, very strict cutoff.)
        self.max_distance = (
            max_distance if max_distance is not None
            else _env_float("RETRIEVAL_MAX_DISTANCE", -1.0)
        )
        if self.max_distance < 0:
            self.max_distance = None
        # How much a user's taste pulls on vague questions (0 = not at all, 1 = only taste).
        self.taste_weight = min(1.0, max(0.0, _env_float("RETRIEVAL_TASTE_WEIGHT", DEFAULT_TASTE_WEIGHT)))

    @property
    def embedder(self) -> BaseEmbedder:
        return self._embedder or get_embedder()

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        *,
        include: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
        ingredients: Sequence[str] | None = None,
        bias_vector: Sequence[float] | None = None,
        user_id: int | None = None,
    ) -> list[RetrievedChunk]:
        """Return up to `k` recipes closest to `query`.

        `include`: recipes must contain ALL of these. If none do, recipes
        containing ANY of them are used instead.
        `exclude`: recipes containing ANY of these are left out ("no eggs").
        `ingredients` is the old name for `include`.
        `bias_vector`: the user's taste (see app/memory.py). Nudges the search
        toward recipes like the ones they saved, by `taste_weight`.
        `user_id`: the logged-in user. Only shared recipes and their own private
        ones are searched (same rule as Recipe.visible_to); None = shared only.
        """
        query = _check_query(query)
        vector = self.embedder.embed_query(query)
        if bias_vector is not None:
            vector = blend(vector, bias_vector, self.taste_weight)
        return self.retrieve_by_vector(vector, k, include=include or ingredients, exclude=exclude,
                                       user_id=user_id)

    def retrieve_by_vector(
        self,
        vector: Sequence[float],
        k: int | None = None,
        *,
        include: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
        skip_ids: Sequence[int] | None = None,
        user_id: int | None = None,
    ) -> list[RetrievedChunk]:
        """Like `retrieve`, but for a vector instead of a question.
        `skip_ids`: recipes to leave out, e.g. ones the user already saved."""
        k = max(1, k or self.k)
        include, exclude, skip_ids = list(include or []), list(exclude or []), list(skip_ids or [])

        rows = self._search(vector, k, include, exclude, skip_ids, user_id, match_all=True)
        if not rows and include:
            rows = self._search(vector, k, include, exclude, skip_ids, user_id, match_all=False)

        return [
            RetrievedChunk(
                source="recipe",
                source_id=row.id,
                title=row.title,
                text=recipe_to_passage(row.title, row.ingredients, row.directions),
                score=float(row.distance),
                link=full_link(row.link),
            )
            for row in rows
            if self.max_distance is None or row.distance <= self.max_distance
        ]

    def _search(self, vector, k, include, exclude, skip_ids=(), user_id=None, *, match_all):
        """Run one search. Returns rows sorted closest first."""
        # Order by cosine distance (closest first). This matches the
        # database's HNSW index, which keeps the search fast.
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
        filtered = bool(include or exclude or skip_ids)
        if include or exclude:
            names = recipe_metadata.c.canonical_ingredients
            stmt = stmt.join(recipe_metadata, recipe_metadata.c.recipe_id == recipes.c.id)
            if include:
                stmt = stmt.where(names.contains(include) if match_all else names.overlap(include))
            if exclude:
                stmt = stmt.where(~names.overlap(exclude))
        if skip_ids:
            stmt = stmt.where(recipes.c.id.notin_(list(skip_ids)))
        # Never show someone else's private recipe.
        visible = recipes.c.owner_id.is_(None)
        if user_id is not None:
            visible = or_(visible, recipes.c.owner_id == user_id)
        stmt = stmt.where(visible)

        try:
            if self._session_factory is not None:
                rows = self._run(self._session_factory(), stmt, filtered)
            else:
                with self._sessions()() as session:
                    rows = self._run(session, stmt, filtered)
        except SQLAlchemyError as exc:
            raise RetrievalError(f"Recipe search failed: {exc}") from exc
        return sorted(rows, key=lambda row: row.distance)

    @staticmethod
    def _run(session, stmt, filtered):
        if filtered:
            # With a filter, the HNSW index alone may find fewer than k matches
            # (it looks at the nearest ~40 vectors, then filters). This makes it
            # keep searching until it has enough. It only lasts for this query.
            session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
        return session.execute(stmt).all()

    def status(self) -> str:
        cutoff = "none" if self.max_distance is None else self.max_distance
        return f"ok: pgvector recipes, k={self.k}, max_distance={cutoff}"

    def _sessions(self) -> sessionmaker:
        """Create the database connection on first use."""
        if self._own_sessions is None:
            with self._lock:
                if self._own_sessions is None:
                    self._own_sessions = default_sessionmaker()
        return self._own_sessions


# Nutrients we show, by USDA nutrient id (ids are more stable than names).
# Energy can be stored under any of these three ids.
_ENERGY_IDS = (1008, 2047, 2048)
_NUTRIENTS = (
    (1003, "protein"),
    (1004, "fat"),
    (1005, "carbohydrate"),
    (1079, "fiber"),
    (2000, "sugars"),
    (1093, "sodium"),
)

# Common question words. USDA search matches keywords, so we drop these.
# Meal and goal words too: "dinner" made USDA return "Babyfood, dinner, ...".
_FILLER = frozenset("""
    a an and are as at be by can do does for from give has have how i in is it
    its me much many my of on or per please show tell than that the there this
    to what whats which with would you your about any
    breakfast lunch dinner snack snacks meal meals idea ideas recipe recipes
    high protein calorie calories healthy quick easy something want need eat make cook
""".split())


def usda_query(question: str) -> str:
    """Keep only the useful words, e.g. "how much protein in eggs" -> "eggs"."""
    words = re.findall(r"[a-z0-9]+", question.lower())
    kept = [w for w in words if w not in _FILLER]
    return " ".join(kept) or question.strip()  # nothing left? use the original


def food_nutrients(food: dict) -> dict:
    """A USDA search result's nutrients as numbers, per 100 g. Missing ones are None."""
    by_id = {n.get("nutrientId"): n for n in food.get("foodNutrients", [])}

    def value(nutrient_id):
        n = by_id.get(nutrient_id)
        return float(n["value"]) if n is not None and n.get("value") is not None else None

    calories = next(
        (float(by_id[i]["value"]) for i in _ENERGY_IDS
         if i in by_id and by_id[i].get("value") is not None
         and str(by_id[i].get("unitName", "")).upper() == "KCAL"),
        None,
    )
    return {
        "calories": calories,
        "protein_g": value(1003),
        "fat_g": value(1004),
        "carbs_g": value(1005),
        "fiber_g": value(1079),
        "sugars_g": value(2000),
        "sodium_mg": value(1093),
    }


def usda_link(fdc_id) -> str:
    return f"https://fdc.nal.usda.gov/food-details/{fdc_id}/nutrients"


def _food_words(text_: str) -> frozenset[str]:
    """Words of a food name, roughly singular: "Peanuts, roasted" -> {peanut, roasted}."""
    words = re.findall(r"[a-z]+", text_.lower())
    return frozenset(w[:-1] if w.endswith("s") and not w.endswith("ss") and len(w) > 3 else w
                     for w in words)


def _is_baby_food(food: dict) -> bool:
    """USDA lists baby foods like "Babyfood, dinner, chicken and rice". Not useful here."""
    return str(food.get("description", "")).lower().startswith("babyfood")


def _format_amount(value: float, unit: str) -> str:
    unit = unit.lower()
    if unit == "kcal":
        return f"{value:g} kcal"
    return f"{value:g} {unit}"


def food_to_passage(food: dict) -> str:
    """Turn one USDA search result into a line of text (values per 100 g)."""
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
    """Looks up nutrition facts with the USDA FoodData Central API."""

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

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        *,
        include: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
    ) -> list[RetrievedChunk]:
        """With `include`, each ingredient is looked up on its own ("chicken",
        then "rice"): searching "chicken rice" together finds mixed products
        like baby food. Without it, the question's useful words are searched.
        `exclude`: foods whose name mentions an excluded ingredient are skipped
        ("Peanut butter cups" for a peanut allergy). Only the name is checked.
        """
        query = _check_query(query)
        k = max(1, k or self.k)
        searches = list(include[:k]) if include else [usda_query(query)]
        per_search = -(-k // len(searches))  # k / searches, rounded up
        excluded = [_food_words(name) for name in exclude or []]
        foods, seen = [], set()
        for words in searches:
            taken = 0
            # Ask for a few extra, since some results are skipped.
            for food in self._search(words, per_search + 3).get("foods") or []:
                if len(foods) >= k or taken >= per_search:
                    break
                if "fdcId" not in food or food["fdcId"] in seen or _is_baby_food(food):
                    continue
                name_words = _food_words(food.get("description", ""))
                if any(ex and ex <= name_words for ex in excluded):
                    continue
                seen.add(food["fdcId"])
                foods.append(food)
                taken += 1

        return [
            RetrievedChunk(
                source="usda",
                source_id=int(food["fdcId"]),
                title=food.get("description", ""),
                text=food_to_passage(food),
                score=float(food.get("score") or 0.0),
                link=usda_link(food["fdcId"]),
            )
            for food in foods
        ]

    def find_foods(self, name: str, n: int = 5) -> list[dict]:
        """Up to `n` USDA foods for one ingredient name ("milk"), best first.

        Same search as `retrieve`: generic foods only, baby food skipped. Several
        are returned because USDA's first hit is often off ("milk" -> "Crackers,
        milk"), so whoever reads the recipe line can pick the right one.
        """
        foods = self._search(name, n + 3).get("foods") or []
        return [f for f in foods if "fdcId" in f and not _is_baby_food(f)][:n]

    def status(self) -> str:
        key = "DEMO_KEY (heavily rate-limited)" if self._api_key == FDC_DEMO_KEY else "FDC_API_KEY"
        return f"ok: USDA FoodData Central, key from {key}, k={self.k}"

    def _search(self, query: str, k: int) -> dict:
        """Call the USDA search API. (Tests replace this to avoid the network.)"""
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
            # Don't include the original error: its URL contains our API key.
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
    """Runs several retrievers and combines their results.

    If one source fails, the others still return results.
    It only raises an error if every source fails.
    """

    def __init__(self, retrievers: Sequence[BaseRetriever]) -> None:
        if not retrievers:
            raise ValueError("CompositeRetriever needs at least one retriever.")
        self.retrievers = list(retrievers)
        self.last_errors: list[str] = []

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        *,
        include: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
        bias_vector: Sequence[float] | None = None,
        user_id: int | None = None,
    ) -> list[RetrievedChunk]:
        """`k` is per source, not total. `include`/`exclude` go to every source;
        `bias_vector` and `user_id` only to recipe search."""
        query = _check_query(query)
        chunks: list[RetrievedChunk] = []
        errors: list[str] = []

        for retriever in self.retrievers:
            extra = {}
            if isinstance(retriever, PgVectorRecipeRetriever):
                if bias_vector is not None:
                    extra["bias_vector"] = bias_vector
                if user_id is not None:
                    extra["user_id"] = user_id
            try:
                chunks.extend(retriever.retrieve(query, k, include=include, exclude=exclude, **extra))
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
    """Connect to the database in DATABASE_URL. Also used by indexer.py."""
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
    """Return the shared retriever (recipes + USDA), creating it once."""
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
    """Forget the shared retriever. Used by tests."""
    global _default

    _default = None
