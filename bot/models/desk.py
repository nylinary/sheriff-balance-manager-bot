from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from bot.models.base import Base


class DeskRole(str, enum.Enum):
    admin = "admin"
    employee = "employee"


class Desk(Base):
    """A cash desk: a work chat plus an optional admin chat with its own accounting."""

    __tablename__ = "desks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    work_chat_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, nullable=True
    )
    admin_chat_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, nullable=True
    )
    # When true, only listed members (and admins) may record operations.
    members_only: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DeskMember(Base):
    """A person's role in one desk.

    Can be added by username before the bot has ever seen the person; telegram_id is
    filled in on first contact, and from then on only telegram_id is trusted.
    """

    __tablename__ = "desk_members"
    __table_args__ = (
        UniqueConstraint("desk_id", "telegram_id", name="uq_desk_members_telegram"),
        UniqueConstraint("desk_id", "username", name="uq_desk_members_username"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    desk_id: Mapped[int] = mapped_column(
        ForeignKey("desks.id", ondelete="CASCADE"), index=True
    )
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
