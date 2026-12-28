"""Клавиатура под сообщением с результатом розыгрыша.

Клавиатура всегда строится из «живых» кнопок: кнопка включена в чате,
доступна по состоянию дня и её время жизни (TTL) ещё не вышло.
Новая кнопка = одна запись ResultButtonSpec в RESULT_BUTTONS.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, List, Optional, Sequence

from sqlalchemy.orm import object_session
from sqlmodel import Session, select
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.app.models import GameResult
from bot.handlers.game.config import GameConstants
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ, as_utc, latest_draw, lock_game
from bot.handlers.game.reroll_service import is_reroll_day
from bot.handlers.game.roulette_service import can_open_table, roulette_deadline
from bot.handlers.game.text_static import (
    FINAL_VOTING_OPEN_BUTTON, GIVE_COINS_BUTTON_TEXT, ROULETTE_OPEN_BUTTON, get_reroll_messages,
)
from bot.handlers.game.voting_helpers import FinalBallot, prepare_final_ballot

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultButtonSpec:
    """Описание одной кнопки под результатом розыгрыша."""
    kind: str
    is_enabled: Callable[[GameConstants], bool]
    ttl_minutes: Callable[[GameConstants], Optional[int]]
    is_available: Callable[[GameResult, GameConstants, datetime], bool]
    build: Callable[[GameResult, object], InlineKeyboardButton]
    row: int = 0  # Номер ряда клавиатуры; кнопки одного ряда идут в порядке RESULT_BUTTONS


REROLL_SPEC = ResultButtonSpec(
    kind="reroll",
    is_enabled=lambda constants: constants.reroll_enabled,
    ttl_minutes=lambda constants: constants.reroll_timeout_minutes,
    is_available=lambda result, constants, now: (
        result.reroll_available and is_reroll_day(result.year, result.day)
    ),
    build=lambda game_result, config: InlineKeyboardButton(
        get_reroll_messages(config)['button_text'],
        callback_data=f"reroll_{game_result.game_id}_{game_result.year}_{game_result.day}",
    ),
)

GIVE_COINS_SPEC = ResultButtonSpec(
    kind="givecoins",
    is_enabled=lambda constants: constants.give_coins_enabled,
    ttl_minutes=lambda constants: constants.reroll_timeout_minutes,
    is_available=lambda game_result, constants, now: True,
    build=lambda game_result, config: InlineKeyboardButton(
        GIVE_COINS_BUTTON_TEXT,
        callback_data=(
            f"givecoins_{game_result.game_id}_{game_result.year}_"
            f"{game_result.day}_{game_result.winner_id}"
        ),
    ),
)


def _roulette_open_available(game_result: GameResult, constants: GameConstants, now: datetime) -> bool:
    """Кнопка и /roulette проверяют один и тот же розыгрыш и лимиты."""
    session = object_session(game_result)
    if session is None:
        # У отсоединённого результата нет доступа к столам. Обработчик проверит их при нажатии.
        return True
    available, _, _ = can_open_table(
        session, game_result.game_id, now.astimezone(MOSCOW_TZ).date(), constants, now,
        expected_draw=(game_result.year, game_result.day),
    )
    return available


ROULETTE_OPEN_SPEC = ResultButtonSpec(
    kind="roulette",
    is_enabled=lambda constants: constants.roulette_enabled,
    ttl_minutes=lambda constants: constants.roulette_open_window_minutes,
    is_available=_roulette_open_available,
    build=lambda game_result, config: InlineKeyboardButton(
        ROULETTE_OPEN_BUTTON,
        callback_data=f"rlopen_{game_result.game_id}_{game_result.year}_{game_result.day}",
    ),
    row=1,
)


def is_final_voting_draw(game_result: GameResult, now: datetime) -> bool:
    """Кнопка запуска относится только к сегодняшнему результату 29 декабря по Москве."""
    local = as_utc(now).astimezone(MOSCOW_TZ)
    return (local.month, local.day) == (12, 29) and (
        game_result.year, game_result.day
    ) == (local.year, local.timetuple().tm_yday)


def _final_voting_available(game_result: GameResult, constants: GameConstants, now: datetime) -> bool:
    if not is_final_voting_draw(game_result, now):
        return False
    session = object_session(game_result)
    return session is not None and isinstance(
        prepare_final_ballot(session, game_result.game, now.astimezone(MOSCOW_TZ), constants), FinalBallot,
    )


FINAL_VOTING_SPEC = ResultButtonSpec(
    kind="final_voting",
    is_enabled=lambda constants: True,
    ttl_minutes=lambda constants: None,
    is_available=_final_voting_available,
    build=lambda game_result, config: InlineKeyboardButton(
        FINAL_VOTING_OPEN_BUTTON,
        callback_data=f"finalopen_{game_result.game_id}_{game_result.year}_{game_result.day}",
    ),
    row=2,
)

# Порядок кнопок внутри ряда.
RESULT_BUTTONS = (REROLL_SPEC, GIVE_COINS_SPEC, ROULETTE_OPEN_SPEC, FINAL_VOTING_SPEC)


def _expires_at(
    spec: ResultButtonSpec, constants: GameConstants, sent_at: datetime, game_result: Optional[GameResult],
) -> Optional[datetime]:
    if spec is ROULETTE_OPEN_SPEC:
        draw_at = game_result.created_at if game_result is not None else None
        return roulette_deadline(constants, draw_at or sent_at)
    if game_result is not None and game_result.result_sent_at is not None:
        sent_at = game_result.result_sent_at
    minutes = spec.ttl_minutes(constants)
    return None if minutes is None else as_utc(sent_at) + timedelta(minutes=minutes)


def get_live_rows(
    game_result: GameResult,
    config,
    sent_at: datetime,
    now: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
) -> List[List[InlineKeyboardButton]]:
    """Живые кнопки, сгруппированные по рядам (пустые ряды опускаются).

    sent_at и now могут быть в любых часовых поясах; naive считаются UTC.
    """
    constants = config.constants
    now_utc = as_utc(now)
    rows = {}
    for spec in specs:
        if not spec.is_enabled(constants):
            continue
        deadline = _expires_at(spec, constants, sent_at, game_result)
        if (deadline is None or now_utc < deadline) and spec.is_available(game_result, constants, now_utc):
            rows.setdefault(spec.row, []).append(spec.build(game_result, config))
    return [rows[index] for index in sorted(rows)]


def get_live_buttons(
    game_result: GameResult,
    config,
    sent_at: datetime,
    now: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
) -> List[InlineKeyboardButton]:
    """Все живые кнопки одним списком (по порядку рядов)."""
    return [
        button
        for row in get_live_rows(game_result, config, sent_at, now, specs)
        for button in row
    ]


def build_result_keyboard(
    game_result: GameResult,
    config,
    sent_at: datetime,
    now: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
) -> Optional[InlineKeyboardMarkup]:
    """Клавиатура из живых кнопок (ряды по spec.row) или None, если живых нет."""
    rows = get_live_rows(game_result, config, sent_at, now, specs)
    return InlineKeyboardMarkup(rows) if rows else None


def get_expiry_times(
    config,
    sent_at: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
    *,
    game_result: Optional[GameResult] = None,
) -> List[datetime]:
    """Таймеры только для кнопок с ограничением по времени (UTC)."""
    constants = config.constants
    times = set()
    for spec in specs:
        if spec.is_enabled(constants):
            deadline = _expires_at(spec, constants, sent_at, game_result)
            if deadline is not None:
                times.add(deadline)
    return sorted(times)


def load_game_result(db_session, game_id: int, year: int, day: int) -> Optional[GameResult]:
    return db_session.exec(
        select(GameResult).where(
            GameResult.game_id == game_id,
            GameResult.year == year,
            GameResult.day == day,
        )
    ).first()


async def safe_edit_reply_markup(edit, reply_markup, **kwargs) -> bool:
    """Вызвать edit(reply_markup=..., **kwargs), проглотив ошибки Telegram.

    Сообщение могло быть удалено или разметка уже такая же.
    """
    try:
        await edit(reply_markup=reply_markup, **kwargs)
        return True
    except Exception as e:
        logger.debug(f"Could not edit result keyboard: {e}")
        return False


def publication_time(result: GameResult, message_date: Optional[datetime] = None) -> datetime:
    """Для старых результатов берём дату исходного сообщения, но не нового объявления."""
    if result.result_sent_at is not None:
        return result.result_sent_at
    if result.original_winner_id is None and isinstance(message_date, datetime):
        return message_date
    return result.created_at


async def require_current_action(
    query, context, config, spec: ResultButtonSpec, game_id: int, year: int, day: int, now: datetime,
) -> Optional[GameResult]:
    """Проверить короткую кнопку до любых начислений или списаний, в том числе после рестарта."""
    if game_id != context.game.id:
        await query.answer("Эта кнопка из другого чата.", show_alert=True)
        return None

    lock_game(context.db_session, game_id)
    result = latest_draw(context.db_session, game_id)
    if result is None or (result.year, result.day) != (year, day) or (
        result.reroll_message_id is not None and result.reroll_message_id != query.message.message_id
    ):
        await query.answer("Эта кнопка устарела. Открой последний результат.", show_alert=True)
        await safe_edit_reply_markup(query.edit_message_reply_markup, None)
        return None

    sent_at = publication_time(result, query.message.date)
    deadline = _expires_at(spec, config.constants, sent_at, result)
    if deadline is not None and as_utc(now) >= deadline:
        await query.answer("Время для этой кнопки вышло.", show_alert=True)
        keyboard = build_result_keyboard(result, config, sent_at, now)
        await safe_edit_reply_markup(query.edit_message_reply_markup, keyboard)
        return None
    return result


def _default_session_factory():
    from bot.app.db import engine
    return Session(engine)


async def refresh_result_keyboard_after(
    bot,
    chat_id: int,
    message_id: int,
    game_id: int,
    year: int,
    day: int,
    sent_at: datetime,
    delay_seconds: float,
    session_factory: Optional[Callable[[], Session]] = None,
):
    """Подождать и перерисовать клавиатуру под результатом по текущему состоянию.

    Таймер не сносит клавиатуру целиком: остаются кнопки, у которых TTL ещё не вышел.
    """
    await asyncio.sleep(delay_seconds)
    try:
        from bot.handlers.game.commands import current_datetime
        from bot.handlers.game.config import get_config

        factory = session_factory or _default_session_factory
        with factory() as session:
            game_result = load_game_result(session, game_id, year, day)
            if game_result is None:
                logger.warning(f"GameResult not found for game {game_id}, {year}-{day}")
                return
            # После перевыборов клавиатура могла переехать к новому объявлению.
            message_id = game_result.reroll_message_id or message_id
            config = get_config(chat_id)
            current = latest_draw(session, game_id)
            keyboard = None
            if current is not None and current.id == game_result.id:
                keyboard = build_result_keyboard(game_result, config, sent_at, current_datetime())

        await safe_edit_reply_markup(
            bot.edit_message_reply_markup, keyboard,
            chat_id=chat_id, message_id=message_id,
        )
        logger.info(
            f"Refreshed result keyboard for message {message_id} in chat {chat_id}: "
            f"{sum(len(row) for row in keyboard.inline_keyboard) if keyboard else 0} button(s)"
        )
    except Exception as e:
        logger.error(f"Failed to refresh result keyboard for message {message_id}: {e}")
