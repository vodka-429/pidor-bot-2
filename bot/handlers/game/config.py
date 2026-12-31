"""Централизованный модуль конфигурации игры."""
import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class GameConstants:
    """Константы игры со значениями по умолчанию.

    Attributes:
        Цены в магазине (в пидоркоинах):
            immunity_price: Цена защиты от пидора дня (по умолчанию: 10)
            double_chance_price: Цена двойного шанса стать пидором (по умолчанию: 8)
            double_chance_price_step: Надбавка к цене двойного шанса за каждый уже купленный
                на того же игрока на тот же день (любыми покупателями). Цена = price + step * N.
                0 — цена плоская (по умолчанию: 0)
            prediction_price: Цена предсказания пидора дня (по умолчанию: 3)
            reroll_price: Цена перевыбора пидора дня (по умолчанию: 15)

        Награды (в пидоркоинах):
            coins_per_win: Награда за победу в игре (по умолчанию: 5)
            coins_per_command: Награда за использование команды (по умолчанию: 1)
            self_pidor_multiplier: Множитель награды при самовыборе (по умолчанию: 2)
            prediction_reward: Награда за правильное предсказание (по умолчанию: 30)
            give_coins_amount: Количество койнов для обычного игрока при раздаче (по умолчанию: 1)
            give_coins_winner_amount: Количество койнов для победителя при раздаче (по умолчанию: 2)

        Лимиты:
            max_missed_days_for_final_voting: Максимальное количество пропущенных дней для финального голосования (по умолчанию: 10)
            immunity_cooldown_days: Кулдаун защиты в днях (по умолчанию: 7)
            transfer_min_amount: Минимальная сумма перевода койнов (по умолчанию: 2)

        Таймауты:
            game_result_time_delay: Задержка перед показом результата игры в секундах (по умолчанию: 2)
            reroll_timeout_minutes: Таймаут для кнопки перевыбора в минутах (по умолчанию: 5)

        Feature flags (возможность отключать фичи для конкретных чатов):
            reroll_enabled: Включены ли перевыборы (по умолчанию: True)
            transfer_enabled: Включены ли переводы койнов (по умолчанию: True)
            prediction_enabled: Включены ли предсказания (по умолчанию: True)
            immunity_enabled: Включена ли защита (по умолчанию: True)
            double_chance_enabled: Включен ли двойной шанс (по умолчанию: True)
            give_coins_enabled: Включена ли раздача койнов (по умолчанию: True)
            achievements_enabled: Включены ли достижения (по умолчанию: True)
            toast_enabled: Включены ли тосты (по умолчанию: True)
            totalizator_enabled: Включён ли тотализатор (по умолчанию: False)
            coin_swap_enabled: Включён ли своп монет при self-pidor из bottom-N (по умолчанию: False)
            birthday_enabled: Включён ли бонус именинника (по умолчанию: True)
            random_start_enabled: Случайный час открытия следующего розыгрыша (по умолчанию: False)
            duel_enabled: Включены ли «Раз на раз» и «Вызвать ментов» в магазине (по умолчанию: False)
            deposit_enabled: Включены ли вклады (кнопка «Вклад» в магазине). Выключенный флаг
                запрещает только открывать новые вклады: выплата, досрочное снятие и аресты
                по уже открытым продолжают работать (по умолчанию: False)

        Раз на раз (дуэль) и менты:
            duel_max_stake: Максимальная ставка вызывающего в дуэли (по умолчанию: 20).
                Минимальная ставка — transfer_min_amount.
            duel_max_leverage: Максимальный множитель ставки цели k = баланс цели / баланс
                вызывающего (по умолчанию: 3)
            duel_same_day: Тестовый режим — дуэль привязывается к сегодняшнему розыгрышу,
                если он ещё не прошёл; иначе к завтрашнему (по умолчанию: False)
            police_price: Цена вызова ментов (по умолчанию: 30)
            police_cooldown_days: Личный кулдаун вызова ментов в днях (по умолчанию: 7)
            police_weight_normal: Вес исхода «менты разогнали разборки, ставки вернули»
                (по умолчанию: 100). Исход выбирается случайно пропорционально весам;
                отрицательные веса считаются нулём, если все нули - исход normal.
            police_weight_caught: Вес исхода «стукача повязали»: разборки отменены, деньги
                за звонок раздаются дуэлянтам, кулдаун вызова умножается (по умолчанию: 0)
            police_weight_ignored: Вес исхода «менты проигнорили»: деньги за звонок пропали,
                разборки пройдут как обычно (по умолчанию: 0)
            police_weight_shakedown: Вес исхода «шмон»: разборки отменены, все ставки
                (включая арестованные части вкладов) уходят в банк чата (по умолчанию: 0)
            police_caught_cooldown_mult: Множитель кулдауна вызова ментов после исхода
                «стукача повязали» (по умолчанию: 2)

        Вклады:
            deposit_max_amount: Максимальная сумма одного вклада в койнах (по умолчанию: 200).
                Минимальная сумма зависит от ключевой ставки: проценты должны быть не меньше 1.

        Кредиты:
            credit_enabled: Выдаются ли кредиты из банка чата (кнопка «Кредит» в /pidorshop).
                Выключенный флаг запрещает только брать новые: погашение, продление, списание
                и плашка должника по открытым продолжают работать (по умолчанию: False)
            credit_max_amount: Личный потолок кредита в койнах. Фактический лимит - не больше
                заработка игрока за 30 дней (по умолчанию: 50)
            credit_amounts: Суммы на кнопках (по умолчанию: [10, 25, 50])
            credit_terms: Сроки в днях (по умолчанию: [7, 14])
            credit_bank_max_percent: Какую долю банка чата (вместе с уже выданным) могут
                занимать кредиты, в процентах (по умолчанию: 30)
            credit_penalty_percent: Разовый штраф от остатка долга после первого неудачного
                списания, в процентах, минимум 1 койн (по умолчанию: 10)
            credit_extension_days: На сколько дней продлевается кредит (по умолчанию: 7)

        Тюрьма и участковый:
            jail_enabled: Включены ли участковый и тюрьма (кнопка «Участок» в /pidorshop).
                Выключенный флаг сразу освобождает всех и снимает полномочия (по умолчанию: False)
            jail_bail_price: Залог за посаженного за дуэль или админом, уходит в банк чата (по умолчанию: 10)
            jail_debtor_cooldown_days: Одного должника сажают не чаще раза за столько дней
                (по умолчанию: 7)
            jail_max_hours: Через сколько часов срок истекает, если розыгрышей не было
                (по умолчанию: 72)
            jail_admin_max_targets: Сколько игроков админ чата может посадить одним арестом
                (по умолчанию: 5)
            jail_admin_cooldown_days: Один админский арест на чат за столько дней
                (по умолчанию: 7)
            jail_admin_usernames: Telegram-username (без @), которым доступен админский арест.
                Остальные кнопку не видят. Пустой список - любой админ чата (по умолчанию: [])

        Корпоратив банка (разовая акция):
            bank_party_enabled: Доступна ли команда /bankparty. (по умолчанию: False)
            bank_party_pot: Сколько койнов банка делится между гостями (по умолчанию: 500)
            bank_party_minutes: Сколько минут гости могут записаться, потом делёж (по умолчанию: 15)
            bank_party_usernames: Telegram-username (без @), которым доступна команда.
                Пустой список - никому (по умолчанию: [])

        Рулетка (казино, бета):
            roulette_enabled: Включена ли рулетка (команда /roulette, кнопка «Открыть казино»).
                Выключенный флаг не мешает докрутить уже открытый стол (по умолчанию: False).
            roulette_same_day: В тестовом чате /roulette доступна даже до первого основного
                розыгрыша. После него действует общий лимит на розыгрыш (по умолчанию: False).
            roulette_tables_per_day: Сколько столов можно открыть на один игровой день (по умолчанию: 1).
            roulette_open_window_minutes: Дополнительный лимит в минутах от розыгрыша до
                открытия стола. По умолчанию None — до следующего основного розыгрыша.
            roulette_chips: Доступные номиналы фишек (по умолчанию: [2, 5, 10, 20]).
            roulette_default_chip: Фишка по умолчанию, пока игрок не выбрал свою (по умолчанию: 5).
            roulette_number_max_per_player: Максимум койнов одного игрока на одно число (по умолчанию: 5).
            roulette_player_max_per_table: Максимум койнов одного игрока за стол (по умолчанию: 50).
            roulette_reserve_max_percent: Какую долю банка чата (вместе с резервом стола) может
                занять резерв выплат стола, в процентах (по умолчанию: 50).

        Прочее:
            birthday_bonus_multiplier: Множитель шанса стать пидором в свой ДР (по умолчанию: 4)
            bot_username_aliases: Дополнительные имена этого бота для команд в чате.
                Основное имя и имена, полученные через getChat, принимаются автоматически.
                Пустой список по умолчанию; можно задать в defaults или chat_overrides.
    """
    # Цены
    immunity_price: int = 10
    double_chance_price: int = 8
    double_chance_price_step: int = 0
    prediction_price: int = 3
    reroll_price: int = 15
    toast_price: int = 5
    coin_rain_price: int = 40
    custom_phrase_price: int = 40
    telegram_title_price: int = 80
    police_price: int = 30

    # Награды
    coins_per_win: int = 5
    coins_per_command: int = 1
    self_pidor_multiplier: int = 2
    prediction_reward: int = 30
    give_coins_amount: int = 1
    give_coins_winner_amount: int = 2
    immunity_buyer_reward: int = 30
    coin_rain_recipient_amount: int = 5

    # Лимиты
    max_missed_days_for_final_voting: int = 10
    immunity_cooldown_days: int = 7
    transfer_min_amount: int = 2
    coin_rain_max_recipients: int = 5
    coin_rain_chat_daily_limit: int = 3
    duel_max_stake: int = 20
    duel_max_leverage: int = 3
    police_cooldown_days: int = 7
    police_weight_normal: int = 100
    police_weight_caught: int = 0
    police_weight_ignored: int = 0
    police_weight_shakedown: int = 0
    police_caught_cooldown_mult: int = 2
    deposit_max_amount: int = 200

    # Таймауты
    game_result_time_delay: int = 2
    reroll_timeout_minutes: int = 5

    # Feature flags - возможность отключать фичи для конкретных чатов
    reroll_enabled: bool = True
    transfer_enabled: bool = True
    prediction_enabled: bool = True
    immunity_enabled: bool = True
    double_chance_enabled: bool = True
    give_coins_enabled: bool = True
    achievements_enabled: bool = True
    toast_enabled: bool = True
    totalizator_enabled: bool = False
    coin_swap_enabled: bool = False
    birthday_enabled: bool = True
    coin_rain_enabled: bool = False
    custom_phrase_enabled: bool = False
    telegram_title_enabled: bool = False
    changelog_enabled: bool = False
    random_start_enabled: bool = False
    duel_enabled: bool = False
    duel_same_day: bool = False
    deposit_enabled: bool = False
    roulette_enabled: bool = False
    roulette_same_day: bool = False
    credit_enabled: bool = False

    # Кредиты
    credit_max_amount: int = 50
    credit_amounts: List[int] = field(default_factory=lambda: [10, 25, 50])
    credit_terms: List[int] = field(default_factory=lambda: [7, 14])
    credit_bank_max_percent: int = 30
    credit_penalty_percent: int = 10
    credit_extension_days: int = 7

    # Тюрьма и участковый
    jail_enabled: bool = False
    jail_bail_price: int = 10
    jail_debtor_cooldown_days: int = 7
    jail_max_hours: int = 72
    jail_admin_max_targets: int = 5
    jail_admin_cooldown_days: int = 7
    jail_admin_usernames: List[str] = field(default_factory=list)

    # Корпоратив банка
    bank_party_enabled: bool = False
    bank_party_pot: int = 500
    bank_party_minutes: int = 15
    bank_party_usernames: List[str] = field(default_factory=list)

    # Рулетка
    roulette_tables_per_day: int = 1
    roulette_open_window_minutes: Optional[int] = None
    roulette_chips: List[int] = field(default_factory=lambda: [2, 5, 10, 20])
    roulette_default_chip: int = 5
    roulette_number_max_per_player: int = 5
    roulette_player_max_per_table: int = 50
    roulette_reserve_max_percent: int = 50

    # Множитель попадания в пул для именинника
    birthday_bonus_multiplier: int = 4

    # Ручное дополнение к автоматически полученным активным именам бота.
    bot_username_aliases: List[str] = field(default_factory=list)


@dataclass
class ChatConfig:
    """Конфигурация конкретного чата.

    Attributes:
        chat_id: ID чата в Telegram
        enabled: Включен ли чат (находится ли в whitelist)
        is_test: Является ли чат тестовым (для специальных режимов тестирования)
        constants: Константы игры для этого чата (с учетом переопределений)

    Example:
        >>> config = get_config(-1001234567890)
        >>> print(config.constants.immunity_price)
        10
        >>> print(config.is_test)
        False
    """
    chat_id: int
    enabled: bool = True
    is_test: bool = False
    constants: GameConstants = field(default_factory=GameConstants)


@dataclass
class GlobalConfig:
    """Глобальная конфигурация приложения.

    Attributes:
        enabled_chats: Список ID чатов, в которых бот активен (замена CHAT_WHITELIST)
        test_chat_id: ID тестового чата для специальных режимов (замена TEST_CHAT_ID)
        defaults: Значения констант по умолчанию для всех чатов
        chat_overrides: Словарь переопределений констант для конкретных чатов
            Ключ - chat_id, значение - словарь с переопределяемыми параметрами
        chat_migrations: Словарь старых ID Telegram-групп и новых ID супергрупп

    Example:
        >>> config = GlobalConfig(
        ...     enabled_chats=[-1001234567890, -1002345678901],
        ...     test_chat_id=-1002345678901,
        ...     defaults=GameConstants(immunity_price=10),
        ...     chat_overrides={
        ...         -1002345678901: {"immunity_price": 5, "reroll_enabled": False}
        ...     }
        ... )
    """
    # Список включённых чатов (замена CHAT_WHITELIST)
    enabled_chats: List[int] = field(default_factory=list)

    # ID тестового чата (замена TEST_CHAT_ID)
    test_chat_id: Optional[int] = None

    # Значения по умолчанию для всех чатов
    defaults: GameConstants = field(default_factory=GameConstants)

    # Переопределения для конкретных чатов
    chat_overrides: Dict[int, Dict[str, Any]] = field(default_factory=dict)

    # Telegram меняет ID при преобразовании обычной группы в супергруппу.
    # Ключ — старый ID, значение — новый ID.
    chat_migrations: Dict[int, int] = field(default_factory=dict)


