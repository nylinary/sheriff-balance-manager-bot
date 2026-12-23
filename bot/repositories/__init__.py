from bot.repositories.access_repo import AccessRepo
from bot.repositories.balance_repo import BalanceRepo
from bot.repositories.desk_repo import DeskRepo
from bot.repositories.operation_repo import OperationRepo, get_operation_desk_id
from bot.repositories.user_repo import UserRepo

__all__ = [
    "AccessRepo",
    "BalanceRepo",
    "DeskRepo",
    "OperationRepo",
    "UserRepo",
    "get_operation_desk_id",
]
