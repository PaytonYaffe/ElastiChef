"""cascade deletes from recipes and users

Revision ID: b7c41e9a2d10
Revises: 5ae0abe8e6c5
Create Date: 2026-10-19 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7c41e9a2d10'
down_revision = '5ae0abe8e6c5'
branch_labels = None
depends_on = None

# (table, column, referenced table); names are Postgres's defaults, <table>_<column>_fkey
FOREIGN_KEYS = [
    ('recipe_embeddings', 'recipe_id', 'recipes'),
    ('recipe_metadata', 'recipe_id', 'recipes'),
    ('recipe_books', 'recipe_id', 'recipes'),
    ('recipe_books', 'user_id', 'users'),
]


def _recreate_foreign_keys(ondelete):
    for table, column, referent in FOREIGN_KEYS:
        name = f'{table}_{column}_fkey'
        op.drop_constraint(name, table, type_='foreignkey')
        op.create_foreign_key(name, table, referent, [column], ['id'], ondelete=ondelete)


def upgrade():
    _recreate_foreign_keys('CASCADE')


def downgrade():
    _recreate_foreign_keys(None)
