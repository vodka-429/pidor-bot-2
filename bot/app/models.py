from datetime import date, datetime
from typing import Optional, List

from sqlalchemy import UniqueConstraint, Column, BigInteger, DateTime, Index, text
from sqlmodel import SQLModel, Field, Relationship


class GamePlayer(SQLModel, table=True):
    game_id: Optional[int] = Field(default=None, foreign_key="game.id", primary_key=True)
    user_id: Optional[int] = Field(default=None, foreign_key="tguser.id", primary_key=True)
    is_active: bool = Field(default=True)
    custom_victory_phrase: Optional[str] = Field(default=None)
    custom_victory_name_position: Optional[str] = Field(default=None)
    telegram_title: Optional[str] = Field(default=None)
    roulette_chip: Optional[int] = Field(default=None)  # Выбранная фишка рулетки
    # Статусная плашка бота (зек > должник > участковый): повешена и ещё не снята
    status_tag: Optional[str] = Field(default=None)
    status_tag_visible: bool = Field(  # Плашка status_tag сейчас видна в чате
        default=False, nullable=False, sa_column_kwargs={"server_default": text("false")},
    )
    status_tag_previous: Optional[str] = Field(default=None)  # Непокупной тег до плашки

    # user: 'TGUser' = Relationship(back_populates="games")
    # game: 'Game' = Relationship(back_populates="players")
    # winner_at: List['GameResult'] = Relationship(back_populates="winner")


