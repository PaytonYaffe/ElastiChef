import pandas as pd
import numpy as np
import os
import json
import time
import hashlib
import argparse
import re
import unicodedata
from collections import Counter
from functools import lru_cache
import ftfy
from openai import OpenAI
from sklearn.cluster import HDBSCAN
from sklearn.preprocessing import normalize
import umap
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from dotenv import load_dotenv

load_dotenv()  # searches parent folders for a .env file

VECTOR_FILE = "ingredient_vectors.npy"
NAMES_FILE = "ingredient_names.json"
COUNTS_FILE = "ingredient_counts.json"  # occurrence counts, aligned with NAMES_FILE

MIN_LETTERS = 3
NO_VOWEL_KEEP = {"msg"}  # real ingredients that would otherwise fail the vowel filter

@lru_cache(maxsize=None)  # the same raw strings repeat millions of times across recipes
def normalize_name(raw):
    """
    Clean one raw ingredient name. Returns "" for anything that should be discarded.
    - repair mojibake ("Â¾" -> "¾") and strip accents ("jalapeños" -> "jalapenos")
    - drop apostrophes so possessives stay one word ("baker's" -> "bakers")
    - turn digits, fractions, and punctuation into spaces ("five-spice" -> "five spice")
    - discard names with fewer than MIN_LETTERS letters ("'s", "______")
    - discard names with no vowels, which are abbreviations ("tbsp", "pkg", "lb")
    """
    s = unicodedata.normalize("NFKD", ftfy.fix_text(raw).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"['’`]", "", s)
    s = " ".join(re.sub(r"[^a-z]+", " ", s).split())
    if len(s.replace(" ", "")) < MIN_LETTERS:
        return ""
    if not re.search(r"[aeiouy]", s) and s not in NO_VOWEL_KEEP:
        return ""
    return s

def load_recipe_data(file_path):
    """
    Load recipe data from a CSV file.

    The NER column holds a JSON list of ingredient names per recipe, so each list is
    split into single names, cleaned with normalize_name, and counted across all recipes.

    Parameters:
    file_path (str): The path to the CSV file containing recipe data.

    Returns:
    ingredient_list: Sorted list of unique ingredient strings to embed.
    counts: Number of times each ingredient appears, aligned with ingredient_list.
    """
    print("Loading recipe data...")
    counts = Counter()
    try:
        # only the NER column, in chunks, so the multi-GB CSV never sits in memory
        for chunk in pd.read_csv(file_path, usecols=["NER"], chunksize=200_000):
            for raw in chunk["NER"].dropna():
                try:
                    counts.update(normalize_name(n) for n in json.loads(raw) if isinstance(n, str))
                except ValueError:
                    continue  # malformed row, skip it
    except ValueError:
        print("'NER' column is missing.")
        return [], []
    except Exception as e:
        print(f"Error loading data: {e}")
        return [], []
    counts.pop("", None)
    print(f"Recipe data loaded successfully: {len(counts)} unique ingredients.")

    names = sorted(counts)  # sorted so the order is stable between runs (needed for resume)
    return names, [counts[n] for n in names]

def plot_counts(ingredients, counts, thresholds=(1, 2, 3, 5, 10, 25, 50, 100, 500, 1000)):
    """
    Show how ingredient frequency falls off: count by rank (log-log), and the share of all
    ingredient occurrences covered by the top-k names. Also prints a threshold table.
    """
    counts = np.asarray(counts)
    order = np.argsort(counts, kind="stable")[::-1]
    sorted_counts = counts[order]
    coverage = np.cumsum(sorted_counts) / sorted_counts.sum()

    print(f"\n{'min count':>10} {'names kept':>12} {'% of names':>11} {'% of occurrences':>17}")
    for t in thresholds:
        k = int((counts >= t).sum())
        cov = coverage[k - 1] if k else 0.0
        print(f"{t:>10} {k:>12,} {k / len(counts):>11.1%} {cov:>17.1%}")
    print()

    # log-spaced ranks keep the plot light while still showing the whole curve
    ranks = np.unique(np.geomspace(1, len(counts), 3000).astype(int)) - 1
    hover = [ingredients[order[r]] for r in ranks]

    fig = make_subplots(rows=1, cols=2, subplot_titles=(
        "Occurrences by rank", "Share of occurrences covered by top-k names"))
    fig.add_trace(go.Scattergl(
        x=ranks + 1, y=sorted_counts[ranks], mode="lines", text=hover,
        hovertemplate="%{text}<br>rank %{x:,}<br>count %{y:,}<extra></extra>",
    ), row=1, col=1)
    fig.add_trace(go.Scattergl(
        x=ranks + 1, y=coverage[ranks] * 100, mode="lines", text=sorted_counts[ranks],
        hovertemplate="top %{x:,} names<br>%{y:.1f}% of occurrences<br>(count ≥ %{text:,})<extra></extra>",
    ), row=1, col=2)
    fig.update_xaxes(type="log", title_text="rank")
    fig.update_yaxes(type="log", title_text="count", row=1, col=1)
    fig.update_yaxes(title_text="% of occurrences", range=[0, 100], row=1, col=2)
    fig.update_layout(showlegend=False, template="plotly_white")
    return fig

