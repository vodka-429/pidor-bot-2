"""Участок в магазине, посадка и залог кнопками, экран зека, участок в /pidor."""
import json
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select
from telegram.error import TelegramError

from bot.app.models import (
    ChatBank,
    CoinCredit,
    CoinDuel,
    DoubleChancePurchase,
    Game,
    GamePlayer,
    GamePlayerEffect,
    GameResult,
    JailSentence,
    KVItem,
    OfficerTerm,
    PidorCoinTransaction,
    TGUser,
    Totalizator,
)
from bot.handlers.game import commands, duel_handlers, economy_pilot_handlers, jail_handlers, jail_service, shop_service
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ, as_utc
from bot.handlers.game.shop_helpers import format_shop_help_message, parse_shop_callback_data
from bot.handlers.game.text_static import (
    JAIL_BLOCKED,
    JAIL_ERROR_ADMIN_COOLDOWN,
    JAIL_ERROR_ADMIN_LIMIT,
    JAIL_ERRORS,
    JAIL_OFFICER_NO_DUEL,
    JAIL_TITLE_BLOCKED,
    SHOP_ERROR_NOT_YOUR_SHOP,
)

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
        previous = NOW - timedelta(days=1)
        session.add(GameResult(
            game_id=game.id, winner_id=players[2].id, year=previous.year, day=previous.timetuple().tm_yday,
            created_at=previous,
        ))
        session.add(OfficerTerm(
            game_id=game.id, user_id=players[0].id, week_start=date(2026, 6, 15), score=1,
        ))
        session.add(CoinDuel(
            game_id=game.id, challenger_id=players[1].id, target_id=players[2].id,
            created_year=previous.year, created_day=previous.timetuple().tm_yday,
            year=NOW.year, day=NOW.timetuple().tm_yday,
            challenger_stake=2, target_stake=2,
        ))
        session.commit()
        yield SimpleNamespace(session=session, game=game, players=players, config=config, sync=sync)


async def _press(handler, jail, data, player, markup=None):
    query = MagicMock()
    query.data = data
    query.from_user.id = player.tg_id
    query.from_user.username = player.username
    query.message.reply_markup = markup
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.edit_message_reply_markup = AsyncMock()
    update = SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(id=CHAT_ID, send_message=AsyncMock()),
    )
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=player, bot=MagicMock())
    await handler.__wrapped__(update, context)
    return query, update.effective_chat.send_message


def test_callback_formats():
    for reason in ("duel", "credit"):
        callback = jail_handlers.jail_put_callback(2**31 - 1, reason, 2**31 - 1, 9999, 365, 2**52 - 1)
        assert len(callback.encode()) <= 64
    assert re.match(r'^jail_bail_\d+$', jail_handlers.jail_bail_callback(3))
    assert parse_shop_callback_data(jail_handlers.jail_callback(5)) == ("jail", 5)


@pytest.mark.asyncio
async def test_arrest_after_selecting_opponent_blocks_old_buttons_until_bail(jail, mocker):
    officer, challenger, target = jail.players
    jail.config.constants.duel_enabled = True
    mocker.patch.object(duel_handlers, "get_config", return_value=jail.config)
    mocker.patch.object(duel_handlers, "current_datetime", return_value=NOW)
    mocker.patch("bot.handlers.game.duel_service.get_config_by_game_id", return_value=jail.config)
    jail.session.add(PidorCoinTransaction(
        game_id=jail.game.id, user_id=target.id, amount=100, year=NOW.year, reason="seed",
    ))
    jail.session.commit()
    select_target = duel_handlers.handle_shop_duel_target_callback
    pay = duel_handlers.handle_shop_duel_stake_callback
    data = duel_handlers.duel_target_callback(target.id, challenger.tg_id)
    query, _ = await _press(select_target, jail, data, challenger)
    assert "ставки вернут обоим" in query.edit_message_text.await_args.args[0]
    quote = _callbacks(query.edit_message_text.await_args.kwargs["reply_markup"])[0]
    assert quote.startswith("shop_duel_x_")

    sentence = JailSentence(
        game_id=jail.game.id, user_id=target.id, officer_id=officer.id, reason="admin",
        jailed_on=NOW.date(), expires_at=FAR,
    )
    jail.session.add(sentence)
    jail.session.commit()
    menu, _ = await _press(
        duel_handlers.handle_shop_duel_callback, jail, duel_handlers.duel_callback(challenger.tg_id), challenger,
    )
    button = menu.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == data and button.text.startswith("🔒")
    for handler, old_button in [(select_target, data), (pay, quote)]:
        rejected, _ = await _press(handler, jail, old_button, challenger)
        assert "сидит" in rejected.answer.await_args.args[0]
        assert rejected.answer.await_args.kwargs["show_alert"]
        rejected.edit_message_text.assert_not_awaited()
    assert not jail.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "duel_stake")).all()

    assert jail_service.pay_bail(jail.session, jail.game.id, sentence.id, officer.id, NOW.year)[0]
    accepted, _ = await _press(pay, jail, quote, challenger)
    assert "вызывает" in accepted.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("index", [0, 1])
async def test_shop_explains_the_duel_restriction_only_to_the_officer(jail, mocker, index):
    jail.config.constants.duel_enabled = True
    mocker.patch("bot.handlers.game.config.get_config", return_value=jail.config)
    mocker.patch("bot.handlers.game.shop_service.get_config", return_value=jail.config)
    mocker.patch("bot.handlers.game.cbr_service.calculate_commission_percent", return_value=14)
    mocker.patch.object(commands, "current_datetime", return_value=NOW)
    player = jail.players[index]
    send = AsyncMock()
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=CHAT_ID, send_message=send))
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=player)

    await commands.pidorshop_cmd(update, context)

    menu = send.call_args.kwargs
    button = next(
        button for row in menu["reply_markup"].inline_keyboard for button in row
        if button.callback_data == duel_handlers.duel_callback(player.tg_id)
    )
    assert ("Ты участковый" in menu["text"]) is (index == 0)
    assert ("🔒" in button.text) is (index == 0)
    assert "сам не может вызвать" in format_shop_help_message(CHAT_ID)


