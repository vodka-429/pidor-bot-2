"""Tests for the keyboard under the daily result message."""
from datetime import timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select
from telegram import InlineKeyboardButton

from bot.app.models import Game, GameResult, RouletteTable, TGUser
from bot.handlers.game.commands import current_datetime
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.result_keyboard_service import (
    RESULT_BUTTONS,
    ROULETTE_OPEN_SPEC,
    ResultButtonSpec,
    build_result_keyboard,
    get_expiry_times,
    get_live_buttons,
    refresh_result_keyboard_after,
)

CHAT_ID = -1003932067905
TTL = GameConstants().reroll_timeout_minutes


def make_config(**overrides):
    return ChatConfig(chat_id=CHAT_ID, constants=GameConstants(**overrides))


def make_result(reroll_available=True, winner_id=29):
    return GameResult(
        game_id=3, winner_id=winner_id, year=2026, day=254,
        reroll_available=reroll_available,
    )


def callbacks(buttons):
    return [button.callback_data for button in buttons]


def keyboard_callbacks(keyboard):
    return callbacks(keyboard.inline_keyboard[0]) if keyboard else []


def test_both_buttons_live_right_after_send():
    now = current_datetime()
    buttons = get_live_buttons(make_result(), make_config(), sent_at=now, now=now)
    assert callbacks(buttons) == ["reroll_3_2026_254", "givecoins_3_2026_254_29"]


def test_used_reroll_leaves_only_give_coins():
    now = current_datetime()
    keyboard = build_result_keyboard(
        make_result(reroll_available=False), make_config(),
        sent_at=now, now=now + timedelta(minutes=1),
    )
    assert keyboard_callbacks(keyboard) == ["givecoins_3_2026_254_29"]


def test_give_coins_uses_current_winner_after_reroll():
    now = current_datetime()
    keyboard = build_result_keyboard(
        make_result(reroll_available=False, winner_id=7), make_config(), sent_at=now, now=now,
    )
    assert keyboard_callbacks(keyboard) == ["givecoins_3_2026_254_7"]


def test_all_buttons_expire_after_ttl():
    now = current_datetime()
    keyboard = build_result_keyboard(
        make_result(), make_config(), sent_at=now, now=now + timedelta(minutes=TTL),
    )
    assert keyboard is None


def test_aware_utc_sent_at_compares_with_moscow_now():
    now = current_datetime()
    sent_at_utc = now.astimezone(timezone.utc)
    almost = now + timedelta(minutes=TTL) - timedelta(seconds=1)
    assert len(get_live_buttons(make_result(), make_config(), sent_at_utc, almost)) == 2
    assert get_live_buttons(make_result(), make_config(), sent_at_utc, almost + timedelta(seconds=1)) == []


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"reroll_enabled": False}, ["givecoins_3_2026_254_29"]),
        ({"give_coins_enabled": False}, ["reroll_3_2026_254"]),
        ({"reroll_enabled": False, "give_coins_enabled": False}, []),
    ],
)
def test_disabled_flags_hide_buttons(overrides, expected):
    now = current_datetime()
    keyboard = build_result_keyboard(make_result(), make_config(**overrides), now, now)
    assert keyboard_callbacks(keyboard) == expected


def _spec(kind, ttl):
    return ResultButtonSpec(
        kind=kind,
        is_enabled=lambda constants: True,
        ttl_minutes=lambda constants: ttl,
        is_available=lambda game_result, constants, now: True,
        build=lambda game_result, config: InlineKeyboardButton(kind, callback_data=kind),
    )


def test_specs_with_different_ttl():
    specs = (_spec("short", 5), _spec("casino", 60))
    now = current_datetime()
    at_10_min = now + timedelta(minutes=10)
    assert callbacks(get_live_buttons(make_result(), make_config(), now, now, specs)) == ["short", "casino"]
    assert callbacks(get_live_buttons(make_result(), make_config(), now, at_10_min, specs)) == ["casino"]
    assert build_result_keyboard(make_result(), make_config(), now, now + timedelta(minutes=60), specs) is None


def test_expiry_times_are_unique_and_sorted():
    now = current_datetime()
    specs = (_spec("casino", 60), _spec("a", 5), _spec("b", 5))
    expiry = get_expiry_times(make_config(), now, specs)
    assert expiry == [now + timedelta(minutes=5), now + timedelta(minutes=60)]

    # Обе стандартные кнопки живут reroll_timeout_minutes - один момент.
    assert get_expiry_times(make_config(), now) == [now + timedelta(minutes=TTL)]
    assert [spec.kind for spec in RESULT_BUTTONS] == ["reroll", "givecoins", "roulette", "final_voting"]


