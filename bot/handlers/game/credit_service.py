"""
Кредиты из банка чата: выдача, погашение, продление и списание на розыгрыше.

Эмиссии нет: тело выдаётся из ChatBank.balance и туда же возвращается вместе с процентами
и штрафом. Списания долга и банкротства нет.

Год транзакций: выдача и возврат тела - год выдачи кредита, проценты и штраф - год оплаты.
"""
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape as html_escape
from typing import Dict, List, NamedTuple, Optional, Tuple

from sqlalchemy import func, or_
from sqlmodel import select

from bot.app.models import (
    CREDIT_STATUS_OPEN,
    CREDIT_STATUS_REPAID,
    STATUS_TAG_DEBTOR,
    CoinCredit,
    CoinDuel,
    Game,
    GamePlayer,
    PidorCoinTransaction,
    TGUser,
)
from bot.handlers.game.cbr_service import get_key_rate
from bot.handlers.game.coin_service import add_coins, get_balance
from bot.handlers.game.config import get_config_by_game_id
from bot.handlers.game.deposit_service import (
    collect_deposit_part,
    get_arrested_deposit_ids,
    get_open_deposit,
    rate_to_bp,
)
from bot.handlers.game.shop_service import spend_coins
from bot.handlers.game.text_static import (
    CREDIT_BLOCK_HEADER,
    CREDIT_BLOCK_OPEN,
    CREDIT_BLOCK_OVERDUE,
    JAIL_BLOCKED,
    CREDIT_LINE_DEBTOR,
    CREDIT_LINE_DEPOSIT_CLOSED,
    CREDIT_LINE_GRACE,
    CREDIT_LINE_OVERDUE,
    CREDIT_LINE_PAID_SUFFIX,
    CREDIT_LINE_PARTIAL,
    CREDIT_LINE_REMINDER,
    CREDIT_LINE_REPAID,
)
from bot.handlers.game.transfer_service import get_or_create_chat_bank

logger = logging.getLogger(__name__)

# Срок в днях -> доля 30-дневной ставки (числитель, знаменатель). Отдельно от DEPOSIT_TERMS,
# чтобы не появился вклад на 1 день.
CREDIT_TERM_FRACTIONS: Dict[int, Tuple[int, int]] = {1: (1, 30), 7: (1, 4), 14: (1, 2)}
# Кредит вдвое дороже вклада на тот же срок
CREDIT_RATE_MULTIPLIER = 2
CREDIT_EARNINGS_WINDOW = timedelta(days=30)

# Что считается заработком игрока при расчёте личного лимита (плюс достижения)
EARNING_REASONS = (
    "pidor_win",
    "pidor_win_reroll",
    "self_pidor_win",
    "self_pidor_win_reroll",
    "tiebreaker_win",
    "command_execution",
    "give_coins_button",
    "immunity_save",
    "immunity_save_reroll",
    "immunity_buyer_reward",
    "immunity_buyer_reward_reroll",
    "prediction_correct",
    "prediction_correct_reroll",
)
ACHIEVEMENT_REASON_PREFIX = "achievement_"

DUEL_STATUS_PENDING = "pending"

EVENT_REMINDER = "reminder"
EVENT_REPAID = "repaid"
EVENT_PARTIAL = "partial"
EVENT_GRACE = "grace"
EVENT_OVERDUE = "overdue"


@dataclass
class CreditEvent:
    """Что произошло с кредитом на розыгрыше (для сообщения в чат)."""
    kind: str
    user_id: int
    paid: int = 0
    left: int = 0
    penalty: int = 0
    deposit_closed: bool = False


def calc_credit_interest(amount: int, rate_bp: int, term_days: int) -> int:
    """Проценты за срок: удвоенные проценты вклада, округление половины вверх, минимум 1."""
    numerator, denominator = CREDIT_TERM_FRACTIONS.get(term_days, (term_days, 30))
    scale = denominator * 10000
    value = (2 * CREDIT_RATE_MULTIPLIER * amount * rate_bp * numerator + scale) // (2 * scale)
    return max(value, 1)


