"""Final voting from the December 29 button through the next draw."""
import json
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import FinalVoting, GameResult, TGUser
from bot.handlers.game import voting_helpers
from bot.handlers.game.commands import (
    handle_final_voting_open_callback, handle_vote_callback, pidor_cmd, pidorfinalstatus_cmd, pidormissed_cmd,
)
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ
from bot.handlers.game.selection_service import SelectionResult
from bot.handlers.game.text_static import VOTING_ENDED_RESPONSE


pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture
def ballot(mock_update, mock_context, sample_players, mocker):
    engine = create_engine('sqlite://')
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        players = sample_players + [TGUser(id=4, tg_id=100000004, first_name='Fourth', username='fourth')]
        mock_context.db_session = session
        mock_context.tg_user = players[0]
        mock_context.bot.edit_message_reply_markup = AsyncMock()
        chat = mock_update.effective_chat
        chat.id = -1001
        clock = mocker.patch('bot.handlers.game.commands.current_datetime',
                             return_value=datetime(2026, 12, 29, 22, tzinfo=MOSCOW_TZ))
        constants = GameConstants(
            random_start_enabled=False, changelog_enabled=False, achievements_enabled=False,
            birthday_enabled=False, reroll_enabled=False, give_coins_enabled=False, game_result_time_delay=0,
        )
        for module in ('commands', 'config', 'changelog_service'):
            mocker.patch(f'bot.handlers.game.{module}.get_config',
                         side_effect=lambda chat_id: ChatConfig(chat_id=chat_id, constants=constants))
        mocker.patch('bot.handlers.game.commands.get_enabled_chats', return_value=[-1001, -1002])
        mocker.patch('bot.handlers.game.voting_helpers.is_test_chat', return_value=False)
        mocker.patch('bot.handlers.game.selection_service.select_winner_with_effects', return_value=SelectionResult(
            winner=players[0], had_immunity=False, had_double_chance=False, all_protected=False,
        ))
        yield SimpleNamespace(
            db=session, update=mock_update, context=mock_context, players=players,
            chat=chat, clock=clock, bot=mock_context.bot,
        )
    engine.dispose()


async def _draw_and_open(env, wins=(345, 6, 4, 2)):
    """Seed each player's wins up to and including the forced win on December 29."""
    now = env.clock.return_value
    assert 'не запущено' in await _status(env)
    game = env.context.game
    game.players = env.players
    env.db.flush()
    day = now.timetuple().tm_yday - sum(wins) + 1
    for index, (player, count) in enumerate(zip(env.players, wins)):
        for _ in range(count - (1 if index == 0 else 0)):
            env.db.add(GameResult(game_id=game.id, year=now.year, day=day, winner_id=player.id))
            day += 1
    env.db.commit()

    env.chat.send_message.return_value = SimpleNamespace(message_id=101, date=now)
    env.bot.send_message.return_value = SimpleNamespace(message_id=200 + game.id)
    await pidor_cmd(env.update, env.context)
    markup = env.chat.send_message.await_args.kwargs['reply_markup']
    button = next(b for row in markup.inline_keyboard for b in row if b.callback_data.startswith('finalopen_'))
    env.update.callback_query = SimpleNamespace(
        data=button.callback_data, message=env.chat.send_message.return_value,
        from_user=SimpleNamespace(id=env.players[2].tg_id), answer=AsyncMock(),
    )
    await handle_final_voting_open_callback(env.update, env.context)
    env.update.callback_query.answer.assert_awaited_once_with()
    return env.db.exec(select(FinalVoting).where(FinalVoting.game_id == game.id)).one()


async def _vote(env, voting, voter, candidate):
    query = SimpleNamespace(
        data=f'vote_{voting.id}_{candidate.id}', from_user=SimpleNamespace(id=voter.tg_id),
        answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
    )
    env.update.callback_query = query
    await handle_vote_callback(env.update, env.context)
    query.answer.assert_awaited_once()
    query.edit_message_reply_markup.assert_not_awaited()
    return query.answer.await_args.args[0]


async def _status(env):
    await pidorfinalstatus_cmd(env.update, env.context)
    return env.chat.send_message.await_args.args[0]


async def _next_draw(env):
    env.clock.return_value += timedelta(days=1)
    env.chat.send_message.reset_mock()
    await pidor_cmd(env.update, env.context)
    return [call.args[0] for call in env.chat.send_message.await_args_list]


