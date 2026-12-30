"""Tests for credit shop screens, callbacks and debtor restrictions in handlers."""
import json
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    ChatBank,
    CoinCredit,
    Game,
    GamePlayer,
    KVItem,
    PidorCoinTransaction,
    TGUser,
)
from bot.handlers.game import credit_handlers, economy_pilot_handlers
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.commands import (
    _serialize_totalizator_creation_state,
    handle_tot_bet_callback,
    handle_tot_create_callback,
    handle_totalizator_creation_text,
)
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.shop_helpers import (
    create_shop_keyboard,
    format_shop_menu_message,
    parse_shop_callback_data,
)
from bot.handlers.game.text_static import (
    CREDIT_BLOCK_OVERDUE,
    CREDIT_ERROR_ALREADY_EXTENDED,
    CREDIT_ERROR_ALREADY_OPEN,
    CREDIT_ERROR_DISABLED,
    CREDIT_ERROR_ONLY_INTEREST,
    SHOP_ERROR_NOT_YOUR_SHOP,
)

OWNER = 123456789


def _callbacks(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def _update(mock_update, data, user_id=OWNER):
    query = MagicMock()
    query.data = data
    query.from_user.id = user_id
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    mock_update.callback_query = query
    return query


def _config(**kwargs):
    return ChatConfig(chat_id=-1001, constants=GameConstants(**kwargs))


def _credit(**kwargs):
    values = dict(
        id=17, game_id=1, user_id=1, rate_bp=2100, term_days=7, principal=50, interest=5, penalty=0,
        principal_paid=0, interest_paid=0, penalty_paid=0,
        opened_date=date(2026, 6, 15), due_on=date(2026, 6, 22),
    )
    values.update(kwargs)
    return CoinCredit(**values)


def test_credit_callbacks_fit_telegram_limit():
    owner = 2 ** 52 - 1
    row_id = 2 ** 31 - 1
    due = _credit().due_on
    offer = credit_handlers.CreditOffer(2100, 10, due.toordinal(), row_id)
    callbacks = [
        credit_handlers.credit_take_callback(14, 50, owner, offer),
        credit_handlers.credit_repay_callback(owner, row_id, 100, 100),
        credit_handlers.credit_extend_confirm_callback(owner, row_id, 7, 10, 10, due),
    ]
    assert all(len(data.encode()) <= 64 for data in callbacks)
    assert parse_shop_callback_data(credit_handlers.credit_callback(OWNER)) == ("credit", OWNER)


def test_shop_button_visibility(mocker):
    mocker.patch("bot.handlers.game.shop_service.get_config", return_value=_config())
    assert f"shop_credit_{OWNER}" not in _callbacks(create_shop_keyboard(OWNER, -1001))
    with_debt = create_shop_keyboard(OWNER, -1001, {"credit_debt": 10})
    assert _callbacks(with_debt).count(f"shop_credit_{OWNER}") == 1

    mocker.patch(
        "bot.handlers.game.shop_service.get_config", return_value=_config(credit_enabled=True),
    )
    enabled = create_shop_keyboard(OWNER, -1001, {"credit_debt": 10})
    assert _callbacks(enabled).count(f"shop_credit_{OWNER}") == 1


@pytest.mark.parametrize("overdue_since, has_extend", [(None, True), (date(2026, 6, 22), False)])
def test_credit_view(mocker, overdue_since, has_extend):
    mocker.patch.object(credit_handlers, "get_balance", return_value=20)

    text, keyboard = credit_handlers.build_credit_view(
        MagicMock(), _credit(overdue_since=overdue_since), date(2026, 6, 16), OWNER, 7,
    )

    assert "<b>55</b>" in text
    assert ("Просрочка" in text) is (overdue_since is not None)
    assert credit_handlers.credit_repay_callback(OWNER, 17, 55, 20) in _callbacks(keyboard)
    assert (f"shop_credit_e_{OWNER}" in _callbacks(keyboard)) is has_extend


def test_credit_with_only_interest_left_offers_repayment_instead_of_extension(mocker):
    credit = _credit(principal_paid=50)
    mocker.patch.object(credit_handlers, "get_balance", return_value=5)

    text, keyboard = credit_handlers.build_credit_view(MagicMock(), credit, credit.opened_date, OWNER, 7)

    assert "проценты 5" in text
    assert credit_handlers.credit_repay_callback(OWNER, 17, 5, 5) in _callbacks(keyboard)
    assert credit_handlers.credit_extend_callback(OWNER) not in _callbacks(keyboard)


@pytest.fixture
def handler_context(mock_context, mock_game):
    mock_context.game = mock_game
    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = mock_game
    return mock_context


@pytest.mark.asyncio
async def test_foreign_shop_is_rejected(mock_update, handler_context, mocker):
    repay = mocker.patch.object(credit_handlers, "repay_credit")
    query = _update(mock_update, f"shop_credit_r_{OWNER}", user_id=5)

    await credit_handlers.handle_shop_credit_repay_callback(mock_update, handler_context)

    query.answer.assert_awaited_once_with(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
    repay.assert_not_called()


@pytest.mark.asyncio
async def test_disabled_credit_without_debt(mock_update, handler_context, mocker):
    mocker.patch.object(credit_handlers, "get_config", return_value=_config())
    mocker.patch.object(credit_handlers, "get_open_credit", return_value=None)
    query = _update(mock_update, f"shop_credit_{OWNER}")

    await credit_handlers.handle_shop_credit_callback(mock_update, handler_context)

    query.answer.assert_awaited_once_with(CREDIT_ERROR_DISABLED, show_alert=True)
    query.edit_message_text.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason, synced", [("repaid", True), ("partial", False)])
async def test_repay_removes_tag_only_when_fully_paid(mock_update, handler_context, mocker, reason, synced):
    credit = SimpleNamespace(
        principal=50, principal_paid=40, interest=5, interest_paid=0, penalty=0, penalty_paid=0,
    )
    mocker.patch.object(credit_handlers, "repay_credit", return_value=(True, reason, credit, 40))
    sync = mocker.patch.object(credit_handlers, "sync_status_tags", new_callable=AsyncMock)
    query = _update(mock_update, credit_handlers.credit_repay_callback(OWNER, 17, 55, 40))

    await credit_handlers.handle_shop_credit_repay_callback(mock_update, handler_context)

    query.edit_message_text.assert_awaited_once()
    assert sync.await_count == (1 if synced else 0)


# ─── Выдача и продление на реальной БД ───────────────────────────────────────

@pytest.fixture
def shop(mocker):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=-1001)
        user = TGUser(tg_id=OWNER, username="borrower", first_name="Borrower")
        session.add(game)
        session.add(user)
        session.commit()
        session.add(GamePlayer(game_id=game.id, user_id=user.id, is_active=True))
        session.add(PidorCoinTransaction(
            game_id=game.id, user_id=user.id, amount=100, year=2026, reason="pidor_win",
        ))
        session.add(ChatBank(game_id=game.id, balance=500))
        session.commit()

        config = _config(credit_enabled=True)
        mocker.patch("bot.handlers.game.credit_service.get_config_by_game_id", return_value=config)
        mocker.patch("bot.handlers.game.credit_service.get_key_rate", return_value=21.0)
        mocker.patch.object(credit_handlers, "get_config", return_value=config)
        mocker.patch.object(credit_handlers, "get_key_rate", return_value=21.0)
        mocker.patch.object(credit_handlers, "current_datetime", return_value=datetime(2026, 6, 15, 12, 0))
        yield SimpleNamespace(
            session=session,
            game=game,
            user=user,
            context=SimpleNamespace(db_session=session, game=game, tg_user=user, bot=MagicMock()),
        )


async def _press(handler, shop, data, user_id=OWNER):
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=-1001))
    query = _update(update, data, user_id)
    await handler.__wrapped__(update, shop.context)
    return query


def _wallet(shop):
    return get_balance(shop.session, shop.game.id, shop.user.id)


@pytest.mark.asyncio
async def test_take_handler_success_foreign_and_repeat(shop):
    handler = credit_handlers.handle_shop_credit_take_callback
    data = await _offer(shop)

    foreign = await _press(handler, shop, data, user_id=5)
    foreign.answer.assert_awaited_once_with(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
    assert _wallet(shop) == 100

    first = await _press(handler, shop, data)
    first.edit_message_text.assert_awaited_once()
    assert _wallet(shop) == 150

    second = await _press(handler, shop, data)
    second.answer.assert_awaited_once_with(CREDIT_ERROR_ALREADY_OPEN, show_alert=True)
    second.edit_message_text.assert_not_awaited()
    assert _wallet(shop) == 150
    assert len(shop.session.exec(select(CoinCredit)).all()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_old_extension_button_cannot_charge_the_last_interest(shop, confirm):
    await _take_offer(shop)
    credit = shop.session.exec(select(CoinCredit)).one()
    credit.principal_paid = credit.principal
    shop.session.add(credit)
    shop.session.commit()
    before = _wallet(shop)
    if confirm:
        handler = credit_handlers.handle_shop_credit_extend_confirm_callback
        data = f"shop_credit_e_ok_{OWNER}"
    else:
        handler = credit_handlers.handle_shop_credit_extend_callback
        data = credit_handlers.credit_extend_callback(OWNER)

    query = await _press(handler, shop, data)

    query.answer.assert_awaited_once_with(CREDIT_ERROR_ONLY_INTEREST, show_alert=True)
    query.edit_message_text.assert_not_awaited()
    assert _wallet(shop) == before


@pytest.mark.asyncio
async def test_extend_handlers_success_foreign_and_repeat(shop):
    await _take_offer(shop)
    handler = credit_handlers.handle_shop_credit_extend_confirm_callback

    preview = await _press(
        credit_handlers.handle_shop_credit_extend_callback, shop,
        credit_handlers.credit_extend_callback(OWNER),
    )
    preview.edit_message_text.assert_awaited_once()
    data = preview.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data

    foreign = await _press(handler, shop, data, user_id=5)
    foreign.answer.assert_awaited_once_with(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
    assert _wallet(shop) == 150

    first = await _press(handler, shop, data)
    first.edit_message_text.assert_awaited_once()
    assert _wallet(shop) == 145

    second = await _press(handler, shop, data)
    second.answer.assert_awaited_once_with(CREDIT_ERROR_ALREADY_EXTENDED, show_alert=True)
    assert _wallet(shop) == 145


# ─── Тотализатор и кредит ────────────────────────────────────────────────────

def _block(mocker, value):
    mocker.patch("bot.handlers.game.credit_service.get_credit_block", return_value=value)


def _plain_context(db_session):
    return SimpleNamespace(
        db_session=db_session,
        tg_user=SimpleNamespace(id=7, tg_id=OWNER),
        game=SimpleNamespace(id=11),
        bot=MagicMock(),
    )


@pytest.mark.asyncio
async def test_totalizator_creation_button_is_blocked(mock_update, mocker):
    _block(mocker, "overdue")
    context = _plain_context(MagicMock())
    query = _update(mock_update, f"tot_create_{OWNER}")

    await handle_tot_create_callback.__wrapped__(mock_update, context)

    query.answer.assert_awaited_once_with(CREDIT_BLOCK_OVERDUE, show_alert=True)
    query.edit_message_text.assert_not_awaited()
    context.db_session.add.assert_not_called()


@pytest.mark.asyncio
async def test_totalizator_bet_button_is_blocked(mock_update, mocker):
    _block(mocker, "overdue")
    db_session = MagicMock()
    db_session.exec.return_value.first.return_value = SimpleNamespace(
        status="open", deadline_year=2099, deadline_day=1, stake=10,
    )
    mocker.patch(
        "bot.handlers.game.commands.get_active_players", return_value=[SimpleNamespace(id=7)],
    )
    place = mocker.patch("bot.handlers.game.totalizator_service.place_bet")
    query = _update(mock_update, "tot_bet_5_yes")

    await handle_tot_bet_callback.__wrapped__(mock_update, _plain_context(db_session))

    query.answer.assert_awaited_once_with(CREDIT_BLOCK_OVERDUE, show_alert=True)
    place.assert_not_called()


@pytest.mark.asyncio
async def test_totalizator_is_available_with_open_credit(mock_update, mocker):
    _block(mocker, "open")
    db_session = MagicMock()
    db_session.exec.return_value.first.return_value = SimpleNamespace(
        status="open", deadline_year=2099, deadline_day=1, stake=10, option_yes="За", option_no="Против",
    )
    mocker.patch(
        "bot.handlers.game.commands.get_active_players", return_value=[SimpleNamespace(id=7)],
    )
    service = "bot.handlers.game.totalizator_service"
    mocker.patch(f"{service}.has_user_bet", return_value=False)
    mocker.patch(f"{service}.get_totalizator_bets", return_value=[])
    mocker.patch(f"{service}.format_totalizator_message", return_value="спор")
    mocker.patch("bot.handlers.game.coin_service.get_balance", return_value=10)
    place = mocker.patch(f"{service}.place_bet")
    _update(mock_update, "tot_bet_5_yes")

    await handle_tot_bet_callback.__wrapped__(mock_update, _plain_context(db_session))

    place.assert_called_once()


@pytest.mark.asyncio
async def test_totalizator_text_input_is_blocked(mocker):
    _block(mocker, "overdue")
    kv_item = KVItem(
        chat_id=-100, key=f"tot_create_{OWNER}", value=_serialize_totalizator_creation_state(42),
    )
    db_session = MagicMock()
    db_session.query.return_value.filter_by.return_value.one_or_none.return_value = kv_item
    create = mocker.patch("bot.handlers.game.totalizator_service.create_totalizator")
    message = SimpleNamespace(
        text="15 31.12.2099 Спор",
        reply_to_message=SimpleNamespace(message_id=42),
        reply_text=AsyncMock(),
    )
    update = SimpleNamespace(message=message, effective_chat=SimpleNamespace(id=-100))

    await handle_totalizator_creation_text.__wrapped__(update, _plain_context(db_session))

    message.reply_text.assert_awaited_once_with(CREDIT_BLOCK_OVERDUE)
    create.assert_not_called()
    db_session.delete.assert_called_once_with(kv_item)


# ─── Титул при просрочке ─────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("handler_name, data, draft_kind", [
    ("handle_shop_title_clear_callback", f"shop_title_clear_{OWNER}", None),
    ("handle_shop_title_confirm_callback", f"shop_title_confirm_{OWNER}", "telegram_title_confirm"),
    ("handle_shop_title_verify_callback", f"shop_title_verify_{OWNER}", "telegram_title_verify"),
])
async def test_title_changes_are_blocked_when_overdue(mock_update, mocker, handler_name, data, draft_kind):
    _block(mocker, "overdue")
    draft = SimpleNamespace(value=json.dumps({"kind": draft_kind, "title": "Барон"}))
    mocker.patch.object(economy_pilot_handlers, "_get_draft", return_value=draft)
    record = mocker.patch.object(economy_pilot_handlers, "record_telegram_title_purchase")
    clear = mocker.patch.object(economy_pilot_handlers, "clear_recorded_telegram_title")
    context = _plain_context(MagicMock())
    context.bot.get_chat_member = AsyncMock()
    context.bot.set_chat_member_tag = AsyncMock()
    context.bot.set_chat_administrator_custom_title = AsyncMock()
    query = _update(mock_update, data)

    await getattr(economy_pilot_handlers, handler_name).__wrapped__(mock_update, context)

    query.answer.assert_awaited_once_with(CREDIT_BLOCK_OVERDUE, show_alert=True)
    context.bot.get_chat_member.assert_not_awaited()
    context.bot.set_chat_member_tag.assert_not_awaited()
    context.bot.set_chat_administrator_custom_title.assert_not_awaited()
    record.assert_not_called()
    clear.assert_not_called()


@pytest.mark.parametrize("balance,overdue,debt_line,net_line", [
    (54, False, "💳 *В долг: 29* 🪙, вернуть до 9 января 2027", "🧾 Без долга: *25* 🪙"),
    (4, True, "🚨 *Просрочка: 29* 🪙", "🧾 Без долга: *\\-25* 🪙"),
])
def test_shop_menu_shows_debt_right_under_balance(balance, overdue, debt_line, net_line):
    effects = {'credit_debt': 29, 'credit_due': '9 января 2027', 'credit_overdue': overdue}
    lines = format_shop_menu_message(balance, -1001, "player", effects).split("\n")
    index = lines.index(f"💰 Баланс: *{balance}* 🪙")
    assert lines[index + 1:index + 3] == [debt_line, net_line]


def test_shop_menu_without_debt_has_no_credit_lines():
    text = format_shop_menu_message(54, -1001, "player", {})
    assert "долг" not in text.lower()


@pytest.mark.parametrize("enabled", [True, False])
def test_shop_button_shows_debt(monkeypatch, enabled):
    monkeypatch.setattr(
        "bot.handlers.game.shop_service.get_config", lambda chat_id: _config(credit_enabled=enabled),
    )
    markup = create_shop_keyboard(OWNER, -1001, {'credit_debt': 29})
    buttons = [button for row in markup.inline_keyboard for button in row]
    credit = [b.text for b in buttons if b.callback_data == f"shop_credit_{OWNER}"]
    assert credit == ["💳 Долг · 29 🪙"]


def test_credit_button_follows_deposit(monkeypatch):
    monkeypatch.setattr(
        "bot.handlers.game.shop_service.get_config",
        lambda chat_id: _config(credit_enabled=True, deposit_enabled=True),
    )
    callbacks = _callbacks(create_shop_keyboard(OWNER, -1001, {}))
    assert callbacks.index(f"shop_credit_{OWNER}") == callbacks.index(f"shop_deposit_{OWNER}") + 1


# Проверяем кнопки с экрана игрока, включая старые сообщения из второго окна магазина.
async def _credit_screen(shop):
    query = await _press(
        credit_handlers.handle_shop_credit_callback, shop, credit_handlers.credit_callback(OWNER),
    )
    return query.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard


async def _offer(shop, amount=50):
    query = await _press(
        credit_handlers.handle_shop_credit_amount_callback, shop,
        credit_handlers.credit_amount_callback(7, amount, OWNER),
    )
    return query.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data


async def _take_offer(shop, amount=50):
    data = await _offer(shop, amount)
    await _press(credit_handlers.handle_shop_credit_take_callback, shop, data)
    return data


@pytest.mark.asyncio
async def test_payment_never_exceeds_button_and_requires_fresh_choice(shop):
    from bot.handlers.game.coin_service import add_coins
    from bot.handlers.game.shop_service import spend_coins

    await _take_offer(shop)
    year = credit_handlers.current_datetime().year
    spend_coins(shop.session, shop.game.id, shop.user.id, _wallet(shop) - 2, year, "test_spend")
    button = (await _credit_screen(shop))[0][0]
    assert " 2 " in button.text
    add_coins(shop.session, shop.game.id, shop.user.id, 10, year, "achievement_test")
    query = await _press(credit_handlers.handle_shop_credit_repay_callback, shop, button.callback_data)
    assert _wallet(shop) == 12
    assert query.answer.await_args.kwargs["show_alert"]
    refreshed = query.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert " 12 " in refreshed.text
    await _press(credit_handlers.handle_shop_credit_repay_callback, shop, refreshed.callback_data)
    assert _wallet(shop) == 0
    add_coins(shop.session, shop.game.id, shop.user.id, 12, year, "test_income")
    await _press(credit_handlers.handle_shop_credit_repay_callback, shop, refreshed.callback_data)
    assert _wallet(shop) == 12  # Второе нажатие после пополнения не повторяет частичный платёж.


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["repay", "extend"])
async def test_old_credit_controls_cannot_spend_on_another_loan(shop, mocker, operation):
    from bot.handlers.game.credit_service import repay_credit

    mocker.patch.object(credit_handlers, "sync_status_tags", new_callable=AsyncMock)
    await _take_offer(shop, 10)
    keyboard = await _credit_screen(shop)
    if operation == "repay":
        old = keyboard[0][0].callback_data
        confirm = credit_handlers.handle_shop_credit_repay_callback
    else:
        preview = await _press(
            credit_handlers.handle_shop_credit_extend_callback, shop, keyboard[1][0].callback_data,
        )
        old = preview.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        confirm = credit_handlers.handle_shop_credit_extend_confirm_callback
    assert repay_credit(shop.session, shop.game.id, shop.user.id, credit_handlers._today())[0]
    await _take_offer(shop, 50)
    before = _wallet(shop)
    query = await _press(confirm, shop, old)
    assert _wallet(shop) == before
    assert query.answer.await_args.kwargs["show_alert"]
    active = shop.session.exec(select(CoinCredit).where(CoinCredit.status == "open")).one()
    assert active.principal == 50 and active.extended_on is None and active.principal_paid == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["rate", "date", "replay"])
