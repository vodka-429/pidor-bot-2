import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    DoubleChancePurchase, FinalVoting, Game, GamePlayerEffect, GameResult, PidorCoinTransaction, RouletteTable, TGUser,
)
from bot.handlers.game import selection_service
from bot.handlers.game.commands import (
    handle_final_voting_open_callback, handle_vote_callback, pidor_cmd, pidorfinalstatus_cmd,
    pidoryearresults_cmd,
)
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.draw_schedule_service import (
    MOSCOW_TZ, as_utc, choose_next_draw_at, format_draw_locked,
)
from bot.handlers.game.phrases import stage1, stage2, stage3


@pytest.mark.parametrize('hour', [0, 18])
@pytest.mark.parametrize('today,tomorrow', [
    ('2026-10-18', '2026-10-19'),
    ('2026-10-31', '2026-11-01'),
    ('2026-12-31', '2027-01-01'),
    ('2028-02-28', '2028-02-29'),
])
def test_next_day_uses_moscow_calendar_and_inclusive_hours(mocker, hour, today, tomorrow):
    # 00:05 Moscow is still the previous UTC date.
    now = datetime.fromisoformat(today).replace(hour=0, minute=5, tzinfo=MOSCOW_TZ)
    rng = mocker.patch('bot.handlers.game.draw_schedule_service.random.randint', return_value=hour)
    result = choose_next_draw_at(now.astimezone(timezone.utc))
    assert result.tzinfo == timezone.utc
    assert result.astimezone(MOSCOW_TZ) == datetime.fromisoformat(tomorrow).replace(hour=hour, tzinfo=MOSCOW_TZ)
    rng.assert_called_once_with(0, 18)


def test_countdown_rounds_up_to_minute():
    opening = datetime(2026, 10, 18, tzinfo=MOSCOW_TZ)
    text = format_draw_locked(opening, opening - timedelta(seconds=1))
    assert '18.10.2026 с 00:00 МСК' in text
    assert '0 ч 1 мин' in text


@pytest.fixture
def scheduled_game(mocker):
    engine = create_engine('sqlite://')
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        players = [TGUser(tg_id=i, first_name=f'Player{i}', username=f'player{i}') for i in (1, 2)]
        game = Game(chat_id=-1003932067905, players=players)
        session.add(game)
        session.commit()
        for player in players:
            session.add(GamePlayerEffect(game_id=game.id, user_id=player.id))
        session.commit()
        config = ChatConfig(chat_id=game.chat_id, constants=GameConstants(
            random_start_enabled=True, changelog_enabled=False,
            achievements_enabled=False, birthday_enabled=False,
            reroll_enabled=False, give_coins_enabled=False,
            game_result_time_delay=0,
        ))
        mocker.patch('bot.handlers.game.commands.get_config', return_value=config)
        mocker.patch('bot.handlers.game.config.get_config', return_value=config)
        mocker.patch('bot.handlers.game.changelog_service.get_config', return_value=config)
        clock = mocker.patch('bot.handlers.game.commands.current_datetime', return_value=datetime(2026, 10, 18, tzinfo=MOSCOW_TZ))
        rng = mocker.patch('bot.handlers.game.draw_schedule_service.random.randint', return_value=14)
        selection = mocker.spy(selection_service, 'select_winner_with_effects')
        chat = SimpleNamespace(id=game.chat_id, send_message=AsyncMock())
        update = SimpleNamespace(
            effective_chat=chat,
            message=SimpleNamespace(reply_markdown_v2=AsyncMock(), is_from_offline=None),
        )
        context = SimpleNamespace(db_session=session, tg_user=players[0], game=game, bot=AsyncMock())
        yield SimpleNamespace(
            engine=engine, session=session, game=game, players=players,
            config=config, clock=clock, rng=rng, selection=selection,
            update=update, context=context,
        )
    engine.dispose()


@pytest.mark.asyncio
async def test_first_draw_persists_schedule_and_repeat_shows_it(scheduled_game):
    env = scheduled_game
    await pidor_cmd(env.update, env.context)
    expected = datetime(2026, 10, 19, 14, tzinfo=MOSCOW_TZ)
    assert as_utc(env.game.next_draw_at) == expected.astimezone(timezone.utc)
    result = env.session.exec(select(GameResult)).one()
    assert (result.game_id, result.year, result.day) == (env.game.id, 2026, 291)
    coins = env.session.exec(select(PidorCoinTransaction)).all()
    assert coins
    send_message = env.update.effective_chat.send_message
    assert send_message.await_args.args[0].endswith('19.10.2026 с 14:00 МСК.')
    sent_count = send_message.await_count
    await pidor_cmd(env.update, env.context)
    assert send_message.await_count == sent_count
    env.rng.assert_called_once()
    assert '19\\.10\\.2026 с 14:00 МСК' in env.update.message.reply_markdown_v2.await_args.args[0]
    assert len(env.session.exec(select(PidorCoinTransaction)).all()) == len(coins)
    with Session(env.engine) as restarted:
        assert as_utc(restarted.get(Game, env.game.id).next_draw_at) == expected.astimezone(timezone.utc)


@pytest.mark.asyncio
async def test_roulette_survives_scheduled_opening_until_actual_draw(scheduled_game, mocker):
    from bot.handlers.game import roulette_handlers, roulette_service
    from bot.handlers.game.coin_service import add_coins
    from bot.handlers.game.transfer_service import get_or_create_chat_bank

    env = scheduled_game
    env.config.constants.roulette_enabled = True
    mocker.patch.object(roulette_handlers, "get_config", return_value=env.config)
    mocker.patch.object(roulette_handlers, "current_datetime", env.clock)
    mocker.patch.object(roulette_service, "get_config_by_game_id", return_value=env.config)
    mocker.patch.object(roulette_service, "roll_number", return_value=11)
    announce = mocker.patch.object(roulette_handlers, "announce_roulette_spin", new_callable=AsyncMock)
    chat, bot, session = env.update.effective_chat, env.context.bot, env.session
    chat.send_message.return_value = SimpleNamespace(message_id=401, date=env.clock.return_value)
    await pidor_cmd(env.update, env.context)
    first = session.exec(select(GameResult)).one()
    first.created_at = as_utc(env.clock.return_value).replace(tzinfo=None)
    session.commit()
    first_key = first.year, first.day
    button = chat.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == roulette_handlers.open_callback_data(env.game.id, *first_key)

    # Время старта уже наступило, но /pidor пока никто не запустил.
    env.clock.return_value = as_utc(env.game.next_draw_at).astimezone(MOSCOW_TZ) + timedelta(hours=2)
    bank = get_or_create_chat_bank(session, env.game.id)
    bank.balance = 200
    player = env.context.tg_user
    add_coins(session, env.game.id, player.id, 20, first.year)
    bot.send_message.return_value = SimpleNamespace(message_id=501)
    await roulette_handlers.roulette_cmd(env.update, env.context)
    table = session.exec(select(RouletteTable)).one()
    assert (table.opened_year, table.opened_day) == first_key
    ok, _, bet = roulette_service.place_bet(
        session, env.game.id, player.id, table.id, "black", env.clock.return_value.date(),
    )
    assert ok
    bot.send_message.return_value = SimpleNamespace(message_id=502)
    await roulette_handlers.roulette_cmd(env.update, env.context)
    assert session.exec(select(RouletteTable)).one().message_id == 502

    chat.send_message.return_value = SimpleNamespace(message_id=402, date=env.clock.return_value)
    await pidor_cmd(env.update, env.context)
    announce.assert_awaited_once()
    assert table.status == "spun" and table.total_paid == 2 * bet.amount
    next_button = chat.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert next_button.callback_data == roulette_handlers.open_callback_data(
        env.game.id, table.spin_year, table.spin_day,
    )
    assert next_button.callback_data != button.callback_data


