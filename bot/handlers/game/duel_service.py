"""Раз на раз (coin duel) и вызов ментов (police)."""
import logging
import random
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html import escape as html_escape
from typing import Dict, Iterable, List, Optional, Tuple

from sqlmodel import select

from bot.app.models import (
    DEPOSIT_STATUS_OPEN,
    CoinDeposit,
    CoinDuel,
    Game,
    GamePlayer,
    GameResult,
    PoliceCall,
    TGUser,
    UserAchievement,
)
from bot.handlers.game.cbr_service import calculate_commission_amount
from bot.handlers.game import coin_service, jail_service
from bot.handlers.game.coin_service import add_coins, get_balances, get_open_deposit_amounts
from bot.handlers.game.config import GameConstants, get_config_by_game_id
from bot.handlers.game.deposit_service import (
    collect_deposit_part,
    get_arrested_deposit_ids,
    get_open_deposit,
)
from bot.handlers.game.shop_service import (
    calculate_next_day,
    can_afford,
    process_purchase,
    spend_coins,
)
from bot.handlers.game.text_static import (
    DEPOSIT_COLLECTED_LINE,
    DUEL_JAIL_REFUND_LINE,
    DUEL_RESULT_HEADER,
    DUEL_RESULT_LINE,
    DUEL_TIE_LINE,
    POLICE_ANNOUNCEMENT,
    POLICE_CAUGHT_ANNOUNCEMENT,
    POLICE_CAUGHT_ANNOUNCEMENT_EMPTY,
    POLICE_CAUGHT_ANNOUNCEMENT_NO_SHARES,
    POLICE_DEPOSIT_CLOSED_SUFFIX,
    POLICE_IGNORED_ANNOUNCEMENT,
    POLICE_IGNORED_ANNOUNCEMENT_EMPTY,
    POLICE_SHAKEDOWN_ANNOUNCEMENT,
    POLICE_SHAKEDOWN_ANNOUNCEMENT_EMPTY,
    format_days_ru,
)
from bot.handlers.game.transfer_service import get_or_create_chat_bank

logger = logging.getLogger(__name__)

DUEL_STATUS_PENDING = "pending"
DUEL_STATUS_RESOLVED = "resolved"
DUEL_STATUS_CANCELLED = "cancelled"

# Фиксированные кнопки ставки (фильтруются по балансу и duel_max_stake)
DUEL_STAKE_OPTIONS = (2, 5, 10, 20)

POLICE_ACHIEVEMENT_CODE = "police_caller"

# Исходы вызова ментов
POLICE_OUTCOME_NORMAL = "normal"
POLICE_OUTCOME_CAUGHT = "caught"
POLICE_OUTCOME_IGNORED = "ignored"
POLICE_OUTCOME_SHAKEDOWN = "shakedown"


def choose_police_outcome(c: GameConstants) -> str:
    """Случайный исход вызова ментов по весам; отрицательные веса - 0, все нули - normal."""
    outcomes = (
        POLICE_OUTCOME_NORMAL, POLICE_OUTCOME_CAUGHT,
        POLICE_OUTCOME_IGNORED, POLICE_OUTCOME_SHAKEDOWN,
    )
    weights = [
        max(c.police_weight_normal, 0), max(c.police_weight_caught, 0),
        max(c.police_weight_ignored, 0), max(c.police_weight_shakedown, 0),
    ]
    if sum(weights) <= 0:
        return POLICE_OUTCOME_NORMAL
    return random.choices(outcomes, weights=weights, k=1)[0]


@dataclass
class PoliceResult:
    """Итог вызова ментов (простые значения, доступные после commit)."""
    outcome: str = POLICE_OUTCOME_NORMAL
    duels: int = 0
    amount: int = 0  # caught: сумма, розданная пострадавшим
    shares: List[Tuple[int, int]] = field(default_factory=list)  # caught: (user_id, amount)
    seizures: List[Tuple[int, int, bool]] = field(default_factory=list)  # shakedown: (user_id, amount, вклад закрыт)
    cooldown_days: int = 0  # caught: новый кулдаун звонившего


