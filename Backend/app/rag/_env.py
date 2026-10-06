"""Helpers for reading settings from .env.

Importing this file loads .env. If a setting is blank or invalid,
the default is used instead of crashing the app.
"""

from __future__ import annotations

import os

try:  # python-dotenv is optional
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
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
