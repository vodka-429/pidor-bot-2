REGISTRATION_SUCCESS = r"""*OK\!* Ты теперь участвуешь в игре "*Пидор Дня*"\!"""
REGISTRATION_MANY_SUCCESS = r"""*OK\!* {username} теперь участвует в игре "*Пидор Дня*"\!"""
ERROR_ALREADY_REGISTERED = r"""Эй\, ты уже в игре\!"""
ERROR_ALREADY_REGISTERED_MANY = r"""Эй\, {username} уже в игре\!"""
REMOVE_REGISTRATION = """*OK\\!* Ты больше *не* участвуешь в игре "*Пидор Дня*"\\!\n_P\\.S\\. Но всё равно пидор\\!_"""
REMOVE_REGISTRATION_ERROR = r"""Ээээ\, тьфу\, ты и так не зарегестрирован\!"""
PLAYER_REMOVE_SUCCESS = r"""✅ Удалено {count} игрок\(ов\)\: {usernames}"""
PLAYER_REMOVE_NONE = r"""✅ Все игроки в чате\, удалять некого\."""
PLAYER_REMOVE_NOT_ADMIN = r"""❌ Только администратор чата может удалять игроков\."""
CURRENT_DAY_GAME_RESULT = r"""Согласно моей информации, по результатам сегодняшнего розыгрыша *пидор дня* \- {username}\!"""
STATS_ALL_TIME = """Топ\\-50 *пидоров* за все время:\n\n{player_stats}\nВсего участников — {player_count}"""
STATS_CURRENT_YEAR = """Топ\\-50 *пидоров* за текущий год\\:\n\n{player_stats}\nВсего участников — {player_count}"""
STATS_LIST_ITEM = """*{number}\\.* {username} — {amount} раз\\(а\\)\n"""
STATS_LIST_ITEM_INACTIVE = """*{number}\\.* {username} _\\(вышел, пидор\\)_ — {amount} раз\\(а\\)\n"""
STATS_PERSONAL = """{username}, ты был\\(а\\) *пидором дня* — _{amount}_ раз\\!"""
YEAR_RESULTS_ANNOUNCEMENT = r"""Йо\-хо\-хо\! __С Новым Годом__\! Узнай\, кто же стал пидором {year} года: /pidor{year}"""
YEAR_RESULTS_WINNER = r"*Пидор {year} года* — {username}\!"
YEAR_RESULTS_LEADER = "*Лидер {year} года* — {username}"
YEAR_RESULTS_LEADERS = "*Лидеры {year} года*"
YEAR_RESULTS_TIE = "*Ничья за первое место в {year} году*"
YEAR_RESULTS_PENDING = r"Итоги — после розыгрыша 31 декабря\."
YEAR_RESULTS_MISSED = r"31 декабря в этом чате не играли\."
YEAR_RESULTS_EMPTY = r"За {year} год нет результатов\."
YEAR_RESULTS_MSG = """{heading}\n\nТоп\\-50 пидоров за {year} год:\n\n{player_list}\n"""
ERROR_NOT_ENOUGH_PLAYERS = """Нужно как минимум два игрока, чтобы начать игру! Зарегистрируйся используя /pidoreg"""
ERROR_ZERO_PLAYERS = """Зарегистрированных в игру еще нет, а значит пидор ты - {username}!"""

# Tie-breaker сообщения
TIEBREAKER_SUMMARY = r"🏆 Победитель дополнительного розыгрыша — *{username}*\!"
TIEBREAKER_ANNOUNCEMENT = """🎲 *TIE\\-BREAKER\\!*

Обнаружено *{count}* лидеров года с одинаковым счётом\\!

Лидеры: {leaders}

Запускаем дополнительный розыгрыш для определения единственного победителя года\\.\\.\\. 🏆"""

TIEBREAKER_RESULT = """🏆 *ПОБЕДИТЕЛЬ {year} ГОДА\\!*

После напряжённого tie\\-breaker розыгрыша победителем года становится:

*{username}*

Поздравляем\\! 🎉"""

# Драматические сообщения о пропущенных днях
MISSED_DAYS_1 = r"""⚠️ *Внимание\!* Вчера розыгрыш не проводился\.\.\. Кто\-то забыл про игру\? 🤔"""
MISSED_DAYS_2_3 = r"""⚠️ *Тревога\!* Прошло уже *{days}* дня без розыгрыша\! Неужели все забыли про священный ритуал\? 😱"""
MISSED_DAYS_4_7 = r"""🚨 *ВНИМАНИЕ\!* Уже *{days}* дней без розыгрыша\! Это начинает напоминать катастрофу\.\.\. Традиция в опасности\! 😨"""
MISSED_DAYS_8_14 = r"""🔥 *КРИТИЧЕСКАЯ СИТУАЦИЯ\!* *{days}* дней без розыгрыша\! Игра на грани исчезновения\! Кто\-нибудь\, спасите традицию\! 🆘"""
MISSED_DAYS_15_30 = r"""💀 *КАТАСТРОФА\!* Прошло уже *{days}* дней\!\!\! Игра практически мертва\! Это конец эпохи\? Неужели никто не помнит о великой традиции\?\! 😭"""
MISSED_DAYS_31_PLUS = r"""☠️ *АПОКАЛИПСИС\!* *{days}* дней без розыгрыша\!\!\! Игра превратилась в легенду\, в миф\.\.\. Но сегодня \- день возрождения\! Феникс восстаёт из пепла\! 🔥🦅"""

# Сообщения для финального голосования
FINAL_VOTING_OPEN_BUTTON = "🗳 Начать финальное голосование"
FINAL_VOTING_NO_CANDIDATES = r"Нет кандидатов для голосования\. Лидеры года и выбывшие игроки вне конкурса\."
FINAL_VOTING_DEADLINE = (
    r"Бот подведёт итоги перед розыгрышем *30 декабря*\. "
    r"Если его пропустят, голосуем до розыгрыша *31 декабря*\."
)

FINAL_VOTING_MESSAGE = """🎭 *Финальное голосование года\\!*

В этом году было пропущено *{missed_days}* дней розыгрыша\\. Ну и пидоры же вы\\!

Настало время справедливости\\! Начинается *взвешенное голосование*\\, где вес каждого голоса зависит от количества побед в этом году\\. Чем больше раз ты был пидором \\- тем больше твой голос весит\\.

*Веса игроков \\(кто сколько раз был пидором\\):*
{player_weights}

{excluded_leaders_info}

*Правила голосования:*
• Для голосования нужна хотя бы одна победа в этом чате за год\\.
• Список кандидатов зафиксирован\\. Перевыборы его не меняют\\.
• Выберите кандидатов нажатием на кнопки\\. Максимум *{max_votes}* выборов\\.
• {deadline}
{winner_text}

_Ваши голоса видны только вам\\._

Голосуйте мудро\\! Или тупо\\, как обычно\\. 🗳️"""

FINAL_VOTING_RESULTS = r"""🏆 *Результаты финального голосования\!*

Ну что\, пидоры\, подсчитали\! Победители: *{winners}*\!

*Результаты голосования:*
{voting_results}

*Распределение пропущенных дней:*
{days_distribution}

Поздравляем победителей\! Или не поздравляем\, хз\. Главное \- справедливость восторжествовала\!"""

FINAL_VOTING_STANDINGS = r"""📊 *Таблица за {year} год*
{year_stats}"""

FINAL_VOTING_STATUS_NOT_STARTED = r"""ℹ️ Финальное голосование ещё не запущено\.

Запустить его можно только 29 декабря по кнопке «Начать финальное голосование» под результатом /pidor\."""

FINAL_VOTING_STATUS_ACTIVE_WITH_VOTERS = r"""🗳️ *Финальное голосование активно\!*

Запущено: {started_at}
Пропущено дней: {missed_days}
Проголосовало: {voters_count} игроков

""" + FINAL_VOTING_DEADLINE

FINAL_VOTING_STATUS_COMPLETED = r"""✅ *Финальное голосование завершено\!*

Победители: *{winner}*
Завершено: {ended_at}
Распределено дней: {missed_days}

Всё\, можете расходиться\. Шоу окончено\!"""

# Сообщения для команды /pidormissed
MISSED_DAYS_INFO_WITH_LIST = """📊 *Пропущенные дни в этом году:*

Всего пропущено: *{count}* дней

Список пропущенных дней:
{days_list}"""

MISSED_DAYS_INFO_COUNT_ONLY = r"""📊 *Пропущенные дни в этом году:*

Всего пропущено: *{count}* дней

_Слишком много дней для отображения списка\._"""

