"""Telegram-обработчики казино: рулетка (бета)."""
import asyncio
import logging
import re
from html import escape as html_escape
from typing import Callable, Dict, Optional

from telegram import Update
from telegram.error import BadRequest, RetryAfter, TelegramError

from bot.app.models import RouletteTable, TGUser
from bot.handlers.game.commands import current_datetime, ensure_game
from bot.handlers.game.config import get_config
from bot.handlers.game.result_keyboard_service import (
    LAST_RESULT_MESSAGE,
    build_result_keyboard,
    load_game_result,
    safe_edit_reply_markup,
)
from bot.handlers.game.roulette_service import (
    get_last_numbers,
    get_open_table,
    get_table_bets_by_user,
    get_table_totals,
    get_user_bets,
    number_color,
    open_table,
    place_bet,
    reserve_limit,
    set_chip,
    withdraw_bets,
)
from bot.handlers.game.roulette_view import (
    build_table_keyboard,
    field_title,
    format_bets_compact,
    group_bets_by_field,
    render_closed_table_text,
    render_table_text,
)
from bot.handlers.game.text_static import (
    CREDIT_BLOCK_OVERDUE,
    ROULETTE_COLORS,
    ROULETTE_ERROR_ALREADY_OPEN,
    ROULETTE_ERROR_BANK_LIMIT,
    ROULETTE_ERROR_BANK_LIMIT_WITHDRAW,
    ROULETTE_ERROR_DISABLED,
    ROULETTE_ERROR_GENERIC,
    ROULETTE_ERROR_INSUFFICIENT,
    ROULETTE_ERROR_NOT_REGISTERED,
    ROULETTE_ERROR_NOTHING_TO_WITHDRAW,
    ROULETTE_ERROR_NUMBER_LIMIT,
    ROULETTE_ERROR_PLAYER_LIMIT,
    ROULETTE_ERROR_STALE_DRAW,
    ROULETTE_ERROR_TABLE_CLOSED,
    ROULETTE_ERROR_TABLE_LIMIT,
    ROULETTE_ERROR_WINDOW_CLOSED,
    ROULETTE_EVEN_HEADER,
    ROULETTE_EVEN_LINE,
    ROULETTE_NET_BETS_SEP,
    ROULETTE_HOUSE_LINE_MINUS,
    ROULETTE_HOUSE_LINE_PLUS,
    ROULETTE_HOUSE_LINE_ZERO,
    ROULETTE_LOSE_LINE,
    ROULETTE_LOSERS_HEADER,
    ROULETTE_MY_BETS,
    ROULETTE_MY_BETS_NONE,
    ROULETTE_RESULT_NUMBER,
    ROULETTE_SPIN_FRAME_DELAY,
    ROULETTE_SPIN_FRAMES,
    ROULETTE_TOAST_BET,
    ROULETTE_TOAST_BET_CAPPED,
    ROULETTE_TOAST_CHIP,
    ROULETTE_TOAST_WITHDRAWN,
    ROULETTE_WIN_LINE,
    ROULETTE_WINNERS_HEADER,
    ROULETTE_ZERO_TEXT,
)
from bot.handlers.game.text_static import JAIL_BLOCKED
from bot.handlers.game.transfer_service import get_or_create_chat_bank
from bot.utils import ECallbackContext

logger = logging.getLogger(__name__)

ROULETTE_REDRAW_DELAY_SECONDS = 3

_CALLBACK_RE = re.compile(r'^rl_(\d+)_([a-z0-9]+)$')
_OPEN_CALLBACK_RE = re.compile(r'^rlopen_(\d+)_(\d+)_(\d+)$')

# Перерисовка стола с задержкой: table_id -> ожидающая задача (одна на стол)
_redraw_tasks: Dict[int, asyncio.Task] = {}


def open_callback_data(game_id: int, year: int, day: int) -> str:
    return f"rlopen_{game_id}_{year}_{day}"


