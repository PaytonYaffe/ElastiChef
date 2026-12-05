"""Allergen groups: which ingredients contain each major allergen, including hidden ones.

    "allergic to eggs" -> also leave out mayonnaise, meringue, egg noodles, ...

The names-only filter in ingredients.py only catches ingredients whose name
says "egg". This adds every vocabulary ingredient labelled with the allergen,
so mayonnaise (egg) or butter and cheese (milk) are caught too.

The labels are made once by Gemini and saved in allergens.json next to this
file (committed, so no Gemini calls per question). Rebuild them with:

    python -m app.rag.allergens --build

A whole group is only used when the excluded name IS the allergen ("eggs",
"dairy", "nuts"), not a specific product ("coconut milk", "egg whites").
Still best-effort: brands differ, so never promise allergy safety.
"""

from __future__ import annotations

import argparse
import json
import threading
from pathlib import Path
from typing import Iterable, Sequence

ALLERGENS_PATH = Path(__file__).with_name("allergens.json")

# The 9 major US food allergens.
GROUPS = ("milk", "eggs", "peanuts", "tree nuts", "wheat", "soy", "fish", "shellfish", "sesame")

# Words (singular) that mean a whole group when said on their own: "no dairy", "nut allergy".
# "nut" means both kinds of nut, to be safe.
TRIGGERS: dict[str, tuple[str, ...]] = {
    "milk": ("milk",), "dairy": ("milk",), "lactose": ("milk",),
    "egg": ("eggs",),
    "peanut": ("peanuts",),
    "nut": ("tree nuts", "peanuts"), "tree nut": ("tree nuts",),
    "wheat": ("wheat",), "gluten": ("wheat",),
    "soy": ("soy",), "soya": ("soy",), "soybean": ("soy",),
    "fish": ("fish",),
    "shellfish": ("shellfish",), "crustacean": ("shellfish",),
    "sesame": ("sesame",),
}
TRIGGER_WORDS = frozenset(w for key in TRIGGERS for w in key.split())

BATCH_SIZE = 150

SYSTEM = """\
You label cooking ingredients with the major food allergens they contain.

For each numbered ingredient, list which of these allergens it contains:
milk, eggs, peanuts, tree nuts, wheat, soy, fish, shellfish, sesame.

  * Count hidden allergens in the usual store-bought form: mayonnaise -> eggs;
    butter, cheese, cream, yogurt -> milk; pasta, bread, flour -> wheat;
    soy sauce -> soy and wheat; pesto -> milk and tree nuts; Worcestershire -> fish.
  * Plant "milks" are not milk: coconut milk, almond milk (tree nuts), soy milk (soy).
  * If the usual product often contains the allergen, include it: it is used
    to keep people with allergies safe, so leaving out too much is better
    than missing one.
  * Plain foods with none of them (salt, sugar, onion, chicken, rice) get [].
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "labels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "allergens": {"type": "array", "items": {"type": "string", "enum": list(GROUPS)}},
                },
                "required": ["i", "allergens"],
            },
        },
    },
    "required": ["labels"],
}


def groups_for(names: Iterable[str]) -> list[str]:
    """Allergen groups named outright: ["eggs", "coconut milk", "dairy"] -> ["eggs", "milk"].

    Only a name that is just the allergen counts ("eggs", "tree nuts"), so
    "egg whites" or "coconut milk" don't pull in the whole group.
    """
    from .ingredients import _singular  # avoid a circular import

    found: list[str] = []
    for name in names:
        key = " ".join(_singular(w) for w in name.lower().split())
        for group in TRIGGERS.get(key, ()):
            if group not in found:
                found.append(group)
    return found


class AllergenMap:
    """{group: [ingredient names]} from allergens.json. Empty if the file is missing."""

    def __init__(self, groups: dict[str, Sequence[str]] | None = None,
                 path: str | Path | None = None) -> None:
        self._groups = {g: list(v) for g, v in groups.items()} if groups is not None else None
        self.path = Path(path) if path else ALLERGENS_PATH
        self._lock = threading.Lock()

    def ingredients(self, group: str) -> list[str]:
        return list(self._load().get(group, []))

    def _load(self) -> dict[str, list[str]]:
        if self._groups is None:
            with self._lock:
                if self._groups is None:
                    try:
                        data = json.loads(self.path.read_text(encoding="utf-8"))
                        self._groups = {g: list(data.get(g, [])) for g in GROUPS}
                    except (OSError, ValueError):
                        self._groups = {}
        return self._groups


def label(names: Sequence[str], generator, batch_size: int = BATCH_SIZE, log=print) -> dict[str, list[str]]:
    """Ask Gemini to label `names`; returns {group: [names]} in vocabulary order."""
    groups: dict[str, list[str]] = {g: [] for g in GROUPS}
    for start in range(0, len(names), batch_size):
        batch = names[start:start + batch_size]
        prompt = "Ingredients:\n" + "\n".join(f"{i}. {n}" for i, n in enumerate(batch, start=1))
        result = generator.generate_json(SYSTEM, prompt, SCHEMA)
        for item in result.get("labels") or []:
            i = item.get("i") if isinstance(item, dict) else None
            if not isinstance(i, int) or not 1 <= i <= len(batch):
                continue
            for group in item.get("allergens") or []:
                if group in groups and batch[i - 1] not in groups[group]:
                    groups[group].append(batch[i - 1])
        log(f"labelled {min(start + batch_size, len(names)):,} / {len(names):,}")
    order = {n: k for k, n in enumerate(names)}
    return {g: sorted(v, key=order.get) for g, v in groups.items()}


def build(path: str | Path | None = None) -> dict[str, list[str]]:
    """Label the whole ingredient vocabulary with Gemini and save it."""
    from .generator import get_generator
    from .ingredients import get_extractor

    names = get_extractor().vocabulary
    groups = label(names, get_generator())
    out = Path(path) if path else ALLERGENS_PATH
    out.write_text(json.dumps(groups, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return groups


_default: AllergenMap | None = None


def get_allergens() -> AllergenMap:
    global _default
    if _default is None:
        _default = AllergenMap()
    return _default


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Allergen labels for the ingredient vocabulary.")
    parser.add_argument("--build", action="store_true", help="label every ingredient with Gemini and save")
    args = parser.parse_args(argv)
    if args.build:
        groups = build()
        for group in GROUPS:
            print(f"{group:10} {len(groups[group]):5,} ingredients")
        print(f"Saved to {ALLERGENS_PATH}")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
