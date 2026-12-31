"""Telegram-обработчики разовой акции «Корпоратив банка»."""
import asyncio
import logging
import random
import re
from datetime import datetime
from html import escape as html_escape
from typing import Callable, Dict, List, Set

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update

from bot.app.models import BankParty, TGUser
from bot.handlers.game.bank_party_service import (
    BankPartyResult,
    GuestShare,
    count_guests,
    join_party,
    open_party,
    settle_party,
)
from bot.handlers.game.commands import current_datetime, ensure_game
from bot.handlers.game.config import get_config
from bot.handlers.game.result_keyboard_service import _default_session_factory, safe_edit_reply_markup
from bot.handlers.game.text_static import (
    BANK_PARTY_ALL_FELL,
    BANK_PARTY_ANNOUNCEMENT,
    BANK_PARTY_BUTTONS,
    BANK_PARTY_EMPTY,
    BANK_PARTY_FRAMES,
    BANK_PARTY_GUESTS,
    BANK_PARTY_JOIN_ANSWERS,
    BANK_PARTY_MAX_QUOTES,
    BANK_PARTY_NOT_ALLOWED,
    BANK_PARTY_NOT_ENOUGH,
    BANK_PARTY_QUOTES,
    BANK_PARTY_RESULT_FOOTER,
    BANK_PARTY_RESULT_HEADER,
    BANK_PARTY_STORIES,
)
from bot.utils import ECallbackContext

logger = logging.getLogger(__name__)

BANK_PARTY_FRAME_DELAY = 2

# Ссылки держат задачи живыми до конца акции.
_finish_tasks: Set[asyncio.Task] = set()
_CALLBACK_RE = re.compile(r'^bankparty_(\d+)_(wall|table)$')


def build_party_keyboard(party_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(title, callback_data=f"bankparty_{party_id}_{choice}")]
        for choice, title in BANK_PARTY_BUTTONS.items()
    ])


def render_announcement(pot: int, guests: int, minutes: int) -> str:
    text = BANK_PARTY_ANNOUNCEMENT.format(pot=pot, minutes=minutes)
    return text + BANK_PARTY_GUESTS.format(count=guests) if guests else text


def _duration_minutes(party: BankParty) -> int:
    return round((party.ends_at - party.created_at).total_seconds() / 60)


async def finish_party(bot, chat_id: int, game_id: int, db) -> bool:
    """Разделить фонд, если время вышло, и показать итог. Повторный вызов ничего не делает."""
    result = settle_party(db, game_id, current_datetime().year)
    db.commit()
    if result is None:
        return False
    await announce_party_result(bot, chat_id, result, load_party_names(db, result))
    return True


async def _finish_party_after(bot, chat_id: int, game_id: int, delay: float, session_factory) -> None:
    try:
        await asyncio.sleep(delay)
        with session_factory() as db:
            await finish_party(bot, chat_id, game_id, db)
    except Exception:
        logger.exception("Could not finish bank party in game %s", game_id)


def schedule_finish(bot, chat_id: int, party: BankParty, session_factory=None) -> asyncio.Task:
    """
    Таймер живёт в памяти. После рестарта бота итог подведёт нажатие кнопки, /bankparty или /pidor.
    """
    delay = max(0.0, (party.ends_at - datetime.utcnow()).total_seconds()) + 1
    task = asyncio.create_task(_finish_party_after(
        bot, chat_id, party.game_id, delay, session_factory or _default_session_factory,
    ))
    _finish_tasks.add(task)
    task.add_done_callback(_finish_tasks.discard)
    return task


def _is_allowed(constants, username) -> bool:
    allowed = {name.lstrip("@").lower() for name in constants.bank_party_usernames}
    return bool(username) and username.lower() in allowed


@ensure_game
async def bankparty_cmd(update: Update, context: ECallbackContext):
    """/bankparty: начать акцию или переотправить её объявление вниз."""
    chat = update.effective_chat
    constants = get_config(chat.id).constants
    if not constants.bank_party_enabled:
        return
    if not _is_allowed(constants, update.effective_user.username):
        await chat.send_message(BANK_PARTY_NOT_ALLOWED)
        return

    db = context.db_session
    if await finish_party(context.bot, chat.id, context.game.id, db):
        return
    party, _ = open_party(
        db, context.game.id, context.tg_user.id, constants.bank_party_pot, constants.bank_party_minutes,
    )
    if party is None:
        await chat.send_message(BANK_PARTY_NOT_ENOUGH.format(pot=constants.bank_party_pot))
        return
    schedule_finish(context.bot, chat.id, party)
    old_message_id = party.message_id
    message = await chat.send_message(
        render_announcement(party.pot, count_guests(db, party.id), _duration_minutes(party)), parse_mode="HTML",
        reply_markup=build_party_keyboard(party.id),
    )
    party.message_id = message.message_id
    db.add(party)
    db.commit()
    if old_message_id is not None:
        await safe_edit_reply_markup(
            context.bot.edit_message_reply_markup, None, chat_id=chat.id, message_id=old_message_id,
        )


