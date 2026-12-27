"""Helper functions for shop functionality."""
import logging
from html import escape as html_escape
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from bot.app.models import TGUser

# Получаем логгер для этого модуля
logger = logging.getLogger(__name__)

# Константа для идентификации callback магазина
SHOP_CALLBACK_PREFIX = 'shop_'


def format_date_readable(year: int, day: int) -> str:
    """
    Форматировать year+day в читаемую дату.

    Args:
        year: Год
        day: День года (1-366)

    Returns:
        Строка вида "9 января" или "1 января 2027"
    """
    # Создаём дату из года и дня
    date_obj = datetime(year, 1, 1) + timedelta(days=day - 1)

    # Форматируем
    months_ru = [
        'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
        'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'
    ]

    current_year = datetime.now().year
    if year == current_year:
        return f"{date_obj.day} {months_ru[date_obj.month - 1]}"
    else:
        return f"{date_obj.day} {months_ru[date_obj.month - 1]} {year}"


def format_shop_callback_data(item_type: str, owner_user_id: int) -> str:
    """
    Форматирует callback_data для кнопки магазина.

    Args:
        item_type: Тип товара ('immunity', 'double', 'predict')
        owner_user_id: ID владельца магазина (кто вызвал команду)

    Returns:
        Строка в формате 'shop_{item_type}_{owner_user_id}'
    """
    return f"{SHOP_CALLBACK_PREFIX}{item_type}_{owner_user_id}"


def parse_shop_callback_data(callback_data: str) -> Tuple[str, int]:
    """
    Парсит callback_data для получения item_type и owner_user_id.

    Args:
        callback_data: Строка callback_data в формате 'shop_{item_type}_{owner_user_id}'
                      или 'shop_{item_type}_confirm_{target_user_id}_{owner_user_id}'

    Returns:
        Кортеж (item_type, owner_user_id)

    Raises:
        ValueError: Если формат callback_data некорректен
    """
    logger.info(f"Parsing shop callback_data: {callback_data}")

    if not callback_data.startswith(SHOP_CALLBACK_PREFIX):
        raise ValueError(f"Invalid callback_data format: {callback_data}")

    # Убираем префикс и разделяем по '_'
    data = callback_data[len(SHOP_CALLBACK_PREFIX):]
    parts = data.split('_')

    logger.info(f"Callback data parts: {parts} (count: {len(parts)})")

    # Обрабатываем разные форматы callback_data
    if len(parts) == 2:
        # Формат: shop_{item_type}_{owner_user_id}
        try:
            item_type = parts[0]
            owner_user_id = int(parts[1])
            logger.info(f"Parsed as basic format: item_type={item_type}, owner_user_id={owner_user_id}")
            return item_type, owner_user_id
        except ValueError as e:
            raise ValueError(f"Invalid callback_data format: {callback_data}") from e

    elif len(parts) == 4 and parts[1] == 'confirm':
        # Формат: shop_{item_type}_confirm_{target_user_id}_{owner_user_id}
        try:
            item_type = parts[0]
            owner_user_id = int(parts[3])
            logger.info(f"Parsed as confirm format: item_type={item_type}, owner_user_id={owner_user_id}")
            return item_type, owner_user_id
        except ValueError as e:
            raise ValueError(f"Invalid callback_data format: {callback_data}") from e
    else:
        raise ValueError(f"Invalid callback_data format: {callback_data}")


