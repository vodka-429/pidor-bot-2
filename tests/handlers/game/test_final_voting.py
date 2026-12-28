"""Tests for final voting functionality."""
import pytest
import json
from datetime import datetime
from unittest.mock import MagicMock, AsyncMock
from bot.handlers.game.commands import _announce_final_voting, _settle_final_voting, pidorfinalstatus_cmd
from bot.app.models import FinalVoting, TGUser


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidorfinalstatus_cmd_not_started(mock_update, mock_context, mock_game, mocker):
    """Test pidorfinalstatus command when voting is not started."""
    # Setup
    mock_context.game = mock_game

    # Mock the query chain for Game
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock FinalVoting query - no voting found
    mock_voting_query = MagicMock()
    mock_voting_query.filter_by.return_value = mock_voting_query
    mock_voting_query.one_or_none.return_value = None

    mock_context.db_session.query.side_effect = [mock_game_query, mock_voting_query]

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidorfinalstatus_cmd(mock_update, mock_context)

    # Verify "not started" message was sent
    mock_update.effective_chat.send_message.assert_called_once()
    call_args = str(mock_update.effective_chat.send_message.call_args)
    assert "не запущено" in call_args or "not started" in call_args.lower()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidorfinalstatus_cmd_active(mock_update, mock_context, mock_game, mocker):
    """Test pidorfinalstatus command when voting is active."""
    # Setup
    mock_context.game = mock_game

    # Mock the query chain for Game
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock FinalVoting - active voting
    mock_voting = MagicMock()
    mock_voting.started_at = datetime(2024, 12, 29, 12, 0, 0)
    mock_voting.ended_at = None
    mock_voting.missed_days_count = 5

    mock_voting_query = MagicMock()
    mock_voting_query.filter_by.return_value = mock_voting_query
    mock_voting_query.one_or_none.return_value = mock_voting

    mock_context.db_session.query.side_effect = [mock_game_query, mock_voting_query]

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidorfinalstatus_cmd(mock_update, mock_context)

    # Verify "active" message was sent
    mock_update.effective_chat.send_message.assert_called_once()
    call_args = str(mock_update.effective_chat.send_message.call_args)
    assert "активно" in call_args or "active" in call_args.lower()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidorfinalstatus_cmd_completed(mock_update, mock_context, mock_game, mock_tg_user, mocker):
    """Test pidorfinalstatus command when voting is completed."""
    # Setup
    mock_context.game = mock_game

    # Mock the query chain for Game
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock FinalVoting - completed voting
    mock_voting = MagicMock()
    mock_voting.started_at = datetime(2024, 12, 29, 12, 0, 0)
    mock_voting.ended_at = datetime(2024, 12, 30, 12, 0, 0)
    mock_voting.missed_days_count = 5
    mock_voting.winner = mock_tg_user
    mock_voting.winners_data = json.dumps([{"winner_id": mock_tg_user.id, "days_count": 5}])

    mock_voting_query = MagicMock()
    mock_voting_query.filter_by.return_value = mock_voting_query
    mock_voting_query.one_or_none.return_value = mock_voting

    # Mock TGUser query for winner
    mock_user_query = MagicMock()
    mock_user_query.filter_by.return_value.one.return_value = mock_tg_user

    mock_context.db_session.query.side_effect = [mock_game_query, mock_voting_query, mock_user_query]

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidorfinalstatus_cmd(mock_update, mock_context)

    # Verify "completed" message was sent
    mock_update.effective_chat.send_message.assert_called_once()
    call_args = str(mock_update.effective_chat.send_message.call_args)
    assert "завершено" in call_args or "completed" in call_args.lower()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_add_vote(mock_update, mock_context, mocker):
    """Test handle_vote_callback adds a vote correctly."""
    from bot.handlers.game.commands import handle_vote_callback

    # Setup callback query
    mock_query = AsyncMock()
    mock_query.data = "vote_1_123"  # voting_id=1, candidate_id=123
    mock_query.from_user.id = 456
    mock_update.callback_query = mock_query

    # Setup FinalVoting
    mock_voting = MagicMock()
    mock_voting.id = 1
    mock_voting.ended_at = None
    mock_voting.votes_data = '{}'  # Empty votes
    mock_voting.missed_days_count = 2  # Allows 1 vote (2/2 = 1)

    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = mock_voting

    # Execute
    await handle_vote_callback(mock_update, mock_context)

    # Verify vote was added
    import json
    updated_votes = json.loads(mock_voting.votes_data)
    assert '456' in updated_votes
    assert 123 in updated_votes['456']

    # Verify callback answer
    mock_query.answer.assert_called_once_with("✅ Голос учтён")

    # Verify commit was called
    mock_context.db_session.commit.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_remove_vote(mock_update, mock_context, mocker):
    """Test handle_vote_callback removes a vote (toggle)."""
    from bot.handlers.game.commands import handle_vote_callback

    # Setup callback query
    mock_query = AsyncMock()
    mock_query.data = "vote_1_123"  # voting_id=1, candidate_id=123
    mock_query.from_user.id = 456
    mock_update.callback_query = mock_query

    # Setup FinalVoting with existing vote
    mock_voting = MagicMock()
    mock_voting.id = 1
    mock_voting.ended_at = None
    mock_voting.votes_data = '{"456": [123]}'  # User 456 already voted for candidate 123
    mock_voting.missed_days_count = 2  # Allows 1 vote (2/2 = 1)

    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = mock_voting

    # Execute
    await handle_vote_callback(mock_update, mock_context)

    # Verify vote was removed
    import json
    updated_votes = json.loads(mock_voting.votes_data)
    assert '456' in updated_votes
    assert 123 not in updated_votes['456']
    assert len(updated_votes['456']) == 0

    # Verify callback answer
    mock_query.answer.assert_called_once_with("✅ Голос отменён")

    # Verify commit was called
    mock_context.db_session.commit.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_multiple_votes(mock_update, mock_context, mocker):
    """Test handle_vote_callback allows voting for multiple candidates."""
    from bot.handlers.game.commands import handle_vote_callback

    # Setup callback query for first vote
    mock_query = AsyncMock()
    mock_query.data = "vote_1_123"
    mock_query.from_user.id = 456
    mock_update.callback_query = mock_query

    # Setup FinalVoting
    mock_voting = MagicMock()
    mock_voting.id = 1
    mock_voting.ended_at = None
    mock_voting.votes_data = '{}'
    mock_voting.missed_days_count = 4  # Allows 2 votes (4/2 = 2)

    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = mock_voting

    # First vote
    await handle_vote_callback(mock_update, mock_context)

    import json
    votes_after_first = json.loads(mock_voting.votes_data)
    assert 123 in votes_after_first['456']

    # Reset mock
    mock_context.db_session.commit.reset_mock()

    # Second vote for different candidate
    mock_query.data = "vote_1_789"
    await handle_vote_callback(mock_update, mock_context)

    # Verify both votes are present
    votes_after_second = json.loads(mock_voting.votes_data)
    assert '456' in votes_after_second
    assert 123 in votes_after_second['456']
    assert 789 in votes_after_second['456']
    assert len(votes_after_second['456']) == 2

    # Verify commit was called again
    mock_context.db_session.commit.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_voting_ended(mock_update, mock_context, mocker):
    """Test handle_vote_callback rejects votes after voting ended."""
    from bot.handlers.game.commands import handle_vote_callback
    from datetime import datetime

    # Setup callback query
    mock_query = AsyncMock()
    mock_query.data = "vote_1_123"
    mock_query.from_user.id = 456
    mock_update.callback_query = mock_query

    # Setup FinalVoting that has ended
    mock_voting = MagicMock()
    mock_voting.id = 1
    mock_voting.ended_at = datetime(2024, 12, 30, 12, 0, 0)  # Already ended
    mock_voting.votes_data = '{}'
    mock_voting.missed_days_count = 2  # Allows 1 vote (2/2 = 1)

    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = mock_voting

    # Execute
    await handle_vote_callback(mock_update, mock_context)

    # Verify vote was NOT added
    import json
    votes = json.loads(mock_voting.votes_data)
    assert '456' not in votes

    # Verify error message
    mock_query.answer.assert_called_once_with("пішов в хуй")

    # Verify commit was NOT called
    mock_context.db_session.commit.assert_not_called()


    # Note: we can't assert on the mocked function directly, but we verified it was called via mocker.patch


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_voting_not_found(mock_update, mock_context, mocker):
    """Test handle_vote_callback handles missing voting gracefully."""
    from bot.handlers.game.commands import handle_vote_callback

    # Setup callback query
    mock_query = AsyncMock()
    mock_query.data = "vote_999_123"  # Non-existent voting_id
    mock_query.from_user.id = 456
    mock_update.callback_query = mock_query

    # Setup query to return None (voting not found)
    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = None

    # Execute
    await handle_vote_callback(mock_update, mock_context)

    # Verify error message
    mock_query.answer.assert_awaited_once_with("❌ Голосование не найдено")

    # Verify commit was NOT called
    mock_context.db_session.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_invalid_callback_data(mock_update, mock_context, mocker):
    """Test handle_vote_callback handles invalid callback_data."""
    from bot.handlers.game.commands import handle_vote_callback

    # Setup callback query with invalid data
    mock_query = AsyncMock()
    mock_query.data = "invalid_callback_data"
    mock_update.callback_query = mock_query

    # Execute
    await handle_vote_callback(mock_update, mock_context)

    # Verify error message
    mock_query.answer.assert_awaited_once_with("❌ Ошибка обработки голоса")

    # Verify commit was NOT called
    mock_context.db_session.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_handle_vote_callback_voting_ended_response(mock_update, mock_context, mocker):
    """Test handle_vote_callback returns correct response when voting ended."""
    from bot.handlers.game.commands import handle_vote_callback
    from datetime import datetime

    # Setup callback query
    mock_query = AsyncMock()
    mock_query.data = "vote_1_123"
    mock_query.from_user.id = 456
    mock_update.callback_query = mock_query

    # Setup FinalVoting that has ended
    mock_voting = MagicMock()
    mock_voting.id = 1
    mock_voting.ended_at = datetime(2024, 12, 30, 12, 0, 0)  # Already ended
    mock_voting.votes_data = '{}'
    mock_voting.missed_days_count = 2

    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = mock_voting

    # Execute
    await handle_vote_callback(mock_update, mock_context)

    # Verify specific response "пішов в хуй"
    mock_query.answer.assert_called_once_with("пішов в хуй")

    # Verify vote was NOT added
    import json
    votes = json.loads(mock_voting.votes_data)
    assert '456' not in votes

    # Verify commit was NOT called
    mock_context.db_session.commit.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_pidorfinalstatus_cmd_active_with_voters(mock_update, mock_context, mock_game, mocker):
    """Test pidorfinalstatus command shows voter count when voting is active."""
    # Setup
    mock_context.game = mock_game

    # Mock the query chain for Game
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock FinalVoting - active voting with some votes
    mock_voting = MagicMock()
    mock_voting.started_at = datetime(2024, 12, 29, 12, 0, 0)
    mock_voting.ended_at = None
    mock_voting.missed_days_count = 5
    mock_voting.votes_data = '{"123": [1, 2], "456": [3], "789": [1]}'  # 3 voters

    mock_voting_query = MagicMock()
    mock_voting_query.filter_by.return_value = mock_voting_query
    mock_voting_query.one_or_none.return_value = mock_voting

    mock_context.db_session.query.side_effect = [mock_game_query, mock_voting_query]

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidorfinalstatus_cmd(mock_update, mock_context)

    # Verify "active with voters" message was sent
    mock_update.effective_chat.send_message.assert_called_once()
    call_args = str(mock_update.effective_chat.send_message.call_args)
    assert "активно" in call_args or "active" in call_args.lower()
    assert "Проголосовало: 3" in call_args or "3 игроков" in call_args