async def test_full_final_voting_cycle(ballot):
    env = ballot
    voting = await _draw_and_open(env)
    await pidormissed_cmd(env.update, env.context)
    assert 'Всего пропущено: *6*' in env.chat.send_message.await_args.args[0]
    assert json.loads(voting.missed_days_list) == list(range(1, 7))
    assert 'Максимум *3* выборов' in env.bot.send_message.await_args.kwargs['text']
    assert 'активно' in await _status(env)
    leader, first, second, _ = env.players
    assert 'учтён' in await _vote(env, voting, first, first)
    assert 'учтён' in await _vote(env, voting, first, second)
    assert 'Проголосовало: 1' in await _status(env)
    assert 'учтён' in await _vote(env, voting, leader, first)
    assert 'Проголосовало: 2' in await _status(env)
    assert json.loads(voting.votes_data) == {
        str(first.tg_id): [first.id, second.id], str(leader.tg_id): [first.id],
    }
    await _next_draw(env)
    assert voting.ended_at is not None and voting.winner_id == first.id
    status = await _status(env)
    assert 'завершено' in status and 'Распределено дней: 6' in status
    assert await _vote(env, voting, first, second) == VOTING_ENDED_RESPONSE


async def test_split_votes_and_proportional_allocation(ballot, mocker):
    env = ballot
    finalize = mocker.spy(voting_helpers, 'finalize_voting')
    voting = await _draw_and_open(env)
    _, first, second, third = env.players
    await _vote(env, voting, first, first)
    await _vote(env, voting, first, second)
    messages = await _next_draw(env)
    finalize.assert_called_once()
    winners, scores = finalize.spy_return
    assert winners[0][0] == voting.winner_id == second.id
    # Six wins split between two choices. Non-voters keep their own four and two.
    assert {key: (score['weighted'], score['votes'], score['auto_votes']) for key, score in scores.items()} == {
        first.id: (3, 1, 0), second.id: (pytest.approx(7), 1, 3), third.id: (2, 0, 3),
    }
    distribution = {entry['winner_id']: entry['days_count'] for entry in json.loads(voting.winners_data)}
    # The first two candidates have equal remainders (1.5 and 3.5 days).
    assert distribution[third.id] == 1
    assert (distribution[first.id], distribution[second.id]) in {(1, 4), (2, 3)}
    assigned = env.db.exec(select(GameResult.winner_id).where(
        GameResult.game_id == voting.game_id, GameResult.day.in_(json.loads(voting.missed_days_list)),
    )).all()
    assert Counter(assigned) == distribution
    assert r'58\.3%' in messages[0] and 'от общих очков' in messages[0]


@pytest.mark.parametrize('wins,leader_count', [((345, 6, 4, 2), 1), ((175, 175, 5, 2), 2)])
async def test_leaders_can_vote_but_cannot_receive_missed_days(ballot, wins, leader_count):
    env = ballot
    voting = await _draw_and_open(env, wins)
    ballot_message = env.bot.send_message.await_args.kwargs
    leaders, candidates = env.players[:leader_count], env.players[leader_count:]
    assert {entry['player_id'] for entry in json.loads(voting.excluded_leaders_data)} == {p.id for p in leaders}
    assert set(json.loads(voting.candidate_ids_data)) == {p.id for p in candidates}
    buttons = {b.callback_data for row in ballot_message['reply_markup'].inline_keyboard for b in row}
    assert buttons == {f'vote_{voting.id}_{p.id}' for p in candidates}
    for player in leaders:
        assert f'{player.first_name} {player.last_name} НЕ УЧАСТВУЕТ' in ballot_message['text']
        assert 'учтён' in await _vote(env, voting, player, candidates[0])
    await _next_draw(env)
    assert voting.winner_id == candidates[0].id
    assert not {p.id for p in leaders}.intersection(item['winner_id'] for item in json.loads(voting.winners_data))


async def test_votes_and_draws_are_scoped_to_the_chat(ballot):
    env = ballot
    first = await _draw_and_open(env)
    env.chat.id = -1002
    second = await _draw_and_open(env, wins=(346, 6, 4, 2))
    assert first.voting_message_id != second.voting_message_id
    assert (first.missed_days_count, second.missed_days_count) == (6, 5)
    voter, candidate = env.players[:2]
    assert 'не найдено' in await _vote(env, first, voter, candidate)
    assert 'учтён' in await _vote(env, second, voter, candidate)
    assert json.loads(first.votes_data) == {}
    assert json.loads(second.votes_data) == {str(voter.tg_id): [candidate.id]}
    await _next_draw(env)
    assert first.ended_at is None and second.ended_at is not None
    env.chat.id = -1001
    assert 'активно' in await _status(env)


async def test_next_year_does_not_assign_last_years_missed_days(ballot):
    env = ballot
    voting = await _draw_and_open(env)
    env.clock.return_value += timedelta(days=3)
    await pidor_cmd(env.update, env.context)
    assert voting.ended_at is None and voting.winner_id is None
    assert 'не запущено' in await _status(env)
    assert 'не найдено' in await _vote(env, voting, env.players[0], env.players[1])
    assert not env.db.exec(select(GameResult).where(
        GameResult.year == voting.year, GameResult.day.in_(json.loads(voting.missed_days_list)),
    )).all()
