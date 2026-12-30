"""Service functions for working with the pidor coins shop."""
import logging
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from sqlmodel import select

from bot.app.models import GamePlayerEffect, Prediction, PidorCoinTransaction, TGUser
from bot.utils import to_date
from bot.handlers.game.cbr_service import calculate_commission_amount
from bot.handlers.game.config import get_config, get_config_by_game_id

# Получаем логгер для этого модуля
logger = logging.getLogger(__name__)


def is_leap_year(year: int) -> bool:
    """Проверить, является ли год високосным."""
    return (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)


def get_days_in_year(year: int) -> int:
    """Получить количество дней в году."""
    return 366 if is_leap_year(year) else 365


def calculate_next_day(current_date: date, year: int) -> tuple[int, int]:
    """
    Вычислить следующий день (year, day) для эффекта.

    Args:
        current_date: Текущая дата
        year: Текущий год

    Returns:
        Кортеж (год, день года) для следующего дня
    """
    current_day = current_date.timetuple().tm_yday
    next_day = current_day + 1
    days_in_year = get_days_in_year(year)

    if next_day > days_in_year:
        return year + 1, 1
    else:
        return year, next_day


def get_or_create_player_effects(
    db_session, game_id: int, user_id: int, *, auto_commit: bool = True,
) -> GamePlayerEffect:
    """
    Получить или создать запись эффектов игрока в конкретной игре.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        user_id: ID пользователя
        auto_commit: При False новую запись сохраняет вызывающий код вместе с результатом розыгрыша.

    Returns:
        Запись GamePlayerEffect для игрока в игре
    """
    stmt = select(GamePlayerEffect).where(
        GamePlayerEffect.game_id == game_id,
        GamePlayerEffect.user_id == user_id
    )

    effect = db_session.exec(stmt).first()

    if effect is None:
        effect = GamePlayerEffect(
            game_id=game_id,
            user_id=user_id,
            next_win_multiplier=1
        )
        db_session.add(effect)
        if auto_commit:
            db_session.commit()
            db_session.refresh(effect)
        else:
            db_session.flush()
        logger.info(f"Created new player effects for user {user_id} in game {game_id}")

    return effect


def spend_coins(db_session, game_id: int, user_id: int, amount: int, year: int, reason: str, auto_commit: bool = True) -> PidorCoinTransaction:
    """
    Списать койны у пользователя (создать отрицательную транзакцию).

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        user_id: ID пользователя
        amount: Количество койнов для списания (положительное число)
        year: Год транзакции
        reason: Причина списания
        auto_commit: Автоматически коммитить транзакцию (по умолчанию True)

    Returns:
        Созданная транзакция PidorCoinTransaction с отрицательным amount
    """
    if amount <= 0:
        raise ValueError("Amount must be positive")

    # Создаем транзакцию с отрицательным значением
    transaction = PidorCoinTransaction(
        game_id=game_id,
        user_id=user_id,
        amount=-amount,  # Отрицательное значение для списания
        year=year,
        reason=reason
    )

    db_session.add(transaction)

    if auto_commit:
        db_session.commit()
        db_session.refresh(transaction)

    logger.info(f"Spent {amount} coins from user {user_id} in game {game_id} for year {year}, reason: {reason}")

    return transaction


def can_afford(db_session, game_id: int, user_id: int, price: int) -> bool:
    """
    Проверить, достаточно ли у пользователя койнов для покупки.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        user_id: ID пользователя
        price: Цена товара

    Returns:
        True если достаточно средств, False иначе
    """
    from bot.handlers.game.coin_service import get_balance

    balance = get_balance(db_session, game_id, user_id)
    return balance >= price


