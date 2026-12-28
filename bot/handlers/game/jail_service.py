"""
Участковый и тюрьма.

Раз в неделю участковым становится самый активный игрок чата. Между основными розыгрышами
он может посадить одного зачинщика дуэли или должника с просрочкой. До конца ближайшего розыгрыша
закрыты покупки, казино и дуэли. 31 декабря арест не исключает игрока из розыгрыша дня.
За арестованного по дуэли другой игрок может внести залог.

Админ чата может посадить до нескольких игроков разом (админский арест), не чаще раза за
jail_admin_cooldown_days; лимит участкового это не расходует.

Флаг jail_enabled: выключенный сразу освобождает всех (проверка при действии).
Все изменения - под блокировкой строки Game. Даты - по МСК, время - UTC naive.
"""
import logging
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape as html_escape
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import or_
from sqlmodel import select

from bot.app.models import (
    CREDIT_STATUS_OPEN,
    JAIL_REASON_ADMIN,
    JAIL_REASON_CREDIT,
    JAIL_REASON_DUEL,
    CoinCredit,
    CoinDuel,
    GamePlayer,
    GameResult,
    GiveCoinsClick,
    JailSentence,
    OfficerTerm,
    PidorCoinTransaction,
    RouletteBet,
    RouletteTable,
    TGUser,
)
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.config import get_config_by_game_id
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ, as_utc, day_to_date, latest_draw, lock_game
from bot.handlers.game.shop_service import get_days_in_year, spend_coins
from bot.handlers.game.text_static import (
    JAIL_BLOCK_HEADER,
    JAIL_LINE_OFFICER_NEW,
    JAIL_LINE_OFFICER_REMOVED,
    JAIL_LINE_SERVED,
)
from bot.handlers.game.transfer_service import get_or_create_chat_bank

logger = logging.getLogger(__name__)

ACTIVITY_WINDOW_DAYS = 7
DUEL_STATUS_PENDING = "pending"

LAUNCH_REASONS = ("command_execution", "self_pidor_win")
PURCHASE_REASONS = ("coin_rain", "custom_victory_phrase", "telegram_title", "police", "reroll")
PURCHASE_PREFIXES = ("shop_", "toast_to_")

END_WEEK = "week"
END_REMOVED = "removed"


@dataclass
class Candidate:
    user_id: int
    reason: str
    cause_id: int  # ID дуэли или кредита
    opponent_id: Optional[int] = None
    fight_date: Optional[date] = None


@dataclass
class Rotation:
    """Что произошло с постом участкового на розыгрыше."""
    officer_id: Optional[int] = None  # Новый участковый
    removed_id: Optional[int] = None  # Снят досрочно


def _constants(db_session, game_id: int):
    return get_config_by_game_id(db_session, game_id).constants


def _link(db_session, game_id: int, user_id: int) -> Optional[GamePlayer]:
    return db_session.exec(
        select(GamePlayer).where(GamePlayer.game_id == game_id, GamePlayer.user_id == user_id)
    ).first()


def _is_active_player(db_session, game_id: int, user_id: int) -> bool:
    link = _link(db_session, game_id, user_id)
    return link is not None and link.is_active


def _is_overdue(db_session, game_id: int, user_id: int) -> bool:
    from bot.handlers.game import credit_service
    return credit_service.get_credit_block(db_session, game_id, user_id) == "overdue"


def _open_sentences(db_session, game_id: int) -> List[JailSentence]:
    return db_session.exec(
        select(JailSentence).where(
            JailSentence.game_id == game_id,
            JailSentence.released_at.is_(None),
        ).order_by(JailSentence.id)
    ).all()


def _release(db_session, sentence: JailSentence, reason: str, now_utc: datetime) -> None:
    sentence.released_at = now_utc
    sentence.release_reason = reason
    db_session.add(sentence)


# ─── Сроки ───────────────────────────────────────────────────────────────────

