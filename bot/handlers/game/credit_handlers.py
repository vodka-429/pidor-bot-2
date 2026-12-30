"""Telegram handlers for coin credits («Кредит» в /pidorshop)."""
import logging
from datetime import date
from html import escape as html_escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update

from bot.handlers.game.cbr_service import get_key_rate
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.commands import current_datetime, ensure_game
from bot.handlers.game.config import get_config
from bot.handlers.game.credit_service import (
    CreditOffer,
    calc_credit_interest,
    check_extension,
    extend_credit,
    get_action_block,
    get_credit_options,
    get_credit_offer,
    get_debt_left,
    get_due_on,
    get_extension_terms,
    get_open_credit,
    open_credit,
    repay_credit,
)
from bot.handlers.game.deposit_service import rate_to_bp
from bot.handlers.game.result_delivery import deliver_result
from bot.handlers.game.shop_helpers import format_date_readable
from bot.handlers.game.telegram_title_service import sync_status_tags
from bot.handlers.game.text_static import (
    CREDIT_AMOUNT_BUTTON,
    CREDIT_CONFIRM,
    CREDIT_CONFIRM_BUTTON,
    CREDIT_ERROR_ALREADY_EXTENDED,
    CREDIT_ERROR_ALREADY_OPEN,
    CREDIT_ERROR_AMOUNT,
    CREDIT_ERROR_BANK,
    CREDIT_ERROR_DISABLED,
    CREDIT_ERROR_GENERIC,
    CREDIT_ERROR_INSUFFICIENT,
    CREDIT_ERROR_NO_CREDIT,
    CREDIT_ERROR_NO_LIMIT,
    CREDIT_ERROR_NOT_REGISTERED,
    CREDIT_ERROR_ONLY_INTEREST,
    CREDIT_ERROR_TOO_LATE,
    CREDIT_EXTEND_BUTTON,
    CREDIT_EXTEND_CONFIRM,
    CREDIT_EXTEND_CONFIRM_BUTTON,
    CREDIT_EXTENDED,
    CREDIT_INTRO,
    CREDIT_PARTIAL,
    CREDIT_REPAID,
    CREDIT_REPAY_BUTTON,
    CREDIT_SELECT_AMOUNT,
    CREDIT_TAKEN,
    CREDIT_TERM_BUTTON,
    CREDIT_VIEW,
    CREDIT_VIEW_OVERDUE,
    JAIL_BLOCKED,
    SHOP_QUOTE_CHANGED,
    SHOP_ERROR_NOT_YOUR_SHOP,
)
from bot.utils import ECallbackContext

logger = logging.getLogger(__name__)


def credit_callback(owner_id: int) -> str:
    return f"shop_credit_{owner_id}"


def credit_term_callback(term_days: int, owner_id: int) -> str:
    return f"shop_credit_t_{term_days}_{owner_id}"


def credit_amount_callback(term_days: int, amount: int, owner_id: int) -> str:
    return f"shop_credit_a_{term_days}_{amount}_{owner_id}"


def credit_take_callback(term_days: int, amount: int, owner_id: int, offer: CreditOffer) -> str:
    return (
        f"shop_credit_x_{term_days}_{amount}_{offer.rate_bp}_{offer.interest}_"
        f"{offer.due_ordinal}_{offer.last_id}_{owner_id}"
    )


def credit_repay_callback(owner_id: int, credit_id: int, left: int, payable: int) -> str:
    return f"shop_credit_r_{credit_id}_{left}_{payable}_{owner_id}"


def credit_extend_callback(owner_id: int) -> str:
    return f"shop_credit_e_{owner_id}"


def credit_extend_confirm_callback(
    owner_id: int, credit_id: int, days: int, pay_now: int, added: int, due_on: date,
) -> str:
    return f"shop_credit_e_ok_{credit_id}_{days}_{pay_now}_{added}_{due_on.toordinal()}_{owner_id}"


def _int_parts(callback_data: str) -> list:
    return [int(part) for part in callback_data.split("_") if part.isdigit()]


