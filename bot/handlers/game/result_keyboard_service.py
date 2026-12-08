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

from sqlmodel import Session, select
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.app.models import GameResult
from bot.handlers.game.config import GameConstants
from bot.handlers.game.draw_schedule_service import as_utc
from bot.handlers.game.text_static import GIVE_COINS_BUTTON_TEXT, get_reroll_messages

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultButtonSpec:
    """Описание одной кнопки под результатом розыгрыша."""
    kind: str
    is_enabled: Callable[[GameConstants], bool]
    ttl_minutes: Callable[[GameConstants], int]
    is_available: Callable[[GameResult], bool]
    build: Callable[[GameResult, object], InlineKeyboardButton]


REROLL_SPEC = ResultButtonSpec(
    kind="reroll",
    is_enabled=lambda constants: constants.reroll_enabled,
    ttl_minutes=lambda constants: constants.reroll_timeout_minutes,
    is_available=lambda game_result: bool(game_result.reroll_available),
    build=lambda game_result, config: InlineKeyboardButton(
        get_reroll_messages(config)['button_text'],
        callback_data=f"reroll_{game_result.game_id}_{game_result.year}_{game_result.day}",
    ),
)

GIVE_COINS_SPEC = ResultButtonSpec(
    kind="givecoins",
    is_enabled=lambda constants: constants.give_coins_enabled,
    ttl_minutes=lambda constants: constants.reroll_timeout_minutes,
    is_available=lambda game_result: True,
    build=lambda game_result, config: InlineKeyboardButton(
        GIVE_COINS_BUTTON_TEXT,
        callback_data=(
            f"givecoins_{game_result.game_id}_{game_result.year}_"
            f"{game_result.day}_{game_result.winner_id}"
        ),
    ),
)

# Порядок кнопок в ряду.
RESULT_BUTTONS = (REROLL_SPEC, GIVE_COINS_SPEC)


def _expires_at(spec: ResultButtonSpec, constants: GameConstants, sent_at: datetime) -> datetime:
    return as_utc(sent_at) + timedelta(minutes=spec.ttl_minutes(constants))


def get_live_buttons(
    game_result: GameResult,
    config,
    sent_at: datetime,
    now: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
) -> List[InlineKeyboardButton]:
    """Кнопки, которые сейчас должны быть под сообщением.

    sent_at и now могут быть в любых часовых поясах; naive считаются UTC.
    """
    constants = config.constants
    now_utc = as_utc(now)
    return [
        spec.build(game_result, config)
        for spec in specs
        if spec.is_enabled(constants)
        and spec.is_available(game_result)
        and now_utc < _expires_at(spec, constants, sent_at)
    ]


def build_result_keyboard(
    game_result: GameResult,
    config,
    sent_at: datetime,
    now: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
) -> Optional[InlineKeyboardMarkup]:
    """Клавиатура из живых кнопок в один ряд или None, если живых нет."""
    buttons = get_live_buttons(game_result, config, sent_at, now, specs)
    return InlineKeyboardMarkup([buttons]) if buttons else None


def get_expiry_times(
    config,
    sent_at: datetime,
    specs: Sequence[ResultButtonSpec] = RESULT_BUTTONS,
) -> List[datetime]:
    """Отсортированные уникальные моменты истечения включённых кнопок (UTC)."""
    constants = config.constants
    return sorted({
        _expires_at(spec, constants, sent_at)
        for spec in specs
        if spec.is_enabled(constants)
    })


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
            config = get_config(chat_id)
            keyboard = build_result_keyboard(game_result, config, sent_at, current_datetime())

        await safe_edit_reply_markup(
            bot.edit_message_reply_markup, keyboard,
            chat_id=chat_id, message_id=message_id,
        )
        logger.info(
            f"Refreshed result keyboard for message {message_id} in chat {chat_id}: "
            f"{len(keyboard.inline_keyboard[0]) if keyboard else 0} button(s)"
        )
    except Exception as e:
        logger.error(f"Failed to refresh result keyboard for message {message_id}: {e}")
