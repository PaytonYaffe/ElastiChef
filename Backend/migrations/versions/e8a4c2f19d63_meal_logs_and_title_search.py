"""meal_logs table and trigram index for recipe title search

Revision ID: e8a4c2f19d63
Revises: d5f2b8c41e07
Create Date: 2026-10-20

CHECK BEFORE RUNNING: down_revision must be your current head. Run
`flask db heads`; if it prints something other than d5f2b8c41e07, put that id
in down_revision below.

Building the trigram index over ~2M titles takes a minute or so.
"""

from alembic import op
import sqlalchemy as sa


revision = "e8a4c2f19d63"
down_revision = "d5f2b8c41e07"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "meal_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("recipe_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("calories", sa.Integer(), nullable=False),
        sa.Column("protein_g", sa.Integer(), nullable=False),
        sa.Column("meal_type", sa.String(length=16), nullable=False),
        sa.Column("eaten_on", sa.Date(), nullable=False),
        sa.Column("logged_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("calories >= 0", name="ck_meal_logs_calories_not_negative"),
        sa.CheckConstraint("protein_g >= 0", name="ck_meal_logs_protein_not_negative"),
        sa.CheckConstraint("meal_type IN ('breakfast', 'lunch', 'dinner', 'snack')",
                           name="ck_meal_logs_meal_type"),
        sa.ForeignKeyConstraint(["recipe_id"], ["recipes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_meal_logs_user_day", "meal_logs", ["user_id", "eaten_on"])
    op.create_index("ix_meal_logs_recipe_id", "meal_logs", ["recipe_id"])

    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_index("ix_recipes_title_trgm", "recipes", ["title"], postgresql_using="gin",
                    postgresql_ops={"title": "gin_trgm_ops"})


def downgrade():
    op.drop_index("ix_recipes_title_trgm", table_name="recipes")
    # pg_trgm is left installed; dropping it could break anything else using it.
    op.drop_index("ix_meal_logs_recipe_id", table_name="meal_logs")
    op.drop_index("ix_meal_logs_user_day", table_name="meal_logs")
    op.drop_table("meal_logs")