# Глобальный экземпляр конфигурации (ленивая инициализация)
_global_config: Optional[GlobalConfig] = None


def _load_global_config() -> GlobalConfig:
    """
    Загрузить глобальную конфигурацию из файла, путь к которому указан в GAME_CONFIG_PATH.

    Переменная окружения GAME_CONFIG_PATH должна содержать путь к JSON файлу с конфигурацией.

    Формат JSON файла:
    {
      "enabled_chats": [-1001392307997, -4608252738, -1002189152002, -1003671793100],
      "test_chat_id": -4608252738,
      "chat_migrations": {"-4608252738": -1003932067905},
      "defaults": {
        "immunity_price": 10,
        "coins_per_win": 5
      },
      "chat_overrides": {
        "-4608252738": {
          "immunity_price": 5,
          "max_missed_days_for_final_voting": 100
        }
      }
    }

    Returns:
        GlobalConfig: Загруженная конфигурация
    """
    config_path = os.getenv('GAME_CONFIG_PATH', '')

    config_data = {}

    if config_path and os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config_data = json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            # Если не удалось прочитать файл, возвращаем пустую конфигурацию
            print(f"Warning: Failed to load config from {config_path}: {e}")
            config_data = {}
    else:
        # Если путь не указан или файл не существует, возвращаем пустую конфигурацию
        if config_path:
            print(f"Warning: Config file not found: {config_path}")

    # Извлекаем enabled_chats
    enabled_chats = config_data.get('enabled_chats', [])

    # Извлекаем test_chat_id
    test_chat_id = config_data.get('test_chat_id')

    # Создаём defaults из config_data
    defaults_data = config_data.get('defaults', {})
    defaults = GameConstants(**defaults_data)

    # Извлекаем chat_overrides
    # Ключи в JSON могут быть строками, конвертируем их в int
    chat_overrides_raw = config_data.get('chat_overrides', {})
    chat_overrides = {}
    for chat_id_str, overrides in chat_overrides_raw.items():
        try:
            chat_id = int(chat_id_str)
            chat_overrides[chat_id] = overrides
        except (ValueError, TypeError):
            # Пропускаем невалидные ключи
            continue

    chat_migrations_raw = config_data.get('chat_migrations', {})
    chat_migrations = {}
    for old_chat_id, new_chat_id in chat_migrations_raw.items():
        try:
            chat_migrations[int(old_chat_id)] = int(new_chat_id)
        except (ValueError, TypeError):
            continue

    return GlobalConfig(
        enabled_chats=enabled_chats,
        test_chat_id=test_chat_id,
        defaults=defaults,
        chat_overrides=chat_overrides,
        chat_migrations=chat_migrations,
    )