def process_purchase(db_session, game_id: int, user_id: int, price: int, year: int, reason: str) -> tuple[bool, str, int]:
    """
    Универсальная функция для обработки покупки с комиссией.

    Проверяет баланс, списывает полную цену, рассчитывает и добавляет комиссию в банк чата.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (чата)
        user_id: ID пользователя
        price: Цена покупки
        year: Год транзакции
        reason: Причина покупки (для транзакции)

    Returns:
        Кортеж (success, error_message, commission_amount):
        - success: True если покупка успешна, False иначе
        - error_message: "success" при успехе или код ошибки при неудаче
        - commission_amount: Размер комиссии в койнах (0 при ошибке)
    """
    # Локальный импорт для избежания циклической зависимости
    from bot.handlers.game.transfer_service import get_or_create_chat_bank

    # Зеку и должнику с просрочкой покупки закрыты
    from bot.handlers.game.credit_service import get_action_block
    block = get_action_block(db_session, game_id, user_id, "overdue")
    if block is not None:
        return False, block, 0

    # Проверяем баланс
    if not can_afford(db_session, game_id, user_id, price):
        logger.debug(f"User {user_id} cannot afford price {price} in game {game_id}")
        return False, "insufficient_funds", 0

    # Рассчитываем комиссию
    commission = calculate_commission_amount(price)

    logger.info(
        f"Processing purchase: user={user_id}, game={game_id}, "
        f"price={price}, commission={commission}, reason={reason}"
    )

    # Списываем полную цену с пользователя
    spend_coins(db_session, game_id, user_id, price, year, reason, auto_commit=False)

    # Добавляем комиссию в банк чата
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    bank.balance += commission
    bank.updated_at = datetime.utcnow()
    db_session.add(bank)

    # НЕ делаем коммит здесь - вызывающая функция должна добавить свои данные
    # (эффекты, покупки, предсказания) и сделать коммит сама для атомарности
    logger.info(
        f"Purchase processed successfully: {price} coins spent, "
        f"{commission} coins to bank (pending commit), user {user_id}, game {game_id}"
    )

    return True, "success", commission


