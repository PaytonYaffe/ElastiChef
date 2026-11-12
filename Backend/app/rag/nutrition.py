"""Nutrition breakdown: how much each ingredient adds to a recipe's calories, protein, fat and carbs.

    recipe 42 -> "1 c. firmly packed brown sugar" = 220 g of "Sugars, brown" = 838 kcal, ...

How it works:
  1. Load the recipe's raw ingredient lines and cleaned ingredient names.
  2. Find each ingredient's USDA food, with nutrients per 100 g:
       * first in the local `ingredient_nutrients` table (filled by
         DataLoading/load_usda_nutrients.py), which also has portion weights
         like "1 tbsp = 14.2 g";
       * only for cleaned names missing from that table, the USDA API (its top
         few foods, cached in a file so each name is looked up once, ever).
     If the table is empty (not loaded yet), everything comes from the API.
  3. Gemini reads each raw line and picks which of those foods it is, and how
     many grams the amount is. It does no math.
  4. Python computes each line's contribution: grams / 100 x per-100 g values.

Everything is an estimate: Gemini's gram conversions, USDA's generic foods, and
some dataset lines that lost their fractions ("12 cup" that was "1/2 cup").
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .generator import BaseGenerator, GenerationError, get_generator
from .retriever import (
    RetrievalError,
    UsdaNutritionRetriever,
    _as_lines,
    default_sessionmaker,
    food_nutrients,
    usda_link,
)

# v2: each name maps to a list of candidates (v1 stored only USDA's top hit).
DEFAULT_CACHE_PATH = Path.home() / ".cache" / "elastichef" / "usda_foods_v2.json"
CANDIDATES_PER_INGREDIENT = 5
NUTRIENTS = ("calories", "protein_g", "fat_g", "carbs_g", "fiber_g", "sugars_g", "sodium_mg")
MAX_GRAMS = 10_000  # more than 10 kg for one line is a misread, not a recipe
PORTIONS_SHOWN = 4  # portion weights per food shown to Gemini (keeps the prompt short)

SYSTEM = """\
You read recipe ingredient lines and convert each amount to grams.

For each numbered ingredient line, return:
  * food: the number of the best matching food from the food list, or null if none
    fits. Each ingredient has several candidates: pick the one that matches the
    line itself (e.g. "evaporated milk" -> an evaporated milk, not "Crackers, milk";
    "butter" -> butter, not ghee unless the line says so).
  * grams: the weight in grams of the amount on that line (for the whole recipe),
    or null if the line gives no amount ("salt to taste") or you can't tell.
  * note: a short note on any assumption you made, or null.

Some foods list USDA portion weights after a semicolon, like "1 tbsp = 14.2 g".
When the line's unit is one of those, use that weight. Otherwise use common kitchen
conversions, for example: 1 cup flour = 125 g, 1 cup sugar = 200 g,
1 cup brown sugar (packed) = 220 g, 1 cup milk or water = 240 g, 1 tbsp butter = 14 g,
1 large egg = 50 g, 1 oz = 28 g, 1 lb = 454 g. "c." is cup, "T." or "Tbsp." is
tablespoon, "t." or "tsp." is teaspoon, "pkg." is package (use the size on the line).

Some lines lost their fractions in the source data, so "12 cup" may mean "1/2 cup"
and "14 teaspoon" may mean "1/4 teaspoon". If an amount is implausible for the
ingredient, use the likely intended amount and say so in the note.

Also return servings: how many servings the recipe probably makes, or null if unclear.

