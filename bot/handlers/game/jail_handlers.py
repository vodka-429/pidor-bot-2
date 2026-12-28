"""Telegram handlers: «Участок» в /pidorshop, посадка, админский арест, залог и экран зека."""
import json
import logging
from html import escape as html_escape

from sqlmodel import select
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError

from bot.app.models import JAIL_REASON_CREDIT, KVItem, TGUser
from bot.handlers.game import jail_service
from bot.handlers.game.commands import current_datetime, ensure_game
from bot.handlers.game.config import get_config
from bot.handlers.game.deposit_service import get_open_deposit
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ, as_utc
from bot.handlers.game.telegram_title_service import sync_status_tags
from bot.handlers.game.text_static import (
    CREDIT_SHOP_DEBT_BUTTON,
    DEPOSIT_SHOP_NAME,
    JAIL_ADMIN_ANNOUNCEMENT,
    JAIL_ADMIN_BACK_BUTTON,
    JAIL_ADMIN_BUTTON,
    JAIL_ADMIN_CONFIRM_BUTTON,
    JAIL_ADMIN_NOBODY,
    JAIL_ADMIN_NEXT_DATE,
    JAIL_ADMIN_SCREEN,
    JAIL_ANNOUNCEMENT,
    JAIL_ANNOUNCEMENT_BAIL,
    JAIL_ANNOUNCEMENT_DEBT,
    JAIL_BAIL_BUTTON,
    JAIL_BAIL_DONE,
    JAIL_DRAW_RULE,
    JAIL_DUEL_RULE,
    JAIL_ERROR_ADMIN_COOLDOWN,
    JAIL_ERROR_ADMIN_LIMIT,
    JAIL_ERROR_DISABLED,
    JAIL_ERROR_FUNDS,
    JAIL_ERRORS,
    JAIL_OFFICER_CAN,
    JAIL_OFFICER_DONE,
    JAIL_OFFICER_EMPTY,
    JAIL_OFFICER_LINE,
    JAIL_OFFICER_NOBODY,
    JAIL_PRISONER_CREDIT,
    JAIL_PRISONER_CREDIT_OVERDUE,
    JAIL_PRISONER_HINT_BAIL,
    JAIL_PRISONER_HINT_DEBT,
    JAIL_PRISONER_LINE,
    JAIL_PRISONER_NET,
    JAIL_PRISONER_VIEW,
    JAIL_PRISONERS_EMPTY,
    JAIL_PRISONERS_HEADER,
    JAIL_PUT_BUTTON,
    JAIL_PUT_DONE,
    JAIL_REASON_TEXT,
    JAIL_SCREEN_HEADER,
    JAIL_SHOP_NAME,
    JAIL_YEAR_END_RULE,
    SHOP_ERROR_NOT_YOUR_SHOP,
)
from bot.utils import ECallbackContext

logger = logging.getLogger(__name__)

ADMIN_PAGE_SIZE = 40  # Telegram принимает не больше 100 кнопок на сообщение


async def _try_telegram(call, action: str) -> None:
    try:
        await call
    except Exception as error:
        logger.warning("Failed to %s: %s", action, error)


def jail_callback(owner_id: int) -> str:
    return f"shop_jail_{owner_id}"


def jail_put_callback(
    target_id: int, reason: str, cause_id: int, year: int, day: int, owner_id: int,
) -> str:
    return f"jail_put_{target_id}_{reason}_{cause_id}_{year}_{day}_{owner_id}"


def jail_bail_callback(sentence_id: int) -> str:
    return f"jail_bail_{sentence_id}"


def jail_admin_callback(owner_id: int) -> str:
    return f"jail_adm_{owner_id}"


def jail_admin_toggle_callback(target_id: int, owner_id: int) -> str:
    return f"jail_adm_t_{target_id}_{owner_id}"


def jail_admin_page_callback(page: int, owner_id: int) -> str:
    return f"jail_adm_p_{page}_{owner_id}"


def jail_admin_confirm_callback(owner_id: int) -> str:
    return f"jail_adm_ok_{owner_id}"