def get_active_sentence(
    db_session, game_id: int, user_id: int, now_utc: Optional[datetime] = None
) -> Optional[JailSentence]:
    """Действующий срок игрока. При выключенном флаге никто не сидит."""
    if not _constants(db_session, game_id).jail_enabled:
        return None
    return db_session.exec(
        select(JailSentence).where(
            JailSentence.game_id == game_id,
            JailSentence.user_id == user_id,
            JailSentence.released_at.is_(None),
            JailSentence.expires_at > (now_utc or datetime.utcnow()),
        )
    ).first()


def get_active_sentences(
    db_session, game_id: int, now_utc: Optional[datetime] = None
) -> List[JailSentence]:
    if not _constants(db_session, game_id).jail_enabled:
        return []
    now_utc = now_utc or datetime.utcnow()
    return [s for s in _open_sentences(db_session, game_id) if s.expires_at > now_utc]


def get_jailed_user_ids(db_session, game_id: int, now_utc: Optional[datetime] = None) -> Set[int]:
    """Все, кто сейчас сидит, независимо от допуска к розыгрышу дня."""
    return {s.user_id for s in get_active_sentences(db_session, game_id, now_utc)}


def _is_december_31(year: int, day: int) -> bool:
    return day == get_days_in_year(year)


def split_draw_players(
    db_session, game_id: int, players: List[TGUser], now_utc: Optional[datetime] = None
) -> Tuple[List[TGUser], Set[int]]:
    """
    Вернуть участников розыгрыша и идентификаторы тех, чей срок закончится.
    Все активные игроки участвуют 31 декабря либо когда все сидят.
    """
    now_utc = now_utc or datetime.utcnow()
    jailed = get_jailed_user_ids(db_session, game_id, now_utc)
    jailed_ids = {player.id for player in players if player.id in jailed}
    today = _msk_date(now_utc)
    if _is_december_31(today.year, today.timetuple().tm_yday):
        return list(players), jailed_ids
    free = [player for player in players if player.id not in jailed_ids]
    return (free or list(players)), jailed_ids


def finish_draw(
    db_session,
    game_id: int,
    jailed_ids: Set[int],
    year: int,
    day: int,
    now_utc: Optional[datetime] = None,
) -> List[int]:
    """
    Закрыть сроки тех, кто сидел в начале розыгрыша. Без коммита.
    Посаженный позже (во время пауз розыгрыша) досиживает до следующего.

    Returns:
        user_id вышедших сейчас.
    """
    if not jailed_ids:
        return []
    lock_game(db_session, game_id)
    now_utc = now_utc or datetime.utcnow()
    sentences = db_session.exec(
        select(JailSentence).where(
            JailSentence.game_id == game_id,
            JailSentence.user_id.in_(list(jailed_ids)),
        ).order_by(JailSentence.id)
    ).all()
    latest = {sentence.user_id: sentence for sentence in sentences}
    served = []
    for sentence in latest.values():
        db_session.refresh(sentence)
        if not _is_december_31(year, day):
            sentence.skipped_year = year
            sentence.skipped_day = day
        if sentence.released_at is None:
            _release(db_session, sentence, "served", now_utc)
            served.append(sentence.user_id)
        db_session.add(sentence)
    return served


def get_reroll_excluded_ids(
    db_session, game_id: int, year: int, day: int, now_utc: Optional[datetime] = None
) -> Set[int]:
    """Кого не выбирать при перевыборе: сидящих и пропустивших этот розыгрыш."""
    if _is_december_31(year, day) or not _constants(db_session, game_id).jail_enabled:
        return set()
    skipped = db_session.exec(
        select(JailSentence.user_id).where(
            JailSentence.game_id == game_id,
            JailSentence.skipped_year == year,
            JailSentence.skipped_day == day,
        )
    ).all()
    return set(skipped) | get_jailed_user_ids(db_session, game_id, now_utc)


def next_draw_date(db_session, game_id: int, today: date) -> date:
    """Ближайшая возможная дата розыгрыша по Москве."""
    played = db_session.exec(
        select(GameResult.id).where(
            GameResult.game_id == game_id,
            GameResult.year == today.year,
            GameResult.day == today.timetuple().tm_yday,
        )
    ).first()
    return today + timedelta(days=1) if played is not None else today


