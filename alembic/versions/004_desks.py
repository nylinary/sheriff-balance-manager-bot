"""Add desks: separate accounting per work chat

Revision ID: 004
Revises: 003
Create Date: 2026-12-23
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from bot.models.desk import Desk, DeskMember
from bot.models.schema import ensure_desks_schema

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    Desk.__table__.create(bind, checkfirst=True)
    DeskMember.__table__.create(bind, checkfirst=True)
    ensure_desks_schema(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT count(*) FROM desks")) > 1:
        raise RuntimeError("Several desks exist: a downgrade would merge their data.")
    op.drop_index("ix_operations_desk_operation", "operations")
    op.drop_index("uq_balances_desk_currency", "balances")
    op.drop_column("operations", "desk_id")
    op.drop_column("balances", "desk_id")
    op.create_index(
        "ix_balances_currency_code", "balances", ["currency_code"], unique=True
    )
    op.drop_table("desk_members")
    op.drop_table("desks")
