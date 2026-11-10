"""Fill canonical_ingredients and ingredient_nutrients from USDA FoodData Central.

1. canonical_ingredients: every ingredient name used by at least --min-count
   recipes in recipe_metadata.
2. ingredient_nutrients: each of those names is matched to one USDA food, and
   that food's nutrients (per 100 g) and portion weights are stored.

The USDA data comes from the Foundation and SR Legacy downloads (about 14 MB,
fetched once into data/usda/), not the API: the API allows 1,000 requests an
hour, and the same data is in the downloads. Only generic foods are used;
branded foods add lots of near-duplicates.

Matching uses the same MiniLM model as the rest of the project, plus the words
the two names share, because USDA writes names backwards ("Oil, olive, salad or
cooking"). Every match is written to usda_matches.csv for review. To fix one,
add a line to usda_overrides.csv and run this again; it takes a couple of minutes.
"""

import argparse
import csv
import glob
import json
import os
import re
import urllib.request
import zipfile
from dataclasses import dataclass, field

import numpy as np
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()  # searches parent folders for a .env file

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data", "usda")  # data/ is gitignored
OVERRIDES_FILE = os.path.join(HERE, "usda_overrides.csv")
REVIEW_FILE = os.path.join(HERE, "usda_matches.csv")

FDC_DOWNLOADS = "https://fdc.nal.usda.gov/fdc-datasets/"
# (file name pattern, file to download when nothing matches it). To use a newer
# release from https://fdc.nal.usda.gov/download-datasets, put its zip in
# data/usda/ and delete the old one.
DATASETS = (
    ("*sr_legacy_food_json*.zip", "FoodData_Central_sr_legacy_food_json_2018-04.zip"),
    ("*foundation_food_json*.zip", "FoodData_Central_foundation_food_json_2026-10-29.zip"),
)

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

# Column -> USDA nutrient ids, first one the food has wins. Ids are more stable
# than names. Energy and sugars are stored under different ids in the two datasets.
NUTRIENT_IDS = {
    "energy_kcal": (1008, 2047, 2048),
    "protein_g": (1003,),
    "fat_g": (1004,),
    "carbs_g": (1005,),
    "fiber_g": (1079,),
    "sugars_g": (2000, 1063),
    "sodium_mg": (1093,),
    "saturated_fat_g": (1258,),
    "cholesterol_mg": (1253,),
}
NUTRIENT_COLUMNS = tuple(NUTRIENT_IDS)

# Restaurant dishes and baby food are never what a recipe's ingredient means.
SKIP_CATEGORIES = {"Baby Foods", "Fast Foods", "Restaurant Foods"}

# First words of a USDA name that only say what group the food is in, so the
# food's own name comes after the comma: "Spices, cinnamon, ground". Words like
# "oil" are deliberately missing: "Oil, walnut" is not a walnut.
GROUP_WORDS = {
    "spice", "nut", "seed", "sugar", "beverage", "leavening", "agent", "fish", "crustacean",
    "mollusk", "alcoholic", "cereal", "sauce", "soup", "cheese", "pepper", "bean", "pasta",
    "grain", "legume", "vegetable", "fruit",
}

# Words in a USDA name that describe the plain, default form of a food, so they
# don't count against a match.
PLAIN_WORDS = {
    "raw", "fresh", "whole", "regular", "plain", "all", "commercial", "variety", "type",
    "unprepared", "uncooked", "mature", "with", "without", "added", "salt", "salted", "and", "or",
    "includ", "include", "food", "for", "usda", "distribution", "program", "table", "common",
    "year", "round", "average", "unspecified", "ns", "to", "as", "of", "the", "in", "from",
    "made", "style", "form", "grade", "large", "medium", "enriched", "unenriched",
    "vitamin", "d", "a", "c", "skin", "flesh", "edible", "portion",
}