def is_skipping_day(
    db_session, game_id: int, user_id: int, year: int, day: int, today: date
) -> bool:
    """Пропускает ли игрок из-за ареста розыгрыш, на который покупают эффект."""
    if _is_december_31(year, day) or get_active_sentence(db_session, game_id, user_id) is None:
        return False
    next_draw = next_draw_date(db_session, game_id, today)
    return (next_draw.year, next_draw.timetuple().tm_yday) == (year, day)


def get_jail_candidates(
    db_session, game_id: int, today: date, now_utc: Optional[datetime] = None
) -> List[Candidate]:
    """Доступные основания для посадки за дуэль или просроченный долг."""
    from bot.handlers.game.credit_service import get_debt_left

    c = _constants(db_session, game_id)
    if not c.jail_enabled:
        return []
    jailed = get_jailed_user_ids(db_session, game_id, now_utc)
    officer = get_officer(db_session, game_id, now_utc)
    if officer is not None:
        jailed.add(officer.user_id)

    def _fits(user_id: int) -> bool:
        return user_id not in jailed and _is_active_player(db_session, game_id, user_id)

    candidates = []
    today_key = (today.year, today.timetuple().tm_yday)
    duels = db_session.exec(
        select(CoinDuel).where(
            CoinDuel.game_id == game_id,
            CoinDuel.status == DUEL_STATUS_PENDING,
        ).order_by(CoinDuel.id)
    ).all()
    for duel in duels:
        if (duel.year, duel.day) < today_key or not _fits(duel.challenger_id):
            continue
        if db_session.exec(select(JailSentence).where(JailSentence.duel_id == duel.id)).first():
            continue
        candidates.append(Candidate(
            duel.challenger_id, JAIL_REASON_DUEL, duel.id,
            opponent_id=duel.target_id, fight_date=day_to_date(duel.year, duel.day).date(),
        ))

    credits = db_session.exec(
        select(CoinCredit).where(
            CoinCredit.game_id == game_id,
            CoinCredit.status == CREDIT_STATUS_OPEN,
            CoinCredit.overdue_since.is_not(None),
            CoinCredit.frozen_on.is_(None),
        ).order_by(CoinCredit.id)
    ).all()
    cooldown_start = today - timedelta(days=c.jail_debtor_cooldown_days)
    for credit in credits:
        if get_debt_left(credit) <= 0 or not _fits(credit.user_id):
            continue
        recent = db_session.exec(
            select(JailSentence).where(
                JailSentence.game_id == game_id,
                JailSentence.user_id == credit.user_id,
                JailSentence.reason == JAIL_REASON_CREDIT,
                JailSentence.jailed_on > cooldown_start,
            )
        ).first()
        if recent is None:
            candidates.append(Candidate(credit.user_id, JAIL_REASON_CREDIT, credit.id))
    return candidates


def available_officer_draw(db_session, game_id: int) -> Optional[GameResult]:
    """Последний основной розыгрыш, если его попытка посадки ещё свободна."""
    draw = latest_draw(db_session, game_id)
    if draw is None:
        return None
    # Старые записи и записи предыдущей версии при выкатке ещё не имеют ссылки.
    # Момент посадки и момент розыгрыша хранятся в UTC. Выход не возвращает попытку.
    used = db_session.exec(
        select(JailSentence.id).where(
            JailSentence.game_id == game_id,
            JailSentence.reason != JAIL_REASON_ADMIN,
            or_(
                JailSentence.officer_draw_id == draw.id,
                (JailSentence.officer_draw_id.is_(None)) & (JailSentence.created_at >= draw.created_at),
            ),
        ).limit(1)
    ).first()
    return draw if used is None else None