def _back_button(owner_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton("⬅️ Назад в магазин", callback_data=f"shop_back_{owner_id}")


async def _reject_foreign_shop(query, owner_id: int) -> bool:
    if query.from_user.id == owner_id:
        return False
    await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
    return True


def _today() -> date:
    return current_datetime().date()


def _readable(value: date) -> str:
    return format_date_readable(value.year, value.timetuple().tm_yday)


def _error_text(reason: str) -> str:
    messages = {
        "jailed": JAIL_BLOCKED,
        "feature_disabled": CREDIT_ERROR_DISABLED,
        "not_registered": CREDIT_ERROR_NOT_REGISTERED,
        "already_open": CREDIT_ERROR_ALREADY_OPEN,
        "no_limit": CREDIT_ERROR_NO_LIMIT,
        "limit_exceeded": CREDIT_ERROR_AMOUNT,
        "invalid_amount": CREDIT_ERROR_AMOUNT,
        "invalid_term": CREDIT_ERROR_AMOUNT,
        "bank_limit": CREDIT_ERROR_BANK,
        "no_credit": CREDIT_ERROR_NO_CREDIT,
        "insufficient_funds": CREDIT_ERROR_INSUFFICIENT,
        "already_extended": CREDIT_ERROR_ALREADY_EXTENDED,
        "only_interest": CREDIT_ERROR_ONLY_INTEREST,
        "too_late": CREDIT_ERROR_TOO_LATE,
        "overdue": CREDIT_ERROR_TOO_LATE,
    }
    return messages.get(reason, CREDIT_ERROR_GENERIC)


def build_credit_view(db, credit, today: date, owner_id: int, extension_days: int):
    """Экран открытого кредита: (текст HTML, клавиатура)."""
    left = get_debt_left(credit)
    wallet = get_balance(db, credit.game_id, credit.user_id)
    text = CREDIT_VIEW.format(
        left=left,
        principal=credit.principal - credit.principal_paid,
        interest=credit.interest - credit.interest_paid,
        penalty=credit.penalty - credit.penalty_paid,
        due=html_escape(_readable(get_due_on(credit, today))),
        wallet=wallet,
    )
    if credit.overdue_since is not None:
        text += CREDIT_VIEW_OVERDUE
    rows = []
    payable = min(max(wallet, 0), left)
    if payable > 0:
        rows.append([InlineKeyboardButton(
            CREDIT_REPAY_BUTTON.format(amount=payable),
            callback_data=credit_repay_callback(owner_id, credit.id, left, payable),
        )])
    if check_extension(credit, today) == "success":
        rows.append([InlineKeyboardButton(
            CREDIT_EXTEND_BUTTON.format(days=extension_days),
            callback_data=credit_extend_callback(owner_id),
        )])
    rows.append([_back_button(owner_id)])
    return text, InlineKeyboardMarkup(rows)


@ensure_game
async def handle_shop_credit_callback(update: Update, context: ECallbackContext):
    """Кнопка «Кредит»: экран открытого кредита или выбор срока."""
    query = update.callback_query
    owner_id = _int_parts(query.data)[-1]
    if await _reject_foreign_shop(query, owner_id):
        return
    c = get_config(update.effective_chat.id).constants
    db = context.db_session

    credit = get_open_credit(db, context.game.id, context.tg_user.id)
    if credit is not None:
        text, keyboard = build_credit_view(db, credit, _today(), owner_id, c.credit_extension_days)
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
        await query.answer()
        return
    if not c.credit_enabled:
        await query.answer(CREDIT_ERROR_DISABLED, show_alert=True)
        return
    if get_action_block(db, context.game.id, context.tg_user.id, "overdue") == "jailed":
        await query.answer(JAIL_BLOCKED, show_alert=True)
        return

    options, reason, limit = get_credit_options(db, context.game.id, context.tg_user.id)
    if not options:
        await query.answer(_error_text(reason), show_alert=True)
        return
    buttons = [
        InlineKeyboardButton(
            CREDIT_TERM_BUTTON.format(term=term), callback_data=credit_term_callback(term, owner_id),
        )
        for term in c.credit_terms
    ]
    await query.edit_message_text(
        CREDIT_INTRO.format(
            limit=max(options), max_amount=c.credit_max_amount, penalty=c.credit_penalty_percent,
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([buttons, [_back_button(owner_id)]]),
    )
    await query.answer()


async def _check_new_credit(update: Update, context: ECallbackContext, term: int):
    """Общие проверки экранов выдачи. Возвращает constants или None (alert уже показан)."""
    query = update.callback_query
    c = get_config(update.effective_chat.id).constants
    reason = None
    if not c.credit_enabled:
        reason = "feature_disabled"
    elif term not in c.credit_terms:
        reason = "invalid_term"
    elif get_action_block(context.db_session, context.game.id, context.tg_user.id, "overdue") == "jailed":
        reason = "jailed"
    elif get_open_credit(context.db_session, context.game.id, context.tg_user.id) is not None:
        reason = "already_open"
    if reason is not None:
        await query.answer(_error_text(reason), show_alert=True)
        return None
    return c


@ensure_game
async def handle_shop_credit_term_callback(update: Update, context: ECallbackContext):
    """Выбран срок: доступные суммы."""
    query = update.callback_query
    parts = _int_parts(query.data)
    term, owner_id = parts[-2], parts[-1]
    if await _reject_foreign_shop(query, owner_id):
        return
    if await _check_new_credit(update, context, term) is None:
        return

    options, reason, _limit = get_credit_options(context.db_session, context.game.id, context.tg_user.id)
    if not options:
        await query.answer(_error_text(reason), show_alert=True)
        return
    rate_bp = rate_to_bp(get_key_rate())
    rows = [
        [InlineKeyboardButton(
            CREDIT_AMOUNT_BUTTON.format(
                amount=amount, total=amount + calc_credit_interest(amount, rate_bp, term),
            ),
            callback_data=credit_amount_callback(term, amount, owner_id),
        )]
        for amount in options
    ]
    rows.append([_back_button(owner_id)])
    await query.edit_message_text(
        CREDIT_SELECT_AMOUNT.format(term=term), parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows),
    )
    await query.answer()


@ensure_game
async def handle_shop_credit_amount_callback(update: Update, context: ECallbackContext):
    """Выбрана сумма: подтверждение."""
    query = update.callback_query
    parts = _int_parts(query.data)
    term, amount, owner_id = parts[-3], parts[-2], parts[-1]
    if await _reject_foreign_shop(query, owner_id):
        return
    if await _check_new_credit(update, context, term) is None:
        return

    await _show_offer(update, context, term, amount, owner_id)


async def _show_offer(update, context, term, amount, owner_id, *, refresh=False):
    query = update.callback_query
    offer = get_credit_offer(
        context.db_session, context.game.id, context.tg_user.id, amount, term, _today(), rate_to_bp(get_key_rate()),
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            CREDIT_CONFIRM_BUTTON, callback_data=credit_take_callback(term, amount, owner_id, offer),
        )],
        [_back_button(owner_id)],
    ])
    await query.edit_message_text(
        CREDIT_CONFIRM.format(
            amount=amount,
            term=term,
            total=amount + offer.interest,
            interest=offer.interest,
            due=html_escape(_readable(date.fromordinal(offer.due_ordinal))),
        ),
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    if refresh:
        await query.answer(SHOP_QUOTE_CHANGED, show_alert=True)
    else:
        await query.answer()


@ensure_game
async def handle_shop_credit_take_callback(update: Update, context: ECallbackContext):
    """Подтверждение: выдать кредит."""
    query = update.callback_query
    # Старые кнопки дают пустой quote. Это всегда запрос нового расчёта.
    term, amount, *quote, owner_id = _int_parts(query.data)
    if await _reject_foreign_shop(query, owner_id):
        return
    success, reason, credit = open_credit(
        context.db_session, context.game.id, context.tg_user.id, amount, term, _today(),
        expected_quote=tuple(quote),
    )
    if reason == "stale_quote":
        await _show_offer(update, context, term, amount, owner_id, refresh=True)
        return
    if not success:
        await query.answer(_error_text(reason), show_alert=True)
        return
    await deliver_result(
        update,
        CREDIT_TAKEN.format(
            amount=credit.principal,
            total=get_debt_left(credit),
            due=html_escape(_readable(credit.due_on)),
        ),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[_back_button(owner_id)]]),
        toast="💸 Кредит выдан!",
    )


