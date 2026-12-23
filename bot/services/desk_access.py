"""Who may do what in which desk. The only place that makes this decision.

- Owners (ADMIN_IDS_RAW / ADMIN_USERNAMES_RAW) are admins of every desk.
- Desk admins are assigned per desk in the web panel.
- Everybody else may record operations in the desk's work chat; when the desk is
  "members only", just the people on its list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from aiogram.types import Chat, User as TgUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.models.desk import Desk
from bot.models.user import User
from bot.repositories.desk_repo import DeskRepo

ChatKind = Literal["private", "work", "admin"]


def is_owner(user: TgUser | None) -> bool:
    if user is None:
        return False
    if user.id in settings.admin_ids:
        return True
    return bool(user.username and user.username.lower() in settings.admin_usernames)


@dataclass(frozen=True, slots=True)
class DeskChat:
    """What a chat is to the bot. A private chat has no desk of its own."""

    kind: ChatKind
    desk: Desk | None


class DeskAccess:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = DeskRepo(session)

    async def _link(self, user: TgUser) -> None:
        """Persist the username → account binding even from read-only handlers."""
        if await self.repo.link_username(user.id, user.username):
            await self.session.commit()

    async def resolve_chat(self, chat: Chat) -> DeskChat | None:
        """None for groups that belong to no desk."""
        if chat.type == "private":
            return DeskChat("private", None)
        desk = await self.repo.get_by_chat(chat.id)
        if desk is None:
            return None
        return DeskChat("work" if desk.work_chat_id == chat.id else "admin", desk)

    async def admin_desks(self, user: TgUser | None) -> list[Desk]:
        """Desks this person administers."""
        if user is None:
            return []
        desks = await self.repo.list_all()
        if is_owner(user):
            return desks
        await self._link(user)
        allowed = await self.repo.admin_desk_ids(user.id)
        return [d for d in desks if d.id in allowed]

    async def is_desk_admin(self, user: TgUser | None, desk_id: int) -> bool:
        if user is None:
            return False
        if is_owner(user):
            return True
        await self._link(user)
        return desk_id in await self.repo.admin_desk_ids(user.id)

    async def can_record(self, user: TgUser, desk: Desk) -> bool:
        """May the person record operations in the desk's work chat?"""
        if await self.is_desk_admin(user, desk.id):
            return True
        if not desk.members_only:
            return True
        return await self.repo.find_member(desk.id, telegram_id=user.id) is not None

    async def admin_action_desk(
        self, user: TgUser, chat: Chat, desk_id: int
    ) -> Desk | None:
        """The desk, if this person may see its balance and history in this chat.

        In a group the desk must be the group's own one, and the group must be its
        admin chat: a button never reveals one desk's data in another desk's chat.
        """
        place = await self.resolve_chat(chat)
        if place is None or place.kind == "work":
            return None
        if place.desk is not None and place.desk.id != desk_id:
            return None
        if not await self.is_desk_admin(user, desk_id):
            return None
        return await self.repo.get(desk_id)

    async def legacy_desk_id(self) -> int:
        """The desk of buttons sent before desks existed (they carry no desk id)."""
        desks = await self.repo.list_all()
        return desks[0].id if desks else 0

    async def notification_recipients(self, desk_id: int) -> set[int]:
        """Telegram IDs of owners and of this desk's admins."""
        ids = set(settings.admin_ids)
        if settings.admin_usernames:
            stmt = select(User.telegram_id).where(
                func.lower(User.username).in_(settings.admin_usernames)
            )
            ids.update((await self.session.execute(stmt)).scalars().all())
        return ids | await self.repo.admin_telegram_ids(desk_id)

    async def label(self, desk: Desk) -> str:
        """A heading naming the desk; empty while there is only one."""
        return f"🏦 {desk.name}\n" if await self.repo.count() > 1 else ""