@pytest.mark.asyncio
async def test_officer_cannot_continue_from_old_target_keyboard(jail, mocker):
    jail.config.constants.duel_enabled = True
    mocker.patch.object(duel_handlers, "get_config", return_value=jail.config)
    officer, target, _ = jail.players
    query, _ = await _press(
        duel_handlers.handle_shop_duel_target_callback, jail,
        duel_handlers.duel_target_callback(target.id, officer.tg_id), officer,
    )
    query.answer.assert_awaited_once_with(JAIL_OFFICER_NO_DUEL, show_alert=True)
    query.edit_message_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_officer_screen_has_jail_button_only_for_officer(jail):
    officer, challenger, other = jail.players
    put = _arrest_buttons(jail)[0].callback_data

    query, _ = await _press(
        jail_handlers.handle_shop_jail_callback, jail, jail_handlers.jail_callback(officer.tg_id), officer,
    )
    assert put in _callbacks(query.edit_message_text.call_args.kwargs["reply_markup"])

    query, _ = await _press(
        jail_handlers.handle_shop_jail_callback, jail, jail_handlers.jail_callback(other.tg_id), other,
    )
    markup = query.edit_message_text.call_args.kwargs["reply_markup"]
    assert _callbacks(markup) == [f"jail_adm_{other.tg_id}", f"shop_back_{other.tg_id}"]


@pytest.mark.asyncio
async def test_put_and_bail(jail):
    officer, challenger, other = jail.players
    data = _arrest_buttons(jail)[0].callback_data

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


@pytest.mark.asyncio
async def test_batch_bail_keeps_only_outstanding_buttons_even_on_an_old_keyboard(jail):
    admin, one, two = jail.players
    await _open(jail, admin)
    await _toggle(jail, admin, one)
    await _toggle(jail, admin, two)
    _, send = await _confirm(jail, admin)
    markup = send.call_args.kwargs["reply_markup"]
    first, second = _callbacks(markup)
    bail = jail_handlers.handle_jail_bail_callback

    own, _ = await _press(bail, jail, first, one, markup)
    own.edit_message_reply_markup.assert_not_awaited()
    paid, _ = await _press(bail, jail, first, admin, markup)
    assert _callbacks(paid.edit_message_reply_markup.call_args.kwargs["reply_markup"]) == [second]
    again, _ = await _press(bail, jail, first, admin, markup)
    again.answer.assert_awaited_once_with(JAIL_ERRORS["released"], show_alert=True)
    assert _callbacks(again.edit_message_reply_markup.call_args.kwargs["reply_markup"]) == [second]
    last, _ = await _press(bail, jail, second, admin, markup)
    last.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
    assert jail.session.exec(select(ChatBank)).one().balance == 2 * jail.config.constants.jail_bail_price


@pytest.mark.asyncio
async def test_bail_from_jail_view_refreshes_prisoners_and_keeps_the_shop_owner(jail):
    officer, challenger, payer = jail.players
    _, initial = jail_handlers.build_jail_view(
        jail.session, jail.game.id, officer.id, officer.tg_id, jail.config.constants, NOW.date(),
    )
    data = next(code for code in _callbacks(initial) if code.startswith("jail_put_"))
    await _press(jail_handlers.handle_jail_put_callback, jail, data, officer)
    text, markup = jail_handlers.build_jail_view(
        jail.session, jail.game.id, officer.id, officer.tg_id, jail.config.constants, NOW.date(),
    )
    assert challenger.username in text
    bail = next(code for code in _callbacks(markup) if code.startswith("jail_bail_"))

    query, _ = await _press(jail_handlers.handle_jail_bail_callback, jail, bail, payer, markup)

    edited = query.edit_message_text.call_args
    assert "Камера пустая" in edited.args[0]
    assert jail_handlers.JAIL_OFFICER_DONE in edited.args[0]
    callbacks = _callbacks(edited.kwargs["reply_markup"])
    assert bail not in callbacks
    assert f"shop_back_{officer.tg_id}" in callbacks


def test_prisoner_view_replaces_shop(jail):
    officer, challenger, _ = jail.players
    args = (jail.session, jail.game.id, challenger.id, challenger.tg_id, jail.config.constants)
    assert jail_handlers.build_prisoner_view(*args, balance=50, active_effects={}) is None

    jail.session.add(JailSentence(
        game_id=jail.game.id, user_id=challenger.id, officer_id=officer.id, reason="duel",
        jailed_on=date(2026, 6, 17), expires_at=FAR,
    ))
    jail.session.commit()
    text, markup = jail_handlers.build_prisoner_view(*args, balance=50, active_effects={})

    assert "Ты сидишь" in text
    assert "Запустить /pidor можно" in text
    assert "на свободе и без просрочки" in text
    assert "Без долга" not in text
    assert _callbacks(markup) == [f"shop_bank_{challenger.tg_id}", f"shop_jail_{challenger.tg_id}"]


@pytest.mark.asyncio
@pytest.mark.parametrize("admin", [False, True])
async def test_arrest_explains_year_end_draw_to_chat_and_prisoner(jail, mocker, admin):
    officer, player, _ = jail.players
    jail.config.constants.duel_enabled = True
    now = datetime(2026, 12, 30, 18, tzinfo=MOSCOW_TZ)
    jail_handlers.current_datetime.return_value = now
    mocker.patch.object(jail_service, "datetime").utcnow.return_value = as_utc(now).replace(tzinfo=None)
    result = jail.session.exec(select(GameResult)).one()
    result.day = now.timetuple().tm_yday
    jail.session.exec(select(CoinDuel)).one().day = result.day + 1
    jail.session.commit()

    if admin:
        await _open(jail, officer)
        await _toggle(jail, officer, player)
        _, send = await _confirm(jail, officer)
    else:
        data = _arrest_buttons(jail)[0].callback_data
        _, send = await _press(jail_handlers.handle_jail_put_callback, jail, data, officer)
    view, _ = jail_handlers.build_prisoner_view(
        jail.session, jail.game.id, player.id, player.tg_id, jail.config.constants, balance=50, active_effects={},
    )
    for text in (send.await_args.args[0], view):
        assert "31 декабря играют все" in text and "Двойные шансы действуют" in text
        assert "дуэл" in text.lower() and "ставки" in text.lower()
        assert "покупки и казино закрыты" in text.lower()
        assert "победителя выбирают среди них" not in text


