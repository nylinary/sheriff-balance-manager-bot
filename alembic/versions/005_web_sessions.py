"""Add web_sessions: who is signed in to the web panel

Revision ID: 005
Revises: 004
Create Date: 2026-12-23
"""

from typing import Sequence, Union

from alembic import op

from bot.models.web_session import WebSession

revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    WebSession.__table__.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.drop_table("web_sessions")