def _get_global_config() -> GlobalConfig:
    """
    Получить глобальную конфигурацию (с ленивой инициализацией).

    Returns:
        GlobalConfig: Глобальная конфигурация
    """
    global _global_config
    if _global_config is None:
        _global_config = _load_global_config()
    return _global_config


def get_config(chat_id: int) -> ChatConfig:
    """Получить конфигурацию для конкретного чата с учётом переопределений.

    Функция загружает глобальную конфигурацию и применяет переопределения
    для конкретного чата, если они заданы в chat_overrides.

    Args:
        chat_id: ID чата в Telegram (отрицательное число для групп)

    Returns:
        ChatConfig: Конфигурация чата с применёнными переопределениями.
            Включает информацию о том, включен ли чат, является ли тестовым,
            и все константы игры с учетом переопределений.

    Example:
        >>> config = get_config(-1001234567890)
        >>> print(config.constants.immunity_price)
        10
        >>> print(config.enabled)
        True

        >>> # Для чата с переопределениями
        >>> test_config = get_config(-1002345678901)
        >>> print(test_config.constants.immunity_price)
        5  # Переопределенное значение
        >>> print(test_config.is_test)
        True
    """
    global_config = _get_global_config()

    # Проверяем, включён ли чат
    enabled = chat_id in global_config.enabled_chats

    # Проверяем, является ли чат тестовым
    is_test = (global_config.test_chat_id is not None and
               chat_id == global_config.test_chat_id)

    # Создаём копию констант по умолчанию
    constants_dict = {
        'immunity_price': global_config.defaults.immunity_price,
        'double_chance_price': global_config.defaults.double_chance_price,
        'double_chance_price_step': global_config.defaults.double_chance_price_step,
        'prediction_price': global_config.defaults.prediction_price,
        'reroll_price': global_config.defaults.reroll_price,
        'coin_rain_price': global_config.defaults.coin_rain_price,
        'custom_phrase_price': global_config.defaults.custom_phrase_price,
        'telegram_title_price': global_config.defaults.telegram_title_price,
        'coins_per_win': global_config.defaults.coins_per_win,
        'coins_per_command': global_config.defaults.coins_per_command,
        'self_pidor_multiplier': global_config.defaults.self_pidor_multiplier,
        'prediction_reward': global_config.defaults.prediction_reward,
        'give_coins_amount': global_config.defaults.give_coins_amount,
        'give_coins_winner_amount': global_config.defaults.give_coins_winner_amount,
        'immunity_buyer_reward': global_config.defaults.immunity_buyer_reward,
        'coin_rain_recipient_amount': global_config.defaults.coin_rain_recipient_amount,
        'max_missed_days_for_final_voting': global_config.defaults.max_missed_days_for_final_voting,
        'immunity_cooldown_days': global_config.defaults.immunity_cooldown_days,
        'transfer_min_amount': global_config.defaults.transfer_min_amount,
        'coin_rain_max_recipients': global_config.defaults.coin_rain_max_recipients,
        'coin_rain_chat_daily_limit': global_config.defaults.coin_rain_chat_daily_limit,
        'game_result_time_delay': global_config.defaults.game_result_time_delay,
        'reroll_timeout_minutes': global_config.defaults.reroll_timeout_minutes,
        'reroll_enabled': global_config.defaults.reroll_enabled,
        'transfer_enabled': global_config.defaults.transfer_enabled,
        'prediction_enabled': global_config.defaults.prediction_enabled,
        'immunity_enabled': global_config.defaults.immunity_enabled,
        'double_chance_enabled': global_config.defaults.double_chance_enabled,
        'give_coins_enabled': global_config.defaults.give_coins_enabled,
        'achievements_enabled': global_config.defaults.achievements_enabled,
        'toast_price': global_config.defaults.toast_price,
        'toast_enabled': global_config.defaults.toast_enabled,
        'totalizator_enabled': global_config.defaults.totalizator_enabled,
        'coin_swap_enabled': global_config.defaults.coin_swap_enabled,
        'birthday_enabled': global_config.defaults.birthday_enabled,
        'birthday_bonus_multiplier': global_config.defaults.birthday_bonus_multiplier,
        'bot_username_aliases': global_config.defaults.bot_username_aliases,
        'coin_rain_enabled': global_config.defaults.coin_rain_enabled,
        'custom_phrase_enabled': global_config.defaults.custom_phrase_enabled,
        'telegram_title_enabled': global_config.defaults.telegram_title_enabled,
        'changelog_enabled': global_config.defaults.changelog_enabled,
        'random_start_enabled': global_config.defaults.random_start_enabled,
        'duel_enabled': global_config.defaults.duel_enabled,
        'duel_same_day': global_config.defaults.duel_same_day,
        'duel_max_stake': global_config.defaults.duel_max_stake,
        'duel_max_leverage': global_config.defaults.duel_max_leverage,
        'police_price': global_config.defaults.police_price,
        'police_cooldown_days': global_config.defaults.police_cooldown_days,
        'police_weight_normal': global_config.defaults.police_weight_normal,
        'police_weight_caught': global_config.defaults.police_weight_caught,
        'police_weight_ignored': global_config.defaults.police_weight_ignored,
        'police_weight_shakedown': global_config.defaults.police_weight_shakedown,
        'police_caught_cooldown_mult': global_config.defaults.police_caught_cooldown_mult,
        'deposit_enabled': global_config.defaults.deposit_enabled,
        'deposit_max_amount': global_config.defaults.deposit_max_amount,
        'roulette_enabled': global_config.defaults.roulette_enabled,
        'roulette_same_day': global_config.defaults.roulette_same_day,
        'roulette_tables_per_day': global_config.defaults.roulette_tables_per_day,
        'roulette_open_window_minutes': global_config.defaults.roulette_open_window_minutes,
        'roulette_chips': global_config.defaults.roulette_chips,
        'roulette_default_chip': global_config.defaults.roulette_default_chip,
        'roulette_number_max_per_player': global_config.defaults.roulette_number_max_per_player,
        'roulette_player_max_per_table': global_config.defaults.roulette_player_max_per_table,
        'roulette_reserve_max_percent': global_config.defaults.roulette_reserve_max_percent,
        'credit_enabled': global_config.defaults.credit_enabled,
        'credit_max_amount': global_config.defaults.credit_max_amount,
        'credit_amounts': global_config.defaults.credit_amounts,
        'credit_terms': global_config.defaults.credit_terms,
        'credit_bank_max_percent': global_config.defaults.credit_bank_max_percent,
        'credit_penalty_percent': global_config.defaults.credit_penalty_percent,
        'credit_extension_days': global_config.defaults.credit_extension_days,
        'jail_enabled': global_config.defaults.jail_enabled,
        'jail_bail_price': global_config.defaults.jail_bail_price,
        'jail_debtor_cooldown_days': global_config.defaults.jail_debtor_cooldown_days,
        'jail_max_hours': global_config.defaults.jail_max_hours,
        'jail_admin_max_targets': global_config.defaults.jail_admin_max_targets,
        'jail_admin_cooldown_days': global_config.defaults.jail_admin_cooldown_days,
        'jail_admin_usernames': global_config.defaults.jail_admin_usernames,
        'bank_party_enabled': global_config.defaults.bank_party_enabled,
        'bank_party_pot': global_config.defaults.bank_party_pot,
        'bank_party_minutes': global_config.defaults.bank_party_minutes,
        'bank_party_usernames': global_config.defaults.bank_party_usernames,
    }

    # Применяем переопределения для конкретного чата
    if chat_id in global_config.chat_overrides:
        overrides = global_config.chat_overrides[chat_id]
        for key, value in overrides.items():
            if key in constants_dict:
                constants_dict[key] = value

    # Список в конфигурации чата не должен изменять глобальные defaults или overrides.
    constants_dict['bot_username_aliases'] = list(constants_dict['bot_username_aliases'])
    constants_dict['roulette_chips'] = list(constants_dict['roulette_chips'])
    constants_dict['credit_amounts'] = list(constants_dict['credit_amounts'])
    constants_dict['credit_terms'] = list(constants_dict['credit_terms'])
    constants_dict['jail_admin_usernames'] = list(constants_dict['jail_admin_usernames'])
    constants_dict['bank_party_usernames'] = list(constants_dict['bank_party_usernames'])

    # Создаём объект GameConstants с применёнными переопределениями
    constants = GameConstants(**constants_dict)

    return ChatConfig(
        chat_id=chat_id,
        enabled=enabled,
        is_test=is_test,
        constants=constants
    )