def _error_text(reason: str, constants) -> str:
    messages = {
        "feature_disabled": ROULETTE_ERROR_DISABLED,
        "not_registered": ROULETTE_ERROR_NOT_REGISTERED,
        "table_closed": ROULETTE_ERROR_TABLE_CLOSED,
        "number_limit": ROULETTE_ERROR_NUMBER_LIMIT.format(number_max=constants.roulette_number_max_per_player),
        "player_limit": ROULETTE_ERROR_PLAYER_LIMIT.format(limit=constants.roulette_player_max_per_table),
        "insufficient_funds": ROULETTE_ERROR_INSUFFICIENT,
        "bank_limit": ROULETTE_ERROR_BANK_LIMIT,
        "bank_limit_withdraw": ROULETTE_ERROR_BANK_LIMIT_WITHDRAW,
        "nothing_to_withdraw": ROULETTE_ERROR_NOTHING_TO_WITHDRAW,
        "already_open": ROULETTE_ERROR_ALREADY_OPEN,
        "window_closed": ROULETTE_ERROR_WINDOW_CLOSED,
        "stale_draw": ROULETTE_ERROR_STALE_DRAW,
        "table_limit": ROULETTE_ERROR_TABLE_LIMIT,
        "credit_overdue": CREDIT_BLOCK_OVERDUE,
        "jailed": JAIL_BLOCKED,
    }
    return messages.get(reason, ROULETTE_ERROR_GENERIC)


def _user_names(db_session, user_ids) -> Dict[int, str]:
    names = {}
    for user_id in user_ids:
        user = db_session.get(TGUser, user_id)
        names[user_id] = user.full_username() if user is not None else "?"
    return names


def build_table_view(db_session, table: RouletteTable, constants):
    """Текст и клавиатура стола по текущему состоянию БД."""
    bank = get_or_create_chat_bank(db_session, table.game_id)
    bets_by_user = get_table_bets_by_user(db_session, table.id)
    names = _user_names(db_session, bets_by_user.keys())
    text = render_table_text(
        bank_balance=bank.balance,
        payout_limit=reserve_limit(bank.balance, table.reserve, constants.roulette_reserve_max_percent),
        last_numbers=get_last_numbers(db_session, table.game_id),
        bets_by_field=group_bets_by_field(bets_by_user, names),
    )
    keyboard = build_table_keyboard(table.id, get_table_totals(db_session, table.id), constants.roulette_chips)
    return text, keyboard


# ---------------------------------------------------------------- перерисовка

def _default_session_factory():
    from bot.handlers.game.result_keyboard_service import _default_session_factory as factory
    return factory()


def cancel_table_redraw(table_id: int) -> None:
    task = _redraw_tasks.pop(table_id, None)
    if task is not None and not task.done():
        task.cancel()


def schedule_table_redraw(
    bot,
    chat_id: int,
    table_id: int,
    session_factory: Optional[Callable] = None,
    delay: Optional[float] = None,
) -> None:
    """Перерисовать стол через ROULETTE_REDRAW_DELAY_SECONDS; серия ставок даёт одну правку."""
    existing = _redraw_tasks.get(table_id)
    if existing is not None and not existing.done():
        return
    _redraw_tasks[table_id] = asyncio.create_task(
        _redraw_table_after(
            bot, chat_id, table_id, session_factory or _default_session_factory,
            ROULETTE_REDRAW_DELAY_SECONDS if delay is None else delay,
        )
    )


async def _redraw_table_after(bot, chat_id: int, table_id: int, session_factory, delay: float) -> None:
    try:
        await asyncio.sleep(delay)
        # С этого момента новые ставки ставят в очередь новую правку.
        if _redraw_tasks.get(table_id) is asyncio.current_task():
            _redraw_tasks.pop(table_id, None)
        with session_factory() as session:
            table = session.get(RouletteTable, table_id)
            if table is None or table.status != "open" or table.message_id is None:
                return
            constants = get_config(chat_id).constants
            text, keyboard = build_table_view(session, table, constants)
            message_id = table.message_id
        try:
            await bot.edit_message_text(
                text, chat_id=chat_id, message_id=message_id, parse_mode="HTML", reply_markup=keyboard,
            )
        except RetryAfter as e:
            logger.info("Roulette redraw rate limited, retry in %s s", e.retry_after)
            retry_after = float(getattr(e.retry_after, "total_seconds", lambda: e.retry_after)())
            _redraw_tasks[table_id] = asyncio.create_task(
                _redraw_table_after(bot, chat_id, table_id, session_factory, retry_after + 1)
            )
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                logger.warning("Roulette redraw failed: %s", e)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error("Roulette redraw crashed for table %s: %s", table_id, e)


