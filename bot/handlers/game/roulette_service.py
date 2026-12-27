"""Казино: европейская рулетка (бета). Банк чата — это казино, резерв стола покрывает выплаты."""
import logging
import secrets
from dataclasses import dataclass, field as dc_field
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from sqlmodel import select

from bot.app.models import (
    ROULETTE_STATUS_CANCELLED,
    ROULETTE_STATUS_OPEN,
    ROULETTE_STATUS_SPUN,
    Game,
    GamePlayer,
    GameResult,
    RouletteBet,
    RouletteTable,
)
from bot.handlers.game.coin_service import add_coins, get_balance
from bot.handlers.game.config import get_config_by_game_id
from bot.handlers.game.draw_schedule_service import as_utc
from bot.handlers.game.shop_service import spend_coins
from bot.handlers.game.transfer_service import get_or_create_chat_bank

logger = logging.getLogger(__name__)

RED_NUMBERS = frozenset({1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36})

# Коды полей: внешние ставки и числа n0..n36
OUTSIDE_FIELDS = ("red", "black", "even", "odd", "low", "high", "d1", "d2", "d3")
NUMBER_FIELDS = tuple(f"n{n}" for n in range(37))
ALL_FIELDS = frozenset(OUTSIDE_FIELDS) | frozenset(NUMBER_FIELDS)

# Выплата без возврата ставки: k в «k к 1»
FIELD_MULTIPLIERS: Dict[str, int] = {
    "red": 1, "black": 1, "even": 1, "odd": 1, "low": 1, "high": 1,
    "d1": 2, "d2": 2, "d3": 2,
}
FIELD_MULTIPLIERS.update({code: 35 for code in NUMBER_FIELDS})


def is_number_field(code: str) -> bool:
    return code in NUMBER_FIELDS


def number_color(n: int) -> str:
    """'green' | 'red' | 'black'."""
    if n == 0:
        return "green"
    return "red" if n in RED_NUMBERS else "black"


def field_wins(code: str, n: int) -> bool:
    """Выигрывает ли поле при выпавшем числе n (зеро проигрывают все внешние поля)."""
    if code not in ALL_FIELDS:
        return False
    if is_number_field(code):
        return int(code[1:]) == n
    if n == 0:
        return False
    if code == "red":
        return n in RED_NUMBERS
    if code == "black":
        return n not in RED_NUMBERS
    if code == "even":
        return n % 2 == 0
    if code == "odd":
        return n % 2 == 1
    if code == "low":
        return 1 <= n <= 18
    if code == "high":
        return 19 <= n <= 36
    if code == "d1":
        return 1 <= n <= 12
    if code == "d2":
        return 13 <= n <= 24
    return 25 <= n <= 36  # d3


def payout_by_number(bets: Iterable[Tuple[str, int]]) -> List[int]:
    """Полная выплата (со ставкой) для каждого из 37 чисел."""
    payouts = [0] * 37
    for code, amount in bets:
        multiplier = FIELD_MULTIPLIERS[code] + 1
        for n in range(37):
            if field_wins(code, n):
                payouts[n] += amount * multiplier
    return payouts


def worst_case_need(bets: Iterable[Tuple[str, int]]) -> int:
    """Сколько нужно сверх ставок стола, чтобы выплатить худший исход."""
    bets = list(bets)
    stakes = sum(amount for _, amount in bets)
    return max(0, max(payout_by_number(bets)) - stakes)