def _back_button(owner_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton("⬅️ Назад в магазин", callback_data=f"shop_back_{owner_id}")


def _is_listed(constants, username) -> bool:
    """Есть ли username в списке тех, кому доступен админский арест (регистр и @ не важны)."""
    allowed = {name.lstrip("@").lower() for name in constants.jail_admin_usernames}
    return bool(username) and username.lower() in allowed


def build_jail_view(db, game_id: int, user_id: int, owner_id: int, constants, today, username=None):
    """
    Экран участка: (текст HTML, клавиатура). Кнопки посадки видит только участковый.
    Кнопку админского ареста видят те, кто в jail_admin_usernames, а при пустом списке - все;
    права проверяются при нажатии.
    """
    def _name(uid: int) -> str:
        return jail_service.get_user_name(db, uid)

    def _short_name(uid: int) -> str:
        name = _name(uid)
        return name if len(name) <= 18 else name[:17] + "…"

    officer = jail_service.get_officer(db, game_id)
    lines = [
        JAIL_SCREEN_HEADER,
        "",
        JAIL_OFFICER_LINE.format(user=html_escape(_name(officer.user_id)))
        if officer is not None else JAIL_OFFICER_EMPTY,
        "",
    ]
    rows = []
    sentences = jail_service.get_active_sentences(db, game_id)
    if sentences:
        lines.append(JAIL_PRISONERS_HEADER)
    else:
        lines.append(JAIL_PRISONERS_EMPTY)
    for sentence in sentences:
        name = _name(sentence.user_id)
        lines.append(JAIL_PRISONER_LINE.format(
            user=html_escape(name), reason=JAIL_REASON_TEXT[sentence.reason],
        ))
        if sentence.reason != JAIL_REASON_CREDIT and sentence.user_id != user_id:
            rows.append([InlineKeyboardButton(
                JAIL_BAIL_BUTTON.format(user=name, price=constants.jail_bail_price),
                callback_data=jail_bail_callback(sentence.id),
            )])

    if officer is not None and officer.user_id == user_id:
        lines.append("")
        draw = jail_service.available_officer_draw(db, game_id)
        if draw is None:
            lines.append(JAIL_OFFICER_DONE)
        else:
            candidates = jail_service.get_jail_candidates(db, game_id, today)
            lines.append(JAIL_OFFICER_CAN if candidates else JAIL_OFFICER_NOBODY)
            for candidate in candidates:
                reason = JAIL_REASON_TEXT[candidate.reason]
                if candidate.fight_date is not None:
                    opponent = _short_name(candidate.opponent_id)
                    reason = f"🥊 {candidate.fight_date:%d.%m.%Y} против {opponent}"
                rows.append([InlineKeyboardButton(
                    JAIL_PUT_BUTTON.format(user=_short_name(candidate.user_id), reason=reason),
                    callback_data=jail_put_callback(
                        candidate.user_id, candidate.reason, candidate.cause_id, draw.year, draw.day, owner_id,
                    ),
                )])
    if not constants.jail_admin_usernames or _is_listed(constants, username):
        next_date = jail_service.get_admin_arrest_next_date(db, game_id, today)
        if next_date is None:
            rows.append([InlineKeyboardButton(JAIL_ADMIN_BUTTON, callback_data=jail_admin_callback(owner_id))])
        else:
            lines.extend(["", JAIL_ADMIN_NEXT_DATE.format(date=f"{next_date:%d.%m.%Y}")])
    rows.append([_back_button(owner_id)])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


def _draw_rule(db, sentence, constants) -> str:
    """Учесть и пропуск 30-го, и посадку после последнего розыгрыша года."""
    today = current_datetime().date()
    last_day = today.replace(month=12, day=31)
    rule = JAIL_DRAW_RULE
    if as_utc(sentence.expires_at).astimezone(MOSCOW_TZ).date() >= last_day:
        upcoming = jail_service.next_draw_date(db, sentence.game_id, today)
        if upcoming == last_day:
            rule = JAIL_YEAR_END_RULE
        elif upcoming < last_day:
            rule += f"\n{JAIL_YEAR_END_RULE}"
    if constants.duel_enabled:
        rule += f"\n{JAIL_DUEL_RULE}"
    return rule


def build_prisoner_view(
    db, game_id: int, user_id: int, owner_id: int, constants, *, balance: int, active_effects: dict,
):
    """Экран вместо магазина: (текст HTML, клавиатура) или None, если игрок не сидит."""
    sentence = jail_service.get_active_sentence(db, game_id, user_id)
    if sentence is None:
        return None
    until = as_utc(sentence.expires_at).astimezone(MOSCOW_TZ)
    buttons = []
    credit_info = ""
    debt = active_effects.get("credit_debt")
    if debt:
        template = JAIL_PRISONER_CREDIT_OVERDUE if active_effects["credit_overdue"] else JAIL_PRISONER_CREDIT
        credit_info = template.format(left=debt, due=html_escape(active_effects["credit_due"]))
        credit_info += JAIL_PRISONER_NET.format(net=balance - debt)
        buttons.append((CREDIT_SHOP_DEBT_BUTTON.format(left=debt), "credit"))
    text = JAIL_PRISONER_VIEW.format(
        reason=JAIL_REASON_TEXT[sentence.reason],
        draw_rule=_draw_rule(db, sentence, constants),
        until=f"{until:%d.%m %H:%M}",
        balance=balance,
        credit_info=credit_info,
    )
    if sentence.reason == JAIL_REASON_CREDIT:
        text += JAIL_PRISONER_HINT_DEBT
    else:
        text += JAIL_PRISONER_HINT_BAIL.format(price=constants.jail_bail_price)

    if get_open_deposit(db, game_id, user_id) is not None:
        buttons.append((DEPOSIT_SHOP_NAME, "deposit"))
    if constants.totalizator_enabled:
        from bot.handlers.game.totalizator_service import get_user_open_totalizators
        if get_user_open_totalizators(db, game_id, user_id):
            buttons.append(("🎰 Тотализатор", "totalizator"))
    buttons.append(("🏦 Банк", "bank"))
    buttons.append((JAIL_SHOP_NAME, "jail"))
    keys = [
        InlineKeyboardButton(label, callback_data=f"shop_{item}_{owner_id}")
        for label, item in buttons
    ]
    rows = [keys[index:index + 2] for index in range(0, len(keys), 2)]
    return text, InlineKeyboardMarkup(rows)


@ensure_game
async def handle_shop_jail_callback(update: Update, context: ECallbackContext):
    """Кнопка «Участок»."""
    query = update.callback_query
    owner_id = int(query.data.split("_")[-1])
    if query.from_user.id != owner_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return
    constants = get_config(update.effective_chat.id).constants
    if not constants.jail_enabled:
        await query.answer(JAIL_ERROR_DISABLED, show_alert=True)
        return
    text, keyboard = build_jail_view(
        context.db_session, context.game.id, context.tg_user.id, owner_id, constants,
        current_datetime().date(), username=query.from_user.username,
    )
    await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
    await query.answer()


@ensure_game
async def handle_jail_put_callback(update: Update, context: ECallbackContext):
    """Участковый сажает: объявление в чате с кнопкой залога."""
    query = update.callback_query
    _, _, target, reason, *reference, owner = query.data.split("_")
    target_id, owner_id = int(target), int(owner)
    if query.from_user.id != owner_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return
    constants = get_config(update.effective_chat.id).constants
    db = context.db_session
    success, code, sentence = jail_service.jail_player(
        db, context.game.id, context.tg_user.id, target_id, reason, current_datetime().date(),
        expected_case=tuple(map(int, reference)),  # Старые кнопки без основания только обновляют экран.
    )
    if not success:
        await query.answer(JAIL_ERRORS[code], show_alert=True)
        if code in ("stale_case", "draw_limit", "already_jailed", "not_officer"):
            text, keyboard = build_jail_view(
                db, context.game.id, context.tg_user.id, owner_id, constants,
                current_datetime().date(), username=query.from_user.username,
            )
            await _try_telegram(
                query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard), "refresh jail menu",
            )
        return

    text = JAIL_ANNOUNCEMENT.format(
        officer=html_escape(context.tg_user.full_username()),
        target=html_escape(jail_service.get_user_name(db, target_id)),
        reason=JAIL_REASON_TEXT[sentence.reason],
        draw_rule=_draw_rule(db, sentence, constants),
    )
    keyboard = None
    if sentence.reason == JAIL_REASON_CREDIT:
        text += JAIL_ANNOUNCEMENT_DEBT
    else:
        price = constants.jail_bail_price
        text += JAIL_ANNOUNCEMENT_BAIL.format(price=price)
        keyboard = InlineKeyboardMarkup([[InlineKeyboardButton(
            JAIL_BAIL_BUTTON.format(user=jail_service.get_user_name(db, target_id), price=price),
            callback_data=jail_bail_callback(sentence.id),
        )]])
    # Посадка уже в БД: сбой одного вызова Telegram не должен отменять остальные.
    await _try_telegram(query.edit_message_text(JAIL_PUT_DONE), "edit jail screen")
    await _try_telegram(query.answer(), "answer jail callback")
    await _try_telegram(
        update.effective_chat.send_message(text, parse_mode="HTML", reply_markup=keyboard),
        "announce sentence",
    )
    await _try_telegram(
        sync_status_tags(context.bot, update.effective_chat.id, db, context.game.id, user_id=target_id),
        "sync jail tag",
    )


