from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    BankParty, BankPartyGuest, ChatBank, Game, GamePlayer, GamePlayerEffect, PidorCoinTransaction, TGUser,
)
from bot.handlers.game import bank_party_handlers as handlers
from bot.handlers.game import bank_party_service as service
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.commands import pidor_cmd
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ


@pytest.fixture
def env(mocker):
    engine = create_engine("sqlite://")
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
                              update=update, context=context)
    engine.dispose()


def bank_balance(env):
    return env.db.exec(select(ChatBank)).one().balance


@pytest.mark.parametrize("pot,count", [(500, 1), (500, 27), (5, 5), (500, 500)])
def test_split_gives_everything_and_at_least_one(pot, count):
    shares = service.split_pot(pot, count)
    assert len(shares) == count
    assert sum(shares) == pot
    assert min(shares) >= 1


def test_split_edge_cases():
    assert service.split_pot(500, 0) == []
    assert sorted(service.split_pot(2, 4)) == [0, 0, 1, 1]


def test_full_cycle_keeps_total_supply(env):
    party, reason = service.open_party(env.db, env.game.id, env.players[0].id, 500)
    assert reason == "opened"
    assert bank_balance(env) == 889
    for player in env.players:
        assert service.join_party(env.db, env.game.id, player.id, party.id) == (True, "joined")
    assert service.join_party(env.db, env.game.id, env.players[0].id, party.id) == (False, "already_joined")

    result = service.settle_party(env.db, env.game.id, 2027)
    env.db.commit()
    amounts = [amount for _, amount in result.shares]
    assert sum(amounts) == 500
    assert amounts == sorted(amounts, reverse=True)
    assert bank_balance(env) == 889
    for user_id, amount in result.shares:
        assert get_balance(env.db, env.game.id, user_id) == amount
    assert {guest.amount for guest in env.db.exec(select(BankPartyGuest)).all()} == set(amounts)
    assert service.settle_party(env.db, env.game.id, 2027) is None
    assert service.join_party(env.db, env.game.id, env.players[0].id, party.id) == (False, "closed")


def test_nobody_came_returns_pot(env):
    service.open_party(env.db, env.game.id, env.players[0].id, 500)
    result = service.settle_party(env.db, env.game.id, 2027)
    assert result.shares == []
    assert bank_balance(env) == 1389
    assert "пил один" in handlers.format_party_result(result, {})


def test_open_refusals(env):
    assert service.open_party(env.db, env.game.id, env.players[0].id, 1390) == (None, "bank_empty")
    assert bank_balance(env) == 1389
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500)
    again, reason = service.open_party(env.db, env.game.id, env.players[0].id, 500)
    assert (again.id, reason) == (party.id, "already_open")
    assert bank_balance(env) == 889


def test_inactive_and_foreign_players_cannot_join(env):
    party, _ = service.open_party(env.db, env.game.id, env.players[0].id, 500)
    link = env.db.get(GamePlayer, (env.game.id, env.players[1].id))
    link.is_active = False
    env.db.add(link)
    env.db.commit()
    assert service.join_party(env.db, env.game.id, env.players[1].id, party.id) == (False, "not_registered")
    assert service.join_party(env.db, env.game.id, 999, party.id) == (False, "not_registered")
    assert service.join_party(env.db, env.game.id + 1, env.players[0].id, party.id) == (False, "closed")


def test_result_text_escapes_names_and_picks_stories():
    result = service.BankPartyResult(1, None, 100, [(1, 60), (2, 32), (3, 5), (4, 2), (5, 1)])
    text = handlers.format_party_result(result, {1: "<A>", 2: "B", 3: "C", 4: "D", 5: "E"})
    assert "👑 <b>&lt;A&gt;</b>" in text
    assert "💃 <b>B</b>" in text
    assert "🧦 <b>C</b>" in text
    assert "🪨 <b>E</b>" in text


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
async def test_command_button_and_draw(env, caplog):
    await handlers.bankparty_cmd(env.update, env.context)
    party = env.db.exec(select(BankParty)).one()
    assert party.message_id == 77
    await handlers.bankparty_cmd(env.update, env.context)  # повтор только переотправляет объявление
    assert bank_balance(env) == 889

    query = SimpleNamespace(data=f"bankparty_{party.id}", answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
    env.update.callback_query = query
    await handlers.handle_bank_party_callback(env.update, env.context)
    markup = query.edit_message_reply_markup.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].text.endswith("(1)")

    await pidor_cmd(env.update, env.context)
    assert not [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    print("PARTY", env.db.exec(select(BankParty)).all(), env.db.exec(select(BankPartyGuest)).all())
    print("COINS", env.db.exec(select(PidorCoinTransaction)).all())
    print("CHAT", env.chat.send_message.await_args_list, env.update.message.reply_markdown_v2.await_args_list)
    print("BOT", env.context.bot.send_message.await_args_list)
    paid = env.db.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "bank_party")).one()
    assert (paid.user_id, paid.amount) == (env.players[0].id, 500)
    texts = [call.args[1] for call in env.context.bot.send_message.await_args_list]
    assert any("Куда делись 500" in text for text in texts)


@pytest.mark.asyncio
async def test_party_failure_does_not_break_draw(env, mocker):
    service.open_party(env.db, env.game.id, env.players[0].id, 500)
    mocker.patch.object(service, "settle_party", side_effect=RuntimeError("boom"))
    await pidor_cmd(env.update, env.context)
    assert env.db.exec(select(BankParty)).one().status == "open"
    assert bank_balance(env) == 889
