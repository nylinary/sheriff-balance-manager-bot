"""Idempotent upgrade of a single-desk database to the multi-desk schema.

Production never ran Alembic (the bot creates its tables on startup), so the same
function is used both by the startup hook and by Alembic revision 004.
"""

from __future__ import annotations

import logging

from sqlalchemy import Connection, text

logger = logging.getLogger(__name__)

LEGACY_DESK_NAME = "Касса 1"
_LOCK_KEY = 728_104_004


def _has_column(conn: Connection, table: str, column: str) -> bool:
    return bool(
        conn.scalar(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        )
    )


def _legacy_chat_id(conn: Connection, key: str) -> int | None:
    value = conn.scalar(
        text("SELECT value FROM bot_settings WHERE key = :k"), {"k": key}
    )
    return int(value) if value else None


def _legacy_desk_id(conn: Connection) -> int | None:
    """Return the desk that owns pre-desk data, creating it when there is such data."""
    existing = conn.scalar(text("SELECT min(id) FROM desks"))
    if existing is not None:
        return existing

    work_chat = _legacy_chat_id(conn, "work_chat_id")
    admin_chat = _legacy_chat_id(conn, "admin_chat_id")
    has_data = conn.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM operations) "
            "OR EXISTS (SELECT 1 FROM balances)"
        )
    )
    if not has_data and work_chat is None and admin_chat is None:
        return None

    return conn.scalar(
        text(
            "INSERT INTO desks (name, work_chat_id, admin_chat_id, members_only) "
            "VALUES (:n, :w, :a, false) RETURNING id"
        ),
        {"n": LEGACY_DESK_NAME, "w": work_chat, "a": admin_chat},
    )


def ensure_desks_schema(conn: Connection) -> None:
    """Attach operations and balances to desks. Requires the desks tables to exist."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})

    pending = [
        t for t in ("operations", "balances") if not _has_column(conn, t, "desk_id")
    ]
    if pending:
        desk_id = _legacy_desk_id(conn)
        for table in pending:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN desk_id INTEGER"))
            if desk_id is not None:
                conn.execute(
                    text(f"UPDATE {table} SET desk_id = :d"), {"d": int(desk_id)}
                )
                # Keeps the previous bot version working against this schema while a
                # deploy overlaps or is rolled back. The current code always passes
                # desk_id explicitly, so it never falls back to this default.
                conn.execute(
                    text(
                        f"ALTER TABLE {table} "
                        f"ALTER COLUMN desk_id SET DEFAULT {int(desk_id)}"
                    )
                )
            conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN desk_id SET NOT NULL"))
            conn.execute(
                text(
                    f"ALTER TABLE {table} ADD CONSTRAINT fk_{table}_desk "
                    "FOREIGN KEY (desk_id) REFERENCES desks (id)"
                )
            )
        logger.info("Desk columns added to %s (legacy desk id=%s)", pending, desk_id)

    # One balance per currency *per desk* instead of one per currency.
    conn.execute(text("DROP INDEX IF EXISTS ix_balances_currency_code"))
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_balances_desk_currency "
            "ON balances (desk_id, currency_code)"
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_operations_desk_operation "
            "ON operations (desk_id, operation_id)"
        )
    )