async def _refresh_bail_view(query, context: ECallbackContext, constants) -> None:
    """Обновить участок или убрать неактуальные залоги из объявления об аресте."""
    markup = getattr(query.message, "reply_markup", None)
    if not markup:
        return
    callbacks = [button.callback_data or "" for row in markup.inline_keyboard for button in row]
    if query.data not in callbacks:
        return
    db, game_id = context.db_session, context.game.id
    # Залог в чужом магазине тоже публичный. Права и кнопки остаются у владельца экрана.
    back = next((data for data in callbacks if data.startswith("shop_back_")), None)
    if back is not None and constants.jail_enabled:
        owner_id = int(back.split("_")[-1])
        owner = db.exec(select(TGUser).where(TGUser.tg_id == owner_id)).first()
        if owner is not None:
            text, keyboard = build_jail_view(
                db, game_id, owner.id, owner_id, constants, current_datetime().date(), username=owner.username,
            )
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
            return

    # Два нажатия могут прийти со снимком одной и той же клавиатуры.
    live = {jail_bail_callback(s.id) for s in jail_service.get_active_sentences(db, game_id)}
    rows = []
    for row in markup.inline_keyboard:
        remaining = [
            button for button in row
            if not (button.callback_data or "").startswith("jail_bail_") or button.callback_data in live
        ]
        if remaining:
            rows.append(remaining)
    await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(rows) if rows else None)