def get_shop_items(chat_id: int = 0) -> List[Dict[str, any]]:
    """
    Получить список доступных товаров в магазине.

    Args:
        chat_id: ID чата для получения конфигурации (0 для значений по умолчанию)

    Returns:
        Список словарей с информацией о товарах:
        - name: название товара
        - price: цена в койнах (None для действий без цены)
        - description: описание товара
        - callback_data: данные для callback кнопки
    """
    config = get_config(chat_id)
    constants = config.constants

    items = []

    # Защита от пидора
    if constants.immunity_enabled:
        items.append({
            'name': '🛡️ Защита от пидора',
            'short_name': '🛡 Защита',
            'price': constants.immunity_price,
            'description': (
                'Защитить любого игрока от выбора на следующий день. '
                f'Если защита сработает, покупатель получит +{constants.immunity_buyer_reward} койнов. '
                f'Кулдаун покупателя — {constants.immunity_cooldown_days} дней.'
            ),
            'callback_data': 'shop_immunity'
        })

    # Двойной шанс
    if constants.double_chance_enabled:
        items.append({
            'name': '🎲 Двойной шанс',
            'short_name': '🎲 Шанс',
            'price': constants.double_chance_price,
            'price_from': constants.double_chance_price_step > 0,
            'description': (
                'Удвоить шанс любого игрока в розыгрыше следующего дня. '
                'Один покупатель может купить один шанс в день. '
                + double_chance_price_note(constants)
            ),
            'callback_data': 'shop_double'
        })

    # Предсказание
    if constants.prediction_enabled:
        items.append({
            'name': '🔮 Предсказание',
            'short_name': '🔮 Прогноз',
            'price': constants.prediction_price,
            'description': (
                'Выбрать кандидатов на следующий день. '
                f'Награда за точный прогноз — +{constants.prediction_reward} койнов. '
                'Один прогноз в день.'
            ),
            'callback_data': 'shop_predict'
        })

    # Передать койны
    if constants.transfer_enabled:
        items.append({
            'name': '💸 Передать койны',
            'short_name': '💸 Перевод',
            'price': None,
            'description': (
                'Передать койны другому игроку. '
                f'Минимум {constants.transfer_min_amount} койна, один перевод в день.'
            ),
            'callback_data': 'shop_transfer'
        })

    # Тост
    if constants.toast_enabled:
        items.append({
            'name': '🍻 Тост',
            'short_name': '🍻 Тост',
            'price': constants.toast_price,
            'description': (
                'Передать сумму тоста выбранному игроку за вычетом комиссии. '
                'Без дневного лимита, можно поднять за себя.'
            ),
            'callback_data': 'shop_toast'
        })

    # Тотализатор
    if constants.totalizator_enabled:
        items.append({
            'name': '🎰 Тотализатор',
            'short_name': '🎰 Тотализатор',
            'price': None,
            'description': (
                'Создать спор с двумя вариантами и ставкой, принимать ставки '
                'и завершить свой тотализатор. Размер ставки задаёт автор.'
            ),
            'callback_data': 'shop_totalizator'
        })

    if constants.coin_rain_enabled:
        items.append({
            'name': '🌧 Койновый дождь',
            'short_name': '🌧 Дождь',
            'price': constants.coin_rain_price,
            'description': (
                f'До {constants.coin_rain_max_recipients} игроков получат '
                f'по {constants.coin_rain_recipient_amount} койнов, остаток уйдёт в банк. '
                f'Лимиты: один дождь от игрока и {constants.coin_rain_chat_daily_limit} на чат в сутки.'
            ),
            'callback_data': 'shop_rain'
        })

    if constants.custom_phrase_enabled:
        items.append({
            'name': '✍️ Победная фраза',
            'short_name': '✍️ Фраза',
            'price': constants.custom_phrase_price,
            'description': (
                'Своя постоянная фраза при победе, до 120 символов. '
                'Установка или замена платная, удаление бесплатное.'
            ),
            'callback_data': 'shop_phrase'
        })

    if constants.telegram_title_enabled:
        items.append({
            'name': '🏷 Telegram-титул',
            'short_name': '🏷 Титул',
            'price': constants.telegram_title_price,
            'description': (
                'Постоянный титул рядом с именем в Telegram: до 16 символов, без emoji. '
                'Установка или замена платная, удаление бесплатное. '
                'Функция в тестовом режиме; иногда нужно поставить титул вручную.'
            ),
            'callback_data': 'shop_title'
        })

    if constants.duel_enabled:
        from bot.handlers.game.text_static import (
            DUEL_SHOP_DESCRIPTION, DUEL_SHOP_NAME,
            POLICE_SHOP_NAME, police_shop_description,
        )
        items.append({
            'name': DUEL_SHOP_NAME,
            'short_name': DUEL_SHOP_NAME,
            'price': None,
            'description': DUEL_SHOP_DESCRIPTION + (
                ' Участковый сам не может вызвать на дуэль, но его вызвать можно.'
                if constants.jail_enabled else ''
            ),
            'callback_data': 'shop_duel'
        })
        items.append({
            'name': POLICE_SHOP_NAME,
            'short_name': POLICE_SHOP_NAME,
            'price': constants.police_price,
            'description': police_shop_description(constants),
            'callback_data': 'shop_police'
        })

    if constants.deposit_enabled:
        from bot.handlers.game.text_static import DEPOSIT_SHOP_DESCRIPTION, DEPOSIT_SHOP_NAME
        items.append({
            'name': DEPOSIT_SHOP_NAME,
            'short_name': DEPOSIT_SHOP_NAME,
            'price': None,
            'description': (
                f'{DEPOSIT_SHOP_DESCRIPTION} Один вклад на игрока, до {constants.deposit_max_amount} койнов.'
            ),
            'callback_data': 'shop_deposit'
        })

    # Кредит из банка чата
    if constants.credit_enabled:
        from bot.handlers.game.text_static import CREDIT_SHOP_DESCRIPTION, CREDIT_SHOP_NAME
        items.append({
            'name': CREDIT_SHOP_NAME,
            'short_name': CREDIT_SHOP_NAME,
            'price': None,
            'description': CREDIT_SHOP_DESCRIPTION,
            'callback_data': 'shop_credit'
        })

    if constants.jail_enabled:
        from bot.handlers.game.text_static import JAIL_SHOP_DESCRIPTION, JAIL_SHOP_NAME
        items.append({
            'name': JAIL_SHOP_NAME,
            'short_name': JAIL_SHOP_NAME,
            'price': None,
            'description': JAIL_SHOP_DESCRIPTION,
            'callback_data': 'shop_jail'
        })

    # Банк чата (всегда доступен)
    items.append({
        'name': '🏦 Банк чата',
        'short_name': '🏦 Банк',
        'price': None,
        'description': 'Бесплатно посмотреть баланс банка чата.',
        'callback_data': 'shop_bank'
    })

    # Мои достижения (всегда доступны, если включены)
    if constants.achievements_enabled:
        items.append({
            'name': '🎖️ Мои достижения',
            'short_name': '🏅 Достижения',
            'price': None,
            'description': 'Бесплатно посмотреть свои достижения и награды.',
            'callback_data': 'shop_achievements'
        })

    return items


