import pandas as pd
import os
import io
import csv
import json
import time
import argparse
from sqlalchemy import create_engine
from dotenv import load_dotenv

load_dotenv()  # searches parent folders for a .env file

RECIPE_COLUMNS = ["title", "ingredients", "directions", "link"]
GIN_INDEX = "ix_recipe_metadata_canonical_ingredients"

def pg_text_array(items):
    """
    Format a list of strings as a Postgres text[] literal, e.g. {"onion","garlic"}.
    Every element is quoted, with backslashes and quotes escaped.
    """
    quoted = ('"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"' for s in items)
    return "{" + ",".join(quoted) + "}"

def parse_ner(raw):
    """The NER column holds a JSON list of cleaned ingredient names."""
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    return [s for s in items if isinstance(s, str) and s] if isinstance(items, list) else []

def copy_rows(cur, table, columns, rows, not_null=()):
    """Stream rows into a table with COPY, which is far faster than INSERTs at this scale."""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    buf.seek(0)
    # in CSV mode an unquoted empty field means NULL; FORCE_NOT_NULL reads it as "" instead
    force = f", FORCE_NOT_NULL ({', '.join(not_null)})" if not_null else ""
    cur.copy_expert(f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv{force})", buf)

def load(conn, csv_path, chunk_size, limit):
    """
    Replace the contents of recipes and recipe_metadata with the recipes in csv_path.
    recipes.id is the row's position in the CSV (starting at 1), so later jobs, like
    embedding, can line up with it by reading the same file.
    Everything runs in one transaction: if anything fails, the old data is kept.
    """
    cur = conn.cursor()

    cur.execute("SELECT count(*) FROM recipe_books")
    if cur.fetchone()[0]:
        raise RuntimeError("recipe_books has rows. Reloading would reassign recipe ids and "
                           "break users' saved recipes, so nothing was changed.")
    cur.execute("SELECT count(*) FROM recipe_embeddings")
    if cur.fetchone()[0]:
        print("Note: existing recipe embeddings will be deleted, since recipe ids are reassigned.")

    cur.execute("SET LOCAL maintenance_work_mem = '512MB'")  # speeds up the index rebuild
    # recipe_books is empty (checked above) but must be listed, because it references recipes
    cur.execute("TRUNCATE recipe_books, recipe_embeddings, recipe_metadata, recipes RESTART IDENTITY")
    # rebuilding the GIN index once at the end is much faster than updating it per row
    cur.execute(f"DROP INDEX IF EXISTS {GIN_INDEX}")

    loaded = 0
    empty_ner = 0
    start = time.time()
    reader = pd.read_csv(csv_path, usecols=RECIPE_COLUMNS + ["NER"], dtype=str,
                         keep_default_na=False, chunksize=chunk_size, nrows=limit)
    for chunk in reader:
        ids = range(loaded + 1, loaded + len(chunk) + 1)
        recipes = zip(ids, *(chunk[c] for c in RECIPE_COLUMNS))
        copy_rows(cur, "recipes", ["id"] + RECIPE_COLUMNS, recipes,
                  not_null=["title", "ingredients", "directions"])  # link stays NULL when empty

        names = [parse_ner(raw) for raw in chunk["NER"]]
        empty_ner += sum(1 for n in names if not n)
        copy_rows(cur, "recipe_metadata", ["recipe_id", "canonical_ingredients"],
                  zip(ids, map(pg_text_array, names)))

        loaded += len(chunk)
        print(f"Loaded {loaded:,} recipes ({time.time() - start:.0f}s)")

    # ids were set explicitly, so move the sequence past them for future inserts
    cur.execute("SELECT setval('recipes_id_seq', GREATEST((SELECT max(id) FROM recipes), 1))")

    print("Rebuilding ingredient index...")
    cur.execute(f"CREATE INDEX {GIN_INDEX} ON recipe_metadata USING gin (canonical_ingredients)")
    # refresh the planner's statistics so queries on the new data pick good plans
    cur.execute("ANALYZE recipes")
    cur.execute("ANALYZE recipe_metadata")
    conn.commit()
    print(f"Done: {loaded:,} recipes in {time.time() - start:.0f}s; "
          f"{empty_ner:,} have no cleaned ingredients.")

def main(args):
    csv_path = args.csv
    if not csv_path:
        recipe_csv = os.getenv("RECIPE_CSV_PATH")
        if not recipe_csv:
            print("Pass --csv, or set RECIPE_CSV_PATH in .env.")
            return
        csv_path = os.path.splitext(recipe_csv)[0] + "_dedup.csv"  # ingredient_dedup.py's default output
    if not os.path.exists(csv_path):
        print(f"{csv_path} not found. Run ingredient_dedup.py first, or pass --csv.")
        return

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL is not set. Add it to .env (see .env.example).")
        return

    print(f"Loading {csv_path}" + (f" (first {args.limit:,} rows)" if args.limit else ""))
    engine = create_engine(database_url)
    conn = engine.raw_connection()  # plain psycopg2 connection, needed for COPY
    try:
        load(conn, csv_path, args.chunk_size, args.limit)
    except Exception as e:
        conn.rollback()
        print(f"Load failed, no changes were made: {e}")
    finally:
        conn.close()
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load the deduplicated recipe CSV into Postgres.")
    parser.add_argument("--csv", help="Recipe CSV to load (default: <RECIPE_CSV_PATH>_dedup.csv)")
    parser.add_argument("--limit", help="Only load the first N recipes, for a trial run", type=int)
    parser.add_argument("--chunk-size", help="Recipes per COPY batch", type=int, default=50_000)
    args = parser.parse_args()

    main(args)