def test_expiry_times_skip_disabled_buttons():
    now = current_datetime()
    config = make_config(reroll_enabled=False, give_coins_enabled=False)
    assert get_expiry_times(config, now) == []


@pytest.fixture
def db(mocker):
    engine = create_engine('sqlite://')
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        players = [TGUser(tg_id=i, first_name=f'Player{i}', username=f'player{i}') for i in (1, 2)]
        game = Game(chat_id=CHAT_ID, players=players)
        session.add(game)
        session.commit()
        result = GameResult(
            game_id=game.id, winner_id=players[0].id, year=2026, day=254,
            reroll_available=True,
        )
        session.add(result)
        session.commit()
        ids = (game.id, players[0].id, players[1].id)
    config = make_config()
    mocker.patch('bot.handlers.game.config.get_config', return_value=config)
    yield engine, ids
    engine.dispose()


def _bot(side_effect=None):
    bot = MagicMock()
    bot.edit_message_reply_markup = AsyncMock(side_effect=side_effect)
    return bot


async def _refresh(engine, bot, game_id, sent_at, day=254):
    await refresh_result_keyboard_after(
        bot, CHAT_ID, 18362, game_id, 2026, day, sent_at, 0,
        session_factory=lambda: Session(engine),
    )


@pytest.mark.asyncio
async def test_refresh_redraws_live_buttons(db):
    engine, (game_id, winner_id, _) = db
    with Session(engine) as session:
        result = session.exec(select(GameResult)).one()
        result.reroll_available = False
        session.add(result)
        session.commit()
    bot = _bot()

    await _refresh(engine, bot, game_id, current_datetime())

    kwargs = bot.edit_message_reply_markup.await_args.kwargs
    assert kwargs["chat_id"] == CHAT_ID
    assert kwargs["message_id"] == 18362
    assert keyboard_callbacks(kwargs["reply_markup"]) == [f"givecoins_{game_id}_2026_254_{winner_id}"]


@pytest.mark.asyncio
async def test_refresh_removes_keyboard_when_nothing_is_live(db):
    engine, (game_id, _, _) = db
    bot = _bot()

    await _refresh(engine, bot, game_id, current_datetime() - timedelta(minutes=TTL))

    assert bot.edit_message_reply_markup.await_args.kwargs["reply_markup"] is None


@pytest.mark.asyncio
async def test_refresh_swallows_bot_errors(db):
    engine, (game_id, _, _) = db
    bot = _bot(side_effect=Exception("Message to edit not found"))

    await _refresh(engine, bot, game_id, current_datetime() - timedelta(minutes=TTL))

    bot.edit_message_reply_markup.assert_awaited_once()


@pytest.mark.asyncio
async def test_refresh_without_game_result_does_nothing(db):
    engine, (game_id, _, _) = db
    bot = _bot()

    await _refresh(engine, bot, game_id, current_datetime(), day=1)

    bot.edit_message_reply_markup.assert_not_called()


# ---------------------------------------------------------------- казино

def test_casino_button_hidden_when_flag_off():
    now = current_datetime()
    keyboard = build_result_keyboard(make_result(), make_config(), now, now)
    assert all("rlopen" not in cb for row in keyboard.inline_keyboard for cb in callbacks(row))


def test_casino_button_in_separate_row_for_detached_result():
    now = current_datetime()
    keyboard = build_result_keyboard(make_result(), make_config(roulette_enabled=True), now, now)
    assert [callbacks(row) for row in keyboard.inline_keyboard] == [
        ["reroll_3_2026_254", "givecoins_3_2026_254_29"],
        ["rlopen_3_2026_254"],
    ]
    assert keyboard.inline_keyboard[1][0].text == "🎡 Открыть казино"


def test_casino_button_survives_the_hour_and_has_no_expiry_timer():
    now = current_datetime()
    config = make_config(roulette_enabled=True)
    after_reroll_ttl = now + timedelta(minutes=TTL + 1)
    keyboard = build_result_keyboard(make_result(), config, now, after_reroll_ttl)
    assert [callbacks(row) for row in keyboard.inline_keyboard] == [["rlopen_3_2026_254"]]
    assert build_result_keyboard(make_result(), config, now, now + timedelta(minutes=59)) is not None
    assert build_result_keyboard(make_result(), config, now, now + timedelta(days=3)) is not None
    assert get_expiry_times(config, now) == [now + timedelta(minutes=TTL)]
    casino_only = make_config(roulette_enabled=True, give_coins_enabled=False, reroll_enabled=False)
    assert get_expiry_times(casino_only, now) == []


