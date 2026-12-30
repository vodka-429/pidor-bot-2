"""Итог проведённой операции доходит до игрока при сбоях Telegram."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import BadRequest, TimedOut

from bot.handlers.game import result_delivery
from bot.handlers.game.result_delivery import deliver_result, safe_answer


@pytest.fixture
def update():
    return SimpleNamespace(
        callback_query=SimpleNamespace(answer=AsyncMock(), edit_message_text=AsyncMock()),
        effective_chat=SimpleNamespace(id=-1001, send_message=AsyncMock()),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('kwargs, args, answer_kwargs', [
    ({}, (), {}),
    ({'toast': 'Готово'}, ('Готово',), {}),
    ({'toast': 'Готово', 'show_alert': True}, ('Готово',), {'show_alert': True}),
])
async def test_success_edits_message_only(update, kwargs, args, answer_kwargs):
    assert await deliver_result(update, 'итог', parse_mode='HTML', **kwargs)
    update.callback_query.answer.assert_awaited_once_with(*args, **answer_kwargs)
    update.callback_query.edit_message_text.assert_awaited_once_with('итог', parse_mode='HTML')
    update.effective_chat.send_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('error', [
    TimedOut(), BadRequest('Query is too old and response timeout expired or query id is invalid'),
])
async def test_failed_answer_does_not_hide_result(update, error):
    update.callback_query.answer.side_effect = error
    assert await deliver_result(update, 'итог', toast='Готово')
    update.callback_query.edit_message_text.assert_awaited_once_with('итог')


@pytest.mark.asyncio
async def test_failed_edit_sends_new_message(update):
    update.callback_query.edit_message_text.side_effect = TimedOut()
    assert await deliver_result(update, text='итог', parse_mode='MarkdownV2', reply_markup='kb')
    update.effective_chat.send_message.assert_awaited_once_with(
        text='итог', parse_mode='MarkdownV2', reply_markup='kb',
    )


@pytest.mark.asyncio
async def test_unchanged_message_is_not_duplicated(update):
    update.callback_query.edit_message_text.side_effect = BadRequest('Message is not modified: same content')
    assert await deliver_result(update, 'итог')
    update.effective_chat.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_total_failure_is_reported_without_exception(update):
    update.callback_query.answer.side_effect = TimedOut()
    update.callback_query.edit_message_text.side_effect = TimedOut()
    update.effective_chat.send_message.side_effect = TimedOut()
    assert not await deliver_result(update, 'итог')


@pytest.mark.asyncio
async def test_hanging_calls_are_cut_off(update, mocker):
    async def hang(*args, **kwargs):
        await asyncio.Event().wait()

    mocker.patch.object(result_delivery, 'TELEGRAM_CALL_TIMEOUT', 0.01)
    update.callback_query.answer.side_effect = hang
    update.callback_query.edit_message_text.side_effect = hang
    assert not await safe_answer(update.callback_query)
    assert await deliver_result(update, 'итог')
    update.effective_chat.send_message.assert_awaited_once_with('итог')


def test_timeouts_fit_into_the_watchdog_limit():
    from bot.polling_health import WatchedSequentialUpdateProcessor

    stall_timeout = WatchedSequentialUpdateProcessor()._stall_timeout
    assert result_delivery.TELEGRAM_CALL_TIMEOUT * 3 < stall_timeout