@pytest.mark.asyncio
@pytest.mark.unit
async def test_finalize_voting_unique_voters():
    """Test finalize_voting correctly counts unique voters instead of total votes."""
    from bot.handlers.game.voting_helpers import finalize_voting

    # Setup mock context and voting
    mock_context = MagicMock()
    mock_voting = MagicMock()
    mock_voting.game_id = 1
    mock_voting.year = 2024
    mock_voting.missed_days_list = json.dumps([1, 2, 3, 4])
    mock_voting.missed_days_count = 4

    # Setup votes: user 1 votes for candidates 1,2; user 2 votes for candidate 1
    # This creates 3 total votes but only 2 unique voters
    # Using Telegram IDs as in handle_vote_callback
    votes_data = {
        "1001": [1, 2],  # User with tg_id=1001 votes for 2 candidates
        "1002": [1]      # User with tg_id=1002 votes for 1 candidate
    }
    mock_voting.votes_data = json.dumps(votes_data)

    # Setup player weights
    mock_weights_result = MagicMock()
    mock_weights_result.all.return_value = [(1, 1001, 5), (2, 1002, 3)]

    # Setup winner query
    mock_winner = MagicMock()
    mock_winner.id = 1

    mock_context.db_session.exec.return_value = mock_weights_result
    mock_context.db_session.query.return_value.filter_by.return_value.one.return_value = mock_winner

    # Execute
    winners, results = finalize_voting(mock_voting, mock_context)

    # Verify winners is a list of tuples
    assert isinstance(winners, list)
    assert len(winners) >= 1
    assert isinstance(winners[0], tuple)
    assert len(winners[0]) == 2
    winner_id, winner_obj = winners[0]
    assert winner_id == 1
    assert winner_obj.id == 1

    # Verify unique_voters count is correct
    # Candidate 1: voted by users 1 and 2 = 2 unique voters
    # Candidate 2: voted by user 1 only = 1 unique voter
    assert results[1]['unique_voters'] == 2
    assert results[2]['unique_voters'] == 1

    # Verify votes count is still correct (total votes per candidate)
    assert results[1]['votes'] == 2  # 2 votes for candidate 1
    assert results[2]['votes'] == 1  # 1 vote for candidate 2


