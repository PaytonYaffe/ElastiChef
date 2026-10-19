from datetime import datetime, timezone

from app.extensions import db
from app.models.foreign_keys import recipe_fk, user_fk


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert

class RecipeBook(db.Model):
    __tablename__ = "recipe_books"

    user_id = user_fk(primary_key=True)
    recipe_id = recipe_fk(primary_key=True)
    folder_path = db.Column(db.String(512), nullable=True)
    added_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert
