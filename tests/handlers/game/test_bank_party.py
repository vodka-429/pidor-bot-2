from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    BankParty, BankPartyGuest, ChatBank, Game, GamePlayer, GamePlayerEffect, GameResult,
    PidorCoinTransaction, TGUser,
)
from bot.handlers.game import bank_party_handlers as handlers
from bot.handlers.game import bank_party_service as service
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.commands import pidor_cmd
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ


@pytest.fixture
def env(mocker):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        players = [TGUser(tg_id=i, first_name=f"P<{i}>", username=None if i > 1 else "boss") for i in range(1, 6)]
        game = Game(chat_id=-1, players=players)
        db.add(game)
        db.commit()
        for player in players:
            db.add(GamePlayerEffect(game_id=game.id, user_id=player.id))
        db.add(ChatBank(game_id=game.id, balance=1389))
        db.commit()
        config = ChatConfig(chat_id=-1, constants=GameConstants(
            bank_party_enabled=True, bank_party_usernames=["@Boss"], changelog_enabled=False,
            achievements_enabled=False, birthday_enabled=False, reroll_enabled=False,
            give_coins_enabled=False, game_result_time_delay=0,
        ))
        for target in (
            "bot.handlers.game.bank_party_handlers.get_config", "bot.handlers.game.commands.get_config",
            "bot.handlers.game.config.get_config", "bot.handlers.game.changelog_service.get_config",
        ):
            mocker.patch(target, return_value=config)
        mocker.patch.object(handlers, "BANK_PARTY_FRAME_DELAY", 0)
        mocker.patch("bot.handlers.game.bank_party_handlers.current_datetime", return_value=datetime(2027, 1, 1))
        schedule = mocker.patch.object(handlers, "schedule_finish")
        mocker.patch(
            "bot.handlers.game.commands.current_datetime", return_value=datetime(2027, 1, 1, 12, tzinfo=MOSCOW_TZ),
        )
        chat = SimpleNamespace(id=-1, send_message=AsyncMock(return_value=SimpleNamespace(message_id=77)))
        update = SimpleNamespace(
            effective_chat=chat, effective_user=SimpleNamespace(username="boss"),
            message=SimpleNamespace(reply_markdown_v2=AsyncMock(), is_from_offline=None),
        )
        context = SimpleNamespace(db_session=db, tg_user=players[0], game=game, bot=AsyncMock())
        yield SimpleNamespace(db=db, game=game, players=players, config=config, chat=chat,
                              update=update, context=context, engine=engine, schedule=schedule)
    engine.dispose()


def expire(db):
    for party in db.exec(select(BankParty)).all():
        party.ends_at = datetime(2020, 1, 1)
        db.add(party)
    db.commit()


def settle(db, game_id, year):
    expire(db)
    return service.settle_party(db, game_id, year)


def bank_balance(env):
    return env.db.exec(select(ChatBank)).one().balance


@pytest.mark.parametrize("pot,weights", [
    (500, [1]), (500, [1, 2] * 13), (5, [1] * 5), (500, [2] * 500),
])
def test_split_gives_everything_and_at_least_one(pot, weights):
    shares = service.split_pot(pot, weights)
    assert len(shares) == len(weights)
    assert sum(shares) == pot
    assert min(shares) >= 1


def test_split_edge_cases():
    assert service.split_pot(500, []) == []
    assert sorted(service.split_pot(2, [1, 2, 1, 2])) == [0, 0, 1, 1]


def join(env, player, party, choice="wall"):
    return service.join_party(env.db, env.game.id, player.id, party.id, choice)


def test_fallen_dancer_gets_nothing_and_pot_is_shared(env, mocker):
    falls = mocker.patch.object(service, "dancer_falls", side_effect=[True, False])
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    for player, choice in zip(env.players, ["table", "table", "wall"]):
        assert join(env, player, party, choice) == (True, "joined")
    result = settle(env.db, env.game.id, 2027)
    assert falls.call_count == 2
    by_user = {share.user_id: share for share in result.shares}
    fallen = by_user[env.players[0].id]
    assert (fallen.fell, fallen.amount) == (True, 0)
    assert sum(share.amount for share in result.shares) == 500
    assert get_balance(env.db, env.game.id, env.players[0].id) == 0
    assert bank_balance(env) == 889


def test_everyone_fell_returns_pot(env, mocker):
    mocker.patch.object(service, "dancer_falls", return_value=True)
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    join(env, env.players[0], party, "table")
    result = settle(env.db, env.game.id, 2027)
    assert result.returned == 500
    assert bank_balance(env) == 1389
    assert "рухнули все" in handlers.format_party_result(result, {})


def test_full_cycle_keeps_total_supply(env):
    party, reason = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    assert reason == "opened"
    assert bank_balance(env) == 889
    for player in env.players:
        assert service.join_party(env.db, env.game.id, player.id, party.id, "wall") == (True, "joined")
    assert service.join_party(env.db, env.game.id, env.players[0].id, party.id, "wall") == (False, "already_joined")

    result = settle(env.db, env.game.id, 2027)
    env.db.commit()
    amounts = [share.amount for share in result.shares]
    assert sum(amounts) == 500
    assert amounts == sorted(amounts, reverse=True)
    assert bank_balance(env) == 889
    for share in result.shares:
        assert get_balance(env.db, env.game.id, share.user_id) == share.amount
    assert {guest.amount for guest in env.db.exec(select(BankPartyGuest)).all()} == set(amounts)
    assert settle(env.db, env.game.id, 2027) is None
    assert service.join_party(env.db, env.game.id, env.players[0].id, party.id, "wall") == (False, "closed")


