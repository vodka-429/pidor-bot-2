"""Tests for roulette Telegram handlers (callbacks, /roulette, pin, redraw, spin announcement)."""
import asyncio
import re
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    ChatBank,
    Game,
    GamePlayer,
    GameResult,
    PidorCoinTransaction,
    RouletteTable,
    TGUser,
)
from bot.handlers.game import roulette_handlers as rh
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.roulette_service import SpinResult
from bot.handlers.game.text_static import (
    ROULETTE_ERROR_DISABLED,
    ROULETTE_ERROR_INSUFFICIENT,
    ROULETTE_ERROR_WINDOW_CLOSED,
    ROULETTE_LOSERS_HEADER,
    ROULETTE_SPIN_FRAMES,
    ROULETTE_ZERO_TEXT,
)

CHAT_ID = -1001
_real_sleep = asyncio.sleep
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)


def _config(**overrides):
    values = {"roulette_enabled": True}
    values.update(overrides)
    return ChatConfig(chat_id=CHAT_ID, constants=GameConstants(**values))


@pytest.fixture(autouse=True)
def _clean_redraw_tasks():
    yield
    for task in list(rh._redraw_tasks.values()):
        task.cancel()
    rh._redraw_tasks.clear()


@pytest.fixture
def env():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=CHAT_ID)
        session.add(game)
        session.commit()
        session.refresh(game)
        players = []
        for index, amount in enumerate([100, 100, 3]):
            player = TGUser(tg_id=4000 + index, username=f"u{index}", first_name=f"U{index}")
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
            session.add(PidorCoinTransaction(
                game_id=game.id, user_id=player.id, amount=amount, year=2026, reason="seed"))
            players.append(player)
        session.add(ChatBank(game_id=game.id, balance=1000))
        session.commit()
        holder = {"config": _config()}
        with patch.object(rh, "get_config", side_effect=lambda chat_id: holder["config"]), \
                patch("bot.handlers.game.roulette_service.get_config_by_game_id",
                      side_effect=lambda db, gid: holder["config"]), \
                patch.object(rh, "current_datetime", return_value=NOW), \
                patch.object(rh, "_default_session_factory", side_effect=lambda: nullcontext(session)), \
                patch.object(rh, "ROULETTE_REDRAW_DELAY_SECONDS", 0.05):
            yield session, game, players, holder


def _bot():
    bot = MagicMock()
    bot.id = 777
    bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=500))
    bot.edit_message_text = AsyncMock()
    bot.delete_message = AsyncMock()
    bot.pin_chat_message = AsyncMock()
    bot.unpin_chat_message = AsyncMock()
    return bot


def _context(session, bot, user):
    return SimpleNamespace(db_session=session, bot=bot, tg_user=user)


def _callback_update(data):
    query = SimpleNamespace(
        data=data,
        answer=AsyncMock(),
        message=SimpleNamespace(date=NOW),
        edit_message_reply_markup=AsyncMock(),
    )
    chat = SimpleNamespace(id=CHAT_ID, send_message=AsyncMock())
    return SimpleNamespace(callback_query=query, effective_chat=chat, effective_message=None), query


def _open_table(session, game, players, message_id=500):
    table = RouletteTable(
        game_id=game.id, opener_id=players[0].id, opened_year=2026, opened_day=166, message_id=message_id)
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


async def _tap(env, player_index, data, bot=None):
    session, game, players, _ = env
    bot = bot or _bot()
    update, query = _callback_update(data)
    await rh.handle_roulette_callback(update, _context(session, bot, players[player_index]))
    return query, bot


def test_callback_patterns_match_dispatcher_regexes():
    from bot.handlers.game.roulette_view import build_table_keyboard
    pattern = re.compile(r'^rl_\d+_[a-z0-9]+$')
    for row in build_table_keyboard(123456, {}).inline_keyboard:
        for button in row:
            assert pattern.match(button.callback_data)
    assert re.match(r'^rlopen_\d+_\d+_\d+$', rh.open_callback_data(5, 2026, 166))
    assert len(rh.open_callback_data(2_147_483_647, 2026, 366)) <= 64


async def test_bet_toast_and_single_redraw_for_series(env):
    session, game, players, _ = env
    table = _open_table(session, game, players)
    bot = _bot()
    for _ in range(3):
        query, _ = await _tap(env, 0, f"rl_{table.id}_red", bot)
    first_text = query.answer.await_args.args[0]
    assert "Ставка 5" in first_text and "Красное" in first_text
    assert "баланс 85" in first_text and "15/50" in first_text
    assert query.answer.await_args.kwargs.get("show_alert") in (None, False)
    assert bot.edit_message_text.await_count == 0  # перерисовка с задержкой
    await asyncio.sleep(0.3)
    assert bot.edit_message_text.await_count == 1
    call = bot.edit_message_text.await_args
    assert call.kwargs["chat_id"] == CHAT_ID and call.kwargs["message_id"] == 500
    labels = [b.text for row in call.kwargs["reply_markup"].inline_keyboard for b in row]
    assert "🔴 · 15" in labels
    assert "Красное: u0 15" in call.args[0]


async def test_redraw_swallows_not_modified_and_retries_on_retry_after(env):
    from telegram.error import BadRequest, RetryAfter
    session, game, players, _ = env
    table = _open_table(session, game, players)
    bot = _bot()
    bot.edit_message_text = AsyncMock(side_effect=BadRequest("Message is not modified"))
    await _tap(env, 0, f"rl_{table.id}_red", bot)
    await asyncio.sleep(0.3)
    assert bot.edit_message_text.await_count == 1
    assert table.id not in rh._redraw_tasks

    bot2 = _bot()
    bot2.edit_message_text = AsyncMock(side_effect=[RetryAfter(0), None])
    with patch.object(rh.asyncio, "sleep", new=AsyncMock()):
        rh.schedule_table_redraw(bot2, CHAT_ID, table.id, delay=0)
        for _ in range(10):
            await _real_sleep(0)
    assert bot2.edit_message_text.await_count == 2


async def test_capped_bet_toast_is_explicit(env):
    session, game, players, _ = env
    table = _open_table(session, game, players)
    await _tap(env, 0, f"rl_{table.id}_c2")
    await _tap(env, 0, f"rl_{table.id}_n7")
    await _tap(env, 0, f"rl_{table.id}_c5")
    query, _ = await _tap(env, 0, f"rl_{table.id}_n7")
    text = query.answer.await_args.args[0]
    assert "Ставка уменьшена до 3" in text
    query, _ = await _tap(env, 0, f"rl_{table.id}_n7")
    assert query.answer.await_args.kwargs["show_alert"] is True
    assert "не больше 5" in query.answer.await_args.args[0]


async def test_bet_error_is_alert(env):
    session, game, players, _ = env
    table = _open_table(session, game, players)
    query, _ = await _tap(env, 2, f"rl_{table.id}_red")
    query.answer.assert_awaited_once_with(ROULETTE_ERROR_INSUFFICIENT, show_alert=True)


async def test_chip_is_persisted_and_used(env):
    session, game, players, _ = env
    table = _open_table(session, game, players)
    query, _ = await _tap(env, 0, f"rl_{table.id}_c10")
    assert "10" in query.answer.await_args.args[0]
    link = session.exec(select(GamePlayer).where(GamePlayer.user_id == players[0].id)).one()
    assert link.roulette_chip == 10
    query, _ = await _tap(env, 0, f"rl_{table.id}_black")
    assert "Ставка 10" in query.answer.await_args.args[0]
    query, _ = await _tap(env, 0, f"rl_{table.id}_c7")
    assert query.answer.await_args.kwargs["show_alert"] is True


