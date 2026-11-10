from datetime import datetime, timezone

from app.extensions import db
from app.models.foreign_keys import recipe_fk, user_fk
from sqlalchemy.dialects.postgresql import ARRAY
from pgvector.sqlalchemy import Vector


class Recipe(db.Model):
    __tablename__ = "recipes"
    __table_args__ = (
        db.Index("ix_recipes_title_trgm", "title", postgresql_using="gin",
                 postgresql_ops={"title": "gin_trgm_ops"}),
    )

    id = db.Column(db.Integer, primary_key=True)
    owner_id = user_fk(nullable=True, index=True)
    title = db.Column(db.String(512), nullable=False)
    ingredients = db.Column(db.Text, nullable=False)
    directions = db.Column(db.Text, nullable=False)
    link = db.Column(db.Text, nullable=True)

    @staticmethod
    def visible_to(user_id: int | None):
        """SQL condition for the recipes a user may see: shared ones (no owner),
        plus their own. Pass None for someone who isn't logged in."""
        if user_id is None:
            return Recipe.owner_id.is_(None)
        return db.or_(Recipe.owner_id.is_(None), Recipe.owner_id == user_id)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "owner_id": self.owner_id,
            "title": self.title,
            "ingredients": self.ingredients,
            "directions": self.directions,
            "link": self.link,
        }

class RecipeMetadata(db.Model):
    __tablename__ = "recipe_metadata"
    __table_args__ = (
        db.Index("ix_recipe_metadata_canonical_ingredients", "canonical_ingredients", postgresql_using="gin"),
    )

    recipe_id = recipe_fk(primary_key=True)
    canonical_ingredients = db.Column(ARRAY(db.Text), nullable=False)

class RecipeEmbedding(db.Model):
    __tablename__ = "recipe_embeddings"
    __table_args__ = (
        db.Index("ix_recipe_embeddings_embedding", "embedding", postgresql_using="hnsw",
                 postgresql_ops={"embedding": "vector_cosine_ops"}),
    )

    recipe_id = recipe_fk(primary_key=True)
    embedding = db.Column(Vector(384), nullable=False)