VOTING_ENDED_RESPONSE = "пішов в хуй"

# Сообщения для системы пидор-койнов
COIN_INFO = """\n\n<code>🎉 {winner_username}: +{amount} пидор-койн(ов)</code>\n<code>🎉 {executor_username}: +{executor_amount} пидор-койн(ов) за запуск команды</code>"""
COIN_INFO_SELF_PIDOR = """\n\n<code>🎉 Сам себе пидор! +{amount} пидор-койн(ов)</code>"""

COIN_SWAP_MESSAGE = (
    "🔄 <b>Перераспределение богатства!</b>\nБалансы до бонусов и выплат розыгрыша\n\n"
    "<b>{poor_name}</b>: {poor_before} → {poor_after} монет(ы)\n"
    "<b>{rich_name}</b>: {rich_before} → {rich_after} монет(ы)"
)

# Сообщения для команд пидор-койнов
COINS_PERSONAL = """{username}, у тебя *{amount}* пидор\\-койн\\(ов\\)\\!"""
COINS_CURRENT_YEAR = """Топ\\-50 по *пидор\\-койнам* за текущий год\\:\n\n{player_stats}\nВсего участников — {player_count}"""
COINS_ALL_TIME = """Топ\\-50 по *пидор\\-койнам* за все время\\:\n\n{player_stats}\nВсего участников — {player_count}"""
COINS_LIST_ITEM = """*{number}\\.* {username} — {amount} койн\\(ов\\){deposit}\n"""
COINS_LIST_DEPOSIT = " \\(💼 {amount}\\)"
COIN_EARNED = """🎉 Поздравляем\\! Вы получили *{amount}* пидор\\-койн\\(ов\\) за победу в розыгрыше\\!"""

# Сообщения для достижений
ACHIEVEMENT_EARNED_TEMPLATE = "🏆 Достижение! {username} — {name}: +{reward} 💰"
ACHIEVEMENT_EARNED_NO_REWARD_TEMPLATE = "🏆 Достижение! {username} — {name}"
ACHIEVEMENTS_EARNED_HEADER = "\n\n🎖️ Новые достижения:"

# Сообщения для просмотра достижений
ACHIEVEMENTS_HEADER = "🎖️ *Достижения {user_name}:*"
ACHIEVEMENT_EARNED_FORMAT = "✅ {name} — {date}"
ACHIEVEMENT_NOT_EARNED_FORMAT = "⬜ {name}"
ACHIEVEMENTS_TOTAL_COINS = "\n\n💰 *Всего заработано:* {total} койнов"
ACHIEVEMENTS_EMPTY = "У вас пока нет достижений\\. Играйте\\, чтобы получить их\\!"


# Сообщения для магазина пидор-койнов
SHOP_ERROR_NOT_YOUR_SHOP = "❌ Это не твой магазин! Открой свой командой /pidorshop"

# Сообщения для кнопки "Дайте койнов"
GIVE_COINS_BUTTON_TEXT = "💰 Дайте койнов"
GIVE_COINS_SUCCESS = "✅ Вы получили +{amount} 💰! Баланс: {balance} 💰"
GIVE_COINS_ALREADY_CLAIMED = "❌ Вы уже получали койны сегодня!"
GIVE_COINS_ERROR_NOT_REGISTERED = "❌ Вы не зарегистрированы в игре! Используйте /pidoreg"
GIVE_COINS_ERROR_DISABLED = "❌ Раздача койнов отключена в этом чате"

# Сообщения для банка чата
BANK_INFO = """🏦 *Банк чата*

💰 Баланс: {balance} 💰

_Комиссии и остатки покупок накапливаются здесь\\._
_В будущем банк будет использоваться для розыгрышей\\!_"""


# ============================================================================
# Функции-генераторы сообщений с динамическими ценами из конфигурации
# ============================================================================

def _double_chance_price_md(c) -> str:
    """Цена двойного шанса для MarkdownV2: «от 8 койнов, +4 за каждый…» или «8 койнов»."""
    if c.double_chance_price_step > 0:
        return (
            f"от {c.double_chance_price} койнов\\, \\+{c.double_chance_price_step} "
            "за каждый следующий на того же игрока"
        )
    return f"{c.double_chance_price} койнов"


def get_shop_menu(config) -> str:
    """
    Генерирует меню магазина с актуальными ценами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        str: Форматированное меню магазина
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    return f"""🏪 *Магазин пидор\\-койнов*

💰 Ваш баланс: *{{balance}}* койн\\(ов\\)

*Доступные товары:*

🛡️ *Защита от пидора* \\({c.immunity_price} койнов\\)
Защищает от выбора пидором на следующий день\\.
Кулдаун: {c.immunity_cooldown_days} дней после использования\\.

🎲 *Двойной шанс* \\({_double_chance_price_md(c)}\\)
Удваивает шанс игрока стать пидором дня\\.
Действует один день \\- в завтрашнем розыгрыше\\.

🔮 *Предсказание* \\({c.prediction_price} койна\\)
Предскажите\\, кто станет пидором дня\\.
Если угадаете \\- получите {c.prediction_reward} койнов\\!

_Выберите товар нажатием на кнопку ниже\\._"""


def get_immunity_messages(config) -> dict:
    """
    Генерирует сообщения о защите с актуальными ценами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        dict: Словарь с сообщениями о защите
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    return {
        'item_desc': f"🛡️ Защита ({c.immunity_price} койнов)",
        'error_year_end': """🛡 Защита недоступна

31 декабря — последний розыгрыш года. В этот день защита не действует.

Завтра можно будет купить защиту на 1 января.

💰 Койны не списаны.""",
        'purchase_success': f"""✅ *Защита куплена\\!*

Вы защищены от выбора пидором *{{date}}*\\.
Списано: {c.immunity_price} койнов
Комиссия в банк: {{commission}} 🪙
Новый баланс: {{balance}} койн\\(ов\\)""",
        'purchase_success_for_other': f"""✅ *Защита куплена\\!*

Вы защитили *{{target_username}}* на *{{date}}*\\.
Списано: {c.immunity_price} койнов
Комиссия в банк: {{commission}} 🪙
Новый баланс: {{balance}} койн\\(ов\\)""",
        'error_insufficient_funds': f"❌ Недостаточно средств\\! Нужно {c.immunity_price} койнов\\, у вас: {{balance}}",
        'error_already_active': "❌ Защита уже активна на *{date}*\\!",
        'error_already_protected': "❌ *{{target_username}}* уже защищён игроком *{{buyer_username}}*\\!",
        'error_cooldown': "❌ Защита на кулдауне\\! Можно использовать снова с *{date}*",
        'activated_in_game': "🛡️ <b>{protected_username}</b> был(а) защищён(а) от выбора! Перевыбираем...\n\n<code>🎉 {protected_username_plain}: +{protected_amount} пидор-койн(ов) за спасение\n💰 {buyer_username_plain}: +{buyer_amount} пидор-койн(ов) за покупку защиты</code>",
        'select_player': """🛡️ *Выберите игрока для защиты*

Кого вы хотите защитить от пидора\\?

_Защита активируется на следующий день\\._"""
    }


def get_double_chance_messages(config) -> dict:
    """
    Генерирует сообщения о двойном шансе с актуальными ценами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        dict: Словарь с сообщениями о двойном шансе
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    return {
        'item_desc': "🎲 Двойной шанс",
        'purchase_success_self': f"""✅ *Двойной шанс куплен\\!*

Ваш шанс стать пидором удвоен на *{{date}}*\\.
Списано: {{price}} койнов
Комиссия в банк: {{commission}} 🪙
Новый баланс: {{balance}} койн\\(ов\\)""",
        'purchase_success_other': f"""✅ *Двойной шанс куплен\\!*

*{{buyer_username}}* подарил\\(а\\) двойной шанс игроку *{{target_username}}* на *{{date}}*\\.
Списано: {{price}} койнов
Комиссия в банк: {{commission}} 🪙
Новый баланс: {{balance}} койн\\(ов\\)""",
        'error_insufficient_funds': "❌ Недостаточно средств\\! Нужно {price} койнов\\, у вас: {balance}",
        'error_price_changed': "Цена изменилась, теперь {price} 🪙",
        'error_already_bought_today': "❌ Вы уже купили двойной шанс сегодня\\! Можно купить только один раз в день\\.",
        'error_already_bought_for': (
            "❌ Вы уже купили двойной шанс на *{date}*: игрок *{target_username}*\\. "
            "Можно купить только один раз в день\\."
        ),
        'activated_in_game': "🎲 <b>{username}</b> использовал(а) двойной шанс и победил(а)! Эффект израсходован.",
        'select_player': """🎲 *Выберите игрока для двойного шанса*