def create_shop_keyboard(owner_user_id: int, chat_id: int, active_effects: dict = None) -> InlineKeyboardMarkup:
    """
    Создаёт клавиатуру магазина с кнопками товаров.

    Args:
        owner_user_id: ID владельца магазина (кто вызвал команду)
        chat_id: ID чата для получения конфигурации
        active_effects: Словарь с информацией об активных эффектах

    Returns:
        InlineKeyboardMarkup с кнопками товаров
    """
    from bot.handlers.game.shop_service import get_shop_items
    items = get_shop_items(chat_id)
    buttons = []

    logger.info(f"Creating shop keyboard for owner_user_id: {owner_user_id}, chat_id: {chat_id}")

    for item in items:
        # Определяем, активен ли товар
        is_active = False
        if active_effects:
            if item['callback_data'] == 'shop_immunity' and active_effects.get('immunity_active'):
                is_active = True
            elif item['callback_data'] == 'shop_double' and active_effects.get('double_chance_bought_today'):
                is_active = True
            elif item['callback_data'] == 'shop_predict' and active_effects.get('prediction_exists'):
                is_active = True

        # Проверяем кулдаун иммунитета для кнопки
        is_cooldown = (
            active_effects
            and item['callback_data'] == 'shop_immunity'
            and active_effects.get('immunity_on_cooldown')
        )

        # Формируем текст кнопки с индикатором активности
        if item['callback_data'] == 'shop_credit' and active_effects and active_effects.get('credit_debt'):
            from bot.handlers.game.text_static import CREDIT_SHOP_DEBT_BUTTON
            button_text = CREDIT_SHOP_DEBT_BUTTON.format(left=active_effects['credit_debt'])
        elif item['callback_data'] == 'shop_duel' and active_effects and active_effects.get('is_officer'):
            button_text = f"🔒 {item['short_name']}"
        elif is_active:
            button_text = f"✅ {item['short_name']} · {item['price']} 🪙"
        elif is_cooldown:
            button_text = f"⏳ {item['short_name']} · {item['price']} 🪙"
        elif item['price'] is None:
            # Для действий без цены (передача, банк)
            button_text = item['short_name']
        elif item.get('price_from'):
            button_text = f"{item['short_name']} · от {item['price']} 🪙"
        else:
            button_text = f"{item['short_name']} · {item['price']} 🪙"

        # Создаём callback_data с типом товара и ID владельца
        callback_data = format_shop_callback_data(item['callback_data'].replace('shop_', ''), owner_user_id)

        logger.info(f"Created callback_data for {item['name']}: {callback_data}")

        button = InlineKeyboardButton(
            text=button_text,
            callback_data=callback_data
        )

        buttons.append(button)

    # Долг должен быть виден и погашаем даже при выключенных кредитах
    if (
        active_effects and active_effects.get('credit_debt')
        and not any(item['callback_data'] == 'shop_credit' for item in items)
    ):
        from bot.handlers.game.text_static import CREDIT_SHOP_DEBT_BUTTON
        buttons.append(InlineKeyboardButton(
            text=CREDIT_SHOP_DEBT_BUTTON.format(left=active_effects['credit_debt']),
            callback_data=format_shop_callback_data('credit', owner_user_id),
        ))

    keyboard = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    keyboard.append([InlineKeyboardButton(
        text="ℹ️ Что тут можно купить",
        callback_data=format_shop_callback_data('help', owner_user_id),
    )])

    return InlineKeyboardMarkup(keyboard)