@pytest.mark.asyncio
@pytest.mark.parametrize('offline_flag,expected_text,expected_parse_mode', [
    (None, 'First stage', None),
    (False, 'First stage', None),
    (True, '🚨 <b>ОТЛОЖЕНКУ КИДАЮТ ПИДОРЫ!</b>', 'HTML'),
])
async def test_draw_reminder_requires_offline_flag(
    scheduled_game, mocker, offline_flag, expected_text, expected_parse_mode,
):
    env = scheduled_game
    env.update.message.is_from_offline = offline_flag
    mocker.patch.object(stage1, 'phrases', ['First stage'])
    await pidor_cmd(env.update, env.context)
    first, second, third, result = env.update.effective_chat.send_message.await_args_list[-4:]
    assert first.args[0] == expected_text
    assert first.kwargs.get('parse_mode') == expected_parse_mode
    assert second.args[0] in stage2.phrases
    assert third.args[0] in stage3.phrases
    assert 'ОТЛОЖЕНКУ КИДАЮТ ПИДОРЫ' not in result.args[0]


@pytest.mark.asyncio
async def test_locked_draw_does_not_change_game_and_opens_on_boundary(scheduled_game):
    env = scheduled_game
    opening = datetime(2026, 10, 19, 18, tzinfo=MOSCOW_TZ)
    env.game.next_draw_at = opening.astimezone(timezone.utc)
    purchase = DoubleChancePurchase(game_id=env.game.id, buyer_id=env.players[0].id,
                                   target_id=env.players[0].id, year=2026, day=292)
    env.session.add(purchase)
    env.session.commit()
    env.clock.return_value = opening - timedelta(seconds=1)
    for _ in range(2):
        await pidor_cmd(env.update, env.context)
    env.selection.assert_not_called()
    env.rng.assert_not_called()
    assert not env.session.exec(select(GameResult)).all()
    assert not env.session.exec(select(PidorCoinTransaction)).all()
    assert not purchase.is_used
    assert env.update.effective_chat.send_message.await_count == 2
    assert '0 ч 1 мин' in env.update.effective_chat.send_message.await_args.args[0]
    env.clock.return_value = opening
    await pidor_cmd(env.update, env.context)
    assert len(env.session.exec(select(GameResult)).all()) == 1
    env.rng.assert_called_once()


@pytest.mark.asyncio
async def test_missed_day_does_not_delay_current_draw(scheduled_game):
    env = scheduled_game
    env.game.next_draw_at = datetime(2026, 10, 19, 18, tzinfo=MOSCOW_TZ).astimezone(timezone.utc)
    env.session.commit()
    env.clock.return_value = datetime(2026, 10, 20, tzinfo=MOSCOW_TZ)
    await pidor_cmd(env.update, env.context)
    assert env.session.exec(select(GameResult)).one().day == 293
    assert as_utc(env.game.next_draw_at) == datetime(2026, 10, 21, 14, tzinfo=MOSCOW_TZ).astimezone(timezone.utc)


@pytest.mark.asyncio
async def test_disabled_keeps_legacy_behavior(scheduled_game):
    env = scheduled_game
    env.config.constants.random_start_enabled = False
    env.update.message.is_from_offline = True
    # Even a retained future schedule must not affect a disabled feature.
    future = datetime(2026, 10, 20, tzinfo=timezone.utc)
    env.game.next_draw_at = future
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    env.rng.assert_not_called()
    assert env.update.effective_chat.send_message.await_args_list[-4].args[0] in stage1.phrases
    assert len(env.session.exec(select(GameResult)).all()) == 1
    assert as_utc(env.game.next_draw_at) == future


@pytest.mark.asyncio
async def test_enabled_works_before_original_activation_date(scheduled_game):
    env = scheduled_game
    env.clock.return_value = datetime(2026, 10, 17, 18, 30, tzinfo=MOSCOW_TZ)
    await pidor_cmd(env.update, env.context)
    result = env.session.exec(select(GameResult)).one()
    assert (result.year, result.day) == (2026, 290)
    assert as_utc(env.game.next_draw_at) == datetime(2026, 10, 18, 14, tzinfo=MOSCOW_TZ).astimezone(timezone.utc)


@pytest.mark.asyncio
async def test_existing_result_without_schedule_only_announces_release(scheduled_game):
    env = scheduled_game
    env.clock.return_value = datetime(2026, 10, 17, 18, 30, tzinfo=MOSCOW_TZ)
    env.config.constants.changelog_enabled = True
    result = GameResult(game_id=env.game.id, winner_id=env.players[0].id, year=2026, day=290)
    env.session.add(result)
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    await pidor_cmd(env.update, env.context)
    env.selection.assert_not_called()
    env.rng.assert_not_called()
    assert env.game.next_draw_at is None
    assert env.session.exec(select(GameResult)).one().id == result.id
    assert not env.session.exec(select(PidorCoinTransaction)).all()
    env.update.effective_chat.send_message.assert_awaited_once()
    assert 'Случайное время' in env.update.effective_chat.send_message.await_args.args[0]
    assert env.update.message.reply_markdown_v2.await_count == 2


@pytest.mark.asyncio
async def test_failed_transaction_rolls_back_result_rewards_and_schedule(scheduled_game, mocker):
    env = scheduled_game
    # Fail the actual commit after the result, rewards and schedule were staged.
    def fail_commit():
        assert env.game.next_draw_at is not None
        raise IntegrityError('commit', {}, RuntimeError('test failure'))
    mocker.patch.object(env.session, 'commit', side_effect=fail_commit)
    with pytest.raises(IntegrityError):
        await pidor_cmd(env.update, env.context)
    env.session.rollback()
    with Session(env.engine) as restarted:
        assert restarted.get(Game, env.game.id).next_draw_at is None
        assert not restarted.exec(select(GameResult)).all()
        assert not restarted.exec(select(PidorCoinTransaction)).all()


@pytest.mark.asyncio
async def test_telegram_failure_keeps_committed_schedule(scheduled_game):
    env = scheduled_game
    # First message is the missed-days notice; second is sent after commit.
    env.update.effective_chat.send_message.side_effect = [None, RuntimeError('Telegram unavailable')]
    with pytest.raises(RuntimeError, match='Telegram unavailable'):
        await pidor_cmd(env.update, env.context)
    assert env.session.exec(select(GameResult)).one()
    await pidor_cmd(env.update, env.context)
    env.rng.assert_called_once()
    assert '14:00' in env.update.message.reply_markdown_v2.await_args.args[0]