Кому вы хотите подарить двойной шанс\\?

_Двойной шанс удваивает вероятность стать пидором дня\\._"""
    }


def get_prediction_messages(config) -> dict:
    """
    Генерирует сообщения о предсказаниях с актуальными ценами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        dict: Словарь с сообщениями о предсказаниях
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    return {
        'item_desc': f"🔮 Предсказание ({c.prediction_price} койна)",
        'select_player': f"""🔮 *Выберите игрока для предсказания*

Кто\\, по вашему мнению\\, станет пидором дня\\?

_Если угадаете \\- получите {c.prediction_reward} койнов\\!_""",
        'purchase_success': f"""✅ *Предсказание создано\\!*

*{{buyer_username}}* предсказал\\(а\\)\\, что *{{predicted_username}}* станет пидором дня *{{date}}*\\.
Списано: {c.prediction_price} койна
Комиссия в банк: {{commission}} 🪙
Новый баланс: {{balance}} койн\\(ов\\)

Результат узнаете после розыгрыша\\!""",
        'error_insufficient_funds': f"❌ Недостаточно средств\\! Нужно {c.prediction_price} койна\\, у вас: {{balance}}",
        'error_already_exists': "❌ Вы уже сделали предсказание на сегодня\\!",
        'error_self': "❌ Нельзя предсказать самого себя\\!",
        'result_correct': f"""🎉 *Ваше предсказание сбылось\\!*

Вы правильно предсказали\\, что *{{predicted_username}}* станет пидором дня\\.
Награда: \\+{c.prediction_reward} койнов
Новый баланс: {{balance}} койн\\(ов\\)""",
        'result_incorrect': """😔 *Ваше предсказание не сбылось*

Вы предсказали *{predicted_username}*\\, но пидором дня стал\\(а\\) *{actual_username}*\\.
Удачи в следующий раз\\!""",
        'summary_header': """🔮 *Результаты предсказаний:*""",
        'summary_correct_item': f"""✅ {{username}} угадал\\(а\\)\\! \\+{c.prediction_reward} 🪙 \\(баланс: {{balance}}\\)""",
        'summary_incorrect_item': """❌ {username} не угадал\\(а\\)"""
    }


def get_reroll_messages(config) -> dict:
    """
    Генерирует сообщения о перевыборах с актуальными ценами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        dict: Словарь с сообщениями о перевыборах
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    return {
        'button_text': f"🔄 Перевыборы ({c.reroll_price} 💰)",
        'error_disabled': "❌ Перевыборы отключены в этом чате",
        'announcement': f"""🔄 <b>ПЕРЕВЫБОРЫ!</b>

👤 {{initiator_name}} заплатил(а) {c.reroll_price} 💰 за перевыбор!
❌ Бывший пидор: {{old_winner_name}}
{{winner_announcement}}

<code>🎉 {{initiator_name}}: -{c.reroll_price} пидор-койн(ов)</code>
<code>🎉 {{old_winner_name}}: сохраняет свои койны</code>
{{new_winner_coins_line}}{{protection_info}}{{double_chance_info}}{{predictions_info}}{{achievements_info}}""",
        # Строка награды нового победителя; при самопидоре заменяется на self_pidor_coins_line
        'new_winner_coins_line': "<code>🎉 {new_winner_name}: +{amount} пидор-койн(ов)</code>",
        'self_pidor_coins_line': "<code>🎉 Сам себе пидор! +{amount} пидор-койн(ов)</code>",
        'error_year_end': "🏆 Результат за 31 декабря окончательный. Перевыборы недоступны.",
        'error_already_used': "❌ Перевыбор уже использован сегодня",
        'error_insufficient_funds': f"❌ Недостаточно койнов! Баланс: {{balance}} 💰",
        'success_notification': "🔄 Перевыбор запущен!"
    }


def get_transfer_messages(config, commission_percent: float | None = None) -> dict:
    """
    Генерирует сообщения о переводах с актуальными параметрами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата
        commission_percent: Ставка на экране выбора получателя или суммы

    Returns:
        dict: Словарь с сообщениями о переводах
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    from bot.utils import escape_markdown2

    c = config.constants
    rate = "по ключевой ставке ЦБ РФ" if commission_percent is None else escape_markdown2(f"{commission_percent:g}%")
    fee_note = f"_Из суммы перевода в банк чата уйдёт комиссия {rate}, минимум 1 койн\\._"

    return {
        'select_player': f"""💸 *Выберите получателя*

Кому вы хотите передать койны\\?

{fee_note}
_Минимальная сумма: {c.transfer_min_amount} 🪙_""",
        'select_amount': f"""💸 *Выберите сумму перевода*

👤 Получатель: {{receiver_name}}
💰 Ваш баланс: {{balance}} 💰

{fee_note}
Слева сумма списания, справа — сколько придёт\\.""",
        'enter_amount': f"""💸 *Введите сумму перевода*

Получатель: *{{receiver_name}}*

Введите сумму койнов для перевода \\(минимум {c.transfer_min_amount}\\):

{fee_note}""",
        'success': """💸 *Перевод выполнен\\!*

👤 Отправитель: {sender_name}
👤 Получатель: {receiver_name}

📤 Отправлено: {amount_sent} 💰
📥 Получено: {amount_received} 💰
🏦 Комиссия в банк: {commission} 💰

💰 Баланс {sender_name}: {sender_balance} 💰
💰 Баланс {receiver_name}: {receiver_balance} 💰
🏦 Баланс банка: {bank_balance} 💰""",
        'error_cooldown': """❌ Вы уже совершали перевод сегодня\\.
Следующий перевод будет доступен завтра\\.""",
        'error_insufficient_funds': """❌ Недостаточно койнов\\!
Ваш баланс: {balance} 💰
Требуется: {amount} 💰""",
        'error_min_amount': f"❌ Минимальная сумма перевода: {c.transfer_min_amount} 💰",
        'error_self_transfer': "❌ Нельзя передавать койны себе"
    }


def get_toast_messages(config) -> dict:
    """
    Генерирует сообщения о тостах с актуальными параметрами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        dict: Словарь с сообщениями о тостах
    """
    from bot.handlers.game.config import ChatConfig

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    return {
        'select_player': f"""🍻 *Выберите получателя тоста*

За кого вы хотите поднять тост\\?

_Стоимость: {c.toast_price} койнов_
_Комиссия по ставке ЦБ РФ идёт в банк чата_""",
        'success': """🍻 *Тост поднят\\!*

👤 От: {sender_name}
👤 За: {receiver_name}

📤 Списано: {amount_sent} 💰
📥 Получено: {amount_received} 💰
🏦 Комиссия в банк: {commission} 💰

💰 Баланс {sender_name}: {sender_balance} 💰
💰 Баланс {receiver_name}: {receiver_balance} 💰""",
        'error_insufficient_funds': f"❌ Недостаточно койнов\\! Нужно {c.toast_price} 💰, а у вас: {{balance}} 💰",
    }


TOTALIZATOR_BET_PLACED = "✅ Ставка принята! Поставил(а) {stake} 🪙 за «{option}»"
TOTALIZATOR_ALREADY_BET = "❌ Ты уже поставил(а) на этот тотализатор!"
TOTALIZATOR_CLOSED = "❌ Тотализатор уже завершён."
TOTALIZATOR_DEADLINE_PASSED = "❌ Дедлайн прошёл — ставки больше не принимаются."
TOTALIZATOR_NOT_ENOUGH_COINS = "❌ Недостаточно монет! Нужно {stake} 🪙, у тебя {balance} 🪙."
TOTALIZATOR_NOT_REGISTERED = "❌ Ты не зарегистрирован(а) в игре."
TOTALIZATOR_RESOLVED_WIN = (
    "🏆 Тотализатор завершён!\n\n"
    "Победила сторона «{option}»{winners_line}\n\n"
    "Каждый победитель получает <b>{per_winner}</b> 🪙"
)
TOTALIZATOR_CANCELLED = (
    "❌ Тотализатор отменён.\n"
    "Каждый получает обратно {effective} 🪙 "
    "(комиссия {commission} 🪙 с каждого ушла в банк)."
)
TOTALIZATOR_REFUNDED = (
    "♻️ Все поставили на одну сторону — ставки возвращены.\n"
    "Каждый получает {effective} 🪙 (комиссия {commission} 🪙 с каждого ушла в банк)."
)
TOTALIZATOR_CREATE_PROMPT = (
    "🎰 Отправьте параметры тотализатора одним сообщением:\n"
    "<code>&lt;ставка&gt; &lt;ДД.ММ.ГГГГ&gt; &lt;описание&gt;</code>\n\n"
    "Пример:\n<code>15 {example_date} Спор с Олей в тимсе</code>\n\n"
    "↩️ <b>Ответьте именно на это сообщение.</b> \n"
    "Режим ввода закроется через 5 минут."
)
TOTALIZATOR_CREATE_CANCELLED = "❌ Создание тотализатора отменено."
TOTALIZATOR_CREATE_LIMIT_PLAYER = "❌ У тебя уже есть открытый тотализатор. Сначала завершите его."
TOTALIZATOR_CREATE_LIMIT_CHAT = "❌ В чате уже 3 открытых тотализатора. Дождитесь завершения."
TOTALIZATOR_CREATE_BAD_FORMAT = (
    "❌ Неверный формат. Отправьте:\n"
    "<code>&lt;ставка&gt; &lt;ДД.ММ.ГГГГ&gt; &lt;описание&gt;</code>"
)
TOTALIZATOR_CREATE_BAD_STAKE = "❌ Ставка должна быть целым числом ≥ 1."
TOTALIZATOR_CREATE_BAD_DATE = "❌ Неверная дата. Используйте формат ДД.ММ.ГГГГ (например 30.06.2026)."
TOTALIZATOR_CREATE_DATE_PAST = "❌ Дедлайн должен быть в будущем."


def get_rules_message(config) -> str:
    """
    Генерирует сообщение с правилами игры с актуальными ценами из конфигурации.

    Args:
        config: ChatConfig с константами для конкретного чата

    Returns:
        str: Форматированное сообщение с правилами
    """
    from bot.handlers.game.config import ChatConfig
    from bot.handlers.game.achievement_constants import ACHIEVEMENTS

    if not isinstance(config, ChatConfig):
        raise TypeError(f"Expected ChatConfig, got {type(config)}")

    c = config.constants

    # Формируем список достижений из констант
    achievements_list = []
    for code, achievement in ACHIEVEMENTS.items():
        if code == 'police_caller' and not c.duel_enabled:
            continue
        name = achievement['name']
        description = achievement['description']
        reward = achievement['reward']
        if reward > 0:
            achievements_list.append(f"• {name} \\- {description} \\(\\+{reward} 💰\\)")
        else:
            achievements_list.append(f"• {name} \\- {description}")

    achievements_text = "\n".join(achievements_list)

    return f"""📜 *Правила игры "Пидор Дня"*

🎮 *Основные правила:*
• Каждый день выбирается один пидор дня
• За победу начисляется {c.coins_per_win} пидор\\-койн\\(ов\\)
• За запуск команды /pidor начисляется {c.coins_per_command} пидор\\-койн
• Если сам себя выбрал \\- получаешь {c.coins_per_win * c.self_pidor_multiplier} пидор\\-койна

💰 *Магазин \\(/pidorshop\\):*
• 🛡️ Защита от пидора \\- {c.immunity_price} койнов
  Защищает от выбора на следующий день
  Кулдаун: {c.immunity_cooldown_days} дней

• 🎲 Двойной шанс \\- {_double_chance_price_md(c)}
  Удваивает шанс стать пидором
  Действует один день \\- в завтрашнем розыгрыше

• 🔮 Предсказание \\- {c.prediction_price} койна
  Угадай пидора дня
  Награда: {c.prediction_reward} койнов

🔄 *Перевыборы:*
• Стоимость: {c.reroll_price} койнов
• Можно использовать один раз в день
• Таймаут кнопки: {c.reroll_timeout_minutes} минут
• За 31 декабря перевыборов нет

💸 *Переводы \\(/pidorshop → Перевод\\):*
• Минимальная сумма: {c.transfer_min_amount} 🪙
• Комиссия по ключевой ставке ЦБ РФ, минимум 1 койн из суммы перевода в банк чата
• Один перевод в день

🍻 *Тост \\(/pidorshop → Тост\\):*
• Стоимость: {c.toast_price} койнов
• Комиссия по ставке ЦБ РФ идёт в банк чата
• Без ограничений на количество в день
• Можно поднять тост за себя

🎁 *Бесплатные койны:*
• Кнопка "Дайте койнов" под результатом
• Обычные игроки: {c.give_coins_amount} койн
• Победитель дня: {c.give_coins_winner_amount} койна
• Один раз в день

🎖️ *Достижения:*
{achievements_text}
• Просмотр достижений: /pidorshop → "🎖️ Мои достижения"

📊 *Команды:*
• /pidor \\- запустить розыгрыш
• /pidoreg \\- регистрация
• /pidorbirthday \\- задать день рождения \\(в этот день x4 шанс\\)
• /pidorstats \\- статистика
• /pidorcoinsme \\- баланс койнов
• /pidorcoinsstats \\- топ по койнам
• /pidorshop \\- магазин
• /pidorules \\- эти правила

_Удачи в игре\\! Или не удачи\\.\\.\\. 🎲_"""


# Бонус именинника
BIRTHDAY_SET = "🎂 Запомнил твой день рождения: {date}. В этот день шанс стать пидором будет x{mult}!"
BIRTHDAY_CLEARED = "Очистил твой день рождения."
BIRTHDAY_USAGE = (
    "Используй формат: /pidorbirthday DD.MM (например, /pidorbirthday 15.03).\n"
    "Чтобы стереть — /pidorbirthday clear."
)
BIRTHDAY_INVALID = "Не понял дату. " + BIRTHDAY_USAGE
BIRTHDAY_INFO_SET = "У тебя установлен день рождения: {date}."
BIRTHDAY_INFO_NONE = "День рождения не установлен. " + BIRTHDAY_USAGE
BIRTHDAY_DISABLED = "Бонус именинника в этом чате выключен."

# Анонсы в /pidor (HTML)
BIRTHDAY_ANNOUNCEMENT_SINGLE = "🎂 Сегодня день рождения у <b>{names}</b> — шанс стать пидором x{mult}!"
BIRTHDAY_ANNOUNCEMENT_MULTIPLE = "🎂 Сегодня дни рождения сразу у нескольких игроков: <b>{names}</b> — у каждого шанс стать пидором x{mult}!"
BIRTHDAY_WIN_SUFFIX = "\n\n🎉 И в свой день рождения пидором становится <b>{username}</b>!"


# Раз на раз (дуэль) и менты (HTML)
DUEL_SHOP_NAME = "🥊 Раз на раз"
DUEL_SHOP_DESCRIPTION = (
    "Вызови богатого раз на раз. Ставишь до 20, соперник отвечает суммой до трёх твоих ставок. "
    "Дату боя и обе ставки увидишь перед вызовом. Кости кидает бот."
)
DUEL_SELECT_TARGET = "Бой на розыгрыше {date}. С кем раз на раз? Выбирай из тех, кто богаче."
DUEL_SELECT_STAKE = "Бой на розыгрыше {date}. Сколько ставишь? {target} ответит до ×{k}."
DUEL_ANNOUNCEMENT = (
    "🥊 <b>{challenger} вызывает {target} раз на раз!</b>\n"
    "Встреча за гаражами на розыгрыше <b>{date}</b>. Ставки {x} против {kx} 💰.\n"
    "{target}, денег уже нет - они в общаке."
)
DUEL_RESULT_HEADER = "🥊 <b>Раз на раз за гаражами:</b>"
DUEL_JAIL_REFUND_LINE = "🔒 {challenger} и {target} - бой отменён из-за ареста. Ставки вернули обоим."
DUEL_RESULT_LINE = (
    "{winner} 🎲{winner_roll} дал пизды {loser} 🎲{loser_roll} "
    "и уходит с {pot} 💰 (−{fee} в банк)"
)
DUEL_TIE_LINE = "🎲 Ничья, перебрасывают…"

POLICE_SHOP_NAME = "🚔 Вызвать ментов"
POLICE_DRAW = "📅 Разборки на {date}."
POLICE_SHOP_DESCRIPTION = "Отменяет разборки на указанный день. Ставки вернут. Все узнают, кто позвонил."
POLICE_SHOP_DESCRIPTION_OUTCOMES = (
    "Ментам звонят все, но приезжают они по-разному: могут разогнать разборки, "
    "повязать стукача, проигнорить вызов или обшмонать всех. Все узнают, кто позвонил."
)
POLICE_ANNOUNCEMENT = (
    "🚔 <b>{caller} вызвал ментов!</b>\n"
    "За гаражами патруль. Разборки отменены, ставки возвращены."
)
POLICE_CAUGHT_ANNOUNCEMENT = (
    "🚔 <b>{caller} вызвал ментов... и спалился!</b>\n"
    "Менты разогнали разборки, ставки вернули, а стукача поставили на учёт.\n"
    "🐀 Его {amount} койнов ушли пострадавшим: {shares}\n"
    "📋 Следующий звонок через {days}"
)
POLICE_CAUGHT_ANNOUNCEMENT_NO_SHARES = (
    "🚔 <b>{caller} вызвал ментов... и спалился!</b>\n"
    "Менты разогнали разборки, ставки вернули, а стукача поставили на учёт.\n"
    "📋 Следующий звонок через {days}"
)
POLICE_CAUGHT_ANNOUNCEMENT_EMPTY = (
    "🚔 <b>{caller} вызвал ментов... и спалился!</b>\n"
    "Разгонять было некого, а на учёт всё равно поставили.\n"
    "📋 Следующий звонок через {days}"
)
POLICE_IGNORED_ANNOUNCEMENT = (
    "🚔 <b>{caller} вызвал ментов!</b>\n"
    "📵 Менты сказали, что за гаражами не их район. Разборки в силе."
)
POLICE_IGNORED_ANNOUNCEMENT_EMPTY = (
    "🚔 <b>{caller} вызвал ментов!</b>\n"
    "📵 Менты сказали, что за гаражами не их район. Да там и пусто."
)
POLICE_SHAKEDOWN_ANNOUNCEMENT = (
    "🚔 <b>{caller} вызвал ментов!</b>\n"
    "👮 Менты обшмонали всех за гаражами: ставки на нелегальные разборки конфискованы в банк.\n"
    "{seizures}"
)
POLICE_SHAKEDOWN_ANNOUNCEMENT_EMPTY = (
    "🚔 <b>{caller} вызвал ментов!</b>\n"
    "👮 Менты обшмонали район, но за гаражами никого. Звонок впустую."
)
POLICE_DEPOSIT_CLOSED_SUFFIX = " (вклад закрыт досрочно)"


def format_days_ru(days: int) -> str:
    """1 день, 2 дня, 5 дней, 14 дней."""
    n = abs(days)
    if n % 100 in (11, 12, 13, 14):
        word = "дней"
    elif n % 10 == 1:
        word = "день"
    elif n % 10 in (2, 3, 4):
        word = "дня"
    else:
        word = "дней"
    return f"{days} {word}"


def police_shop_description(constants) -> str:
    """Описание «Вызвать ментов» в зависимости от включённых исходов."""
    from bot.handlers.game.config import police_outcomes_enabled
    if police_outcomes_enabled(constants):
        return POLICE_SHOP_DESCRIPTION_OUTCOMES
    return POLICE_SHOP_DESCRIPTION


DUEL_ERROR_TARGET_NOT_RICHER = "❌ Этот уже богаче не станет - выбирай того, у кого больше"
DUEL_ERROR_TARGET_BUSY = "❌ У {target} на этот розыгрыш уже есть разборка"
DUEL_ERROR_TARGET_JAILED = "🔒 {target} сидит. Пока не выйдет, вызвать на дуэль нельзя."
DUEL_ERROR_ALREADY_CHALLENGED = "❌ Ты сегодня уже звал кого-то"
DUEL_ERROR_ALREADY_IN_DUEL = "❌ У тебя на этот розыгрыш уже есть разборка"
DUEL_ERROR_POLICE_ON_DUTY = "❌ Менты уже дежурят у гаражей"
DUEL_ERROR_POLICE_CALLED = "❌ На этот розыгрыш ментов уже вызывали. Новых разборок не будет."
POLICE_ERROR_COOLDOWN = "❌ Ты недавно звонил в полицию. Следующий звонок: {date}"


# Вклады (HTML)
DEPOSIT_SHOP_NAME = "💼 Вклад"
DEPOSIT_SHOP_DESCRIPTION = (
    "Положить койны под процент от ключевой ставки ЦБ на 7, 14 или 30 дней. "
    "Проценты платит банк чата, ставка фиксируется при открытии. "
    "Досрочное снятие возвращает койны, но без процентов."
)
DEPOSIT_INTRO = (
    "💼 <b>Вклад</b>\n\n"
    "Ключевая ставка ЦБ сейчас - <b>{rate}%</b>. В игре это ставка за 30 дней: "
    "на 14 дней - половина, на 7 дней - четверть. Ставка фиксируется при открытии.\n"
    "Проценты платит банк чата, выплата одна, в конце срока, без капитализации. "
    "Досрочное снятие - без процентов. Один вклад на игрока, до {max_amount} 🪙.\n\n"
    "На какой срок?"
)
DEPOSIT_TERM_BUTTON = "{term} дн. · +{percent}%"
DEPOSIT_SELECT_AMOUNT = (
    "💼 <b>Вклад на {term} дн.</b> под {percent}%\n"
    "Сколько кладёшь? Минимум {min_amount} 🪙, на руках {wallet} 🪙."
)
DEPOSIT_AMOUNT_BUTTON = "{amount} 🪙 → +{interest}"
DEPOSIT_VIEW = (
    "💼 <b>Твой вклад</b>\n\n"
    "Сумма: <b>{amount}</b> 🪙\n"
    "Срок: {term} дн., открыт {opened}\n"
    "Выплата {matures}: <b>+{interest}</b> 🪙 процентов"
)
DEPOSIT_VIEW_ARRESTED = (
    "\n\n🔒 Вклад арестован: на нём висит долг по разборке «Раз на раз». "
    "Снять или получить выплату можно после разборки."
)
DEPOSIT_WITHDRAW_BUTTON = "↩️ Снять досрочно"
DEPOSIT_WITHDRAW_CONFIRM = (
    "Снять вклад досрочно? Вернётся <b>{amount}</b> 🪙, проценты ({interest} 🪙) сгорят - "
    "они вернутся в банк чата."
)
DEPOSIT_WITHDRAW_CONFIRM_BUTTON = "✅ Да, снять"
DEPOSIT_OPENED = (
    "✅ <b>Вклад открыт</b>: {amount} 🪙 на {term} дн. под {percent}%.\n"
    "{matures} вернётся {amount} + {interest} 🪙 процентов."
)
DEPOSIT_WITHDRAWN = "↩️ Вклад снят досрочно: {amount} 🪙 вернулись в кошелёк, проценты сгорели."
DEPOSIT_PAID_ON_WITHDRAW = "💼 Срок вклада уже вышел: {amount} + {interest} 🪙 зачислены."

DEPOSIT_ERROR_DISABLED = "❌ Вклады отключены в этом чате"
DEPOSIT_ERROR_BANK_EMPTY = "❌ Банк пуст, вклады закрыты"
DEPOSIT_ERROR_ALREADY_OPEN = "❌ У тебя уже есть открытый вклад"
DEPOSIT_ERROR_NO_DEPOSIT = "❌ Открытого вклада нет"
DEPOSIT_ERROR_ARRESTED = "❌ Вклад арестован до разборки «Раз на раз»"
DEPOSIT_ERROR_INSUFFICIENT = "❌ Недостаточно койнов на руках. Минимум {min_amount} 🪙."
DEPOSIT_ERROR_RATE_TOO_LOW = "❌ Ключевая ставка сейчас слишком низкая: проценты вышли бы меньше 1 🪙"
DEPOSIT_ERROR_GENERIC = "❌ Не получилось"
DEPOSIT_ERROR_AMOUNT = "❌ Такая сумма не подходит. Проверь минимум и потолок"

DEPOSIT_PAYOUT_HEADER = "💼 <b>Вклады созрели:</b>"
DEPOSIT_PAYOUT_LINE = "{user} забирает {amount} 🪙 и {interest} 🪙 процентов"
DEPOSIT_COLLECTED_LINE = (
    "💼 У {target} не хватило койнов на руках, вклад закрыт досрочно без процентов: "
    "{part} 🪙 ушли в банк дуэли."
)

# Вклады в личных сообщениях и банке (MarkdownV2)
BANK_INFO_DEPOSITS = "\n\n💼 На вкладах: {amount} 💰, из них в резерве на проценты: {interest} 💰"
COINS_PERSONAL_DEPOSIT = "\n💼 На вкладе: *{amount}* до {matures}"
SHOP_STATUS_DEPOSIT = "💼 Вклад {amount} 🪙 до {matures}"


# Казино: рулетка (бета, HTML)
ROULETTE_OPEN_BUTTON = "🎡 Открыть казино"
ROULETTE_SPIN_FRAME_DELAY = 1.5
ROULETTE_SPIN_FRAMES = [
    "🎡 <b>Крупье запускает колесо...</b>",
    "🎡 Колесо раскручивается, шарик летит по кругу ⚪",
    "🎡 Шарик замедляется и прыгает по ячейкам ⚪",
    "🎡 Ещё пара прыжков... ⚪",
    "🎡 Шарик замер. Крупье смотрит на колесо...",
]
ROULETTE_TABLE_HEADER = "🎰 <b>Казино: рулетка</b> <i>(бета)</i>"
ROULETTE_TABLE_BANK = "🏦 Банк казино: <b>{bank}</b> 💰, держит выплаты до <b>{limit}</b> 💰"
ROULETTE_TABLE_LAST = "🎲 Последние числа: {numbers}"
ROULETTE_TABLE_LAST_NONE = "🎲 Последние числа: пока нет"
ROULETTE_TABLE_BETS_HEADER = "📋 <b>Ставки на столе:</b>"
ROULETTE_TABLE_NO_BETS = "Пока никто не ставил."
ROULETTE_TABLE_MORE = "…и ещё {count} полей"
ROULETTE_TABLE_HINT = (
    "Выбери фишку и жми на поле. Колесо крутится на следующем розыгрыше пидора дня. "
    "Ставки можно снять до вращения."
)
ROULETTE_TABLE_CLOSED = "🎰 <b>Казино: рулетка</b> <i>(бета)</i>\n\n🔒 Стол закрыт, ставки больше не принимаются."
ROULETTE_RESULT_NUMBER = "🎡 Выпало: <b>{number}</b> {color}"
ROULETTE_WINNERS_HEADER = "🏆 <b>Выиграли:</b>"
ROULETTE_WIN_LINE = "{user} +{net} 🪙"
ROULETTE_LOSERS_HEADER = "🎵 <b>Крутится рулетка, играет джаз\nТы проиграл - ты пидарас!</b>"
ROULETTE_LOSE_LINE = "{user} −{net} 🪙"
ROULETTE_EVEN_HEADER = "🤝 При своих:"
ROULETTE_EVEN_LINE = "{user} — {bets}"
ROULETTE_NET_BETS_SEP = " — "
ROULETTE_ZERO_TEXT = "🟢 Зеро! Все внешние ставки уходят казино."
ROULETTE_HOUSE_LINE_PLUS = "🏦 Казино в плюсе: +{net} 💰 в банк чата"
ROULETTE_HOUSE_LINE_MINUS = "🏦 Казино в минусе: −{net} 💰 из банка чата"
ROULETTE_HOUSE_LINE_ZERO = "🏦 Казино при своих"
ROULETTE_PIDOR_LOST_LINE = "\n\n🎰 И проигрался в рулетку, и пидором стал - не день, а подарок."
ROULETTE_COLORS = {"red": "🔴", "black": "⚫", "green": "🟢"}

ROULETTE_FIELD_NAMES = {
    "red": "🔴 Красное",
    "black": "⚫ Чёрное",
    "even": "Чёт",
    "odd": "Нечет",
    "low": "1–18",
    "high": "19–36",
    "d1": "1–12",
    "d2": "13–24",
    "d3": "25–36",
}

# Короткие названия для строк итога вращения
ROULETTE_FIELD_SHORT_NAMES = {
    **ROULETTE_FIELD_NAMES,
    "red": "🔴",
    "black": "⚫",
}

ROULETTE_TOAST_BET = "Ставка {amount} на {field} · баланс {balance} · на столе {user_total}/{limit}"
ROULETTE_TOAST_BET_CAPPED = (
    "Ставка уменьшена до {amount} (на число не больше {number_max}) на {field} · "
    "баланс {balance} · на столе {user_total}/{limit}"
)
ROULETTE_TOAST_CHIP = "Фишка: {chip} 🪙"
ROULETTE_TOAST_WITHDRAWN = "Ставки сняты: {amount} 🪙 вернулись в кошелёк"
ROULETTE_MY_BETS = "Твои ставки:\n{bets}\nВсего {total} 🪙 из {limit}"
ROULETTE_MY_BETS_NONE = "Ты пока ничего не ставил"
ROULETTE_ERROR_DISABLED = "❌ Рулетка отключена в этом чате"
ROULETTE_ERROR_NOT_REGISTERED = "❌ Ты не в игре. Сначала /pidoreg"
ROULETTE_ERROR_TABLE_CLOSED = "❌ Стол уже закрыт"
ROULETTE_ERROR_NUMBER_LIMIT = "❌ На одно число не больше {number_max} 🪙"
ROULETTE_ERROR_PLAYER_LIMIT = "❌ За стол не больше {limit} 🪙 на игрока"
ROULETTE_ERROR_INSUFFICIENT = "❌ Не хватает койнов на фишку"
ROULETTE_ERROR_BANK_LIMIT = "❌ Казино не потянет такую выплату: резерв стола ограничен банком"
ROULETTE_ERROR_BANK_LIMIT_WITHDRAW = "❌ Казино сейчас не может отпустить эту ставку — она страхует другие ставки на столе"
ROULETTE_ERROR_NOTHING_TO_WITHDRAW = "У тебя нет ставок на этом столе"
ROULETTE_ERROR_ALREADY_OPEN = "🎡 Стол уже открыт. Команда /roulette покажет его внизу чата."
ROULETTE_ERROR_WINDOW_CLOSED = "🎡 Стол можно будет открыть после следующего основного розыгрыша /pidor."
ROULETTE_ERROR_STALE_DRAW = "🎡 Это прошлый розыгрыш. Используй /roulette для текущей игры."
ROULETTE_ERROR_TABLE_LIMIT = "❌ На этот игровой день стол уже был"
ROULETTE_ERROR_GENERIC = "❌ Не получилось"

# Рулетка в банке (MarkdownV2)
BANK_INFO_ROULETTE = "\n\n🎰 В резерве казино: {amount} 💰"


# ─── Кредиты ─────────────────────────────────────────────────────────────────

SHOP_QUOTE_CHANGED = "Условия изменились. Койны не списаны. Проверь новый расчёт и подтверди ещё раз."
CREDIT_SHOP_NAME = "💳 Кредит"
CREDIT_SHOP_DESCRIPTION = (
    "Взять койны из банка чата под проценты (вдвое выше вклада). Не вернёшь вовремя - штраф, "
    "плашка «должник» и закрытый магазин."
)
CREDIT_INTRO = (
    "💳 <b>Кредит из банка чата</b>\n\n"
    "Тебе сейчас дадут не больше <b>{limit}</b> 🪙 (личный лимит - заработок за 30 дней, "
    "не выше {max_amount}).\n"
    "Долг списывается сам на розыгрыше: из кошелька, потом со вклада. Не хватило - штраф "
    "{penalty}%, плашка «должник» и закрытый магазин.\n"
    "Тратить можно на что угодно. При просрочке закроются ещё переводы, тосты, вклад, "
    "тотализатор и дождь.\n\n"
    "Выбери срок:"
)
CREDIT_TERM_BUTTON = "{term} дн."
CREDIT_SELECT_AMOUNT = "💳 Кредит на {term} дн. Сколько берёшь?"
CREDIT_AMOUNT_BUTTON = "{amount} 🪙 → вернуть {total}"
CREDIT_CONFIRM = (
    "💳 Берёшь <b>{amount}</b> 🪙 на {term} дн.\n"
    "Вернуть: <b>{total}</b> 🪙 (проценты {interest}), срок - {due}.\n"
    "Проценты платятся целиком, даже если погасить раньше."
)
CREDIT_CONFIRM_BUTTON = "✅ Взять"
CREDIT_TAKEN = "💳 Кредит выдан: {amount} 🪙. Вернуть {total} 🪙, срок - {due}."
CREDIT_VIEW = (
    "💳 <b>Твой кредит</b>\n\n"
    "Осталось вернуть: <b>{left}</b> 🪙 (тело {principal}, проценты {interest}, штраф {penalty})\n"
    "Срок: {due}\n"
    "На руках: {wallet} 🪙"
)
CREDIT_VIEW_OVERDUE = (
    "\n\n🚨 <b>Просрочка.</b> Долг списывается на каждом розыгрыше, магазин закрыт, пока не погасишь."
)
CREDIT_REPAY_BUTTON = "✅ Погасить {amount} 🪙"
CREDIT_EXTEND_BUTTON = "⏳ Продлить на {days} дн."
CREDIT_EXTEND_CONFIRM = (
    "⏳ Продление на {days} дн. (только один раз)\n\n"
    "Сейчас спишется накопленных процентов: {pay} 🪙\n"
    "К долгу добавится за новый срок: {added} 🪙\n"
    "Новый срок: {due}"
)
CREDIT_EXTEND_CONFIRM_BUTTON = "✅ Продлить"
CREDIT_EXTENDED = "⏳ Кредит продлён, новый срок - {due}. Списано {pay} 🪙, осталось вернуть {left} 🪙."
CREDIT_REPAID = "✅ Кредит погашен: {paid} 🪙 вернулись в банк."
CREDIT_PARTIAL = "💳 Внесено {paid} 🪙. Осталось вернуть {left} 🪙."

CREDIT_ERROR_DISABLED = "❌ Кредиты отключены в этом чате"
CREDIT_ERROR_NOT_REGISTERED = "❌ Сначала зарегистрируйся: /pidoreg"
CREDIT_ERROR_ALREADY_OPEN = "❌ У тебя уже есть открытый кредит"
CREDIT_ERROR_NO_LIMIT = "❌ Кредит не дают: за 30 дней ты заработал(а) слишком мало"
CREDIT_ERROR_BANK = "❌ В банке сейчас нет денег на кредит"
CREDIT_ERROR_AMOUNT = "❌ Такая сумма уже недоступна, открой кредит заново"
CREDIT_ERROR_NO_CREDIT = "❌ Открытого кредита нет"
CREDIT_ERROR_INSUFFICIENT = "❌ Не хватает койнов на руках"
CREDIT_ERROR_ALREADY_EXTENDED = "❌ Этот кредит уже продлевали"
CREDIT_ERROR_ONLY_INTEREST = "Остались только проценты. Чтобы закрыть кредит, выбери «Погасить»."
CREDIT_ERROR_TOO_LATE = "❌ Поздно: продлить можно только до дня списания"
CREDIT_ERROR_GENERIC = "❌ Не получилось"
# Запреты для должников (alert)
CREDIT_BLOCK_OVERDUE = "❌ У тебя просрочка по кредиту. Сначала погаси долг: /pidorshop, «💳 Долг»."

CREDIT_BLOCK_HEADER = "💳 <b>Кредиты:</b>"
CREDIT_LINE_REMINDER = "⏰ {user}, завтра срок по кредиту: {left} 🪙. Спишется на розыгрыше"
CREDIT_LINE_REPAID = "✅ {user} закрывает кредит: {paid} 🪙 вернулись в банк"
CREDIT_LINE_PARTIAL = "💳 {user}: списано {paid} 🪙, долг {left} 🪙"
CREDIT_LINE_GRACE = "⏳ {user}: койны заперты в разборках, отсрочка до следующего розыгрыша. Долг {left} 🪙"
CREDIT_LINE_OVERDUE = (
    "🚨 {user} просрочил(а) кредит! Штраф {penalty} 🪙, долг {left} 🪙. Магазин закрыт"
)
CREDIT_LINE_DEPOSIT_CLOSED = " (вклад закрыт досрочно)"
CREDIT_LINE_PAID_SUFFIX = " (списано {paid} 🪙)"
CREDIT_LINE_DEBTOR = "💸 должник: {user}, долг {left} 🪙"

CREDIT_DEBTOR_MARK = " 💸 должник"
BANK_INFO_CREDITS = "\n\n💳 Выдано в кредит: {amount} 💰"
COINS_PERSONAL_CREDIT = "\n💳 Долг по кредиту: *{amount}*, срок {due}"
COINS_PERSONAL_CREDIT_OVERDUE = "\n🚨 Просрочка по кредиту: *{amount}*"
# Строки сразу под балансом магазина (MarkdownV2): кредитные койны не должны выглядеть своими
SHOP_BALANCE_CREDIT = "💳 *В долг: {left}* 🪙, вернуть до {due}"
SHOP_BALANCE_CREDIT_OVERDUE = "🚨 *Просрочка: {left}* 🪙"
SHOP_BALANCE_NET = "🧾 Без долга: *{net}* 🪙"
CREDIT_SHOP_DEBT_BUTTON = "💳 Долг · {left} 🪙"


# ─── Участковый и тюрьма ─────────────────────────────────────────────────────

JAIL_SHOP_NAME = "🚓 Участок"
JAIL_SHOP_DESCRIPTION = (
    "Кто участковый и кто сидит. Участковый — самый активный игрок недели. "
    "Между основными розыгрышами /pidor "
    "он может один раз посадить зачинщика дуэли или должника с просрочкой."
)
JAIL_SCREEN_HEADER = "🚓 <b>Участок</b>"
JAIL_OFFICER_LINE = "👮 Участковый: <b>{user}</b>"
JAIL_OFFICER_EMPTY = "👮 Участкового сейчас нет - назначат на розыгрыше"
JAIL_PRISONERS_HEADER = "Сидят:"
JAIL_PRISONERS_EMPTY = "Камера пустая"
JAIL_PRISONER_LINE = "• {user} - {reason}"
JAIL_REASON_TEXT = {"duel": "за дуэль", "credit": "за долг", "admin": "по распоряжению админа"}
JAIL_OFFICER_CAN = "До следующего основного /pidor можно посадить одного игрока. Кого выбираешь?"
JAIL_OFFICER_DONE = "Посадка в этой игре уже была. Следующая доступна после нового основного /pidor."
JAIL_OFFICER_NOBODY = "Право на посадку есть. Пока сажать не за что."
JAIL_PUT_BUTTON = "🚓 {user} - {reason}"
JAIL_BAIL_BUTTON = "💸 Залог за {user} - {price} 🪙"
JAIL_DRAW_RULE = "Пока есть игроки на свободе, победителя выбирают среди них."
JAIL_YEAR_END_RULE = "За звание пидора дня 31 декабря играют все, даже из камеры. Двойные шансы действуют."
JAIL_DUEL_RULE = "🥊 Дуэли только на свободе. Если к бою кто-то ещё сидит, ставки вернут обоим."
JAIL_ANNOUNCEMENT = (
    "🚓 Участковый {officer} сажает {target} {reason}.\n"
    "До конца ближайшего розыгрыша покупки и казино закрыты.\n{draw_rule}"
)
JAIL_ANNOUNCEMENT_BAIL = "\nЗалог за другого игрока — {price} 🪙. Внести его можно на свободе и без просрочки."
JAIL_ANNOUNCEMENT_DEBT = "\nЗалога нет: погасишь долг - выйдешь."
JAIL_PUT_DONE = "🚓 Посадка оформлена"
JAIL_BAIL_DONE = "💸 {payer} вносит залог {price} 🪙 за {target} - свободен(на)!"
JAIL_PRISONER_VIEW = (
    "🚓 <b>Ты сидишь</b> {reason}.\n"
    "Срок - до конца ближайшего розыгрыша, не позже {until} МСК.\n"
    "Баланс: {balance} 🪙{credit_info}\n\n"
    "Покупки и казино закрыты. Запустить /pidor можно.\n{draw_rule}"
)
JAIL_PRISONER_CREDIT = "\n💳 В долг: {left} 🪙, вернуть до {due}"
JAIL_PRISONER_CREDIT_OVERDUE = "\n🚨 Просрочка: {left} 🪙"
JAIL_PRISONER_NET = "\n🧾 Без долга: {net} 🪙"
JAIL_PRISONER_HINT_BAIL = "\nДругой игрок на свободе и без просрочки может внести за тебя залог — {price} 🪙."
JAIL_PRISONER_HINT_DEBT = "\nПогасишь долг целиком - выйдешь сразу."

JAIL_ADMIN_BUTTON = "⚖️ Админский арест"
JAIL_ADMIN_NEXT_DATE = "⚖️ Следующий админский арест доступен с {date} МСК."
JAIL_ADMIN_SCREEN = (
    "⚖️ <b>Админский арест</b>\n"
    "Отметь от 1 до {max} игроков и жми «Посадить».\n"
    "Выбрано: {count} из {max}"
)
JAIL_ADMIN_NOBODY = "⚖️ <b>Админский арест</b>\nСажать некого - все уже сидят."
JAIL_ADMIN_CONFIRM_BUTTON = "🚓 Посадить ({count})"
JAIL_ADMIN_BACK_BUTTON = "⬅️ Участок"
JAIL_ADMIN_ANNOUNCEMENT = (
    "🚓 По личному распоряжению {admin} садятся: {names}. "
    "До конца ближайшего розыгрыша покупки и казино закрыты.\n{draw_rule}\n"
    "Залог — {price} 🪙 за каждого. Внести его можно на свободе и без просрочки."
)