@pytest.mark.asyncio
@pytest.mark.unit
async def test_finalize_voting_auto_voted_flag():
    """Test finalize_voting correctly sets auto_voted flag for non-voters."""
    from bot.handlers.game.voting_helpers import finalize_voting

    # Setup mock context and voting
    mock_context = MagicMock()
    mock_voting = MagicMock()
    mock_voting.game_id = 1
    mock_voting.year = 2024
    mock_voting.missed_days_list = json.dumps([1, 2, 3])
    mock_voting.missed_days_count = 3  # 3 days → 1 vote per formula

    # Setup votes: only user 1 votes manually, user 2 doesn't vote
    # Using Telegram IDs as in handle_vote_callback
    votes_data = {
        "1001": [2]  # User with tg_id=1001 votes for candidate 2
        # User with tg_id=1002 doesn't vote - should get auto vote
    }
    mock_voting.votes_data = json.dumps(votes_data)

    # Setup player weights
    mock_weights_result = MagicMock()
    mock_weights_result.all.return_value = [(1, 1001, 3), (2, 1002, 4)]

    # Setup winner query - need to mock multiple queries for multiple winners
    mock_winner1 = MagicMock()
    mock_winner1.id = 2
    mock_winner2 = MagicMock()
    mock_winner2.id = 1

    mock_context.db_session.exec.return_value = mock_weights_result

    # Mock query to return different winners based on filter_by call
    def query_side_effect(*args, **kwargs):
        mock_q = MagicMock()
        def filter_by_side_effect(id=None):
            mock_filter_q = MagicMock()
            if id == 2:
                mock_filter_q.one.return_value = mock_winner1
            elif id == 1:
                mock_filter_q.one.return_value = mock_winner2
            else:
                mock_filter_q.one.return_value = mock_winner1
            return mock_filter_q
        mock_q.filter_by.side_effect = filter_by_side_effect
        return mock_q

    mock_context.db_session.query.side_effect = query_side_effect

    # Execute with auto_vote enabled
    winners, results = finalize_voting(mock_voting, mock_context, auto_vote_for_non_voters=True)

    # Verify winners is a list of tuples
    assert isinstance(winners, list)
    assert len(winners) >= 1

    # Verify auto_voted flags
    # Candidate 2: user 2 didn't vote manually → auto_voted = True
    assert results[2]['auto_voted'] == True   # User 2 didn't vote manually (got auto vote)

    # Verify that user 2 appears in results (got auto vote for himself)
    assert 2 in results

    # Verify votes count - NEW LOGIC: auto votes NOT counted in 'votes'
    # Candidate 2: 1 manual vote from user 1, 1 auto vote from user 2
    assert results[2]['votes'] == 1  # Only manual votes
    assert results[2]['auto_votes'] == 1  # Auto votes tracked separately
    assert results[2]['unique_voters'] == 2  # Both users voted for candidate 2

