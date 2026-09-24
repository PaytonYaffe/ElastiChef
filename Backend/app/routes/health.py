"""Liveness and dependency status.

    GET /api/health  ->  {"status": "...", "database": "...", "embedder": "...", "generator": "..."}

Only the database decides the status code: without it nothing works, so it is
a 503. A missing GEMINI_API_KEY only breaks /api/ask, so it reports "degraded"
with a 200 -- teammates without a key still get a healthy app.

The `status()` calls are cheap: neither loads the model nor builds the client.
"""

from flask import Blueprint, current_app, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.rag import get_embedder, get_generator

bp = Blueprint("health", __name__, url_prefix="/api")


def _check_database() -> str:
    try:
        db.session.execute(text("SELECT 1"))
        return "ok"
    except SQLAlchemyError:
        # A failed statement leaves the session unusable for the next request.
        db.session.rollback()
        # The error can carry the connection string: log it, don't ship it.
        current_app.logger.exception("Database health check failed")
        return "unreachable"


def _check(name: str, get_component) -> str:
    # The constructors parse env vars, so a bad value (EMBEDDING_DIM=abc)
    # raises here. Report it rather than 500 the whole endpoint.
    try:
        return get_component().status()
    except Exception:
        current_app.logger.exception("%s health check failed", name)
        return "error: see server log"


@bp.get("/health")
def health():
    database = _check_database()
    embedder = _check("Embedder", get_embedder)
    generator = _check("Generator", get_generator)

    if database != "ok":
        status, code = "down", 503
    elif all(s.startswith("ok") for s in (embedder, generator)):
        status, code = "ok", 200
    else:
        status, code = "degraded", 200

    return jsonify(status=status, database=database, embedder=embedder, generator=generator), code
