from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models.balance import Balance


class BalanceRepo:
    """Balances of a single desk. desk_id is mandatory so no query can span desks."""

    def __init__(self, session: AsyncSession, desk_id: int) -> None:
        self.session = session
        self.desk_id = desk_id

    async def update_amount(self, currency_code: str, delta: int) -> Balance:
        """Apply delta under a row lock, so simultaneous operations cannot get lost."""
        await self.session.execute(
            insert(Balance)
            .values(desk_id=self.desk_id, currency_code=currency_code, amount=0)
            .on_conflict_do_nothing(index_elements=["desk_id", "currency_code"])
        )
        stmt = (
            select(Balance)
            .where(
                Balance.desk_id == self.desk_id,
                Balance.currency_code == currency_code,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        balance = (await self.session.execute(stmt)).scalar_one()
        balance.amount += delta
        await self.session.flush()
        return balance

    async def get_amounts(self) -> dict[str, int]:
        """Amount by currency code; currencies without operations are absent."""
        stmt = select(Balance.currency_code, Balance.amount).where(
            Balance.desk_id == self.desk_id
        )
        return dict((await self.session.execute(stmt)).tuples().all())