@pytest.mark.parametrize("day,played,normal_rule,year_end_rule", [
    (17, True, True, False),
    (29, True, True, True),
    (31, False, False, True),
    (31, True, True, False),
])
def test_prisoner_view_tracks_the_next_draw(jail, mocker, day, played, normal_rule, year_end_rule):
    now = datetime(2026, 12, day, 9, tzinfo=MOSCOW_TZ)
    utc = as_utc(now).replace(tzinfo=None)
    jail_handlers.current_datetime.return_value = now
    mocker.patch.object(jail_service, "datetime").utcnow.return_value = utc
    player = _jail_second(jail)
    sentence = jail.session.exec(select(JailSentence)).one()
    sentence.jailed_on = now.date()
    sentence.expires_at = utc + timedelta(hours=72)
    if played:
        jail.session.exec(select(GameResult)).one().day = now.timetuple().tm_yday
    jail.session.commit()
    view, _ = jail_handlers.build_prisoner_view(
        jail.session, jail.game.id, player.id, player.tg_id, jail.config.constants, balance=50, active_effects={},
    )
    assert ("победителя выбирают среди них" in view) == normal_rule
    assert ("31 декабря играют все" in view) == year_end_rule


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["credit", "admin"])
async def test_prisoner_shop_shows_remaining_debt_even_if_new_loans_are_disabled(jail, mocker, reason):
    officer, player, _ = jail.players
    today = NOW.date()
    overdue = reason == "credit"
    due = today - timedelta(days=1) if overdue else today + timedelta(days=2)
    jail.session.add(CoinCredit(
        game_id=jail.game.id, user_id=player.id, rate_bp=1400, term_days=7,
        principal=50, interest=5, principal_paid=2, opened_date=due - timedelta(days=7),
        due_on=due, overdue_since=due if overdue else None,
    ))
    jail.session.add(JailSentence(
        game_id=jail.game.id, user_id=player.id, officer_id=officer.id, reason=reason,
        jailed_on=today, expires_at=FAR,
    ))
    jail.session.commit()
    mocker.patch("bot.handlers.game.config.get_config", return_value=jail.config)
    mocker.patch.object(commands, "current_datetime", return_value=NOW)
    send = AsyncMock()
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=CHAT_ID, send_message=send))
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=player)

    await commands.pidorshop_cmd(update, context)

    view = send.call_args.kwargs
    assert view["parse_mode"] == "HTML"
    assert "Баланс: 50" in view["text"] and "Без долга: -3" in view["text"]
    assert ("Просрочка: 53" if overdue else "В долг: 53") in view["text"]
    assert ("Погасишь долг" in view["text"]) is overdue
    assert ("залог" in view["text"]) is not overdue
    button = next(b for row in view["reply_markup"].inline_keyboard for b in row
                  if b.callback_data == f"shop_credit_{player.tg_id}")
    assert "Долг · 53" in button.text


@pytest.fixture
def draw(mock_update, mock_context, mocker):
    """/pidor на настоящей БД: draw.setup(n) регистрирует игроков, players[1] сидит."""
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    config = ChatConfig(chat_id=CHAT_ID, constants=GameConstants(jail_enabled=True))
    for module in ("jail_service", "credit_service", "achievement_service"):
        mocker.patch(
            f"bot.handlers.game.{module}.get_config_by_game_id", return_value=config, create=True,
        )
    mocker.patch("bot.handlers.game.commands.get_config", return_value=config)
    mocker.patch("bot.handlers.game.commands.current_datetime", return_value=NOW)
    mocker.patch("bot.handlers.game.commands.get_missed_days_count", return_value=0)
    mocker.patch("bot.handlers.game.changelog_service.send_current_changelog", new_callable=AsyncMock)
    mocker.patch("bot.handlers.game.prediction_service.process_predictions", return_value=[])
    mocker.patch("bot.handlers.game.prediction_service.award_correct_predictions")
    mocker.patch("bot.handlers.game.roulette_service.spin_open_table", return_value=None)
    mocker.patch("bot.handlers.game.deposit_service.settle_matured_deposits", return_value=[])
    mocker.patch("bot.handlers.game.achievement_service.check_and_award_achievements", return_value=[])
    mocker.patch("bot.handlers.game.achievement_service.is_first_game_of_month", return_value=False)
    mocker.patch(
        "bot.handlers.game.economy_pilot_service.get_custom_victory_message", return_value="победа",
    )
    mocker.patch("bot.handlers.game.telegram_title_service.sync_status_tags", new_callable=AsyncMock)
    send_result = mocker.patch(
        "bot.handlers.game.commands.send_result_with_reroll_button", new_callable=AsyncMock,
    )
    mocker.patch("asyncio.sleep", new_callable=AsyncMock)

    with Session(engine) as session:
        game = Game(chat_id=CHAT_ID)
        session.add(game)
        session.commit()
        players = []

        def setup(count):
            for index in range(count):
                player = TGUser(tg_id=7000 + index, username=f"d{index}", first_name=f"D{index}")
                session.add(player)
                session.commit()
                session.refresh(player)
                session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
                players.append(player)
            session.add(JailSentence(
                game_id=game.id, user_id=players[1].id, officer_id=players[0].id, reason="duel",
                jailed_on=date(2026, 6, 17), expires_at=datetime.utcnow() + timedelta(hours=1),
            ))
            session.commit()

        async def run():
            from bot.handlers.game.commands import pidor_cmd

            mock_context.db_session = session
            mock_context.tg_user = players[0]
            mock_update.effective_chat.id = CHAT_ID
            await pidor_cmd(mock_update, mock_context)

        yield SimpleNamespace(
            session=session, game=game, players=players, config=config, setup=setup, run=run,
            send_result=send_result,
        )


