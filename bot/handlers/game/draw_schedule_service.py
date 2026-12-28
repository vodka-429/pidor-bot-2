"""Persistent opening times for daily draws; calendar days stay Moscow-based."""

import math
import random
from datetime import datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from sqlmodel import select

from bot.app.models import Game, GameResult

MOSCOW_TZ = ZoneInfo("Europe/Moscow")


def as_utc(value: datetime) -> datetime:
    """SQLite drops tzinfo on round-trip; stored naive values represent UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def day_to_date(year: int, day: int) -> datetime:
    """Преобразование номера дня в дату"""
    return datetime(year, 1, 1, tzinfo=MOSCOW_TZ) + timedelta(days=day - 1)


def lock_game(db_session, game_id: int) -> None:
    """Сериализуем действие с розыгрышем и остальными изменениями этого чата."""
    db_session.exec(select(Game.id).where(Game.id == game_id).with_for_update()).first()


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


def choose_next_draw_at(now: datetime) -> datetime:
    tomorrow = now.astimezone(MOSCOW_TZ).date() + timedelta(days=1)
    hour = random.randint(0, 18)
    return datetime.combine(tomorrow, time(hour), tzinfo=MOSCOW_TZ).astimezone(timezone.utc)


def format_next_draw(next_draw_at: datetime) -> str:
    local = as_utc(next_draw_at).astimezone(MOSCOW_TZ)
    return f"🕒 Следующий розыгрыш доступен {local:%d.%m.%Y} с {local:%H:%M} МСК."


def format_draw_locked(next_draw_at: datetime, now: datetime) -> str:
    minutes = math.ceil((as_utc(next_draw_at) - as_utc(now)).total_seconds() / 60)
    hours, minutes = divmod(max(0, minutes), 60)
    return f"Рано! {format_next_draw(next_draw_at)} Осталось {hours} ч {minutes} мин."
