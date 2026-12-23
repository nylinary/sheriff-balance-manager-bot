from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from bot.models.base import Base


class WebSession(Base):
    """A browser signed in to the web panel. Ended sessions are deleted."""

    __tablename__ = "web_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Keyed hash of the cookie: the table alone does not let anybody sign in
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Which password it was opened with; a password change invalidates the session
    password_tag: Mapped[str] = mapped_column(String(16))
    ip: Mapped[str] = mapped_column(String(64))
    device: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