# ---------------------------------------------------------------- стол в чате

async def post_table_message(bot, chat_id: int, db_session, table: RouletteTable, constants) -> None:
    """Отправить стол новым сообщением, закрепить без уведомления и убрать старое."""
    old_message_id = table.message_id
    text, keyboard = build_table_view(db_session, table, constants)
    message = await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=keyboard)
    table.message_id = message.message_id
    db_session.add(table)
    db_session.commit()
    cancel_table_redraw(table.id)
    if old_message_id is not None:
        try:
            await bot.delete_message(chat_id, old_message_id)
        except Exception as e:
            logger.debug("Could not delete old roulette table message: %s", e)
    try:
        await bot.pin_chat_message(chat_id, message.message_id, disable_notification=True)
    except Exception as e:
        logger.warning("Could not pin roulette table message: %s", e)


async def _refresh_result_after_open(context, config, table, query=None) -> None:
    """Снять кнопку открытия и оставить доступные действия под последним итогом."""
    try:
        result = load_game_result(context.db_session, table.game_id, table.opened_year, table.opened_day)
        if result is None or (query is None and not result.reroll_message_id):
            return
        # У объявления о перевыборах своя дата. Она не продлевает выдачу койнов.
        last_message = (getattr(context, "chat_data", None) or {}).get(LAST_RESULT_MESSAGE)
        if last_message and last_message[0] == result.id:
            sent_at = last_message[1]
        elif query is not None and result.reroll_available:
            sent_at = query.message.date
        else:
            # После перезапуска дата исходного сообщения может быть недоступна.
            sent_at = result.created_at
        keyboard = build_result_keyboard(result, config, sent_at, current_datetime())
        if query is not None:
            await safe_edit_reply_markup(query.edit_message_reply_markup, keyboard)
        else:
            await safe_edit_reply_markup(
                context.bot.edit_message_reply_markup, keyboard,
                chat_id=config.chat_id, message_id=result.reroll_message_id,
            )
    except Exception as e:
        logger.error("Failed to refresh result keyboard after roulette open: %s", e)


@ensure_game
async def roulette_cmd(update: Update, context: ECallbackContext):
    """/roulette: открыть стол или переотправить открытый вниз."""
    chat_id = update.effective_chat.id
    config = get_config(chat_id)
    constants = config.constants
    if not constants.roulette_enabled:
        await update.effective_chat.send_message(ROULETTE_ERROR_DISABLED)
        return

    db = context.db_session
    table = get_open_table(db, context.game.id)
    if table is None:
        now = current_datetime()
        ok, reason, table = open_table(db, context.game.id, context.tg_user.id, now.date(), now)
        if not ok:
            logger.info("Roulette open refused: game=%s via=command reason=%s", context.game.id, reason)
            await update.effective_chat.send_message(_error_text(reason, constants))
            return
    first_post = table.message_id is None
    await post_table_message(context.bot, chat_id, db, table, constants)
    if first_post:
        await _refresh_result_after_open(context, config, table)