def buy_immunity(db_session, game_id: int, buyer_id: int, target_id: int, year: int, current_date: date) -> tuple[bool, str, int]:
    """
    Купить защиту от пидора для себя или другого игрока. Защита действует на СЛЕДУЮЩИЙ день.

    Cooldown проверяется на покупателе (buyer_id).
    Один игрок может быть защищён только один раз на день (первый купивший занимает слот).

    Returns:
        Кортеж (success, message, commission_amount)
        При ошибке "already_protected": message = "already_protected:{existing_buyer_id}"
    """
    # Получаем конфигурацию для чата по game_id
    config = get_config_by_game_id(db_session, game_id)
    constants = config.constants

    # Проверяем, включена ли фича
    if not constants.immunity_enabled:
        logger.debug(f"Immunity disabled for game {game_id}")
        return False, "feature_disabled", 0

    from bot.handlers.game.game_effects_service import is_immunity_available_tomorrow
    if not is_immunity_available_tomorrow(current_date):
        return False, "year_end", 0

    buyer_effect = get_or_create_player_effects(db_session, game_id, buyer_id)

    # Проверяем кулдаун на покупателе (дней с последнего использования)
    if buyer_effect.immunity_last_used:
        last_used_date = buyer_effect.immunity_last_used.date() if isinstance(buyer_effect.immunity_last_used, datetime) else buyer_effect.immunity_last_used
        cooldown_end = last_used_date + timedelta(days=constants.immunity_cooldown_days)
        if current_date < cooldown_end:
            return False, f"cooldown:{cooldown_end.isoformat()}", 0

    # Вычисляем завтрашний день (день действия защиты)
    target_year, target_day = calculate_next_day(current_date, year)

    # Зек пропускает тот розыгрыш: защищать его незачем
    from bot.handlers.game import jail_service
    if target_id != buyer_id and jail_service.is_skipping_day(
        db_session, game_id, target_id, target_year, target_day, current_date
    ):
        return False, "target_jailed", 0

    # Проверяем, не занят ли уже слот защиты у цели
    target_effect = get_or_create_player_effects(db_session, game_id, target_id)
    if target_effect.immunity_year == target_year and target_effect.immunity_day == target_day:
        existing_buyer_id = target_effect.immunity_buyer_id if target_effect.immunity_buyer_id is not None else target_id
        logger.debug(f"Target {target_id} already protected for {target_year}-{target_day} by {existing_buyer_id}")
        return False, f"already_protected:{existing_buyer_id}", 0

    # Обрабатываем покупку с комиссией (списываем с покупателя)
    success, message, commission = process_purchase(
        db_session, game_id, buyer_id, constants.immunity_price, year, "shop_immunity"
    )

    if not success:
        return False, message, 0

    # Устанавливаем защиту на цель
    target_effect.immunity_year = target_year
    target_effect.immunity_day = target_day
    target_effect.immunity_buyer_id = buyer_id

    # Обновляем кулдаун на покупателе
    buyer_effect.immunity_last_used = current_date

    db_session.add(target_effect)
    db_session.add(buyer_effect)
    db_session.commit()

    logger.info(f"User {buyer_id} bought immunity for {target_id} in game {game_id} for {target_year}-{target_day}, commission: {commission}")
    return True, "success", commission


def double_chance_price_note(constants) -> str:
    """Короткий текст (без разметки) про цену и срок действия двойного шанса."""
    if constants.double_chance_price_step > 0:
        price_part = (
            f"Цена: от {constants.double_chance_price} койнов, "
            f"+{constants.double_chance_price_step} за каждый следующий на того же игрока."
        )
    else:
        price_part = f"Цена: {constants.double_chance_price} койнов."
    return f"{price_part} Действует один день - в завтрашнем розыгрыше."


def calculate_double_chance_price(constants, existing_count: int) -> int:
    """Цена двойного шанса при existing_count уже купленных на ту же цель (минимум 1)."""
    step = max(constants.double_chance_price_step, 0)
    return max(constants.double_chance_price + step * max(existing_count, 0), 1)


def get_double_chance_counts(db_session, game_id: int, year: int, day: int) -> Dict[int, int]:
    """
    Сколько двойных шансов уже куплено на каждого игрока на день действия (year, day).

    Считаются все покупатели и любые is_used. Возвращает {target_id: count}.
    """
    from bot.app.models import DoubleChancePurchase

    stmt = select(DoubleChancePurchase.target_id).where(
        DoubleChancePurchase.game_id == game_id,
        DoubleChancePurchase.year == year,
        DoubleChancePurchase.day == day,
    )
    counts: Dict[int, int] = {}
    for target_id in db_session.exec(stmt).all():
        counts[target_id] = counts.get(target_id, 0) + 1
    return counts