# Words for a changed form of a food. A recipe that says "chicken" doesn't mean
# "Chicken, meatless" or "Chicken, canned", so these count heavily against a
# match unless the ingredient says them too.
ALTERED_WORDS = {
    "meatless", "imitation", "substitute", "vegetarian", "dried", "dehydrated", "powder",
    "powdered", "canned", "frozen", "cooked", "boiled", "baked", "roasted", "fried", "braised",
    "grilled", "broiled", "stewed", "microwaved", "pickled", "smoked", "cured", "low", "lowfat",
    "nonfat", "reduced", "light", "lite", "free", "diet", "sweetened", "concentrate", "mix",
    "juice", "peel", "prepared", "drained", "restaurant", "babyfood", "infant", "puffed",
    "sprouted", "sauteed", "toasted",
}
# ...and these make it a different food altogether.
FAKE_WORDS = {"meatless", "imitation", "substitute", "vegetarian"}

IRREGULAR_PLURALS = {"leaves": "leaf", "loaves": "loaf", "halves": "half", "knives": "knife"}

# How similar (cosine, 0 to 1) the two names must be for a match to be kept. The
# bar is lowest when the food is named after the ingredient's main word, its
# last one ("brown sugar" / "Sugars, brown"), and in between when they share any word.
MIN_SIMILARITY_SHARING_MAIN_WORD = 0.45
MIN_SIMILARITY_SHARING_A_WORD = 0.62
MIN_SIMILARITY_SHARING_NOTHING = 0.72


# --- reading the USDA downloads ---

@dataclass
class Food:
    fdc_id: int
    description: str
    data_type: str  # "SR Legacy" or "Foundation"
    nutrients: dict  # column name -> amount per 100 g
    portions: list   # [{"amount": 1.0, "unit": "cup", "grams": 227.0}, ...]
    tokens: frozenset = field(default_factory=frozenset)     # every word in the name
    head: frozenset = field(default_factory=frozenset)       # the words that name the food itself
    lead: frozenset = field(default_factory=frozenset)       # the words before the first comma
    branded: bool = False