def reserve_limit(bank_balance: int, reserve: int, percent: int) -> int:
    """Наибольший резерв стола: доля от банка вместе с уже зарезервированным."""
    return max(0, (bank_balance + reserve) * percent // 100)


def roll_number() -> int:
    return secrets.randbelow(37)


def _day_of_year(value: date) -> int:
    return value.timetuple().tm_yday


def _is_active_player(db_session, game_id: int, user_id: int) -> bool:
    link = db_session.exec(
        select(GamePlayer).where(GamePlayer.game_id == game_id, GamePlayer.user_id == user_id)
    ).first()
    return link is not None and link.is_active


def _lock_game(db_session, game_id: int) -> None:
    db_session.exec(select(Game).where(Game.id == game_id).with_for_update()).first()


# ---------------------------------------------------------------- чтение

def get_open_table(db_session, game_id: int) -> Optional[RouletteTable]:
    return db_session.exec(
        select(RouletteTable).where(
            RouletteTable.game_id == game_id,
            RouletteTable.status == ROULETTE_STATUS_OPEN,
        )
    ).first()


def get_roulette_reserve(db_session, game_id: int) -> int:
    """Сколько койнов банка сейчас удерживается резервом открытых столов чата."""
    rows = db_session.exec(
        select(RouletteTable.reserve).where(
            RouletteTable.game_id == game_id,
            RouletteTable.status == ROULETTE_STATUS_OPEN,
        )
    ).all()
    return sum(rows)


def get_last_numbers(db_session, game_id: int, limit: int = 5) -> List[int]:
    """Последние выпавшие числа (новые первыми); отменённые пустые столы не в счёт."""
    rows = db_session.exec(
        select(RouletteTable.result_number)
        .where(
            RouletteTable.game_id == game_id,
            RouletteTable.status == ROULETTE_STATUS_SPUN,
            RouletteTable.result_number.is_not(None),
        )
        .order_by(RouletteTable.id.desc())
        .limit(limit)
    ).all()
    return list(rows)


def _table_bets(db_session, table_id: int) -> List[RouletteBet]:
    return list(db_session.exec(
        select(RouletteBet).where(RouletteBet.table_id == table_id).order_by(RouletteBet.id)
    ).all())


def get_table_totals(db_session, table_id: int) -> Dict[str, int]:
    """Общие суммы по полям стола: {field: сумма}."""
    totals: Dict[str, int] = {}
    for bet in _table_bets(db_session, table_id):
        totals[bet.field] = totals.get(bet.field, 0) + bet.amount
    return totals


def get_table_bets_by_user(db_session, table_id: int) -> Dict[int, Dict[str, int]]:
    """{user_id: {field: сумма}} по всему столу."""
    result: Dict[int, Dict[str, int]] = {}
    for bet in _table_bets(db_session, table_id):
        user_bets = result.setdefault(bet.user_id, {})
        user_bets[bet.field] = user_bets.get(bet.field, 0) + bet.amount
    return result


def get_user_bets(db_session, table_id: int, user_id: int) -> Dict[str, int]:
    return get_table_bets_by_user(db_session, table_id).get(user_id, {})


def get_user_chip(db_session, game_id: int, user_id: int, constants) -> int:
    link = db_session.exec(
        select(GamePlayer).where(GamePlayer.game_id == game_id, GamePlayer.user_id == user_id)
    ).first()
    chip = link.roulette_chip if link is not None else None
    if chip is None or chip not in constants.roulette_chips:
        return constants.roulette_default_chip
    return chip


def set_chip(db_session, game_id: int, user_id: int, chip: int) -> Tuple[bool, str]:
    constants = get_config_by_game_id(db_session, game_id).constants
    if chip not in constants.roulette_chips:
        return False, "invalid_chip"
    link = db_session.exec(
        select(GamePlayer).where(GamePlayer.game_id == game_id, GamePlayer.user_id == user_id)
    ).first()
    if link is None or not link.is_active:
        return False, "not_registered"
    link.roulette_chip = chip
    db_session.add(link)
    db_session.commit()
    return True, "success"


# ---------------------------------------------------------------- открытие

def latest_draw(db_session, game_id: int, *, previous: bool = False) -> Optional[GameResult]:
    """Основные розыгрыши имеют время проведения, итоги года и старые записи — нет."""
    stmt = (
        select(GameResult)
        .where(GameResult.game_id == game_id, GameResult.created_at.is_not(None))
        .order_by(GameResult.year.desc(), GameResult.day.desc())
        .limit(1)
    )
    if previous:
        stmt = stmt.offset(1)
    return db_session.exec(stmt).first()


def roulette_deadline(constants, draw_at: datetime) -> Optional[datetime]:
    """При явном лимите команда и клавиатура используют один момент окончания."""
    minutes = constants.roulette_open_window_minutes
    return None if minutes is None else as_utc(draw_at) + timedelta(minutes=minutes)


def can_open_table(
    db_session,
    game_id: int,
    today: date,
    constants,
    now_utc: Optional[datetime] = None,
    *,
    expected_draw: Optional[Tuple[int, int]] = None,
) -> Tuple[bool, str, Optional[Tuple[int, int]]]:
    """
    Можно ли открыть стол. Возвращает (ok, reason, (year, day) игрового дня стола).
    Кнопка привязана к розыгрышу, команда работает с последним доступным столом.
    Причины: already_open, window_closed, stale_draw, table_limit.
    """
    if get_open_table(db_session, game_id) is not None:
        return False, "already_open", None

    latest = latest_draw(db_session, game_id)
    draw = (latest.year, latest.day) if latest is not None else None
    today_key = (today.year, _day_of_year(today))
    if expected_draw is not None and draw is not None and expected_draw != draw:
        return False, "stale_draw", None
    if constants.roulette_same_day and expected_draw is None and draw != today_key:
        # В тестовом чате команда может открыть стол ещё до первого розыгрыша дня.
        target = today_key
    else:
        if latest is None:
            return False, "window_closed", None
        deadline = roulette_deadline(constants, latest.created_at)
        if deadline is not None and as_utc(now_utc or datetime.utcnow()) >= deadline:
            return False, "window_closed", None
        target = draw

    opened = db_session.exec(
        select(RouletteTable.id).where(
            RouletteTable.game_id == game_id,
            RouletteTable.opened_year == target[0],
            RouletteTable.opened_day == target[1],
        )
    ).all()
    if len(opened) >= constants.roulette_tables_per_day:
        return False, "table_limit", None
    return True, "success", target


def open_table(
    db_session,
    game_id: int,
    user_id: int,
    today: date,
    now_utc: Optional[datetime] = None,
    *,
    expected_draw: Optional[Tuple[int, int]] = None,
) -> Tuple[bool, str, Optional[RouletteTable]]:
    """
    Открыть стол. Причины ошибок: feature_disabled, not_registered, already_open,
    window_closed, stale_draw, table_limit, credit_overdue, jailed.
    """
    constants = get_config_by_game_id(db_session, game_id).constants
    if not constants.roulette_enabled:
        return False, "feature_disabled", None
    if not _is_active_player(db_session, game_id, user_id):
        return False, "not_registered", None

    from bot.handlers.game.credit_service import get_action_block
    block = get_action_block(db_session, game_id, user_id, "overdue")
    if block is not None:
        return False, block, None

    _lock_game(db_session, game_id)
    ok, reason, target = can_open_table(
        db_session, game_id, today, constants, now_utc, expected_draw=expected_draw,
    )
    if not ok:
        return False, reason, None

    table = RouletteTable(
        game_id=game_id,
        opener_id=user_id,
        opened_year=target[0],
        opened_day=target[1],
        status=ROULETTE_STATUS_OPEN,
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    logger.info("Roulette table %s opened: game=%s user=%s day=%s/%s", table.id, game_id, user_id, *target)
    return True, "success", table


# ---------------------------------------------------------------- ставки

@dataclass
class BetResult:
    amount: int
    capped: bool
    balance: int
    user_total: int
    field_total: int
    user_field_total: int = 0


def _sync_reserve(db_session, table: RouletteTable, bank, need: int) -> None:
    """Привести резерв стола к need, двигая разницу между банком и резервом (без коммита)."""
    delta = need - table.reserve
    if delta == 0:
        return
    bank.balance -= delta
    bank.updated_at = datetime.utcnow()
    table.reserve = need
    db_session.add(bank)
    db_session.add(table)


def place_bet(
    db_session,
    game_id: int,
    user_id: int,
    table_id: int,
    code: str,
    today: date,
) -> Tuple[bool, str, Optional[BetResult]]:
    """
    Поставить фишку игрока на поле. Койны списываются сразу (год списания — год ставки).

    Причины ошибок: feature_disabled, invalid_field, not_registered, table_closed,
    number_limit, player_limit, insufficient_funds, bank_limit, credit_overdue, jailed.
    """
    constants = get_config_by_game_id(db_session, game_id).constants
    if not constants.roulette_enabled:
        return False, "feature_disabled", None
    if code not in ALL_FIELDS:
        return False, "invalid_field", None
    if not _is_active_player(db_session, game_id, user_id):
        return False, "not_registered", None
    from bot.handlers.game.credit_service import get_action_block
    block = get_action_block(db_session, game_id, user_id, "overdue")
    if block is not None:
        return False, block, None

    _lock_game(db_session, game_id)
    table = db_session.get(RouletteTable, table_id)
    if table is None or table.game_id != game_id or table.status != ROULETTE_STATUS_OPEN:
        return False, "table_closed", None
    db_session.refresh(table)
    if table.status != ROULETTE_STATUS_OPEN:
        return False, "table_closed", None

    chip = get_user_chip(db_session, game_id, user_id, constants)
    rows = _table_bets(db_session, table.id)
    user_total = sum(b.amount for b in rows if b.user_id == user_id)
    user_field = sum(b.amount for b in rows if b.user_id == user_id and b.field == code)

    amount = chip
    capped = False
    if is_number_field(code):
        room = constants.roulette_number_max_per_player - user_field
        if room <= 0:
            return False, "number_limit", None
        if amount > room:
            amount = room
            capped = True
    if user_total + amount > constants.roulette_player_max_per_table:
        return False, "player_limit", None
    if get_balance(db_session, game_id, user_id) < amount:
        return False, "insufficient_funds", None

    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    bets = [(b.field, b.amount) for b in rows] + [(code, amount)]
    need = worst_case_need(bets)
    delta = need - table.reserve
    if delta > 0:
        limit = reserve_limit(bank.balance, table.reserve, constants.roulette_reserve_max_percent)
        if need > limit or bank.balance < delta:
            return False, "bank_limit", None

    spend_coins(db_session, game_id, user_id, amount, today.year, "roulette_bet", auto_commit=False)
    db_session.add(RouletteBet(table_id=table.id, user_id=user_id, field=code, amount=amount, year=today.year))
    _sync_reserve(db_session, table, bank, need)
    db_session.commit()

    field_total = sum(b.amount for b in rows if b.field == code) + amount
    result = BetResult(
        amount=amount,
        capped=capped,
        balance=get_balance(db_session, game_id, user_id),
        user_total=user_total + amount,
        field_total=field_total,
        user_field_total=user_field + amount,
    )
    return True, "success", result


def withdraw_bets(db_session, game_id: int, user_id: int, table_id: int) -> Tuple[bool, str, int]:
    """
    Снять все ставки игрока со стола: койны возвращаются в годы списания, резерв пересчитывается.
    Работает и при выключенном флаге; лимит резерва не проверяется. Причины: table_closed,
    nothing_to_withdraw, bank_limit_withdraw (банку нечем пополнить резерв — снятие отклонено).
    Возвращает (ok, reason, возвращённая сумма).
    """
    _lock_game(db_session, game_id)
    table = db_session.get(RouletteTable, table_id)
    if table is None or table.game_id != game_id:
        return False, "table_closed", 0
    db_session.refresh(table)
    if table.status != ROULETTE_STATUS_OPEN:
        return False, "table_closed", 0

    rows = _table_bets(db_session, table.id)
    own = [b for b in rows if b.user_id == user_id]
    if not own:
        return False, "nothing_to_withdraw", 0

    # worst_case_need немонотонна: снятие хеджирующей ставки может увеличить резерв.
    # Если банку нечем его пополнить — отказываем до любых изменений.
    rest = [(b.field, b.amount) for b in rows if b.user_id != user_id]
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    need = worst_case_need(rest)
    if need - table.reserve > bank.balance:
        return False, "bank_limit_withdraw", 0

    by_year: Dict[int, int] = {}
    for bet in own:
        by_year[bet.year] = by_year.get(bet.year, 0) + bet.amount
    for year, amount in sorted(by_year.items()):
        add_coins(db_session, game_id, user_id, amount, year, "roulette_refund", auto_commit=False)
    for bet in own:
        db_session.delete(bet)

    _sync_reserve(db_session, table, bank, need)
    db_session.commit()
    return True, "success", sum(by_year.values())


# ---------------------------------------------------------------- вращение

@dataclass
class SpinResult:
    table_id: int
    message_id: Optional[int]
    number: Optional[int]
    per_user: List[Tuple[int, int, int]] = dc_field(default_factory=list)  # (user_id, staked, paid)
    house_net: int = 0
    loser_ids: List[int] = dc_field(default_factory=list)
    empty: bool = False
    bets_by_user: Dict[int, Dict[str, int]] = dc_field(default_factory=dict)  # {user_id: {field: сумма}}


def spin_open_table(
    db_session,
    game_id: int,
    spin_year: int,
    spin_day: int,
    pay_year: int,
) -> Optional[SpinResult]:
    """
    Крутить единственный открытый стол чата (без коммита, без проверки флага).

    None — стола нет. Пустой стол закрывается как cancelled (SpinResult.empty=True,
    число не выпадает). Резерв и непроигранный остаток возвращаются в банк.
    """
    _lock_game(db_session, game_id)
    table = get_open_table(db_session, game_id)
    if table is None:
        return None
    db_session.refresh(table)
    if table.status != ROULETTE_STATUS_OPEN:
        return None

    now = datetime.utcnow()
    rows = _table_bets(db_session, table.id)
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    table.spin_year = spin_year
    table.spin_day = spin_day
    table.spun_at = now

    if not rows:
        bank.balance += table.reserve
        bank.updated_at = now
        db_session.add(bank)
        table.reserve = 0
        table.status = ROULETTE_STATUS_CANCELLED
        db_session.add(table)
        return SpinResult(table_id=table.id, message_id=table.message_id, number=None, empty=True)

    number = roll_number()
    staked: Dict[int, int] = {}
    paid: Dict[int, int] = {}
    bets_by_user: Dict[int, Dict[str, int]] = {}
    for bet in rows:
        user_bets = bets_by_user.setdefault(bet.user_id, {})
        user_bets[bet.field] = user_bets.get(bet.field, 0) + bet.amount
        staked[bet.user_id] = staked.get(bet.user_id, 0) + bet.amount
        paid.setdefault(bet.user_id, 0)
        if field_wins(bet.field, number):
            paid[bet.user_id] += bet.amount * (FIELD_MULTIPLIERS[bet.field] + 1)

    total_staked = sum(staked.values())
    total_paid = sum(paid.values())
    pool = total_staked + table.reserve
    remainder = pool - total_paid
    if remainder < 0:
        # Резерв рассчитан на худший исход, сюда попасть нельзя
        logger.error("Roulette table %s underfunded: pool=%s paid=%s", table.id, pool, total_paid)
        remainder = 0

    for user_id in sorted(paid):
        if paid[user_id] > 0:
            add_coins(db_session, game_id, user_id, paid[user_id], pay_year, "roulette_win", auto_commit=False)

    bank.balance += remainder
    bank.updated_at = now
    db_session.add(bank)

    table.reserve = 0
    table.status = ROULETTE_STATUS_SPUN
    table.result_number = number
    table.total_staked = total_staked
    table.total_paid = total_paid
    db_session.add(table)

    per_user = [(user_id, staked[user_id], paid[user_id]) for user_id in sorted(staked)]
    logger.info(
        "Roulette table %s spun: game=%s number=%s staked=%s paid=%s", table.id, game_id, number,
        total_staked, total_paid,
    )
    return SpinResult(
        table_id=table.id,
        message_id=table.message_id,
        number=number,
        per_user=per_user,
        house_net=total_staked - total_paid,
        loser_ids=[user_id for user_id, s, p in per_user if p < s],
        bets_by_user=bets_by_user,
    )