@pytest.mark.asyncio
@pytest.mark.unit
async def test_finalize_voting_multiple_winners_data():
    """Test finalize_voting correctly saves multiple winners in winners_data."""
    from bot.handlers.game.voting_helpers import finalize_voting

    # Setup mock context and voting
    mock_context = MagicMock()
    mock_voting = MagicMock()
    mock_voting.game_id = 1
    mock_voting.year = 2024
    mock_voting.missed_days_list = json.dumps([1, 2, 3, 4, 5, 6])
    mock_voting.missed_days_count = 6  # 6 days → 3 winners by formula

    # Setup votes: users vote for different candidates
    votes_data = {
        "1001": [1],  # User 1 votes for candidate 1
        "1002": [2],  # User 2 votes for candidate 2
        "1003": [3]   # User 3 votes for candidate 3
    }
    mock_voting.votes_data = json.dumps(votes_data)

    # Setup player weights - all equal to create tie
    mock_weights_result = MagicMock()
    mock_weights_result.all.return_value = [(1, 1001, 5), (2, 1002, 5), (3, 1003, 5)]

    # Setup winner queries
    mock_winner1 = MagicMock()
    mock_winner1.id = 1
    mock_winner2 = MagicMock()
    mock_winner2.id = 2
    mock_winner3 = MagicMock()
    mock_winner3.id = 3

    mock_context.db_session.exec.return_value = mock_weights_result

    # Mock query to return different winners based on filter_by call
    def query_side_effect(*args, **kwargs):
        mock_q = MagicMock()
        def filter_by_side_effect(id=None):
            mock_filter_q = MagicMock()
            if id == 1:
                mock_filter_q.one.return_value = mock_winner1
            elif id == 2:
                mock_filter_q.one.return_value = mock_winner2
            elif id == 3:
                mock_filter_q.one.return_value = mock_winner3
            else:
                mock_filter_q.one.return_value = mock_winner1
            return mock_filter_q
        mock_q.filter_by.side_effect = filter_by_side_effect
        return mock_q

    mock_context.db_session.query.side_effect = query_side_effect

    # Execute
    winners, results = finalize_voting(mock_voting, mock_context, auto_vote_for_non_voters=False)

    # Verify winners is a list with 3 winners (max_votes for 6 days = 3)
    assert isinstance(winners, list)
    assert len(winners) == 3

    # Verify winners_data was saved correctly
    winners_data = json.loads(mock_voting.winners_data)
    assert len(winners_data) == 3


