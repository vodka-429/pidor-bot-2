"""Tests for pidor_cmd command."""
import pytest
from datetime import datetime
from unittest.mock import MagicMock, AsyncMock, call, patch
from bot.handlers.game.commands import pidor_cmd
from bot.handlers.game.text_static import (
    ERROR_NOT_ENOUGH_PLAYERS,
    CURRENT_DAY_GAME_RESULT,
)
from bot.handlers.game.voting_helpers import get_player_weights, get_year_leaders


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_not_enough_players(mock_update, mock_context, mock_game):
    """Test that error is sent when there are less than 2 players."""
    # Setup: game with only 1 player
    mock_player = MagicMock()
    mock_game.players = [mock_player]
    mock_context.game = mock_game

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify
    mock_update.effective_chat.send_message.assert_called_once_with(ERROR_NOT_ENOUGH_PLAYERS)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_existing_result_today(mock_update, mock_context, mock_game, mocker):
    """Test that existing result message is sent when game was already played today."""
    # Setup: game with enough players
    mock_player1 = MagicMock()
    mock_player1.full_username.return_value = "@Player1"
    mock_player2 = MagicMock()
    mock_player2.full_username.return_value = "@Player2"

    mock_game.players = [mock_player1, mock_player2]
    mock_context.game = mock_game

    # Mock existing result for today
    mock_result = MagicMock()
    mock_result.winner = mock_player1
    mock_result.day = 167

    # Mock the query chain for Game (in decorator), missed days check, and GameResult (in function)
    # First call is for Game in ensure_game decorator
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Missed-days query is used only when there is no current result (last result)
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = mock_result

    # Second call is for GameResult in pidor_cmd
    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = mock_result

    # Setup query to return different results for Game, GameResult, and missed days
    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify that reply_markdown_v2 was called with the existing result message
    mock_update.message.reply_markdown_v2.assert_called_once()
    call_args = str(mock_update.message.reply_markdown_v2.call_args)
    assert "Player1" in call_args or CURRENT_DAY_GAME_RESULT[:20] in call_args


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_new_game_result(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that new game result is created and 4 stage messages are sent."""
    # Setup: game with enough players and no result for today
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain for Game (in decorator), missed days, and GameResult (in function)
    # First call is for Game in ensure_game decorator
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Missed-days query is used only when there is no current result (no previous games)
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    # Second call is for GameResult in pidor_cmd - should return None (no existing result)
    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    # Setup query to return different results for Game, GameResult, and missed days
    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice to return first player and phrases
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],  # winner selection
        "Stage 1 message",  # stage1 phrase
        "Stage 2 message",  # stage2 phrase
        "Stage 3 message",  # stage3 phrase
        "Stage 4 message: {username}",  # stage4 phrase
    ])

    # Mock asyncio.sleep to avoid delays
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime to return a non-last-day date
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify that 4 messages were sent (dramatic message + stage1-3, stage4 sent via send_result_with_reroll_button)
    # Since there are no previous games, missed_days = current_day - 1 = 167 - 1 = 166
    assert mock_update.effective_chat.send_message.call_count == 4

    # Verify that game result was appended (GameResult + PidorCoinTransaction)
    assert mock_game.results.append.call_count == 1  # Only GameResult is appended to game.results

    # Verify that db session was committed once (all changes in one transaction)
    assert mock_context.db_session.commit.call_count == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_last_day_of_year(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that year results announcement is sent on December 31."""
    # Setup: game with enough players
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime to return December 31
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 12
    mock_dt.day = 31
    mock_dt.timetuple.return_value.tm_yday = 366
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Mock get_player_weights to return single leader (no tie-breaker needed)
    mock_player_weights = [
        (sample_players[0], 5),
        (sample_players[1], 3),
        (sample_players[2], 2),
    ]
    mocker.patch('bot.handlers.game.commands.get_player_weights', return_value=mock_player_weights)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify that 5 messages were sent (dramatic message + year announcement + stage1-3, stage4 sent via send_result_with_reroll_button)
    # Since there are no previous games, missed_days = current_day - 1 = 366 - 1 = 365
    assert mock_update.effective_chat.send_message.call_count == 5

    # Verify year announcement was sent (it's the second message, after dramatic message)
    calls = mock_update.effective_chat.send_message.call_args_list
    second_call_str = str(calls[1])
    assert "2024" in second_call_str or "Новым Годом" in second_call_str


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_random_winner_selection(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that winner is randomly selected from players list."""
    # Setup
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice and capture the call
    mock_random_choice = mocker.patch('bot.handlers.game.commands.random.choice')
    mock_random_choice.side_effect = [
        sample_players[1],  # winner
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ]

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify random.choice was called with players list
    assert mock_random_choice.call_count >= 1
    first_call_args = mock_random_choice.call_args_list[0][0]
    assert first_call_args[0] == sample_players


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_time_delays(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that time delays are called between messages."""
    # Setup
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ])

    # Mock asyncio.sleep and capture calls
    mock_sleep = mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify asyncio.sleep was called 4 times with GAME_RESULT_TIME_DELAY (2 seconds)
    # 1 for dramatic message + 3 for stages
    assert mock_sleep.call_count == 4
    for call in mock_sleep.call_args_list:
        assert call[0][0] == 2  # GAME_RESULT_TIME_DELAY


