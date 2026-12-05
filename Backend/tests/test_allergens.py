"""Allergen groups: excluding "eggs" also leaves out mayonnaise, "dairy" leaves out butter, ...

Uses the fake embedder from test_ingredients and a small fake allergen map, so
no model, database or Gemini is needed. The last tests check the real
allergens.json that ships with the code.
"""

from __future__ import annotations

import json

import pytest

from app.rag.allergens import ALLERGENS_PATH, GROUPS, AllergenMap, groups_for, label
from app.rag.embedder import BaseEmbedder
from app.rag.generator import BaseGenerator
from app.rag.ingredients import IngredientExtractor

from test_ingredients import ALIASES, VOCAB

NAMES = VOCAB + ["mayonnaise", "cheese", "pesto"]
MAP = AllergenMap({"eggs": ["mayonnaise", "eggs"], "milk": ["butter", "cheese"],
                   "peanuts": ["peanut butter"], "tree nuts": ["almonds", "pesto"]})


class FakeEmbedder(BaseEmbedder):
    """Each name is its own axis; anything else points at an unused axis."""

    model_name = "fake-model"

    @property
    def dim(self):
        return len(NAMES) + 1

    def embed_documents(self, texts):
        vectors = []
        for text in texts:
            v = [0.0] * self.dim
            name = ALIASES.get(text, text)
            v[NAMES.index(name) if name in NAMES else len(NAMES)] = 1.0
            vectors.append(v)
        return vectors


def extractor(allergens=MAP):
    return IngredientExtractor(FakeEmbedder(), vocabulary=NAMES, allergens=allergens)


@pytest.mark.parametrize("names, groups", [
    (["eggs"], ["eggs"]),
    (["egg"], ["eggs"]),
    (["dairy"], ["milk"]),
    (["lactose"], ["milk"]),
    (["nuts"], ["tree nuts", "peanuts"]),
    (["tree nuts"], ["tree nuts"]),
    (["gluten", "soy"], ["wheat", "soy"]),
    (["egg whites"], []),      # a specific product, not the whole allergen
    (["coconut milk"], []),
    (["chicken"], []),
])
def test_only_the_allergen_itself_pulls_in_its_group(names, groups):
    assert groups_for(names) == groups


def test_allergic_to_eggs_also_leaves_out_mayonnaise():
    found = extractor().extract("I'm allergic to eggs, any sandwich ideas?")

    assert "mayonnaise" in found.exclude
    assert found.remember_avoid == ["eggs"]   # remembered as said, expanded when used


def test_a_specific_product_does_not_exclude_the_whole_group():
    found = extractor().extract("no egg whites please")

    assert "egg whites" in found.exclude
    assert "mayonnaise" not in found.exclude and "eggs" not in found.exclude


def test_dairy_free_works_although_dairy_is_not_an_ingredient_name():
    found = extractor().extract("dairy free dessert ideas")

    assert {"dairy", "butter", "cheese"} <= set(found.exclude)
    assert "dairy" not in found.search_text


def test_lactose_intolerant_is_remembered_and_excludes_milk_products():
    found = extractor().extract("I'm lactose intolerant")

    assert {"butter", "cheese"} <= set(found.exclude)
    assert found.remember_avoid == ["lactose"]


def test_nut_allergy_covers_both_kinds_of_nut():
    found = extractor().extract("nut allergy, what's for dinner?")

    assert {"almonds", "pesto", "peanut butter"} <= set(found.exclude)


def test_remembered_exclusions_get_the_group_too():
    """The pipeline expands what a user told us before with expand_exclusions."""
    assert "mayonnaise" in extractor().expand_exclusions(["eggs"])


def test_no_allergen_file_means_names_only():
    found = extractor(AllergenMap(path="does/not/exist.json")).extract("allergic to eggs")

    assert "mayonnaise" not in found.exclude and "eggs" in found.exclude


# --- building the labels -------------------------------------------------------


class FakeGemini(BaseGenerator):
    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []

    @property
    def model_name(self):
        return "fake"

    def generate_json(self, system, prompt, schema):
        self.prompts.append(prompt)
        return self.answers.pop(0)


def test_labels_map_back_to_names_and_bad_items_are_ignored():
    gemini = FakeGemini([
        {"labels": [{"i": 1, "allergens": ["eggs"]}, {"i": 2, "allergens": ["milk", "made up"]},
                    {"i": 9, "allergens": ["fish"]}]},          # no ingredient 9
        {"labels": [{"i": 1, "allergens": ["eggs", "wheat"]}]},
    ])

    groups = label(["mayonnaise", "butter", "cake mix"], gemini, batch_size=2, log=lambda _: None)

    assert groups["eggs"] == ["mayonnaise", "cake mix"]
    assert groups["milk"] == ["butter"] and groups["wheat"] == ["cake mix"]
    assert groups["fish"] == []
    assert "1. mayonnaise" in gemini.prompts[0] and "1. cake mix" in gemini.prompts[1]


# --- the shipped allergens.json --------------------------------------------------


@pytest.fixture(scope="module")
def shipped():
    return json.loads(ALLERGENS_PATH.read_text(encoding="utf-8"))


def test_shipped_file_has_every_group(shipped):
    assert set(shipped) == set(GROUPS)


@pytest.mark.parametrize("name, group", [
    ("mayonnaise", "eggs"), ("cake mix", "eggs"), ("butter", "milk"), ("cheese", "milk"),
    ("peanut butter", "peanuts"), ("soy sauce", "soy"), ("tahini", "sesame"), ("flour", "wheat"),
])
def test_shipped_file_catches_hidden_allergens(shipped, name, group):
    assert name in shipped[group]


@pytest.mark.parametrize("name", ["coconut milk", "salt", "chicken", "rice", "olive oil"])
def test_shipped_file_leaves_plain_foods_alone(shipped, name):
    assert all(name not in names for names in shipped.values())
