from __future__ import annotations

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models.desk import Desk, DeskMember, DeskRole
from bot.models.user import User


def normalize_username(username: str | None) -> str | None:
    clean = (username or "").strip().lstrip("@").lower()
    return clean or None


class DeskRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── Desks ─────────────────────────────────────────────────────

    async def list_all(self) -> list[Desk]:
        result = await self.session.execute(select(Desk).order_by(Desk.id))
        return list(result.scalars().all())

    async def count(self) -> int:
        return (await self.session.execute(select(func.count(Desk.id)))).scalar_one()

    async def get(self, desk_id: int) -> Desk | None:
        return await self.session.get(Desk, desk_id)

    async def get_by_name(self, name: str) -> Desk | None:
        stmt = select(Desk).where(func.lower(Desk.name) == name.lower())
        return (await self.session.execute(stmt)).scalars().first()

    async def get_by_chat(self, chat_id: int) -> Desk | None:
        stmt = select(Desk).where(
            or_(Desk.work_chat_id == chat_id, Desk.admin_chat_id == chat_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create(self, name: str) -> Desk:
        desk = Desk(name=name, members_only=False)
        self.session.add(desk)
        await self.session.flush()
        return desk

    async def free_name(self, wanted: str | None) -> str:
        """A unique desk name based on `wanted`, or the next «Касса N»."""
        base = " ".join((wanted or "").split())[:56]
        if base and await self.get_by_name(base) is None:
            return base
        n = 2 if base else await self.count() + 1
        while True:
            name = f"{base} {n}" if base else f"Касса {n}"
            if await self.get_by_name(name) is None:
                return name
            n += 1

    # ── Members ───────────────────────────────────────────────────

    async def list_members(self, desk_id: int) -> list[DeskMember]:
        stmt = (
            select(DeskMember)
            .where(DeskMember.desk_id == desk_id)
            .order_by(DeskMember.role, DeskMember.id)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_all_members(self) -> list[DeskMember]:
        stmt = select(DeskMember).order_by(DeskMember.desk_id, DeskMember.id)
        return list((await self.session.execute(stmt)).scalars().all())

    async def link_username(self, telegram_id: int, username: str | None) -> bool:
        """Bind entries added by username to the account that now holds it.

        Bound entries are matched by telegram_id only, so somebody who later takes over
        a released username does not inherit the role. Returns True if anything changed.
        """
        name = normalize_username(username)
        if name is None:
            return False
        stmt = select(DeskMember).where(
            DeskMember.username == name, DeskMember.telegram_id.is_(None)
        )
        members = (await self.session.execute(stmt)).scalars().all()
        for member in members:
            known = await self.find_member(member.desk_id, telegram_id=telegram_id)
            if known is not None:
                # Same person listed twice (by id and by username): the later wins.
                known.role = member.role
                await self.session.delete(member)
            else:
                member.telegram_id = telegram_id
            await self.session.flush()
        return bool(members)

    async def find_member(self, desk_id: int, *, telegram_id: int) -> DeskMember | None:
        stmt = select(DeskMember).where(
            DeskMember.desk_id == desk_id, DeskMember.telegram_id == telegram_id
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def admin_desk_ids(self, telegram_id: int) -> set[int]:
        stmt = select(DeskMember.desk_id).where(
            DeskMember.telegram_id == telegram_id,
            DeskMember.role == DeskRole.admin.value,
        )
        return set((await self.session.execute(stmt)).scalars().all())

    async def admin_telegram_ids(self, desk_id: int) -> set[int]:
        stmt = select(DeskMember.telegram_id).where(
            DeskMember.desk_id == desk_id,
            DeskMember.role == DeskRole.admin.value,
            DeskMember.telegram_id.is_not(None),
        )
        return {i for i in (await self.session.execute(stmt)).scalars().all() if i}

    async def set_role(
        self,
        desk_id: int,
        role: DeskRole | None,
        *,
        telegram_id: int | None = None,
        username: str | None = None,
    ) -> None:
        """Give a person a role in the desk; None removes them from its list."""
        name = normalize_username(username)
        if telegram_id is None and name is not None:
            # Known people are stored by id straight away.
            stmt = (
                select(User.telegram_id)
                .where(func.lower(User.username) == name)
                .order_by(User.updated_at.desc())
                .limit(1)
            )
            telegram_id = (await self.session.execute(stmt)).scalar_one_or_none()
        if telegram_id is None and name is None:
            raise ValueError("Нужен username или Telegram ID.")

        match = []
        if telegram_id is not None:
            match.append(DeskMember.telegram_id == telegram_id)
        if name is not None:
            match.append(
                and_(DeskMember.username == name, DeskMember.telegram_id.is_(None))
            )
        await self.session.execute(
            delete(DeskMember).where(DeskMember.desk_id == desk_id, or_(*match))
        )
        if role is not None:
            self.session.add(
                DeskMember(
                    desk_id=desk_id,
                    telegram_id=telegram_id,
                    # Usernames of known people live in `users` and may change.
                    username=name if telegram_id is None else None,
                    role=role.value,
                )
            )
        await self.session.flush()
