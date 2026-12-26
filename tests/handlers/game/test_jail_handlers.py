"""Участок в магазине, посадка и залог кнопками, экран зека, участок в /pidor."""
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    ChatBank,
    CoinDuel,
    Game,
    GamePlayer,
    JailSentence,
    OfficerTerm,
    PidorCoinTransaction,
    TGUser,
)
from bot.handlers.game import jail_handlers
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.shop_helpers import parse_shop_callback_data
from bot.handlers.game.text_static import JAIL_ERRORS, SHOP_ERROR_NOT_YOUR_SHOP

CHAT_ID = -1001
NOW = datetime(2026, 6, 17, 12, 0)
FAR = datetime(2099, 1, 1)


def _callbacks(markup):
    return [button.callback_data for row in markup.inline_keyboard for button in row]


@pytest.fixture
def jail(mocker):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    config = ChatConfig(chat_id=CHAT_ID, constants=GameConstants(jail_enabled=True))
    for module in ("jail_service", "credit_service"):
        mocker.patch(f"bot.handlers.game.{module}.get_config_by_game_id", return_value=config)
    mocker.patch.object(jail_handlers, "get_config", return_value=config)
    mocker.patch.object(jail_handlers, "current_datetime", return_value=NOW)
    sync = mocker.patch.object(jail_handlers, "sync_status_tags", new_callable=AsyncMock)

    with Session(engine) as session:
        game = Game(chat_id=CHAT_ID)
        session.add(game)
        session.commit()
        players = []
        for index in range(3):
            player = TGUser(tg_id=6000 + index, username=f"p{index}", first_name=f"P{index}")
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
            session.add(PidorCoinTransaction(
                game_id=game.id, user_id=player.id, amount=50, year=2026, reason="pidor_win",
            ))
            players.append(player)
        session.add(ChatBank(game_id=game.id, balance=0))
        session.add(OfficerTerm(
            game_id=game.id, user_id=players[0].id, week_start=date(2026, 6, 15), score=1,
        ))
        session.add(CoinDuel(
            game_id=game.id, challenger_id=players[1].id, target_id=players[2].id,
            created_year=2026, created_day=168, year=2026, day=168,
            challenger_stake=2, target_stake=2,
        ))
        session.commit()
        yield SimpleNamespace(session=session, game=game, players=players, config=config, sync=sync)


async def _press(handler, jail, data, player):
    query = MagicMock()
    query.data = data
    query.from_user.id = player.tg_id
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    update = SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(id=CHAT_ID, send_message=AsyncMock()),
    )
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=player, bot=MagicMock())
    await handler.__wrapped__(update, context)
    return query, update.effective_chat.send_message


def test_callback_formats():
    assert re.match(r'^jail_put_\d+_(duel|credit)_\d+$', jail_handlers.jail_put_callback(1, "duel", 2))
    assert re.match(r'^jail_bail_\d+$', jail_handlers.jail_bail_callback(3))
    assert parse_shop_callback_data(jail_handlers.jail_callback(5)) == ("jail", 5)


@pytest.mark.asyncio
async def test_officer_screen_has_jail_button_only_for_officer(jail):
    officer, challenger, other = jail.players
    put = jail_handlers.jail_put_callback(challenger.id, "duel", officer.tg_id)

    query, _ = await _press(
        jail_handlers.handle_shop_jail_callback, jail, jail_handlers.jail_callback(officer.tg_id), officer,
    )
    assert put in _callbacks(query.edit_message_text.call_args.kwargs["reply_markup"])

    query, _ = await _press(
        jail_handlers.handle_shop_jail_callback, jail, jail_handlers.jail_callback(other.tg_id), other,
    )
    markup = query.edit_message_text.call_args.kwargs["reply_markup"]
    assert _callbacks(markup) == [f"shop_back_{other.tg_id}"]


@pytest.mark.asyncio
async def test_put_and_bail(jail):
    officer, challenger, other = jail.players
    data = jail_handlers.jail_put_callback(challenger.id, "duel", officer.tg_id)

    foreign, _ = await _press(jail_handlers.handle_jail_put_callback, jail, data, other)
    foreign.answer.assert_awaited_once_with(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)

    _, send = await _press(jail_handlers.handle_jail_put_callback, jail, data, officer)
    sentence = jail.session.exec(select(JailSentence)).one()
    bail = jail_handlers.jail_bail_callback(sentence.id)
    assert _callbacks(send.call_args.kwargs["reply_markup"]) == [bail]

    own, send = await _press(jail_handlers.handle_jail_bail_callback, jail, bail, challenger)
    own.answer.assert_awaited_once_with(JAIL_ERRORS["self"], show_alert=True)
    send.assert_not_awaited()

    _, send = await _press(jail_handlers.handle_jail_bail_callback, jail, bail, other)
    send.assert_awaited_once()
    again, _ = await _press(jail_handlers.handle_jail_bail_callback, jail, bail, other)
    again.answer.assert_awaited_once_with(JAIL_ERRORS["released"], show_alert=True)
    assert jail.sync.await_count == 2


