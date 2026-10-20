"""recipe book folders table, multi-folder saves, and user goals

Revision ID: c3e8a1f05b72
Revises: ffd26ab5dec0
Create Date: 2026-10-19 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3e8a1f05b72'
down_revision = 'ffd26ab5dec0'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('recipe_book_folders',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=512), nullable=False),
    sa.Column('parent_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['parent_id'], ['recipe_book_folders.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'parent_id', 'name', name='uq_recipe_book_folders_sibling_name',
                        postgresql_nulls_not_distinct=True)
    )
    op.create_index('ix_recipe_book_folders_parent_id', 'recipe_book_folders', ['parent_id'], unique=False)

    # recipe_books: (user_id, recipe_id) was the primary key, which allowed one
    # folder per saved recipe. Give rows their own id instead, so the same
    # recipe can have one row per folder.
    op.drop_constraint('recipe_books_pkey', 'recipe_books', type_='primary')
    op.execute('ALTER TABLE recipe_books ADD COLUMN id SERIAL PRIMARY KEY')
    # Only databases migrated before ffd26ab5dec0 stopped adding this column have it.
    op.execute('ALTER TABLE recipe_books DROP COLUMN IF EXISTS folder_path')
    op.add_column('recipe_books', sa.Column('folder_id', sa.Integer(), nullable=True))
    op.create_foreign_key('recipe_books_folder_id_fkey', 'recipe_books', 'recipe_book_folders',
                          ['folder_id'], ['id'], ondelete='CASCADE')
    op.create_unique_constraint('uq_recipe_books_user_recipe_folder', 'recipe_books',
                                ['user_id', 'recipe_id', 'folder_id'], postgresql_nulls_not_distinct=True)
    op.create_index('ix_recipe_books_recipe_id', 'recipe_books', ['recipe_id'], unique=False)
    op.create_index('ix_recipe_books_folder_id', 'recipe_books', ['folder_id'], unique=False)

    op.create_table('user_goals',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('goal_name', sa.String(length=512), nullable=False),
    sa.Column('goal_value', sa.Integer(), nullable=False),
    sa.Column('goal_progress', sa.Integer(), nullable=False),
    sa.Column('progress_date', sa.Date(), nullable=True),
    sa.CheckConstraint('goal_value > 0', name='ck_user_goals_value_positive'),
    sa.CheckConstraint('goal_progress >= 0', name='ck_user_goals_progress_not_negative'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'goal_name')
    )


def downgrade():
    # Loses goals, folders, and which folder each saved recipe was in; a recipe
    # saved in several folders goes back to one row.
    op.drop_table('user_goals')

    op.drop_index('ix_recipe_books_folder_id', table_name='recipe_books')
    op.drop_index('ix_recipe_books_recipe_id', table_name='recipe_books')
    op.drop_constraint('uq_recipe_books_user_recipe_folder', 'recipe_books', type_='unique')
    op.drop_constraint('recipe_books_folder_id_fkey', 'recipe_books', type_='foreignkey')
    op.drop_column('recipe_books', 'folder_id')
    op.execute('DELETE FROM recipe_books a USING recipe_books b '
               'WHERE a.user_id = b.user_id AND a.recipe_id = b.recipe_id AND a.id > b.id')
    op.drop_column('recipe_books', 'id')  # drops the primary key with it
    op.create_primary_key('recipe_books_pkey', 'recipe_books', ['user_id', 'recipe_id'])

    op.drop_index('ix_recipe_book_folders_parent_id', table_name='recipe_book_folders')
    op.drop_table('recipe_book_folders')
