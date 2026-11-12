from datetime import datetime, timezone

from app.extensions import db
from app.models.foreign_keys import recipe_fk, user_fk

MEAL_TYPES = ("breakfast", "lunch", "dinner", "snack")

# Optional nutrients beyond calories and protein: the rest of the ones
# ingredient_nutrients stores. Each name ends in its unit; the API uses the same names.
EXTRA_NUTRIENTS = ("fat_g", "carbs_g", "fiber_g", "sugars_g", "sodium_mg", "saturated_fat_g", "cholesterol_mg")


class MealLog(db.Model):
    """One thing a user ate. A day's calorie and protein progress is the sum
    of that day's rows, so deleting a meal corrects the totals by itself."""

    __tablename__ = "meal_logs"
    __table_args__ = (
        # "Today's meals" and the history chart both filter on these two.
        db.Index("ix_meal_logs_user_day", "user_id", "eaten_on"),
        db.CheckConstraint("calories >= 0", name="ck_meal_logs_calories_not_negative"),
        db.CheckConstraint("protein_g >= 0", name="ck_meal_logs_protein_not_negative"),
        db.CheckConstraint(" AND ".join(f"{n} >= 0" for n in EXTRA_NUTRIENTS),
                           name="ck_meal_logs_nutrients_not_negative"),
        db.CheckConstraint(
            "meal_type IN ('breakfast', 'lunch', 'dinner', 'snack')", name="ck_meal_logs_meal_type"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = user_fk(nullable=False)  # leads the index above
    # The recipe it came from, if any. Free-text meals ("protein bar") have none.
    recipe_id = recipe_fk(nullable=True, index=True)
    name = db.Column(db.String(512), nullable=False)
    calories = db.Column(db.Integer, nullable=False, default=0)
    protein_g = db.Column(db.Integer, nullable=False, default=0)
    # Null means not recorded, which is not the same as zero.
    fat_g = db.Column(db.Float, nullable=True)
    carbs_g = db.Column(db.Float, nullable=True)
    fiber_g = db.Column(db.Float, nullable=True)
    sugars_g = db.Column(db.Float, nullable=True)
    sodium_mg = db.Column(db.Float, nullable=True)
    saturated_fat_g = db.Column(db.Float, nullable=True)
    cholesterol_mg = db.Column(db.Float, nullable=True)
    meal_type = db.Column(db.String(16), nullable=False, default="snack")
    # The calendar day in GOAL_TIMEZONE, the same day boundary goals use.
    eaten_on = db.Column(db.Date, nullable=False)
    logged_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "recipe_id": self.recipe_id,
            "name": self.name,
            "calories": self.calories,
            "protein": self.protein_g,
            **{n: getattr(self, n) for n in EXTRA_NUTRIENTS},
            "meal_type": self.meal_type,
            "date": self.eaten_on.isoformat(),
            "logged_at": self.logged_at.isoformat() if self.logged_at else None,
        }