async def _refresh_current_credit(update, context, credit, owner_id):
    """Старое подтверждение могло относиться к другому кредиту."""
    days = get_config(update.effective_chat.id).constants.credit_extension_days
    text, keyboard = build_credit_view(context.db_session, credit, _today(), owner_id, days)
    await update.callback_query.answer(SHOP_QUOTE_CHANGED, show_alert=True)
    await update.callback_query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)


@ensure_game
async def handle_shop_credit_repay_callback(update: Update, context: ECallbackContext):
    """Кнопка «Погасить»: списать долг (или сколько есть) и сразу снять плашку."""
    query = update.callback_query
    *quote, owner_id = _int_parts(query.data)
    if await _reject_foreign_shop(query, owner_id):
        return
    success, reason, credit, paid = repay_credit(
        context.db_session, context.game.id, context.tg_user.id, _today(), expected_quote=tuple(quote),
    )
    if reason == "stale_quote":
        await _refresh_current_credit(update, context, credit, owner_id)
        return
    if not success:
        await query.answer(_error_text(reason), show_alert=True)
        return

    if reason == "repaid":
        text = CREDIT_REPAID.format(paid=paid)
    else:
        text = CREDIT_PARTIAL.format(paid=paid, left=get_debt_left(credit))
    await deliver_result(update, text, reply_markup=InlineKeyboardMarkup([[_back_button(owner_id)]]))
    if reason == "repaid":
        await sync_status_tags(
            context.bot, update.effective_chat.id, context.db_session,
            context.game.id, user_id=context.tg_user.id,
        )


