"""Service functions for coin transfer functionality."""
import logging
from datetime import datetime
from typing import Tuple, Optional

from sqlmodel import select

from bot.app.models import CoinTransfer, ChatBank
from bot.handlers.game.coin_service import add_coins
from bot.handlers.game.shop_service import spend_coins
from bot.handlers.game.cbr_service import calculate_commission_amount
from bot.handlers.game.config import get_config_by_game_id

# Получаем логгер для этого модуля
logger = logging.getLogger(__name__)


class TransferCommissionChanged(ValueError):
    """Комиссия отличается от показанной перед переводом."""


def calculate_commission(amount: int) -> int:
    """
    Рассчитать комиссию за перевод по ключевой ставке ЦБ РФ.

    Args:
        amount: Сумма перевода

    Returns:
        Размер комиссии (минимум 1 койн, определяется в cbr_service)
    """
    return calculate_commission_amount(amount)


def has_transferred_today(db_session, game_id: int, sender_id: int, year: int, day: int) -> bool:
    """
    Проверить, совершал ли игрок перевод сегодня (по year+day).

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        sender_id: ID отправителя
        year: Год
        day: День года (1-366)

    Returns:
        True если перевод уже был сегодня, False иначе
    """
    stmt = select(CoinTransfer).where(
        CoinTransfer.game_id == game_id,
        CoinTransfer.sender_id == sender_id,
        CoinTransfer.year == year,
        CoinTransfer.day == day
    )
    existing_transfer = db_session.exec(stmt).first()

    has_transfer = existing_transfer is not None
    logger.debug(f"User {sender_id} has transferred today ({year}-{day}): {has_transfer}")
    return has_transfer


def can_transfer(db_session, game_id: int, sender_id: int, year: int, day: int) -> Tuple[bool, str]:
    """
    Проверить, может ли игрок совершить перевод.
    Кулдаун проверяется по year+day (как остальные эффекты).

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        sender_id: ID отправителя
        year: Год
        day: День года (1-366)

    Returns:
        Кортеж (can_transfer, error_message)
        error_message может быть: "ok", "jailed", "credit_open" или "already_transferred_today"
    """
    from bot.handlers.game.credit_service import get_action_block
    block = get_action_block(db_session, game_id, sender_id, "open")
    if block is not None:
        return False, block

    if has_transferred_today(db_session, game_id, sender_id, year, day):
        return False, "already_transferred_today"

    return True, "ok"


def get_or_create_chat_bank(db_session, game_id: int, auto_commit: bool = True) -> ChatBank:
    """
    Получить или создать банк чата.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)

    Returns:
        Объект ChatBank
    """
    stmt = select(ChatBank).where(ChatBank.game_id == game_id)
    bank = db_session.exec(stmt).first()

    if bank is None:
        bank = ChatBank(game_id=game_id, balance=0)
        db_session.add(bank)
        if auto_commit:
            db_session.commit()
            db_session.refresh(bank)
        else:
            db_session.flush()
        logger.info(f"Created new ChatBank for game {game_id}")

    return bank


def execute_transfer(
    db_session,
    game_id: int,
    sender_id: int,
    receiver_id: int,
    amount: int,
    year: int,
    day: int,
    *,
    expected_commission: Optional[int] = None,
) -> Tuple[int, int, int]:
    """
    Выполнить перевод койнов.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        sender_id: ID отправителя
        receiver_id: ID получателя
        amount: Сумма перевода (до комиссии)
        year: Год
        day: День года (1-366)
        expected_commission: Комиссия, показанная игроку при выборе суммы

    Returns:
        Кортеж (amount_sent, amount_received, commission)

    Raises:
        TransferCommissionChanged: Если комиссия изменилась с момента выбора суммы
        ValueError: Если сумма меньше минимальной или отправитель = получатель
    """
    # Получаем конфигурацию для чата
    config = get_config_by_game_id(db_session, game_id)

    # Проверяем, включена ли функция переводов
    if not config.constants.transfer_enabled:
        raise ValueError("Transfer is disabled for this chat")

    # Проверяем минимальную сумму из конфигурации
    if amount < config.constants.transfer_min_amount:
        raise ValueError(f"Amount must be at least {config.constants.transfer_min_amount}")

    if sender_id == receiver_id:
        raise ValueError("Cannot transfer to yourself")

    from bot.handlers.game.credit_service import get_action_block
    block = get_action_block(db_session, game_id, sender_id, "open")
    if block is not None:
        raise ValueError(f"Transfer is not allowed: {block}")

    # Рассчитываем комиссию
    commission = calculate_commission(amount)
    if expected_commission is not None and commission != expected_commission:
        raise TransferCommissionChanged
    amount_received = amount - commission

    logger.info(
        f"Executing transfer: sender={sender_id}, receiver={receiver_id}, "
        f"amount={amount}, commission={commission}, received={amount_received}"
    )

    # Списываем с отправителя
    spend_coins(
        db_session, game_id, sender_id, amount, year,
        f"transfer_to_{receiver_id}", auto_commit=False
    )

    # Начисляем получателю
    add_coins(
        db_session, game_id, receiver_id, amount_received, year,
        f"transfer_from_{sender_id}", auto_commit=False
    )

    # Добавляем комиссию в банк
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    bank.balance += commission
    bank.updated_at = datetime.utcnow()
    db_session.add(bank)

    # Создаём запись о переводе (с year+day для кулдауна)
    transfer = CoinTransfer(
        game_id=game_id,
        sender_id=sender_id,
        receiver_id=receiver_id,
        amount=amount,
        commission=commission,
        year=year,
        day=day
    )
    db_session.add(transfer)

    db_session.commit()

    logger.info(
        f"Transfer completed: {amount} coins from {sender_id} to {receiver_id}, "
        f"commission {commission} to bank, game {game_id}, {year}-{day}"
    )

    return amount, amount_received, commission
