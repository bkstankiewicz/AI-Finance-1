"""add market_data_source to trades

Revision ID: 8e1f4a7c2d95
Revises: 5d8a2f6c4b17
Create Date: 2026-11-29 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '8e1f4a7c2d95'
down_revision: Union[str, Sequence[str], None] = '5d8a2f6c4b17'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('Trades', sa.Column('market_data_source', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('Trades', 'market_data_source')
