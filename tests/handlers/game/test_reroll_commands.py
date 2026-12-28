"""Tests for reroll action buttons and callback handling."""

from datetime import timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.app.models import GameResult
from bot.handlers.game.config import ChatConfig, GameConstants


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize(
    ("reroll_enabled", "give_coins_enabled", "expected_callbacks"),
    [
        (True, True, ["reroll_3_2026_254", "givecoins_3_2026_254_29"]),
        (False, True, ["givecoins_3_2026_254_29"]),
        (True, False, ["reroll_3_2026_254"]),
        (False, False, []),
    ],
)
async def test_result_buttons_respect_feature_flags(
    mock_update,
    mock_context,
    mocker,
    reroll_enabled,
    give_coins_enabled,
    expected_callbacks,
):
    from bot.handlers.game.commands import send_result_with_reroll_button

    from bot.handlers.game.commands import current_datetime
    from bot.handlers.game.result_keyboard_service import get_expiry_times

    mock_context.game = MagicMock(id=3)
    game_result = GameResult(game_id=3, winner_id=29, year=2026, day=254, reroll_available=True)
    result_query = MagicMock()
    result_query.filter_by.return_value = result_query
    result_query.one.return_value = game_result
    mock_context.db_session.query.return_value = result_query

    # Telegram отдаёт message.date как aware UTC
    result_message = MagicMock(message_id=18362, date=current_datetime().astimezone(timezone.utc))
    mock_update.effective_chat.send_message = AsyncMock(return_value=result_message)
    config = ChatConfig(
        chat_id=mock_update.effective_chat.id,
        constants=GameConstants(
            reroll_enabled=reroll_enabled,
            give_coins_enabled=give_coins_enabled,
        ),
    )
    mocker.patch("bot.handlers.game.config.get_config", return_value=config)

    scheduled_coroutines = []

    def close_scheduled_coroutine(coroutine):
        scheduled_coroutines.append(coroutine)
        coroutine.close()

    mocker.patch(
        "bot.handlers.game.commands.asyncio.create_task",
        side_effect=close_scheduled_coroutine,
    )

    await send_result_with_reroll_button(
        mock_update, mock_context, "result", 2026, 254
    )

    reply_markup = mock_update.effective_chat.send_message.call_args.kwargs["reply_markup"]
    callbacks = (
        [button.callback_data for button in reply_markup.inline_keyboard[0]]
        if reply_markup
        else []
    )
    assert callbacks == expected_callbacks
    expected_tasks = len(get_expiry_times(config, result_message.date)) if expected_callbacks else 0
    assert len(scheduled_coroutines) == expected_tasks
    assert expected_tasks == (1 if expected_callbacks else 0)
    assert mock_context.db_session.commit.called is bool(expected_callbacks)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_disabled_reroll_callback_is_handled_without_service_call(
    mock_update, mock_context, mock_game, mocker
):
    from bot.handlers.game.commands import handle_reroll_callback

    mock_context.game = mock_game
    game_query = MagicMock()
    game_query.filter_by.return_value = game_query
    game_query.one_or_none.return_value = mock_game
    mock_context.db_session.query.return_value = game_query

    query = MagicMock()
    query.from_user.id = mock_context.tg_user.tg_id
    query.data = "reroll_1_2026_254"
    query.answer = AsyncMock()
    mock_update.callback_query = query

    config = ChatConfig(
        chat_id=mock_update.effective_chat.id,
        constants=GameConstants(reroll_enabled=False),
    )
    mocker.patch("bot.handlers.game.config.get_config", return_value=config)
    latest = mocker.patch("bot.handlers.game.result_keyboard_service.latest_draw")
    execute_reroll = mocker.patch("bot.handlers.game.reroll_service.execute_reroll")

    await handle_reroll_callback(mock_update, mock_context)

    query.answer.assert_awaited_once_with(
        "❌ Перевыборы отключены в этом чате",
        show_alert=True,
    )
    latest.assert_not_called()
    execute_reroll.assert_not_called()