def _selection(winner):
    return MagicMock(
        winner=winner, all_protected=False, had_immunity=False,
        had_double_chance=False, had_birthday_bonus=False, birthday_players=[],
    )


@pytest.mark.asyncio
async def test_draw_excludes_prisoner_and_releases_him(draw, mocker):
    draw.setup(3)
    select_winner = mocker.patch(
        "bot.handlers.game.selection_service.select_winner_with_effects",
        return_value=_selection(draw.players[2]),
    )

    await draw.run()

    assert [p.id for p in select_winner.call_args.args[2]] == [draw.players[0].id, draw.players[2].id]
    assert draw.session.exec(select(JailSentence)).one().release_reason == "served"
    assert "отсидел" in draw.send_result.call_args.args[2]


@pytest.mark.asyncio
@pytest.mark.parametrize("last_day", [False, True])
async def test_draw_refunds_pending_duel_before_releasing_prisoner(draw, mocker, last_day):
    draw.setup(3)
    _, prisoner, target = draw.players
    draw.config.constants.duel_enabled = True
    when = NOW.replace(month=12, day=31) if last_day else NOW
    yesterday = when - timedelta(days=1)
    mocker.patch.object(commands, "current_datetime", return_value=when)
    mocker.patch.object(jail_service, "datetime", wraps=datetime).utcnow.return_value = when
    sentence = draw.session.exec(select(JailSentence)).one()
    sentence.jailed_on = yesterday.date()
    sentence.expires_at = when + timedelta(hours=1)
    duel = CoinDuel(
        game_id=draw.game.id, challenger_id=prisoner.id, target_id=target.id,
        created_year=yesterday.year, created_day=yesterday.timetuple().tm_yday,
        year=when.year, day=when.timetuple().tm_yday, challenger_stake=20, target_stake=60,
    )
    draw.session.add(duel)
    draw.session.commit()
    choose = mocker.patch(
        "bot.handlers.game.selection_service.select_winner_with_effects",
        return_value=_selection(prisoner if last_day else target),
    )
    await draw.run()
    assert (prisoner in choose.call_args.args[2]) == last_day
    assert duel.status == "cancelled" and sentence.release_reason == "served"
    text = draw.send_result.await_args.args[2]
    assert text.lower().index("ставки вернули") < text.index("отсидел")
    await draw.run()
    choose.assert_called_once()
    refunds = draw.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "duel_refund")).all()
    assert sorted(tx.amount for tx in refunds) == [20, 60]


@pytest.mark.asyncio
@pytest.mark.parametrize("days_before", [1, 2])
async def test_december_31_draw_honors_double_chance_and_finishes_sentence(draw, mocker, days_before):
    draw.setup(4)
    buyer, prisoner, other, inactive = draw.players
    when = datetime(2026, 12, 31, 0, 1, tzinfo=MOSCOW_TZ)
    utc = as_utc(when).replace(tzinfo=None)
    previous = when - timedelta(days=days_before)
    mocker.patch.object(commands, "current_datetime", return_value=when)
    mocker.patch.object(jail_service, "datetime").utcnow.return_value = utc
    mocker.patch.object(shop_service, "get_config_by_game_id", return_value=draw.config)
    mocker.patch.object(shop_service, "calculate_commission_amount", return_value=1)
    draw.config.constants.random_start_enabled = True
    draw.game.next_draw_at = utc + timedelta(minutes=1)
    draw.session.exec(select(GamePlayer).where(GamePlayer.user_id == inactive.id)).one().is_active = False
    sentence = draw.session.exec(select(JailSentence)).one()
    sentence.jailed_on = previous.date()
    sentence.created_at = utc - timedelta(days=days_before)
    sentence.expires_at = sentence.created_at + timedelta(hours=72)
    draw.session.add(GameResult(
        game_id=draw.game.id, winner_id=prisoner.id,
        year=previous.year, day=previous.timetuple().tm_yday,
    ))
    draw.session.add(PidorCoinTransaction(
        game_id=draw.game.id, user_id=buyer.id, amount=50, year=when.year, reason="seed",
    ))
    draw.session.commit()
    assert shop_service.buy_double_chance(
        draw.session, draw.game.id, buyer.id, prisoner.id, when.year, when.date() - timedelta(days=1),
    )[0]
    purchase = draw.session.exec(select(DoubleChancePurchase)).one()
    choice = mocker.patch("bot.handlers.game.selection_service.random").choice
    choice.return_value = prisoner

    await draw.run()
    choice.assert_not_called()
    assert sentence.released_at is None and not purchase.is_used

    draw.game.next_draw_at = utc
    draw.session.commit()
    await draw.run()
    choice.assert_called_once()
    assert sorted(p.id for p in choice.call_args.args[0]) == [buyer.id, prisoner.id, prisoner.id, other.id]
    result = draw.session.exec(select(GameResult).where(GameResult.day == when.timetuple().tm_yday)).one()
    assert result.winner_id == prisoner.id and purchase.is_used
    reward = draw.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "pidor_win")).one()
    assert (reward.user_id, reward.amount) == (prisoner.id, draw.config.constants.coins_per_win)
    assert sentence.release_reason == "served" and sentence.skipped_day is None
    message = draw.send_result.await_args.args[2]
    assert "двойной шанс" in message and "отсидел" in message