@pytest.mark.asyncio
async def test_unsuccessful_draw_does_not_create_schedule(scheduled_game):
    env = scheduled_game
    env.game.players.clear()
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    assert env.game.next_draw_at is None
    env.rng.assert_not_called()


@pytest.mark.asyncio
async def test_all_protected_does_not_create_schedule(scheduled_game):
    env = scheduled_game
    for effect in env.session.exec(select(GamePlayerEffect)).all():
        effect.immunity_year = 2026
        effect.immunity_day = 291
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    assert env.game.next_draw_at is None
    assert not env.session.exec(select(GameResult)).all()
    env.rng.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('now,year,day', [('2027-01-01', 2027, 1), ('2028-03-01', 2028, 61)])
async def test_results_keep_year_and_day_of_year(scheduled_game, now, year, day):
    env = scheduled_game
    env.clock.return_value = datetime.fromisoformat(now).replace(tzinfo=MOSCOW_TZ)
    await pidor_cmd(env.update, env.context)
    result = env.session.exec(select(GameResult)).one()
    assert (result.game_id, result.year, result.day) == (env.game.id, year, day)
    assert as_utc(env.game.next_draw_at).astimezone(MOSCOW_TZ).date() == env.clock.return_value.date() + timedelta(days=1)


@pytest.mark.asyncio
async def test_reroll_does_not_change_next_opening(scheduled_game):
    from bot.handlers.game.coin_service import add_coins
    from bot.handlers.game.reroll_service import execute_reroll

    env = scheduled_game
    await pidor_cmd(env.update, env.context)
    opening = as_utc(env.game.next_draw_at)
    env.config.constants.reroll_enabled = True
    add_coins(env.session, env.game.id, env.players[0].id, 100, 2026, 'test')
    result = env.session.exec(select(GameResult)).one()
    execute_reroll(env.session, env.game.id, result.year, result.day, env.players[0].id,
                   env.players, env.clock.return_value.date())
    assert as_utc(env.game.next_draw_at) == opening
    env.rng.assert_called_once()


@pytest.mark.asyncio
async def test_chats_have_independent_schedules(scheduled_game):
    env = scheduled_game
    await pidor_cmd(env.update, env.context)
    first_game_id = env.game.id
    first_opening = as_utc(env.game.next_draw_at)
    other = Game(chat_id=-1001392307997, players=env.players)
    env.session.add(other)
    env.session.commit()
    env.update.effective_chat.id = other.chat_id
    env.rng.return_value = 0
    await pidor_cmd(env.update, env.context)
    assert as_utc(other.next_draw_at) == datetime(2026, 10, 19, tzinfo=MOSCOW_TZ).astimezone(timezone.utc)
    assert as_utc(env.session.get(Game, first_game_id).next_draw_at) == first_opening


@pytest.mark.asyncio
@pytest.mark.parametrize('opening_balance,partner_balance', [
    (4, 612),   # +10 would move the poorest player up to second from the bottom.
    (14, 228),  # +10 would take the second-poorest player out of the bottom two.
])
async def test_self_draw_swaps_opening_balances_before_bonus_and_duel(
    scheduled_game, mocker, opening_balance, partner_balance,
):
    from bot.handlers.game.coin_service import add_coins, get_balance
    from bot.handlers.game.duel_service import create_duel

    env = scheduled_game
    env.config.constants.coin_swap_enabled = True
    env.config.constants.duel_enabled = True
    winner, leader = env.players
    others = [TGUser(tg_id=i, first_name=f'Player{i}') for i in range(3, 26)]
    env.game.players.extend(others)
    env.session.flush()
    today = env.clock.return_value.date()
    balances = [opening_balance + 5, 627, 228, 13, 15, *range(50, 70)]
    for player, balance in zip([winner, leader, *others], balances):
        add_coins(env.session, env.game.id, player.id, balance, today.year, 'seed', auto_commit=False)
    created, reason, duel = create_duel(
        env.session, env.game.id, winner.id, leader.id, 5, today - timedelta(days=1),
    )
    assert created, reason
    assert (duel.challenger_stake, duel.target_stake) == (5, 15)
    _force_winner(mocker, winner)
    mocker.patch('bot.handlers.game.duel_service.roll_die', side_effect=[6, 1])
    mocker.patch('bot.handlers.game.duel_service.calculate_commission_amount', return_value=2)

    await pidor_cmd(env.update, env.context)

    partner = leader if partner_balance == 612 else others[0]
    transactions = env.session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.user_id == winner.id,
    ).order_by(PidorCoinTransaction.id)).all()
    assert [(tx.reason, tx.amount) for tx in transactions] == [
        ('seed', opening_balance + 5), ('duel_stake', -5),
        ('coin_swap_receive', partner_balance - opening_balance),
        ('self_pidor_win', 10), ('duel_win', 18),
    ]
    assert get_balance(env.session, env.game.id, partner.id) == opening_balance
    assert get_balance(env.session, env.game.id, winner.id) == partner_balance + 10 + 18
    receipt = env.update.effective_chat.send_message.await_args.args[0]
    assert f'{opening_balance} → {partner_balance}' in receipt
    assert f'{partner_balance} → {opening_balance}' in receipt


def _reroll_env(env, winner_idx, today_winner_idx, previous_winner_idx=None):
    """Prepare a drawn day with `today_winner_idx` as winner; optionally a win on the previous day."""
    from bot.handlers.game.coin_service import add_coins

    env.config.constants.reroll_enabled = True
    env.config.constants.achievements_enabled = True
    now = env.clock.return_value
    year, day = now.year, now.timetuple().tm_yday
    if previous_winner_idx is not None:
        env.session.add(GameResult(game_id=env.game.id, year=year, day=day - 1,
                                   winner_id=env.players[previous_winner_idx].id))
    env.session.add(GameResult(game_id=env.game.id, year=year, day=day,
                               winner_id=env.players[today_winner_idx].id, reroll_available=True))
    env.session.commit()
    add_coins(env.session, env.game.id, env.players[0].id, 100, year, 'test')
    return year, day


def _force_winner(mocker, player):
    from bot.handlers.game.selection_service import SelectionResult

    return mocker.patch(
        'bot.handlers.game.selection_service.select_winner_with_effects',
        return_value=SelectionResult(
            winner=player, had_immunity=False, had_double_chance=False, all_protected=False),
    )


def _reroll(env, year, day):
    from bot.handlers.game.reroll_service import execute_reroll

    return execute_reroll(env.session, env.game.id, year, day, env.players[0].id,
                          env.players, env.clock.return_value.date())


def _achievements(env, user):
    from bot.app.models import UserAchievement

    return {a.achievement_code for a in env.session.exec(
        select(UserAchievement).where(UserAchievement.user_id == user.id)).all()}


