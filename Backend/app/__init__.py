"""ElastiChef backend: Flask app factory.

The RAG package (`app.rag`) sits alongside this and deliberately imports no
web framework, so it can be exercised by tests and CLI ingestion without an
app context. Nothing here needs to register it.
"""

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Flask
from config import Config
from app.extensions import db, migrate, cors, login_manager


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY is not set. Add one to .env; see .env.example.")
    try:
        ZoneInfo(app.config["GOAL_TIMEZONE"])
    except (ZoneInfoNotFoundError, ValueError):
        raise RuntimeError(f"GOAL_TIMEZONE {app.config['GOAL_TIMEZONE']!r} isn't a timezone like 'America/Chicago'.")

    db.init_app(app)
    migrate.init_app(app, db)
    cors.init_app(app, origins=["http://localhost:5173"])
    login_manager.init_app(app)

    from app.models import meal, nutrition, recipe, user  # noqa: F401 -- registers models with SQLAlchemy metadata

    from app.routes.auth import bp as auth_bp
    app.register_blueprint(auth_bp)

    from app.routes.goals import bp as goals_bp
    app.register_blueprint(goals_bp)

    from app.routes.health import bp as health_bp
    app.register_blueprint(health_bp)

    from app.routes.llm import bp as llm_bp
    app.register_blueprint(llm_bp)

    from app.routes.recipes import bp as recipes_bp
    app.register_blueprint(recipes_bp)

    from app.routes.nutrition import bp as nutrition_bp
    app.register_blueprint(nutrition_bp)

    from app.routes.recommendations import bp as recommendations_bp
    app.register_blueprint(recommendations_bp)

    from app.routes.recipe_book import bp as recipe_book_bp
    app.register_blueprint(recipe_book_bp)

    from app.routes.meals import bp as meals_bp
    app.register_blueprint(meals_bp)
    return app