Only choose foods from the list. Never invent nutrition numbers: you only give grams."""

SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "line": {"type": "integer"},
                    "food": {"type": ["integer", "null"]},
                    "grams": {"type": ["number", "null"]},
                    "note": {"type": ["string", "null"]},
                },
                "required": ["line", "food", "grams", "note"],
            },
        },
        "servings": {"type": ["integer", "null"]},
    },
    "required": ["lines", "servings"],
}


class NutritionError(RuntimeError):
    """Raised when a breakdown can't be made (e.g. the recipe doesn't exist)."""


class RecipeNotFound(NutritionError):
    pass


@dataclass
class IngredientNutrition:
    """One raw ingredient line and what it adds to the recipe."""

    line: str
    ingredient: str | None = None   # the cleaned name the USDA food was found for
    usda_food: str | None = None
    usda_link: str | None = None
    grams: float | None = None
    calories: float | None = None
    protein_g: float | None = None
    fat_g: float | None = None
    carbs_g: float | None = None
    fiber_g: float | None = None
    sugars_g: float | None = None
    sodium_mg: float | None = None
    note: str | None = None


@dataclass
class NutritionBreakdown:
    recipe_id: int
    title: str
    ingredients: list[IngredientNutrition] = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    servings_estimate: int | None = None
    per_serving: dict | None = None
    unmatched: list[str] = field(default_factory=list)
    estimated: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


class UsdaFoodCache:
    """Remembers which USDA food each ingredient name maps to, in a JSON file."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or os.getenv("USDA_CACHE_PATH") or DEFAULT_CACHE_PATH).expanduser()
        self._lock = threading.Lock()
        self._data: dict | None = None

    def get(self, name: str):
        """(True, food or None) if known, (False, None) if never looked up."""
        data = self._load()
        return (name in data, data.get(name))

    def put(self, name: str, food: dict | None) -> None:
        with self._lock:
            data = self._load()
            data[name] = food
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.path)  # never leaves a half-written file

    def _load(self) -> dict:
        if self._data is None:
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}
        return self._data


_LOCAL_SQL = text("""
    SELECT canonical_ingredient, fdc_id, fdc_description, energy_kcal, protein_g, fat_g,
           carbs_g, fiber_g, sugars_g, sodium_mg, portions
    FROM ingredient_nutrients WHERE canonical_ingredient = ANY(:names)
""")


class LocalFoods:
    """USDA foods from the local `ingredient_nutrients` table: one food per cleaned name.

    `find(names)` returns {name: food} for the names in the table, or None when
    the table can't be used (empty, missing, or the database is down), so the
    caller falls back to the USDA API.
    """

    def __init__(self, sessions: Callable[[], Callable[[], Session]] | None = None) -> None:
        self._sessions = sessions or default_sessionmaker
        self._maker = None
        self._lock = threading.Lock()

    def find(self, names: list[str]) -> dict[str, dict] | None:
        if not names:
            return {}
        try:
            with self._lock:
                if self._maker is None:
                    self._maker = self._sessions()
            with self._maker() as session:
                if not session.execute(text("SELECT EXISTS (SELECT 1 FROM ingredient_nutrients)")).scalar():
                    return None  # not loaded yet
                rows = session.execute(_LOCAL_SQL, {"names": list(names)}).mappings().all()
        except (SQLAlchemyError, RetrievalError):
            return None
        return {row["canonical_ingredient"]: local_food(row) for row in rows}


def local_food(row) -> dict:
    """An ingredient_nutrients row as a food candidate (same shape as the API's)."""
    nutrients = {"calories": row["energy_kcal"]}
    nutrients.update({key: row[key] for key in NUTRIENTS if key != "calories"})
    return {
        "fdc_id": int(row["fdc_id"]),
        "description": row["fdc_description"],
        "nutrients": {k: v for k, v in nutrients.items() if v is not None},
        "portions": list(row["portions"] or []),
    }


