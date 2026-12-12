"""backfill market_data_source of existing trades

Revision ID: 2b7d9f3e6a41
Revises: 8e1f4a7c2d95
Create Date: 2026-11-29 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = '2b7d9f3e6a41'
down_revision: Union[str, Sequence[str], None] = '8e1f4a7c2d95'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Trades opened before the column existed were priced from simulated market data (v1)"""
    op.execute("""UPDATE "Trades" SET market_data_source = 'GENERATED' WHERE market_data_source IS NULL""")


def downgrade() -> None:
    """Data-only migration: the backfilled values cannot be told apart from real ones"""
