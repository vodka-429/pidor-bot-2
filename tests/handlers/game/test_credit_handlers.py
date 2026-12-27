"""Tests for credit shop screens, callbacks and debtor restrictions in handlers."""
import json
import re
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
    CREDIT_BLOCK_OPEN,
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
        game_id=1, user_id=1, rate_bp=2100, term_days=7, principal=50, interest=5, penalty=0,
        principal_paid=0, interest_paid=0, penalty_paid=0,
        opened_date=date(2026, 6, 15), due_on=date(2026, 6, 22),
    )
    values.update(kwargs)
    return CoinCredit(**values)


def test_callback_patterns_do_not_overlap():
    patterns = [
        r'^shop_credit_\d+$', r'^shop_credit_t_\d+_\d+$', r'^shop_credit_a_\d+_\d+_\d+$',
        r'^shop_credit_x_\d+_\d+_\d+$', r'^shop_credit_r_\d+$', r'^shop_credit_e_\d+$',
        r'^shop_credit_e_ok_\d+$',
    ]
    callbacks = [
        credit_handlers.credit_callback(OWNER),
        credit_handlers.credit_term_callback(7, OWNER),
        credit_handlers.credit_amount_callback(7, 50, OWNER),
        credit_handlers.credit_take_callback(7, 50, OWNER),
        credit_handlers.credit_repay_callback(OWNER),
        credit_handlers.credit_extend_callback(OWNER),
        credit_handlers.credit_extend_confirm_callback(OWNER),
    ]
    for index, callback in enumerate(callbacks):
        assert [i for i, p in enumerate(patterns) if re.match(p, callback)] == [index]
    assert parse_shop_callback_data(callbacks[0]) == ("credit", OWNER)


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
    assert f"shop_credit_r_{OWNER}" in _callbacks(keyboard)
    assert (f"shop_credit_e_{OWNER}" in _callbacks(keyboard)) is has_extend


def test_credit_with_only_interest_left_offers_repayment_instead_of_extension(mocker):
    credit = _credit(principal_paid=50)
    mocker.patch.object(credit_handlers, "get_balance", return_value=5)

    text, keyboard = credit_handlers.build_credit_view(MagicMock(), credit, credit.opened_date, OWNER, 7)

    assert "проценты 5" in text
    assert credit_handlers.credit_repay_callback(OWNER) in _callbacks(keyboard)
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
    query = _update(mock_update, f"shop_credit_r_{OWNER}")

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
    data = credit_handlers.credit_take_callback(7, 50, OWNER)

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
    await _press(
        credit_handlers.handle_shop_credit_take_callback, shop,
        credit_handlers.credit_take_callback(7, 50, OWNER),
    )
    credit = shop.session.exec(select(CoinCredit)).one()
    credit.principal_paid = credit.principal
    shop.session.add(credit)
    shop.session.commit()
    before = _wallet(shop)
    if confirm:
        handler = credit_handlers.handle_shop_credit_extend_confirm_callback
        data = credit_handlers.credit_extend_confirm_callback(OWNER)
    else:
        handler = credit_handlers.handle_shop_credit_extend_callback
        data = credit_handlers.credit_extend_callback(OWNER)

    query = await _press(handler, shop, data)

    query.answer.assert_awaited_once_with(CREDIT_ERROR_ONLY_INTEREST, show_alert=True)
    query.edit_message_text.assert_not_awaited()
    assert _wallet(shop) == before


@pytest.mark.asyncio
async def test_extend_handlers_success_foreign_and_repeat(shop):
    await _press(
        credit_handlers.handle_shop_credit_take_callback, shop,
        credit_handlers.credit_take_callback(7, 50, OWNER),
    )
    handler = credit_handlers.handle_shop_credit_extend_confirm_callback
    data = credit_handlers.credit_extend_confirm_callback(OWNER)

    preview = await _press(
        credit_handlers.handle_shop_credit_extend_callback, shop,
        credit_handlers.credit_extend_callback(OWNER),
    )
    preview.edit_message_text.assert_awaited_once()

    foreign = await _press(handler, shop, data, user_id=5)
    foreign.answer.assert_awaited_once_with(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
    assert _wallet(shop) == 150

    first = await _press(handler, shop, data)
    first.edit_message_text.assert_awaited_once()
    assert _wallet(shop) == 145

    second = await _press(handler, shop, data)
    second.answer.assert_awaited_once_with(CREDIT_ERROR_ALREADY_EXTENDED, show_alert=True)
    assert _wallet(shop) == 145


# ─── Тотализатор с открытым кредитом ─────────────────────────────────────────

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
    _block(mocker, "open")
    context = _plain_context(MagicMock())
    query = _update(mock_update, f"tot_create_{OWNER}")

    await handle_tot_create_callback.__wrapped__(mock_update, context)

    query.answer.assert_awaited_once_with(CREDIT_BLOCK_OPEN, show_alert=True)
    query.edit_message_text.assert_not_awaited()
    context.db_session.add.assert_not_called()


@pytest.mark.asyncio
async def test_totalizator_bet_button_is_blocked(mock_update, mocker):
    _block(mocker, "open")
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

    query.answer.assert_awaited_once_with(CREDIT_BLOCK_OPEN, show_alert=True)
    place.assert_not_called()


@pytest.mark.asyncio
async def test_totalizator_text_input_is_blocked(mocker):
    _block(mocker, "open")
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

    message.reply_text.assert_awaited_once_with(CREDIT_BLOCK_OPEN)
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