def _day_of_year(value: date) -> int:
    return value.timetuple().tm_yday


def get_duel_target_day(db_session, game_id: int, current_date: date, same_day: bool) -> Tuple[int, int]:
    """
    День разборки (year, day) для дуэли, созданной в current_date.

    Обычно — завтрашний день. В тестовом режиме same_day — сегодняшний,
    если сегодняшний розыгрыш в чате ещё не прошёл.
    """
    year, day = current_date.year, _day_of_year(current_date)
    if same_day:
        played = db_session.exec(
            select(GameResult).where(
                GameResult.game_id == game_id,
                GameResult.year == year,
                GameResult.day == day,
            )
        ).first()
        if played is None:
            return year, day
    return calculate_next_day(current_date, year)


def calc_leverage(challenger_balance: int, target_balance: int, max_leverage: int) -> int:
    """
    Множитель k в десятых долях (целочисленно): 25 означает ×2.5.

    k = target_balance / challenger_balance, округление вниз до десятых,
    не больше max_leverage. Для богатой цели k >= 1 по построению.
    """
    cap = max_leverage * 10
    if challenger_balance <= 0:
        return cap
    return min(target_balance * 10 // challenger_balance, cap)


def format_leverage(k10: int) -> str:
    """25 → '2.5', 30 → '3'."""
    whole, tenth = divmod(k10, 10)
    return str(whole) if tenth == 0 else f"{whole}.{tenth}"


def calc_target_stake(stake: int, k10: int, target_balance: int) -> int:
    """Ставка цели: ceil(k * stake), но не больше того, что у цели можно взять (кошелёк + вклад)."""
    return min(-(-k10 * stake // 10), target_balance)


def _is_active_player(db_session, game_id: int, user_id: int) -> bool:
    link = db_session.exec(
        select(GamePlayer).where(
            GamePlayer.game_id == game_id,
            GamePlayer.user_id == user_id,
        )
    ).first()
    return link is not None and link.is_active


def get_police_call(db_session, game_id: int, year: int, day: int) -> Optional[PoliceCall]:
    return db_session.exec(
        select(PoliceCall).where(
            PoliceCall.game_id == game_id,
            PoliceCall.year == year,
            PoliceCall.day == day,
        )
    ).first()


def get_challenger_duel_today(db_session, game_id: int, challenger_id: int, current_date: date) -> Optional[CoinDuel]:
    return db_session.exec(
        select(CoinDuel).where(
            CoinDuel.game_id == game_id,
            CoinDuel.challenger_id == challenger_id,
            CoinDuel.created_year == current_date.year,
            CoinDuel.created_day == _day_of_year(current_date),
        )
    ).first()


def get_player_duel(db_session, game_id: int, user_id: int, year: int, day: int) -> Optional[CoinDuel]:
    """Разборка игрока в любой роли в конкретном чате и на конкретный розыгрыш."""
    return db_session.exec(
        select(CoinDuel).where(
            CoinDuel.game_id == game_id,
            (CoinDuel.challenger_id == user_id) | (CoinDuel.target_id == user_id),
            CoinDuel.year == year,
            CoinDuel.day == day,
        )
    ).first()


def get_duel_player_ids(db_session, game_id: int, year: int, day: int) -> set[int]:
    """Занятые игроки в обеих ролях на розыгрыш, независимо от статуса дуэли."""
    participants = db_session.exec(
        select(CoinDuel.challenger_id, CoinDuel.target_id).where(
            CoinDuel.game_id == game_id,
            CoinDuel.year == year,
            CoinDuel.day == day,
        )
    ).all()
    return {player_id for pair in participants for player_id in pair}


def get_pending_duels(db_session, game_id: int, year: int, day: int) -> List[CoinDuel]:
    return list(db_session.exec(
        select(CoinDuel).where(
            CoinDuel.game_id == game_id,
            CoinDuel.year == year,
            CoinDuel.day == day,
            CoinDuel.status == DUEL_STATUS_PENDING,
        ).order_by(CoinDuel.id).with_for_update()
    ).all())


def get_duel_wealths(
    db_session, game_id: int, user_ids: Iterable[int], challenger_id: Optional[int] = None
) -> Dict[int, int]:
    """
    Богатство игроков для дуэли: баланс за всё время + тело открытого вклада.

    Долг по кредиту вычитается у всех, кроме вызывающего (challenger_id).
    """
    wealths = get_balances(db_session, game_id, user_ids)
    if not wealths:
        return wealths
    for user_id, amount in get_open_deposit_amounts(db_session, game_id).items():
        if user_id in wealths:
            wealths[user_id] += amount
    for user_id, debt in coin_service.get_open_credit_debts(db_session, game_id).items():
        if user_id in wealths and user_id != challenger_id:
            wealths[user_id] -= debt
    return wealths


def get_target_capacity(
    db_session, game_id: int, target_id: int, today: date
) -> Tuple[int, Optional[CoinDeposit], int]:
    """
    Сколько можно взять у цели: (кошелёк, открытый вклад, сумма вклада, доступная для ареста).

    Вклад, уже арестованный другой дуэлью, второй раз не арестовывается: доступен только кошелёк.
    """
    wallet = max(get_balances(db_session, game_id, [target_id]).get(target_id, 0), 0)
    deposit = get_open_deposit(db_session, game_id, target_id)
    deposit_available = 0
    if deposit is not None and deposit.id not in get_arrested_deposit_ids(db_session, game_id, today):
        deposit_available = deposit.amount
    return wallet, deposit, deposit_available


def get_duel_targets(
    db_session,
    game_id: int,
    challenger_id: int,
    active_players: Iterable[TGUser],
) -> List[Tuple[TGUser, int]]:
    """
    Активные игроки со строго большим богатством, чем у вызывающего (по убыванию).

    Богатство — баланс за всё время плюс тело открытого вклада.
    """
    players = [player for player in active_players if player.id is not None]
    wealths = get_duel_wealths(
        db_session, game_id, [player.id for player in players] + [challenger_id], challenger_id
    )
    challenger_wealth = wealths.get(challenger_id, 0)
    targets = [
        (player, wealths.get(player.id, 0))
        for player in players
        if player.id != challenger_id and wealths.get(player.id, 0) > challenger_wealth
    ]
    targets.sort(key=lambda item: item[1], reverse=True)
    return targets


def get_stake_options(challenger_balance: int, min_stake: int, max_stake: int) -> List[int]:
    """Доступные кнопки ставок: 2 / 5 / 10 / 20 в пределах лимитов и кошелька (вклад в ставку вызывающего не идёт)."""
    return [
        amount for amount in DUEL_STAKE_OPTIONS
        if min_stake <= amount <= max_stake and amount <= challenger_balance
    ]


def get_challenger_block(db_session, game_id: int, user_id: int) -> Optional[str]:
    """Проверка роли вызывающего для всех экранов и самой покупки."""
    from bot.handlers.game.credit_service import get_action_block

    block = get_action_block(db_session, game_id, user_id, "overdue")
    if block is not None:
        return block
    officer = jail_service.get_officer(db_session, game_id)
    if officer is not None and officer.user_id == user_id:
        return "officer"
    return None


def get_target_block(db_session, game_id: int, target_id: int, year: int, day: int) -> Optional[str]:
    """Проверить соперника при выборе ставки и повторно при оплате."""
    if jail_service.get_active_sentence(db_session, game_id, target_id) is not None:
        return "target_jailed"
    if get_player_duel(db_session, game_id, target_id, year, day) is not None:
        return "target_busy"
    return None


def create_duel(
    db_session,
    game_id: int,
    challenger_id: int,
    target_id: int,
    stake: int,
    current_date: date,
    *,
    expected_quote: Optional[Tuple[int, ...]] = None,
) -> Tuple[bool, str, Optional[CoinDuel]]:
    """
    Создать дуэль: ставки списываются сразу, разборка — на розыгрыше дня цели.

    Если у цели не хватает койнов в кошельке, недостача записывается в target_deposit_part:
    деньги не двигаются, но вклад цели арестован (его нельзя снять и он не выплачивается)
    до разборки.

    Returns:
        (success, reason, duel). Коды ошибок: feature_disabled, not_registered,
        police_on_duty, police_called, already_challenged, already_in_duel, target_busy, target_not_richer,
        invalid_stake, insufficient_funds, credit_overdue, jailed, target_jailed, officer, stale_quote.
    """
    config = get_config_by_game_id(db_session, game_id)
    c = config.constants
    if not c.duel_enabled:
        return False, "feature_disabled", None

    # Сериализуем дуэли и вызовы ментов одного чата.
    db_session.exec(select(Game).where(Game.id == game_id).with_for_update()).first()

    if not _is_active_player(db_session, game_id, challenger_id):
        return False, "not_registered", None
    block = get_challenger_block(db_session, game_id, challenger_id)
    if block is not None:
        return False, block, None
    if not _is_active_player(db_session, game_id, target_id):
        return False, "target_not_richer", None

    fight_year, fight_day = get_duel_target_day(db_session, game_id, current_date, c.duel_same_day)
    police_call = get_police_call(db_session, game_id, fight_year, fight_day)
    if police_call is not None:
        return False, ("police_called" if police_call.outcome == POLICE_OUTCOME_IGNORED else "police_on_duty"), None
    if get_challenger_duel_today(db_session, game_id, challenger_id, current_date) is not None:
        return False, "already_challenged", None
    if get_player_duel(db_session, game_id, challenger_id, fight_year, fight_day) is not None:
        return False, "already_in_duel", None
    target_block = get_target_block(db_session, game_id, target_id, fight_year, fight_day)
    if target_block is not None:
        return False, target_block, None

    created_year = current_date.year
    wealths = get_duel_wealths(db_session, game_id, [challenger_id, target_id], challenger_id)
    challenger_wealth = wealths.get(challenger_id, 0)
    target_wealth = wealths.get(target_id, 0)
    if challenger_id == target_id or target_wealth <= challenger_wealth:
        return False, "target_not_richer", None

    # Ставка вызывающего берётся только из кошелька, вклад в ней не участвует.
    challenger_wallet = get_balances(db_session, game_id, [challenger_id]).get(challenger_id, 0)
    if stake < c.transfer_min_amount or stake > c.duel_max_stake:
        return False, "invalid_stake", None
    if stake > challenger_wallet or not can_afford(db_session, game_id, challenger_id, stake):
        return False, "insufficient_funds", None

    # Ставка цели: сначала кошелёк, недостача арестовывает вклад до разборки.
    target_wallet, target_deposit, deposit_available = get_target_capacity(
        db_session, game_id, target_id, current_date
    )
    k10 = calc_leverage(challenger_wealth, target_wealth, c.duel_max_leverage)
    target_stake = calc_target_stake(stake, k10, target_wallet + deposit_available)
    if expected_quote is not None and expected_quote != (target_stake, fight_year, fight_day):
        return False, "stale_quote", None
    if target_stake <= 0:
        return False, "insufficient_funds", None
    wallet_part = min(target_stake, target_wallet)
    deposit_part = target_stake - wallet_part

    spend_coins(db_session, game_id, challenger_id, stake, created_year, "duel_stake", auto_commit=False)
    if wallet_part > 0:
        spend_coins(db_session, game_id, target_id, wallet_part, created_year, "duel_stake", auto_commit=False)
    duel = CoinDuel(
        game_id=game_id,
        challenger_id=challenger_id,
        target_id=target_id,
        created_year=created_year,
        created_day=_day_of_year(current_date),
        year=fight_year,
        day=fight_day,
        challenger_stake=stake,
        target_stake=target_stake,
        target_deposit_id=target_deposit.id if deposit_part > 0 else None,
        target_deposit_part=deposit_part,
        status=DUEL_STATUS_PENDING,
    )
    db_session.add(duel)
    db_session.commit()
    db_session.refresh(duel)
    logger.info(
        "Duel created: game=%s challenger=%s target=%s stakes=%s/%s fight=%s-%s",
        game_id, challenger_id, target_id, stake, target_stake, fight_year, fight_day,
    )
    return True, "success", duel


def roll_die() -> int:
    return secrets.randbelow(6) + 1


def calc_duel_settlement(duel: CoinDuel, winner_id: int, collected: int) -> Tuple[int, int, int]:
    """
    Расчёт выплаты дуэли: (own, winnings, fee).

    own — собственная ставка победителя (возвращается целиком), winnings — то, что реально
    пришло от проигравшего, fee — комиссия с выигрыша (не больше самого выигрыша, 0 при нулевом).
    Победителю достаётся own + winnings - fee.
    """
    deposit_part = duel.target_deposit_part or 0
    if winner_id == duel.challenger_id:
        own = duel.challenger_stake
        winnings = duel.target_stake - deposit_part + collected
    else:
        own = duel.target_stake - deposit_part
        winnings = duel.challenger_stake
    fee = min(calculate_commission_amount(winnings), winnings) if winnings > 0 else 0
    return own, winnings, fee


def resolve_duels_for_day(db_session, game_id: int, year: int, day: int, pay_year: int) -> List[CoinDuel]:
    """
    Вернуть ставки за дуэли с арестованными, остальные разыграть. Коммитит розыгрыш.

    Победитель забирает свою ставку и выигрыш за вычетом комиссии с выигрыша, комиссия уходит в банк чата.
    Блокирует строку Game, как create_duel и call_police, чтобы менты или новая
    дуэль не пересеклись с розыгрышем (двойная выплата).
    """
    db_session.exec(select(Game).where(Game.id == game_id).with_for_update()).first()
    duels = get_pending_duels(db_session, game_id, year, day)
    if not duels:
        return []

    # Под той же блокировкой, что и залог. Сроки заканчиваются только после разборок.
    jailed = jail_service.get_jailed_user_ids(db_session, game_id)
    now = datetime.utcnow()
    cancelled, fights = [], []
    for duel in duels:
        if duel.challenger_id in jailed or duel.target_id in jailed:
            cancelled.append(duel)
        else:
            fights.append(duel)
    _refund_duels(db_session, cancelled, now)
    if not fights:
        return duels

    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    for duel in fights:
        challenger_roll, target_roll = roll_die(), roll_die()
        ties = 0
        while challenger_roll == target_roll:
            ties += 1
            challenger_roll, target_roll = roll_die(), roll_die()

        winner_id = duel.challenger_id if challenger_roll > target_roll else duel.target_id
        # Часть ставки цели с вклада в банк дуэли не вносилась: она уйдёт в него, только если
        # цель проиграла (коллекторы закрывают вклад). Если цель выиграла, арест просто снимается.
        deposit_part = duel.target_deposit_part or 0
        collected = 0
        if deposit_part > 0 and winner_id == duel.challenger_id and duel.target_deposit_id is not None:
            deposit = db_session.get(CoinDeposit, duel.target_deposit_id)
            if deposit is not None and deposit.status == DEPOSIT_STATUS_OPEN:
                collected = collect_deposit_part(db_session, deposit, deposit_part, pay_year, now)
        own, winnings, fee = calc_duel_settlement(duel, winner_id, collected)
        payout = own + winnings - fee
        if payout > 0:
            add_coins(db_session, game_id, winner_id, payout, pay_year, "duel_win", auto_commit=False)

        duel.challenger_roll = challenger_roll
        duel.target_roll = target_roll
        duel.tie_count = ties
        duel.winner_id = winner_id
        duel.commission = fee
        duel.status = DUEL_STATUS_RESOLVED
        duel.resolved_at = now
        db_session.add(duel)
        bank.balance += fee
        logger.info(
            "Duel %s resolved: rolls %s:%s ties=%s winner=%s winnings=%s fee=%s",
            duel.id, challenger_roll, target_roll, ties, winner_id, winnings, fee,
        )

    bank.updated_at = now
    db_session.add(bank)
    return duels


def _user_name(user: Optional[TGUser]) -> str:
    return html_escape(user.full_username()) if user is not None else "?"


def format_duel_result_html(duel: CoinDuel, challenger: TGUser, target: TGUser) -> str:
    """Итог дуэли на розыгрыше. Отменённые ранее ментами сюда не попадают."""
    challenger_name = _user_name(challenger)
    target_name = _user_name(target)
    if duel.status == DUEL_STATUS_CANCELLED:
        return DUEL_JAIL_REFUND_LINE.format(challenger=challenger_name, target=target_name)
    if duel.winner_id == duel.challenger_id:
        winner_name, loser_name = challenger_name, target_name
        winner_roll, loser_roll = duel.challenger_roll, duel.target_roll
    else:
        winner_name, loser_name = target_name, challenger_name
        winner_roll, loser_roll = duel.target_roll, duel.challenger_roll
    deposit_part = duel.target_deposit_part or 0
    target_won = duel.winner_id == duel.target_id
    text = DUEL_RESULT_LINE.format(
        winner=winner_name,
        winner_roll=winner_roll,
        loser=loser_name,
        loser_roll=loser_roll,
        # Если цель выиграла, арестованная часть в банк дуэли не входила
        # Сумма на руки победителю (с допущением collected == deposit_part)
        pot=duel.challenger_stake + duel.target_stake - (deposit_part if target_won else 0) - duel.commission,
        fee=duel.commission,
    )
    if duel.tie_count:
        text = f"{DUEL_TIE_LINE}\n{text}"
    if deposit_part > 0 and not target_won:
        text += "\n" + DEPOSIT_COLLECTED_LINE.format(target=target_name, part=deposit_part)
    return text


def format_duels_block(db_session, duels: List[CoinDuel]) -> str:
    """Все результаты дуэлей одним блоком (пустая строка, если дуэлей нет)."""
    if not duels:
        return ""
    lines = [DUEL_RESULT_HEADER]
    for duel in duels:
        challenger = db_session.get(TGUser, duel.challenger_id)
        target = db_session.get(TGUser, duel.target_id)
        lines.append(format_duel_result_html(duel, challenger, target))
    return "\n".join(lines)


def get_police_cooldown_end(
    db_session, game_id: int, caller_id: int, cooldown_days: int, caught_mult: int = 1
) -> Optional[date]:
    """
    Дата, с которой игрок снова может вызвать ментов (None - кулдауна не было).

    После исхода caught кулдаун умножается на caught_mult.
    """
    last_call = db_session.exec(
        select(PoliceCall).where(
            PoliceCall.game_id == game_id,
            PoliceCall.caller_id == caller_id,
        ).order_by(PoliceCall.call_date.desc())
    ).first()
    if last_call is None:
        return None
    days = cooldown_days * caught_mult if last_call.outcome == POLICE_OUTCOME_CAUGHT else cooldown_days
    return last_call.call_date + timedelta(days=days)


def _refund_duels(db_session, duels: List[CoinDuel], now: datetime) -> None:
    """Отменить дуэли и вернуть обе ставки без комиссии. Без коммита."""
    for duel in duels:
        add_coins(
            db_session, duel.game_id, duel.challenger_id, duel.challenger_stake,
            duel.created_year, "duel_refund", auto_commit=False,
        )
        # Часть ставки цели с вклада не списывалась: возвращать нечего, арест снимается отменой.
        target_refund = duel.target_stake - (duel.target_deposit_part or 0)
        if target_refund > 0:
            add_coins(
                db_session, duel.game_id, duel.target_id, target_refund,
                duel.created_year, "duel_refund", auto_commit=False,
            )
        duel.status = DUEL_STATUS_CANCELLED
        duel.resolved_at = now
        db_session.add(duel)


def _split_police_burned(
    db_session, duels: List[CoinDuel], caller_id: int, burned: int, pay_year: int
) -> List[Tuple[int, int]]:
    """
    caught: раздать сгоревшую часть цены вызова дуэлянтам (кроме звонившего) поровну,
    остаток по одной монете первым по порядку дуэлей. Нулевые доли пропускаются. Без коммита.
    """
    recipients: List[int] = []
    for duel in duels:
        for user_id in (duel.challenger_id, duel.target_id):
            if user_id != caller_id and user_id not in recipients:
                recipients.append(user_id)
    if not recipients or burned <= 0:
        return []
    base, rem = divmod(burned, len(recipients))
    shares: List[Tuple[int, int]] = []
    for index, user_id in enumerate(recipients):
        amount = base + (1 if index < rem else 0)
        if amount <= 0:
            continue
        add_coins(db_session, duels[0].game_id, user_id, amount, pay_year, "police_share", auto_commit=False)
        shares.append((user_id, amount))
    return shares


def _confiscate_duels(
    db_session, game_id: int, duels: List[CoinDuel], pay_year: int, now: datetime
) -> List[Tuple[int, int, bool]]:
    """
    shakedown: все ставки дуэлей уходят в банк чата, дуэли отменяются. Арестованная часть
    вклада цели изымается (вклад закрывается досрочно). Без коммита.
    Возвращает [(user_id, сколько изъято, вклад закрыт)] по одному элементу на участника.
    """
    if not duels:
        return []
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    seized: Dict[int, List] = {}

    def _note(user_id: int, amount: int, deposit_closed: bool = False) -> None:
        entry = seized.setdefault(user_id, [0, False])
        entry[0] += amount
        entry[1] = entry[1] or deposit_closed

    for duel in duels:
        deposit_part = duel.target_deposit_part or 0
        wallet_part = duel.target_stake - deposit_part
        bank.balance += duel.challenger_stake + wallet_part
        _note(duel.challenger_id, duel.challenger_stake)
        _note(duel.target_id, wallet_part)
        if deposit_part > 0 and duel.target_deposit_id is not None:
            deposit = db_session.get(CoinDeposit, duel.target_deposit_id)
            if deposit is not None and deposit.status == DEPOSIT_STATUS_OPEN:
                collected = collect_deposit_part(db_session, deposit, deposit_part, pay_year, now)
                bank.balance += collected
                _note(duel.target_id, collected, deposit_closed=True)
        duel.status = DUEL_STATUS_CANCELLED
        duel.resolved_at = now
        db_session.add(duel)
    bank.updated_at = now
    db_session.add(bank)
    return [
        (user_id, amount, closed) for user_id, (amount, closed) in seized.items() if amount > 0 or closed
    ]


def format_police_announcement_html(db_session, caller_name: str, result: PoliceResult) -> str:
    """Текст объявления о вызове ментов по исходу. caller_name - уже экранированное имя."""
    def _name(user_id: int) -> str:
        return _user_name(db_session.get(TGUser, user_id))

    if result.outcome == POLICE_OUTCOME_CAUGHT:
        days = format_days_ru(result.cooldown_days)
        if result.duels == 0:
            return POLICE_CAUGHT_ANNOUNCEMENT_EMPTY.format(caller=caller_name, days=days)
        if not result.shares:
            return POLICE_CAUGHT_ANNOUNCEMENT_NO_SHARES.format(caller=caller_name, days=days)
        shares = ", ".join(f"{_name(user_id)} +{amount}" for user_id, amount in result.shares)
        return POLICE_CAUGHT_ANNOUNCEMENT.format(
            caller=caller_name, amount=result.amount, shares=shares, days=days,
        )
    if result.outcome == POLICE_OUTCOME_IGNORED:
        template = POLICE_IGNORED_ANNOUNCEMENT if result.duels else POLICE_IGNORED_ANNOUNCEMENT_EMPTY
        return template.format(caller=caller_name)
    if result.outcome == POLICE_OUTCOME_SHAKEDOWN:
        if result.duels == 0:
            return POLICE_SHAKEDOWN_ANNOUNCEMENT_EMPTY.format(caller=caller_name)
        seizures = ", ".join(
            f"{_name(user_id)} -{amount}" + (POLICE_DEPOSIT_CLOSED_SUFFIX if closed else "")
            for user_id, amount, closed in result.seizures
        )
        return POLICE_SHAKEDOWN_ANNOUNCEMENT.format(caller=caller_name, seizures=seizures)
    return POLICE_ANNOUNCEMENT.format(caller=caller_name)


def call_police(
    db_session,
    game_id: int,
    caller_id: int,
    current_date: date,
    *,
    expected_quote: Optional[Tuple[int, ...]] = None,
) -> Tuple[bool, str, Optional[PoliceResult], Optional[UserAchievement]]:
    """
    Вызвать ментов. Исход выбирается случайно по весам police_weight_*:
    normal - дуэли отменены, ставки возвращены; caught - то же, плюс сгоревшая часть цены
    раздаётся дуэлянтам и кулдаун звонившего умножается; ignored - дуэли в силе, цена сгорает;
    shakedown - дуэли отменены, все ставки уходят в банк.

    Returns:
        (success, reason, PoliceResult | None, achievement). Коды ошибок: feature_disabled,
        not_registered, already_called, cooldown:{YYYY-MM-DD}, insufficient_funds, stale_quote.
    """
    config = get_config_by_game_id(db_session, game_id)
    c = config.constants
    if not c.duel_enabled:
        return False, "feature_disabled", None, None
    db_session.exec(select(Game).where(Game.id == game_id).with_for_update()).first()
    if not _is_active_player(db_session, game_id, caller_id):
        return False, "not_registered", None, None

    fight_year, fight_day = get_duel_target_day(db_session, game_id, current_date, c.duel_same_day)
    if expected_quote is not None and expected_quote != (c.police_price, fight_year, fight_day):
        return False, "stale_quote", None, None
    if get_police_call(db_session, game_id, fight_year, fight_day) is not None:
        return False, "already_called", None, None

    cooldown_end = get_police_cooldown_end(
        db_session, game_id, caller_id, c.police_cooldown_days, c.police_caught_cooldown_mult
    )
    if cooldown_end is not None and current_date < cooldown_end:
        return False, f"cooldown:{cooldown_end.isoformat()}", None, None

    success, reason, commission = process_purchase(
        db_session, game_id, caller_id, c.police_price, current_date.year, "police"
    )
    if not success:
        return False, reason, None, None
    # Комиссия уже ушла в банк внутри process_purchase; сгорает остальное.
    burned = max(c.police_price - commission, 0)

    outcome = choose_police_outcome(c)
    duels = get_pending_duels(db_session, game_id, fight_year, fight_day)
    now = datetime.utcnow()
    result = PoliceResult(outcome=outcome)

    if outcome == POLICE_OUTCOME_IGNORED:
        cancelled = 0
    elif outcome == POLICE_OUTCOME_SHAKEDOWN:
        result.seizures = _confiscate_duels(db_session, game_id, duels, current_date.year, now)
        cancelled = len(duels)
    else:
        _refund_duels(db_session, duels, now)
        cancelled = len(duels)
        if outcome == POLICE_OUTCOME_CAUGHT:
            result.shares = _split_police_burned(db_session, duels, caller_id, burned, current_date.year)
            result.amount = sum(amount for _, amount in result.shares)
            result.cooldown_days = c.police_cooldown_days * c.police_caught_cooldown_mult
    result.duels = cancelled

    db_session.add(PoliceCall(
        game_id=game_id,
        caller_id=caller_id,
        year=fight_year,
        day=fight_day,
        call_date=current_date,
        price=c.police_price,
        refunded_duels=cancelled,
        outcome=outcome,
    ))

    achievement = None
    if c.achievements_enabled:
        from bot.handlers.game.achievement_service import award_achievement, has_achievement
        if not has_achievement(db_session, game_id, caller_id, POLICE_ACHIEVEMENT_CODE):
            achievement = award_achievement(
                db_session, game_id, caller_id, POLICE_ACHIEVEMENT_CODE, current_date.year
            )

    db_session.commit()
    logger.info(
        "Police called: game=%s caller=%s fight=%s-%s outcome=%s duels=%s",
        game_id, caller_id, fight_year, fight_day, outcome, cancelled,
    )
    return True, "success", result, achievement
