from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import CURRENCIES
from bot.repositories import BalanceRepo
from bot.utils import format_unsigned


class BalanceService:
    def __init__(self, session: AsyncSession, desk_id: int) -> None:
        self.balance_repo = BalanceRepo(session, desk_id)

    async def get_wallet_text(self) -> str:
        amounts = await self.balance_repo.get_amounts()
        lines = ["💰 Баланс:\n"]
        for cur in CURRENCIES:
            amount = format_unsigned(amounts.get(cur.code, 0))
            lines.append(f"{cur.emoji} {cur.title}: {amount}")
        return "\n".join(lines)