async def test_issue_requires_current_quote(shop, change):
    from datetime import timedelta
    from bot.handlers.game.credit_service import repay_credit

    if change == "rate":
        credit_handlers.get_key_rate.return_value = 14.0
    offer = await _offer(shop)
    count = 0
    if change == "rate":
        credit_handlers.get_key_rate.return_value = 21.0
    elif change == "date":
        credit_handlers.current_datetime.return_value += timedelta(days=1)
    else:
        await _press(credit_handlers.handle_shop_credit_take_callback, shop, offer)
        assert repay_credit(shop.session, shop.game.id, shop.user.id, credit_handlers._today())[0]
        count = 1
    before = _wallet(shop)
    refreshed = await _press(credit_handlers.handle_shop_credit_take_callback, shop, offer)
    assert _wallet(shop) == before
    assert len(shop.session.exec(select(CoinCredit)).all()) == count
    assert refreshed.answer.await_args.kwargs["show_alert"]
    assert "<b>55</b>" in refreshed.edit_message_text.await_args.args[0]
    new = refreshed.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    assert new != offer
    await _press(credit_handlers.handle_shop_credit_take_callback, shop, new)
    assert _wallet(shop) == before + 50
    loan = shop.session.exec(select(CoinCredit).where(CoinCredit.status == "open")).one()
    assert loan.interest == 5
    assert loan.due_on == credit_handlers._today() + timedelta(days=7)