def get_double_chance_target(db_session, game_id: int, buyer_id: int, year: int, day: int) -> Optional[TGUser]:
    """На кого покупатель уже взял двойной шанс на день действия (year, day)."""
    from bot.app.models import DoubleChancePurchase

    stmt = select(TGUser).join(
        DoubleChancePurchase, DoubleChancePurchase.target_id == TGUser.id
    ).where(
        DoubleChancePurchase.game_id == game_id,
        DoubleChancePurchase.buyer_id == buyer_id,
        DoubleChancePurchase.year == year,
        DoubleChancePurchase.day == day,
    )
    return db_session.exec(stmt).first()


def buy_double_chance(db_session, game_id: int, user_id: int, target_user_id: int, year: int, current_date: date,
                      expected_price: Optional[int] = None) -> tuple[bool, str, int]:
    """
    Купить двойной шанс стать пидором для указанного игрока.

    Двойной шанс действует на СЛЕДУЮЩИЙ день после покупки.
    Один покупатель может купить только один двойной шанс в день.
    Несколько игроков могут купить двойной шанс одному игроку.
    Цена растёт на double_chance_price_step за каждый уже купленный на ту же цель.

    Args:
        expected_price: цена, которую увидел покупатель на кнопке. Если не совпадает
            с актуальной — покупка не проводится, возвращается "price_changed:{цена}".

    Returns:
        Кортеж (success, message, commission_amount)
    """
    from bot.app.models import DoubleChancePurchase

    # Получаем конфигурацию для чата по game_id
    config = get_config_by_game_id(db_session, game_id)
    constants = config.constants

    # Проверяем, включена ли фича
    if not constants.double_chance_enabled:
        logger.debug(f"Double chance disabled for game {game_id}")
        return False, "feature_disabled", 0

    # Вычисляем завтрашний день (день действия)
    target_year, target_day = calculate_next_day(current_date, year)

    # Проверяем, не покупал ли уже этот игрок двойной шанс на завтра
    stmt = select(DoubleChancePurchase).where(
        DoubleChancePurchase.game_id == game_id,
        DoubleChancePurchase.buyer_id == user_id,
        DoubleChancePurchase.year == target_year,
        DoubleChancePurchase.day == target_day
    )
    existing_purchase = db_session.exec(stmt).first()

    if existing_purchase:
        return False, "already_bought_today", 0

    # Цена зависит от числа уже купленных шансов на эту цель на день действия
    existing_count = get_double_chance_counts(db_session, game_id, target_year, target_day).get(target_user_id, 0)
    price = calculate_double_chance_price(constants, existing_count)

    if expected_price is not None and expected_price != price:
        return False, f"price_changed:{price}", 0

    # Зек пропускает тот розыгрыш: двойной шанс ему незачем
    from bot.handlers.game import jail_service
    if target_user_id != user_id and jail_service.is_skipping_day(
        db_session, game_id, target_user_id, target_year, target_day, current_date
    ):
        return False, "target_jailed", 0

    # Обрабатываем покупку с комиссией
    success, message, commission = process_purchase(
        db_session, game_id, user_id, price, year,
        f"shop_double_chance_for_{target_user_id}"
    )

    if not success:
        return False, message, 0

    # Создаём запись о покупке
    purchase = DoubleChancePurchase(
        game_id=game_id,
        buyer_id=user_id,
        target_id=target_user_id,
        year=target_year,
        day=target_day,
        is_used=False
    )
    db_session.add(purchase)
    db_session.commit()

    logger.info(f"User {user_id} bought double chance for user {target_user_id} in game {game_id} for {target_year}-{target_day}, commission: {commission}")
    return True, "success", commission


