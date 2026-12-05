"""Ingredient extraction: finds ingredient names in a chat message.

    "chicken and rice but no garlic"
        -> include ["chicken", "rice"], exclude ["garlic", "garlic powder", ...]

Names are matched against the database's cleaned ingredient list
(recipe_metadata.canonical_ingredients), so they can be used directly as
recipe filters. Matching uses the same embedder as recipe search, so
"jalapenos" still finds "jalapeno peppers".

The vocabulary's vectors are saved to a file outside the repo, so they're only
computed once. Build them ahead of time with:

    python -m app.rag.ingredients --build

Excluding a whole allergen ("allergic to eggs", "dairy free", "no nuts") also
leaves out every ingredient labelled with it in allergens.json, so hidden ones
like mayonnaise (egg) or butter (milk) are caught (see allergens.py). It's
still best-effort, since brands differ. Never promise allergy safety.
"""

from __future__ import annotations

import argparse
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ._env import _env_float, _env_int  # also loads .env
from .allergens import TRIGGERS, AllergenMap, get_allergens, groups_for
from .embedder import BaseEmbedder, EmbeddingError, get_embedder

DEFAULT_THRESHOLD = 0.8      # how similar a phrase must be to an ingredient name
DEFAULT_MIN_RECIPES = 100    # vocabulary: names used in at least this many recipes
DEFAULT_VECTORS_PATH = Path.home() / ".cache" / "elastichef" / "ingredient_vectors.npz"

# Words that never start or end an ingredient phrase.
STOPWORDS = frozenset("""
    a an and are as at be but by can could do does for from get give got has have
    how i im in is it its just like make me my of on or please recipe recipes
    show some something tell than that the them there these this to use using
    want what whats which with would you your about any good ideas idea meal
    meals dinner lunch breakfast snack dessert quick easy healthy high low
    left leftover over only cook eat need
    don dont doesn t cannot s
""".split())

# A word like these just before an ingredient means "leave it out".
NEGATIONS = frozenset(
    "no without not except avoid allergic allergy allergies intolerant intolerance "
    "hate dislike never exclude skip".split())
# Some of them say something lasting about the person, worth remembering:
# "I'm allergic to nuts" -> always avoid; "I hate mushrooms" -> dislike.
# A one-off "no garlic" / "without eggs" is only for this question.
LASTING_AVOID = frozenset("allergic allergy allergies intolerant intolerance".split())
LASTING_DISLIKE = frozenset("hate dislike never".split())
# "nut free" / "dairy free": the negation comes right after the ingredient.
NEGATIONS_AFTER = frozenset({"free"})
# These end a "no ..." list: in "no eggs but chicken", chicken is wanted.
RESETS = frozenset("but however with including include want have using use".split())
SENTENCE_ENDS = frozenset(".!?;")
NEGATION_WINDOW = 3  # how many words before an ingredient to look for "no"


class IngredientError(RuntimeError):
    """Raised when the ingredient vocabulary can't be loaded."""


@dataclass
class Extraction:
    """Ingredients found in a message. Names are from the database's vocabulary.

    `search_text` is the message without the excluded parts ("allergic to eggs,
    dessert ideas" -> "dessert ideas"), so recipe search doesn't go looking for
    eggs. It's empty when nothing was excluded: then search the message itself.
    """

    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    search_text: str = ""
    # Lasting preferences said in the message, worth remembering for this user
    # (not expanded: "nuts", not every nut name). See LASTING_AVOID / LASTING_DISLIKE.
    remember_avoid: list[str] = field(default_factory=list)
    remember_dislike: list[str] = field(default_factory=list)