def test_prisoner_view_replaces_shop(jail):
    officer, challenger, _ = jail.players
    args = (jail.session, jail.game.id, challenger.id, challenger.tg_id, jail.config.constants)
    assert jail_handlers.build_prisoner_view(*args) is None

    jail.session.add(JailSentence(
        game_id=jail.game.id, user_id=challenger.id, officer_id=officer.id, reason="duel",
        jailed_on=date(2026, 6, 17), expires_at=FAR,
    ))
    jail.session.commit()
    text, markup = jail_handlers.build_prisoner_view(*args)

    assert "Ты сидишь" in text
    assert _callbacks(markup) == [f"shop_bank_{challenger.tg_id}", f"shop_jail_{challenger.tg_id}"]


@pytest.mark.asyncio
async def test_draw_excludes_prisoner_and_releases_him(mock_update, mock_context, mocker):
    from bot.handlers.game.commands import pidor_cmd

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    config = ChatConfig(chat_id=CHAT_ID, constants=GameConstants(jail_enabled=True))
    with Session(engine) as session:
        game = Game(chat_id=CHAT_ID)
        session.add(game)
        session.commit()
        players = [TGUser(tg_id=7000 + i, username=f"d{i}", first_name=f"D{i}") for i in range(3)]
        for player in players:
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
        session.add(JailSentence(
            game_id=game.id, user_id=players[1].id, officer_id=players[0].id, reason="duel",
            jailed_on=date(2026, 6, 17), expires_at=datetime.utcnow() + timedelta(hours=1),
        ))
        session.commit()

        for module in ("jail_service", "credit_service", "achievement_service"):
            mocker.patch(
                f"bot.handlers.game.{module}.get_config_by_game_id", return_value=config, create=True,
            )
        mocker.patch("bot.handlers.game.commands.get_config", return_value=config)
        mocker.patch("bot.handlers.game.commands.current_datetime", return_value=NOW)
        mocker.patch("bot.handlers.game.commands.get_missed_days_count", return_value=0)
        mocker.patch(
            "bot.handlers.game.changelog_service.send_current_changelog", new_callable=AsyncMock,
        )
        select_winner = mocker.patch(
            "bot.handlers.game.selection_service.select_winner_with_effects",
            return_value=MagicMock(
                winner=players[2], all_protected=False, had_immunity=False,
                had_double_chance=False, had_birthday_bonus=False, birthday_players=[],
            ),
        )
        mocker.patch("bot.handlers.game.game_effects_service.reset_double_chance")
        mocker.patch("bot.handlers.game.prediction_service.process_predictions", return_value=[])
        mocker.patch("bot.handlers.game.prediction_service.award_correct_predictions")
        mocker.patch("bot.handlers.game.roulette_service.spin_open_table", return_value=None)
        mocker.patch("bot.handlers.game.deposit_service.settle_matured_deposits", return_value=[])
        mocker.patch(
            "bot.handlers.game.achievement_service.check_and_award_achievements", return_value=[],
        )
        mocker.patch(
            "bot.handlers.game.achievement_service.is_first_game_of_month", return_value=False,
        )
        mocker.patch(
            "bot.handlers.game.economy_pilot_service.get_custom_victory_message",
            return_value="победа",
        )
        mocker.patch(
            "bot.handlers.game.telegram_title_service.sync_status_tags", new_callable=AsyncMock,
        )
        send_result = mocker.patch(
            "bot.handlers.game.commands.send_result_with_reroll_button", new_callable=AsyncMock,
        )
        mocker.patch("asyncio.sleep", new_callable=AsyncMock)
        mock_context.db_session = session
        mock_context.tg_user = players[0]
        mock_update.effective_chat.id = CHAT_ID

        await pidor_cmd(mock_update, mock_context)

        assert [p.id for p in select_winner.call_args.args[2]] == [players[0].id, players[2].id]
        assert session.exec(select(JailSentence)).one().release_reason == "served"
        assert "отсидел" in send_result.call_args.args[2]
