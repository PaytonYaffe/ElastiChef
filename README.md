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
│   │   ├── rag/         # embedder (text -> 384-dim vector)
│   │   └── extensions.py
│   ├── migrations/
│   ├── config.py
│   └── wsgi.py
├── Data Clean/          # ingredient cleanup + dedup scripts (see "Cleaned ingredients")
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

Copy `.env.example` to `.env` in the repo root and fill it in. The backend and the `Data Clean` scripts both search parent folders for `.env`, so one file serves both. The database line should match the Docker container:
```
DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/elastichef
```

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
The API should now be running at `http://localhost:5000`.

## 4. Set up the Frontend (React)
In a separate terminal:
```
cd Frontend
npm install
npm run dev
```
The app should now be running at `http://localhost:5173`.

## Database overview
Models live in `Backend/app/models/`; the schema is built by the migrations in `Backend/migrations/versions/`.

| Table | Columns | Purpose |
|-------|---------|---------|
| `users` | `id`, `username` (unique), `email` (unique), `password_hash`, `created_at` | App accounts |
| `recipe_books` | `user_id` (PK, FK → `users.id`), `recipe_id` (PK, FK → `recipes.id`), `added_at` | Links recipes to users |
| `recipes` | `id`, `title`, `ingredients`, `directions`, `link` | Recipe text as it appears in the source dataset. `ingredients` is the full ingredient lines, quantities included (e.g. `1 c. brown sugar`) |
| `recipe_metadata` | `recipe_id` (PK, FK → `recipes.id`), `canonical_ingredients` (`text[]`) | The recipe's cleaned ingredient names (see below), used for filtering |
| `recipe_embeddings` | `recipe_id` (PK, FK → `recipes.id`), `embedding` (`vector(384)`) | One embedding per recipe for semantic search |

`recipe_metadata` and `recipe_embeddings` are one-to-one with `recipes`, keyed by `recipe_id`.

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

**Embeddings.** Vectors come from `sentence-transformers/all-MiniLM-L6-v2` (`Backend/app/rag/embedder.py`), which outputs 384 dimensions, L2-normalized. The column width, the model, and `EMBEDDING_DIM` in `.env` must all agree. Changing the model means a new migration and re-embedding every row.

### Cleaned ingredients
The source dataset's `NER` column lists each recipe's ingredient names, but they're noisy: the same ingredient appears under many spellings (`jalapenos` / `jalapeños`, `chinese five-spice` / `chinese five spice`, `raisin` / `raisins`), plus junk like `'s`, `______`, and `tbsp`. The scripts in `Data Clean/` reduce this to a consistent vocabulary, which is what `recipe_metadata.canonical_ingredients` is meant to hold.

1. **`ingredient_cleanup.py`** — normalizes every name: repairs broken encoding (`Â¾` → `¾`), strips accents, removes digits/fractions/punctuation, and drops names with fewer than 3 letters or no vowels (abbreviations like `tbsp`, `pkg`; `msg` is kept). Counts how often each name appears, plots the frequency falloff, and embeds each unique name via a local LM Studio server.
2. **`ingredient_dedup.py`** — names appearing in at least 100 recipes (~4.7k names, ~96% of all ingredient mentions) become the **canonical** vocabulary. Every rarer name is mapped to its most similar canonical name if cosine similarity is ≥ 0.9; otherwise it's kept as is. Names listed in `ingredient_stoplist.txt` are removed. The script writes a copy of the recipe CSV with only the `NER` column rewritten (`<input>_dedup.csv`), plus review files: `ingredient_mapping.csv` (every name → canonical, with similarity) and `canonical_pairs.csv` (canonical names that may still be duplicates, not merged automatically).

Run both from `Data Clean/`. They need `RECIPE_CSV_PATH` in `.env`, and `ingredient_cleanup.py --embed` needs LM Studio serving all-MiniLM-L6-v2.

## Notes
- Everyone uses the same Docker credentials, so `DATABASE_URL` matches across machines. They're for local development only — don't reuse them for a deployed database.
- `Backend/venv/`, `Frontend/node_modules/`, and all `.env` files are gitignored
- If you add or change a model, generate a new migration with `flask db migrate -m "description"` before running `flask db upgrade`, and commit the generated file in `Backend/migrations/versions/`.
- Autogenerate doesn't handle pgvector fully: add `import pgvector.sqlalchemy` to generated files that use `Vector`, and check that renamed columns come out as `alter_column(..., new_column_name=...)`, not a drop + add (which deletes the data).