class NutritionService:
    """Makes nutrition breakdowns for recipes."""

    def __init__(
        self,
        generator: BaseGenerator | None = None,
        usda: UsdaNutritionRetriever | None = None,
        *,
        session_factory: Callable[[], Session] | None = None,
        cache: UsdaFoodCache | None = None,
        local: LocalFoods | None = None,
        max_cached_recipes: int = 256,
    ) -> None:
        self._generator = generator
        self.usda = usda or UsdaNutritionRetriever()
        self._session_factory = session_factory
        self.foods = cache or UsdaFoodCache()
        self.local = local or LocalFoods()
        self._own_sessions = None
        self._results: OrderedDict[int, NutritionBreakdown] = OrderedDict()
        self._max_cached = max_cached_recipes
        self._lock = threading.Lock()

    @property
    def generator(self) -> BaseGenerator:
        return self._generator or get_generator()

    def _sessions(self):
        """One database connection pool, made on first use (several requests share it)."""
        if self._own_sessions is None:
            with self._lock:
                if self._own_sessions is None:
                    self._own_sessions = default_sessionmaker()
        return self._own_sessions

    def breakdown(self, recipe_id: int) -> NutritionBreakdown:
        """The breakdown for one recipe. Reused if asked again (saves Gemini quota)."""
        with self._lock:
            if recipe_id in self._results:
                self._results.move_to_end(recipe_id)
                return self._results[recipe_id]

        title, lines, names, directions = self._load_recipe(recipe_id)
        # Search both the cleaned names ("milk") and each line's own words
        # ("evaporated milk"): the cleaned names often lose the detail that matters.
        line_words = [t for t in map(search_words, lines) if t]
        foods = self._foods_for(list(dict.fromkeys(names + line_words)), api_names=set(names))
        parsed = self._parse_lines(lines, foods) if lines else {"lines": [], "servings": None}
        # The recipe's own "Makes 6 servings" beats Gemini's guess from the ingredients.
        stated = stated_servings(title, directions)
        if stated:
            parsed = {**parsed, "servings": stated}
        result = self._compute(recipe_id, title, lines, foods, parsed)

        with self._lock:
            self._results[recipe_id] = result
            if len(self._results) > self._max_cached:
                self._results.popitem(last=False)
        return result

    # --- steps ---------------------------------------------------------------

    def _load_recipe(self, recipe_id: int):
        sql = text("""
            SELECT r.title, r.ingredients, r.directions, m.canonical_ingredients
            FROM recipes r LEFT JOIN recipe_metadata m ON m.recipe_id = r.id
            WHERE r.id = :id
        """)
        try:
            if self._session_factory is not None:
                row = self._session_factory().execute(sql, {"id": recipe_id}).first()
            else:
                with self._sessions()() as session:
                    row = session.execute(sql, {"id": recipe_id}).first()
        except SQLAlchemyError as exc:
            raise NutritionError(f"Could not load recipe {recipe_id}: {exc}") from exc
        if row is None:
            raise RecipeNotFound(f"No recipe with id {recipe_id}.")
        return (row.title, _as_lines(row.ingredients), list(row.canonical_ingredients or []),
                _as_lines(getattr(row, "directions", "") or ""))

    def _foods_for(self, names: list[str], api_names: set[str] | None = None) -> list[dict]:
        """USDA food candidates for these names, no duplicates.

        Names in the local table get its one food (with portion weights). The rest
        go to the USDA API (several candidates each, cached in a file), but only if
        they're in `api_names` (the recipe's cleaned names); a line's own words
        ("evaporated milk") are only looked up locally. With no usable local table,
        every name goes to the API.

        Gemini then picks the right candidate for each line, e.g. "1/2 c. evaporated
        milk" -> an evaporated milk rather than plain "milk".
        """
        local = self.local.find(names)
        foods, seen = [], set()
        for name in names:
            if local is not None and name in local:
                candidates = [local[name]]
            elif local is not None and api_names is not None and name not in api_names:
                continue  # a line's words, not in the table: not worth an API call
            else:
                candidates = self._api_foods(name)
            for food in candidates or []:
                if food["fdc_id"] not in seen:
                    seen.add(food["fdc_id"])
                    foods.append({**food, "ingredient": name})
        return foods

    def _api_foods(self, name: str) -> list[dict] | None:
        """USDA API candidates for one name, from the file cache when possible."""
        known, candidates = self.foods.get(name)
        if not known:
            try:
                found = self.usda.find_foods(name, CANDIDATES_PER_INGREDIENT)
            except RetrievalError:
                return None  # USDA down or rate-limited: skip, and don't remember the miss
            candidates = [{
                "fdc_id": int(f["fdcId"]),
                "description": f.get("description", ""),
                "nutrients": food_nutrients(f),
            } for f in found]
            self.foods.put(name, candidates)
        return candidates

    def _parse_lines(self, lines: list[str], foods: list[dict]) -> dict:
        food_list = "\n".join(
            f"{i}. {f['description']} (for \"{f['ingredient']}\"{_portions_text(f)})"
            for i, f in enumerate(foods, start=1)
        ) or "(no foods found)"
        line_list = "\n".join(f"{i}. {line}" for i, line in enumerate(lines, start=1))
        prompt = f"Ingredient lines:\n{line_list}\n\nFood list:\n{food_list}"
        return self.generator.generate_json(SYSTEM, prompt, SCHEMA)

    @staticmethod
    def _compute(recipe_id, title, lines, foods, parsed) -> NutritionBreakdown:
        """Turn Gemini's grams into numbers. All arithmetic happens here, not in Gemini."""
        by_line = {}
        for item in parsed.get("lines") or []:
            if isinstance(item, dict) and isinstance(item.get("line"), int):
                by_line.setdefault(item["line"], item)

        result = NutritionBreakdown(recipe_id=recipe_id, title=title)
        totals = {key: 0.0 for key in NUTRIENTS}
        for number, line in enumerate(lines, start=1):
            item = by_line.get(number, {})
            entry = IngredientNutrition(line=line, note=item.get("note") or None)
            food_index, grams = item.get("food"), item.get("grams")
            food = foods[food_index - 1] if isinstance(food_index, int) and 1 <= food_index <= len(foods) else None
            usable_grams = isinstance(grams, (int, float)) and 0 < grams <= MAX_GRAMS

            if food is None or not usable_grams:
                if not item:
                    entry.note = "Not read."
                result.unmatched.append(line)
            else:
                entry.ingredient = food["ingredient"]
                entry.usda_food = food["description"]
                entry.usda_link = usda_link(food["fdc_id"])
                entry.grams = round(float(grams), 1)
                for key in NUTRIENTS:
                    per_100g = food["nutrients"].get(key)
                    if per_100g is not None:
                        amount = per_100g * float(grams) / 100
                        setattr(entry, key, _round(key, amount))
                        totals[key] += amount
            result.ingredients.append(entry)

        result.totals = {key: _round(key, value) for key, value in totals.items()}
        servings = parsed.get("servings")
        if isinstance(servings, int) and 0 < servings <= 100:
            result.servings_estimate = servings
            result.per_serving = {key: _round(key, value / servings) for key, value in totals.items()}
        return result


