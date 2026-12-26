"""Tests for credit shop screens and callbacks."""
import re
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.app.models import CoinCredit
from bot.handlers.game import credit_handlers
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.shop_helpers import create_shop_keyboard, parse_shop_callback_data
from bot.handlers.game.text_static import CREDIT_ERROR_DISABLED, SHOP_ERROR_NOT_YOUR_SHOP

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
    sync = mocker.patch.object(credit_handlers, "sync_debtor_tags", new_callable=AsyncMock)
    query = _update(mock_update, f"shop_credit_r_{OWNER}")

    await credit_handlers.handle_shop_credit_repay_callback(mock_update, handler_context)

    query.edit_message_text.assert_awaited_once()
    assert sync.await_count == (1 if synced else 0)