# Integration tests for get_player_weights + get_year_leaders combination


@pytest.mark.unit
def test_get_year_leaders_integration_single_leader(mock_db_session, mock_game, sample_players):
    """Test get_year_leaders integration with single leader."""
    # Setup: Create mock results with one clear leader
    # Player 1: 5 wins, Player 2: 3 wins, Player 3: 2 wins
    mock_results = [
        (sample_players[0], 5),
        (sample_players[1], 3),
        (sample_players[2], 2),
    ]

    # Mock db_session.exec to return mock results
    mock_db_session.exec.return_value.all.return_value = mock_results

    # Execute: Get player weights and then leaders
    player_weights = get_player_weights(mock_db_session, mock_game.id, 2024)
    year_leaders = get_year_leaders(player_weights)

    # Verify: Only one leader with 5 wins
    assert len(year_leaders) == 1
    assert year_leaders[0][0] == sample_players[0]
    assert year_leaders[0][1] == 5


@pytest.mark.unit
def test_get_year_leaders_integration_multiple_leaders(mock_db_session, mock_game, sample_players):
    """Test get_year_leaders integration with multiple leaders."""
    # Setup: Create mock results with two leaders having same score
    # Player 1: 5 wins, Player 2: 5 wins, Player 3: 2 wins
    mock_results = [
        (sample_players[0], 5),
        (sample_players[1], 5),
        (sample_players[2], 2),
    ]

    # Mock db_session.exec to return mock results
    mock_db_session.exec.return_value.all.return_value = mock_results

    # Execute: Get player weights and then leaders
    player_weights = get_player_weights(mock_db_session, mock_game.id, 2024)
    year_leaders = get_year_leaders(player_weights)

    # Verify: Two leaders with 5 wins each
    assert len(year_leaders) == 2
    assert year_leaders[0][0] == sample_players[0]
    assert year_leaders[0][1] == 5
    assert year_leaders[1][0] == sample_players[1]
    assert year_leaders[1][1] == 5


@pytest.mark.unit
def test_get_year_leaders_integration_no_results(mock_db_session, mock_game):
    """Test get_year_leaders integration with no results in year."""
    # Setup: No results for the year
    mock_db_session.exec.return_value.all.return_value = []

    # Execute: Get player weights and then leaders
    player_weights = get_player_weights(mock_db_session, mock_game.id, 2024)
    year_leaders = get_year_leaders(player_weights)

    # Verify: No leaders
    assert len(year_leaders) == 0


# Tests for run_tiebreaker function