def create_shop_help_keyboard(owner_user_id: int) -> InlineKeyboardMarkup:
    """Создать кнопку возврата из справочника в магазин."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "⬅️ Назад в магазин",
            callback_data=format_shop_callback_data('back', owner_user_id),
        )
    ]])


def create_prediction_keyboard(
    players: List[TGUser],
    owner_user_id: int,
    candidates_count: int,
    selected_ids: List[int] = None
) -> InlineKeyboardMarkup:
    """
    Создаёт клавиатуру для выбора кандидатов для предсказания.

    Args:
        players: Список игроков (TGUser объекты)
        owner_user_id: ID владельца магазина (кто вызвал команду)
        candidates_count: Сколько кандидатов нужно выбрать
        selected_ids: Уже выбранные кандидаты (список ID)

    Returns:
        InlineKeyboardMarkup с кнопками игроков
    """
    selected_ids = selected_ids or []
    keyboard = []

    # Кнопка подтверждения в начале (активна только когда выбрано нужное количество)
    if len(selected_ids) == candidates_count:
        keyboard.append([InlineKeyboardButton(
            f"✅ Подтвердить ({candidates_count} кандидат{'а' if candidates_count < 5 else 'ов'})",
            callback_data=f"{SHOP_CALLBACK_PREFIX}predict_confirm_{owner_user_id}"
        )])
    else:
        remaining = candidates_count - len(selected_ids)
        keyboard.append([InlineKeyboardButton(
            f"⏳ Выберите ещё {remaining} кандидат{'а' if remaining < 5 else 'ов'}",
            callback_data="noop"
        )])

    row = []

    for player in players:
        # Формируем текст кнопки из имени пользователя
        button_text = player.first_name
        if player.last_name:
            button_text += f" {player.last_name}"

        # Отмечаем уже выбранных
        prefix = "✅ " if player.id in selected_ids else ""
        button_text = f"{prefix}{button_text}"

        # Создаём callback_data в формате shop_predict_select_{player_id}_{owner_user_id}
        callback_data = f"{SHOP_CALLBACK_PREFIX}predict_select_{player.id}_{owner_user_id}"

        button = InlineKeyboardButton(
            text=button_text,
            callback_data=callback_data
        )

        row.append(button)

        # Если ряд заполнен (2 кнопки), добавляем его в клавиатуру
        if len(row) >= 2:
            keyboard.append(row)
            row = []

    # Добавляем оставшиеся кнопки
    if row:
        keyboard.append(row)

    # Кнопка отмены
    keyboard.append([InlineKeyboardButton(
        "❌ Отмена",
        callback_data=f"{SHOP_CALLBACK_PREFIX}cancel_{owner_user_id}"
    )])

    return InlineKeyboardMarkup(keyboard)


def create_double_chance_keyboard(
    players: List[TGUser],
    owner_user_id: int,
    callback_prefix: str = None,
    double_chance_prices: Optional[Dict[int, Tuple[int, int]]] = None,
    show_counts: bool = False,
) -> InlineKeyboardMarkup:
    """
    Создаёт клавиатуру для выбора игрока для двойного шанса или передачи.

    Args:
        players: Список игроков (TGUser объекты)
        owner_user_id: ID владельца магазина (кто вызвал команду)
        callback_prefix: Префикс для callback_data (по умолчанию 'shop_double_confirm')
        double_chance_prices: {player_id: (сколько уже куплено, цена следующего)}. Если передан,
            в callback_data добавляется цена ({prefix}_{target}_{owner}_{price}), а при
            show_counts и count > 0 в подпись — «Имя ×N · P🪙». Если None — как раньше.
        show_counts: показывать счётчик и цену в подписи (включается при step > 0)

    Returns:
        InlineKeyboardMarkup с кнопками игроков
    """
    # Используем переданный префикс или дефолтный
    prefix = callback_prefix if callback_prefix else f"{SHOP_CALLBACK_PREFIX}double_confirm"

    keyboard = []
    row = []

    for player in players:
        # Формируем текст кнопки из имени пользователя
        button_text = player.first_name
        if player.last_name:
            button_text += f" {player.last_name}"

        # Создаём callback_data в формате {prefix}_{target_user_id}_{owner_user_id}
        callback_data = f"{prefix}_{player.id}_{owner_user_id}"
        if double_chance_prices is not None:
            count, next_price = double_chance_prices.get(player.id, (0, 0))
            callback_data += f"_{next_price}"
            if show_counts and count > 0:
                button_text += f" ×{count} · {next_price}🪙"

        button = InlineKeyboardButton(
            text=button_text,
            callback_data=callback_data
        )

        row.append(button)

        # Если ряд заполнен (2 кнопки), добавляем его в клавиатуру
        if len(row) >= 2:
            keyboard.append(row)
            row = []

    # Добавляем оставшиеся кнопки
    if row:
        keyboard.append(row)

    return InlineKeyboardMarkup(keyboard)


def create_transfer_amount_keyboard(
    balance: int, receiver_id: int, owner_user_id: int, chat_id: int, *, commission_percent: float,
) -> InlineKeyboardMarkup:
    """
    Создаёт клавиатуру для выбора суммы передачи.

    Args:
        balance: Баланс отправителя
        receiver_id: ID получателя (внутренний ID БД)
        owner_user_id: Telegram ID владельца магазина
        chat_id: ID чата для получения конфигурации
        commission_percent: Ставка с экрана выбора суммы

    Returns:
        InlineKeyboardMarkup с кнопками выбора суммы
    """
    from bot.handlers.game.cbr_service import calculate_commission_amount
    from bot.handlers.game.config import get_config

    # Получаем конфигурацию для чата
    config = get_config(chat_id)

    # Проверяем, включены ли переводы
    if not config.constants.transfer_enabled:
        # Если переводы отключены, возвращаем пустую клавиатуру с кнопкой "Назад"
        keyboard = [[InlineKeyboardButton(
            "⬅️ Назад",
            callback_data=f"shop_back_{owner_user_id}"
        )]]
        return InlineKeyboardMarkup(keyboard)

    keyboard = []

    # Рассчитываем суммы (только если >= transfer_min_amount)
    amounts = [
        (balance // 4, "25%"),
        (balance // 2, "50%"),
        (balance * 3 // 4, "75%"),
        (balance, "100%")
    ]

    for amount, label in amounts:
        if amount >= config.constants.transfer_min_amount:
            fee = calculate_commission_amount(amount, commission_percent=commission_percent)
            if fee < amount:
                keyboard.append([InlineKeyboardButton(
                    text=f"{amount} 💰 ({label}) → {amount - fee} 💰",
                    callback_data=f"shop_pay_{receiver_id}_{amount}_{owner_user_id}_{fee}",
                )])

    # Кнопка "Назад"
    keyboard.append([InlineKeyboardButton(
        "⬅️ Назад",
        callback_data=f"shop_back_{owner_user_id}"
    )])

    return InlineKeyboardMarkup(keyboard)


def format_shop_menu_message(balance: int, chat_id: int, user_name: str = None, active_effects: dict = None) -> str:
    """
    Форматирует компактное сообщение меню магазина.

    Args:
        balance: Текущий баланс пользователя
        chat_id: ID чата для получения конфигурации
        user_name: Имя пользователя, чей это магазин (опционально)
        active_effects: Информация об активных эффектах

    Returns:
        Отформатированное сообщение в формате Markdown V2
    """
    from bot.utils import escape_markdown2, format_number
    from bot.handlers.game.cbr_service import calculate_commission_percent

    # Получаем текущую ключевую ставку для отображения
    commission_rate = calculate_commission_percent()

    # Формируем заголовок с балансом и именем пользователя
    balance_str = format_number(balance)

    # Долг стоит сразу под балансом, чтобы кредитные койны не выглядели своими
    credit_info = ""
    if active_effects and active_effects.get('credit_debt'):
        from bot.handlers.game.text_static import (
            SHOP_BALANCE_CREDIT, SHOP_BALANCE_CREDIT_OVERDUE, SHOP_BALANCE_NET,
        )
        debt = active_effects['credit_debt']
        template = SHOP_BALANCE_CREDIT_OVERDUE if active_effects.get('credit_overdue') else SHOP_BALANCE_CREDIT
        credit_info = "\n".join([
            template.format(left=debt, due=escape_markdown2(active_effects.get('credit_due', ''))),
            SHOP_BALANCE_NET.format(net=escape_markdown2(str(balance - debt))),
        ]) + "\n"

    if user_name:
        user_name_escaped = escape_markdown2(user_name)
        header = (
            f"🏪 *Магазин пидор\\-койнов*\n👤 Владелец: *{user_name_escaped}*\n\n"
            f"💰 Баланс: *{balance_str}* 🪙\n{credit_info}\n"
        )
    else:
        header = f"🏪 *Магазин пидор\\-койнов*\n\n💰 Ваш баланс: *{balance_str}* 🪙\n{credit_info}\n"

    commission_info = (
        f"ℹ️ Комиссия: *{escape_markdown2(str(commission_rate))}%* от цены, "
        "минимум 1 🪙 — всё в банк чата\\.\n"
    )

    statuses = []
    if active_effects:
        if active_effects.get('is_officer'):
            from bot.handlers.game.config import get_config
            status = "👮 Ты участковый."
            if get_config(chat_id).constants.duel_enabled:
                status += " Тебя могут вызвать на дуэль, но ты не можешь начать её сам."
            statuses.append(escape_markdown2(status))
        if active_effects.get('immunity_active'):
            date = escape_markdown2(active_effects.get('immunity_date', ''))
            statuses.append(f"🛡 Защита активна на {date}")
        elif active_effects.get('immunity_on_cooldown'):
            until = escape_markdown2(active_effects.get('immunity_cooldown_until', ''))
            statuses.append(f"⏳ Защита на кулдауне до {until}")
        if active_effects.get('double_chance_bought_today'):
            statuses.append("🎲 Двойной шанс уже куплен на завтра")
        if active_effects.get('prediction_exists'):
            statuses.append("🔮 Предсказание уже создано")
        if active_effects.get('deposit_amount'):
            from bot.handlers.game.text_static import SHOP_STATUS_DEPOSIT
            statuses.append(escape_markdown2(SHOP_STATUS_DEPOSIT.format(
                amount=active_effects['deposit_amount'],
                matures=active_effects.get('deposit_matures', ''),
            )))

    status_info = ""
    if statuses:
        status_info = "\n" + "\n".join(statuses) + "\n"

    footer = "\n_Нажмите товар — бот покажет детали и следующий шаг:_"
    return header + commission_info + status_info + footer


def format_shop_help_message(chat_id: int) -> str:
    """Собрать полный справочник по доступным в чате товарам."""
    from bot.handlers.game.cbr_service import calculate_commission_percent
    from bot.handlers.game.shop_service import get_shop_items

    lines = ["ℹ️ <b>Что есть в магазине</b>", ""]
    for item in get_shop_items(chat_id):
        price = ""
        if item['price'] is not None:
            from_text = "от " if item.get('price_from') else ""
            price = f" — <b>{from_text}{item['price']} 🪙</b>"
        lines.extend([
            f"<b>{html_escape(item['name'])}</b>{price}",
            html_escape(item['description']),
            "",
        ])

    commission_rate = html_escape(str(calculate_commission_percent()))
    lines.extend([
        f"ℹ️ Комиссия сейчас: <b>{commission_rate}%</b>, минимум 1 🪙.",
        "Она не списывается сверху: берётся из цены, перевода или ставки и уходит в банк чата.",
        "",
        "После выбора товара бот покажет детали и следующий шаг.",
    ])
    return "\n".join(lines)