def calc_penalty(left: int, percent: int) -> int:
    """Штраф от остатка долга: округление половины вверх, минимум 1 (при нулевом проценте - 0)."""
    if percent <= 0 or left <= 0:
        return 0
    return max((left * percent + 50) // 100, 1)


def get_debt_left(credit: CoinCredit) -> int:
    return (
        credit.principal - credit.principal_paid
        + credit.interest - credit.interest_paid
        + credit.penalty - credit.penalty_paid
    )


def _open_credit_row(db_session, game_id: int, user_id: int) -> Optional[CoinCredit]:
    return db_session.exec(
        select(CoinCredit).where(
            CoinCredit.game_id == game_id,
            CoinCredit.user_id == user_id,
            CoinCredit.status == CREDIT_STATUS_OPEN,
        )
    ).first()


def get_open_credit(db_session, game_id: int, user_id: int) -> Optional[CoinCredit]:
    """Не показывать и не блокировать игрока из-за уже оплаченного кредита."""
    credit = _open_credit_row(db_session, game_id, user_id)
    if credit is not None and get_debt_left(credit) == 0:
        return None
    return credit


def get_credit_block(db_session, game_id: int, user_id: int) -> Optional[str]:
    """
    Единая точка запретов для должников: None - кредита нет, "open" - открыт,
    "overdue" - просрочен. От флага credit_enabled не зависит.
    """
    credit = get_open_credit(db_session, game_id, user_id)
    if credit is None:
        return None
    return "overdue" if credit.overdue_since is not None else "open"


def get_action_block(db_session, game_id: int, user_id: int, credit_level: str) -> Optional[str]:
    """
    Единая точка запретов на действие: None | "jailed" | "credit_overdue" | "credit_open".

    credit_level - что запрещено должнику: "open" (при любом открытом кредите) или
    "overdue" (только при просрочке). Тюрьма проверяется первой.
    """
    from bot.handlers.game import jail_service

    if jail_service.get_active_sentence(db_session, game_id, user_id) is not None:
        return "jailed"
    block = get_credit_block(db_session, game_id, user_id)
    if block is not None and credit_level == "open":
        return "credit_open"
    if block == "overdue":
        return "credit_overdue"
    return None


def get_block_text(block: str) -> str:
    """Текст alert по коду get_action_block."""
    return {
        "jailed": JAIL_BLOCKED,
        "credit_open": CREDIT_BLOCK_OPEN,
        "credit_overdue": CREDIT_BLOCK_OVERDUE,
    }[block]


def _release_from_jail(db_session, game_id: int, user_id: int) -> None:
    from bot.handlers.game import jail_service

    jail_service.release_on_repay(db_session, game_id, user_id)


def get_earned_30d(db_session, game_id: int, user_id: int, now_utc: Optional[datetime] = None) -> int:
    """Заработок игрока за последние 30 дней (только белый список причин)."""
    now_utc = now_utc or datetime.utcnow()
    total = db_session.exec(
        select(func.sum(PidorCoinTransaction.amount)).where(
            PidorCoinTransaction.game_id == game_id,
            PidorCoinTransaction.user_id == user_id,
            PidorCoinTransaction.amount > 0,
            PidorCoinTransaction.created_at >= now_utc - CREDIT_EARNINGS_WINDOW,
            or_(
                PidorCoinTransaction.reason.in_(EARNING_REASONS),
                PidorCoinTransaction.reason.startswith(ACHIEVEMENT_REASON_PREFIX, autoescape=True),
            ),
        )
    ).first()
    return total or 0


def get_issued_total(db_session, game_id: int) -> int:
    """Невозвращённые тела открытых кредитов чата (включая просроченные и замороженные)."""
    total = db_session.exec(
        select(func.sum(CoinCredit.principal - CoinCredit.principal_paid)).where(
            CoinCredit.game_id == game_id,
            CoinCredit.status == CREDIT_STATUS_OPEN,
        )
    ).first()
    return total or 0


def _chat_available(db_session, game_id: int, bank_balance: int, percent: int) -> int:
    issued = get_issued_total(db_session, game_id)
    cap = (bank_balance + issued) * percent // 100
    return max(min(cap - issued, bank_balance), 0)


def get_credit_options(db_session, game_id: int, user_id: int) -> Tuple[List[int], str, int]:
    """
    Суммы, которые игрок может взять сейчас.

    Returns:
        (суммы по возрастанию, причина пустого списка, личный лимит). Причины: "" (список не
        пуст), "no_limit" (мало заработано), "bank_limit" (банк не даёт).
    """
    c = get_config_by_game_id(db_session, game_id).constants
    limit = min(c.credit_max_amount, get_earned_30d(db_session, game_id, user_id))
    by_player = sorted(amount for amount in c.credit_amounts if 0 < amount <= limit)
    if not by_player:
        return [], "no_limit", limit
    bank = get_or_create_chat_bank(db_session, game_id)
    available = _chat_available(db_session, game_id, bank.balance, c.credit_bank_max_percent)
    options = [amount for amount in by_player if amount <= available]
    return options, "" if options else "bank_limit", limit


def _is_active_player(db_session, game_id: int, user_id: int) -> bool:
    return bool(db_session.exec(
        select(GamePlayer.is_active).where(GamePlayer.game_id == game_id, GamePlayer.user_id == user_id)
    ).first())


def _lock_game(db_session, game_id: int) -> None:
    """Сериализуем операции с кредитами и банком одного чата."""
    db_session.exec(select(Game).where(Game.id == game_id).with_for_update()).first()


def _locked_bank(db_session, game_id: int):
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    db_session.refresh(bank)
    return bank


class CreditOffer(NamedTuple):
    """Условия выдачи. Последний кредит защищает от повтора после погашения."""
    rate_bp: int
    interest: int
    due_ordinal: int
    last_id: int


def get_credit_offer(
    db_session, game_id: int, user_id: int, amount: int, term_days: int, today: date, rate_bp: int,
) -> CreditOffer:
    last_id = db_session.exec(
        select(func.max(CoinCredit.id)).where(CoinCredit.game_id == game_id, CoinCredit.user_id == user_id)
    ).one()
    return CreditOffer(
        rate_bp, calc_credit_interest(amount, rate_bp, term_days),
        (today + timedelta(days=term_days)).toordinal(), last_id or 0,
    )


def open_credit(
    db_session,
    game_id: int,
    user_id: int,
    amount: int,
    term_days: int,
    today: date,
    *,
    expected_quote: Optional[Tuple[int, ...]] = None,
) -> Tuple[bool, str, Optional[CoinCredit]]:
    """
    Выдать кредит из банка чата.

    Returns:
        (success, reason, credit). Коды ошибок: feature_disabled, invalid_term,
        not_registered, jailed, already_open, invalid_amount, limit_exceeded, bank_limit, stale_quote.
    """
    c = get_config_by_game_id(db_session, game_id).constants
    if not c.credit_enabled:
        return False, "feature_disabled", None
    if term_days <= 0 or term_days not in c.credit_terms:
        return False, "invalid_term", None
    # Ставку берём до блокировки: это HTTP-запрос.
    rate_bp = rate_to_bp(get_key_rate())

    _lock_game(db_session, game_id)
    if not _is_active_player(db_session, game_id, user_id):
        return False, "not_registered", None
    if get_action_block(db_session, game_id, user_id, "overdue") == "jailed":
        return False, "jailed", None
    previous = _open_credit_row(db_session, game_id, user_id)
    if previous is not None:
        if not _close_if_paid(db_session, previous):
            return False, "already_open", None
        db_session.flush()  # Освободить уникальный индекс до выдачи нового кредита.
    if amount <= 0 or amount not in c.credit_amounts or amount > c.credit_max_amount:
        return False, "invalid_amount", None
    offer = get_credit_offer(db_session, game_id, user_id, amount, term_days, today, rate_bp)
    if expected_quote is not None and expected_quote != offer:
        return False, "stale_quote", None
    if amount > get_earned_30d(db_session, game_id, user_id):
        return False, "limit_exceeded", None
    bank = _locked_bank(db_session, game_id)
    if amount > _chat_available(db_session, game_id, bank.balance, c.credit_bank_max_percent):
        return False, "bank_limit", None

    bank.balance -= amount
    bank.updated_at = datetime.utcnow()
    db_session.add(bank)
    add_coins(db_session, game_id, user_id, amount, today.year, "credit_issue", auto_commit=False)
    credit = CoinCredit(
        game_id=game_id,
        user_id=user_id,
        rate_bp=rate_bp,
        term_days=term_days,
        principal=amount,
        interest=offer.interest,
        opened_date=today,
        due_on=date.fromordinal(offer.due_ordinal),
        status=CREDIT_STATUS_OPEN,
    )
    db_session.add(credit)
    db_session.commit()
    db_session.refresh(credit)
    logger.info(
        "Credit issued: game=%s user=%s amount=%s term=%s rate_bp=%s interest=%s due=%s",
        game_id, user_id, amount, term_days, rate_bp, credit.interest, credit.due_on,
    )
    return True, "success", credit


def _apply_payment(db_session, credit: CoinCredit, amount: int, pay_year: int) -> None:
    """
    Провести платёж amount (не больше долга и кошелька): тело, затем проценты, затем штраф.
    Всё уходит в банк чата. Без коммита.
    """
    if amount <= 0:
        return
    principal = min(amount, credit.principal - credit.principal_paid)
    interest = min(amount - principal, credit.interest - credit.interest_paid)
    penalty = min(amount - principal - interest, credit.penalty - credit.penalty_paid)
    for part, year, reason in (
        (principal, credit.opened_date.year, "credit_repay"),
        (interest, pay_year, "credit_interest"),
        (penalty, pay_year, "credit_penalty"),
    ):
        if part > 0:
            spend_coins(
                db_session, credit.game_id, credit.user_id, part, year, reason, auto_commit=False,
            )
    credit.principal_paid += principal
    credit.interest_paid += interest
    credit.penalty_paid += penalty
    bank = get_or_create_chat_bank(db_session, credit.game_id, auto_commit=False)
    bank.balance += principal + interest + penalty
    bank.updated_at = datetime.utcnow()
    db_session.add(bank)
    db_session.add(credit)


def _close_if_paid(db_session, credit: CoinCredit) -> bool:
    if get_debt_left(credit) > 0:
        return False
    credit.status = CREDIT_STATUS_REPAID
    credit.closed_at = datetime.utcnow()
    db_session.add(credit)
    return True


def _locked_credit(db_session, game_id: int, user_id: int) -> Optional[CoinCredit]:
    _lock_game(db_session, game_id)
    credit = get_open_credit(db_session, game_id, user_id)
    if credit is not None:
        db_session.refresh(credit)
        _locked_bank(db_session, game_id)
    return credit


def repay_credit(
    db_session,
    game_id: int,
    user_id: int,
    today: date,
    *,
    expected_quote: Optional[Tuple[int, ...]] = None,
) -> Tuple[bool, str, Optional[CoinCredit], int]:
    """
    Погасить кредит из кошелька: весь долг или сколько хватает. Проценты - целиком и при
    досрочном погашении. Работает при выключенном флаге.

    Returns:
        (success, reason, credit, paid). Коды: no_credit, insufficient_funds, stale_quote, repaid, partial.
    """
    credit = _locked_credit(db_session, game_id, user_id)
    if credit is None:
        return False, "no_credit", None, 0
    left = get_debt_left(credit)
    paid = min(max(get_balance(db_session, game_id, user_id), 0), left)
    if expected_quote is not None and expected_quote != (credit.id, left, paid):
        return False, "stale_quote", credit, 0
    if paid <= 0:
        return False, "insufficient_funds", credit, 0
    _apply_payment(db_session, credit, paid, today.year)
    closed = _close_if_paid(db_session, credit)
    if closed:
        _release_from_jail(db_session, game_id, user_id)
    db_session.commit()
    logger.info("Credit %s payment: user=%s paid=%s closed=%s", credit.id, user_id, paid, closed)
    return True, "repaid" if closed else "partial", credit, paid


def get_due_on(credit: CoinCredit, today: date) -> date:
    """
    Срок с учётом заморозки: вернувшемуся игроку срок сдвигается на время отсутствия,
    даже если розыгрыш ещё не успел это записать.
    """
    if credit.frozen_on is None:
        return credit.due_on
    return credit.due_on + max(today - credit.frozen_on, timedelta(0))


def check_extension(credit: Optional[CoinCredit], today: date) -> str:
    """Можно ли продлить: "success", no_credit, overdue, already_extended, too_late, only_interest."""
    if credit is None:
        return "no_credit"
    if credit.overdue_since is not None:
        return "overdue"
    if credit.extended_on is not None:
        return "already_extended"
    if today >= get_due_on(credit, today):
        return "too_late"
    if credit.principal_paid >= credit.principal:
        # Продление списало бы последние проценты и оставило открытый кредит без долга.
        return "only_interest"
    return "success"


def get_extension_terms(credit: CoinCredit, days: int, today: date) -> Tuple[int, int, date]:
    """(сколько процентов платить сейчас, сколько добавится к долгу, новый срок)."""
    pay_now = credit.interest - credit.interest_paid
    principal_left = credit.principal - credit.principal_paid
    added = calc_credit_interest(principal_left, credit.rate_bp, days) if principal_left > 0 else 0
    return pay_now, added, get_due_on(credit, today) + timedelta(days=days)


def extend_credit(
    db_session,
    game_id: int,
    user_id: int,
    today: date,
    *,
    expected_quote: Optional[Tuple[int, ...]] = None,
) -> Tuple[bool, str, Optional[CoinCredit], int]:
    """
    Продлить кредит один раз до наступления срока: накопленные проценты платятся сразу,
    проценты за новые дни по исходной ставке добавляются к долгу.

    Returns:
        (success, reason, credit, paid). Коды: no_credit, not_registered, overdue,
        already_extended, too_late, only_interest, insufficient_funds, stale_quote.
    """
    days = get_config_by_game_id(db_session, game_id).constants.credit_extension_days
    credit = _locked_credit(db_session, game_id, user_id)
    if not _is_active_player(db_session, game_id, user_id):
        return False, "not_registered", None, 0
    reason = check_extension(credit, today)
    if reason != "success":
        return False, reason, credit, 0
    pay_now, added, due_on = get_extension_terms(credit, days, today)
    if expected_quote is not None and expected_quote != (credit.id, days, pay_now, added, due_on.toordinal()):
        return False, "stale_quote", credit, 0
    if pay_now > get_balance(db_session, game_id, user_id):
        return False, "insufficient_funds", credit, 0
    if pay_now > 0:
        spend_coins(
            db_session, game_id, user_id, pay_now, today.year, "credit_interest", auto_commit=False,
        )
        bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
        bank.balance += pay_now
        bank.updated_at = datetime.utcnow()
        db_session.add(bank)
    credit.interest_paid += pay_now
    credit.interest += added
    credit.due_on = due_on
    credit.frozen_on = None  # сдвиг уже учтён в due_on
    credit.extended_on = today
    db_session.add(credit)
    db_session.commit()
    logger.info(
        "Credit %s extended: user=%s paid=%s added=%s due=%s",
        credit.id, user_id, pay_now, added, due_on,
    )
    return True, "success", credit, pay_now


def _collect_from_wallet(db_session, credit: CoinCredit, pay_year: int) -> int:
    wallet = max(get_balance(db_session, credit.game_id, credit.user_id), 0)
    amount = min(wallet, get_debt_left(credit))
    _apply_payment(db_session, credit, amount, pay_year)
    return amount


def _locked_in_duels(db_session, credit: CoinCredit, today: date, arrested: set) -> int:
    """Койны должника, запертые чужими дуэлями: ставки цели и арестованный вклад."""
    today_key = (today.year, today.timetuple().tm_yday)
    duels = db_session.exec(
        select(CoinDuel).where(
            CoinDuel.game_id == credit.game_id,
            CoinDuel.target_id == credit.user_id,
            CoinDuel.status == DUEL_STATUS_PENDING,
        )
    ).all()
    locked = sum(
        duel.target_stake - duel.target_deposit_part
        for duel in duels if (duel.year, duel.day) >= today_key
    )
    deposit = get_open_deposit(db_session, credit.game_id, credit.user_id)
    if deposit is not None and deposit.id in arrested:
        locked += deposit.amount
    return locked


def sync_credit_activity(db_session, credit: CoinCredit, active: bool, today: date) -> None:
    """Учитываем только дни между зафиксированным выходом и возвратом игрока."""
    if not active and credit.frozen_on is None:
        credit.frozen_on = today
        db_session.add(credit)
    elif active and credit.frozen_on is not None:
        credit.due_on = get_due_on(credit, today)
        credit.frozen_on = None
        db_session.add(credit)


def _settle_one(
    db_session, credit: CoinCredit, today: date, pay_year: int, penalty_percent: int
) -> List[CreditEvent]:
    # Старые продления могли оставить полностью оплаченный кредит открытым.
    if _close_if_paid(db_session, credit):
        _release_from_jail(db_session, credit.game_id, credit.user_id)
        return []
    # Сверка на розыгрыше также покрывает старые записи о выбывших игроках.
    active = _is_active_player(db_session, credit.game_id, credit.user_id)
    sync_credit_activity(db_session, credit, active, today)
    if not active:
        return []

    overdue = credit.overdue_since is not None
    if not overdue and today < credit.due_on:
        if credit.due_on - timedelta(days=1) <= today and credit.reminded_for != credit.due_on:
            credit.reminded_for = credit.due_on
            db_session.add(credit)
            return [CreditEvent(EVENT_REMINDER, credit.user_id, left=get_debt_left(credit))]
        return []

    paid = _collect_from_wallet(db_session, credit, pay_year)
    deposit_closed = False
    arrested = get_arrested_deposit_ids(db_session, credit.game_id, today)
    if get_debt_left(credit) > 0:
        deposit = get_open_deposit(db_session, credit.game_id, credit.user_id)
        if deposit is not None and deposit.id not in arrested:
            collect_deposit_part(db_session, deposit, 0, pay_year, datetime.utcnow())
            deposit_closed = True
            paid += _collect_from_wallet(db_session, credit, pay_year)

    left = get_debt_left(credit)
    event = CreditEvent(
        EVENT_PARTIAL, credit.user_id, paid=paid, left=left, deposit_closed=deposit_closed,
    )
    if _close_if_paid(db_session, credit):
        event.kind = EVENT_REPAID
        _release_from_jail(db_session, credit.game_id, credit.user_id)
    elif not overdue:
        if not credit.grace_used and _locked_in_duels(db_session, credit, today, arrested) >= left:
            credit.grace_used = True
            event.kind = EVENT_GRACE
        else:
            credit.overdue_since = today
            event.penalty = calc_penalty(left, penalty_percent)
            credit.penalty += event.penalty
            event.left = get_debt_left(credit)
            event.kind = EVENT_OVERDUE
        db_session.add(credit)
    elif paid <= 0 and not deposit_closed:
        return []
    return [event]


def settle_credits(db_session, game_id: int, today: date, pay_year: int) -> List[CreditEvent]:
    """
    Обработать открытые кредиты чата на розыгрыше: напоминания, списание, просрочка, штраф.

    Работает при выключенном флаге. Без коммита - коммитит вызывающий розыгрыш.
    """
    _lock_game(db_session, game_id)
    credits = db_session.exec(
        select(CoinCredit).where(
            CoinCredit.game_id == game_id,
            CoinCredit.status == CREDIT_STATUS_OPEN,
        ).order_by(CoinCredit.id).with_for_update()
    ).all()
    if not credits:
        return []
    penalty_percent = get_config_by_game_id(db_session, game_id).constants.credit_penalty_percent
    events: List[CreditEvent] = []
    for credit in credits:
        events.extend(_settle_one(db_session, credit, today, pay_year, penalty_percent))
    return events


def _get_unmarked_debts(db_session, game_id: int) -> List[CoinCredit]:
    """Просроченные кредиты активных игроков, у которых тега "должник" по факту нет
    (в том числе потому, что сейчас висит «зек»)."""
    credits = db_session.exec(
        select(CoinCredit).where(
            CoinCredit.game_id == game_id,
            CoinCredit.status == CREDIT_STATUS_OPEN,
            CoinCredit.overdue_since.is_not(None),
        ).order_by(CoinCredit.id)
    ).all()
    debts = []
    for credit in credits:
        link = db_session.exec(
            select(GamePlayer).where(
                GamePlayer.game_id == game_id, GamePlayer.user_id == credit.user_id,
            )
        ).first()
        if link is None or not link.is_active:
            continue
        if not (link.status_tag == STATUS_TAG_DEBTOR and link.status_tag_visible):
            debts.append(credit)
    return debts


def get_unmarked_debtor_ids(db_session, game_id: int) -> set:
    return {credit.user_id for credit in _get_unmarked_debts(db_session, game_id)}


def _user_name(db_session, user_id: int) -> str:
    user = db_session.get(TGUser, user_id)
    return html_escape(user.full_username()) if user is not None else "?"


def format_credits_block(db_session, game_id: int, events: List[CreditEvent]) -> str:
    """Блок о кредитах для сообщения /pidor (HTML; пусто, если писать нечего)."""
    templates = {
        EVENT_REMINDER: CREDIT_LINE_REMINDER,
        EVENT_REPAID: CREDIT_LINE_REPAID,
        EVENT_PARTIAL: CREDIT_LINE_PARTIAL,
        EVENT_GRACE: CREDIT_LINE_GRACE,
        EVENT_OVERDUE: CREDIT_LINE_OVERDUE,
    }
    lines = []
    for event in events:
        line = templates[event.kind].format(
            user=_user_name(db_session, event.user_id),
            paid=event.paid,
            left=event.left,
            penalty=event.penalty,
        )
        if event.paid and event.kind in (EVENT_GRACE, EVENT_OVERDUE):
            line += CREDIT_LINE_PAID_SUFFIX.format(paid=event.paid)
        if event.deposit_closed:
            line += CREDIT_LINE_DEPOSIT_CLOSED
        lines.append(line)

    mentioned = {event.user_id for event in events}
    for credit in _get_unmarked_debts(db_session, game_id):
        if credit.user_id not in mentioned:
            lines.append(CREDIT_LINE_DEBTOR.format(
                user=_user_name(db_session, credit.user_id), left=get_debt_left(credit),
            ))
    if not lines:
        return ""
    return "\n".join([CREDIT_BLOCK_HEADER] + lines)


def add_credit_status(db_session, game_id: int, user_id: int, active_effects: dict, today: date) -> dict:
    """Добавить в active_effects магазина долг по кредиту (если он открыт)."""
    from bot.handlers.game.shop_helpers import format_date_readable

    credit = get_open_credit(db_session, game_id, user_id)
    if credit is not None:
        active_effects['credit_debt'] = get_debt_left(credit)
        due_on = get_due_on(credit, today)
        active_effects['credit_due'] = format_date_readable(due_on.year, due_on.timetuple().tm_yday)
        active_effects['credit_overdue'] = credit.overdue_since is not None
    return active_effects
