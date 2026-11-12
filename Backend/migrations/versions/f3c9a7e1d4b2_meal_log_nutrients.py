"""more nutrients on meal_logs: fat, carbs, fiber, sugars, sodium, saturated fat, cholesterol

Revision ID: f3c9a7e1d4b2
Revises: e8b3d6a9c214
Create Date: 2026-11-11 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f3c9a7e1d4b2'
down_revision = 'e8b3d6a9c214'
branch_labels = None
depends_on = None

EXTRA_NUTRIENTS = ('fat_g', 'carbs_g', 'fiber_g', 'sugars_g', 'sodium_mg', 'saturated_fat_g', 'cholesterol_mg')


def upgrade():
    # All optional: existing meals keep calories and protein, and the rest read as "not recorded".
    for name in EXTRA_NUTRIENTS:
        op.add_column('meal_logs', sa.Column(name, sa.Float(), nullable=True))
    op.create_check_constraint('ck_meal_logs_nutrients_not_negative', 'meal_logs',
                               ' AND '.join(f'{name} >= 0' for name in EXTRA_NUTRIENTS))


def downgrade():
    # Loses those values; calories and protein are kept.
    op.drop_constraint('ck_meal_logs_nutrients_not_negative', 'meal_logs', type_='check')
    for name in reversed(EXTRA_NUTRIENTS):
        op.drop_column('meal_logs', name)