async def test_my_bets_and_withdraw(env):
    session, game, players, _ = env
    table = _open_table(session, game, players)
    query, _ = await _tap(env, 0, f"rl_{table.id}_m")
    assert query.answer.await_args.kwargs["show_alert"] is True
    await _tap(env, 0, f"rl_{table.id}_red")
    await _tap(env, 0, f"rl_{table.id}_n3")
    query, _ = await _tap(env, 0, f"rl_{table.id}_m")
    text = query.answer.await_args.args[0]
    assert "Красное: 5" in text and "Всего 10" in text
    query, bot = await _tap(env, 0, f"rl_{table.id}_x")
    assert "10" in query.answer.await_args.args[0]
    assert get_balance(session, game.id, players[0].id) == 100
    query, _ = await _tap(env, 0, f"rl_{table.id}_x")
    assert query.answer.await_args.kwargs["show_alert"] is True


async def test_callback_on_closed_table_is_alert(env):
    session, game, players, _ = env
    table = _open_table(session, game, players)
    table.status = "spun"
    session.add(table)
    session.commit()
    query, _ = await _tap(env, 0, f"rl_{table.id}_red")
    assert query.answer.await_args.kwargs["show_alert"] is True
    query, _ = await _tap(env, 0, f"rl_{table.id}_m")
    assert query.answer.await_args.kwargs["show_alert"] is True


def _command_update():
    chat = SimpleNamespace(id=CHAT_ID, send_message=AsyncMock())
    return SimpleNamespace(effective_chat=chat, callback_query=None, effective_message=None)


def _fresh_result(session, game, players):
    result = GameResult(game_id=game.id, winner_id=players[0].id, year=2026, day=166)
    result.created_at = datetime.utcnow()
    session.add(result)
    session.commit()


async def test_roulette_cmd_opens_table_sends_and_pins(env):
    session, game, players, _ = env
    _fresh_result(session, game, players)
    bot = _bot()
    update = _command_update()
    await rh.roulette_cmd(update, _context(session, bot, players[0]))
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["parse_mode"] == "HTML"
    assert "бета" in bot.send_message.await_args.args[1]
    bot.pin_chat_message.assert_awaited_once_with(CHAT_ID, 500, disable_notification=True)
    table = session.exec(select(RouletteTable)).one()
    assert table.message_id == 500 and table.status == "open"


async def test_roulette_cmd_reposts_existing_table(env):
    session, game, players, _ = env
    table = _open_table(session, game, players, message_id=400)
    bot = _bot()
    await rh.roulette_cmd(_command_update(), _context(session, bot, players[1]))
    bot.delete_message.assert_awaited_once_with(CHAT_ID, 400)
    bot.send_message.assert_awaited_once()
    bot.pin_chat_message.assert_awaited_once_with(CHAT_ID, 500, disable_notification=True)
    session.refresh(table)
    assert table.message_id == 500
    assert len(session.exec(select(RouletteTable)).all()) == 1


async def test_pin_and_delete_failures_are_tolerated(env):
    session, game, players, _ = env
    table = _open_table(session, game, players, message_id=400)
    bot = _bot()
    bot.pin_chat_message = AsyncMock(side_effect=Exception("no rights"))
    bot.delete_message = AsyncMock(side_effect=Exception("gone"))
    await rh.roulette_cmd(_command_update(), _context(session, bot, players[0]))
    session.refresh(table)
    assert table.message_id == 500


async def test_roulette_cmd_refusals(env):
    session, game, players, holder = env
    bot = _bot()
    update = _command_update()
    await rh.roulette_cmd(update, _context(session, bot, players[0]))
    update.effective_chat.send_message.assert_awaited_once_with(ROULETTE_ERROR_WINDOW_CLOSED)
    bot.send_message.assert_not_awaited()

    holder["config"] = _config(roulette_enabled=False)
    update = _command_update()
    await rh.roulette_cmd(update, _context(session, bot, players[0]))
    update.effective_chat.send_message.assert_awaited_once_with(ROULETTE_ERROR_DISABLED)


