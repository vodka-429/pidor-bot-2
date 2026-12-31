"""Telegram-обработчики разовой акции «Корпоратив банка»."""
import asyncio
import logging
import random
import re
from html import escape as html_escape
from typing import Callable, Dict, List

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update

from bot.app.models import BankParty, TGUser
from bot.handlers.game.bank_party_service import (
    BankPartyResult,
    GuestShare,
    count_guests,
    join_party,
    open_party,
)
from bot.handlers.game.commands import ensure_game
from bot.handlers.game.config import get_config
from bot.handlers.game.result_keyboard_service import safe_edit_reply_markup
from bot.handlers.game.text_static import (
    BANK_PARTY_ALL_FELL,
    BANK_PARTY_ANNOUNCEMENT,
    BANK_PARTY_BUTTONS,
    BANK_PARTY_EMPTY,
    BANK_PARTY_FRAMES,
    BANK_PARTY_GUESTS,
    BANK_PARTY_JOIN_ANSWERS,
    BANK_PARTY_LINES,
    BANK_PARTY_NOT_ALLOWED,
    BANK_PARTY_NOT_ENOUGH,
    BANK_PARTY_QUOTES,
    BANK_PARTY_RESULT_FOOTER,
    BANK_PARTY_RESULT_HEADER,
)
from bot.utils import ECallbackContext

logger = logging.getLogger(__name__)

BANK_PARTY_FRAME_DELAY = 2
_CALLBACK_RE = re.compile(r'^bankparty_(\d+)_(wall|table)$')


def build_party_keyboard(party_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(title, callback_data=f"bankparty_{party_id}_{choice}")]
        for choice, title in BANK_PARTY_BUTTONS.items()
    ])


def render_announcement(pot: int, guests: int) -> str:
    text = BANK_PARTY_ANNOUNCEMENT.format(pot=pot)
    return text + BANK_PARTY_GUESTS.format(count=guests) if guests else text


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
        render_announcement(party.pot, count_guests(db, party.id)), parse_mode="HTML",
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
            text=render_announcement(party.pot, count_guests(db, party_id)), parse_mode="HTML",
        )
    elif reason == "closed":
        await safe_edit_reply_markup(query.edit_message_reply_markup, None)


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


def _pick_quotes(kinds: List[str]) -> List[str]:
    """Случайная цитата к каждой строке; повторы внутри группы только когда цитаты кончились."""
    decks: Dict[str, List[str]] = {}
    quotes = []
    for kind in kinds:
        if not decks.get(kind):
            decks[kind] = random.sample(BANK_PARTY_QUOTES[kind], len(BANK_PARTY_QUOTES[kind]))
        quotes.append(decks[kind].pop())
    return quotes


def format_party_result(result: BankPartyResult, names: Dict[int, str]) -> str:
    if not result.shares:
        return BANK_PARTY_EMPTY.format(pot=result.pot)
    average = result.pot / len(result.shares)
    kinds = [_line_kind(index, share, average) for index, share in enumerate(result.shares)]
    lines = [
        BANK_PARTY_LINES[kind].format(
            user=html_escape(names.get(share.user_id, "?")), amount=share.amount,
        ) + "\n" + quote
        for kind, share, quote in zip(kinds, result.shares, _pick_quotes(kinds))
    ]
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