@pytest.mark.asyncio
async def test_arrest_after_last_draw_lasts_until_january_draw(draw, mocker):
    draw.setup(3)
    when = datetime(2026, 12, 31, 23, 59, tzinfo=MOSCOW_TZ)
    utc = as_utc(when).replace(tzinfo=None)
    clock = mocker.patch.object(commands, "current_datetime", return_value=when)
    mocker.patch.object(jail_service, "datetime").utcnow.side_effect = (
        lambda: as_utc(clock.return_value).replace(tzinfo=None)
    )
    sentence = draw.session.exec(select(JailSentence)).one()
    sentence.jailed_on = when.date()
    sentence.created_at = utc
    sentence.expires_at = utc + timedelta(hours=72)
    draw.session.add(GameResult(
        game_id=draw.game.id, winner_id=draw.players[0].id, year=when.year,
        day=when.timetuple().tm_yday, created_at=utc - timedelta(hours=1),
    ))
    draw.session.commit()
    pick = mocker.patch(
        "bot.handlers.game.selection_service.select_winner_with_effects",
        return_value=_selection(draw.players[2]),
    )
    await draw.run()
    pick.assert_not_called()
    assert sentence.released_at is None

    clock.return_value = when + timedelta(minutes=2)
    await draw.run()
    assert pick.call_args.args[2] == [draw.players[0], draw.players[2]]
    assert (sentence.skipped_year, sentence.skipped_day) == (2027, 1)
    assert sentence.release_reason == "served"


@pytest.mark.asyncio
async def test_swap_counts_prisoner_in_threshold_and_pair(draw, mocker):
    draw.setup(11)
    draw.config.constants.coin_swap_enabled = True
    poor, rich = draw.players[0], draw.players[1]
    amounts = [1, 1000] + [100] * 9
    for player, amount in zip(draw.players, amounts):
        draw.session.add(PidorCoinTransaction(
            game_id=draw.game.id, user_id=player.id, amount=amount, year=2026, reason="seed",
        ))
    draw.session.commit()
    mocker.patch(
        "bot.handlers.game.selection_service.select_winner_with_effects",
        return_value=_selection(poor),
    )

    await draw.run()

    moved = {
        t.reason: (t.user_id, t.amount)
        for t in draw.session.exec(select(PidorCoinTransaction)).all()
        if t.reason.startswith("coin_swap")
    }
    assert moved == {"coin_swap_receive": (poor.id, 999), "coin_swap_give": (rich.id, -999)}


@pytest.mark.asyncio
async def test_all_protected_keeps_the_sentence(draw):
    draw.setup(3)
    for player in (draw.players[0], draw.players[2]):
        draw.session.add(GamePlayerEffect(
            game_id=draw.game.id, user_id=player.id, immunity_year=2026, immunity_day=168,
            immunity_buyer_id=player.id,
        ))
    draw.session.commit()

    await draw.run()

    draw.send_result.assert_not_awaited()
    sentence = draw.session.exec(select(JailSentence)).one()
    assert (sentence.released_at, sentence.skipped_day) == (None, None)
    assert draw.session.exec(select(GameResult)).all() == []


# ─── Запреты в хендлерах ─────────────────────────────────────────────────────

def _jail_second(jail):
    jail.session.add(JailSentence(
        game_id=jail.game.id, user_id=jail.players[1].id, officer_id=jail.players[0].id,
        reason="duel", jailed_on=date(2026, 6, 17), expires_at=FAR,
    ))
    jail.session.commit()
    return jail.players[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("handler_name, data", [
    ("handle_tot_create_callback", "tot_create_{owner}"),
    ("handle_tot_bet_callback", "tot_bet_{tot}_yes"),
    ("handle_shop_toast_callback", "shop_toast_{owner}"),
    ("handle_shop_toast_select_callback", "shop_toast_select_{receiver}_{owner}"),
])
async def test_totalizator_and_toast_buttons_are_blocked(jail, mocker, handler_name, data):
    mocker.patch.object(commands, "current_datetime", return_value=NOW)
    prisoner = _jail_second(jail)
    tot = Totalizator(
        game_id=jail.game.id, creator_id=jail.players[0].id, title="Спор", stake=5,
        deadline_year=2099, deadline_day=1,
    )
    jail.session.add(tot)
    jail.session.commit()

    query, send = await _press(
        getattr(commands, handler_name), jail,
        data.format(owner=prisoner.tg_id, tot=tot.id, receiver=jail.players[2].id), prisoner,
    )

    query.answer.assert_awaited_once_with(JAIL_BLOCKED, show_alert=True)
    query.edit_message_text.assert_not_awaited()
    assert len(jail.session.exec(select(PidorCoinTransaction)).all()) == 3


@pytest.mark.asyncio
async def test_totalizator_text_input_is_blocked(jail):
    prisoner = _jail_second(jail)
    jail.session.add(KVItem(
        chat_id=CHAT_ID, key=f"tot_create_{prisoner.tg_id}",
        value=commands._serialize_totalizator_creation_state(42),
    ))
    jail.session.commit()
    message = SimpleNamespace(
        text="15 31.12.2099 Спор",
        reply_to_message=SimpleNamespace(message_id=42),
        reply_text=AsyncMock(),
    )
    update = SimpleNamespace(message=message, effective_chat=SimpleNamespace(id=CHAT_ID))
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=prisoner, bot=MagicMock())

    await commands.handle_totalizator_creation_text.__wrapped__(update, context)

    message.reply_text.assert_awaited_once_with(JAIL_BLOCKED)
    assert jail.session.exec(select(Totalizator)).all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("handler_name, data, draft_kind", [
    ("handle_shop_title_clear_callback", "shop_title_clear_{owner}", None),
    ("handle_shop_title_confirm_callback", "shop_title_confirm_{owner}", "telegram_title_confirm"),
    ("handle_shop_title_verify_callback", "shop_title_verify_{owner}", "telegram_title_verify"),
])
async def test_title_changes_are_blocked(jail, mocker, handler_name, data, draft_kind):
    prisoner = _jail_second(jail)
    draft = SimpleNamespace(value=json.dumps({"kind": draft_kind, "title": "Барон"}))
    mocker.patch.object(economy_pilot_handlers, "_get_draft", return_value=draft)
    record = mocker.patch.object(economy_pilot_handlers, "record_telegram_title_purchase")
    clear = mocker.patch.object(economy_pilot_handlers, "clear_recorded_telegram_title")
    apply = mocker.patch.object(economy_pilot_handlers, "_apply_title", new_callable=AsyncMock)

    query, _ = await _press(
        getattr(economy_pilot_handlers, handler_name), jail,
        data.format(owner=prisoner.tg_id), prisoner,
    )

    query.answer.assert_awaited_once_with(JAIL_TITLE_BLOCKED, show_alert=True)
    apply.assert_not_awaited()
    record.assert_not_called()
    clear.assert_not_called()


