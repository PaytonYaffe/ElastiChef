"""Foreign key columns shared by the models.

Kept apart from recipe.py and user.py so each can reference the other's table
without a circular import; the targets are named as strings, not imported.
"""

from app.extensions import db


def recipe_fk(**kwargs):
    """A column referencing recipes.id. Rows using it are deleted along with their
    recipe (ON DELETE CASCADE), so use this for every reference to a recipe."""
    return db.Column(db.Integer, db.ForeignKey("recipes.id", ondelete="CASCADE"), **kwargs)


def ingredient_fk(**kwargs):
    """A column referencing canonical_ingredients.name. Rows using it are deleted
    along with the ingredient, and follow it if it is renamed."""
    return db.Column(
        db.Text, db.ForeignKey("canonical_ingredients.name", ondelete="CASCADE", onupdate="CASCADE"),
        **kwargs)


def user_fk(**kwargs):
    """A column referencing users.id. Rows using it are deleted along with their
    user (ON DELETE CASCADE), so use this for every reference to a user."""
    return db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), **kwargs)


def folder_fk(**kwargs):
    """A column referencing recipe_book_folders.id. Rows using it are deleted
    along with their folder (ON DELETE CASCADE): deleting a folder deletes its
    subfolders and takes its saved recipes out of it."""
    return db.Column(db.Integer, db.ForeignKey("recipe_book_folders.id", ondelete="CASCADE"), **kwargs)
