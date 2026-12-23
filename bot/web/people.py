"""Everybody the bot knows, with their role in every desk."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.models.desk import DeskMember
from bot.models.operation import Operation
from bot.models.user import User
from bot.repositories.desk_repo import DeskRepo


@dataclass(slots=True)
class DeskActivity:
    operations: int
    last_at: datetime


@dataclass(slots=True)
class Person:
    telegram_id: int | None
    username: str | None
    full_name: str | None
    is_owner: bool = False
    roles: dict[int, str] = field(default_factory=dict)  # desk id → role
    activity: dict[int, DeskActivity] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """Form value that identifies the person."""
        return f"id:{self.telegram_id}" if self.telegram_id else f"u:{self.username}"

    @property
    def title(self) -> str:
        if self.full_name:
            return self.full_name
        return f"@{self.username}" if self.username else str(self.telegram_id)

    def belongs_to(self, desk_id: int) -> bool:
        return desk_id in self.roles or desk_id in self.activity


async def load_people(session: AsyncSession) -> list[Person]:
    by_id: dict[int, Person] = {}
    by_name: dict[str, Person] = {}

    def is_owner(telegram_id: int | None, username: str | None) -> bool:
        return telegram_id in settings.admin_ids or bool(
            username and username.lower() in settings.admin_usernames
        )

    for user in (await session.execute(select(User))).scalars():
        by_id[user.telegram_id] = Person(
            user.telegram_id,
            user.username,
            user.full_name,
            is_owner(user.telegram_id, user.username),
        )

    stmt = select(
        Operation.telegram_user_id,
        Operation.desk_id,
        func.count(Operation.id),
        func.max(Operation.created_at),
    ).group_by(Operation.telegram_user_id, Operation.desk_id)
    for telegram_id, desk_id, count, last_at in (await session.execute(stmt)).tuples():
        person = by_id.setdefault(telegram_id, Person(telegram_id, None, None))
        person.activity[desk_id] = DeskActivity(count, last_at)

    members: list[DeskMember] = await DeskRepo(session).list_all_members()
    for member in members:
        if member.telegram_id is not None:
            person = by_id.setdefault(
                member.telegram_id, Person(member.telegram_id, member.username, None)
            )
        else:
            name = member.username or ""
            person = by_name.setdefault(name, Person(None, name, None))
        person.roles[member.desk_id] = member.role

    # Owners the bot has not met yet
    known_names = {(p.username or "").lower() for p in by_id.values()}
    for name in settings.admin_usernames:
        if name not in known_names:
            by_name.setdefault(name, Person(None, name, None)).is_owner = True
    for telegram_id in settings.admin_ids:
        by_id.setdefault(telegram_id, Person(telegram_id, None, None, True))

    people = [*by_id.values(), *by_name.values()]
    people.sort(key=lambda p: (not p.is_owner, p.title.lower()))
    return people
