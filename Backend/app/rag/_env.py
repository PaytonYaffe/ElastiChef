"""Environment parsing shared by the RAG modules.

Private to `app.rag`. Both the embedder and the generator read their tuning
from the environment and must tolerate the same junk: a blank value, a stray
quote, a half-edited `.env` line. A malformed value falls back to the default
rather than raising at import time, which would take down the whole app over
one bad line.

Importing this module loads `.env`, so every `app.rag` module gets it by
importing from here rather than repeating the dotenv dance.
"""

from __future__ import annotations

import os

try:  # optional: lets `.env` work without making dotenv a hard dependency
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - exercised only in a bare install
    pass


def _env_int(name: str, default: int) -> int:
    """Read an int from the environment, ignoring blanks and junk."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    """Read a float from the environment, ignoring blanks and junk."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default