@ensure_game
async def handle_roulette_open_callback(update: Update, context: ECallbackContext):
    """Кнопка «Открыть казино» под результатом розыгрыша."""
    query = update.callback_query
    match = _OPEN_CALLBACK_RE.match(query.data or "")
    if match is None:
        await query.answer()
        return
    game_id, year, day = map(int, match.groups())
    chat_id = update.effective_chat.id
    config = get_config(chat_id)
    constants = config.constants
    db = context.db_session
    if game_id != context.game.id:
        await query.answer(ROULETTE_ERROR_GENERIC, show_alert=True)
        return

    now = current_datetime()
    ok, reason, table = open_table(
        db, game_id, context.tg_user.id, now.date(), now, expected_draw=(year, day),
    )
    if not ok:
        logger.info("Roulette open refused: game=%s via=button draw=%s/%s reason=%s", game_id, year, day, reason)
        await query.answer(_error_text(reason, constants), show_alert=True)
        if reason == "stale_draw":
            await safe_edit_reply_markup(query.edit_message_reply_markup, None)
        return
    try:
        await query.answer()
    except TelegramError as e:
        # Стол уже создан. Ошибка подтверждения нажатия не должна скрыть его от чата.
        logger.warning("Could not acknowledge roulette open for table %s: %s", table.id, e)
    await post_table_message(context.bot, chat_id, db, table, constants)
    await _refresh_result_after_open(context, config, table, query)


def _format_my_bets(bets: Dict[str, int], constants) -> str:
    lines = "\n".join(f"{field_title(code)}: {amount}" for code, amount in sorted(bets.items()))
    return ROULETTE_MY_BETS.format(
        bets=lines, total=sum(bets.values()), limit=constants.roulette_player_max_per_table,
    )


@ensure_game
async def handle_roulette_callback(update: Update, context: ECallbackContext):
    """Кнопки стола: ставка, фишка, «Снять мои», «Мои ставки»."""
    query = update.callback_query
    match = _CALLBACK_RE.match(query.data or "")
    if match is None:
        await query.answer()
        return
    table_id, code = int(match.group(1)), match.group(2)
    chat_id = update.effective_chat.id
    constants = get_config(chat_id).constants
    db = context.db_session
    game_id = context.game.id
    user_id = context.tg_user.id

    if code[0] == "c" and code[1:].isdigit():
        ok, reason = set_chip(db, game_id, user_id, int(code[1:]))
        if ok:
            await query.answer(ROULETTE_TOAST_CHIP.format(chip=int(code[1:])))
        else:
            await query.answer(_error_text(reason, constants), show_alert=True)
        return

    if code == "m":
        table = db.get(RouletteTable, table_id)
        if table is None or table.game_id != game_id or table.status != "open":
            await query.answer(ROULETTE_ERROR_TABLE_CLOSED, show_alert=True)
            return
        bets = get_user_bets(db, table_id, user_id)
        await query.answer(
            _format_my_bets(bets, constants) if bets else ROULETTE_MY_BETS_NONE, show_alert=True,
        )
        return

    if code == "x":
        ok, reason, refunded = withdraw_bets(db, game_id, user_id, table_id)
        if not ok:
            await query.answer(_error_text(reason, constants), show_alert=True)
            return
        await query.answer(ROULETTE_TOAST_WITHDRAWN.format(amount=refunded))
        schedule_table_redraw(context.bot, chat_id, table_id)
        return

    ok, reason, result = place_bet(db, game_id, user_id, table_id, code, current_datetime().date())
    if not ok:
        await query.answer(_error_text(reason, constants), show_alert=True)
        return
    template = ROULETTE_TOAST_BET_CAPPED if result.capped else ROULETTE_TOAST_BET
    await query.answer(template.format(
        amount=result.amount,
        field=field_title(code),
        balance=result.balance,
        user_total=result.user_total,
        limit=constants.roulette_player_max_per_table,
        number_max=constants.roulette_number_max_per_player,
    ))
    schedule_table_redraw(context.bot, chat_id, table_id)


@ensure_game
async def handle_pinned_service_message(update: Update, context: ECallbackContext):
    """Убрать служебное «бот закрепил сообщение» для стола рулетки."""
    message = update.effective_message
    if message is None or message.pinned_message is None:
        return
    if message.from_user is None or message.from_user.id != context.bot.id:
        return
    table = get_open_table(context.db_session, context.game.id)
    if table is None or table.message_id != message.pinned_message.message_id:
        return
    try:
        await message.delete()
    except Exception as e:
        logger.debug("Could not delete pin service message: %s", e)


# ---------------------------------------------------------------- вращение

