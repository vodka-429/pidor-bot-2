"""Service functions for reroll (перевыборы) functionality."""
import logging
import random
from datetime import date
from typing import List, Optional, Set, Tuple

from sqlmodel import select

from bot.app.models import GameResult, TGUser, UserAchievement
from bot.handlers.game.achievement_service import check_and_award_achievements
from bot.handlers.game.coin_service import add_coins, compute_redistribution_swap
from bot.handlers.game.shop_service import spend_coins, can_afford, get_days_in_year
from bot.handlers.game.config import get_config_by_game_id
from bot.handlers.game.selection_service import SelectionResult

# Получаем логгер для этого модуля
logger = logging.getLogger(__name__)


def is_reroll_day(year: int, day: int) -> bool:
    """31 декабря и дополнительный розыгрыш года окончательны, даже после полуночи."""
    return 1 <= day < get_days_in_year(year)


def can_reroll(db_session, game_id: int, year: int, day: int) -> bool:
    """
    Проверить, доступен ли перевыбор для данного дня.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        year: Год игры
        day: День года (1-366)

    Returns:
        True если перевыбор доступен, False иначе
    """
    if not is_reroll_day(year, day):
        return False
    stmt = select(GameResult).where(
        GameResult.game_id == game_id,
        GameResult.year == year,
        GameResult.day == day
    )
    game_result = db_session.exec(stmt).first()

    if game_result is None:
        logger.warning(f"GameResult not found for game {game_id}, {year}-{day}")
        return False

    is_available = game_result.reroll_available
    logger.debug(f"Reroll available for {year}-{day}: {is_available}")
    return is_available


def reroll_winner_reward(constants, new_winner_id: int, initiator_id: int) -> Tuple[int, bool]:
    """
    Награда нового победителя перевыбора.

    Если новый пидор — сам инициатор перевыбора (самопидор), награда умножается
    на self_pidor_multiplier, как в обычном /pidor.

    Returns:
        (сумма награды, is_self_pidor)
    """
    is_self_pidor = new_winner_id == initiator_id
    if is_self_pidor:
        return constants.coins_per_win * constants.self_pidor_multiplier, True
    return constants.coins_per_win, False