@pytest.mark.asyncio
async def test_telegram_failures_do_not_lose_announcement_and_tag(jail):
    officer, challenger, _ = jail.players
    query = MagicMock()
    query.data = _arrest_buttons(jail)[0].callback_data
    query.from_user.id = officer.tg_id
    query.edit_message_text = AsyncMock(side_effect=TelegramError("edit"))
    query.answer = AsyncMock(side_effect=TelegramError("answer"))
    send = AsyncMock(side_effect=TelegramError("send"))
    update = SimpleNamespace(
        callback_query=query, effective_chat=SimpleNamespace(id=CHAT_ID, send_message=send),
    )
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=officer, bot=MagicMock())

    await jail_handlers.handle_jail_put_callback.__wrapped__(update, context)

    sentence = jail.session.exec(select(JailSentence)).one()
    send.assert_awaited_once()
    assert _callbacks(send.call_args.kwargs["reply_markup"]) == [
        jail_handlers.jail_bail_callback(sentence.id)
    ]
    jail.sync.assert_awaited_once()


@pytest.mark.asyncio
async def test_telegram_failures_do_not_lose_bail_message_and_tag(jail):
    officer, challenger, other = jail.players
    data = _arrest_buttons(jail)[0].callback_data
    await _press(jail_handlers.handle_jail_put_callback, jail, data, officer)
    sentence = jail.session.exec(select(JailSentence)).one()
    jail.sync.reset_mock()

    query = MagicMock()
    query.data = jail_handlers.jail_bail_callback(sentence.id)
    query.message.reply_markup = SimpleNamespace(
        inline_keyboard=[[SimpleNamespace(callback_data=query.data)]],
    )
    query.edit_message_reply_markup = AsyncMock(side_effect=TelegramError("edit"))
    query.from_user.id = other.tg_id
    query.answer = AsyncMock(side_effect=TelegramError("answer"))
    send = AsyncMock(side_effect=TelegramError("send"))
    update = SimpleNamespace(
        callback_query=query, effective_chat=SimpleNamespace(id=CHAT_ID, send_message=send),
    )
    context = SimpleNamespace(db_session=jail.session, game=jail.game, tg_user=other, bot=MagicMock())

    await jail_handlers.handle_jail_bail_callback.__wrapped__(update, context)

    send.assert_awaited_once()
    jail.sync.assert_awaited_once()
    query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
    assert sentence.release_reason == "bail"


# ─── Админский арест ─────────────────────────────────────────────────────────

def _bot(status="administrator", error=None):
    bot = MagicMock()
    bot.get_chat_member = AsyncMock(return_value=SimpleNamespace(status=status), side_effect=error)
    return bot


async def _admin_press(handler, jail, data, player, bot=None, message_id=1, edit_error=None):
    query = MagicMock()
    query.data = data
    query.from_user.id = player.tg_id
    query.from_user.username = player.username
    query.message.message_id = message_id
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock(side_effect=edit_error)
    update = SimpleNamespace(
        callback_query=query,
        effective_chat=SimpleNamespace(id=CHAT_ID, send_message=AsyncMock()),
    )
    context = SimpleNamespace(
        db_session=jail.session, game=jail.game, tg_user=player, bot=bot or _bot(),
    )
    await handler.__wrapped__(update, context)
    return query, update.effective_chat.send_message


def _add_players(jail, count):
    added = []
    for index in range(count):
        player = TGUser(tg_id=6500 + index, username=f"q{index:02}", first_name=f"Q{index}")
        jail.session.add(player)
        jail.session.commit()
        jail.session.refresh(player)
        jail.session.add(GamePlayer(game_id=jail.game.id, user_id=player.id, is_active=True))
        added.append(player)
    jail.session.commit()
    return added


async def _toggle(jail, admin, target, **kwargs):
    return await _admin_press(
        jail_handlers.handle_jail_admin_toggle_callback, jail,
        jail_handlers.jail_admin_toggle_callback(target.id, admin.tg_id), admin, **kwargs,
    )


async def _open(jail, admin):
    return await _admin_press(
        jail_handlers.handle_jail_admin_callback, jail,
        jail_handlers.jail_admin_callback(admin.tg_id), admin,
    )


async def _confirm(jail, admin, **kwargs):
    return await _admin_press(
        jail_handlers.handle_jail_admin_confirm_callback, jail,
        jail_handlers.jail_admin_confirm_callback(admin.tg_id), admin, **kwargs,
    )


def test_admin_callback_data_fits_and_matches_patterns():
    big = 10 ** 12
    for pattern, data in (
        (r"^jail_adm_\d+$", jail_handlers.jail_admin_callback(big)),
        (r"^jail_adm_t_\d+_\d+$", jail_handlers.jail_admin_toggle_callback(2 ** 31, big)),
        (r"^jail_adm_p_\d+_\d+$", jail_handlers.jail_admin_page_callback(9, big)),
        (r"^jail_adm_ok_\d+$", jail_handlers.jail_admin_confirm_callback(big)),
    ):
        assert re.match(pattern, data) and len(data.encode()) <= 64


@pytest.mark.asyncio
@pytest.mark.parametrize("handler_name, data", [
    ("handle_jail_admin_callback", "jail_adm_{owner}"),
    ("handle_jail_admin_toggle_callback", "jail_adm_t_{target}_{owner}"),
    ("handle_jail_admin_page_callback", "jail_adm_p_0_{owner}"),
    ("handle_jail_admin_confirm_callback", "jail_adm_ok_{owner}"),
])
@pytest.mark.parametrize("bot_kwargs", [{"status": "member"}, {"error": TelegramError("boom")}])
async def test_admin_rights_are_checked_on_every_step(jail, handler_name, data, bot_kwargs):
    admin = jail.players[0]
    await _open(jail, admin)
    await _toggle(jail, admin, jail.players[1])

    query, send = await _admin_press(
        getattr(jail_handlers, handler_name), jail,
        data.format(owner=admin.tg_id, target=jail.players[2].id), admin, bot=_bot(**bot_kwargs),
    )

    query.answer.assert_awaited_once_with(JAIL_ERRORS["admin_only"], show_alert=True)
    query.edit_message_text.assert_not_awaited()
    send.assert_not_awaited()
    assert jail.session.exec(select(JailSentence)).all() == []