@ensure_game
async def handle_jail_bail_callback(update: Update, context: ECallbackContext):
    """Залог: нажать может любой, кроме самого зека."""
    query = update.callback_query
    sentence_id = int(query.data.split("_")[-1])
    constants = get_config(update.effective_chat.id).constants
    db = context.db_session
    success, code, sentence = jail_service.pay_bail(
        db, context.game.id, sentence_id, context.tg_user.id, current_datetime().year,
    )
    if not success:
        text = (
            JAIL_ERROR_FUNDS.format(price=constants.jail_bail_price)
            if code == "insufficient_funds" else JAIL_ERRORS[code]
        )
        await query.answer(text, show_alert=True)
        if code in ("released", "feature_disabled"):
            await _try_telegram(_refresh_bail_view(query, context, constants), "refresh stale bail buttons")
        return
    target_id = sentence.user_id
    text = JAIL_BAIL_DONE.format(
        payer=html_escape(context.tg_user.full_username()),
        price=sentence.bail_amount,
        target=html_escape(jail_service.get_user_name(db, target_id)),
    )
    # Залог уже в БД: сбой одного вызова Telegram не должен отменять остальные.
    await _try_telegram(query.answer("💸 Залог внесён"), "answer bail callback")
    await _try_telegram(update.effective_chat.send_message(text, parse_mode="HTML"), "announce bail")
    await _try_telegram(
        sync_status_tags(context.bot, update.effective_chat.id, db, context.game.id, user_id=target_id),
        "sync tag after bail",
    )
    await _try_telegram(_refresh_bail_view(query, context, constants), "refresh bail buttons")


# ─── Админский арест ─────────────────────────────────────────────────────────

async def _is_chat_admin(bot, chat_id: int, tg_id: int) -> bool:
    """Администратор или владелец чата. Ошибка проверки = отказ."""
    try:
        member = await bot.get_chat_member(chat_id=chat_id, user_id=tg_id)
    except Exception as error:
        logger.warning("Failed to check admin status of %s in %s: %s", tg_id, chat_id, error)
        return False
    return member.status in ("creator", "administrator")