@pytest.mark.asyncio
@pytest.mark.unit
async def test_finalize_voting_separate_manual_auto_votes():
    """Test finalize_voting correctly separates manual and auto votes."""
    from bot.handlers.game.voting_helpers import finalize_voting

    # Setup mock context and voting
    mock_context = MagicMock()
    mock_voting = MagicMock()
    mock_voting.game_id = 1
    mock_voting.year = 2024
    mock_voting.missed_days_list = json.dumps([1, 2, 3, 4])
    mock_voting.missed_days_count = 4  # 4 days → 2 votes per formula

    # Setup votes: user 1 votes manually, users 2 and 3 don't vote
    votes_data = {
        "1001": [1, 2]  # User 1 votes for candidates 1 and 2
        # Users 2 and 3 don't vote - should get auto votes
    }
    mock_voting.votes_data = json.dumps(votes_data)

    # Setup player weights
    mock_weights_result = MagicMock()
    mock_weights_result.all.return_value = [(1, 1001, 6), (2, 1002, 4), (3, 1003, 2)]

    # Setup winner queries
    mock_winner1 = MagicMock()
    mock_winner1.id = 1
    mock_winner2 = MagicMock()
    mock_winner2.id = 2
    mock_winner3 = MagicMock()
    mock_winner3.id = 3

    mock_context.db_session.exec.return_value = mock_weights_result

    # Mock query to return different winners based on filter_by call
    def query_side_effect(*args, **kwargs):
        mock_q = MagicMock()
        def filter_by_side_effect(id=None):
            mock_filter_q = MagicMock()
            if id == 1:
                mock_filter_q.one.return_value = mock_winner1
            elif id == 2:
                mock_filter_q.one.return_value = mock_winner2
            elif id == 3:
                mock_filter_q.one.return_value = mock_winner3
            else:
                mock_filter_q.one.return_value = mock_winner1
            return mock_filter_q
        mock_q.filter_by.side_effect = filter_by_side_effect
        return mock_q

    mock_context.db_session.query.side_effect = query_side_effect

    # Execute with auto_vote enabled
    winners, results = finalize_voting(mock_voting, mock_context, auto_vote_for_non_voters=True)

    # Verify results for candidate 1 (got manual vote from user 1)
    assert results[1]['votes'] == 1  # Only manual votes
    assert results[1]['auto_votes'] == 0  # No auto votes
    assert results[1]['auto_voted'] == False  # User 1 voted manually

    # Verify results for candidate 2 (got manual vote from user 1 + auto vote from user 2)
    assert results[2]['votes'] == 1  # Only manual votes
    assert results[2]['auto_votes'] == 2  # Auto votes from user 2 (2 votes)
    assert results[2]['auto_voted'] == True  # User 2 didn't vote manually

    # Verify results for candidate 3 (got only auto vote from user 3)
    assert results[3]['votes'] == 0  # No manual votes
    assert results[3]['auto_votes'] == 2  # Auto votes from user 3 (2 votes)
    assert results[3]['auto_voted'] == True  # User 3 didn't vote manually

    # Verify weighted points calculation
    # Candidate 1: user 1 (weight 6, 2 votes) = 6/2 = 3.0
    # Candidate 2: user 1 (weight 6, 2 votes) + user 2 (weight 4, 2 votes) = 6/2 + 4 = 3.0 + 4.0 = 7.0
    # Candidate 3: user 3 (weight 2, 2 votes) = 2.0
    assert results[1]['weighted'] == 3.0
    assert results[2]['weighted'] == 7.0
    assert results[3]['weighted'] == 2.0


