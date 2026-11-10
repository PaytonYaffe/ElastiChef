"""Canonical ingredients and their USDA nutrition facts.

Both tables are filled by DataLoading/load_usda_nutrients.py, not by the app.
"""

from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import JSONB

from app.extensions import db
from app.models.foreign_keys import ingredient_fk

# The nutrition columns of ingredient_nutrients, in display order. Each name ends in its unit.
NUTRIENT_COLUMNS = (
    "energy_kcal", "protein_g", "fat_g", "carbs_g", "fiber_g", "sugars_g",
    "sodium_mg", "saturated_fat_g", "cholesterol_mg",
)


class CanonicalIngredient(db.Model):
    """One ingredient name from the cleaned vocabulary: a name that
    recipe_metadata.canonical_ingredients uses in many recipes. The name is the
    key, so it joins straight onto those arrays."""

    __tablename__ = "canonical_ingredients"

    name = db.Column(db.Text, primary_key=True)
    recipe_count = db.Column(db.Integer, nullable=False)  # recipes using it when last loaded


class IngredientNutrient(db.Model):
    """The USDA food chosen for a canonical ingredient, and its nutrients per
    100 g. An ingredient with no good USDA match has no row."""

    __tablename__ = "ingredient_nutrients"
    __table_args__ = (
        db.CheckConstraint(" AND ".join(f"{column} >= 0" for column in NUTRIENT_COLUMNS),
                           name="ck_ingredient_nutrients_nutrition_not_negative"),
    )

    canonical_ingredient = ingredient_fk(primary_key=True)
    # Which USDA food this is; https://fdc.nal.usda.gov/food-details/<fdc_id>/nutrients
    fdc_id = db.Column(db.Integer, nullable=False)
    fdc_description = db.Column(db.Text, nullable=False)
    data_type = db.Column(db.String(32), nullable=False)  # "SR Legacy" or "Foundation"
    # Cosine similarity of the two names, 0 to 1. Null: picked by hand in usda_overrides.csv.
    match_score = db.Column(db.Float, nullable=True)

    # Amounts per 100 g. Null means USDA doesn't list it, which is not the same as zero.
    energy_kcal = db.Column(db.Float, nullable=True)
    protein_g = db.Column(db.Float, nullable=True)
    fat_g = db.Column(db.Float, nullable=True)
    carbs_g = db.Column(db.Float, nullable=True)
    fiber_g = db.Column(db.Float, nullable=True)
    sugars_g = db.Column(db.Float, nullable=True)
    sodium_mg = db.Column(db.Float, nullable=True)
    saturated_fat_g = db.Column(db.Float, nullable=True)
    cholesterol_mg = db.Column(db.Float, nullable=True)

    # USDA's weights for household amounts: [{"amount": 1.0, "unit": "cup", "grams": 227.0}, ...]
    portions = db.Column(JSONB, nullable=False, default=list, server_default="[]")
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
                           server_default=db.func.now())

    def nutrition(self) -> dict:
        return {column: getattr(self, column) for column in NUTRIENT_COLUMNS}

    def grams_for(self, unit: str, amount: float = 1.0) -> float | None:
        """Weight of `amount` of `unit` ("cup", "tbsp", "large"), or None if USDA
        doesn't list that unit for this food."""
        for portion in self.portions or []:
            if portion["unit"].lower() == unit.lower():
                return amount * portion["grams"] / portion["amount"]
        return None

    def to_dict(self) -> dict:
        return {
            "ingredient": self.canonical_ingredient,
            "fdc_id": self.fdc_id,
            "fdc_description": self.fdc_description,
            "data_type": self.data_type,
            "match_score": self.match_score,
            "per_100g": self.nutrition(),
            "portions": self.portions,
        }