JAIL_BLOCK_HEADER = "🚓 <b>Участок:</b>"
JAIL_LINE_SERVED = "🔓 {user} отсидел(а) и выходит"
JAIL_LINE_OFFICER_REMOVED = "👮 {user} больше не участковый"
JAIL_LINE_OFFICER_NEW = (
    "👮 Новый участковый - {user}. До следующего основного /pidor может посадить одного игрока через /pidorshop, «🚓 Участок»."
)

JAIL_BLOCKED = "❌ Ты сидишь - это недоступно. Срок и залог: /pidorshop"
JAIL_TARGET_JAILED = "❌ Этот игрок сидит и пропускает тот розыгрыш"
JAIL_TITLE_BLOCKED = "❌ Пока висит статусная плашка, титул не меняется"
JAIL_OFFICER_NO_DUEL = "❌ Участковый сам на дуэль не вызывает"

JAIL_ERROR_DISABLED = "❌ Участок в этом чате закрыт"
JAIL_ERRORS = {
    "feature_disabled": JAIL_ERROR_DISABLED,
    "not_officer": "❌ Сажать может только действующий участковый",
    "draw_limit": JAIL_OFFICER_DONE,
    "stale_case": "Список устарел. Посадка не потрачена, выбери основание заново.",
    "already_jailed": "❌ Уже сидит",
    "no_reason": "❌ Сажать уже не за что",
    "released": "❌ Уже на свободе",
    "self": "❌ За себя залог не вносят",
    "not_bailable": "❌ Посаженного за долг не выкупить",
    "not_registered": "❌ Сначала зарегистрируйся: /pidoreg",
    "payer_jailed": JAIL_BLOCKED,
    "payer_overdue": CREDIT_BLOCK_OVERDUE,
    "admin_only": "❌ Только для администраторов чата",
    "admin_not_listed": "❌ Арестовывать тебе не положено",
    "admin_empty": "❌ Никто не отмечен",
    "admin_nobody": "❌ Отмеченные уже сидят или вышли из игры",
    "admin_stale": "❌ Список устарел, открой админский арест заново",
}
JAIL_ERROR_ADMIN_COOLDOWN = "❌ Админский арест уже был. Следующий - с {date}"
JAIL_ERROR_ADMIN_LIMIT = "❌ Не больше {max} за раз"
JAIL_ERROR_FUNDS = "❌ Не хватает койнов. Залог - {price} 🪙"

# === Корпоратив банка (разовая акция) ===
BANK_PARTY_BUTTONS = {
    "wall": "🥂 Стоял у стенки",
    "table": "🕺 Танцевал на столе",
}
BANK_PARTY_ANNOUNCEMENT = (
    "🏦🥴 <b>Банк отметил Новый год и потерял {pot} 🪙</b>\n"
    "Последнее, что он помнит: «Ты не можешь научиться пить водку, пока ты не пьёшь водку» ©Лёха. "
    "Дальше открывал сейф.\n\n"
    "Как ты провёл этот корпоратив?\n"
    "🥂 Стоял у стенки - кусок поменьше, зато точно твой\n"
    "🕺 Танцевал на столе - 50 на 50: двойной кусок или ничего\n\n"
    "Выбор один и тайный. Через {minutes} мин банк протрезвеет и посмотрит камеры."
)
BANK_PARTY_GUESTS = "\n\n👀 Гостей: {count}"
BANK_PARTY_NOT_ALLOWED = "🏦 Банк наливает только по приглашению"
BANK_PARTY_NOT_ENOUGH = "🏦 В банке нет {pot} 🪙, гулять не на что"
BANK_PARTY_JOIN_ANSWERS = {
    "wall": "🥂 Стоишь, никого не трогаешь. Камеры запомнили",
    "table": "🕺 Стол шатается, но ты держишься. Камеры запомнили",
    "already_joined": "🥴 Камеры тебя уже запомнили, поздно",
    "closed": "🏦 Банк уже протрезвел",
    "not_registered": "❌ Сначала зарегистрируйся: /pidoreg",
}
BANK_PARTY_FRAMES = [
    "🏦 Банк проснулся в обнимку с банкоматом и смотрит камеры…",
    "📹 «Вы чё, угараете, вы взяли ещё 20 настоек?»",
]
BANK_PARTY_RESULT_HEADER = "🏦🤕 <b>Куда делись {pot} 🪙</b>"
# Тексты утверждает владелец. Настоящее время - чтобы не зависеть от рода.
BANK_PARTY_STORIES = {
    "top": [
        "👑 <b>{user}</b> выносит сейф целиком. Банк придерживает дверь. <b>+{amount}</b>",
        "👑 <b>{user}</b> просит у банка закурить. Банк отдаёт <b>{amount}</b> и плачет",
        "👑 <b>{user}</b> теперь в завещании. Банк ещё жив, но уже жалеет. <b>+{amount}</b>",
    ],
    "danced": [
        "🕺 <b>{user}</b> отжигает на столе так, что банк суёт купюры в трусы. <b>+{amount}</b>",
        "🕺 <b>{user}</b> роняет салат, люстру и честь, но не падает. <b>+{amount}</b>",
        "🕺 <b>{user}</b> пляшет на столе. Стол в ахуе, но держит. <b>+{amount}</b>",
    ],
    "medium": [
        "🥂 <b>{user}</b> держит банку волосы. Банк лысый, но тронут. <b>+{amount}</b>",
        "🥂 <b>{user}</b> полчаса слушает, как банк любил Центробанк. <b>+{amount}</b>",
        "🥂 <b>{user}</b> кивает банку «да-да, братан» и чистит карманы. <b>+{amount}</b>",
        "🥂 <b>{user}</b> подпирает стенку. Стенка благодарна. <b>+{amount}</b>",
    ],
    "small": [
        "🧦 <b>{user}</b> находит мелочь в оливье. Не спрашивайте. <b>+{amount}</b>",
        "🧦 <b>{user}</b> получает на такси. До остановки. <b>+{amount}</b>",
        "🧦 <b>{user}</b> сдаёт бутылки с корпоратива. <b>+{amount}</b>",
    ],
    "fell": [
        "🤕 <b>{user}</b> летит со стола красиво. Приземляется хуёво. <b>0</b>",
        "🤕 <b>{user}</b> обнимает люстру. Люстра не готова к отношениям. <b>0</b>",
        "🤕 <b>{user}</b> кричит «смотрите, как могу!» Посмотрели. <b>0</b>",
        "🤕 <b>{user}</b> падает лицом в холодец. Холодец не пострадал. <b>0</b>",
    ],
}
# В большой компании цитаты получают только первые строки: у сообщения Telegram есть предел длины.
BANK_PARTY_MAX_QUOTES = 8
# Цитаты участников чата, тексты утверждены владельцем.
BANK_PARTY_QUOTES = {
    "top": [
        "«Ему ЗАЕБИСЬ» ©Жека",
        "«Заводы отжимать надо, а не строить» ©Семён",
        "«Всё лучшее бабам. И Мише» ©Жека",
    ],
    "danced": [
        "«При мне такой хуйни не было» ©Лёха",
        "«Знаете, тяжело заканчивать бухать, когда я ещё не в говно» ©Жека",
        "«Смотри мой проход, а я - твой» ©Семён",
        "«Это мой собутыльник, но вам не понравится» ©Жека",
    ],
    "medium": [
        "«Пиво меня спасло после абсента» ©Вова",
        "«Молоко спасло меня от Жекиных настоек» ©Яна",
        "«Чтобы выпить, надо поссать» ©Жека",
        "«Нож в печку, путь к сердечку» ©Миша",
    ],
    "small": [
        "«Но я не Настя» ©Настя",
        "«Курлык-курлык! И нахуй» ©Настя",
    ],
    "fell": [
        "«Бухать - хуёвая идея» ©Оля",
        "«Зачем есть, если потом всё равно блевать» ©Жека",
        "«Пёрнуть в палец» ©Макс",
    ],
}
BANK_PARTY_RESULT_FOOTER = "🏦 Койны не верну, сам дурак. Но комиссию, суки, никто не отменял."
BANK_PARTY_ALL_FELL = "🏦 Со стола рухнули все. {pot} 🪙 остались в сейфе.\n«Объявляю анальный дефолт» ©Макс"
BANK_PARTY_EMPTY = "🏦 Банк посмотрел камеры: пил один. {pot} 🪙 нашлись в сейфе."
