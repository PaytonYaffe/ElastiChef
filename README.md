# ElastiChef

## Tech Stack
- Frontend: React (Vite)
- Backend: Flask
- Database: PostgreSQL 17 + [pgvector](https://github.com/pgvector/pgvector), run in Docker

## Project Structure
```
ElastiChef/
├── Frontend/            # React app
├── Backend/             # Flask app
│   ├── app/
│   │   ├── models/      # SQLAlchemy models
│   │   ├── routes/      # API endpoints
│   │   ├── rag/         # RAG pipeline (see "Asking questions (RAG)")
│   │   │   ├── embedder.py   # text -> 384-number vector (MiniLM)
│   │   │   ├── retriever.py  # finds recipes (pgvector) + USDA nutrition facts
│   │   │   ├── generator.py  # Gemini writes the answer from those passages
│   │   │   ├── pipeline.py   # answer(): retrieve -> generate
│   │   │   ├── indexer.py    # fills recipe_embeddings
│   │   │   ├── ingredients.py # finds "include"/"exclude" ingredients in a question
│   │   │   ├── allergens.py  # allergen labels for every ingredient (allergens.json)
│   │   │   └── nutrition.py  # per-ingredient nutrition breakdown of a recipe
│   │   ├── memory.py    # what the chatbot knows about a user (favorites, taste)
│   │   └── extensions.py
│   ├── migrations/
│   ├── tests/
│   ├── API.md           # API reference
│   ├── config.py
│   └── wsgi.py
├── DataLoading/         # ingredient cleanup, dedup, recipe loading, and USDA nutrition loading scripts
├── docker-compose.yml   # local Postgres with pgvector
└── README.md
```

## Prerequisites
Install these before starting:
- [Node.js](https://nodejs.org/) (includes npm)
- [Python 3.11+](https://www.python.org/downloads/)
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) — runs the database; (Docker is the easiest way to get pgvector on Windows)

## 1. Clone the repo
```
git clone <repo-url>
cd ElastiChef
```

## 2. Start the database (Docker)
The database is the `pgvector/pgvector:pg17` image: regular PostgreSQL 17 with the pgvector extension built in. A plain PostgreSQL install won't work, because the migrations run `CREATE EXTENSION vector`.

With Docker Desktop running, from the repo root:
```
docker compose up -d
```
The first run downloads the image (~150 MB). Check that it's healthy:
```
docker compose ps
```

Connection details (set in `docker-compose.yml`, local development only):

| Setting  | Value        |
|----------|--------------|
| Host     | `localhost`  |
| Port     | `5432`       |
| Database | `elastichef` |
| User     | `user`       |
| Password | `pass`       |

Everyday commands:
- `docker compose stop` / `docker compose start` — pause and resume; data is kept
- `docker compose down` — remove the container; data is kept in the `pgdata` volume
- `docker compose down -v` — remove the container **and delete all data** (clean reset)
- `docker compose exec db psql -U user -d elastichef` — open a SQL shell

> If port 5432 is already in use (e.g. a native PostgreSQL install), change the mapping in `docker-compose.yml` to `"5433:5432"` and use port `5433` in `DATABASE_URL`.

## 3. Set up the Backend (Flask)
```
cd Backend
python -m venv venv
```
Activate the virtual environment:
- Windows (PowerShell): `.\venv\Scripts\Activate.ps1`
- Mac/Linux: `source venv/bin/activate`

Install dependencies:
```
pip install -r requirements.txt
```

Copy `.env.example` to `.env` in the repo root and fill it in. The backend and the `DataLoading` scripts both search parent folders for `.env`, so one file serves both. The database line should match the Docker container:
```
DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/elastichef
```
Also set:
- `SECRET_KEY` — signs the login cookie; the backend won't start without it. Generate one with `python -c "import secrets; print(secrets.token_hex(32))"`
- `GOAL_TIMEZONE` — daily goals and "today's" meals start over at midnight in this timezone (e.g. `America/New_York`; defaults to `UTC`)

For the RAG pipeline, also set:
- `GEMINI_API_KEY` — free at https://aistudio.google.com/apikey
- `FDC_API_KEY` — USDA nutrition data, free at https://fdc.nal.usda.gov/api-key-signup (without it, a heavily rate-limited `DEMO_KEY` is used)

Run the database migrations:
```
$env:FLASK_APP = "wsgi.py"     # Windows PowerShell
export FLASK_APP=wsgi.py       # Mac/Linux

flask db upgrade
```

Run the backend:
```
flask run
```
The API should now be running at `http://localhost:5000`. Endpoints are documented in [`Backend/API.md`](Backend/API.md); meal logging (`/api/meals`), recommendations, and the nutrition breakdown are described in the docstrings of their route modules in `Backend/app/routes/` and in the sections below.

## 4. Set up the Frontend (React)
In a separate terminal:
```
cd Frontend
npm install
npm run dev
```
The app should now be running at `http://localhost:5173`.

The daily tracker shows today's calories from carbohydrates, protein, and fat
(4, 4, and 9 calories per gram, respectively). The chart includes only meals
with all three values supplied; enter zero for a macronutrient that is absent.
Carbohydrate and fat values for today's meals are stored in the current browser
tab, not on the server. They survive refresh but are lost when the tab closes
and are not saved for past meals. Older or incomplete meals remain in the log and
calorie/protein totals but are excluded from the chart. These calculated
calories may differ from logged calories. When logging a meal
manually or from a recipe card, choose breakfast, lunch, dinner, or snack and
optionally select a past date; leaving the date blank uses the server's current
day. Meals logged for past dates are saved but do not appear in today's totals
or chart.

## 5. Load recipes and build the search index
Recipes are loaded from the cleaned recipe CSV (too big for git; get it from the team, or build it with the scripts in "Cleaned ingredients"). Point `RECIPE_CSV_PATH` in `.env` at it, or pass `--csv <file>`. From `DataLoading/`:
```
python load_recipes.py --limit 5000     # leave out --limit to load everything
```
Then turn each recipe into a vector, from `Backend/`:
```
python -m app.rag.indexer --limit 5000  # leave out --limit to index everything
```
- It skips recipes that already have a vector, so you can stop it and run it again.
- The full dataset (~2M recipes) takes hours on a CPU. On an NVIDIA GPU, set `EMBEDDING_DEVICE=cuda` in `.env` (needs a CUDA build of PyTorch).
- Re-running `load_recipes.py` renumbers recipes and deletes all vectors, so run the indexer again afterwards.
- If you change `recipe_to_passage()` in `retriever.py` (what text gets embedded), re-run with `--reindex`.

## 6. Load USDA nutrition facts
With recipes loaded, fill `canonical_ingredients` (every ingredient name used by at least 100 recipes) and `ingredient_nutrients` (the USDA food matched to each, with nutrients per 100 g and portion weights such as 1 cup = 227 g). From `DataLoading/`:
```
python load_usda_nutrients.py                # add --review-only to try it without changing the database
```
- It downloads the USDA Foundation and SR Legacy datasets once (about 14 MB, into `DataLoading/data/usda/`), then takes a couple of minutes. It needs no API key.
- Running it again replaces `ingredient_nutrients`, so it is safe to repeat.
- Every match is written to `usda_matches.csv`, most used ingredients first. Names are matched automatically, so check the ones you care about: to fix one, add a line to `usda_overrides.csv` (ingredient, exact USDA food name) and run the script again.
- Ingredients with no good match ("patience", "topping") get no row, and the nutrient columns are null where USDA lists no value.

## Asking questions (RAG)
`POST /api/ask` answers a question using only recipes and nutrition facts we retrieve:
1. **Find ingredients** named in the question (`ingredients.py`): "chicken and rice but no garlic" → include `chicken`, `rice`; exclude `garlic` and related names (`garlic powder`, `garlic salt`, …).
2. **Embed** the question into a vector (`embedder.py`).
3. **Retrieve** the closest recipes from `recipe_embeddings` by cosine distance (`retriever.py`). Recipes must contain **all** included ingredients (or any, if none have all) and **none** of the excluded ones. USDA nutrition facts are looked up for the included ingredients. If one source fails, the other still answers.
4. **Generate** the answer with Gemini, which may only use those passages and cites them as `[1]`, `[2]` (`generator.py`). If the user is logged in, their daily goals (e.g. protein left today) are given to Gemini to tailor suggestions.

Request:
```json
{ "question": "high-protein dinner with chicken and rice, no garlic" }
```
Response: the answer plus the **top 3 recipes as JSON**, best first. The answer refers to recipes by name (any `[1]`-style citations are removed); each recipe's `n` is its rank among the passages Gemini saw. `calories`/`protein`/`carbs`/`fat` are **per serving** (grams for protein, carbs and fat) (estimates from the nutrition breakdown below); `nutrition` has all nutrients, or is `null` if it couldn't be worked out (e.g. Gemini busy). USDA facts help Gemini write the answer but aren't returned. `link` is `null` when a recipe has none; `goals_used` is `[]` when logged out.
```json
{
  "answer": "Here are dinner recipes featuring chicken and rice: ... Rice With Chicken Or Turkey And Cheese ...",
  "recipes": [
    {
      "n": 1, "id": 102102, "title": "Rice With Chicken Or Turkey And Cheese",
      "description": null, "category": null,
      "ingredients": ["1 onion, chopped", "1 1/2 c. diced chicken or turkey", "..."],
      "directions": ["Measure fat into pan and heat over medium heat.", "..."],
      "link": "http://www.cookbooks.com/Recipe-Details.aspx?id=178341",
      "servings": 6, "calories": 449, "protein": 40.0, "carbs": "...", "fat": "...",
      "nutrition": { "estimated": true, "servings_estimate": 6,
                     "per_serving": { "calories": 449, "protein_g": 40.0, "...": "..." },
                     "totals": { "...": "..." } }
    },
    { "n": 2, "...": "..." },
    { "n": 3, "...": "..." }
  ],
  "ingredients": { "include": ["chicken", "rice"], "exclude": [] },
  "goals_used": [ { "name": "protein", "value": 120, "progress": 70, "date": "2026-10-20" } ],
  "memory": { "used_favorites": false }
}
```
Each question uses 1 Gemini request for the answer, plus 1 per recipe whose nutrition hasn't been worked out yet (done at the same time, and remembered until the server restarts).
Errors return `{ "error": "..." }` with `400` (bad question), `429` (Gemini rate-limited), or `502`/`503` (search or model unavailable).

**Ingredient vocabulary (one-time setup).** Ingredient matching uses the ~4.7k ingredient names that appear in at least 100 recipes. Their vectors are saved outside the repo (`~/.cache/elastichef/ingredient_vectors.npz`). Build them once after loading recipes, from `Backend/` (a few minutes on a CPU):
```
python -m app.rag.ingredients --build
python -m app.rag.ingredients "chicken and rice but no garlic"   # try a message
```
If you skip this, the first question builds it instead (and is slow).

**Allergens.** Excluding a whole major allergen ("allergic to eggs", "dairy free", "lactose intolerant", "nut allergy", "no gluten") also leaves out every ingredient labelled with it in `Backend/app/rag/allergens.json`, so hidden ones are caught: eggs → mayonnaise, meringue, cake mix; milk → butter, cheese, yogurt. A specific product ("no coconut milk", "no egg whites") only excludes that product. The labels cover all 4,701 vocabulary ingredients for the 9 major allergens (milk, eggs, peanuts, tree nuts, wheat, soy, fish, shellfish, sesame); they were made once by Gemini and lean toward "contains" when unsure. Rebuild them with `python -m app.rag.allergens --build` (about 32 Gemini requests).

**Limits.** "No X" works on recipes' cleaned ingredient lists. Allergen labels describe the usual store-bought product, and brands differ; categories like "vegan" aren't understood. So **never present results as allergy-safe**. "No" carries across commas ("no peanuts, almonds") but stops at the end of a sentence. USDA results are filtered by food name only. Gemini uses goals to choose and frame suggestions; for real numbers, see the nutrition breakdown below.

To try Gemini on its own, from `Backend/` (uses 3 Gemini requests): `python -m tests.demo_generator`

### Chatbot memory
For logged-in users (guests too), `/api/ask` uses what we know about them (`app/memory.py`):
- **Favorites.** The user's recipe book. Its average vector is their "taste", which nudges open-ended questions ("what's for dinner?") toward similar recipes (`RETRIEVAL_TASTE_WEIGHT`, default 0.3). Questions that name ingredients aren't nudged. The `/api/ask` response adds `"memory": {"used_favorites": true/false}`.
- **Goals.** Today's progress toward their daily goals (see "Asking questions" above).

```
GET /api/recommendations?k=5   (login required) -> {"recipes": [{"id", "title", "link", "distance"}], "based_on": <saved count>}
```
Recommendations are the recipes closest to the user's taste, minus ones they saved and recipes with the same name. They use no Gemini quota.

**Coming next:**
- **Remembered preferences.** "I'm allergic to peanuts" / "I hate mushrooms" are already detected and left out of *that* answer, but not yet remembered for later ones. The `user_ingredient_preferences` table now exists (see [Database overview](#database-overview)); once the chatbot saves to it, preferences will apply to every later answer and to recommendations.
- **Eating history.** Meals are now logged through `/api/meals` (the `meal_logs` table) but don't feed into the taste yet; they'll be added the same way as favorites.

### Nutrition breakdown
`GET /api/recipes/<id>/nutrition` estimates what each ingredient line adds (`app/rag/nutrition.py`):
1. Each cleaned ingredient name, and each raw line's own words ("evaporated milk"), is looked up in the local `ingredient_nutrients` table (see [section 6](#6-load-usda-nutrition-facts)): its USDA food, nutrients per 100 g, and portion weights ("1 tbsp = 14.2 g"). No API call. Only cleaned names missing from the table (about 7% of ingredient mentions) fall back to the USDA API; those results are cached in `~/.cache/elastichef/usda_foods_v2.json` (outside the repo), so each is looked up once ever. If the table hasn't been loaded, everything comes from the API.
2. Gemini reads each raw line ("1 c. firmly packed brown sugar") and returns, as structured JSON, which food it is and how many **grams** (using the table's portion weights when the unit matches), plus an estimated number of servings. It does no math.
3. Python computes each line's calories, protein, fat, carbs, fiber, sugars and sodium (grams ÷ 100 × per-100 g), the totals, and per-serving values.

```json
{"recipe_id": 1, "title": "No-Bake Nut Cookies", "estimated": true, "servings_estimate": 12,
 "ingredients": [{"line": "1 c. firmly packed brown sugar", "ingredient": "brown sugar",
   "usda_food": "Sugars, brown", "usda_link": "https://fdc.nal.usda.gov/food-details/.../nutrients",
   "grams": 220.0, "calories": 836, "protein_g": 0.3, "fat_g": 0.0, "carbs_g": 215.8,
   "fiber_g": "...", "sugars_g": "...", "sodium_mg": "...", "note": "Assumed 1 cup packed brown sugar = 220 g."}],
 "totals": {"calories": 2165, "...": "..."}, "per_serving": {"calories": 180, "...": "..."},
 "unmatched": ["salt to taste"]}
```
The first request for a recipe uses **1 Gemini request** (plus a USDA API lookup only for ingredients missing from the local table); repeats are free until the server restarts. Lines with no amount ("salt to taste") are listed in `unmatched`, never guessed. Someone else's private recipe answers `404`. **Everything is an estimate:** Gemini's gram conversions, USDA's generic foods, the serving count (it can vary between runs), and dataset lines that lost their fractions ("12 cup" that was "1/2 cup").

## Running tests
From `Backend/`, with the virtual environment active:
```
python -m pytest                 # everything
python -m pytest -m "not live"   # skip tests that call Gemini/USDA (no API quota used)
```
- `db` tests need the Docker database running; they use a separate `elastichef_test` database and skip if it's unavailable.
- `live` tests call Gemini and USDA for real and need the API keys in `.env`.
- `slow` tests load the embedding model (downloads ~90 MB on first run).

Frontend tests use Node's built-in test runner. From `Frontend/`:
```
node --test src/macroStorage.test.js
```

## Database overview
Models live in `Backend/app/models/`; the schema is built by the migrations in `Backend/migrations/versions/`.

| Table | Columns | Purpose |
|-------|---------|---------|
| `users` | `id`, `username` (unique), `email` (unique), `password_hash`, `created_at` | App accounts |
| `recipes` | `id`, `owner_id` (FK → `users.id`, nullable), `title`, `ingredients`, `directions`, `link` | Recipe text as it appears in the source dataset. `ingredients` is the full ingredient lines, quantities included (e.g. `1 c. brown sugar`). `owner_id` is null for shared dataset recipes and set for a user's own private recipes |
| `recipe_books` | `id`, `user_id` (FK → `users.id`), `recipe_id` (FK → `recipes.id`), `folder_id` (FK → `recipe_book_folders.id`, nullable), `added_at` | Recipes a user saved. One row per folder the recipe is in; `folder_id` null means saved but not in any folder |
| `recipe_book_folders` | `id`, `user_id` (FK → `users.id`), `name`, `parent_id` (FK → `recipe_book_folders.id`, nullable), `created_at` | Folders (and subfolders) in a user's recipe book. Sibling folders can't share a name |
| `user_goals` | `user_id` (PK, FK → `users.id`), `goal_name` (PK), `goal_value`, `goal_progress`, `progress_date` | Daily targets (e.g. 2000 calories). Progress only counts for `progress_date`, so it resets at midnight in `GOAL_TIMEZONE` |
| `meal_logs` | `id`, `user_id` (FK → `users.id`), `recipe_id` (FK → `recipes.id`, nullable), `name`, `calories`, `protein_g`, 7 optional nutrient columns (`fat_g`, `carbs_g`, …), `meal_type` (`breakfast`/`lunch`/`dinner`/`snack`), `eaten_on`, `logged_at` | What a user ate, day by day. A null nutrient means not recorded, not zero |
| `recipe_metadata` | `recipe_id` (PK, FK → `recipes.id`), `canonical_ingredients` (`text[]`) | The recipe's cleaned ingredient names (see below), used for filtering |
| `recipe_embeddings` | `recipe_id` (PK, FK → `recipes.id`), `embedding` (`vector(384)`) | One embedding per recipe for semantic search |
| `canonical_ingredients` | `name` (PK), `recipe_count` | Every cleaned ingredient name used by 100+ recipes; filled by `load_usda_nutrients.py` |
| `ingredient_nutrients` | `canonical_ingredient` (PK, FK → `canonical_ingredients.name`), `fdc_id`, `fdc_description`, `data_type`, `match_score`, 9 nutrient columns per 100 g, `portions` (`jsonb`) | The USDA food matched to each ingredient. No row means no good match; a null nutrient means USDA doesn't list it |
| `user_ingredient_preferences` | `user_id` (PK, FK → `users.id`), `canonical_ingredient` (PK, FK → `canonical_ingredients.name`), `kind` (`avoid`/`dislike`), `created_at` | Ingredients a user told us to avoid or that they dislike. Matched by exact name: "peanuts" doesn't cover "peanut butter" |

`recipe_metadata` and `recipe_embeddings` are one-to-one with `recipes`, keyed by `recipe_id`. Deleting a user, recipe, folder, or ingredient deletes the rows that reference it (`ON DELETE CASCADE`).

**Indexes**
- `ix_recipe_embeddings_embedding` — HNSW index, `vector_cosine_ops`. Makes nearest-neighbor search by cosine distance fast. Queries must use the matching operator (`<=>`, or `.cosine_distance()` in SQLAlchemy) for the index to be used:
  ```python
  RecipeEmbedding.query.order_by(RecipeEmbedding.embedding.cosine_distance(query_vec)).limit(10)
  ```
- `ix_recipe_metadata_canonical_ingredients` — GIN index for array queries:
  ```python
  # recipes containing ALL of these (@>)
  RecipeMetadata.query.filter(RecipeMetadata.canonical_ingredients.contains(["onion", "garlic"]))
  # recipes containing ANY of these (&&)
  RecipeMetadata.query.filter(RecipeMetadata.canonical_ingredients.overlap(["onion", "garlic"]))
  ```
- `ix_recipes_title_trgm` — GIN trigram index (`pg_trgm`) on `recipes.title`, so title searches with `ILIKE '%chicken%'` stay fast.
- `ix_meal_logs_user_day` — on `(user_id, eaten_on)`, for a user's meals on a given day or range of days.

**Embeddings.** Vectors come from `sentence-transformers/all-MiniLM-L6-v2` (`Backend/app/rag/embedder.py`), which outputs 384 dimensions, L2-normalized. The column width, the model, and `EMBEDDING_DIM` in `.env` must all agree. Changing the model means a new migration and re-embedding every row.

### Cleaned ingredients
The source dataset's `NER` column lists each recipe's ingredient names, but they're noisy: the same ingredient appears under many spellings (`jalapenos` / `jalapeños`, `chinese five-spice` / `chinese five spice`, `raisin` / `raisins`), plus junk like `'s`, `______`, and `tbsp`. The scripts in `DataLoading/` reduce this to a consistent vocabulary, which is what `recipe_metadata.canonical_ingredients` is meant to hold.

1. **`ingredient_cleanup.py`** — normalizes every name: repairs broken encoding (`Â¾` → `¾`), strips accents, removes digits/fractions/punctuation, and drops names with fewer than 3 letters or no vowels (abbreviations like `tbsp`, `pkg`; `msg` is kept). Counts how often each name appears, plots the frequency falloff, and embeds each unique name via a local LM Studio server.
2. **`ingredient_dedup.py`** — names appearing in at least 100 recipes (~4.7k names, ~96% of all ingredient mentions) become the **canonical** vocabulary. Every rarer name is mapped to its most similar canonical name if cosine similarity is ≥ 0.9; otherwise it's kept as is. Names listed in `ingredient_stoplist.txt` are removed. The script writes a copy of the recipe CSV with only the `NER` column rewritten (`<input>_dedup.csv`), plus review files: `ingredient_mapping.csv` (every name → canonical, with similarity) and `canonical_pairs.csv` (canonical names that may still be duplicates, not merged automatically).

Run both from `DataLoading/`. They need `RECIPE_CSV_PATH` in `.env`, and `ingredient_cleanup.py --embed` needs LM Studio serving all-MiniLM-L6-v2.

## Notes
- Everyone uses the same Docker credentials, so `DATABASE_URL` matches across machines. They're for local development only — don't reuse them for a deployed database.
- `Backend/venv/`, `Frontend/node_modules/`, and all `.env` files are gitignored
- If you add or change a model, generate a new migration with `flask db migrate -m "description"` before running `flask db upgrade`, and commit the generated file in `Backend/migrations/versions/`.
- Autogenerate doesn't handle pgvector fully: add `import pgvector.sqlalchemy` to generated files that use `Vector`, and check that renamed columns come out as `alter_column(..., new_column_name=...)`, not a drop + add (which deletes the data).