class TGUser(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    tg_id: int = Field(sa_column=Column('tg_id', BigInteger(), nullable=False, index=True, unique=True))
    username: Optional[str]
    first_name: str
    last_name: Optional[str]
    lang_code: str = 'en'
    is_blocked: bool = False
    birth_month: Optional[int] = Field(default=None)
    birth_day: Optional[int] = Field(default=None)

    games: List['Game'] = Relationship(back_populates="players", link_model=GamePlayer)
    game_results: List['GameResult'] = Relationship(
        back_populates="winner",
        sa_relationship_kwargs={"foreign_keys": "[GameResult.winner_id]"}
    )
    final_voting_wins: List['FinalVoting'] = Relationship(back_populates="winner")
    coin_transactions: List['PidorCoinTransaction'] = Relationship(back_populates="user")

    created_at: datetime = Field(default=datetime.utcnow(), nullable=False)
    updated_at: datetime = Field(default_factory=datetime.utcnow,
                                 nullable=False)
    last_seen_at: datetime = Field(default=datetime.utcnow(), nullable=False)

    def full_username(self, mention: bool = False, prefix: str = '@'):
        if self.username:
            return (prefix if mention else '') + self.username
        else:
            # Add mention handling with `[{first_name}{" "+last_name}](tg://user?id={tg_id})`
            return self.first_name + (" " + self.last_name if self.last_name else '')


class Game(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    chat_id: int = Field(sa_column=Column('chat_id', BigInteger(), nullable=False, index=True))
    next_draw_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )

    players: List[TGUser] = Relationship(back_populates="games", link_model=GamePlayer)
    results: List['GameResult'] = Relationship(back_populates="game")
    final_votings: List['FinalVoting'] = Relationship(back_populates="game")
    coin_transactions: List['PidorCoinTransaction'] = Relationship(back_populates="game")


class GameResult(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id")
    winner_id: int = Field(foreign_key="tguser.id")
    year: int
    day: int

    # Поля для перевыборов
    reroll_available: bool = Field(default=True)
    reroll_initiator_id: Optional[int] = Field(default=None, foreign_key="tguser.id")
    original_winner_id: Optional[int] = Field(default=None, foreign_key="tguser.id")
    reroll_message_id: Optional[int] = Field(default=None)
    # Время основного розыгрыша в UTC. У старых записей и итогов года NULL.
    created_at: Optional[datetime] = Field(default_factory=datetime.utcnow, nullable=True)
    # Первая публикация результата в Telegram (UTC). Перевыборы не продлевают срок кнопок.
    result_sent_at: Optional[datetime] = Field(default=None)

    winner: TGUser = Relationship(
        back_populates="game_results",
        sa_relationship_kwargs={"foreign_keys": "[GameResult.winner_id]"}
    )
    game: Game = Relationship(back_populates="results")

    __table_args__ = (
        UniqueConstraint('game_id', 'year', 'day', name='unique_game_result'),
    )


class FinalVoting(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id")
    year: int
    poll_id: str
    poll_message_id: int
    started_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    ended_at: Optional[datetime] = None
    winner_id: Optional[int] = Field(default=None, foreign_key="tguser.id")
    missed_days_count: int
    missed_days_list: str  # JSON string with list of missed days
    votes_data: str = Field(default='{}')  # JSON string with votes structure: {user_id: [candidate_ids]}
    is_results_hidden: bool = Field(default=True)  # Hide results until voting ends
    voting_message_id: Optional[int] = None  # ID of the message with voting buttons
    winners_data: str = Field(default='[]')  # JSON string with list of all winners: [{"winner_id": 1, "days_count": 3}, ...]
    excluded_leaders_data: str = Field(default='[]')  # JSON string with list of excluded leaders: [{"player_id": 1, "wins": 21}, ...]
    # ID игроков на кнопках в момент открытия. У старых голосований этот список неизвестен.
    candidate_ids_data: Optional[str] = None

    winner: Optional[TGUser] = Relationship(back_populates="final_voting_wins")
    game: Game = Relationship(back_populates="final_votings")

    __table_args__ = (
        UniqueConstraint('game_id', 'year', name='unique_final_voting'),
    )


class TiktokLink(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    link: str = Field(index=True)
    share_link: Optional[str] = Field(default=None, index=True)
    # ID of the message with the cached video inside special channel
    telegram_message_id: str

    created_at: datetime = Field(default=datetime.utcnow(), nullable=False)
    updated_at: datetime = Field(default_factory=datetime.utcnow,
                                 nullable=False)


class KVItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    chat_id: int = Field(sa_column=Column(BigInteger(), nullable=False, index=True))
    key: str = Field(index=True)
    value: str

    created_at: datetime = Field(default=datetime.utcnow(), nullable=False)
    updated_at: datetime = Field(default_factory=datetime.utcnow,
                                 nullable=False)

    __table_args__ = (
        UniqueConstraint('chat_id', 'key', name='unique_kv_item'),
    )


class PidorCoinTransaction(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    amount: int = Field(nullable=False)
    year: int = Field(nullable=False)
    reason: str = Field(nullable=False)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship(back_populates="coin_transactions")
    user: TGUser = Relationship(back_populates="coin_transactions")


class GamePlayerEffect(SQLModel, table=True):
    """Эффекты игрока в конкретной игре (магазин пидор-койнов)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)

    # Защита от пидора (year+day)
    immunity_year: Optional[int] = Field(default=None)
    immunity_day: Optional[int] = Field(default=None)
    immunity_last_used: Optional[datetime] = Field(default=None)  # Для кулдауна (на покупателе)
    immunity_buyer_id: Optional[int] = Field(default=None)  # Кто купил защиту

    # Двойной шанс теперь хранится в отдельной таблице DoubleChancePurchase
    # Поля double_chance_until и double_chance_bought_by УДАЛЕНЫ

    next_win_multiplier: int = Field(default=1)

    game: Game = Relationship()
    user: TGUser = Relationship()

    __table_args__ = (
        UniqueConstraint('game_id', 'user_id', name='unique_game_player_effect'),
    )


class DoubleChancePurchase(SQLModel, table=True):
    """
    Покупки двойного шанса.

    Хранит информацию о том, кто и для кого купил двойной шанс.
    Двойной шанс действует на день, указанный в year+day (следующий день после покупки).
    Один покупатель может купить только один двойной шанс в день.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    buyer_id: int = Field(foreign_key="tguser.id", nullable=False)  # Кто купил
    target_id: int = Field(foreign_key="tguser.id", nullable=False)  # Для кого купил
    year: int = Field(nullable=False)  # Год ДЕЙСТВИЯ (не покупки!)
    day: int = Field(nullable=False)   # День ДЕЙСТВИЯ (не покупки!)
    is_used: bool = Field(default=False)  # Использован ли (после победы)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    buyer: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[DoubleChancePurchase.buyer_id]"})
    target: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[DoubleChancePurchase.target_id]"})

    __table_args__ = (
        UniqueConstraint('game_id', 'buyer_id', 'year', 'day', name='unique_double_chance_purchase'),
    )


class Prediction(SQLModel, table=True):
    """Предсказания пидора дня (магазин пидор-койнов)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)  # Кто предсказывает
    # ИЗМЕНЕНО: теперь храним список ID кандидатов в JSON формате
    predicted_user_ids: str = Field(nullable=False)  # JSON array: "[123, 456, 789]"
    year: int = Field(nullable=False)
    day: int = Field(nullable=False)
    is_correct: Optional[bool] = Field(default=None)  # Результат предсказания (None до проверки)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    user: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[Prediction.user_id]"})

    __table_args__ = (
        UniqueConstraint('game_id', 'user_id', 'year', 'day', name='unique_prediction'),
    )


class PredictionDraft(SQLModel, table=True):
    """Черновики предсказаний (выбранные кандидаты до подтверждения)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)  # Кто предсказывает
    selected_user_ids: str = Field(nullable=False)  # JSON array: "[123, 456]"
    candidates_count: int = Field(nullable=False)  # Сколько кандидатов нужно выбрать
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    user: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[PredictionDraft.user_id]"})

    __table_args__ = (
        UniqueConstraint('game_id', 'user_id', name='unique_prediction_draft'),
    )


class ChatBank(SQLModel, table=True):
    """Банк чата для хранения комиссий от переводов."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False, unique=True)
    balance: int = Field(default=0, nullable=False)
    updated_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()


class CoinRainPurchase(SQLModel, table=True):
    """Атомарная покупка койнового дождя и её распределение."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    buyer_id: int = Field(foreign_key="tguser.id", nullable=False)
    year: int = Field(nullable=False)
    day: int = Field(nullable=False)
    price: int = Field(nullable=False)
    recipient_amount: int = Field(nullable=False)
    recipient_ids: str = Field(nullable=False, default="[]")
    distributed_amount: int = Field(nullable=False)
    bank_amount: int = Field(nullable=False)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint('game_id', 'buyer_id', 'year', 'day', name='unique_coin_rain_buyer_day'),
    )


class ChangelogReceipt(SQLModel, table=True):
    """Отметка о показе конкретного changelog в чате."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    release_id: str = Field(nullable=False)
    shown_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint('game_id', 'release_id', name='unique_changelog_receipt'),
    )


class CoinTransfer(SQLModel, table=True):
    """История переводов койнов между игроками."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    sender_id: int = Field(foreign_key="tguser.id", nullable=False)
    receiver_id: int = Field(foreign_key="tguser.id", nullable=False)
    amount: int = Field(nullable=False)  # Полная сумма (до комиссии)
    commission: int = Field(nullable=False)  # Размер комиссии
    year: int = Field(nullable=False)  # Год передачи (для кулдауна по year+day)
    day: int = Field(nullable=False)   # День года передачи (1-366)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    sender: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[CoinTransfer.sender_id]"})
    receiver: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[CoinTransfer.receiver_id]"})


class Toast(SQLModel, table=True):
    """История тостов — передача койнов с комиссией через магазин."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    sender_id: int = Field(foreign_key="tguser.id", nullable=False)
    receiver_id: int = Field(foreign_key="tguser.id", nullable=False)
    amount: int = Field(nullable=False)       # Полная сумма (до комиссии)
    commission: int = Field(nullable=False)   # Размер комиссии
    year: int = Field(nullable=False)         # Год тоста (для статистики)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    sender: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[Toast.sender_id]"})
    receiver: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[Toast.receiver_id]"})


class Totalizator(SQLModel, table=True):
    """Тотализатор — публичный спор с двумя сторонами."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    creator_id: int = Field(foreign_key="tguser.id", nullable=False)
    title: str
    stake: int
    option_yes: str = Field(default="За")
    option_no: str = Field(default="Против")
    deadline_year: int
    deadline_day: int
    status: str = Field(default="open")  # open | resolved_yes | resolved_no | cancelled
    message_id: Optional[int] = Field(default=None)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    resolved_at: Optional[datetime] = Field(default=None)

    game: Game = Relationship()
    creator: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[Totalizator.creator_id]"})


class TotalizatorBet(SQLModel, table=True):
    """Ставка в тотализаторе."""
    id: Optional[int] = Field(default=None, primary_key=True)
    totalizator_id: int = Field(foreign_key="totalizator.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    choice: str  # "yes" или "no"
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    totalizator: Totalizator = Relationship()
    user: TGUser = Relationship()

    __table_args__ = (
        UniqueConstraint('totalizator_id', 'user_id', name='unique_totalizator_bet'),
    )


class GiveCoinsClick(SQLModel, table=True):
    """История нажатий на кнопку 'Дайте койнов'."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    year: int = Field(nullable=False)  # Год нажатия
    day: int = Field(nullable=False)   # День года нажатия (1-366)
    is_winner: bool = Field(nullable=False)  # Был ли пользователь пидором дня
    amount: int = Field(nullable=False)  # Количество полученных койнов
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    user: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[GiveCoinsClick.user_id]"})

    __table_args__ = (
        UniqueConstraint('game_id', 'user_id', 'year', 'day', name='unique_give_coins_click'),
    )


class UserAchievement(SQLModel, table=True):
    """Достижения пользователей в игре."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    achievement_code: str = Field(nullable=False)  # Код достижения из ACHIEVEMENTS
    year: int = Field(nullable=False)  # Год получения
    period: Optional[int] = Field(default=None)  # Номер периода (неделя/месяц для периодических, None для разовых)
    earned_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    game: Game = Relationship()
    user: TGUser = Relationship(sa_relationship_kwargs={"foreign_keys": "[UserAchievement.user_id]"})

    __table_args__ = (
        UniqueConstraint('game_id', 'user_id', 'achievement_code', 'year', 'period', name='unique_user_achievement'),
    )


class CoinDeposit(SQLModel, table=True):
    """
    Вклад игрока. Тело (amount) лежит здесь, а не в кошельке и не в ChatBank.balance;
    проценты (interest) зарезервированы из банка чата при открытии.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    amount: int = Field(nullable=False)          # Текущее тело вклада (может уменьшиться)
    initial_amount: int = Field(nullable=False)  # Сумма при открытии
    rate_bp: int = Field(nullable=False)         # Ключевая ставка ЦБ * 100, зафиксирована при открытии
    term_days: int = Field(nullable=False)       # 7 | 14 | 30
    interest: int = Field(nullable=False)        # Зарезервированные проценты
    opened_date: date = Field(nullable=False)
    matures_on: date = Field(nullable=False)
    status: str = Field(default="open", nullable=False)  # open | paid | withdrawn | collected
    paid_interest: int = Field(default=0, nullable=False)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    closed_at: Optional[datetime] = Field(default=None)

    __table_args__ = (
        Index('ix_coindeposit_game_status', 'game_id', 'status', 'matures_on'),
        Index(
            'unique_open_coin_deposit', 'game_id', 'user_id', unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )


DEPOSIT_STATUS_OPEN = "open"
DEPOSIT_STATUS_PAID = "paid"
DEPOSIT_STATUS_WITHDRAWN = "withdrawn"
DEPOSIT_STATUS_COLLECTED = "collected"


class CoinCredit(SQLModel, table=True):
    """
    Кредит игрока из банка чата. Тело выдано из ChatBank.balance без эмиссии;
    погашения (тело, проценты, штраф) возвращаются в банк. Списания долга нет.
    Просрочка - открытый кредит с заполненным overdue_since.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    rate_bp: int = Field(nullable=False)         # Ключевая ставка ЦБ * 100, зафиксирована при выдаче
    term_days: int = Field(nullable=False)
    principal: int = Field(nullable=False)
    interest: int = Field(nullable=False)        # Все начисленные проценты (вместе с продлением)
    penalty: int = Field(default=0, nullable=False)
    principal_paid: int = Field(default=0, nullable=False)
    interest_paid: int = Field(default=0, nullable=False)
    penalty_paid: int = Field(default=0, nullable=False)
    opened_date: date = Field(nullable=False)
    due_on: date = Field(nullable=False)
    extended_on: Optional[date] = Field(default=None)
    reminded_for: Optional[date] = Field(default=None)   # Срок, о котором уже напомнили
    overdue_since: Optional[date] = Field(default=None)
    frozen_on: Optional[date] = Field(default=None)      # Игрок вышел из игры: срок заморожен
    grace_used: bool = Field(default=False, nullable=False)  # Отсрочка из-за запертых койнов
    # Устарели: состояние плашки живёт в GamePlayer.status_tag*. Оставлены для отката.
    tag_applied: bool = Field(default=False, nullable=False)
    tag_visible: bool = Field(default=False, nullable=False)
    previous_tag: Optional[str] = Field(default=None)
    status: str = Field(default="open", nullable=False)  # open | repaid
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    closed_at: Optional[datetime] = Field(default=None)

    __table_args__ = (
        Index('ix_coincredit_game_status', 'game_id', 'status', 'due_on'),
        Index(
            'unique_open_coin_credit', 'game_id', 'user_id', unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )


CREDIT_STATUS_OPEN = "open"
CREDIT_STATUS_REPAID = "repaid"


class CoinDuel(SQLModel, table=True):
    """Дуэль «раз на раз»: ставки списаны при создании, разборка на розыгрыше дня year+day."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    challenger_id: int = Field(foreign_key="tguser.id", nullable=False)
    target_id: int = Field(foreign_key="tguser.id", nullable=False)
    created_year: int = Field(nullable=False)  # Год создания (год списания ставок)
    created_day: int = Field(nullable=False)   # День создания (лимит вызовов)
    year: int = Field(nullable=False)  # Год разборки
    day: int = Field(nullable=False)   # День разборки
    challenger_stake: int = Field(nullable=False)
    target_stake: int = Field(nullable=False)
    status: str = Field(default="pending", nullable=False)  # pending | resolved | cancelled
    challenger_roll: Optional[int] = Field(default=None)
    target_roll: Optional[int] = Field(default=None)
    tie_count: int = Field(default=0, nullable=False)
    winner_id: Optional[int] = Field(default=None, foreign_key="tguser.id")
    commission: int = Field(default=0, nullable=False)
    # Часть ставки цели, не покрытая кошельком: вклад цели арестован до разборки
    target_deposit_id: Optional[int] = Field(default=None, foreign_key="coindeposit.id")
    target_deposit_part: int = Field(default=0, nullable=False, sa_column_kwargs={"server_default": "0"})
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    resolved_at: Optional[datetime] = Field(default=None)

    __table_args__ = (
        UniqueConstraint('game_id', 'target_id', 'year', 'day', name='unique_coin_duel_target_day'),
        UniqueConstraint(
            'game_id', 'challenger_id', 'created_year', 'created_day',
            name='unique_coin_duel_challenger_day',
        ),
        Index('ix_coinduel_game_day', 'game_id', 'year', 'day'),
    )


class RouletteTable(SQLModel, table=True):
    """Стол рулетки. Ставки списаны с кошельков сразу; резерв выплат взят из банка чата."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    opener_id: int = Field(foreign_key="tguser.id", nullable=False)
    opened_year: int = Field(nullable=False)  # Игровой день, к которому привязано открытие
    opened_day: int = Field(nullable=False)
    status: str = Field(default="open", nullable=False)  # open | spun | cancelled
    message_id: Optional[int] = Field(default=None)
    reserve: int = Field(default=0, nullable=False)  # Часть банка, удерживаемая под выплаты
    result_number: Optional[int] = Field(default=None)
    total_staked: int = Field(default=0, nullable=False)
    total_paid: int = Field(default=0, nullable=False)
    spin_year: Optional[int] = Field(default=None)
    spin_day: Optional[int] = Field(default=None)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    spun_at: Optional[datetime] = Field(default=None)

    __table_args__ = (
        Index('ix_roulettetable_game_day', 'game_id', 'opened_year', 'opened_day'),
        Index(
            'unique_open_roulette_table', 'game_id', unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )


ROULETTE_STATUS_OPEN = "open"
ROULETTE_STATUS_SPUN = "spun"
ROULETTE_STATUS_CANCELLED = "cancelled"


class RouletteBet(SQLModel, table=True):
    """Одна ставка (один тап по полю). Год — год списания койнов."""
    id: Optional[int] = Field(default=None, primary_key=True)
    table_id: int = Field(foreign_key="roulettetable.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    field: str = Field(nullable=False)  # red | black | ... | n0..n36
    amount: int = Field(nullable=False)
    year: int = Field(nullable=False)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    __table_args__ = (
        Index('ix_roulettebet_table_user', 'table_id', 'user_id'),
    )


class PoliceCall(SQLModel, table=True):
    """Вызов ментов: отменяет все дуэли дня year+day в чате."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    caller_id: int = Field(foreign_key="tguser.id", nullable=False)
    year: int = Field(nullable=False)  # Год отменённого дня разборок
    day: int = Field(nullable=False)   # Отменённый день разборок
    call_date: date = Field(nullable=False)  # Дата звонка (для кулдауна)
    price: int = Field(nullable=False)
    refunded_duels: int = Field(default=0, nullable=False)
    # Исход вызова: normal | caught | ignored | shakedown
    outcome: str = Field(default="normal", nullable=False, sa_column_kwargs={"server_default": "normal"})
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint('game_id', 'year', 'day', name='unique_police_call_day'),
    )


STATUS_TAG_JAILED = "зек"
STATUS_TAG_DEBTOR = "должник"
STATUS_TAG_OFFICER = "участковый"
# До 16 символов, без emoji (ограничение Telegram). Порядок - приоритет плашек.
STATUS_TAGS = (STATUS_TAG_JAILED, STATUS_TAG_DEBTOR, STATUS_TAG_OFFICER)


JAIL_REASON_DUEL = "duel"
JAIL_REASON_CREDIT = "credit"
JAIL_REASON_ADMIN = "admin"


class JailSentence(SQLModel, table=True):
    """
    Посадка участковым или админом чата. Активна, пока released_at пуст и не прошёл expires_at.
    Время - UTC naive, jailed_on - дата по МСК.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    officer_id: int = Field(foreign_key="tguser.id", nullable=False)
    reason: str = Field(nullable=False)  # duel | credit | admin
    duel_id: Optional[int] = Field(default=None, foreign_key="coinduel.id")
    credit_id: Optional[int] = Field(default=None, foreign_key="coincredit.id")
    # Основной розыгрыш, после которого участковый использовал попытку. NULL у админа и старых записей.
    officer_draw_id: Optional[int] = Field(default=None, foreign_key="gameresult.id")
    jailed_on: date = Field(nullable=False)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    expires_at: datetime = Field(nullable=False)
    released_at: Optional[datetime] = Field(default=None)
    release_reason: Optional[str] = Field(default=None)  # served | bail | repaid | expired
    skipped_year: Optional[int] = Field(default=None)  # Розыгрыш, пропущенный из-за посадки
    skipped_day: Optional[int] = Field(default=None)
    bail_payer_id: Optional[int] = Field(default=None, foreign_key="tguser.id")
    bail_amount: int = Field(default=0, nullable=False)

    __table_args__ = (
        Index('unique_jail_sentence_draw', 'officer_draw_id', unique=True),
        UniqueConstraint('duel_id', name='unique_jail_sentence_duel'),
        Index(
            'unique_active_jail_sentence', 'game_id', 'user_id', unique=True,
            postgresql_where=text("released_at IS NULL"),
            sqlite_where=text("released_at IS NULL"),
        ),
    )


class OfficerTerm(SQLModel, table=True):
    """Срок участкового. Действующий - без ended_at (не больше одного на чат)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    week_start: date = Field(nullable=False)  # Понедельник ISO-недели назначения (МСК)
    score: int = Field(nullable=False)        # Очки активности при назначении
    started_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    ended_at: Optional[datetime] = Field(default=None)
    end_reason: Optional[str] = Field(default=None)  # week | removed

    __table_args__ = (
        Index(
            'unique_open_officer_term', 'game_id', unique=True,
            postgresql_where=text("ended_at IS NULL"),
            sqlite_where=text("ended_at IS NULL"),
        ),
    )


BANK_PARTY_STATUS_OPEN = "open"
BANK_PARTY_STATUS_SETTLED = "settled"
BANK_PARTY_CHOICE_WALL = "wall"
BANK_PARTY_CHOICE_TABLE = "table"


class BankParty(SQLModel, table=True):
    """Разовая акция банка. Фонд вынут из банка чата при открытии."""
    id: Optional[int] = Field(default=None, primary_key=True)
    game_id: int = Field(foreign_key="game.id", nullable=False)
    opener_id: int = Field(foreign_key="tguser.id", nullable=False)
    pot: int = Field(nullable=False)
    status: str = Field(default="open", nullable=False)  # open | settled
    message_id: Optional[int] = Field(default=None)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    ends_at: datetime = Field(nullable=False)  # Конец записи гостей (UTC)
    settled_at: Optional[datetime] = Field(default=None)

    __table_args__ = (
        Index(
            'unique_open_bank_party', 'game_id', unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )


class BankPartyGuest(SQLModel, table=True):
    """Гость акции. Сумма известна после розыгрыша."""
    id: Optional[int] = Field(default=None, primary_key=True)
    party_id: int = Field(foreign_key="bankparty.id", nullable=False)
    user_id: int = Field(foreign_key="tguser.id", nullable=False)
    choice: str = Field(nullable=False)  # wall | table
    amount: Optional[int] = Field(default=None)
    created_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint('party_id', 'user_id', name='unique_bank_party_guest'),
    )