def load_spin_names(db_session, spin) -> Dict[int, str]:
    return _user_names(db_session, [user_id for user_id, _, _ in spin.per_user])


def _with_bets(line: str, bets: str) -> str:
    return f"{line}{ROULETTE_NET_BETS_SEP}{bets}" if bets else line


def _format_final_text(spin, names: Dict[int, str]) -> str:
    number = spin.number
    parts = [ROULETTE_RESULT_NUMBER.format(number=number, color=ROULETTE_COLORS[number_color(number)])]
    if number == 0:
        parts.append(ROULETTE_ZERO_TEXT)

    bets_by_user = getattr(spin, "bets_by_user", None) or {}
    winners, losers, even = [], [], []
    for user_id, staked, paid in spin.per_user:
        name = html_escape(names.get(user_id, "?"))
        bets = format_bets_compact(bets_by_user.get(user_id) or {}, number)
        net = paid - staked
        if net > 0:
            winners.append((net, name, bets))
        elif net < 0:
            losers.append((-net, name, bets))
        else:
            even.append((name, bets))
    sections = []
    if winners:
        winners.sort(key=lambda item: -item[0])
        sections.append("\n".join(
            [ROULETTE_WINNERS_HEADER] + [_with_bets(ROULETTE_WIN_LINE.format(user=n, net=v), b) for v, n, b in winners]
        ))
    if losers:
        losers.sort(key=lambda item: -item[0])
        sections.append("\n".join(
            [ROULETTE_LOSERS_HEADER] + [_with_bets(ROULETTE_LOSE_LINE.format(user=n, net=v), b) for v, n, b in losers]
        ))
    if even:
        sections.append("\n".join(
            [ROULETTE_EVEN_HEADER]
            + [ROULETTE_EVEN_LINE.format(user=n, bets=b) if b else n for n, b in even]
        ))
    if spin.house_net > 0:
        sections.append(ROULETTE_HOUSE_LINE_PLUS.format(net=spin.house_net))
    elif spin.house_net < 0:
        sections.append(ROULETTE_HOUSE_LINE_MINUS.format(net=-spin.house_net))
    else:
        sections.append(ROULETTE_HOUSE_LINE_ZERO)
    return "\n\n".join(["\n".join(parts)] + sections)


async def announce_roulette_spin(
    bot,
    chat_id: int,
    spin,
    names: Dict[int, str],
    sleep: Callable = asyncio.sleep,
) -> None:
    """
    Объявить вращение: закрыть сообщение стола, снять закреп, показать кадры и итог.
    Любые ошибки Telegram проглатываются: розыгрыш дня из-за казино ломаться не должен.
    Пустой стол закрывается молча: без сообщения о вращении.
    """
    try:
        cancel_table_redraw(spin.table_id)
        if spin.message_id is not None:
            try:
                await bot.edit_message_text(
                    render_closed_table_text(), chat_id=chat_id, message_id=spin.message_id,
                    parse_mode="HTML", reply_markup=None,
                )
            except Exception as e:
                logger.debug("Could not close roulette table message: %s", e)
            try:
                await bot.unpin_chat_message(chat_id, message_id=spin.message_id)
            except Exception as e:
                logger.debug("Could not unpin roulette table message: %s", e)
        if spin.empty or spin.number is None:
            return

        final_text = _format_final_text(spin, names)
        try:
            message = await bot.send_message(chat_id, ROULETTE_SPIN_FRAMES[0], parse_mode="HTML")
            for frame in list(ROULETTE_SPIN_FRAMES[1:]) + [final_text]:
                await sleep(ROULETTE_SPIN_FRAME_DELAY)
                await bot.edit_message_text(
                    frame, chat_id=chat_id, message_id=message.message_id, parse_mode="HTML",
                )
        except Exception as e:
            logger.warning("Roulette spin animation failed: %s", e)
            try:
                await bot.send_message(chat_id, final_text, parse_mode="HTML")
            except Exception as send_error:
                logger.warning("Roulette result message failed: %s", send_error)
    except Exception as e:
        logger.error("announce_roulette_spin failed: %s", e)