def _singular(word: str) -> str:
    """Rough singular form, good enough to match "eggs" with "egg"."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("oes") and len(word) > 4:
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def _key_words(name: str) -> frozenset[str]:
    return frozenset(_singular(w) for w in name.split())


class IngredientExtractor:
    """Finds included and excluded ingredients in a message."""

    def __init__(
        self,
        embedder: BaseEmbedder | None = None,
        *,
        vocabulary: Sequence[str] | None = None,
        session_factory: Callable[[], Session] | None = None,
        threshold: float | None = None,
        min_recipes: int | None = None,
        vectors_path: str | Path | None = None,
        allergens: AllergenMap | None = None,
    ) -> None:
        """Pass `vocabulary` to skip the database (used by tests); then allergen
        groups are off unless `allergens` is given too."""
        self._embedder = embedder
        self._fixed_vocabulary = list(vocabulary) if vocabulary is not None else None
        if allergens is None:
            allergens = AllergenMap({}) if vocabulary is not None else get_allergens()
        self.allergens = allergens
        self._session_factory = session_factory
        self.threshold = threshold or _env_float("INGREDIENT_MATCH_THRESHOLD", DEFAULT_THRESHOLD)
        self.min_recipes = min_recipes or _env_int("INGREDIENT_MIN_RECIPES", DEFAULT_MIN_RECIPES)
        self.vectors_path = Path(
            vectors_path or os.getenv("INGREDIENT_VECTORS_PATH") or DEFAULT_VECTORS_PATH
        ).expanduser()
        self._names: list[str] | None = None
        self._vectors: np.ndarray | None = None
        self._lock = threading.Lock()

    @property
    def embedder(self) -> BaseEmbedder:
        return self._embedder or get_embedder()

    @property
    def vocabulary(self) -> list[str]:
        self._load()
        return list(self._names)

    def extract(self, message: str) -> Extraction:
        """Find ingredient names in `message`, sorted by where they appear."""
        # Sentence ends (. ! ? ;) are kept as words so "no" can't reach past them.
        # Commas are not: in "no peanuts, almonds" both are excluded.
        words = re.findall(r"[a-z]+|[.!?;]", (message or "").lower())
        spans = []  # (start, end, phrase) for every 1-3 word phrase
        for n in (3, 2, 1):
            for i in range(len(words) - n + 1):
                span = words[i:i + n]
                if span[0] in STOPWORDS or span[-1] in STOPWORDS:
                    continue
                if any(w in NEGATIONS or w in RESETS or w in NEGATIONS_AFTER or w in SENTENCE_ENDS
                       for w in span):
                    continue
                spans.append((i, i + n, " ".join(span)))
        if not spans:
            return Extraction()

        self._load()
        try:
            phrase_vectors = np.asarray(self.embedder.embed_documents([s[2] for s in spans]),
                                        dtype=np.float32)
        except EmbeddingError as exc:
            raise IngredientError(f"Could not embed the message: {exc}") from exc
        similarity = phrase_vectors @ self._vectors.T  # cosine: vectors are normalized
        best = similarity.argmax(axis=1)

        # Best matches first; on a tie, the longer phrase wins
        # ("slivered almonds" beats "almonds").
        candidates = sorted(
            ((round(float(similarity[k, best[k]]), 3), spans[k][1] - spans[k][0], k)
             for k in range(len(spans))),
            reverse=True,
        )
        taken: set[int] = set()
        found = []  # (start, end, name, excluded?)
        for score, _length, k in candidates:
            start, end, _phrase = spans[k]
            if score < self.threshold or any(p in taken for p in range(start, end)):
                continue
            taken.update(range(start, end))
            found.append((start, end, self._names[best[k]], self._negated(words, start, end)))

        # Allergen words that aren't ingredient names ("no dairy", "lactose intolerant")
        # still exclude their group.
        for i, word in enumerate(words):
            key = _singular(word)
            if i in taken or key not in TRIGGERS:
                continue
            kind = self._negated(words, i, i + 1)
            if kind:
                taken.add(i)
                found.append((i, i + 1, key, kind))

        include, exclude, avoid, dislike = [], [], [], []
        for _start, _end, name, kind in sorted(found, key=lambda f: f[0]):
            targets = [include] if kind is None else [exclude]
            if kind == "avoid":
                targets.append(avoid)
            elif kind == "dislike":
                targets.append(dislike)
            for target in targets:
                if name not in target:
                    target.append(name)
        exclude = self.expand_exclusions(exclude)
        include = [name for name in include if name not in exclude]
        return Extraction(include=include, exclude=exclude,
                          search_text=self._without_exclusions(words, found),
                          remember_avoid=avoid, remember_dislike=dislike)

    @staticmethod
    def _without_exclusions(words: list[str], found) -> str:
        """The message minus excluded ingredients and the "no" words. "" if nothing was excluded."""
        dropped = {p for start, end, _name, kind in found if kind for p in range(start, end)}
        if not dropped:
            return ""
        kept = [w for i, w in enumerate(words)
                if i not in dropped and w not in NEGATIONS and w not in NEGATIONS_AFTER
                and w not in SENTENCE_ENDS and w not in ("allergy", "allergies", "intolerance", "intolerant")]
        return " ".join(kept)

    def expand_exclusions(self, names: Sequence[str]) -> list[str]:
        """Add every vocabulary name that contains an excluded name's words.

        "eggs" -> eggs, egg, egg whites, egg yolks, hard boiled eggs, ...
        A whole allergen ("eggs", "dairy", "nuts") also adds every ingredient
        labelled with it: "eggs" -> mayonnaise, meringue, ... (allergens.py).
        This leaves out more rather than less (it's about allergies).
        """
        if not names:
            return []
        self._load()
        wanted = [_key_words(name) for name in names]
        expanded = list(names)
        for name in self._names:
            if name not in expanded and any(w <= _key_words(name) for w in wanted):
                expanded.append(name)
        for group in groups_for(names):
            for name in self.allergens.ingredients(group):
                if name not in expanded:
                    expanded.append(name)
        return expanded

    @staticmethod
    def _negated(words: list[str], start: int, end: int) -> str | None:
        """None if the ingredient is wanted. Otherwise how it's excluded:
        "once" (just this question), "avoid" (allergy) or "dislike" (lasting)."""
        after = words[end] if end < len(words) else ""
        if after in ("allergy", "allergies", "intolerance", "intolerant"):   # "peanut allergy"
            return "avoid"
        if after in NEGATIONS_AFTER:                            # "nut free"
            return "once"
        before = " ".join(words[max(0, start - 4):start])
        if re.search(r"\b(can t|cannot|can not) eat$", before):
            return "avoid"
        if re.search(r"\b(don t|doesn t|dont|do not|does not) (like|eat)$", before):
            return "dislike"
        for word in reversed(words[max(0, start - NEGATION_WINDOW):start]):
            if word in RESETS or word in SENTENCE_ENDS:
                return None
            if word in NEGATIONS:
                if word in LASTING_AVOID:
                    return "avoid"
                if word in LASTING_DISLIKE:
                    return "dislike"
                return "once"
        return None

    def build(self) -> int:
        """Embed the vocabulary and save it to `vectors_path`. Returns its size."""
        with self._lock:
            names = self._query_vocabulary()
            vectors = self._embed(names)
            self.vectors_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez(self.vectors_path, names=np.array(names), vectors=vectors,
                     model=np.array(getattr(self.embedder, "model_name", "")),
                     min_recipes=np.array(self.min_recipes))
            self._names, self._vectors = names, vectors
            return len(names)

    def _load(self) -> None:
        """Load the vocabulary and its vectors once: from the file, or build them."""
        if self._vectors is not None:
            return
        with self._lock:
            if self._vectors is not None:
                return
            if self._fixed_vocabulary is not None:
                self._names = self._fixed_vocabulary
                self._vectors = self._embed(self._names)
                return
            cached = self._read_cache()
            if cached is not None:
                self._names, self._vectors = cached
                return
        self.build()

    def _read_cache(self):
        """The saved vectors, or None if missing or made with other settings."""
        if not self.vectors_path.exists():
            return None
        try:
            data = np.load(self.vectors_path)
            model = str(data["model"])
            if model != getattr(self.embedder, "model_name", "") or int(data["min_recipes"]) != self.min_recipes:
                return None
            return [str(n) for n in data["names"]], data["vectors"].astype(np.float32)
        except (OSError, KeyError, ValueError):
            return None

    def _query_vocabulary(self) -> list[str]:
        """Ingredient names used in at least `min_recipes` recipes."""
        sql = text("""
            SELECT name FROM (SELECT unnest(canonical_ingredients) AS name FROM recipe_metadata) t
            GROUP BY name HAVING count(*) >= :min_recipes ORDER BY name
        """)
        try:
            if self._session_factory is not None:
                names = self._session_factory().execute(sql, {"min_recipes": self.min_recipes}).scalars().all()
            else:
                from .retriever import default_sessionmaker  # avoid a circular import
                with default_sessionmaker()() as session:
                    names = session.execute(sql, {"min_recipes": self.min_recipes}).scalars().all()
        except SQLAlchemyError as exc:
            raise IngredientError(f"Could not load the ingredient list: {exc}") from exc
        if not names:
            raise IngredientError("No ingredients found. Are recipes loaded into the database?")
        return list(names)

    def _embed(self, names: Sequence[str]) -> np.ndarray:
        try:
            return np.asarray(self.embedder.embed_documents(list(names)), dtype=np.float32)
        except EmbeddingError as exc:
            raise IngredientError(f"Could not embed the ingredient list: {exc}") from exc


_default: IngredientExtractor | None = None
_default_lock = threading.Lock()


def get_extractor() -> IngredientExtractor:
    """Return the shared extractor, creating it once."""
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = IngredientExtractor()
    return _default


def reset_extractor() -> None:
    """Forget the shared extractor. Used by tests."""
    global _default

    _default = None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ingredient extraction tools.")
    parser.add_argument("--build", action="store_true",
                        help="embed the ingredient vocabulary and save it (run once)")
    parser.add_argument("message", nargs="?", help="a message to test, e.g. \"chicken but no garlic\"")
    args = parser.parse_args(argv)

    extractor = IngredientExtractor()
    if args.build:
        print(f"Saved {extractor.build():,} ingredient names to {extractor.vectors_path}")
    if args.message:
        found = extractor.extract(args.message)
        print("include:", found.include)
        print("exclude:", found.exclude)


if __name__ == "__main__":
    main()