@pytest.mark.asyncio
@pytest.mark.unit
async def test_date_formatting_escapes_dots(mock_update, mock_context, mock_game, mocker):
    """Test that date formatting properly escapes dots in pidorfinalstatus command."""
    # Setup
    mock_context.game = mock_game

    # Mock the query chain for Game
    mock_game_query = MagicMock()
    mock_game_query.filter_by.return_value = mock_game_query
    mock_game_query.one_or_none.return_value = mock_game

    # Mock FinalVoting - active voting
    mock_voting = MagicMock()
    mock_voting.started_at = datetime(2024, 12, 29, 15, 30, 0)  # Specific time for testing
    mock_voting.ended_at = None
    mock_voting.missed_days_count = 5
    mock_voting.votes_data = '{}'

    mock_voting_query = MagicMock()
    mock_voting_query.filter_by.return_value = mock_voting_query
    mock_voting_query.one_or_none.return_value = mock_voting

    mock_context.db_session.query.side_effect = [mock_game_query, mock_voting_query]

    # Mock current_datetime
    mock_dt = MagicMock()
    mock_dt.year = 2024
    mocker.patch('bot.handlers.game.commands.current_datetime', return_value=mock_dt)

    # Execute
    await pidorfinalstatus_cmd(mock_update, mock_context)

    # Verify message was sent
    mock_update.effective_chat.send_message.assert_called_once()
    call_args = str(mock_update.effective_chat.send_message.call_args)

    # Verify that dates contain escaped dots
    # The date should be formatted as "29\.12\.2024 18:30 МСК" (naive UTC in storage)
    # Note: call_args is a string representation, so we need to check for the actual escaped format
    assert "29\\\\.12\\\\.2024" in call_args, f"Expected escaped date format in message: {call_args}"
    assert "18:30 МСК" in call_args, f"Expected time in message: {call_args}"


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize('first,second', [(12.5, 8.3), (15.75, 9.25)])
async def test_final_voting_escapes_results_for_telegram(mock_update, mock_context, mocker, first, second):
    players = {
        1: TGUser(id=1, tg_id=11, username='test_user(1)', first_name='First'),
        2: TGUser(id=2, tg_id=22, username='user.with.dots', first_name='Second'),
    }
    voting = FinalVoting(
        game_id=1, year=2026, missed_days_count=1, missed_days_list='[1]',
        poll_id='', poll_message_id=0, started_at=datetime(2026, 12, 29, 12),
    )
    scores = {
        1: {'weighted': first, 'votes': 2, 'unique_voters': 2, 'auto_voted': False},
        2: {'weighted': second, 'votes': 1, 'unique_voters': 1, 'auto_voted': False},
    }
    mocker.patch('bot.handlers.game.voting_helpers.finalize_voting', return_value=([(1, players[1])], scores))
    mocker.patch('bot.handlers.game.voting_helpers.create_game_results_for_winners')
    mock_context.db_session.query.return_value.filter_by.side_effect = lambda id: MagicMock(
        one=MagicMock(return_value=players[id]),
    )

    message = _settle_final_voting(mock_context, voting, datetime(2026, 12, 30, 12))
    await _announce_final_voting(mock_update, mock_context, voting, message)

    mock_update.effective_chat.send_message.assert_awaited_once_with(message, parse_mode='MarkdownV2')
    assert r'test\_user\(1\)' in message and r'user\.with\.dots' in message
    for value in (first, second):
        assert f'{value:.1f}'.replace('.', r'\.') in message