@pytest.mark.asyncio
@pytest.mark.unit
async def test_run_tiebreaker_two_leaders(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test tie-breaker between two leaders."""
    from bot.handlers.game.commands import run_tiebreaker

    # Setup: Two leaders
    leaders = [sample_players[0], sample_players[1]]
    year = 2024

    mock_context.game = mock_game

    # Mock random.choice to return first leader
    mock_random = mocker.patch('bot.handlers.game.commands.random.choice', return_value=leaders[0])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Execute
    await run_tiebreaker(mock_update, mock_context, leaders, year)

    # Verify: random.choice was called with leaders
    mock_random.assert_called_once_with(leaders)

    # Verify: Two messages were sent (announcement + result)
    assert mock_update.effective_chat.send_message.call_count == 2

    # Verify: GameResult was created
    assert mock_game.results.append.call_count == 1  # Only GameResult is appended to game.results

    # Verify: DB session was committed once (only game result in tie-breaker, no coins)
    assert mock_context.db_session.commit.call_count == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_run_tiebreaker_three_leaders(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test tie-breaker between three leaders."""
    from bot.handlers.game.commands import run_tiebreaker

    # Setup: Three leaders
    leaders = sample_players  # All three players
    year = 2024

    mock_context.game = mock_game

    # Mock random.choice to return second leader
    mock_random = mocker.patch('bot.handlers.game.commands.random.choice', return_value=leaders[1])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Execute
    await run_tiebreaker(mock_update, mock_context, leaders, year)

    # Verify: random.choice was called with all three leaders
    mock_random.assert_called_once_with(leaders)

    # Verify: Two messages were sent
    assert mock_update.effective_chat.send_message.call_count == 2

    # Verify: Winner is the second leader
    call_args = mock_game.results.append.call_args[0][0]
    assert call_args.winner == leaders[1]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_run_tiebreaker_creates_game_result(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that tie-breaker creates GameResult with correct day number."""
    from bot.handlers.game.commands import run_tiebreaker
    from bot.app.models import GameResult

    # Setup
    leaders = [sample_players[0], sample_players[1]]
    year = 2023  # Not a leap year

    mock_context.game = mock_game

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', return_value=leaders[0])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Execute
    await run_tiebreaker(mock_update, mock_context, leaders, year)

    # Verify: GameResult was created with day 366 (non-leap year)
    call_args = mock_game.results.append.call_args[0][0]
    assert isinstance(call_args, GameResult)
    assert call_args.game_id == mock_game.id
    assert call_args.year == year
    assert call_args.day == 366  # Special day for non-leap year
    assert call_args.winner == leaders[0]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_run_tiebreaker_leap_year(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that tie-breaker uses day 367 for leap year."""
    from bot.handlers.game.commands import run_tiebreaker

    # Setup
    leaders = [sample_players[0], sample_players[1]]
    year = 2024  # Leap year

    mock_context.game = mock_game

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', return_value=leaders[0])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Execute
    await run_tiebreaker(mock_update, mock_context, leaders, year)

    # Verify: GameResult was created with day 367 (leap year)
    call_args = mock_game.results.append.call_args[0][0]
    assert call_args.day == 367  # Special day for leap year


# Tests for pidor_cmd with tie-breaker integration


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_last_day_triggers_tiebreaker(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that tie-breaker is triggered on last day when multiple leaders exist."""
    # Setup: game with enough players
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice for winner selection and phrases
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],  # winner of main draw
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
        sample_players[1],  # winner of tie-breaker
    ])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime to return December 31
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 12
    mock_dt.day = 31
    mock_dt.timetuple.return_value.tm_yday = 366
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Mock get_player_weights to return two leaders with same score
    mock_player_weights = [
        (sample_players[0], 5),
        (sample_players[1], 5),
        (sample_players[2], 3),
    ]
    mocker.patch('bot.handlers.game.commands.get_player_weights', return_value=mock_player_weights)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify: 7 messages were sent (dramatic + year announcement + stage1-3 + tie-breaker announcement + tie-breaker result, stage4 sent via send_result_with_reroll_button)
    # Since there are no previous games, missed_days = current_day - 1 = 366 - 1 = 365
    assert mock_update.effective_chat.send_message.call_count == 7

    # Verify: Two GameResults were created (main draw + tie-breaker)
    assert mock_game.results.append.call_count == 2  # GameResults only, coins are added separately


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_last_day_single_leader_no_tiebreaker(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that tie-breaker is NOT triggered when there's only one leader."""
    # Setup: game with enough players
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime to return December 31
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 12
    mock_dt.day = 31
    mock_dt.timetuple.return_value.tm_yday = 366
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Mock get_player_weights to return single leader
    mock_player_weights = [
        (sample_players[0], 5),
        (sample_players[1], 3),
        (sample_players[2], 2),
    ]
    mocker.patch('bot.handlers.game.commands.get_player_weights', return_value=mock_player_weights)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify: 5 messages were sent (dramatic + year announcement + stage1-3, NO tie-breaker, stage4 sent via send_result_with_reroll_button)
    assert mock_update.effective_chat.send_message.call_count == 5

    # Verify: Only one GameResult was created (main draw only)
    assert mock_game.results.append.call_count == 1  # GameResults only, coins are added separately


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_not_last_day_no_tiebreaker(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that tie-breaker is NOT triggered on regular days."""
    # Setup: game with enough players
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime to return a regular day (NOT December 31)
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify: 4 messages were sent (dramatic + stage1-3, NO year announcement, NO tie-breaker, stage4 sent via send_result_with_reroll_button)
    assert mock_update.effective_chat.send_message.call_count == 4

    # Verify: Only one GameResult was created (main draw only)
    assert mock_game.results.append.call_count == 1  # GameResults only, coins are added separately


# Tests for coin integration in pidor_cmd

@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_awards_coins_to_winner_and_executor(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that winner and command executor get coins when new game result is created."""
    # Setup: game with enough players and no result for today
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Setup usernames for winner and executor (different users to avoid self-pidor case)
    sample_players[0].username = "winner_user"
    mock_context.tg_user.id = 999  # Different ID from winner
    mock_context.tg_user.username = "executor_user"  # This will be used by full_username()
    mock_context.tg_user.full_username.return_value = "executor_user"  # Override the default @testuser
    mock_update.effective_user.username = "executor_user"

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],  # winner
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Mock add_coins to track calls
    mock_add_coins = mocker.patch('bot.handlers.game.commands.add_coins')

    # Mock get_balance to return some balance
    mock_get_balance = mocker.patch('bot.handlers.game.commands.get_balance', side_effect=[15, 20])  # winner_balance, executor_balance

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify: add_coins was called twice (winner + executor)
    assert mock_add_coins.call_count == 2

    # Verify: First call - coins for winner
    winner_call = mock_add_coins.call_args_list[0]
    assert winner_call[0][0] == mock_context.db_session  # db_session
    assert winner_call[0][1] == mock_game.id  # game_id
    assert winner_call[0][2] == sample_players[0].id  # winner_id
    assert winner_call[0][3] == 5  # COINS_PER_WIN
    assert winner_call[0][4] == 2024  # year
    assert winner_call[0][5] == "pidor_win"  # reason
    assert winner_call[1]['auto_commit'] == False  # auto_commit=False

    # Verify: Second call - coins for executor
    executor_call = mock_add_coins.call_args_list[1]
    assert executor_call[0][0] == mock_context.db_session  # db_session
    assert executor_call[0][1] == mock_game.id  # game_id
    assert executor_call[0][2] == mock_context.tg_user.id  # executor_id
    assert executor_call[0][3] == 1  # COINS_PER_COMMAND
    assert executor_call[0][4] == 2024  # year
    assert executor_call[0][5] == "command_execution"  # reason
    assert executor_call[1]['auto_commit'] == False  # auto_commit=False

    # Verify: Only one commit was made (all changes in one transaction)
    assert mock_context.db_session.commit.call_count == 1

    # Stage4 is now sent via send_result_with_reroll_button, not send_message
    # Just verify that add_coins was called correctly (already verified above)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_no_coin_for_existing_result(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that coins are not awarded when game result already exists for today."""
    # Setup: game with enough players and existing result for today
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Mock existing result for today
    mock_result = MagicMock()
    mock_result.winner = sample_players[0]
    mock_result.day = 167

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = mock_result

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = mock_result

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock add_coins to ensure it's not called
    mock_add_coins = mocker.patch('bot.handlers.game.commands.add_coins')

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify: add_coins was NOT called (existing result, no new coins)
    mock_add_coins.assert_not_called()

    # Verify: No commits were made (only queries)
    mock_context.db_session.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_self_pidor_case(mock_update, mock_context, mock_game, sample_players, mocker):
    """Test that self-pidor case awards special coins and shows special message."""
    # Setup: game with enough players and executor is the same as winner
    mock_game.players = sample_players
    mock_context.game = mock_game

    # Make executor the same as first player (winner)
    mock_context.tg_user.id = sample_players[0].id

    # Mock the query chain
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock missed days check
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None

    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    # Mock random.choice to return first player (same as executor)
    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],  # winner (same as executor)
        "Stage 1",
        "Stage 2",
        "Stage 3",
        "Stage 4: {username}",
    ])

    # Mock asyncio.sleep
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')

    # Mock send_result_with_reroll_button
    mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Mock add_coins to track calls
    mock_add_coins = mocker.patch('bot.handlers.game.commands.add_coins')

    # Mock get_balance to return some balance
    mock_get_balance = mocker.patch('bot.handlers.game.commands.get_balance', return_value=10)

    # Execute
    await pidor_cmd(mock_update, mock_context)

    # Verify: add_coins was called only once (special self-pidor coins)
    assert mock_add_coins.call_count == 1

    # Verify: Special self-pidor coins were awarded (COINS_PER_WIN * SELF_PIDOR_MULTIPLIER = 5 * 2 = 10)
    self_pidor_call = mock_add_coins.call_args_list[0]
    assert self_pidor_call[0][0] == mock_context.db_session  # db_session
    assert self_pidor_call[0][1] == mock_game.id  # game_id
    assert self_pidor_call[0][2] == sample_players[0].id  # winner/executor id
    assert self_pidor_call[0][3] == 10  # COINS_PER_WIN * SELF_PIDOR_MULTIPLIER
    assert self_pidor_call[0][4] == 2024  # year
    assert self_pidor_call[0][5] == "self_pidor_win"  # reason
    assert self_pidor_call[1]['auto_commit'] == False  # auto_commit=False

    # Stage4 is now sent via send_result_with_reroll_button, not send_message
    # Just verify that add_coins was called correctly (already verified above)

    # Verify: Only one commit was made (all changes in one transaction)
    assert mock_context.db_session.commit.call_count == 1


