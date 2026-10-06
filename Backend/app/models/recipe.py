from datetime import datetime, timezone

from app.extensions import db
from sqlalchemy.dialects.postgresql import ARRAY
from pgvector.sqlalchemy import Vector


class Recipe(db.Model):
    __tablename__ = "recipes"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(512), nullable=False)
    ingredients = db.Column(db.Text, nullable=False)
    directions = db.Column(db.Text, nullable=False)
    link = db.Column(db.Text, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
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

    recipe_id = db.Column(db.Integer, db.ForeignKey('recipes.id'), primary_key=True)
    canonical_ingredients = db.Column(ARRAY(db.Text), nullable=False)

class RecipeEmbedding(db.Model):
    __tablename__ = "recipe_embeddings"
    __table_args__ = (
        db.Index("ix_recipe_embeddings_embedding", "embedding", postgresql_using="hnsw",
                 postgresql_ops={"embedding": "vector_cosine_ops"}),
    )

    recipe_id = db.Column(db.Integer, db.ForeignKey('recipes.id'), primary_key=True)
    embedding = db.Column(Vector(384), nullable=False)
