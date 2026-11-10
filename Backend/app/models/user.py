from datetime import date, datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager
from app.models.foreign_keys import folder_fk, ingredient_fk, recipe_fk, user_fk


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)  # salted scrypt; the password itself is never stored

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def to_dict(self) -> dict:
        # never include password_hash
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# Unique regardless of case, which username's own unique=True doesn't cover.
db.Index("uq_users_username_lower", db.func.lower(User.username), unique=True)


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    """Flask-Login calls this with the id from the login cookie on each request."""
    return db.session.get(User, int(user_id))


class RecipeBook(db.Model):
    """A recipe a user saved. Saving it into several folders makes one row per
    folder; folder_id null means saved but not in any folder."""

    __tablename__ = "recipe_books"
    __table_args__ = (
        # NULLS NOT DISTINCT so a recipe can't be saved unfiled twice either
        # (Postgres otherwise treats every null folder_id as different).
        db.UniqueConstraint("user_id", "recipe_id", "folder_id", name="uq_recipe_books_user_recipe_folder",
                            postgresql_nulls_not_distinct=True),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = user_fk(nullable=False)  # indexed by the unique constraint, which leads with it
    recipe_id = recipe_fk(nullable=False, index=True)
    # Must be one of user_id's folders; the database doesn't check that, so the API must.
    folder_id = folder_fk(nullable=True, index=True)
    added_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert


class RecipeBookFolder(db.Model):
    """A folder in a user's recipe book. parent_id null means top level."""

    __tablename__ = "recipe_book_folders"
    __table_args__ = (
        # No two folders with the same name side by side (null parent included).
        db.UniqueConstraint("user_id", "parent_id", "name", name="uq_recipe_book_folders_sibling_name",
                            postgresql_nulls_not_distinct=True),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = user_fk(nullable=False)  # indexed by the unique constraint
    name = db.Column(db.String(512), nullable=False)
    # Must be one of user_id's folders, and must not create a loop; the API checks both.
    parent_id = folder_fk(nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))  # called per insert


# Postgres INTEGER's maximum; progress stops here rather than overflowing.
MAX_GOAL_NUMBER = 2_147_483_647


class UserGoal(db.Model):
    """A daily target, e.g. 2000 calories.

    goal_progress counts toward the day in progress_date. On any later day it
    reads as 0, so progress resets at midnight without anything having to
    run then: the first write of a new day starts again from 0.
    """

    __tablename__ = "user_goals"
    __table_args__ = (
        db.CheckConstraint("goal_value > 0", name="ck_user_goals_value_positive"),
        db.CheckConstraint("goal_progress >= 0", name="ck_user_goals_progress_not_negative"),
    )

    user_id = user_fk(primary_key=True)
    goal_name = db.Column(db.String(512), primary_key=True)
    goal_value = db.Column(db.Integer, nullable=False)
    goal_progress = db.Column(db.Integer, nullable=False, default=0)
    progress_date = db.Column(db.Date, nullable=True)  # null: no progress logged yet

    def progress_on(self, day: date) -> int:
        return self.goal_progress if self.progress_date == day else 0

    def set_progress(self, progress: int, day: date) -> None:
        self.goal_progress = min(max(0, progress), MAX_GOAL_NUMBER)
        self.progress_date = day

    def add_progress(self, amount: int, day: date) -> None:
        self.set_progress(self.progress_on(day) + amount, day)

    def to_dict(self, day: date) -> dict:
        return {
            "name": self.goal_name,
            "value": self.goal_value,
            "progress": self.progress_on(day),
            "date": day.isoformat(),
        }


PREFERENCE_KINDS = ("avoid", "dislike")


class UserIngredientPreference(db.Model):
    """Something a user told us about an ingredient, remembered across sessions:
    "avoid" (an allergy or a rule, never suggest it) or "dislike" (prefer not to).
    One row per user and ingredient, so stating it again changes the kind."""

    __tablename__ = "user_ingredient_preferences"
    __table_args__ = (
        db.CheckConstraint("kind IN ('avoid', 'dislike')", name="ck_user_ingredient_preferences_kind"),
    )

    user_id = user_fk(primary_key=True)
    canonical_ingredient = ingredient_fk(primary_key=True, index=True)
    kind = db.Column(db.String(16), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict:
        return {
            "ingredient": self.canonical_ingredient,
            "kind": self.kind,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