@pytest.mark.asyncio
@pytest.mark.parametrize("handler,data", [
    (credit_handlers.handle_shop_credit_take_callback, f"shop_credit_x_7_50_{OWNER}"),
    (credit_handlers.handle_shop_credit_repay_callback, f"shop_credit_r_{OWNER}"),
    (credit_handlers.handle_shop_credit_extend_confirm_callback, f"shop_credit_e_ok_{OWNER}"),
])
async def test_legacy_confirmation_only_refreshes_terms(shop, handler, data):
    if handler != credit_handlers.handle_shop_credit_take_callback:
        await _take_offer(shop)
    before = _wallet(shop)
    query = await _press(handler, shop, data)
    assert _wallet(shop) == before
    query.answer.assert_awaited_once_with(credit_handlers.SHOP_QUOTE_CHANGED, show_alert=True)
    keyboard = query.edit_message_text.await_args.kwargs["reply_markup"]
    assert data not in _callbacks(keyboard)


@pytest.mark.asyncio
async def test_repaying_a_loan_cannot_silently_change_the_opponents_stake(shop, mocker):
    from bot.app.models import CoinDuel
    from bot.handlers.game import duel_handlers as duel
    from bot.handlers.game.credit_service import repay_credit

    config = _config(duel_enabled=True)
    mocker.patch.object(duel, "get_config", return_value=config)
    mocker.patch.object(duel, "current_datetime", credit_handlers.current_datetime)
    mocker.patch("bot.handlers.game.duel_service.get_config_by_game_id", return_value=config)
    target = TGUser(tg_id=OWNER + 1, first_name="Opponent")
    session, game_id = shop.session, shop.game.id
    session.add(target)
    session.flush()
    session.add(GamePlayer(game_id=game_id, user_id=target.id, is_active=True))
    session.add(PidorCoinTransaction(
        game_id=game_id, user_id=target.id, amount=300, year=credit_handlers._today().year, reason="seed",
    ))
    session.commit()
    await _take_offer(shop)

    def twenty(query):
        rows = query.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard
        return next(button for row in rows for button in row if button.text.startswith("20 "))

    screen = await _press(duel.handle_shop_duel_target_callback, shop, duel.duel_target_callback(target.id, OWNER))
    old = twenty(screen)
    assert old.text == "20 против 40 🪙"
    assert repay_credit(session, game_id, shop.user.id, credit_handlers._today())[0]
    refreshed = await _press(duel.handle_shop_duel_stake_callback, shop, old.callback_data)
    assert session.exec(select(CoinDuel)).first() is None
    assert (_wallet(shop), get_balance(session, game_id, target.id)) == (95, 300)
    refreshed.answer.assert_awaited_once_with(credit_handlers.SHOP_QUOTE_CHANGED, show_alert=True)
    new = twenty(refreshed)
    assert new.text == "20 против 60 🪙"
    await _press(duel.handle_shop_duel_stake_callback, shop, new.callback_data)
    assert (_wallet(shop), get_balance(session, game_id, target.id)) == (75, 240)
    assert session.exec(select(CoinDuel)).one().target_stake == 60