def get_enabled_chats() -> List[int]:
    """Получить список включённых чатов (whitelist).

    Эта функция заменяет старую CHAT_WHITELIST переменную окружения.
    Список чатов загружается из конфигурационного файла.

    Returns:
        List[int]: Список ID чатов, в которых бот активен.
            Пустой список, если конфигурация не загружена.

    Example:
        >>> chats = get_enabled_chats()
        >>> print(chats)
        [-1001234567890, -1002345678901, -1003456789012]
        >>> if -1001234567890 in chats:
        ...     print("Чат включен")
    """
    config = _get_global_config()
    return config.enabled_chats


def get_test_chat_id() -> Optional[int]:
    """Получить ID тестового чата.

    Эта функция заменяет старую TEST_CHAT_ID переменную окружения.
    Тестовый чат используется для специальных режимов тестирования,
    например, для упрощенных условий финального голосования.

    Returns:
        Optional[int]: ID тестового чата или None, если не задано.

    Example:
        >>> test_id = get_test_chat_id()
        >>> if test_id:
        ...     print(f"Тестовый чат: {test_id}")
        ... else:
        ...     print("Тестовый чат не настроен")
    """
    config = _get_global_config()
    return config.test_chat_id


def get_chat_migrations() -> Dict[int, int]:
    """Return configured old-to-new Telegram chat ID migrations."""
    return dict(_get_global_config().chat_migrations)