def _ach_transactions(env, user):
    return env.session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.user_id == user.id,
        PidorCoinTransaction.reason.like('achievement_%'))).all()


def test_failed_reroll_with_new_player_charges_only_on_retry(scheduled_game, mocker):
    from bot.handlers.game.coin_service import get_balance

    env = scheduled_game
    year, day = _reroll_env(env, winner_idx=1, today_winner_idx=0)
    payer, winner = env.players
    # A player joining after the draw has no effects row yet.
    newcomer = TGUser(tg_id=3, first_name='Player3')
    env.game.players.append(newcomer)
    env.session.commit()
    env.players = [payer, winner, newcomer]
    game_id, payer_id, winner_id = env.game.id, payer.id, winner.id
    effects = select(GamePlayerEffect).where(GamePlayerEffect.user_id == newcomer.id)
    mocker.patch.object(selection_service, 'random').choice.return_value = winner
    mocker.patch(
        'bot.handlers.game.reroll_service.check_and_award_achievements',
        side_effect=[RuntimeError('award failed'), []],
    )

    with pytest.raises(RuntimeError, match='award failed'):
        _reroll(env, year, day)
    env.session.rollback()
    with Session(env.engine) as check:
        result = check.exec(select(GameResult)).one()
        assert result.reroll_available and result.winner_id == payer_id
        assert get_balance(check, game_id, payer_id) == 100
        assert get_balance(check, game_id, winner_id) == 0
        assert check.exec(effects).first() is None

    _reroll(env, year, day)
    env.session.close()
    with Session(env.engine) as check:
        result = check.exec(select(GameResult)).one()
        assert not result.reroll_available and result.winner_id == winner_id
        assert get_balance(check, game_id, payer_id) == 100 - env.config.constants.reroll_price
        assert get_balance(check, game_id, winner_id) == env.config.constants.coins_per_win
        assert check.exec(effects).one().game_id == game_id


def test_reroll_awards_first_blood_to_new_winner(scheduled_game, mocker):
    env = scheduled_game
    year, day = _reroll_env(env, 1, today_winner_idx=0)
    _force_winner(mocker, env.players[1])

    old, new, _, awarded, _ = _reroll(env, year, day)

    assert new.id == env.players[1].id
    assert [a.achievement_code for a in awarded] == ['first_blood']
    assert _achievements(env, env.players[1]) == {'first_blood'}
    assert [t.reason for t in _ach_transactions(env, env.players[1])] == ['achievement_first_blood']


def test_reroll_awards_streak_to_yesterdays_winner(scheduled_game, mocker):
    env = scheduled_game
    year, day = _reroll_env(env, 1, today_winner_idx=0, previous_winner_idx=1)
    _force_winner(mocker, env.players[1])

    _, _, _, awarded, _ = _reroll(env, year, day)

    # two wins in the year, so no first blood; streak of two days
    assert [a.achievement_code for a in awarded] == ['streak_2']
    assert _achievements(env, env.players[1]) == {'streak_2'}


def test_reroll_same_player_does_not_duplicate_achievements(scheduled_game, mocker):
    from bot.app.models import UserAchievement
    from bot.handlers.game.achievement_service import check_and_award_achievements

    env = scheduled_game
    year, day = _reroll_env(env, 0, today_winner_idx=0)
    check_and_award_achievements(env.session, env.game.id, env.players[0].id, year, day)
    env.session.commit()
    tx_before = len(_ach_transactions(env, env.players[0]))
    assert tx_before == 1
    _force_winner(mocker, env.players[0])

    _, _, _, awarded, _ = _reroll(env, year, day)

    assert awarded == []
    assert len(env.session.exec(select(UserAchievement)).all()) == 1
    assert len(_ach_transactions(env, env.players[0])) == tx_before


def test_reroll_keeps_old_winner_achievements(scheduled_game, mocker):
    from bot.handlers.game.achievement_service import check_and_award_achievements

    env = scheduled_game
    year, day = _reroll_env(env, 1, today_winner_idx=0)
    check_and_award_achievements(env.session, env.game.id, env.players[0].id, year, day)
    env.session.commit()
    old_before = _achievements(env, env.players[0])
    old_tx = len(_ach_transactions(env, env.players[0]))
    assert old_before == {'first_blood'}
    _force_winner(mocker, env.players[1])

    _reroll(env, year, day)

    assert _achievements(env, env.players[0]) == old_before
    assert len(_ach_transactions(env, env.players[0])) == old_tx


def test_reroll_respects_achievements_disabled(scheduled_game, mocker):
    env = scheduled_game
    year, day = _reroll_env(env, 1, today_winner_idx=0)
    env.config.constants.achievements_enabled = False
    _force_winner(mocker, env.players[1])

    _, _, _, awarded, _ = _reroll(env, year, day)

    assert awarded == []
    assert _achievements(env, env.players[1]) == set()


@pytest.fixture
def year_end(scheduled_game, mocker):
    env = scheduled_game
    env.clock.return_value = env.clock.return_value.replace(month=12, day=29, hour=23, minute=55)
    env.rng.return_value = 1
    env.choose = _force_winner(mocker, env.players[0])
    mocker.patch('bot.handlers.game.voting_helpers.is_test_chat', return_value=False)
    mocker.patch('bot.handlers.game.commands.get_enabled_chats', return_value=[env.game.chat_id])
    env.chat = env.update.effective_chat
    env.chat.send_message.return_value = SimpleNamespace(message_id=401, date=env.clock.return_value)
    env.context.bot.send_message.return_value = SimpleNamespace(message_id=501)
    return env


def _seed_december(env, missing=1):
    now = env.clock.return_value
    env.session.add_all([
        GameResult(game_id=env.game.id, winner_id=env.players[day % 2].id, year=now.year, day=day)
        for day in range(missing + 1, now.timetuple().tm_yday)
    ])
    env.session.commit()


async def _draw_december_29(env, missing=1):
    _seed_december(env, missing)
    await pidor_cmd(env.update, env.context)
    markup = env.chat.send_message.await_args.kwargs['reply_markup']
    if markup is None:
        return None
    buttons = [button for row in markup.inline_keyboard for button in row]
    return next((button for button in buttons if button.callback_data.startswith('finalopen_')), None)


async def _open_ballot(env, button):
    env.update.callback_query = SimpleNamespace(
        data=button.callback_data, message=env.chat.send_message.return_value,
        answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
        from_user=SimpleNamespace(id=env.players[0].tg_id),
    )
    await handle_final_voting_open_callback(env.update, env.context)
    env.update.callback_query.answer.assert_awaited_once()


