"""Разовая акция «Корпоратив банка»: банк чата делит фонд случайными кусками между гостями."""
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from sqlalchemy import func
from sqlmodel import select

from bot.app.models import (
    BANK_PARTY_CHOICE_TABLE,
    BANK_PARTY_STATUS_OPEN,
    BANK_PARTY_STATUS_SETTLED,
    BankParty,
    BankPartyGuest,
    GamePlayer,
)
from bot.handlers.game.coin_service import add_coins
from bot.handlers.game.draw_schedule_service import lock_game
from bot.handlers.game.transfer_service import get_or_create_chat_bank

logger = logging.getLogger(__name__)

_random = secrets.SystemRandom()

# Танцующий падает в половине случаев, поэтому устоявшему положен двойной вес.
TABLE_WEIGHT = 2


@dataclass
class GuestShare:
    """Итог гостя. fell - танцевал на столе и упал (доля 0)."""
    user_id: int
    choice: str
    amount: int = 0
    fell: bool = False


@dataclass
class BankPartyResult:
    """Итог акции: доли по убыванию. returned - сколько вернулось в банк (никто не пришёл или все упали)."""
    party_id: int
    message_id: Optional[int]
    pot: int
    shares: List[GuestShare] = field(default_factory=list)
    returned: int = 0


def split_pot(pot: int, weights: List[int]) -> List[int]:
    """
    Разделить фонд случайными кусками, каждый не меньше 1 койна.

    Средний кусок примерно пропорционален весу, при равных весах шансы одинаковы.
    Если гостей больше, чем койнов, случайным гостям достаётся по 1, остальным 0.
    """
    count = len(weights)
    if count == 0:
        return []
    if pot < count:
        shares = [1] * pot + [0] * (count - pot)
        _random.shuffle(shares)
        return shares
    draws = [_random.expovariate(1) * weight for weight in weights]
    total = sum(draws)
    spare = pot - count
    exact = [draw * spare / total for draw in draws]
    shares = [1 + int(value) for value in exact]
    # Койны, потерянные на округлении, получают куски с наибольшим остатком.
    order = sorted(range(count), key=lambda i: exact[i] - int(exact[i]), reverse=True)
    for index in order[:pot - sum(shares)]:
        shares[index] += 1
    return shares


def dancer_falls() -> bool:
    return _random.random() < 0.5


def get_open_party(db_session, game_id: int) -> Optional[BankParty]:
    return db_session.exec(
        select(BankParty).where(
            BankParty.game_id == game_id, BankParty.status == BANK_PARTY_STATUS_OPEN,
        )
    ).first()


def count_guests(db_session, party_id: int) -> int:
    return db_session.exec(
        select(func.count(BankPartyGuest.id)).where(BankPartyGuest.party_id == party_id)
    ).one()


def open_party(db_session, game_id: int, opener_id: int, pot: int, minutes: int) -> Tuple[Optional[BankParty], str]:
    """
    Начать акцию. Фонд сразу вынимается из банка, чтобы его не заняли рулетка, вклады и кредиты.

    Returns:
        (акция, причина). Причины: "opened", "already_open" (вернулась текущая акция),
        "bank_empty" (в банке меньше фонда).
    """
    lock_game(db_session, game_id)
    party = get_open_party(db_session, game_id)
    if party is not None:
        db_session.commit()
        return party, "already_open"
    bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
    db_session.flush()
    db_session.refresh(bank)
    if pot <= 0 or bank.balance < pot:
        db_session.commit()
        return None, "bank_empty"
    bank.balance -= pot
    bank.updated_at = datetime.utcnow()
    party = BankParty(game_id=game_id, opener_id=opener_id, pot=pot, ends_at=datetime.utcnow() + timedelta(minutes=minutes))
    db_session.add(bank)
    db_session.add(party)
    db_session.commit()
    db_session.refresh(party)
    logger.info("Bank party %s opened: game=%s pot=%s", party.id, game_id, pot)
    return party, "opened"


def join_party(db_session, game_id: int, user_id: int, party_id: int, choice: str) -> Tuple[bool, str]:
    """Записать игрока с выбором wall или table. Причины отказа: closed, not_registered, already_joined."""
    lock_game(db_session, game_id)
    party = db_session.exec(
        select(BankParty)
        .where(BankParty.id == party_id, BankParty.game_id == game_id)
        .execution_options(populate_existing=True)
    ).first()
    reason = "joined"
    if party is None or party.status != BANK_PARTY_STATUS_OPEN or party.ends_at <= datetime.utcnow():
        reason = "closed"
    elif not db_session.exec(select(GamePlayer.is_active).where(
        GamePlayer.game_id == game_id, GamePlayer.user_id == user_id,
    )).first():
        reason = "not_registered"
    elif db_session.exec(select(BankPartyGuest.id).where(
        BankPartyGuest.party_id == party_id, BankPartyGuest.user_id == user_id,
    )).first() is not None:
        reason = "already_joined"
    else:
        db_session.add(BankPartyGuest(party_id=party_id, user_id=user_id, choice=choice))
    db_session.commit()
    return reason == "joined", reason


def settle_party(db_session, game_id: int, year: int) -> Optional[BankPartyResult]:
    """Разделить фонд, если время записи вышло (без коммита). None - делить нечего."""
    lock_game(db_session, game_id)
    party = get_open_party(db_session, game_id)
    if party is None or party.ends_at > datetime.utcnow():
        return None
    guests = db_session.exec(
        select(BankPartyGuest).where(BankPartyGuest.party_id == party.id).order_by(BankPartyGuest.id)
    ).all()
    party.status = BANK_PARTY_STATUS_SETTLED
    party.settled_at = datetime.utcnow()
    db_session.add(party)

    shares = [
        GuestShare(guest.user_id, guest.choice, fell=guest.choice == BANK_PARTY_CHOICE_TABLE and dancer_falls())
        for guest in guests
    ]
    standing = [share for share in shares if not share.fell]
    weights = [TABLE_WEIGHT if share.choice == BANK_PARTY_CHOICE_TABLE else 1 for share in standing]
    for share, amount in zip(standing, split_pot(party.pot, weights)):
        share.amount = amount
        if amount > 0:
            add_coins(db_session, game_id, share.user_id, amount, year, "bank_party", auto_commit=False)
    for guest, share in zip(guests, shares):
        guest.amount = share.amount
        db_session.add(guest)

    returned = 0 if standing else party.pot
    if returned:
        bank = get_or_create_chat_bank(db_session, game_id, auto_commit=False)
        bank.balance += returned
        bank.updated_at = datetime.utcnow()
        db_session.add(bank)

    shares.sort(key=lambda share: -share.amount)
    logger.info(
        "Bank party %s settled: game=%s pot=%s guests=%s returned=%s",
        party.id, game_id, party.pot, len(guests), returned,
    )
    return BankPartyResult(
        party_id=party.id, message_id=party.message_id, pot=party.pot, shares=shares, returned=returned,
    )