@pytest.mark.asyncio
async def test_admin_screen_is_personal_and_needs_registration(jail):
    admin, other = jail.players[:2]
    foreign, _ = await _admin_press(
        jail_handlers.handle_jail_admin_callback, jail,
        jail_handlers.jail_admin_callback(admin.tg_id), other,
    )
    foreign.answer.assert_awaited_once_with(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)

    stranger = TGUser(tg_id=9999, username="s", first_name="S")
    jail.session.add(stranger)
    jail.session.commit()
    query, _ = await _open(jail, stranger)
    query.answer.assert_awaited_once_with(JAIL_ERRORS["not_registered"], show_alert=True)


@pytest.mark.asyncio
async def test_admin_arrest_flow(jail):
    admin, one, two = jail.players
    admin.username = None
    admin.first_name = "<Boss>"
    await _open(jail, admin)
    await _toggle(jail, admin, one)
    await _toggle(jail, admin, admin)
    await _toggle(jail, admin, two)
    query, _ = await _toggle(jail, admin, two)  # снять отметку
    markup = query.edit_message_text.call_args.kwargs["reply_markup"]
    assert [b.text for row in markup.inline_keyboard for b in row if b.text.startswith("✅")] == [
        "✅ <Boss>", "✅ p1",
    ]

    query, send = await _confirm(jail, admin)

    sentences = jail.session.exec(select(JailSentence).order_by(JailSentence.id)).all()
    assert [s.user_id for s in sentences] == [one.id, admin.id]
    send.assert_awaited_once()
    text = send.call_args.args[0]
    assert "По личному распоряжению &lt;Boss&gt; садятся: p1, &lt;Boss&gt;." in text
    assert _callbacks(send.call_args.kwargs["reply_markup"]) == [
        jail_handlers.jail_bail_callback(s.id) for s in sentences
    ]
    assert [c.kwargs["user_id"] for c in jail.sync.await_args_list] == [one.id, admin.id]

    again, send = await _confirm(jail, admin)
    again.answer.assert_awaited_once_with(
        JAIL_ERROR_ADMIN_COOLDOWN.format(date="24.06"), show_alert=True,
    )
    send.assert_not_awaited()
    assert len(jail.session.exec(select(JailSentence)).all()) == 2


@pytest.mark.asyncio
async def test_jail_view_replaces_admin_arrest_with_next_date_only_for_listed_admin(jail):
    admin, target, other = jail.players
    jail.config.constants.jail_admin_usernames = [admin.username]
    await _open(jail, admin)
    await _toggle(jail, admin, target)
    await _confirm(jail, admin)

    for player in (admin, other):
        text, keyboard = jail_handlers.build_jail_view(
            jail.session, jail.game.id, player.id, player.tg_id, jail.config.constants,
            NOW.date(), username=player.username,
        )
        assert jail_handlers.jail_admin_callback(player.tg_id) not in _callbacks(keyboard)
        next_date = NOW.date() + timedelta(days=jail.config.constants.jail_admin_cooldown_days)
        assert (f"{next_date:%d.%m}" in text) is (player == admin)


@pytest.mark.asyncio
async def test_admin_selection_limit_pages_and_stale_screen(jail):
    admin = jail.players[0]
    extra = _add_players(jail, 45)
    query, _ = await _open(jail, admin)
    markup = query.edit_message_text.call_args.kwargs["reply_markup"]
    assert jail_handlers.jail_admin_page_callback(1, admin.tg_id) in _callbacks(markup)

    for player in extra[:5]:
        await _toggle(jail, admin, player)
    query, _ = await _toggle(jail, admin, extra[5])
    query.answer.assert_awaited_once_with(JAIL_ERROR_ADMIN_LIMIT.format(max=5), show_alert=True)

    query, _ = await _admin_press(
        jail_handlers.handle_jail_admin_page_callback, jail,
        jail_handlers.jail_admin_page_callback(1, admin.tg_id), admin,
    )
    assert "Выбрано: 5 из 5" in query.edit_message_text.call_args.args[0]

    stale, send = await _confirm(jail, admin, message_id=2)
    stale.answer.assert_awaited_once_with(JAIL_ERRORS["admin_stale"], show_alert=True)
    send.assert_not_awaited()
    assert jail.session.exec(select(JailSentence)).all() == []


@pytest.mark.asyncio
async def test_admin_confirm_with_nothing_selected(jail):
    admin = jail.players[0]
    await _open(jail, admin)

    query, send = await _confirm(jail, admin)

    query.answer.assert_awaited_once_with(JAIL_ERRORS["admin_empty"], show_alert=True)
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_selection_follows_the_visible_screen(jail):
    admin, one, two = jail.players
    await _open(jail, admin)
    await _toggle(jail, admin, one)

    # Экран не перерисовался - отметка не засчитана
    with pytest.raises(TelegramError):
        await _toggle(jail, admin, two, edit_error=TelegramError("Flood control exceeded"))
    # Экран уже такой же - отметка в силе, кнопка не зависает
    query, _ = await _toggle(jail, admin, admin, edit_error=TelegramError("Message is not modified"))
    query.answer.assert_awaited_once_with()

    await _confirm(jail, admin)
    sentences = jail.session.exec(select(JailSentence).order_by(JailSentence.id)).all()
    assert [s.user_id for s in sentences] == [one.id, admin.id]