def _release_expired(db_session, game_id: int, now_utc: datetime) -> None:
    for stale in _open_sentences(db_session, game_id):
        if stale.expires_at <= now_utc:
            _release(db_session, stale, "expired", now_utc)
    db_session.flush()  # до вставки: уникальный индекс на действующий срок


def jail_player(
    db_session,
    game_id: int,
    officer_id: int,
    target_id: int,
    reason: str,
    today: date,
    now_utc: Optional[datetime] = None,
    *,
    expected_case: Optional[Tuple[int, ...]] = None,
) -> Tuple[bool, str, Optional[JailSentence]]:
    """
    Посадить игрока.

    Returns:
        (success, code, sentence). Коды: feature_disabled, not_officer, draw_limit,
        already_jailed, no_reason, stale_case.
    """
    c = _constants(db_session, game_id)
    if not c.jail_enabled:
        return False, "feature_disabled", None
    now_utc = now_utc or datetime.utcnow()
    lock_game(db_session, game_id)
    officer = get_officer(db_session, game_id, now_utc)
    if officer is None or officer.user_id != officer_id:
        return False, "not_officer", None
    draw = available_officer_draw(db_session, game_id)
    if draw is None:
        return False, "draw_limit", None
    if get_active_sentence(db_session, game_id, target_id, now_utc) is not None:
        return False, "already_jailed", None
    matches = [
        item for item in get_jail_candidates(db_session, game_id, today, now_utc)
        if item.user_id == target_id and item.reason == reason
    ]
    if expected_case is not None:
        matches = [item for item in matches if expected_case == (item.cause_id, draw.year, draw.day)]
        if not matches:
            return False, "stale_case", None
    if len(matches) != 1:
        return False, "no_reason", None
    candidate = matches[0]

    _release_expired(db_session, game_id, now_utc)
    sentence = JailSentence(
        game_id=game_id,
        user_id=target_id,
        officer_id=officer_id,
        reason=candidate.reason,
        officer_draw_id=draw.id,
        duel_id=candidate.cause_id if reason == JAIL_REASON_DUEL else None,
        credit_id=candidate.cause_id if reason == JAIL_REASON_CREDIT else None,
        jailed_on=today,
        created_at=now_utc,
        expires_at=now_utc + timedelta(hours=c.jail_max_hours),
    )
    db_session.add(sentence)
    db_session.commit()
    db_session.refresh(sentence)
    logger.info(
        "Jailed: game=%s user=%s officer=%s reason=%s", game_id, target_id, officer_id, reason,
    )
    return True, "success", sentence


# ─── Админский арест ─────────────────────────────────────────────────────────

def is_registered(db_session, game_id: int, user_id: int) -> bool:
    return _is_active_player(db_session, game_id, user_id)


def get_admin_arrest_next_date(db_session, game_id: int, today: date) -> Optional[date]:
    """С какой даты доступен следующий админский арест (None - уже доступен)."""
    cooldown = timedelta(days=_constants(db_session, game_id).jail_admin_cooldown_days)
    last = db_session.exec(
        select(JailSentence.jailed_on).where(
            JailSentence.game_id == game_id,
            JailSentence.reason == JAIL_REASON_ADMIN,
            JailSentence.jailed_on > today - cooldown,
        ).order_by(JailSentence.jailed_on.desc())
    ).first()
    return None if last is None else last + cooldown


def get_admin_targets(
    db_session, game_id: int, now_utc: Optional[datetime] = None
) -> List[TGUser]:
    """Кого можно посадить админским арестом: активные и не сидящие, по алфавиту."""
    jailed = get_jailed_user_ids(db_session, game_id, now_utc)
    players = db_session.exec(
        select(TGUser)
        .join(GamePlayer, GamePlayer.user_id == TGUser.id)
        .where(GamePlayer.game_id == game_id, GamePlayer.is_active == True)  # noqa: E712
    ).all()
    return sorted(
        (player for player in players if player.id not in jailed),
        key=lambda player: (player.full_username().lower(), player.id),
    )