def _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker):
    mock_game.players = sample_players
    mock_context.game = mock_game

    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game
    mock_missed_query = MagicMock()
    mock_missed_query.filter_by.return_value = mock_missed_query
    mock_missed_query.order_by.return_value = mock_missed_query
    mock_missed_query.first.return_value = None
    mock_result_query = MagicMock()
    mock_result_query.filter_by.return_value = mock_result_query
    mock_result_query.one_or_none.return_value = None
    mock_context.db_session.query.side_effect = [mock_game_query, mock_result_query, mock_missed_query]

    mocker.patch('bot.handlers.game.commands.random.choice', side_effect=[
        sample_players[0],
        "Stage 1 message",
        "Stage 2 message",
        "Stage 3 message",
        "Stage 4 message: {username}",
    ])
    mocker.patch('bot.handlers.game.commands.asyncio.sleep')
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mock_dt.month = 6
    mock_dt.day = 15
    mock_dt.timetuple.return_value.tm_yday = 167
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)
    return mocker.patch('bot.handlers.game.commands.send_result_with_reroll_button', new_callable=AsyncMock)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_appends_duel_results_when_enabled(mock_update, mock_context, mock_game, sample_players, mocker):
    """Duels of the draw day are resolved and shown in the stage4 message."""
    from bot.handlers.game.config import ChatConfig, GameConstants

    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    mocker.patch(
        'bot.handlers.game.commands.get_config',
        return_value=ChatConfig(chat_id=987654321, constants=GameConstants(duel_enabled=True)),
    )
    duel = MagicMock()
    mock_resolve = mocker.patch(
        'bot.handlers.game.duel_service.resolve_duels_for_day', return_value=[duel],
    )
    mocker.patch(
        'bot.handlers.game.duel_service.format_duels_block',
        return_value="🥊 <b>Раз на раз за гаражами:</b> test",
    )

    await pidor_cmd(mock_update, mock_context)

    mock_resolve.assert_called_once_with(mock_context.db_session, mock_game.id, 2024, 167, 2024)
    stage4_message = send_result.call_args[0][2]
    assert "🥊 <b>Раз на раз за гаражами:</b> test" in stage4_message
    assert mock_context.db_session.commit.call_count == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_skips_duels_when_disabled(mock_update, mock_context, mock_game, sample_players, mocker):
    """With duel_enabled off the draw does not touch duels."""
    from bot.handlers.game.config import ChatConfig, GameConstants

    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    mocker.patch(
        'bot.handlers.game.commands.get_config',
        return_value=ChatConfig(chat_id=987654321, constants=GameConstants(duel_enabled=False)),
    )
    mock_resolve = mocker.patch('bot.handlers.game.duel_service.resolve_duels_for_day')

    await pidor_cmd(mock_update, mock_context)

    mock_resolve.assert_not_called()
    assert "Раз на раз" not in send_result.call_args[0][2]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_settles_deposits_after_duels_and_shows_payouts(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    """Matured deposits are paid in the draw transaction (even with the flag off) and listed in the message."""
    from datetime import date
    from bot.handlers.game.config import ChatConfig, GameConstants

    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    mocker.patch(
        'bot.handlers.game.commands.get_config',
        return_value=ChatConfig(chat_id=987654321, constants=GameConstants(duel_enabled=True, deposit_enabled=False)),
    )
    calls = []
    mocker.patch(
        'bot.handlers.game.duel_service.resolve_duels_for_day',
        side_effect=lambda *args: calls.append("duels") or [],
    )
    deposit = MagicMock()
    mock_settle = mocker.patch(
        'bot.handlers.game.deposit_service.settle_matured_deposits',
        side_effect=lambda *args, **kwargs: calls.append("deposits") or [deposit],
    )
    mocker.patch(
        'bot.handlers.game.deposit_service.format_deposit_payouts_block',
        return_value="💼 <b>Вклады созрели:</b> test",
    )

    await pidor_cmd(mock_update, mock_context)

    assert calls == ["duels", "deposits"]
    mock_settle.assert_called_once_with(mock_context.db_session, mock_game.id, date(2024, 6, 15))
    assert "💼 <b>Вклады созрели:</b> test" in send_result.call_args[0][2]
    assert mock_context.db_session.commit.call_count == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_without_matured_deposits_adds_nothing(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    from bot.handlers.game.config import ChatConfig, GameConstants

    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    mocker.patch(
        'bot.handlers.game.commands.get_config',
        return_value=ChatConfig(chat_id=987654321, constants=GameConstants()),
    )
    mocker.patch('bot.handlers.game.deposit_service.settle_matured_deposits', return_value=[])

    await pidor_cmd(mock_update, mock_context)

    assert "Вклады созрели" not in send_result.call_args[0][2]


# ---------------------------------------------------------------- roulette

def _roulette_spin(loser_ids=(), empty=False, message_id=500):
    from bot.handlers.game.roulette_service import SpinResult
    return SpinResult(
        table_id=1,
        message_id=message_id,
        number=None if empty else 7,
        per_user=[] if empty else [(1, 5, 0)],
        house_net=0 if empty else 5,
        loser_ids=list(loser_ids),
        empty=empty,
    )


def _track_order(mock_update, mocker, spin):
    order = []

    async def record_send(text, *args, **kwargs):
        order.append(text)

    mock_update.effective_chat.send_message = AsyncMock(side_effect=record_send)
    announce = mocker.patch(
        'bot.handlers.game.roulette_handlers.announce_roulette_spin',
        new_callable=AsyncMock,
        side_effect=lambda *args, **kwargs: order.append("ROULETTE"),
    )
    mocker.patch('bot.handlers.game.roulette_handlers.load_spin_names', return_value={1: "A"})
    mock_spin = mocker.patch('bot.handlers.game.roulette_service.spin_open_table', return_value=spin)
    return order, announce, mock_spin


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_roulette_spin_is_announced_before_stage1(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    spin = _roulette_spin()
    order, announce, mock_spin = _track_order(mock_update, mocker, spin)

    await pidor_cmd(mock_update, mock_context)

    mock_spin.assert_called_once_with(mock_context.db_session, mock_game.id, 2024, 167, 2024)
    announce.assert_awaited_once()
    assert announce.await_args.args[2] is spin
    assert order[order.index("ROULETTE") + 1] == "Stage 1 message"
    assert mock_context.db_session.commit.call_count == 1
    assert "рулетк" not in send_result.call_args[0][2]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_roulette_spin_runs_before_deposits_and_commit(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    calls = []
    _, _, mock_spin = _track_order(mock_update, mocker, None)
    mock_spin.side_effect = lambda *args: calls.append("spin")
    mocker.patch(
        'bot.handlers.game.deposit_service.settle_matured_deposits',
        side_effect=lambda *args, **kwargs: calls.append("deposits") or [],
    )
    mock_context.db_session.commit.side_effect = lambda: calls.append("commit")

    await pidor_cmd(mock_update, mock_context)

    assert calls == ["spin", "deposits", "commit"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_adds_pidor_lost_line_when_winner_lost_on_roulette(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    from bot.handlers.game.text_static import ROULETTE_PIDOR_LOST_LINE
    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    _track_order(mock_update, mocker, _roulette_spin(loser_ids=[sample_players[0].id]))

    await pidor_cmd(mock_update, mock_context)

    assert ROULETTE_PIDOR_LOST_LINE in send_result.call_args[0][2]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_no_pidor_lost_line_for_other_losers(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    from bot.handlers.game.text_static import ROULETTE_PIDOR_LOST_LINE
    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    _track_order(mock_update, mocker, _roulette_spin(loser_ids=[sample_players[1].id]))

    await pidor_cmd(mock_update, mock_context)

    assert ROULETTE_PIDOR_LOST_LINE not in send_result.call_args[0][2]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_without_open_table_does_not_announce(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    order, announce, _ = _track_order(mock_update, mocker, None)

    await pidor_cmd(mock_update, mock_context)

    announce.assert_not_awaited()
    assert "ROULETTE" not in order


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_empty_table_sends_no_roulette_message(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    """Empty table is closed silently: no spin message, only the table message is closed and unpinned."""
    _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    mocker.patch(
        'bot.handlers.game.roulette_service.spin_open_table',
        return_value=_roulette_spin(empty=True),
    )
    mocker.patch('bot.handlers.game.roulette_handlers.load_spin_names', return_value={})
    mock_context.bot.edit_message_text = AsyncMock()
    mock_context.bot.unpin_chat_message = AsyncMock()

    await pidor_cmd(mock_update, mock_context)

    mock_context.bot.send_message.assert_not_awaited()
    mock_context.bot.unpin_chat_message.assert_awaited_once()
    # dramatic missed-days message + stage1-3, как без казино
    assert mock_update.effective_chat.send_message.call_count == 4


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_roulette_failure_does_not_break_draw(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    send_result = _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    order, announce, mock_spin = _track_order(mock_update, mocker, None)
    mock_spin.side_effect = RuntimeError("casino is down")

    await pidor_cmd(mock_update, mock_context)

    announce.assert_not_awaited()
    send_result.assert_awaited_once()
    assert mock_context.db_session.commit.call_count == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_all_protected_does_not_spin_roulette(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    _setup_new_draw(mock_update, mock_context, mock_game, sample_players, mocker)
    _, announce, mock_spin = _track_order(mock_update, mocker, _roulette_spin())
    mocker.patch(
        'bot.handlers.game.selection_service.select_winner_with_effects',
        return_value=MagicMock(all_protected=True),
    )

    await pidor_cmd(mock_update, mock_context)

    mock_spin.assert_not_called()
    announce.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidor_cmd_already_played_does_not_spin_roulette(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    mock_game.players = sample_players
    mock_context.game = mock_game
    mock_result = MagicMock()
    mock_result.winner = sample_players[0]
    game_query = MagicMock()
    game_query.filter_by.return_value = game_query
    game_query.one_or_none.return_value = mock_game
    result_query = MagicMock()
    result_query.filter_by.return_value = result_query
    result_query.one_or_none.return_value = mock_result
    mock_context.db_session.query.side_effect = [game_query, result_query]
    mock_spin = mocker.patch('bot.handlers.game.roulette_service.spin_open_table')

    await pidor_cmd(mock_update, mock_context)

    mock_spin.assert_not_called()