@ensure_game
async def handle_bank_party_callback(update: Update, context: ECallbackContext):
    """Кнопки выбора: у стенки или на столе."""
    query = update.callback_query
    match = _CALLBACK_RE.match(query.data or "")
    if match is None:
        await query.answer()
        return
    party_id, choice = int(match.group(1)), match.group(2)
    db = context.db_session
    joined, reason = join_party(db, context.game.id, context.tg_user.id, party_id, choice)
    try:
        await query.answer(BANK_PARTY_JOIN_ANSWERS[choice if joined else reason], show_alert=True)
    except Exception as e:
        logger.warning("Could not answer bank party callback: %s", e)
    if joined:
        party = db.get(BankParty, party_id)
        await safe_edit_reply_markup(
            query.edit_message_text, build_party_keyboard(party_id),
            text=render_announcement(party.pot, count_guests(db, party_id), _duration_minutes(party)), parse_mode="HTML",
        )
    elif reason == "closed":
        await safe_edit_reply_markup(query.edit_message_reply_markup, None)
        await finish_party(context.bot, update.effective_chat.id, context.game.id, db)


def load_party_names(db_session, result: BankPartyResult) -> Dict[int, str]:
    names = {}
    for share in result.shares:
        user = db_session.get(TGUser, share.user_id)
        names[share.user_id] = user.full_username() if user is not None else "?"
    return names


def _line_kind(index: int, share: GuestShare, average: float) -> str:
    if share.fell:
        return "fell"
    if index == 0:
        return "top"
    if share.choice == "table":
        return "danced"
    return "medium" if share.amount >= 0.5 * average else "small"


def _deal(phrases: Dict[str, List[str]], kinds: List[str]) -> List[str]:
    """Случайная фраза к каждой строке; повторы внутри группы только когда фразы кончились."""
    decks: Dict[str, List[str]] = {}
    dealt = []
    for kind in kinds:
        if not decks.get(kind):
            decks[kind] = random.sample(phrases[kind], len(phrases[kind]))
        dealt.append(decks[kind].pop())
    return dealt


def format_party_result(result: BankPartyResult, names: Dict[int, str]) -> str:
    if not result.shares:
        return BANK_PARTY_EMPTY.format(pot=result.pot)
    average = result.pot / len(result.shares)
    kinds = [_line_kind(index, share, average) for index, share in enumerate(result.shares)]
    lines = [
        story.format(user=html_escape(names.get(share.user_id, "?")), amount=share.amount)
        for story, share in zip(_deal(BANK_PARTY_STORIES, kinds), result.shares)
    ]
    for index, quote in enumerate(_deal(BANK_PARTY_QUOTES, kinds)[:BANK_PARTY_MAX_QUOTES]):
        lines[index] += "\n" + quote
    return "\n\n".join([
        BANK_PARTY_RESULT_HEADER.format(pot=result.pot),
        "\n\n".join(lines),
        BANK_PARTY_ALL_FELL.format(pot=result.pot) if result.returned else BANK_PARTY_RESULT_FOOTER,
    ])


async def announce_party_result(
    bot, chat_id: int, result: BankPartyResult, names: Dict[int, str], sleep: Callable = asyncio.sleep,
) -> None:
    """Убрать кнопку, показать кадры и итог. Ошибки кадров не мешают отправить итог."""
    if result.message_id is not None:
        await safe_edit_reply_markup(
            bot.edit_message_reply_markup, None, chat_id=chat_id, message_id=result.message_id,
        )
    if result.shares:
        for frame in BANK_PARTY_FRAMES:
            try:
                await bot.send_message(chat_id, frame)
            except Exception as e:
                logger.warning("Could not send bank party frame: %s", e)
            await sleep(BANK_PARTY_FRAME_DELAY)
    await bot.send_message(chat_id, format_party_result(result, names), parse_mode="HTML")