def create_prediction(db_session, game_id: int, user_id: int, predicted_user_ids: List[int], year: int, day: int) -> tuple[bool, str, int]:
    """
    Создать предсказание пидора дня с несколькими кандидатами.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры (внутренний ID в БД)
        user_id: ID пользователя (кто предсказывает)
        predicted_user_ids: Список ID предсказываемых пользователей
        year: Год предсказания
        day: День предсказания

    Returns:
        Кортеж (success, message, commission_amount)
    """
    import json

    # Получаем конфигурацию для чата по game_id
    config = get_config_by_game_id(db_session, game_id)
    constants = config.constants

    # Проверяем, включена ли фича
    if not constants.prediction_enabled:
        logger.debug(f"Prediction disabled for game {game_id}")
        return False, "feature_disabled", 0

    # Проверяем, нет ли уже предсказания на этот день
    stmt = select(Prediction).where(
        Prediction.game_id == game_id,
        Prediction.user_id == user_id,
        Prediction.year == year,
        Prediction.day == day
    )
    existing_prediction = db_session.exec(stmt).first()

    if existing_prediction:
        return False, "already_exists", 0

    # Обрабатываем покупку с комиссией
    success, message, commission = process_purchase(
        db_session, game_id, user_id, constants.prediction_price, year, "shop_prediction"
    )

    if not success:
        return False, message, 0

    # Создаем предсказание с JSON-списком кандидатов
    prediction = Prediction(
        game_id=game_id,
        user_id=user_id,
        predicted_user_ids=json.dumps(predicted_user_ids),
        year=year,
        day=day,
        is_correct=None
    )

    db_session.add(prediction)
    db_session.commit()

    logger.info(f"User {user_id} created prediction for users {predicted_user_ids} in game {game_id} for day {year}-{day}, commission: {commission}")

    return True, "success", commission


def get_active_effects(db_session, game_id: int, user_id: int, current_date: date, immunity_cooldown_days: int = 7) -> dict:
    """
    Получить информацию об активных эффектах пользователя.

    Args:
        db_session: Сессия базы данных
        game_id: ID игры
        user_id: ID пользователя
        current_date: Текущая дата

    Returns:
        Словарь с ключами:
        - immunity_active: bool - активна ли защита на завтра
        - immunity_date: str - дата действия защиты (если активна)
        - double_chance_bought_today: bool - куплен ли двойной шанс на завтра
        - prediction_exists: bool - есть ли предсказание на завтра
        - is_officer: bool - действующий участковый
    """
    from bot.app.models import DoubleChancePurchase, Prediction

    effect = get_or_create_player_effects(db_session, game_id, user_id)

    # Вычисляем завтрашний день
    current_year = current_date.year
    target_year, target_day = calculate_next_day(current_date, current_year)

    # Проверяем защиту (активна на завтра)
    immunity_active = (effect.immunity_year == target_year and effect.immunity_day == target_day)
    immunity_date = None
    if immunity_active:
        from bot.handlers.game.shop_helpers import format_date_readable
        immunity_date = format_date_readable(effect.immunity_year, effect.immunity_day)

    # Проверяем покупку двойного шанса на завтра
    stmt = select(DoubleChancePurchase).where(
        DoubleChancePurchase.game_id == game_id,
        DoubleChancePurchase.buyer_id == user_id,
        DoubleChancePurchase.year == target_year,
        DoubleChancePurchase.day == target_day
    )
    double_chance_bought_today = db_session.exec(stmt).first() is not None

    # Проверяем предсказание на завтра
    stmt = select(Prediction).where(
        Prediction.game_id == game_id,
        Prediction.user_id == user_id,
        Prediction.year == target_year,
        Prediction.day == target_day
    )
    prediction_exists = db_session.exec(stmt).first() is not None

    # Проверяем кулдаун покупателя (только если защита не активна на завтра)
    immunity_on_cooldown = False
    immunity_cooldown_until = None
    if not immunity_active and effect.immunity_last_used:
        last_used_date = effect.immunity_last_used.date() if isinstance(effect.immunity_last_used, datetime) else effect.immunity_last_used
        cooldown_end = last_used_date + timedelta(days=immunity_cooldown_days)
        if current_date < cooldown_end:
            immunity_on_cooldown = True
            from bot.handlers.game.shop_helpers import format_date_readable
            immunity_cooldown_until = format_date_readable(cooldown_end.year, cooldown_end.timetuple().tm_yday)

    from bot.handlers.game.jail_service import get_officer
    officer = get_officer(db_session, game_id)
    return {
        'is_officer': officer is not None and officer.user_id == user_id,
        'immunity_active': immunity_active,
        'immunity_date': immunity_date,
        'immunity_on_cooldown': immunity_on_cooldown,
        'immunity_cooldown_until': immunity_cooldown_until,
        'double_chance_bought_today': double_chance_bought_today,
        'prediction_exists': prediction_exists
    }