@pytest.mark.parametrize('scheduled', [True, False])
async def test_final_vote_between_draws(year_end, scheduled):
    env = year_end
    env.config.constants.random_start_enabled = scheduled
    env.config.constants.roulette_enabled = True
    button = await _draw_december_29(env)
    assert button.text == '🗳 Начать финальное голосование'
    await _open_ballot(env, button)
    vote = env.session.exec(select(FinalVoting)).one()
    assert json.loads(vote.missed_days_list) == [1]
    assert json.loads(vote.excluded_leaders_data) == [{'player_id': env.players[0].id, 'wins': 182}]
    ballot = env.context.bot.send_message.await_args.kwargs
    assert '30 декабря' in ballot['text'] and '24 часа' not in ballot['text']
    assert len(ballot['reply_markup'].inline_keyboard[0]) == 1
    refreshed = env.context.bot.edit_message_reply_markup.await_args.kwargs['reply_markup']
    assert [b.callback_data.split('_')[0] for row in refreshed.inline_keyboard for b in row] == ['rlopen']

    await _open_ballot(env, button)
    env.context.bot.send_message.assert_awaited_once()
    env.update.callback_query.data = ballot['reply_markup'].inline_keyboard[0][0].callback_data
    await handle_vote_callback(env.update, env.context)
    assert json.loads(vote.votes_data) == {str(env.players[0].tg_id): [env.players[1].id]}
    await pidorfinalstatus_cmd(env.update, env.context)
    assert '23:55 МСК' in env.chat.send_message.await_args.args[0]
    assert '31 декабря' in env.chat.send_message.await_args.args[0]

    await pidor_cmd(env.update, env.context)  # Повторный /pidor 29-го
    assert vote.ended_at is None
    env.clock.return_value += timedelta(minutes=5)
    if scheduled:
        await pidor_cmd(env.update, env.context)
        assert 'Рано!' in env.chat.send_message.await_args.args[0]
        assert vote.ended_at is None
        env.clock.return_value += timedelta(hours=1)

    env.choose.return_value.winner = env.players[1]
    env.choose.return_value.had_immunity = True
    env.choose.return_value.protected_player = env.players[0]
    env.chat.send_message.reset_mock()
    env.chat.send_message.return_value = SimpleNamespace(message_id=402, date=env.clock.return_value)
    await pidor_cmd(env.update, env.context)
    env.context.bot.get_chat_member.assert_not_awaited()
    assert as_utc(vote.ended_at) == as_utc(env.clock.return_value)
    assert not vote.is_results_hidden
    env.context.bot.edit_message_reply_markup.assert_any_await(
        chat_id=env.game.chat_id, message_id=501, reply_markup=None,
    )
    messages = [call.args[0] for call in env.chat.send_message.await_args_list]
    assert 'Результаты финального голосования' in messages[0]
    assert 'защищён' in messages[1]
    assert r'362\.0' in messages[0]  # Без пропуска и без победы 30-го.
    assert 'Таблица за' in messages[-1] and 'player2 — 182' in messages[-1]
    assert 'player1 — 182' in messages[-1]
    filled = env.session.exec(select(GameResult).where(GameResult.day == 1)).one()
    assert filled.winner_id == env.players[1].id and filled.created_at is None
    await pidor_cmd(env.update, env.context)
    assert env.chat.send_message.await_count == len(messages)
    assert len(env.session.exec(select(GameResult)).all()) == env.clock.return_value.timetuple().tm_yday


async def test_final_vote_31_fallback_precedes_year_tiebreaker(year_end):
    env = year_end
    await _open_ballot(env, await _draw_december_29(env))
    env.clock.return_value += timedelta(days=2)
    year = env.clock.return_value.year
    env.update.effective_message = SimpleNamespace(text=f'/pidor{year}')
    await pidoryearresults_cmd(env.update, env.context)
    assert env.chat.send_message.await_args.args[0].startswith(f'*Лидер {year} года* — player1')
    assert env.session.exec(select(FinalVoting)).one().ended_at is None

    env.choose.return_value.winner = env.players[1]
    env.chat.send_message.reset_mock()
    await pidor_cmd(env.update, env.context)

    messages = [call.args[0] for call in env.chat.send_message.await_args_list]
    assert 'Результаты финального голосования' in messages[1]  # После сообщения о пропущенном дне.
    assert 'Таблица за' in messages[-1] and '183' in messages[-1]
    today = env.clock.return_value.timetuple().tm_yday
    days = set(env.session.exec(select(GameResult.day)).all())
    assert 1 in days and today - 1 not in days and today + 1 in days

    extra = env.session.exec(select(GameResult).where(GameResult.day == today + 1)).one()
    await pidoryearresults_cmd(env.update, env.context)
    report = env.chat.send_message.await_args.args[0]
    assert report.startswith(rf'*Пидор {year} года* — {extra.winner.full_username()}\!')
    assert f'{extra.winner.full_username()} — 183' in report


async def test_final_vote_stays_open_on_skipped_or_failed_draw(year_end, mocker):
    env = year_end
    await _open_ballot(env, await _draw_december_29(env))
    env.clock.return_value += timedelta(days=1)
    env.choose.return_value.all_protected = True
    await pidor_cmd(env.update, env.context)
    assert env.session.exec(select(FinalVoting)).one().ended_at is None

    env.choose.return_value.all_protected = False
    env.chat.send_message.reset_mock()
    commit = mocker.patch.object(env.session, 'commit', side_effect=IntegrityError('commit', {}, Exception()))
    with pytest.raises(IntegrityError):
        await pidor_cmd(env.update, env.context)
    env.session.rollback()
    env.chat.send_message.assert_not_awaited()
    with Session(env.engine) as restarted:
        assert restarted.exec(select(FinalVoting)).one().ended_at is None
        assert not restarted.exec(select(GameResult).where(GameResult.day == 1)).all()
    mocker.stop(commit)
    await pidor_cmd(env.update, env.context)
    assert env.session.exec(select(FinalVoting)).one().ended_at is not None
    assert env.session.exec(select(GameResult).where(GameResult.day == 1)).one()


async def _try_unavailable_ballot(env):
    now = env.clock.return_value
    data = f'finalopen_{env.game.id}_{now.year}_{now.timetuple().tm_yday}'
    await _open_ballot(env, SimpleNamespace(callback_data=data))
    assert env.update.callback_query.answer.await_args.kwargs['show_alert']
    env.context.bot.send_message.assert_not_awaited()


@pytest.mark.parametrize('missing', [0, 10])
async def test_no_final_vote_outside_missed_days_limit(year_end, missing):
    env = year_end
    assert await _draw_december_29(env, missing=missing) is None
    await _try_unavailable_ballot(env)
    assert not env.session.exec(select(FinalVoting)).all()


async def test_final_vote_requires_current_result_and_chat(year_end):
    env = year_end
    button = await _draw_december_29(env)
    env.chat.id -= 1
    await _open_ballot(env, button)
    env.chat.id = env.game.chat_id
    env.chat.send_message.return_value.message_id += 1
    await _open_ballot(env, button)
    env.chat.send_message.return_value.message_id -= 1
    env.clock.return_value += timedelta(minutes=5)
    await _open_ballot(env, button)
    assert not env.session.exec(select(FinalVoting)).all()
    env.context.bot.send_message.assert_not_awaited()


async def test_final_vote_no_candidates_when_every_player_leads(year_end):
    env = year_end
    env.choose.return_value.winner = env.players[1]
    assert await _draw_december_29(env) is None
    await _try_unavailable_ballot(env)
    assert not env.session.exec(select(FinalVoting)).all()