@pytest.mark.asyncio
async def test_admin_confirm_handles_late_cooldown(jail, mocker):
    admin, one, _ = jail.players
    await _open(jail, admin)
    await _toggle(jail, admin, one)
    mocker.patch.object(jail_handlers.jail_service, "jail_by_admin", return_value=(False, "admin_cooldown", []))
    mocker.patch.object(
        jail_handlers.jail_service, "get_admin_arrest_next_date", side_effect=[None, date(2026, 6, 22)],
    )
    query, send = await _confirm(jail, admin)
    assert "22.06" in query.answer.call_args.args[0]
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_usernames_replace_admin_rights(jail):
    listed, one, other = jail.players
    jail.config.constants.jail_admin_usernames = ["@P0"]
    member = _bot(status="member")

    screens = {}
    for player in (listed, other):
        query, _ = await _admin_press(
            jail_handlers.handle_shop_jail_callback, jail, jail_handlers.jail_callback(player.tg_id), player,
        )
        screens[player.id] = _callbacks(query.edit_message_text.call_args.kwargs["reply_markup"])
    assert jail_handlers.jail_admin_callback(listed.tg_id) in screens[listed.id]
    assert jail_handlers.jail_admin_callback(other.tg_id) not in screens[other.id]

    await _admin_press(
        jail_handlers.handle_jail_admin_callback, jail,
        jail_handlers.jail_admin_callback(listed.tg_id), listed, bot=member,
    )
    await _toggle(jail, listed, one, bot=member)
    await _confirm(jail, listed, bot=member)
    assert jail.session.exec(select(JailSentence)).one().user_id == one.id


@pytest.mark.asyncio
@pytest.mark.parametrize("username", ["p2", None])
@pytest.mark.parametrize("handler_name, data", [
    ("handle_jail_admin_callback", "jail_adm_{owner}"),
    ("handle_jail_admin_toggle_callback", "jail_adm_t_{target}_{owner}"),
    ("handle_jail_admin_page_callback", "jail_adm_p_0_{owner}"),
    ("handle_jail_admin_confirm_callback", "jail_adm_ok_{owner}"),
])
async def test_chat_admin_outside_the_list_is_rejected(jail, handler_name, data, username):
    other = jail.players[2]
    other.username = username
    jail.config.constants.jail_admin_usernames = ["p0"]
    query, send = await _admin_press(
        getattr(jail_handlers, handler_name), jail,
        data.format(owner=other.tg_id, target=jail.players[1].id), other, bot=_bot(status="creator"),
    )
    query.answer.assert_awaited_once_with(JAIL_ERRORS["admin_not_listed"], show_alert=True)
    send.assert_not_awaited()
    assert jail.session.exec(select(JailSentence)).all() == []


def _arrest_buttons(jail):
    officer = jail.players[0]
    _, keyboard = jail_handlers.build_jail_view(
        jail.session, jail.game.id, officer.id, officer.tg_id, jail.config.constants,
        jail_handlers.current_datetime().date(),
    )
    return [b for row in keyboard.inline_keyboard for b in row if b.callback_data.startswith("jail_put_")]


@pytest.mark.asyncio
@pytest.mark.parametrize("old_case", ["current", "cancelled", "other_draw", "legacy"])
async def test_officer_selects_a_specific_fight_in_the_current_draw(jail, old_case):
    officer, player, opponent = jail.players
    first = jail.session.exec(select(CoinDuel)).one()
    tomorrow = NOW.date() + timedelta(days=1)
    second = CoinDuel(
        game_id=jail.game.id, challenger_id=player.id, target_id=officer.id,
        created_year=NOW.year, created_day=NOW.timetuple().tm_yday, year=tomorrow.year,
        day=tomorrow.timetuple().tm_yday, challenger_stake=2, target_stake=2,
    )
    jail.session.add(second)
    jail.session.commit()
    a, b = _arrest_buttons(jail)
    assert a.callback_data != b.callback_data
    assert opponent.username in a.text and f"{NOW:%d.%m}" in a.text
    assert officer.username in b.text and f"{tomorrow:%d.%m}" in b.text
    handler = jail_handlers.handle_jail_put_callback
    data = b.callback_data
    if old_case != "current":
        if old_case == "cancelled":
            first.status = "cancelled"
            data = a.callback_data
        elif old_case == "other_draw":
            jail.session.add(GameResult(
                game_id=jail.game.id, winner_id=player.id, year=NOW.year, day=NOW.timetuple().tm_yday,
                created_at=NOW,
            ))
        else:
            data = f"jail_put_{player.id}_duel_{officer.tg_id}"
        jail.session.commit()
        query, send = await _press(handler, jail, data, officer)
        send.assert_not_awaited()
        assert jail.session.exec(select(JailSentence)).all() == []
        assert query.answer.await_args.kwargs["show_alert"]
        assert data not in _callbacks(query.edit_message_text.await_args.kwargs["reply_markup"])
        data = _arrest_buttons(jail)[-1].callback_data
    await _press(handler, jail, data, officer)
    sentence = jail.session.exec(select(JailSentence)).one()
    assert sentence.duel_id == second.id
    assert _arrest_buttons(jail) == []


@pytest.mark.asyncio
async def test_a_replaced_overdue_loan_requires_a_new_arrest_button(jail):
    from bot.app.models import CoinCredit

    officer, _, player = jail.players
    values = dict(
        game_id=jail.game.id, user_id=player.id, rate_bp=1400, term_days=7, principal=10, interest=1,
        opened_date=NOW.date() - timedelta(days=7), due_on=NOW.date(), overdue_since=NOW.date(),
    )
    loan = CoinCredit(**values)
    jail.session.add(loan)
    jail.session.commit()
    data = next(b.callback_data for b in _arrest_buttons(jail) if "_credit_" in b.callback_data)
    loan.status = "repaid"
    jail.session.flush()
    new = CoinCredit(**values)
    jail.session.add(new)
    jail.session.commit()
    handler = jail_handlers.handle_jail_put_callback
    query, send = await _press(handler, jail, data, officer)
    send.assert_not_awaited()
    assert jail.session.exec(select(JailSentence)).all() == []
    refreshed = _callbacks(query.edit_message_text.await_args.kwargs["reply_markup"])
    updated = next(code for code in refreshed if "_credit_" in code)
    assert updated != data
    await _press(handler, jail, updated, officer)
    assert jail.session.exec(select(JailSentence)).one().credit_id == new.id