async def _run_reroll_callback(mock_update, mock_context, mock_game, mocker, awarded, give_coins_enabled=True,
                               new_winner_id=7, coin_swap=None, constants_overrides=None):
    from bot.handlers.game.commands import handle_reroll_callback
    from bot.handlers.game.selection_service import SelectionResult

    mock_context.game = mock_game
    game_query = MagicMock()
    game_query.filter_by.return_value = game_query
    game_query.one_or_none.return_value = mock_game
    mock_context.db_session.query.return_value = game_query

    query = MagicMock()
    query.from_user.id = mock_context.tg_user.tg_id
    query.data = "reroll_1_2026_254"
    query.answer = AsyncMock()
    query.edit_message_reply_markup = AsyncMock()
    from bot.handlers.game.commands import current_datetime
    query.message.date = current_datetime().astimezone(timezone.utc)
    mock_update.callback_query = query
    mock_update.effective_chat.send_message = AsyncMock()

    config = ChatConfig(
        chat_id=mock_update.effective_chat.id,
        constants=GameConstants(
            reroll_enabled=True, give_coins_enabled=give_coins_enabled, **(constants_overrides or {})
        ),
    )
    # Состояние дня после перевыбора: кнопка перевыборов недоступна, пидор - новый.
    mocker.patch(
        "bot.handlers.game.result_keyboard_service.load_game_result",
        return_value=GameResult(game_id=1, winner_id=7, original_winner_id=5,
                                year=2026, day=254, reroll_available=False),
    )
    mocker.patch("bot.handlers.game.config.get_config", return_value=config)
    mocker.patch(
        "bot.handlers.game.result_keyboard_service.latest_draw",
        return_value=GameResult(game_id=1, winner_id=5, year=2026, day=254, reroll_available=True),
    )
    mocker.patch("bot.handlers.game.shop_service.can_afford", return_value=True)
    mocker.patch("bot.handlers.game.commands.get_active_players", return_value=[])
    mocker.patch("bot.handlers.game.economy_pilot_service.get_custom_victory_message", return_value=None)
    mocker.patch("bot.handlers.game.prediction_service.get_predictions_for_day", return_value=[])

    old_winner = MagicMock()
    old_winner.full_username.return_value = "OldGuy"
    new_winner = MagicMock(id=new_winner_id)
    new_winner.full_username.return_value = "NewGuy"
    selection = SelectionResult(
        winner=new_winner, had_immunity=False, had_double_chance=False, all_protected=False
    )
    mocker.patch(
        "bot.handlers.game.reroll_service.execute_reroll",
        return_value=(old_winner, new_winner, selection, awarded, coin_swap),
    )

    await handle_reroll_callback(mock_update, mock_context)
    mock_update.last_reroll_query = query
    mock_update.sent_texts = [c.args[0] for c in mock_update.effective_chat.send_message.await_args_list]
    return mock_update.sent_texts[0], new_winner


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_message_contains_achievements_block(mock_update, mock_context, mock_game, mocker):
    achievement = MagicMock(achievement_code="first_blood")
    awarded = [achievement]
    # user is resolved lazily; set after the winner mock is created
    new_winner = MagicMock()
    new_winner.full_username.return_value = "NewGuy"
    achievement.user = new_winner

    text, _ = await _run_reroll_callback(mock_update, mock_context, mock_game, mocker, awarded)

    assert "🎖️ Новые достижения:" in text
    assert "🏆 Достижение! NewGuy — 🩸 Первая кровь: +10 💰" in text
    assert text.index("Новые достижения") > text.index("пидор-койн(ов)")


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_message_has_no_achievements_block_when_none(mock_update, mock_context, mock_game, mocker):
    text, _ = await _run_reroll_callback(mock_update, mock_context, mock_game, mocker, [])

    assert "Новые достижения" not in text
    assert "{achievements_info}" not in text
    assert "ПЕРЕВЫБОРЫ" in text


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_keeps_give_coins_button(mock_update, mock_context, mock_game, mocker):
    await _run_reroll_callback(mock_update, mock_context, mock_game, mocker, [])

    query = mock_update.last_reroll_query
    query.edit_message_reply_markup.assert_awaited_once()
    reply_markup = query.edit_message_reply_markup.await_args.kwargs["reply_markup"]
    assert reply_markup is not None
    assert [b.callback_data for b in reply_markup.inline_keyboard[0]] == ["givecoins_1_2026_254_7"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_removes_keyboard_when_give_coins_disabled(mock_update, mock_context, mock_game, mocker):
    await _run_reroll_callback(mock_update, mock_context, mock_game, mocker, [], give_coins_enabled=False)

    query = mock_update.last_reroll_query
    query.edit_message_reply_markup.assert_awaited_once()
    assert query.edit_message_reply_markup.await_args.kwargs["reply_markup"] is None


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_message_regular_winner_line(mock_update, mock_context, mock_game, mocker):
    text, _ = await _run_reroll_callback(
        mock_update, mock_context, mock_game, mocker, [],
        constants_overrides={"coins_per_win": 10, "self_pidor_multiplier": 2},
    )

    assert "🎉 NewGuy: +10 пидор-койн(ов)" in text
    assert "Сам себе пидор!" not in text
    assert "{" not in text


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_message_self_pidor_line(mock_update, mock_context, mock_game, mocker):
    achievement = MagicMock(achievement_code="first_blood")
    achievement.user.full_username.return_value = "@testuser"

    text, _ = await _run_reroll_callback(
        mock_update, mock_context, mock_game, mocker, [achievement],
        new_winner_id=mock_context.tg_user.id,
        constants_overrides={"coins_per_win": 10, "self_pidor_multiplier": 2},
    )

    assert "🎉 Сам себе пидор! +20 пидор-койн(ов)" in text
    assert "NewGuy: +" not in text
    assert "{" not in text and "}" not in text
    assert text.index("Новые достижения") > text.index("Сам себе пидор!")
    # no swap -> only the announcement is sent
    assert len(mock_update.sent_texts) == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_reroll_self_pidor_sends_coin_swap_message(mock_update, mock_context, mock_game, mocker):
    rich = MagicMock()
    rich.full_username.return_value = "RichGuy"

    await _run_reroll_callback(
        mock_update, mock_context, mock_game, mocker, [],
        new_winner_id=mock_context.tg_user.id,
        coin_swap=(rich, 5, 100, 95),
        constants_overrides={"coins_per_win": 10, "self_pidor_multiplier": 2, "coin_swap_enabled": True},
    )

    assert len(mock_update.sent_texts) == 2
    swap_text = mock_update.sent_texts[1]
    assert "Перераспределение богатства" in swap_text
    assert "<b>NewGuy</b>: 5 → 100" in swap_text
    assert "<b>RichGuy</b>: 100 → 5" in swap_text