async def test_final_vote_button_in_leap_year(year_end):
    env = year_end
    env.clock.return_value = env.clock.return_value.replace(year=2028)
    button = await _draw_december_29(env, missing=9)
    assert button.callback_data == f'finalopen_{env.game.id}_2028_364'
    await _open_ballot(env, button)
    env.context.bot.edit_message_reply_markup.assert_awaited_once_with(
        chat_id=env.game.chat_id, message_id=401, reply_markup=None,
    )
    await _open_ballot(env, button)
    env.context.bot.send_message.assert_awaited_once()
    env.clock.return_value += timedelta(days=1)
    await pidor_cmd(env.update, env.context)
    vote = env.session.exec(select(FinalVoting)).one()
    assert vote.ended_at is not None
    assert json.loads(vote.winners_data) == [{'winner_id': env.players[1].id, 'days_count': 9}]
    assert len(env.session.exec(select(GameResult)).all()) == 365


async def test_final_vote_when_last_candidate_leaves(year_end):
    from bot.app.models import GamePlayer

    env = year_end
    await _open_ballot(env, await _draw_december_29(env))
    env.game.players.append(TGUser(tg_id=3, first_name='New'))
    env.session.exec(select(GamePlayer).where(GamePlayer.user_id == env.players[1].id)).one().is_active = False
    env.session.commit()
    env.clock.return_value += timedelta(days=1)
    env.chat.send_message.reset_mock()
    await pidor_cmd(env.update, env.context)
    assert 'Нет кандидатов' in env.chat.send_message.await_args_list[0].args[0]
    assert env.session.exec(select(FinalVoting)).one().ended_at is not None
    assert env.session.exec(select(GameResult).where(GameResult.day == env.clock.return_value.timetuple().tm_yday)).one()
    assert not env.session.exec(select(GameResult).where(GameResult.day == 1)).all()
    await pidorfinalstatus_cmd(env.update, env.context)
    assert 'Распределено дней: 0' in env.chat.send_message.await_args.args[0]


async def test_final_vote_retry_if_telegram_fails_to_post_ballot(year_end):
    from telegram.error import TelegramError

    env = year_end
    button = await _draw_december_29(env)
    env.context.bot.send_message.side_effect = TelegramError("unavailable")
    with pytest.raises(TelegramError):
        await _open_ballot(env, button)
    assert not env.session.exec(select(FinalVoting)).all()
    env.context.bot.send_message.side_effect = None
    await _open_ballot(env, button)
    assert env.session.exec(select(FinalVoting)).one().voting_message_id == 501


async def test_final_vote_immunity_announcement_failure_keeps_result_and_button(year_end):
    from telegram.error import BadRequest

    env = year_end
    env.choose.return_value.had_immunity = True
    env.choose.return_value.protected_player = env.players[1]

    def deliver(text, **kwargs):
        if 'защищён' in text:
            raise BadRequest("immunity announcement failed")
        return env.chat.send_message.return_value

    env.chat.send_message.side_effect = deliver
    button = await _draw_december_29(env)
    await _open_ballot(env, button)
    assert env.session.exec(select(FinalVoting)).one()
    await pidor_cmd(env.update, env.context)
    assert env.choose.call_count == 1
    assert env.session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.reason == 'immunity_save',
    )).one().user_id == env.players[1].id


async def test_final_vote_requires_draw_even_in_test_chat(year_end, mocker):
    env = year_end
    mocker.patch('bot.handlers.game.voting_helpers.is_test_chat', return_value=True)
    await pidorfinalstatus_cmd(env.update, env.context)
    status = env.chat.send_message.await_args.args[0]
    assert '29 декабря' in status and 'кнопке' in status and '/pidorfinal' not in status
    await _try_unavailable_ballot(env)
    assert not env.session.exec(select(FinalVoting)).all()
    button = await _draw_december_29(env, missing=15)
    await _open_ballot(env, button)
    vote = env.session.exec(select(FinalVoting)).one()
    assert json.loads(vote.missed_days_list) == list(range(1, 11))


async def test_final_vote_does_not_add_reroll_winner_to_ballot(year_end):
    from bot.handlers.game.coin_service import add_coins

    env = year_end
    now = env.clock.return_value
    leader, candidate = env.players
    newcomer = TGUser(tg_id=103, first_name='New')
    env.game.players.append(newcomer)
    env.session.commit()
    env.players = [leader, candidate, newcomer]
    env.session.add_all([
        GameResult(game_id=env.game.id, winner_id=candidate.id if day < 8 else leader.id, year=now.year, day=day)
        for day in range(5, now.timetuple().tm_yday)
    ])
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    button = env.chat.send_message.await_args.kwargs['reply_markup'].inline_keyboard[-1][0]
    await _open_ballot(env, button)
    ballot = env.context.bot.send_message.await_args.kwargs['reply_markup']
    assert [b.text.split()[0] for row in ballot.inline_keyboard for b in row] == [candidate.first_name]

    env.config.constants.reroll_enabled = True
    add_coins(env.session, env.game.id, leader.id, 100, now.year, 'test')
    env.choose.return_value.winner = newcomer
    _reroll(env, now.year, now.timetuple().tm_yday)
    env.config.constants.reroll_enabled = False
    env.session.expire_all()
    env.clock.return_value += timedelta(days=1)
    await pidor_cmd(env.update, env.context)
    awarded = env.session.exec(select(GameResult.winner_id).where(GameResult.day <= 4)).all()
    assert awarded == [candidate.id] * 4
    vote = env.session.exec(select(FinalVoting)).one()
    assert json.loads(vote.winners_data) == [{'winner_id': candidate.id, 'days_count': 4}]