def embed_all(client, model, ingredients_list, vector_file, batch_size=256, checkpoint_every=50, overwrite=False):
    """
    Send input to local embedding model at client for embedding.
    Writes vectors straight into a float32 memory-mapped .npy file, and records progress
    in a sidecar file so an interrupted run resumes where it stopped.
    """
    n = len(ingredients_list)
    progress_file = vector_file + ".progress.json"
    digest = hashlib.md5("\n".join(ingredients_list).encode("utf-8")).hexdigest()

    def embed_batch(batch, retries=3):
        for attempt in range(retries):
            try:
                resp = client.embeddings.create(model=model, input=batch)
                return [d.embedding for d in resp.data]
            except Exception as e:
                print(f"Error embedding data (attempt {attempt + 1}/{retries}): {e}")
                time.sleep(2 * (attempt + 1))
        # skipping a batch would misalign vectors with the ingredient list
        raise RuntimeError("Failed to embed batch after retries.")

    def save_progress(done):
        tmp = progress_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"done": done, "n": n, "hash": digest}, f)
        os.replace(tmp, progress_file)  # atomic, so a crash can't leave a half-written file

    done = 0
    vectors = None
    if not overwrite and os.path.exists(vector_file) and os.path.exists(progress_file):
        with open(progress_file) as f:
            progress = json.load(f)
        if progress.get("n") != n or progress.get("hash") != digest:
            raise RuntimeError("Existing vectors don't match the current ingredient list. "
                               "Re-run with the --overwrite flag to start over.")
        done = progress["done"]
        if done >= n:
            print("All ingredients are already embedded.")
            return
        print(f"Resuming from ingredient {done}/{n}.")
        vectors = np.load(vector_file, mmap_mode="r+")

    if vectors is None:
        dim = len(embed_batch(ingredients_list[:1])[0])
        vectors = np.lib.format.open_memmap(vector_file, mode="w+", dtype=np.float32, shape=(n, dim))
        save_progress(0)

    def checkpoint():
        vectors.flush()
        save_progress(done)

    batches = 0
    try:
        for i in range(done, n, batch_size):
            batch = ingredients_list[i:i + batch_size]
            vectors[i:i + len(batch)] = embed_batch(batch)
            done = i + len(batch)
            batches += 1
            if batches % checkpoint_every == 0:
                checkpoint()
                print(f"Embedded {done}/{n}")
    finally:
        checkpoint()  # also runs on Ctrl+C or a failed batch, so progress is kept
    print(f"Embedded {done}/{n}")