def jail_by_admin(
    db_session,
    game_id: int,
    admin_id: int,
    target_ids: List[int],
    today: date,
    now_utc: Optional[datetime] = None,
) -> Tuple[bool, str, List[JailSentence]]:
    """
    Посадить пачку игроков по распоряжению админа чата. Права в Telegram проверяет вызывающий.

    Уже сидящие и вышедшие из игры пропускаются. Одна блокировка Game и один commit.

    Returns:
        (success, code, sentences). Коды: feature_disabled, not_registered, admin_cooldown,
        admin_empty, admin_too_many, admin_nobody.
    """
    c = _constants(db_session, game_id)
    if not c.jail_enabled:
        return False, "feature_disabled", []
    now_utc = now_utc or datetime.utcnow()
    lock_game(db_session, game_id)
    if not _is_active_player(db_session, game_id, admin_id):
        return False, "not_registered", []
    if get_admin_arrest_next_date(db_session, game_id, today) is not None:
        return False, "admin_cooldown", []
    target_ids = list(dict.fromkeys(target_ids))
    if not target_ids:
        return False, "admin_empty", []
    if len(target_ids) > c.jail_admin_max_targets:
        return False, "admin_too_many", []
    eligible = {player.id for player in get_admin_targets(db_session, game_id, now_utc)}
    target_ids = [user_id for user_id in target_ids if user_id in eligible]
    if not target_ids:
        return False, "admin_nobody", []

    _release_expired(db_session, game_id, now_utc)
    sentences = [
        JailSentence(
            game_id=game_id,
            user_id=user_id,
            officer_id=admin_id,
            reason=JAIL_REASON_ADMIN,
            jailed_on=today,
            created_at=now_utc,
            expires_at=now_utc + timedelta(hours=c.jail_max_hours),
        )
        for user_id in target_ids
    ]
    db_session.add_all(sentences)
    db_session.commit()
    for sentence in sentences:
        db_session.refresh(sentence)
    logger.info("Admin arrest: game=%s admin=%s users=%s", game_id, admin_id, target_ids)
    return True, "success", sentences


def pay_bail(
    db_session,
    game_id: int,
    sentence_id: int,
    payer_id: int,
    year: int,
    now_utc: Optional[datetime] = None,
) -> Tuple[bool, str, Optional[JailSentence]]:
    """
    Внести залог за другого игрока: койны уходят в банк чата, зек выходит сразу.

    Returns:
        (success, code, sentence). Коды: feature_disabled, released, self, not_bailable,
        not_registered, payer_jailed, payer_overdue, insufficient_funds.
    """
    c = _constants(db_session, game_id)
    if not c.jail_enabled:
        return False, "feature_disabled", None
    now_utc = now_utc or datetime.utcnow()
    lock_game(db_session, game_id)
    sentence = db_session.get(JailSentence, sentence_id)
    if sentence is None or sentence.game_id != game_id:
        return False, "released", None
    db_session.refresh(sentence)
    if sentence.released_at is not None or sentence.expires_at <= now_utc:
        return False, "released", sentence
    if sentence.user_id == payer_id:
        return False, "self", sentence
    if sentence.reason == JAIL_REASON_CREDIT:
        return False, "not_bailable", sentence
    if not _is_active_player(db_session, game_id, payer_id):
        return False, "not_registered", sentence
    if get_active_sentence(db_session, game_id, payer_id, now_utc) is not None:
        return False, "payer_jailed", sentence
    if _is_overdue(db_session, game_id, payer_id):
        return False, "payer_overdue", sentence
    price = c.jail_bail_price
    if get_balance(db_session, game_id, payer_id) < price:
        return False, "insufficient_funds", sentence

    spend_coins(db_session, game_id, payer_id, price, year, "jail_bail", auto_commit=False)
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    db_session.refresh(bank)
    bank.balance += price
    bank.updated_at = datetime.utcnow()
    db_session.add(bank)
    sentence.bail_payer_id = payer_id
    sentence.bail_amount = price
    _release(db_session, sentence, "bail", now_utc)
    db_session.commit()
    logger.info("Bail: game=%s sentence=%s payer=%s price=%s", game_id, sentence_id, payer_id, price)
    return True, "success", sentence


