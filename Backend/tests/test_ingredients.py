"""Ingredient extraction tests.

Most tests use a fake embedder: every vocabulary name gets its own simple
vector, so matches are exact and predictable. The `slow` tests use the real
model on the kinds of messages users actually type.
"""

from __future__ import annotations

import pytest

from app.rag.embedder import BaseEmbedder
from app.rag.ingredients import Extraction, IngredientError, IngredientExtractor

VOCAB = [
    "chicken", "chicken breast", "garlic", "garlic powder", "eggs", "egg", "egg whites",
    "eggplant", "rice", "brown rice", "almonds", "slivered almonds", "jalapeno peppers",
    "nuts", "peanut butter", "butter",
]
# Different words for the same ingredient, like the real model would match.
ALIASES = {"jalapenos": "jalapeno peppers", "nut": "nuts"}


class FakeEmbedder(BaseEmbedder):
    """Each vocabulary name is its own axis; anything else points at an unused axis."""

    model_name = "fake-model"

    def __init__(self):
        self.axes = {name: i for i, name in enumerate(VOCAB)}
        self.calls = 0

    @property
    def dim(self):
        return len(VOCAB) + 1

    def embed_documents(self, texts):
        self.calls += 1
        vectors = []
        for text in texts:
            v = [0.0] * self.dim
            v[self.axes.get(ALIASES.get(text, text), len(VOCAB))] = 1.0
            vectors.append(v)
        return vectors


def extractor(**kwargs):
    return IngredientExtractor(FakeEmbedder(), vocabulary=VOCAB, **kwargs)


# --- finding ingredients -----------------------------------------------------


def test_finds_ingredients_in_order():
    found = extractor().extract("I have rice, garlic and chicken. What can I make?")

    assert found == Extraction(include=["rice", "garlic", "chicken"], exclude=[])


def test_longer_name_wins():
    """"chicken breast" is more precise than "chicken"."""
    assert extractor().extract("chicken breast with rice").include == ["chicken breast", "rice"]


def test_matches_other_words_for_the_same_ingredient():
    assert extractor().extract("something spicy with jalapenos").include == ["jalapeno peppers"]


def test_nothing_found():
    assert extractor().extract("what should I eat tonight?") == Extraction()
    assert extractor().extract("") == Extraction()


# --- "no X" ----------------------------------------------------------------


@pytest.mark.parametrize("message", [
    "chicken but no garlic",
    "chicken without garlic",
    "chicken, not garlic",
    "I'm allergic to garlic. Chicken please",
    "chicken, I hate garlic",
])
def test_negation_words_exclude(message):
    found = extractor().extract(message)

    assert found.include == ["chicken"]
    assert "garlic" in found.exclude


def test_free_after_an_ingredient_excludes_it():
    assert "nuts" in extractor().extract("a nut free dessert").exclude


def test_but_ends_a_no_list():
    """In "no eggs but chicken", chicken is wanted."""
    found = extractor().extract("no eggs but chicken")

    assert found.include == ["chicken"]
    assert "eggs" in found.exclude


def test_no_carries_across_commas_but_not_sentences():
    """For allergies, wrongly keeping an ingredient is worse than wrongly dropping one."""
    found = extractor().extract("no garlic, almonds. Chicken is fine")

    assert "garlic" in found.exclude and "almonds" in found.exclude
    assert found.include == ["chicken"]


def test_a_no_list_can_name_several():
    found = extractor().extract("no garlic or almonds")

    assert "garlic" in found.exclude and "almonds" in found.exclude
    assert found.include == []


def test_exclusions_expand_to_related_names():
    """"eggs" also means egg, egg whites... but not eggplant."""
    found = extractor().extract("a cake without eggs")

    assert set(found.exclude) == {"eggs", "egg", "egg whites"}


def test_expansion_errs_toward_leaving_more_out():
    """"no butter" also drops peanut butter: safer for allergies, shown to the user."""
    assert set(extractor().extract("no butter").exclude) == {"butter", "peanut butter"}


# --- lasting preferences (remembered) vs one-off "no" --------------------------


@pytest.mark.parametrize("message, avoid, dislike", [
    ("I'm allergic to almonds", ["almonds"], []),
    ("I have a nut allergy, any snacks?", ["nuts"], []),
    ("I can't eat eggs", ["eggs"], []),
    ("I hate garlic", [], ["garlic"]),
    ("I don't like garlic", [], ["garlic"]),
    ("I never eat chicken", [], ["chicken"]),
])
def test_lasting_preferences_are_flagged_to_remember(message, avoid, dislike):
    found = extractor().extract(message)

    assert found.remember_avoid == avoid
    assert found.remember_dislike == dislike
    for name in avoid + dislike:
        assert name in found.exclude  # and excluded this time too