def execute_reroll(
    db_session,
    game_id: int,
    year: int,
    day: int,
    initiator_id: int,
    players: List[TGUser],
    current_date: date,
    immunity_enabled: bool = True,
    excluded_ids: Optional[Set[int]] = None,
) -> Tuple[TGUser, TGUser, SelectionResult, List[UserAchievement], Optional[Tuple[TGUser, int, int, int]]]:
    """
    Выполнить перевыбор.

    ВАЖНО: Первый победитель СОХРАНЯЕТ свои койны!
    Новый победитель тоже получает койны.
    Оба победителя получают награду.
    Если новый победитель — инициатор перевыбора (самопидор), награда умножается
    на self_pidor_multiplier, и при coin_swap_enabled срабатывает своп монет, как в /pidor.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        year: Год игры
        day: День года (1-366)
        initiator_id: ID пользователя, инициировавшего перевыбор
        players: Список всех игроков для перевыбора
        current_date: Текущая дата для проверки эффектов
        immunity_enabled: Включена ли защита (по умолчанию True)
        excluded_ids: Кого не выбирать (зеки); своп считается по всем players

    Returns:
        Кортеж (старый_победитель, новый_победитель, selection_result, awarded_achievements, coin_swap)
        где selection_result содержит метаданные о выборе (защита, двойной шанс),
        awarded_achievements — достижения, выданные новому победителю
        (у старого победителя достижения не отбираются),
        а coin_swap — результат compute_redistribution_swap (rich_user, winner_before,
        rich_coins, delta) или None, если своп не сработал

    Raises:
        ValueError: Если GameResult не найден или игроки пусты, или если reroll отключен
    """
    if not players:
        raise ValueError("Players list cannot be empty")
    if not is_reroll_day(year, day):
        raise ValueError("Rerolls are disabled for December 31 and the year-end tie-break")

    # Получаем конфигурацию для чата
    config = get_config_by_game_id(db_session, game_id)

    # Проверяем, включены ли перевыборы
    if not config.constants.reroll_enabled:
        raise ValueError("Reroll is disabled for this chat")

    from bot.handlers.game.credit_service import get_action_block
    block = get_action_block(db_session, game_id, initiator_id, "overdue")
    if block == "credit_overdue":
        raise ValueError("Reroll is not allowed with an overdue credit")
    if block is not None:
        raise ValueError(f"Reroll is not allowed: {block}")

    # Получаем результат игры
    stmt = select(GameResult).where(
        GameResult.game_id == game_id,
        GameResult.year == year,
        GameResult.day == day
    )
    game_result = db_session.exec(stmt).first()

    if game_result is None:
        raise ValueError(f"GameResult not found for game {game_id}, {year}-{day}")

    # Получаем старого победителя
    old_winner_id = game_result.winner_id
    stmt = select(TGUser).where(TGUser.id == old_winner_id)
    old_winner = db_session.exec(stmt).first()

    if old_winner is None:
        raise ValueError(f"Old winner with id {old_winner_id} not found")

    # Получаем цену перевыбора из конфигурации
    reroll_price = config.constants.reroll_price

    # Списываем койны с инициатора
    spend_coins(db_session, game_id, initiator_id, reroll_price, year, "reroll", auto_commit=False)
    logger.info(f"Spent {reroll_price} coins from user {initiator_id} for reroll")

    # ВАЖНО: НЕ отменяем награду старого победителя!
    # Он сохраняет свои койны.

    # Выбираем нового победителя с учётом эффектов (защита, двойной шанс)
    from bot.handlers.game.selection_service import select_winner_with_effects

    # Если кроме исключённых никого нет - выбираем из всех
    draw_players = [p for p in players if p.id not in (excluded_ids or set())] or players

    selection_result = select_winner_with_effects(
        db_session, game_id, draw_players, current_date, immunity_enabled
    )

    # Если все игроки защищены - выбираем случайного (fallback)
    if selection_result.all_protected:
        logger.warning(f"All players protected during reroll in game {game_id}, selecting random")
        new_winner = random.choice(draw_players)
    else:
        new_winner = selection_result.winner

    logger.info(f"Selected new winner: {new_winner.id} ({new_winner.full_username()})")

    # Получаем награду за победу из конфигурации
    coins_per_win = config.constants.coins_per_win
    new_winner_reward, is_self_pidor = reroll_winner_reward(
        config.constants, new_winner.id, initiator_id
    )

    # Своп монет при самопидоре, как в /pidor. Балансы считаются после списания
    # цены перевыбора, но до наград этого перевыбора (защита, победа, предсказания, достижения).
    coin_swap = None
    if is_self_pidor and config.constants.coin_swap_enabled:
        coin_swap = compute_redistribution_swap(
            db_session, game_id, year, new_winner, players, include_deposits=True,
        )
        if coin_swap:
            rich_user, _, _, delta = coin_swap
            add_coins(db_session, game_id, new_winner.id, delta, year, "coin_swap_receive", auto_commit=False)
            spend_coins(db_session, game_id, rich_user.id, delta, year, "coin_swap_give", auto_commit=False)
            logger.info(f"Coin swap during reroll: {new_winner.id} +{delta}, {rich_user.id} -{delta}")

    # Если сработала защита при перевыборе - начисляем койны защищённому и покупателю
    if selection_result.had_immunity and selection_result.protected_player:
        protected_player = selection_result.protected_player
        add_coins(db_session, game_id, protected_player.id, coins_per_win, year, "immunity_save_reroll", auto_commit=False)
        logger.info(f"Protection activated during reroll for player {protected_player.id}, awarded {coins_per_win} coins")

        buyer_id = selection_result.immunity_buyer_id
        if buyer_id:
            immunity_buyer_reward = config.constants.immunity_buyer_reward
            add_coins(db_session, game_id, buyer_id, immunity_buyer_reward, year, "immunity_buyer_reward_reroll", auto_commit=False)
            logger.info(f"Awarded {immunity_buyer_reward} coins to immunity buyer {buyer_id} during reroll")

    # Обновляем GameResult
    game_result.original_winner_id = old_winner_id
    game_result.winner_id = new_winner.id
    game_result.reroll_available = False
    game_result.reroll_initiator_id = initiator_id

    db_session.add(game_result)

    # Начисляем койны новому победителю (даже если это тот же человек - двойная награда!)
    # Самопидор (новый победитель == инициатор) получает награду с множителем.
    reward_reason = "self_pidor_win_reroll" if is_self_pidor else "pidor_win_reroll"
    add_coins(db_session, game_id, new_winner.id, new_winner_reward, year, reward_reason, auto_commit=False)
    logger.info(f"Added {new_winner_reward} coins to new winner {new_winner.id} ({reward_reason})")

    # Обрабатываем предсказания для нового победителя
    from bot.handlers.game.prediction_service import process_predictions_for_reroll

    predictions_results = process_predictions_for_reroll(
        db_session, game_id, year, day, new_winner.id
    )
    logger.info(f"Processed {len(predictions_results)} predictions for reroll")

    # Выдаём новому победителю достижения (первая кровь, серии), если они включены.
    # Месячные достижения здесь не проверяются.
    awarded_achievements = check_and_award_achievements(
        db_session, game_id, new_winner.id, year, day
    )

    db_session.commit()

    logger.info(
        f"Reroll executed: old winner {old_winner_id}, new winner {new_winner.id}, "
        f"initiator {initiator_id} in game {game_id} for {year}-{day}"
    )

    return old_winner, new_winner, selection_result, awarded_achievements, coin_swap