def release_on_repay(
    db_session, game_id: int, user_id: int, now_utc: Optional[datetime] = None
) -> None:
    """Должник погасил долг целиком - выходит сразу. Без коммита."""
    sentences = db_session.exec(
        select(JailSentence).where(
            JailSentence.game_id == game_id,
            JailSentence.user_id == user_id,
            JailSentence.reason == JAIL_REASON_CREDIT,
            JailSentence.released_at.is_(None),
        )
    ).all()
    for sentence in sentences:
        _release(db_session, sentence, "repaid", now_utc or datetime.utcnow())


# ─── Участковый ──────────────────────────────────────────────────────────────

def _open_term(db_session, game_id: int) -> Optional[OfficerTerm]:
    return db_session.exec(
        select(OfficerTerm).where(OfficerTerm.game_id == game_id, OfficerTerm.ended_at.is_(None))
    ).first()


def _can_serve(db_session, game_id: int, user_id: int, now_utc: Optional[datetime]) -> bool:
    return (
        _is_active_player(db_session, game_id, user_id)
        and not _is_overdue(db_session, game_id, user_id)
        and get_active_sentence(db_session, game_id, user_id, now_utc) is None
    )


def get_officer(
    db_session, game_id: int, now_utc: Optional[datetime] = None
) -> Optional[OfficerTerm]:
    """
    Действующий участковый. Вышел из игры, просрочил кредит или сел - полномочий нет сразу,
    замена назначается на ближайшем розыгрыше.
    """
    if not _constants(db_session, game_id).jail_enabled:
        return None
    term = _open_term(db_session, game_id)
    if term is None or not _can_serve(db_session, game_id, term.user_id, now_utc):
        return None
    return term


def _msk_date(value: datetime) -> date:
    return as_utc(value).astimezone(MOSCOW_TZ).date()


def _msk_midnight_utc(value: date) -> datetime:
    local = datetime(value.year, value.month, value.day, tzinfo=MOSCOW_TZ)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def calc_activity(db_session, game_id: int, today: date) -> Dict[int, Tuple[int, int]]:
    """
    Активность за 7 полных дней до today: {user_id: (очки, активных дней)}.
    Не больше одного очка за категорию в день: запуск, кнопка, покупка, вызов на дуэль, казино.
    """
    start = _msk_midnight_utc(today - timedelta(days=ACTIVITY_WINDOW_DAYS))
    end = _msk_midnight_utc(today)
    marks = set()

    def _collect(category: str, rows) -> None:
        for user_id, created_at in rows:
            marks.add((user_id, _msk_date(created_at), category))

    def _transactions(*conditions):
        return db_session.exec(
            select(PidorCoinTransaction.user_id, PidorCoinTransaction.created_at).where(
                PidorCoinTransaction.game_id == game_id,
                PidorCoinTransaction.created_at >= start,
                PidorCoinTransaction.created_at < end,
                *conditions,
            )
        ).all()

    _collect("launch", _transactions(PidorCoinTransaction.reason.in_(LAUNCH_REASONS)))
    _collect("purchase", _transactions(
        PidorCoinTransaction.amount < 0,
        or_(
            PidorCoinTransaction.reason.in_(PURCHASE_REASONS),
            *[
                PidorCoinTransaction.reason.startswith(prefix, autoescape=True)
                for prefix in PURCHASE_PREFIXES
            ],
        ),
    ))
    _collect("button", db_session.exec(
        select(GiveCoinsClick.user_id, GiveCoinsClick.created_at).where(
            GiveCoinsClick.game_id == game_id,
            GiveCoinsClick.created_at >= start,
            GiveCoinsClick.created_at < end,
        )
    ).all())
    _collect("duel", db_session.exec(
        select(CoinDuel.challenger_id, CoinDuel.created_at).where(
            CoinDuel.game_id == game_id,
            CoinDuel.created_at >= start,
            CoinDuel.created_at < end,
        )
    ).all())
    _collect("casino", db_session.exec(
        select(RouletteBet.user_id, RouletteBet.created_at)
        .join(RouletteTable, RouletteTable.id == RouletteBet.table_id)
        .where(
            RouletteTable.game_id == game_id,
            RouletteBet.created_at >= start,
            RouletteBet.created_at < end,
        )
    ).all())

    result = {}
    for user_id in {mark[0] for mark in marks}:
        own = [mark for mark in marks if mark[0] == user_id]
        result[user_id] = (len(own), len({mark[1] for mark in own}))
    return result