@ensure_game
async def handle_shop_credit_extend_callback(update: Update, context: ECallbackContext):
    """Кнопка «Продлить»: экран подтверждения."""
    query = update.callback_query
    owner_id = _int_parts(query.data)[-1]
    if await _reject_foreign_shop(query, owner_id):
        return
    days = get_config(update.effective_chat.id).constants.credit_extension_days
    credit = get_open_credit(context.db_session, context.game.id, context.tg_user.id)
    reason = check_extension(credit, _today())
    if reason != "success":
        await query.answer(_error_text(reason), show_alert=True)
        return
    pay_now, added, due_on = get_extension_terms(credit, days, _today())
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            CREDIT_EXTEND_CONFIRM_BUTTON,
            callback_data=credit_extend_confirm_callback(owner_id, credit.id, days, pay_now, added, due_on),
        )],
        [_back_button(owner_id)],
    ])
    await query.edit_message_text(
        CREDIT_EXTEND_CONFIRM.format(
            days=days, pay=pay_now, added=added, due=html_escape(_readable(due_on)),
        ),
        parse_mode="HTML",
        reply_markup=keyboard,
    )
    await query.answer()


@ensure_game
async def handle_shop_credit_extend_confirm_callback(update: Update, context: ECallbackContext):
    """Подтверждение продления."""
    query = update.callback_query
    *quote, owner_id = _int_parts(query.data)
    if await _reject_foreign_shop(query, owner_id):
        return
    success, reason, credit, paid = extend_credit(
        context.db_session, context.game.id, context.tg_user.id, _today(), expected_quote=tuple(quote),
    )
    if reason == "stale_quote":
        await _refresh_current_credit(update, context, credit, owner_id)
        return
    if not success:
        await query.answer(_error_text(reason), show_alert=True)
        return
    await deliver_result(
        update,
        CREDIT_EXTENDED.format(
            due=_readable(credit.due_on), pay=paid, left=get_debt_left(credit),
        ),
        reply_markup=InlineKeyboardMarkup([[_back_button(owner_id)]]),
    )
