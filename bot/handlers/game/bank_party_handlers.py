"""Telegram-обработчики разовой акции «Корпоратив банка»."""
import asyncio
import logging
import re
from html import escape as html_escape
from typing import Callable, Dict

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update

from bot.app.models import TGUser
from bot.handlers.game.bank_party_service import (
    BankPartyResult,
    count_guests,
    join_party,
    open_party,
)
from bot.handlers.game.commands import ensure_game
from bot.handlers.game.config import get_config
from bot.handlers.game.result_keyboard_service import safe_edit_reply_markup
from bot.handlers.game.text_static import (
    BANK_PARTY_ANNOUNCEMENT,
    BANK_PARTY_BUTTON,
    BANK_PARTY_EMPTY,
    BANK_PARTY_FRAMES,
    BANK_PARTY_JOIN_ANSWERS,
    BANK_PARTY_NOT_ALLOWED,
    BANK_PARTY_NOT_ENOUGH,
    BANK_PARTY_RESULT_FOOTER,
    BANK_PARTY_RESULT_HEADER,
    BANK_PARTY_STORIES,
)
from bot.utils import ECallbackContext

logger = logging.getLogger(__name__)

BANK_PARTY_FRAME_DELAY = 2
_CALLBACK_RE = re.compile(r'^bankparty_(\d+)$')


def build_party_keyboard(party_id: int, guests: int) -> InlineKeyboardMarkup:
    text = f"{BANK_PARTY_BUTTON} ({guests})" if guests else BANK_PARTY_BUTTON
    return InlineKeyboardMarkup([[InlineKeyboardButton(text, callback_data=f"bankparty_{party_id}")]])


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
    party, reason = open_party(db, context.game.id, context.tg_user.id, constants.bank_party_pot)
    if party is None:
        await chat.send_message(BANK_PARTY_NOT_ENOUGH.format(pot=constants.bank_party_pot))
        return
    old_message_id = party.message_id
    message = await chat.send_message(
        BANK_PARTY_ANNOUNCEMENT.format(pot=party.pot), parse_mode="HTML",
        reply_markup=build_party_keyboard(party.id, count_guests(db, party.id)),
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
    """Кнопка «Я там был»."""
    query = update.callback_query
    match = _CALLBACK_RE.match(query.data or "")
    if match is None:
        await query.answer()
        return
    party_id = int(match.group(1))
    db = context.db_session
    joined, reason = join_party(db, context.game.id, context.tg_user.id, party_id)
    guests = count_guests(db, party_id) if joined else 0
    try:
        await query.answer(BANK_PARTY_JOIN_ANSWERS[reason], show_alert=True)
    except Exception as e:
        logger.warning("Could not answer bank party callback: %s", e)
    if joined:
        await safe_edit_reply_markup(query.edit_message_reply_markup, build_party_keyboard(party_id, guests))
    elif reason == "closed":
        await safe_edit_reply_markup(query.edit_message_reply_markup, None)


def load_party_names(db_session, result: BankPartyResult) -> Dict[int, str]:
    names = {}
    for user_id, _ in result.shares:
        user = db_session.get(TGUser, user_id)
        names[user_id] = user.full_username() if user is not None else "?"
    return names


def _story(index: int, amount: int, average: float) -> str:
    if index == 0:
        return BANK_PARTY_STORIES["top"]
    if amount <= 1:
        return BANK_PARTY_STORIES["last"]
    if amount >= 1.5 * average:
        return BANK_PARTY_STORIES["big"]
    if amount >= 0.5 * average:
        return BANK_PARTY_STORIES["medium"]
    return BANK_PARTY_STORIES["small"]


def format_party_result(result: BankPartyResult, names: Dict[int, str]) -> str:
    if not result.shares:
        return BANK_PARTY_EMPTY.format(pot=result.pot)
    average = result.pot / len(result.shares)
    lines = [
        _story(index, amount, average).format(user=html_escape(names.get(user_id, "?")), amount=amount)
        for index, (user_id, amount) in enumerate(result.shares)
    ]
    return "\n\n".join([
        BANK_PARTY_RESULT_HEADER.format(pot=result.pot), "\n".join(lines), BANK_PARTY_RESULT_FOOTER,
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