def rotate_officer(
    db_session,
    game_id: int,
    today: date,
    excluded_ids: Set[int] = frozenset(),
    now_utc: Optional[datetime] = None,
) -> Optional[Rotation]:
    """
    Назначить участкового на розыгрыше: на первом розыгрыше ISO-недели, при пустом посте и
    взамен потерявшего полномочия. Без коммита.

    excluded_ids - вышедшие на этом розыгрыше: сегодня участковыми не станут.
    """
    if not _constants(db_session, game_id).jail_enabled:
        return None
    lock_game(db_session, game_id)
    now_utc = now_utc or datetime.utcnow()
    week = today - timedelta(days=today.weekday())
    rotation = Rotation()

    term = _open_term(db_session, game_id)
    if term is not None:
        fit = _can_serve(db_session, game_id, term.user_id, now_utc)
        if fit and term.week_start == week:
            return None
        term.ended_at = now_utc
        term.end_reason = END_WEEK if fit else END_REMOVED
        if not fit:
            rotation.removed_id = term.user_id
        db_session.add(term)
        db_session.flush()  # до вставки: уникальный индекс на действующий срок

    terms = db_session.exec(
        select(OfficerTerm).where(OfficerTerm.game_id == game_id).order_by(OfficerTerm.id)
    ).all()
    banned = set(excluded_ids)
    # Два срока подряд нельзя: прошлой или этой недели
    if terms and terms[-1].week_start >= week - timedelta(days=7):
        banned.add(terms[-1].user_id)
    banned.update(
        t.user_id for t in terms
        if t.end_reason == END_REMOVED and t.ended_at is not None and _msk_date(t.ended_at) >= week
    )

    scores = {
        user_id: score
        for user_id, score in calc_activity(db_session, game_id, today).items()
        if user_id not in banned and _can_serve(db_session, game_id, user_id, now_utc)
    }
    if scores:
        best = max(scores.values())
        winner_id = random.choice(sorted(uid for uid, score in scores.items() if score == best))
        db_session.add(OfficerTerm(
            game_id=game_id, user_id=winner_id, week_start=week, score=best[0], started_at=now_utc,
        ))
        rotation.officer_id = winner_id
        logger.info("Officer appointed: game=%s user=%s score=%s", game_id, winner_id, best)
    if rotation.officer_id is None and rotation.removed_id is None:
        return None
    return rotation


def get_user_name(db_session, user_id: int) -> str:
    user = db_session.get(TGUser, user_id)
    return user.full_username() if user is not None else "?"


def format_jail_block(db_session, served_ids: List[int], rotation: Optional[Rotation]) -> str:
    """Блок «Участок» для сообщения /pidor (HTML; пусто, если писать нечего)."""
    def _name(user_id: int) -> str:
        return html_escape(get_user_name(db_session, user_id))

    lines = [JAIL_LINE_SERVED.format(user=_name(user_id)) for user_id in served_ids]
    if rotation is not None:
        if rotation.removed_id is not None:
            lines.append(JAIL_LINE_OFFICER_REMOVED.format(user=_name(rotation.removed_id)))
        if rotation.officer_id is not None:
            lines.append(JAIL_LINE_OFFICER_NEW.format(user=_name(rotation.officer_id)))
    if not lines:
        return ""
    return "\n".join([JAIL_BLOCK_HEADER] + lines)
