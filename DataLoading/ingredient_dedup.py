import pandas as pd
import numpy as np
import os
import json
import hashlib
import argparse
from ingredient_cleanup import VECTOR_FILE, NAMES_FILE, COUNTS_FILE, normalize_name  # also loads .env

MAPPING_FILE = "ingredient_mapping.csv"
PAIRS_FILE = "canonical_pairs.csv"
STOPLIST_FILE = "ingredient_stoplist.txt"

def load_stoplist():
    """
    Names to remove outright, one per line (# starts a comment). Entries are cleaned with
    normalize_name so they match however they're typed. Applied here rather than in
    ingredient_cleanup.py, so editing the list never requires re-embedding.
    """
    if not os.path.exists(STOPLIST_FILE):
        return set()
    with open(STOPLIST_FILE, encoding="utf-8") as f:
        entries = (line.split("#", 1)[0].strip() for line in f)
        return {normalize_name(e) for e in entries if e} - {""}

def load_inputs():
    """
    Load the ingredient names, counts, and vectors saved by ingredient_cleanup.py,
    and check that the vectors are complete and line up with the names.
    """
    with open(NAMES_FILE, encoding="utf-8") as f:
        names = json.load(f)
    with open(COUNTS_FILE, encoding="utf-8") as f:
        counts = np.asarray(json.load(f))
    with open(VECTOR_FILE + ".progress.json") as f:
        progress = json.load(f)

    digest = hashlib.md5("\n".join(names).encode("utf-8")).hexdigest()
    if progress.get("hash") != digest or progress.get("done") != len(names):
        raise RuntimeError("Vectors are incomplete or don't match the ingredient list. "
                           "Run ingredient_cleanup.py --embed to finish embedding.")
    vectors = np.load(VECTOR_FILE, mmap_mode="r")
    return names, counts, vectors

def unit(x):
    """Scale rows to unit length so a dot product is cosine similarity."""
    x = np.asarray(x, dtype=np.float32)
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-12)

def match_to_canonical(vectors, canon_idx, chunk_size=20_000):
    """
    For every ingredient, find the most similar canonical ingredient.
    Returns the index (into the full name list) of that canonical, and the cosine similarity.
    """
    C = unit(vectors[canon_idx])
    n = len(vectors)
    match = np.empty(n, dtype=np.int64)
    sim = np.empty(n, dtype=np.float32)
    for i in range(0, n, chunk_size):
        s = unit(vectors[i:i + chunk_size]) @ C.T
        best = s.argmax(axis=1)
        match[i:i + len(best)] = canon_idx[best]
        sim[i:i + len(best)] = s[np.arange(len(best)), best]
    # canonical names always map to themselves
    match[canon_idx] = canon_idx
    sim[canon_idx] = 1.0
    return match, sim

def write_canonical_pairs(names, counts, vectors, canon_idx, threshold):
    """
    Write pairs of canonical ingredients that look like the same thing (e.g. "onion" / "onions").
    These are not merged automatically, since near-identical embeddings can still be different
    ingredients ("salted butter" / "unsalted butter").
    """
    C = unit(vectors[canon_idx])
    S = np.triu(C @ C.T, k=1)
    a, b = np.where(S >= threshold)
    pairs = pd.DataFrame({
        "name_a": [names[canon_idx[i]] for i in a],
        "count_a": counts[canon_idx[a]],
        "name_b": [names[canon_idx[j]] for j in b],
        "count_b": counts[canon_idx[b]],
        "similarity": S[a, b].round(4),
    }).sort_values("similarity", ascending=False)
    pairs.to_csv(PAIRS_FILE, index=False)
    print(f"Wrote {len(pairs)} similar canonical pairs to {PAIRS_FILE} for review.")

