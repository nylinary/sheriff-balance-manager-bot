from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.models.user import User, UserRole


class UserRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_or_create(
        self,
        telegram_id: int,
        username: str | None = None,
        full_name: str | None = None,
    ) -> User:
        """Create the user or refresh their names.

        A single upsert: two first messages arriving together must not collide.
        """
        values = {
            "username": username,
            "full_name": full_name,
            "role": (
                UserRole.admin
                if telegram_id in settings.admin_ids
                else UserRole.employee
            ),
        }
        stmt = (
            insert(User)
            .values(telegram_id=telegram_id, is_active=True, **values)
            .on_conflict_do_update(
                index_elements=["telegram_id"],
                set_={**values, "updated_at": func.now()},
            )
            .returning(User)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one()
