"""canonical ingredients, their USDA nutrients, and ingredient preferences

Revision ID: e8b3d6a9c214
Revises: e8a4c2f19d63
Create Date: 2026-11-09 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'e8b3d6a9c214'
down_revision = 'e8a4c2f19d63'
branch_labels = None
depends_on = None

NUTRIENT_COLUMNS = (
    'energy_kcal', 'protein_g', 'fat_g', 'carbs_g', 'fiber_g', 'sugars_g',
    'sodium_mg', 'saturated_fat_g', 'cholesterol_mg',
)


def upgrade():
    # Both ingredient tables start empty; DataLoading/load_usda_nutrients.py fills them.
    op.create_table('canonical_ingredients',
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('recipe_count', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('name')
    )

    op.create_table('ingredient_nutrients',
    sa.Column('canonical_ingredient', sa.Text(), nullable=False),
    sa.Column('fdc_id', sa.Integer(), nullable=False),
    sa.Column('fdc_description', sa.Text(), nullable=False),
    sa.Column('data_type', sa.String(length=32), nullable=False),
    sa.Column('match_score', sa.Float(), nullable=True),
    *[sa.Column(name, sa.Float(), nullable=True) for name in NUTRIENT_COLUMNS],
    sa.Column('portions', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint(' AND '.join(f'{name} >= 0' for name in NUTRIENT_COLUMNS),
                       name='ck_ingredient_nutrients_nutrition_not_negative'),
    sa.ForeignKeyConstraint(['canonical_ingredient'], ['canonical_ingredients.name'],
                            onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('canonical_ingredient')
    )

    op.create_table('user_ingredient_preferences',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('canonical_ingredient', sa.Text(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('avoid', 'dislike')", name='ck_user_ingredient_preferences_kind'),
    sa.ForeignKeyConstraint(['canonical_ingredient'], ['canonical_ingredients.name'],
                            onupdate='CASCADE', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'canonical_ingredient')
    )
    op.create_index('ix_user_ingredient_preferences_canonical_ingredient', 'user_ingredient_preferences',
                    ['canonical_ingredient'], unique=False)


def downgrade():
    # Loses preferences. The ingredient tables can be rebuilt with load_usda_nutrients.py.
    op.drop_index('ix_user_ingredient_preferences_canonical_ingredient', table_name='user_ingredient_preferences')
    op.drop_table('user_ingredient_preferences')
    op.drop_table('ingredient_nutrients')
    op.drop_table('canonical_ingredients')