# Amount, unit and preparation words, dropped when searching USDA with a raw line.
_LINE_FILLER = frozenset("""
    c cup cups t tsp teaspoon teaspoons tbsp tablespoon tablespoons oz ounce ounces lb lbs
    pound pounds g gram grams kg ml l qt quart pt pint gal pkg package packages can cans jar
    jars box boxes bag bags bottle carton envelope stick sticks slice slices piece pieces
    clove cloves dash pinch large medium small whole fresh firmly packed lightly chopped
    diced sliced minced grated shredded crushed broken softened melted beaten cooked
    drained peeled finely coarsely thinly cut into about or and of to taste for optional
    bite size sized each plus more few
""".split())


_SERVINGS = re.compile(
    r"\b(?:makes|serves|yields?|servings?):?\s+(?:about\s+)?(\d{1,3})(?:\s*(?:-|to)\s*(\d{1,3}))?"
    r"(?:\s+(?:servings|portions|people|persons))?\b|\b(\d{1,3})\s+servings\b",
    re.IGNORECASE,
)


def stated_servings(title: str, directions: list[str]) -> int | None:
    """Servings the recipe itself states ("Makes 6 servings", "Serves 4-6"), or None.

    For a range, the smaller number (bigger, safer portions). Ignores silly values.
    """
    for text_ in [title, *directions]:
        match = _SERVINGS.search(text_ or "")
        if match:
            number = int(match.group(1) or match.group(3))
            if 1 <= number <= 100:
                return number
    return None


def search_words(line: str) -> str:
    """A raw line's food words: "1/2 c. broken nuts (pecans)" -> "nuts pecans"."""
    words = re.findall(r"[a-z]+", line.lower())
    return " ".join(w for w in words if w not in _LINE_FILLER and len(w) > 1)


def _portions_text(food: dict) -> str:
    """'; 1 tbsp = 14.2 g, 1 cup = 227 g' for a food with portion weights, else ''."""
    parts = []
    for p in (food.get("portions") or [])[:PORTIONS_SHOWN]:
        try:
            amount, unit, grams = float(p["amount"]), str(p["unit"]), float(p["grams"])
        except (KeyError, TypeError, ValueError):
            continue
        parts.append(f"{amount:g} {unit} = {grams:g} g")
    return "; " + ", ".join(parts) if parts else ""


def _round(key: str, value: float) -> float:
    """Whole calories and milligrams; grams to one decimal."""
    return round(value) if key in ("calories", "sodium_mg") else round(value, 1)


_default: NutritionService | None = None
_default_lock = threading.Lock()


def get_nutrition_service() -> NutritionService:
    """Return the shared nutrition service, creating it once."""
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = NutritionService()
    return _default


def reset_nutrition_service() -> None:
    """Forget the shared service. Used by tests."""
    global _default

    _default = None