def rewrite_csv(in_path, out_path, mapping, chunk_size=100_000):
    """
    Copy the recipe CSV, rewriting only the NER column. Every other column is read and
    written back as plain text so it comes out unchanged.
    """
    def rewrite_ner(raw):
        try:
            items = json.loads(raw)
        except ValueError:
            return raw  # malformed or empty, leave as is
        if not isinstance(items, list):
            return raw
        out, seen = [], set()
        for item in items:
            if not isinstance(item, str):
                out.append(item)
                continue
            key = normalize_name(item)  # same cleaning the names list was built with
            if not key:
                continue  # junk ("'s", "______", abbreviations)
            new = mapping.get(key, key)
            if new is None or new in seen:  # dropped, or already listed (e.g. "onion" + "onions")
                continue
            seen.add(new)
            out.append(new)
        return json.dumps(out)

    tmp = out_path + ".tmp"
    rows = 0
    reader = pd.read_csv(in_path, dtype=str, keep_default_na=False, chunksize=chunk_size)
    for k, chunk in enumerate(reader):
        chunk["NER"] = chunk["NER"].map(rewrite_ner)
        chunk.to_csv(tmp, mode="w" if k == 0 else "a", header=k == 0, index=False,
                     encoding="utf-8", lineterminator="\n")
        rows += len(chunk)
        print(f"Rewrote {rows:,} recipes")
    os.replace(tmp, out_path)  # only replace once the whole file is written
    print(f"Wrote {out_path}")

def main(args):
    try:
        names, counts, vectors = load_inputs()
    except (OSError, RuntimeError) as e:
        print(e)
        return

    stoplist = load_stoplist()
    stopped = np.array([n in stoplist for n in names])
    canon_idx = np.where((counts >= args.min_count) & ~stopped)[0]
    print(f"{len(canon_idx):,} canonical ingredients (count >= {args.min_count}) out of {len(names):,}; "
          f"{stopped.sum()} stoplisted.")

    print("Matching ingredients to canonical names...")
    match, sim = match_to_canonical(vectors, canon_idx)
    is_canon = np.zeros(len(names), dtype=bool)
    is_canon[canon_idx] = True
    status = np.where(is_canon, "canonical", np.where(sim >= args.threshold, "mapped", "unmatched"))
    status[stopped] = "stoplisted"

    for s in ("canonical", "mapped", "unmatched", "stoplisted"):
        m = status == s
        print(f"  {s:>10}: {m.sum():>9,} names, {counts[m].sum() / counts.sum():6.1%} of occurrences")

    pd.DataFrame({
        "name": names,
        "count": counts,
        "canonical": [names[i] for i in match],  # nearest canonical, even when unmatched
        "similarity": sim.round(4),
        "status": status,
    }).sort_values("count", ascending=False).to_csv(MAPPING_FILE, index=False)
    print(f"Wrote {MAPPING_FILE} for review.")

    write_canonical_pairs(names, counts, vectors, canon_idx, args.pair_threshold)

    if args.review_only:
        return

    mapping = {names[i]: names[match[i]] for i in np.where(status == "mapped")[0]}
    if args.drop_unmatched:
        mapping.update({names[i]: None for i in np.where(status == "unmatched")[0]})
    mapping.update({name: None for name in stoplist})

    in_path = os.getenv("RECIPE_CSV_PATH")
    out_path = args.out or os.path.splitext(in_path)[0] + "_dedup.csv"
    rewrite_csv(in_path, out_path, mapping)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-count", help="Ingredients appearing at least this often are canonical", type=int, default=100)
    parser.add_argument("--threshold", help="Min cosine similarity to map a name onto a canonical", type=float, default=0.9)
    parser.add_argument("--pair-threshold", help="Min similarity for listing canonical pairs to review", type=float, default=0.9)
    parser.add_argument("--drop-unmatched", help="Remove names with no canonical match instead of keeping them", default=False, action="store_true")
    parser.add_argument("--review-only", help="Write the review CSVs but not the deduplicated recipe CSV", default=False, action="store_true")
    parser.add_argument("--out", help="Output CSV path (default: <input>_dedup.csv)")
    args = parser.parse_args()

    main(args)