def test_previous_draw_loses_button_as_soon_as_next_draw_runs(db):
    engine, (game_id, winner_id, _) = db
    config = make_config(roulette_enabled=True)
    now = current_datetime()
    with Session(engine) as session:
        old = session.exec(select(GameResult)).one()
        sent = now - timedelta(minutes=TTL + 1)
        assert build_result_keyboard(old, config, sent, now) is not None
        fresh = GameResult(game_id=game_id, winner_id=winner_id, year=old.year, day=old.day + 1)
        session.add(fresh)
        session.commit()
        assert build_result_keyboard(old, config, sent, now) is None
        assert any(b.callback_data.startswith("rlopen_") for b in get_live_buttons(fresh, config, now, now))


def test_explicit_casino_window_uses_draw_time_not_publication_time(db):
    engine, _ = db
    config = make_config(roulette_enabled=True, roulette_open_window_minutes=30)
    sent = current_datetime()
    with Session(engine) as session:
        result = session.exec(select(GameResult)).one()
        result.created_at = (sent - timedelta(seconds=20)).astimezone(timezone.utc).replace(tzinfo=None)
        session.commit()
        end = sent + timedelta(minutes=30, seconds=-20)
        assert build_result_keyboard(result, config, sent, end - timedelta(seconds=1)) is not None
        assert build_result_keyboard(result, config, sent, end) is None
        assert get_expiry_times(config, sent, game_result=result)[-1] == end


def test_casino_ttl_follows_config_window():
    config = make_config(roulette_enabled=True, roulette_open_window_minutes=30)
    now = current_datetime()
    assert ROULETTE_OPEN_SPEC.ttl_minutes(config.constants) == 30
    assert build_result_keyboard(make_result(), config, now, now + timedelta(minutes=31)) is None


def test_casino_only_button_when_others_disabled_fits_one_row():
    now = current_datetime()
    config = make_config(roulette_enabled=True, reroll_enabled=False, give_coins_enabled=False)
    keyboard = build_result_keyboard(make_result(), config, now, now)
    assert [callbacks(row) for row in keyboard.inline_keyboard] == [["rlopen_3_2026_254"]]


def test_casino_button_disappears_once_table_exists(db):
    engine, (game_id, winner_id, _) = db
    config = make_config(roulette_enabled=True)
    now = current_datetime()
    with Session(engine) as session:
        result = session.exec(select(GameResult)).one()
        keyboard = build_result_keyboard(result, config, now, now)
        assert f"rlopen_{game_id}_2026_254" in [
            cb for row in keyboard.inline_keyboard for cb in callbacks(row)
        ]
        session.add(RouletteTable(
            game_id=game_id, opener_id=winner_id, opened_year=2026, opened_day=254, status="spun"))
        session.commit()
        keyboard = build_result_keyboard(result, config, now, now)
        assert [callbacks(row) for row in keyboard.inline_keyboard] == [
            [f"reroll_{game_id}_2026_254", f"givecoins_{game_id}_2026_254_{winner_id}"],
        ]


def test_casino_button_hidden_while_another_table_is_open(db):
    engine, (game_id, winner_id, _) = db
    config = make_config(roulette_enabled=True, reroll_enabled=False, give_coins_enabled=False)
    now = current_datetime()
    with Session(engine) as session:
        session.add(RouletteTable(
            game_id=game_id, opener_id=winner_id, opened_year=2026, opened_day=253, status="open"))
        session.commit()
        result = session.exec(select(GameResult)).one()
        assert build_result_keyboard(result, config, now, now) is None


@pytest.mark.asyncio
async def test_refresh_after_reroll_ttl_keeps_casino_button(db):
    engine, (game_id, winner_id, _) = db
    bot = _bot()
    with patch_config(roulette_enabled=True):
        await _refresh(engine, bot, game_id, current_datetime() - timedelta(minutes=TTL))
    markup = bot.edit_message_reply_markup.await_args.kwargs["reply_markup"]
    assert [callbacks(row) for row in markup.inline_keyboard] == [[f"rlopen_{game_id}_2026_254"]]


def patch_config(**overrides):
    from unittest.mock import patch
    return patch('bot.handlers.game.config.get_config', return_value=make_config(**overrides))


@pytest.mark.asyncio
async def test_old_timer_never_brings_back_short_buttons_after_another_draw(db):
    engine, (game_id, winner_id, _) = db
    with Session(engine) as session:
        old = session.exec(select(GameResult)).one()
        session.add(GameResult(game_id=game_id, winner_id=winner_id, year=old.year, day=old.day + 1))
        session.commit()
    bot = _bot()
    await _refresh(engine, bot, game_id, current_datetime())
    bot.edit_message_reply_markup.assert_awaited_once_with(chat_id=CHAT_ID, message_id=18362, reply_markup=None)
