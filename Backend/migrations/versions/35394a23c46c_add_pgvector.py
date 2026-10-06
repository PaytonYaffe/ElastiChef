"""add pgvector, recipe metadata and embeddings

Revision ID: 35394a23c46c
Revises: a90834cabe96
Create Date: 2026-09-24 20:27:24.245743

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import pgvector.sqlalchemy

# revision identifiers, used by Alembic.
revision = '35394a23c46c'
down_revision = 'a90834cabe96'
branch_labels = None
depends_on = None


def upgrade():
    # needs the pgvector binaries on the server (the docker-compose image has them)
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table('recipe_embeddings',
    sa.Column('recipe_id', sa.Integer(), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
    sa.ForeignKeyConstraint(['recipe_id'], ['recipes.id'], ),
    sa.PrimaryKeyConstraint('recipe_id')
    )
    op.create_table('recipe_metadata',
    sa.Column('recipe_id', sa.Integer(), nullable=False),
    sa.Column('canonical_ingredients', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.ForeignKeyConstraint(['recipe_id'], ['recipes.id'], ),
    sa.PrimaryKeyConstraint('recipe_id')
    )
    with op.batch_alter_table('recipes', schema=None) as batch_op:
        # a rename, not drop + add, so existing text is kept
        batch_op.alter_column('instructions', new_column_name='directions')
        batch_op.add_column(sa.Column('link', sa.String(length=255), nullable=True))
        batch_op.drop_constraint(batch_op.f('recipes_user_id_fkey'), type_='foreignkey')
        batch_op.drop_column('user_id')
        batch_op.drop_column('created_at')

    # approximate nearest-neighbor search by cosine distance (the `<=>` operator)
    op.create_index(
        'ix_recipe_embeddings_embedding',
        'recipe_embeddings',
        ['embedding'],
        postgresql_using='hnsw',
        postgresql_ops={'embedding': 'vector_cosine_ops'},
    )
    # array containment/overlap queries (`@>`, `&&`) on cleaned ingredient names
    op.create_index(
        'ix_recipe_metadata_canonical_ingredients',
        'recipe_metadata',
        ['canonical_ingredients'],
        postgresql_using='gin',
    )


def downgrade():
    op.drop_index('ix_recipe_metadata_canonical_ingredients', table_name='recipe_metadata')
    op.drop_index('ix_recipe_embeddings_embedding', table_name='recipe_embeddings')

    # user_id comes back nullable: recipes created after the upgrade have no owner to restore
    with op.batch_alter_table('recipes', schema=None) as batch_op:
        batch_op.add_column(sa.Column('created_at', postgresql.TIMESTAMP(), autoincrement=False, nullable=True))
        batch_op.add_column(sa.Column('user_id', sa.INTEGER(), autoincrement=False, nullable=True))
        batch_op.create_foreign_key(batch_op.f('recipes_user_id_fkey'), 'users', ['user_id'], ['id'])
        batch_op.drop_column('link')
        batch_op.alter_column('directions', new_column_name='instructions')

    op.drop_table('recipe_metadata')
    op.drop_table('recipe_embeddings')
    # the vector extension is left installed; other databases or tables may use it