@pytest.mark.parametrize("message", ["chicken but no garlic", "a nut free dessert", "rice without eggs"])
def test_one_off_no_is_not_remembered(message):
    found = extractor().extract(message)

    assert found.exclude  # still excluded for this question
    assert found.remember_avoid == [] and found.remember_dislike == []


def test_remembered_names_are_not_expanded():
    """Remember "eggs"; it's expanded to egg, egg whites... each time it's used."""
    found = extractor().extract("I'm allergic to eggs")

    assert found.remember_avoid == ["eggs"]
    assert set(found.exclude) == {"eggs", "egg", "egg whites"}


def test_search_text_drops_what_is_excluded():
    """So "allergic to eggs" doesn't make recipe search look for egg-like recipes."""
    found = extractor().extract("I'm allergic to eggs, any dessert ideas?")

    assert "egg" not in found.search_text
    assert "allergic" not in found.search_text
    assert "dessert ideas" in found.search_text


def test_search_text_is_empty_when_nothing_is_excluded():
    assert extractor().extract("chicken and rice").search_text == ""


def test_an_excluded_name_is_never_also_included():
    found = extractor().extract("egg whites are fine but no eggs")

    assert "egg whites" in found.exclude
    assert "egg whites" not in found.include


# --- the saved vocabulary file -----------------------------------------------


class FakeSession:
    """Stands in for a database session that returns the vocabulary."""

    def __init__(self, counter):
        self.counter = counter

    def execute(self, sql, params=None):
        self.counter.append(params)
        return self

    def scalars(self):
        return self

    def all(self):
        return VOCAB


def from_database(tmp_path, queries, **kwargs):
    return IngredientExtractor(
        FakeEmbedder(), session_factory=lambda: FakeSession(queries),
        vectors_path=tmp_path / "vectors.npz", **kwargs)


def test_vectors_are_saved_and_reused(tmp_path):
    queries = []
    assert from_database(tmp_path, queries).build() == len(VOCAB)
    assert (tmp_path / "vectors.npz").exists()

    second = from_database(tmp_path, queries)
    assert second.extract("garlic").include == ["garlic"]
    assert len(queries) == 1  # the second one read the file instead of the database


def test_vectors_are_rebuilt_when_settings_change(tmp_path):
    queries = []
    from_database(tmp_path, queries).build()

    from_database(tmp_path, queries, min_recipes=5).extract("garlic")

    assert len(queries) == 2


def test_empty_database_is_a_clear_error(tmp_path):
    class EmptySession(FakeSession):
        def all(self):
            return []

    empty = IngredientExtractor(FakeEmbedder(), session_factory=lambda: EmptySession([]),
                                vectors_path=tmp_path / "v.npz")

    with pytest.raises(IngredientError, match="recipes loaded"):
        empty.extract("garlic")


# --- the real model ------------------------------------------------------------

REAL_VOCAB = [
    "chicken breast", "chicken", "garlic", "clove garlic", "jalapenos", "brown sugar",
    "slivered almonds", "almonds", "frozen peas", "rice", "instant vanilla pudding",
    "eggs", "egg", "egg whites", "salmon",
]


@pytest.fixture(scope="module")
def real():
    try:
        e = IngredientExtractor(vocabulary=REAL_VOCAB)
        e.extract("garlic")
    except Exception as exc:  # noqa: BLE001 - no model or no network
        pytest.skip(f"embedding model unavailable: {exc}")
    return e


@pytest.mark.slow
def test_real_model_finds_ingredients(real):
    found = real.extract("I have chicken breast, garlic and some jalapenos, what can I make?")

    assert {"chicken breast", "garlic", "jalapenos"} <= set(found.include)
    assert found.exclude == []


@pytest.mark.slow
def test_real_model_handles_no(real):
    found = real.extract("chicken and garlic but no jalapenos please")

    assert "jalapenos" in found.exclude
    assert "jalapenos" not in found.include


@pytest.mark.slow
def test_real_model_handles_allergies(real):
    found = real.extract("I'm allergic to almonds, give me a dessert with brown sugar")

    assert {"almonds", "slivered almonds"} <= set(found.exclude)
    assert "brown sugar" in found.include


@pytest.mark.slow
def test_real_model_handles_without(real):
    found = real.extract("I want a cake but without eggs")

    assert {"eggs", "egg", "egg whites"} <= set(found.exclude)