def is_test_chat(chat_id: int) -> bool:
    """Проверить, является ли чат тестовым.

    Эта функция заменяет старую функцию is_test_chat из voting_helpers.py.
    Используется для включения специальных режимов в тестовом чате.

    Args:
        chat_id: ID чата для проверки

    Returns:
        bool: True если чат является тестовым, False иначе.

    Example:
        >>> if is_test_chat(-1002345678901):
        ...     print("Это тестовый чат, применяем упрощенные правила")
        ... else:
        ...     print("Обычный чат, стандартные правила")
    """
    test_id = get_test_chat_id()
    return test_id is not None and chat_id == test_id


def police_outcomes_enabled(constants: GameConstants) -> bool:
    """Включены ли необычные исходы вызова ментов (хоть один вес кроме normal положителен)."""
    return any(
        weight > 0 for weight in (
            constants.police_weight_caught,
            constants.police_weight_ignored,
            constants.police_weight_shakedown,
        )
    )


def get_config_by_game_id(db_session, game_id: int) -> ChatConfig:
    """Получить конфигурацию для чата по game_id (внутреннему ID игры в БД).

    Эта функция объединяет получение chat_id из БД и вызов get_config()
    в одну операцию для удобства использования в сервисах, которые
    работают с game_id, а не chat_id.

    Используется в сервисах магазина, перевыборов, переводов и других,
    которые получают game_id из моделей БД.

    Args:
        db_session: Сессия базы данных SQLModel
        game_id: ID игры (внутренний ID в БД, поле Game.id)

    Returns:
        ChatConfig: Конфигурация чата с применёнными переопределениями.

    Raises:
        ValueError: Если игра с указанным game_id не найдена в БД.

    Example:
        >>> from bot.app.db import get_session
        >>> with get_session() as session:
        ...     config = get_config_by_game_id(session, game_id=123)
        ...     print(config.constants.immunity_price)
    """
    from sqlmodel import select
    from bot.app.models import Game

    stmt = select(Game).where(Game.id == game_id)
    game = db_session.exec(stmt).first()
    if game is None:
        raise ValueError(f"Game with id {game_id} not found")

    return get_config(game.chat_id)