async def test_open_callback_opens_table_and_redraws_result_keyboard(env):
    session, game, players, _ = env
    _fresh_result(session, game, players)
    bot = _bot()
    update, query = _callback_update(rh.open_callback_data(game.id, 2026, 166))
    sentinel = object()
    with patch.object(rh, "build_result_keyboard", return_value=sentinel):
        await rh.handle_roulette_open_callback(update, _context(session, bot, players[0]))
    bot.send_message.assert_awaited_once()
    bot.pin_chat_message.assert_awaited_once()
    query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=sentinel)
    assert session.exec(select(RouletteTable)).one().status == "open"


async def test_open_callback_refusal_is_alert(env):
    session, game, players, _ = env
    bot = _bot()
    update, query = _callback_update(rh.open_callback_data(game.id, 2026, 166))
    await rh.handle_roulette_open_callback(update, _context(session, bot, players[0]))
    query.answer.assert_awaited_once_with(ROULETTE_ERROR_WINDOW_CLOSED, show_alert=True)
    bot.send_message.assert_not_awaited()


def _pinned_update(from_id, pinned_id):
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=from_id),
        pinned_message=SimpleNamespace(message_id=pinned_id),
        delete=AsyncMock(),
    )
    return SimpleNamespace(
        effective_chat=SimpleNamespace(id=CHAT_ID), effective_message=message, callback_query=None,
    ), message


async def test_pinned_service_message_is_deleted_only_for_table(env):
    session, game, players, _ = env
    _open_table(session, game, players, message_id=500)
    bot = _bot()
    update, message = _pinned_update(777, 500)
    await rh.handle_pinned_service_message(update, _context(session, bot, players[0]))
    message.delete.assert_awaited_once()

    for from_id, pinned_id in ((777, 123), (555, 500)):
        update, message = _pinned_update(from_id, pinned_id)
        await rh.handle_pinned_service_message(update, _context(session, bot, players[0]))
        message.delete.assert_not_awaited()


# ---------------------------------------------------------------- spin announcement

def _spin(number, per_user, house_net, message_id=500, empty=False, bets_by_user=None):
    return SpinResult(
        table_id=1, message_id=message_id, number=number, per_user=per_user, house_net=house_net,
        loser_ids=[u for u, s, p in per_user if p < s], empty=empty,
        bets_by_user=bets_by_user or {},
    )


async def test_announce_plays_frames_then_result_and_unpins():
    bot = _bot()
    sleep = AsyncMock()
    spin = _spin(7, [(1, 10, 20), (2, 5, 0), (3, 4, 4)], house_net=-5)
    await rh.announce_roulette_spin(bot, CHAT_ID, spin, {1: "Вася", 2: "Петя<", 3: "Коля"}, sleep=sleep)
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.args[1] == ROULETTE_SPIN_FRAMES[0]
    edits = bot.edit_message_text.await_args_list
    assert len(edits) == 1 + (len(ROULETTE_SPIN_FRAMES) - 1) + 1
    assert "закрыт" in edits[0].args[0] and edits[0].kwargs["message_id"] == 500
    assert [e.args[0] for e in edits[1:-1]] == ROULETTE_SPIN_FRAMES[1:]
    final = edits[-1].args[0]
    assert "🔴" in final and "7" in final
    assert "Вася +10" in final
    assert ROULETTE_LOSERS_HEADER in final and "Петя&lt; −5" in final
    assert "При своих:" in final and "Коля" in final
    assert "Казино в минусе: −5" in final
    assert sleep.await_count == len(ROULETTE_SPIN_FRAMES)
    bot.unpin_chat_message.assert_awaited_once_with(CHAT_ID, message_id=500)


def test_final_text_lists_bets_per_player():
    spin = _spin(
        30, [(1, 30, 60), (2, 35, 20), (3, 5, 0), (4, 20, 10), (5, 6, 6), (6, 3, 3)], house_net=0,
        bets_by_user={
            1: {"red": 30},
            2: {"even": 10, "n8": 25},
            3: {"black": 5},
            4: {"n30": 5, "n7": 5, "n13": 5, "n29": 5},
            5: {"red": 6},
            6: {},
        },
    )
    text = rh._format_final_text(spin, {1: "d1rty", 2: "po<", 3: "kanst", 4: "nastya", 5: "even1", 6: "bare"})
    assert "d1rty +30 🪙 — 🔴 30" in text
    assert "po&lt; −15 🪙 — Чёт 10, <s>№8 25</s>" in text
    assert "kanst −5 🪙 — <s>⚫ 5</s>" in text
    assert "nastya −10 🪙 — <s>№7, 13, 29 по 5</s>, №30 5" in text
    assert "🤝 При своих:\neven1 — 🔴 6\nbare" in text