def singular(word):
    """Cheap singular form, so "tomatoes" and "tomato" compare equal. It only has
    to be consistent between the two names, not correct English."""
    if word in IRREGULAR_PLURALS:
        return IRREGULAR_PLURALS[word]
    if len(word) > 3 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("oes"):
        return word[:-2]
    if len(word) > 4 and word.endswith(("ches", "shes", "sses", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us")):
        return word[:-1]
    return word


def words(name):
    """The words of a name, lowercased and singular, in order."""
    return [singular(w) for w in re.findall(r"[a-z]+", name.lower())]


def extract_nutrients(food):
    """Pick our nutrient columns out of one USDA food record (amounts per 100 g).
    A nutrient the food doesn't list is left out."""
    amounts = {}
    for entry in food.get("foodNutrients") or []:
        nutrient = entry.get("nutrient") or {}
        if entry.get("amount") is not None:
            amounts[nutrient.get("id")] = (entry["amount"], str(nutrient.get("unitName", "")).lower())

    out = {}
    for column, ids in NUTRIENT_IDS.items():
        unit = column.rsplit("_", 1)[1]  # the column name ends in its unit
        for nutrient_id in ids:
            amount, found_unit = amounts.get(nutrient_id, (None, None))
            if amount is not None and found_unit == unit:
                # USDA works carbohydrate out as what's left after everything else,
                # which for meat can land a hair below zero
                out[column] = max(0.0, float(amount))
                break
    return out


def extract_portions(food):
    """USDA's measured weights for household amounts, e.g. 1 cup of butter = 227 g.
    SR Legacy puts the unit in `modifier`; Foundation puts it in `measureUnit`."""
    out, seen = [], set()
    for p in sorted(food.get("foodPortions") or [], key=lambda p: p.get("sequenceNumber") or 0):
        grams = p.get("gramWeight")
        if not grams or grams <= 0:
            continue
        unit = (p.get("measureUnit") or {}).get("name") or ""
        if unit.lower() == "undetermined":
            unit = ""
        elif unit == "RACC":  # the reference serving size used on nutrition labels
            unit = "serving"
        label = " ".join(part for part in (unit, (p.get("modifier") or "").strip()) if part)
        amount = float(p.get("amount") or 1.0)
        if not label or (amount, label) in seen:
            continue
        seen.add((amount, label))
        out.append({"amount": amount, "unit": label, "grams": float(grams)})
    return out


def make_food(record):
    """Turn one USDA food record into a Food, with the word sets matching needs."""
    description = " ".join(record["description"].split())  # some names contain non-breaking spaces
    segments = [words(s) for s in description.split(",")]
    lead = frozenset(segments[0])
    head = set(lead)
    if lead <= GROUP_WORDS and len(segments) > 1:
        head |= set(segments[1])
    return Food(
        fdc_id=int(record["fdcId"]),
        description=description,
        data_type=record.get("dataType", ""),
        nutrients=extract_nutrients(record),
        portions=extract_portions(record),
        tokens=frozenset(w for s in segments for w in s),
        head=frozenset(head),
        lead=lead,
        # brand names are written in capitals: "KRAFT", "DENNY'S" (but so is "USDA")
        branded=bool(re.search(r"\b(?!USDA)[A-Z][A-Z']{2,}\b", description)),
    )


def download_datasets(data_dir=DATA_DIR):
    """Return the dataset zips in data_dir, downloading any that are missing."""
    os.makedirs(data_dir, exist_ok=True)
    paths = []
    for pattern, default_name in DATASETS:
        found = sorted(glob.glob(os.path.join(data_dir, pattern)))
        if not found:
            path = os.path.join(data_dir, default_name)
            print(f"Downloading {default_name}...")
            urllib.request.urlretrieve(FDC_DOWNLOADS + default_name, path + ".tmp")
            os.replace(path + ".tmp", path)  # only keep a complete download
            found = [path]
        paths.append(found[-1])  # names end in the release date, so the last is the newest
    return paths


def load_foods(zip_paths):
    """Read every usable food from the dataset zips, in the order given."""
    foods = []
    for path in zip_paths:
        with zipfile.ZipFile(path) as z:
            with z.open(z.namelist()[0]) as f:
                records = next(iter(json.load(f).values()))  # one top-level key holding the list
        for record in records:
            if (record.get("foodCategory") or {}).get("description") in SKIP_CATEGORIES:
                continue
            food = make_food(record)
            if "energy_kcal" in food.nutrients:  # a food without calories is no use here
                foods.append(food)
    return foods


# --- matching ingredient names to USDA foods ---

@dataclass
class Match:
    food: Food | None  # None: nothing close enough
    similarity: float | None = None  # cosine similarity of the two names; None for an override
    status: str = "matched"  # "matched", "override", or "no match"
    runner_up: str = ""


def score(ingredient_words, food, similarity):
    """How well a USDA food fits an ingredient name; higher is better.

    Starts from the embedding similarity, then corrects for what it gets wrong on
    short names: "eggs" is closer to "Bread, egg" than to "Egg, whole, raw, fresh".
    """
    wanted = set(ingredient_words)
    main_word = ingredient_words[-1]  # English puts the noun last: "brown sugar"
    shared = len(wanted & food.tokens) / len(wanted)

    if main_word in food.head:
        main = 1.0
    elif main_word in food.tokens:
        main = 0.4
    else:
        main = 0.0

    extra = food.tokens - wanted - PLAIN_WORDS
    # An extra word before the first comma means a different food ("Bread, egg"),
    # unless those words only name the group ("Spices, cinnamon").
    extra_lead = 0 if food.lead <= GROUP_WORDS else len(food.lead & extra)
    extra_rest = extra - food.lead
    altered = len(extra_rest & ALTERED_WORDS)

    return (similarity + 0.30 * main + 0.35 * shared
            - 0.15 * extra_lead - 0.12 * min(altered, 2) - 0.04 * min(len(extra_rest) - altered, 5)
            - (0.30 if extra & FAKE_WORDS else 0.0)
            - (0.10 if food.branded else 0.0)
            + (0.02 if food.data_type == "SR Legacy" else 0.0))  # fuller nutrients and portions


def match_ingredients(names, name_vectors, foods, food_vectors, shortlist=40):
    """Pick the best USDA food for each ingredient name, or none.

    name_vectors and food_vectors are unit-length embeddings of the names and of
    the food descriptions, row for row.
    """
    by_head = {}
    for i, food in enumerate(foods):
        for word in food.head:
            by_head.setdefault(word, []).append(i)

    similarities = np.asarray(name_vectors) @ np.asarray(food_vectors).T
    matches = []
    for name, sims in zip(names, similarities):
        name_words = words(name)
        if not name_words:
            matches.append(Match(None, status="no match"))
            continue
        # the closest foods by meaning, plus every food named after the main word
        nearest = np.argsort(-sims)[:shortlist]
        candidates = set(nearest.tolist()) | set(by_head.get(name_words[-1], ()))
        ranked = sorted(candidates, key=lambda i: (-score(name_words, foods[i], float(sims[i])),
                                                   foods[i].fdc_id))
        best = ranked[0]
        similarity = float(sims[best])
        if name_words[-1] in foods[best].head:
            needed = MIN_SIMILARITY_SHARING_MAIN_WORD
        elif foods[best].tokens & set(name_words):
            needed = MIN_SIMILARITY_SHARING_A_WORD
        else:
            needed = MIN_SIMILARITY_SHARING_NOTHING
        keep = similarity >= needed
        runner_up = foods[ranked[1]].description if len(ranked) > 1 else ""
        matches.append(Match(foods[best] if keep else None, similarity,
                             "matched" if keep else "no match",
                             runner_up if keep else foods[best].description))
    return matches


def load_overrides(path=OVERRIDES_FILE):
    """Hand-picked matches: ingredient -> exact USDA description, or "" for
    "never match this". Lines starting with # are comments."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        rows = csv.DictReader(line for line in f if not line.lstrip().startswith("#"))
        return {row["ingredient"].strip(): (row.get("fdc_description") or "").strip() for row in rows}


def apply_overrides(names, matches, foods, overrides):
    """Replace automatic matches with the hand-picked ones. Returns warnings for
    override lines that don't fit the data."""
    by_description = {}
    for food in foods:  # SR Legacy is listed first and wins when both datasets have the name
        by_description.setdefault(food.description.lower(), food)

    warnings = []
    index = {name: i for i, name in enumerate(names)}
    for ingredient, description in overrides.items():
        if ingredient not in index:
            warnings.append(f"override for {ingredient!r}: not a canonical ingredient")
        elif not description:
            matches[index[ingredient]] = Match(None, status="override")
        elif description.lower() not in by_description:
            warnings.append(f"override for {ingredient!r}: no USDA food named {description!r}")
        else:
            matches[index[ingredient]] = Match(by_description[description.lower()], status="override")
    return warnings


def embed(texts, model=None):
    """Unit-length MiniLM vectors, one row per text."""
    if model is None:
        from sentence_transformers import SentenceTransformer  # slow to import, so only when needed
        model = SentenceTransformer(os.getenv("EMBEDDING_MODEL") or DEFAULT_MODEL,
                                    device=os.getenv("EMBEDDING_DEVICE") or "cpu")
    return model.encode(list(texts), batch_size=128, normalize_embeddings=True,
                        convert_to_numpy=True, show_progress_bar=False)


# --- database ---

def seed_canonical_ingredients(conn, min_count):
    """Add every ingredient name used by at least min_count recipes, and refresh
    the counts of the ones already there. Names are never removed, because user
    preferences point at them. Returns [(name, recipe_count)], most used first."""
    conn.execute(text("""
        INSERT INTO canonical_ingredients (name, recipe_count)
        SELECT name, count(*) FROM recipe_metadata, unnest(canonical_ingredients) AS name
        GROUP BY name HAVING count(*) >= :min_count
        ON CONFLICT (name) DO UPDATE SET recipe_count = EXCLUDED.recipe_count"""),
        {"min_count": min_count})
    rows = conn.execute(text(
        "SELECT name, recipe_count FROM canonical_ingredients ORDER BY recipe_count DESC, name"))
    return [(name, count) for name, count in rows]


def write_nutrients(conn, names, matches):
    """Replace the contents of ingredient_nutrients with these matches."""
    rows = []
    for name, match in zip(names, matches):
        if match.food is None:
            continue
        food = match.food
        rows.append({
            "canonical_ingredient": name,
            "fdc_id": food.fdc_id,
            "fdc_description": food.description,
            "data_type": food.data_type,
            "match_score": match.similarity,
            "portions": json.dumps(food.portions),
            **{column: food.nutrients.get(column) for column in NUTRIENT_COLUMNS},
        })
    conn.execute(text("DELETE FROM ingredient_nutrients"))
    if rows:
        columns = list(rows[0])
        values = ", ".join("CAST(:portions AS jsonb)" if c == "portions" else f":{c}" for c in columns)
        conn.execute(text(
            f"INSERT INTO ingredient_nutrients ({', '.join(columns)}) VALUES ({values})"), rows)
    return len(rows)


def write_review(path, canonical, matches):
    """One line per ingredient, most used first, so the matches that matter most
    are at the top."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(["ingredient", "recipe_count", "status", "similarity",
                      "fdc_description", "data_type", "fdc_id", "energy_kcal", "next_best"])
        for (name, count), m in zip(canonical, matches):
            food = m.food
            out.writerow([
                name, count, m.status,
                "" if m.similarity is None else f"{m.similarity:.3f}",
                food.description if food else "", food.data_type if food else "",
                food.fdc_id if food else "", food.nutrients.get("energy_kcal", "") if food else "",
                m.runner_up,
            ])


def main(args):
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL is not set. Add it to .env (see .env.example).")
        return

    foods = load_foods(download_datasets())
    print(f"{len(foods):,} USDA foods loaded.")

    engine = create_engine(database_url, hide_parameters=True)  # or an error prints every row
    try:
        with engine.begin() as conn:  # one transaction: a failure leaves the tables as they were
            canonical = seed_canonical_ingredients(conn, args.min_count)
            names = [name for name, _ in canonical]
            print(f"{len(names):,} canonical ingredients (used by >= {args.min_count} recipes).")
            if not names:
                print("Nothing to match. Load recipes first with load_recipes.py.")
                return

            print("Embedding names and matching (about a minute on a CPU)...")
            food_vectors = embed(f.description.lower() for f in foods)
            matches = match_ingredients(names, embed(names), foods, food_vectors)
            for warning in apply_overrides(names, matches, foods, load_overrides()):
                print(f"  Warning: {warning}")

            write_review(REVIEW_FILE, canonical, matches)
            matched = sum(1 for m in matches if m.food is not None)
            used = sum(count for (_, count), m in zip(canonical, matches) if m.food is not None)
            print(f"Matched {matched:,} of {len(names):,} ingredients "
                  f"({used / sum(c for _, c in canonical):.1%} of their uses in recipes).")
            print(f"Wrote {REVIEW_FILE} for review.")

            if args.review_only:
                print("--review-only: ingredient_nutrients was not changed.")
                return
            written = write_nutrients(conn, names, matches)
            print(f"Done: {written:,} rows in ingredient_nutrients.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Load USDA nutrition facts for the canonical ingredients into Postgres.")
    parser.add_argument("--min-count", type=int, default=100,
                        help="An ingredient is canonical when at least this many recipes use it")
    parser.add_argument("--review-only", action="store_true",
                        help="Write usda_matches.csv but leave ingredient_nutrients alone")
    main(parser.parse_args())