async def test_final_vote_large_results_fit_telegram(year_end):
    env = year_end
    now = env.clock.return_value
    candidates = [
        TGUser(tg_id=1000 + i, first_name=f'Имя{i} ' + '🎲' * 26, username=f'game_user_{i:02}')
        for i in range(65)
    ]
    env.game.players.extend(candidates)
    env.session.commit()
    env.session.add_all([
        GameResult(game_id=env.game.id, year=now.year, day=day,
                   winner_id=candidates[day-2].id if day < 67 else env.players[0].id)
        for day in range(2, now.timetuple().tm_yday)
    ])
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    button = env.chat.send_message.await_args.kwargs['reply_markup'].inline_keyboard[-1][0]
    await _open_ballot(env, button)
    opening = env.context.bot.send_message.await_args_list
    assert len(opening) > 1
    assert all(len(call.kwargs['text'].encode('utf-16-le')) // 2 <= 4096 for call in opening)
    assert all('reply_markup' not in call.kwargs for call in opening[:-1])
    assert sum(map(len, opening[-1].kwargs['reply_markup'].inline_keyboard)) == 65
    env.clock.return_value += timedelta(days=1)
    env.chat.send_message.reset_mock()
    await pidor_cmd(env.update, env.context)

    messages = [call.args[0] for call in env.chat.send_message.await_args_list]
    assert all(0 < len(text.encode('utf-16-le')) // 2 <= 4096 for text in messages)
    combined = '\n'.join(messages)
    assert combined.count('Результаты финального голосования') == 1
    for i in range(65):
        assert combined.count(rf'• game\_user\_{i:02}:') == 1
    assert 'Распределение пропущенных дней' in combined and 'Таблица за' in combined


async def test_final_vote_recovers_missing_button_on_repeat_without_new_rewards(year_end):
    from telegram.error import BadRequest

    env = year_end
    env.chat.send_message.side_effect = BadRequest('result delivery failed')
    with pytest.raises(BadRequest):
        await _draw_december_29(env)
    env.chat.send_message.side_effect = None
    transactions = env.session.exec(select(PidorCoinTransaction.id)).all()
    repeat = env.update.message.reply_markdown_v2
    repeat.return_value = SimpleNamespace(message_id=403, date=env.clock.return_value)
    await pidor_cmd(env.update, env.context)
    keyboard = repeat.await_args.kwargs['reply_markup']
    assert len(keyboard.inline_keyboard) == 1
    button = keyboard.inline_keyboard[0][0]
    assert button.callback_data.startswith('finalopen_')
    await pidor_cmd(env.update, env.context)
    assert 'reply_markup' not in repeat.await_args.kwargs
    assert env.session.exec(select(PidorCoinTransaction.id)).all() == transactions
    assert env.choose.call_count == 1

    env.chat.send_message.return_value = repeat.return_value
    await _open_ballot(env, button)
    assert env.session.exec(select(FinalVoting)).one()


async def test_final_vote_rejects_non_candidate_or_voter_without_wins(year_end):
    env = year_end
    await _open_ballot(env, await _draw_december_29(env))
    voting = env.session.exec(select(FinalVoting)).one()
    query = env.update.callback_query
    query.data = f'vote_{voting.id}_{env.players[0].id}'  # лидер вне бюллетеня
    await handle_vote_callback(env.update, env.context)
    assert 'нет в бюллетене' in query.answer.await_args.args[0]
    query.data = f'vote_{voting.id}_{env.players[1].id}'
    newcomer = TGUser(tg_id=9000, first_name='New')
    env.game.players.append(newcomer)
    env.session.commit()
    query.from_user.id = newcomer.tg_id
    await handle_vote_callback(env.update, env.context)
    assert 'хотя бы одна победа' in query.answer.await_args.args[0]
    assert json.loads(voting.votes_data) == {}


@pytest.mark.parametrize('failed_text', [
    '/pidor2026', 'Сегодня день рождения', 'First stage', 'Second stage', 'Third stage',
    'Следующий розыгрыш доступен', r'TIE\-BREAKER', 'ПОБЕДИТЕЛЬ 2026 ГОДА',
])
async def test_tiebreaker_survives_failed_announcement_and_restart(year_end, failed_text, mocker):
    from telegram.error import BadRequest

    env = year_end
    await _open_ballot(env, await _draw_december_29(env))
    env.clock.return_value += timedelta(days=2)
    env.choose.return_value.winner = env.players[1]
    today = env.clock.return_value.timetuple().tm_yday
    env.choose.return_value.birthday_players = [env.players[0]]
    for stage, text in ((stage1, 'First stage'), (stage2, 'Second stage'), (stage3, 'Third stage')):
        mocker.patch.object(stage, 'phrases', [text])
    env.chat.send_message.reset_mock()
    delivered = []

    def deliver(text, **kwargs):
        if failed_text in text:
            raise BadRequest('year-end announcement failed')
        delivered.append(text)
        return env.chat.send_message.return_value

    env.chat.send_message.side_effect = deliver
    await pidor_cmd(env.update, env.context)
    assert any(failed_text in call.args[0] for call in env.chat.send_message.await_args_list)
    assert any('Таблица за' in text for text in delivered)
    if failed_text == 'Следующий розыгрыш доступен':
        assert any('пидор дня' in text and env.players[1].username in text for text in delivered)
    else:
        assert any('Следующий розыгрыш доступен' in text for text in delivered)
    if 'ПОБЕДИТЕЛЬ' not in failed_text:
        assert any('ПОБЕДИТЕЛЬ 2026 ГОДА' in text for text in delivered)

    env.chat.send_message.side_effect = None
    game_id, user_id = env.game.id, env.context.tg_user.id
    with Session(env.engine) as restarted:
        vote = restarted.exec(select(FinalVoting)).one()
        assert vote.ended_at is not None
        main = restarted.exec(select(GameResult).where(GameResult.day == today)).one()
        extra = restarted.exec(select(GameResult).where(GameResult.day == today + 1)).one()
        assert extra.created_at is None
        reward = restarted.exec(select(PidorCoinTransaction).where(
            PidorCoinTransaction.reason == 'tiebreaker_win',
        )).one()
        assert (reward.game_id, reward.year, reward.user_id, reward.amount) == (
            game_id, main.year, extra.winner_id, env.config.constants.coins_per_win,
        )
        transactions = restarted.exec(select(PidorCoinTransaction.id)).all()
        context = SimpleNamespace(db_session=restarted, tg_user=restarted.get(TGUser, user_id), bot=env.context.bot)
        for _ in range(2):
            await pidor_cmd(env.update, context)
            reply = env.update.message.reply_markdown_v2.await_args.args[0]
            assert main.winner.username in reply.splitlines()[0]
            assert f'Победитель дополнительного розыгрыша — *{extra.winner.username}*' in reply
        assert restarted.exec(select(PidorCoinTransaction.id)).all() == transactions
        assert restarted.exec(select(GameResult).where(GameResult.day == today + 1)).one() == extra
    assert env.choose.call_count == 2  # 29 и 31 декабря


async def test_tiebreaker_reward_error_rolls_back_vote_and_daily_draw(year_end, mocker):
    from bot.handlers.game import commands

    env = year_end
    await _open_ballot(env, await _draw_december_29(env))
    env.clock.return_value += timedelta(days=2)
    env.choose.return_value.winner = env.players[1]
    today = env.clock.return_value.timetuple().tm_yday
    transactions = env.session.exec(select(PidorCoinTransaction.id)).all()
    next_draw = env.game.next_draw_at
    env.chat.send_message.reset_mock()
    add_coins = commands.add_coins

    def stop_reward(session, game_id, user_id, amount, year, reason, **kwargs):
        if reason == 'tiebreaker_win':
            raise IntegrityError('tiebreaker', {}, Exception())
        return add_coins(session, game_id, user_id, amount, year, reason, **kwargs)

    failure = mocker.patch.object(commands, 'add_coins', side_effect=stop_reward)
    with pytest.raises(IntegrityError):
        await pidor_cmd(env.update, env.context)
    env.session.rollback()
    assert env.session.exec(select(FinalVoting)).one().ended_at is None
    assert not env.session.exec(select(GameResult).where(GameResult.day.in_([1, today, today + 1]))).all()
    assert env.session.exec(select(PidorCoinTransaction.id)).all() == transactions
    assert env.game.next_draw_at == next_draw
    assert not any('Результаты финального голосования' in c.args[0] for c in env.chat.send_message.await_args_list)
    mocker.stop(failure)
    await pidor_cmd(env.update, env.context)
    assert env.session.exec(select(GameResult).where(GameResult.day == today + 1)).one()
    assert env.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == 'tiebreaker_win')).one()


