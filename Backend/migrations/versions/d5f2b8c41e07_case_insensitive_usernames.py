"""case-insensitive unique usernames

Revision ID: d5f2b8c41e07
Revises: c3e8a1f05b72
Create Date: 2026-10-19 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd5f2b8c41e07'
down_revision = 'c3e8a1f05b72'
branch_labels = None
depends_on = None


def upgrade():
    # Fails if two existing accounts differ only in case; rename one first.
    op.create_index('uq_users_username_lower', 'users', [sa.text('lower(username)')], unique=True)


def downgrade():
    op.drop_index('uq_users_username_lower', table_name='users')
