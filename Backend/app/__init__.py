"""ElastiChef backend: Flask app factory.

The RAG package (`app.rag`) sits alongside this and deliberately imports no
web framework, so it can be exercised by tests and CLI ingestion without an
app context. Nothing here needs to register it.
"""

from flask import Flask
from config import Config
from app.extensions import db, migrate, cors


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    db.init_app(app)
    migrate.init_app(app, db)
    cors.init_app(app, origins=["http://localhost:5173"])

    from app.models import user, recipe  # noqa: F401 -- registers models with SQLAlchemy metadata

    from app.routes.health import bp as health_bp
    app.register_blueprint(health_bp)

    from app.routes.llm import bp as llm_bp
    app.register_blueprint(llm_bp)

    from app.routes.recipes import bp as recipes_bp
    app.register_blueprint(recipes_bp)

    return app