def test_final_text_without_bets_keeps_old_lines():
    spin = _spin(7, [(1, 10, 20), (2, 5, 0)], house_net=-5)
    text = rh._format_final_text(spin, {1: "A", 2: "B"})
    assert "A +10 🪙\n" in text + "\n" and " — " not in text


async def test_announce_zero_text():
    bot = _bot()
    spin = _spin(0, [(1, 10, 0)], house_net=10)
    await rh.announce_roulette_spin(bot, CHAT_ID, spin, {1: "Вася"}, sleep=AsyncMock())
    final = bot.edit_message_text.await_args_list[-1].args[0]
    assert ROULETTE_ZERO_TEXT in final and "🟢" in final
    assert "Казино в плюсе: +10" in final


async def test_announce_empty_table_closes_silently():
    bot = _bot()
    spin = _spin(None, [], house_net=0, empty=True)
    await rh.announce_roulette_spin(bot, CHAT_ID, spin, {}, sleep=AsyncMock())
    bot.send_message.assert_not_awaited()
    bot.unpin_chat_message.assert_awaited_once()


async def test_announce_never_raises_and_falls_back_to_plain_message():
    bot = _bot()
    bot.edit_message_text = AsyncMock(side_effect=Exception("boom"))
    bot.unpin_chat_message = AsyncMock(side_effect=Exception("no rights"))
    spin = _spin(5, [(1, 10, 0)], house_net=10)
    await rh.announce_roulette_spin(bot, CHAT_ID, spin, {1: "Вася"}, sleep=AsyncMock())
    assert bot.send_message.await_count == 2  # кадр 0 и итог отдельным сообщением

    bot.send_message = AsyncMock(side_effect=Exception("down"))
    await rh.announce_roulette_spin(bot, CHAT_ID, spin, {1: "Вася"}, sleep=AsyncMock())


async def test_announce_cancels_pending_redraw():
    bot = _bot()
    task = asyncio.create_task(asyncio.sleep(10))
    rh._redraw_tasks[1] = task
    await rh.announce_roulette_spin(bot, CHAT_ID, _spin(5, [(1, 5, 0)], 5), {1: "A"}, sleep=AsyncMock())
    await asyncio.sleep(0)
    assert task.cancelled() and 1 not in rh._redraw_tasks


# ---------------------------------------------------------------- bank screen

@pytest.mark.parametrize("reserve,expected", [(40, True), (0, False)])
async def test_bank_screen_shows_casino_reserve(mock_update, mock_context, mock_db_session, reserve, expected):
    from bot.handlers.game.commands import handle_shop_bank_callback
    owner_id = 123456
    game = MagicMock()
    game.id = 1
    game.chat_id = -100123456789
    mock_context.game = game
    mock_db_session.query.return_value.filter_by.return_value.one_or_none.return_value = game
    mock_update.effective_chat.id = game.chat_id
    query = MagicMock()
    query.from_user.id = owner_id  # владелец магазина из callback_data
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    mock_update.callback_query = query
    bank = MagicMock()
    bank.balance = 150
    query.data = f"shop_bank_{owner_id}"
    with patch("bot.handlers.game.transfer_service.get_or_create_chat_bank", return_value=bank), \
            patch("bot.handlers.game.roulette_service.get_roulette_reserve", return_value=reserve):
        await handle_shop_bank_callback(mock_update, mock_context)
    text = query.edit_message_text.call_args[1]["text"]
    assert ("В резерве казино: 40" in text) is expected