@pytest.mark.parametrize('year,scheduled', [(2026, True), (2028, False)])
@pytest.mark.parametrize('outage', [False, True], ids=['interrupted', 'telegram-down'])
async def test_tiebreaker_is_durable_before_first_announcement_without_voting(year_end, year, scheduled, outage):
    from asyncio import CancelledError
    from telegram.error import NetworkError

    env = year_end
    env.config.constants.random_start_enabled = scheduled
    env.clock.return_value = env.clock.return_value.replace(year=year, day=31)
    day = env.clock.return_value.timetuple().tm_yday
    env.session.add(GameResult(game_id=env.game.id, winner_id=env.players[1].id, year=year, day=day - 1))
    env.session.commit()
    if outage:
        env.chat.send_message.side_effect = NetworkError('Telegram unavailable')
        await pidor_cmd(env.update, env.context)
        assert any('ПОБЕДИТЕЛЬ' in call.args[0] for call in env.chat.send_message.await_args_list)
    else:
        # Процесс остановился на первом сообщении после коммита, до объявления ничьей.
        env.chat.send_message.side_effect = CancelledError()
        with pytest.raises(CancelledError):
            await pidor_cmd(env.update, env.context)
    assert f'/pidor{year}' in env.chat.send_message.await_args_list[0].args[0]
    env.session.rollback()
    with Session(env.engine) as restarted:
        results = restarted.exec(select(GameResult).order_by(GameResult.day)).all()
        assert [row.day for row in results] == [day - 1, day, day + 1]
        assert results[-1].created_at is None
        assert results[-2].created_at is not None
        assert restarted.exec(select(PidorCoinTransaction.user_id).where(
            PidorCoinTransaction.reason == 'tiebreaker_win',
        )).one() == results[-1].winner_id
        assert restarted.exec(select(FinalVoting)).all() == []


async def test_no_tiebreaker_on_repeat_with_single_leader(year_end):
    env = year_end
    env.clock.return_value = env.clock.return_value.replace(day=31)
    now = env.clock.return_value
    day = now.timetuple().tm_yday
    env.session.add(GameResult(game_id=env.game.id, winner_id=env.players[0].id, year=now.year, day=day - 1))
    env.session.commit()
    await pidor_cmd(env.update, env.context)
    await pidor_cmd(env.update, env.context)
    assert 'дополнительного розыгрыша' not in env.update.message.reply_markdown_v2.await_args.args[0]
    assert not env.session.exec(select(GameResult).where(GameResult.day > day)).all()
    assert not env.session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.reason == 'tiebreaker_win',
    )).all()


@pytest.mark.parametrize("year", [2026, 2028])
async def test_last_draw_has_no_paid_reroll_even_after_midnight(year_end, year):
    from bot.handlers.game.coin_service import add_coins
    from bot.handlers.game.commands import handle_reroll_callback
    from bot.handlers.game.reroll_service import can_reroll, execute_reroll
    from bot.handlers.game.result_keyboard_service import build_result_keyboard

    env = year_end
    cfg = env.config.constants
    cfg.reroll_enabled = cfg.give_coins_enabled = cfg.roulette_enabled = True
    when = env.clock.return_value.replace(year=year, day=31, minute=59)
    env.clock.return_value = when
    day = when.timetuple().tm_yday
    env.session.add(GameResult(game_id=env.game.id, winner_id=env.players[1].id, year=year, day=day - 1))
    add_coins(env.session, env.game.id, env.players[0].id, 100, year, 'test')
    msg = SimpleNamespace(message_id=605, date=when)
    env.chat.send_message.return_value = msg
    await pidor_cmd(env.update, env.context)
    markup = next(call.kwargs['reply_markup'] for call in env.chat.send_message.await_args_list
                  if 'reply_markup' in call.kwargs)
    assert [b.callback_data.split('_')[0] for row in markup.inline_keyboard for b in row] == ['givecoins', 'rlopen']
    regular, extra = env.session.exec(select(GameResult).where(
        GameResult.day >= day,
    ).order_by(GameResult.day)).all()
    assert not regular.reroll_available and not extra.reroll_available
    assert extra.day == day + 1 and extra.created_at is None
    ids = regular.winner_id, extra.winner_id
    transactions = env.session.exec(select(PidorCoinTransaction.id)).all()

    # Имитируем старую запись с активным флагом и кнопку, нажатую в первые минуты января.
    regular.reroll_available = True
    env.session.commit()
    env.clock.return_value = when + timedelta(minutes=2)
    assert not can_reroll(env.session, env.game.id, year, day)
    keyboard = build_result_keyboard(regular, env.config, when, env.clock.return_value)
    assert [b.callback_data.split('_')[0] for row in keyboard.inline_keyboard for b in row] == ['givecoins', 'rlopen']
    env.update.callback_query = query = SimpleNamespace(
        data=f'reroll_{env.game.id}_{year}_{day}', message=msg,
        from_user=SimpleNamespace(id=env.context.tg_user.tg_id), answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
    )
    await handle_reroll_callback(env.update, env.context)
    assert '31 декабря' in query.answer.await_args.args[0]
    query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=keyboard)
    with pytest.raises(ValueError, match='December 31'):
        execute_reroll(env.session, env.game.id, year, day, env.players[0].id, env.players,
                       env.clock.return_value.date())
    assert (regular.winner_id, extra.winner_id) == ids
    assert env.session.exec(select(PidorCoinTransaction.id)).all() == transactions
    env.choose.assert_called_once()


@pytest.mark.parametrize('month,day', [(12, 30), (1, 1)])
async def test_paid_reroll_uses_draw_date_across_midnight(year_end, month, day):
    from bot.handlers.game.commands import handle_reroll_callback
    from bot.handlers.game.reroll_service import can_reroll

    env = year_end
    env.clock.return_value = env.clock.return_value.replace(year=2028, month=month, day=day, minute=59)
    year, ordinal = _reroll_env(env, 1, today_winner_idx=0)
    assert can_reroll(env.session, env.game.id, year, ordinal)
    env.update.callback_query = SimpleNamespace(
        data=f'reroll_{env.game.id}_{year}_{ordinal}', message=env.chat.send_message.return_value,
        from_user=SimpleNamespace(id=env.context.tg_user.tg_id), answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
    )
    env.update.callback_query.message.date = env.clock.return_value
    env.clock.return_value += timedelta(minutes=2)
    env.choose.return_value.winner = env.players[1]
    await handle_reroll_callback(env.update, env.context)
    result = env.session.exec(select(GameResult)).one()
    assert result.winner_id == env.players[1].id and not result.reroll_available
    assert env.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == 'reroll')).one()