def test_nobody_came_returns_pot(env):
    service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    result = settle(env.db, env.game.id, 2027)
    assert result.shares == []
    assert bank_balance(env) == 1389
    assert "пил один" in handlers.format_party_result(result, {})


def test_open_refusals(env):
    assert service.open_party(env.db, env.game.id, env.players[0].id, 1390, 15) == (None, "bank_empty")
    assert bank_balance(env) == 1389
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    again, reason = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    assert (again.id, reason) == (party.id, "already_open")
    assert bank_balance(env) == 889


def test_inactive_and_foreign_players_cannot_join(env):
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    link = env.db.get(GamePlayer, (env.game.id, env.players[1].id))
    link.is_active = False
    env.db.add(link)
    env.db.commit()
    assert service.join_party(env.db, env.game.id, env.players[1].id, party.id, "wall") == (False, "not_registered")
    assert service.join_party(env.db, env.game.id, 999, party.id, "wall") == (False, "not_registered")
    assert service.join_party(env.db, env.game.id + 1, env.players[0].id, party.id, "wall") == (False, "closed")


def test_result_text_escapes_names_and_picks_stories():
    result = service.BankPartyResult(1, None, 100, [
        service.GuestShare(1, "wall", 60), service.GuestShare(2, "table", 24), service.GuestShare(3, "wall", 14),
        service.GuestShare(4, "wall", 2), service.GuestShare(5, "table", 0, fell=True),
    ])
    text = handlers.format_party_result(result, {1: "<A>", 2: "B", 3: "C", 4: "D", 5: "E"})
    for line in ("👑 <b>&lt;A&gt;</b>", "🕺 <b>B</b>", "🥂 <b>C</b>", "🧦 <b>D</b>", "🤕 <b>E</b>"):
        assert line in text


@pytest.mark.parametrize("choice,amount,fell", [("table", 100, False), ("wall", 100, False), ("table", 0, True)])
def test_full_chat_result_fits_telegram_limit(choice, amount, fell):
    shares = [service.GuestShare(i, choice, amount, fell=fell) for i in range(27)]
    text = handlers.format_party_result(service.BankPartyResult(1, None, 2700, shares), {i: "N" * 32 for i in range(27)})
    assert len(text) < 4096


@pytest.mark.asyncio
async def test_command_requires_listed_username_and_flag(env):
    env.update.effective_user.username = "other"
    await handlers.bankparty_cmd(env.update, env.context)
    assert env.db.exec(select(BankParty)).all() == []
    env.update.effective_user.username = "boss"
    env.config.constants.bank_party_enabled = False
    await handlers.bankparty_cmd(env.update, env.context)
    assert env.db.exec(select(BankParty)).all() == []
    assert bank_balance(env) == 1389


@pytest.mark.asyncio
async def test_command_button_and_timer(env, caplog):
    await handlers.bankparty_cmd(env.update, env.context)
    party = env.db.exec(select(BankParty)).one()
    assert party.message_id == 77
    await handlers.bankparty_cmd(env.update, env.context)  # повтор только переотправляет объявление
    assert bank_balance(env) == 889

    query = SimpleNamespace(data=f"bankparty_{party.id}_wall", answer=AsyncMock(), edit_message_text=AsyncMock())
    env.update.callback_query = query
    await handlers.handle_bank_party_callback(env.update, env.context)
    edited = query.edit_message_text.await_args.kwargs
    assert "Гостей: 1" in edited["text"]
    assert len(edited["reply_markup"].inline_keyboard) == 2
    query.answer.assert_awaited_once_with(handlers.BANK_PARTY_JOIN_ANSWERS["wall"], show_alert=True)

    env.schedule.assert_called()
    assert service.settle_party(env.db, env.game.id, 2027) is None  # время ещё не вышло
    expire(env.db)
    await handlers._finish_party_after(env.context.bot, -1, env.game.id, 0, lambda: Session(env.engine))
    await handlers._finish_party_after(env.context.bot, -1, env.game.id, 0, lambda: Session(env.engine))
    assert not [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    paid = env.db.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "bank_party")).one()
    assert (paid.user_id, paid.amount) == (env.players[0].id, 500)
    texts = [call.args[1] for call in env.context.bot.send_message.await_args_list]
    assert any("Куда делись 500" in text for text in texts)


@pytest.mark.asyncio
async def test_party_failure_does_not_break_draw(env, mocker):
    service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    expire(env.db)
    mocker.patch.object(service, "settle_party", side_effect=RuntimeError("boom"))
    await pidor_cmd(env.update, env.context)
    assert env.db.exec(select(GameResult)).one().day == 1
    assert env.db.exec(select(BankParty)).one().status == "open"
    assert bank_balance(env) == 889


@pytest.mark.asyncio
async def test_draw_settles_only_expired_party(env):
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    join(env, env.players[0], party)
    await pidor_cmd(env.update, env.context)
    assert env.db.exec(select(BankParty)).one().status == "open"


@pytest.mark.asyncio
async def test_draw_recovers_party_lost_on_restart(env):
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    join(env, env.players[0], party)
    expire(env.db)
    await pidor_cmd(env.update, env.context)
    assert env.db.exec(select(BankParty)).one().status == "settled"


@pytest.mark.asyncio
async def test_late_press_finishes_party(env):
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500, 15)
    join(env, env.players[0], party)
    expire(env.db)
    env.context.tg_user = env.players[1]
    env.update.callback_query = SimpleNamespace(
        data=f"bankparty_{party.id}_table", answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
    )
    await handlers.handle_bank_party_callback(env.update, env.context)
    assert get_balance(env.db, env.game.id, env.players[0].id) == 500
    assert get_balance(env.db, env.game.id, env.players[1].id) == 0