async def _check_admin_arrest(update: Update, context: ECallbackContext, owner_id: int):
    """
    Проверки на каждом шаге ареста: владелец экрана, флаг, права в Telegram, регистрация, лимит.

    Returns:
        constants или None, если отказано (alert уже показан).
    """
    query = update.callback_query
    if query.from_user.id != owner_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return None
    constants = get_config(update.effective_chat.id).constants
    if not constants.jail_enabled:
        await query.answer(JAIL_ERROR_DISABLED, show_alert=True)
        return None
    if constants.jail_admin_usernames:
        # username берём из самого нажатия, а не из БД: он может быть устаревшим
        if not _is_listed(constants, query.from_user.username):
            await query.answer(JAIL_ERRORS["admin_not_listed"], show_alert=True)
            return None
    elif not await _is_chat_admin(context.bot, update.effective_chat.id, query.from_user.id):
        await query.answer(JAIL_ERRORS["admin_only"], show_alert=True)
        return None
    db, game_id = context.db_session, context.game.id
    if not jail_service.is_registered(db, game_id, context.tg_user.id):
        await query.answer(JAIL_ERRORS["not_registered"], show_alert=True)
        return None
    next_date = jail_service.get_admin_arrest_next_date(db, game_id, current_datetime().date())
    if next_date is not None:
        await query.answer(JAIL_ERROR_ADMIN_COOLDOWN.format(date=f"{next_date:%d.%m}"), show_alert=True)
        return None
    return constants


def _get_admin_draft(context, chat_id: int):
    return context.db_session.exec(
        select(KVItem).where(
            KVItem.chat_id == chat_id, KVItem.key == f"jail_admin_{context.tg_user.tg_id}",
        )
    ).first()


def _save_admin_draft(context, chat_id: int, message_id: int, ids: list, page: int) -> None:
    draft = _get_admin_draft(context, chat_id)
    if draft is None:
        draft = KVItem(chat_id=chat_id, key=f"jail_admin_{context.tg_user.tg_id}", value="")
    draft.value = json.dumps({"message_id": message_id, "ids": ids, "page": page})
    context.db_session.add(draft)
    context.db_session.commit()


async def _load_admin_draft(update: Update, context: ECallbackContext):
    """Выбор с этого же экрана или None (alert уже показан)."""
    query = update.callback_query
    draft = _get_admin_draft(context, update.effective_chat.id)
    state = json.loads(draft.value) if draft is not None else None
    if state is None or state["message_id"] != query.message.message_id:
        await query.answer(JAIL_ERRORS["admin_stale"], show_alert=True)
        return None
    return state


def build_admin_arrest_view(players: list, selected: list, page: int, owner_id: int, max_targets: int):
    """Экран выбора: (текст HTML, клавиатура)."""
    back = [InlineKeyboardButton(JAIL_ADMIN_BACK_BUTTON, callback_data=jail_callback(owner_id))]
    if not players:
        return JAIL_ADMIN_NOBODY, InlineKeyboardMarkup([back])
    pages = (len(players) - 1) // ADMIN_PAGE_SIZE + 1
    page = min(max(page, 0), pages - 1)
    keys = [
        InlineKeyboardButton(
            f"{'✅' if player.id in selected else '▫️'} {player.full_username()}",
            callback_data=jail_admin_toggle_callback(player.id, owner_id),
        )
        for player in players[page * ADMIN_PAGE_SIZE:(page + 1) * ADMIN_PAGE_SIZE]
    ]
    rows = [keys[index:index + 2] for index in range(0, len(keys), 2)]
    arrows = []
    if page > 0:
        arrows.append(InlineKeyboardButton("◀️", callback_data=jail_admin_page_callback(page - 1, owner_id)))
    if page < pages - 1:
        arrows.append(InlineKeyboardButton("▶️", callback_data=jail_admin_page_callback(page + 1, owner_id)))
    if arrows:
        rows.append(arrows)
    rows.append([InlineKeyboardButton(
        JAIL_ADMIN_CONFIRM_BUTTON.format(count=len(selected)),
        callback_data=jail_admin_confirm_callback(owner_id),
    )])
    rows.append(back)
    text = JAIL_ADMIN_SCREEN.format(max=max_targets, count=len(selected))
    return text, InlineKeyboardMarkup(rows)


async def _show_admin_arrest(update: Update, context: ECallbackContext, constants, selected, page) -> None:
    """Сохранить выбор (без выбывших) и перерисовать экран."""
    query = update.callback_query
    owner_id = query.from_user.id
    players = jail_service.get_admin_targets(context.db_session, context.game.id)
    eligible = {player.id for player in players}
    selected = [user_id for user_id in selected if user_id in eligible]
    text, keyboard = build_admin_arrest_view(
        players, selected, page, owner_id, constants.jail_admin_max_targets,
    )
    # Сначала экран, потом черновик: «Посадить» берёт только тот выбор, который админ видит.
    try:
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
    except TelegramError as error:
        if "not modified" not in str(error).lower():
            raise
    _save_admin_draft(context, update.effective_chat.id, query.message.message_id, selected, page)