def plot_clusters(vector_file, ingredients, sample_size=200_000, min_cluster_size=30, top_n=20):
    """
    Cluster ingredient vectors using HDBSCAN, reduce to 2D for plotting via umap, then plot.
    Works on a random sample, because UMAP/HDBSCAN on millions of points is too slow and heavy on RAM.
    """
    print("Loading ingredient vectors...")
    try:
        vectors = np.load(vector_file, mmap_mode="r")  # stays on disk, only sampled rows are read
    except Exception as e:
        print(f"Error loading ingredient vectors. Try using the --overwrite flag: {e}")
        return None
    if vectors.ndim != 2 or len(vectors) != len(ingredients):
        print(f"Vectors file has shape {vectors.shape} but there are {len(ingredients)} ingredients. "
              "Re-run with the --overwrite flag.")
        return None

    if len(vectors) > sample_size:
        idx = np.sort(np.random.default_rng(42).choice(len(vectors), size=sample_size, replace=False))
        print(f"Sampling {sample_size} of {len(vectors)} ingredients for clustering.")
    else:
        idx = np.arange(len(vectors))
    sample_names = [ingredients[i] for i in idx]
    X = normalize(np.asarray(vectors[idx], dtype=np.float32)) # unit length so Euclidean distance is meaningful

    # reduce to 10 dimensions with UMAP
    print("Reducing to 10 dimensions...")
    reduced = umap.UMAP(
        n_components=10,
        n_neighbors=30, # larger neighborhoods favor broad structure over tiny local clumps
        min_dist=0.0, # pack points tightly for density clustering
        metric='cosine',
        random_state=42,
    ).fit_transform(X)

    # cluster on reduced data
    print("Clustering...")
    labels = HDBSCAN(min_cluster_size=min_cluster_size, min_samples=10).fit_predict(reduced)
    cluster_ids, sizes = np.unique(labels[labels >= 0], return_counts=True)
    print(f"Found {len(cluster_ids)} clusters; {np.mean(labels == -1):.0%} of points are noise.")

    # 2D projection for plotting
    print("Projecting to 2D...")
    xy = umap.UMAP(
        n_components=2,
        min_dist=0.1,
        metric='cosine',
        random_state=42,
    ).fit_transform(X)

    # color only the biggest clusters, named after the member nearest each cluster's center;
    # everything else (small clusters and noise) is drawn first in light gray as background
    group = np.full(len(labels), "other / noise", dtype=object)
    for cid in cluster_ids[np.argsort(sizes)[::-1][:top_n]]:
        members = np.where(labels == cid)[0]
        center = reduced[members].mean(axis=0)
        rep = members[np.argmin(((reduced[members] - center) ** 2).sum(axis=1))]
        group[members] = f"{sample_names[rep]} ({len(members)})"

    df = pd.DataFrame({"x": xy[:, 0], "y": xy[:, 1], "ingredient": sample_names,
                       "cluster": labels, "group": group})
    df = df.sort_values("group", key=lambda s: s != "other / noise", kind="stable")  # gray first, colors on top

    fig = px.scatter(
        df,
        x="x",
        y="y",
        color="group",
        hover_name="ingredient",
        hover_data={"cluster": True, "group": False, "x": False, "y": False},
        color_discrete_map={"other / noise": "lightgray"},
        color_discrete_sequence=px.colors.qualitative.Alphabet,
        render_mode="webgl",  # handles hundreds of thousands of points
    )
    fig.update_traces(marker=dict(size=4, opacity=0.6))
    fig.update_layout(legend_title_text=f"Top {top_n} clusters", template="plotly_white")
    return fig

def main(args):
    if os.path.exists(NAMES_FILE) and os.path.exists(COUNTS_FILE) and not args.overwrite:
        with open(NAMES_FILE, encoding="utf-8") as f:
            ingredients = json.load(f)
        with open(COUNTS_FILE, encoding="utf-8") as f:
            counts = json.load(f)
    else:
        ingredients, counts = load_recipe_data(os.getenv("RECIPE_CSV_PATH"))
        if not ingredients:
            print("No ingredients loaded. Check that RECIPE_CSV_PATH is set and the CSV has a 'NER' column.")
            return
        with open(NAMES_FILE, "w", encoding="utf-8") as f:
            json.dump(ingredients, f)
        with open(COUNTS_FILE, "w", encoding="utf-8") as f:
            json.dump(counts, f)

    plot_counts(ingredients, counts).show()

    if not (args.embed or args.cluster):
        return

    client = OpenAI(base_url="http://localhost:1234/v1", api_key="lmstudio") # key is required but ignored
    model = "text-embedding-all-minilm-l6-v2-embedding"
    try:
        embed_all(client, model, ingredients, VECTOR_FILE, batch_size=args.batch_size, overwrite=args.overwrite)
    except RuntimeError as e:
        print(e)
        return

    if not args.cluster:
        return

    fig = plot_clusters(VECTOR_FILE, ingredients, sample_size=args.sample,
                        min_cluster_size=args.min_cluster_size, top_n=args.top)
    if fig is not None:
        fig.show()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--overwrite", help="Discard saved ingredients/vectors and start over", default=False, action="store_true")
    parser.add_argument("--embed", help="Embed (or resume embedding) the ingredient names", default=False, action="store_true")
    parser.add_argument("--cluster", help="Embed (or resume embedding) and plot HDBSCAN clusters", default=False, action="store_true")
    parser.add_argument("--batch-size", help="Strings per embedding request", type=int, default=256)
    parser.add_argument("--sample", help="Max ingredients to cluster and plot", type=int, default=200_000)
    parser.add_argument("--min-cluster-size", help="Smallest group HDBSCAN will call a cluster", type=int, default=30)
    parser.add_argument("--top", help="How many of the largest clusters get their own color", type=int, default=20)
    args = parser.parse_args()

    main(args)