@ensure_game
async def handle_jail_admin_callback(update: Update, context: ECallbackContext):
    """Кнопка «Админский арест»: открыть список с пустым выбором."""
    query = update.callback_query
    constants = await _check_admin_arrest(update, context, int(query.data.split("_")[-1]))
    if constants is None:
        return
    await _show_admin_arrest(update, context, constants, [], 0)
    await query.answer()


@ensure_game
async def handle_jail_admin_toggle_callback(update: Update, context: ECallbackContext):
    """Отметить или снять игрока."""
    query = update.callback_query
    target_id, owner_id = (int(part) for part in query.data.split("_")[-2:])
    constants = await _check_admin_arrest(update, context, owner_id)
    if constants is None:
        return
    state = await _load_admin_draft(update, context)
    if state is None:
        return
    eligible = {p.id for p in jail_service.get_admin_targets(context.db_session, context.game.id)}
    selected = [user_id for user_id in state["ids"] if user_id in eligible]
    alert = None
    if target_id in selected:
        selected.remove(target_id)
    elif target_id not in eligible:
        alert = JAIL_ERRORS["admin_nobody"]
    elif len(selected) >= constants.jail_admin_max_targets:
        await query.answer(
            JAIL_ERROR_ADMIN_LIMIT.format(max=constants.jail_admin_max_targets), show_alert=True,
        )
        return
    else:
        selected.append(target_id)
    await _show_admin_arrest(update, context, constants, selected, state["page"])
    if alert:
        await query.answer(alert, show_alert=True)
    else:
        await query.answer()


@ensure_game
async def handle_jail_admin_page_callback(update: Update, context: ECallbackContext):
    """Листание списка, выбор сохраняется."""
    query = update.callback_query
    page, owner_id = (int(part) for part in query.data.split("_")[-2:])
    constants = await _check_admin_arrest(update, context, owner_id)
    if constants is None:
        return
    state = await _load_admin_draft(update, context)
    if state is None:
        return
    await _show_admin_arrest(update, context, constants, state["ids"], page)
    await query.answer()


@ensure_game
async def handle_jail_admin_confirm_callback(update: Update, context: ECallbackContext):
    """«Посадить»: одно объявление в чате с кнопкой залога на каждого."""
    query = update.callback_query
    constants = await _check_admin_arrest(update, context, int(query.data.split("_")[-1]))
    if constants is None:
        return
    state = await _load_admin_draft(update, context)
    if state is None:
        return
    db, game_id, chat_id = context.db_session, context.game.id, update.effective_chat.id
    success, code, sentences = jail_service.jail_by_admin(
        db, game_id, context.tg_user.id, state["ids"], current_datetime().date(),
    )
    if not success:
        if code == "admin_too_many":
            text = JAIL_ERROR_ADMIN_LIMIT.format(max=constants.jail_admin_max_targets)
        elif code == "admin_cooldown":
            next_date = jail_service.get_admin_arrest_next_date(db, game_id, current_datetime().date())
            text = JAIL_ERROR_ADMIN_COOLDOWN.format(date=f"{next_date:%d.%m}")
        else:
            text = JAIL_ERRORS[code]
        await query.answer(text, show_alert=True)
        return
    db.delete(_get_admin_draft(context, chat_id))
    db.commit()

    price = constants.jail_bail_price
    targets = [(sentence, jail_service.get_user_name(db, sentence.user_id)) for sentence in sentences]
    text = JAIL_ADMIN_ANNOUNCEMENT.format(
        admin=html_escape(context.tg_user.full_username()),
        names=", ".join(html_escape(name) for _, name in targets),
        draw_rule=_draw_rule(db, sentences[0], constants),
        price=price,
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            JAIL_BAIL_BUTTON.format(user=name, price=price),
            callback_data=jail_bail_callback(sentence.id),
        )]
        for sentence, name in targets
    ])
    target_ids = [sentence.user_id for sentence in sentences]
    # Посадка уже в БД: сбой одного вызова Telegram не должен отменять остальные.
    await _try_telegram(query.edit_message_text(JAIL_PUT_DONE), "edit jail screen")
    await _try_telegram(query.answer(), "answer jail callback")
    await _try_telegram(
        update.effective_chat.send_message(text, parse_mode="HTML", reply_markup=keyboard),
        "announce admin arrest",
    )
    for target_id in target_ids:
        await _try_telegram(
            sync_status_tags(context.bot, chat_id, db, game_id, user_id=target_id),
            "sync jail tag",
        )
