"""Tests for reroll service functionality."""
import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from datetime import datetime, date, timedelta

from bot.handlers.game.reroll_service import (
    can_reroll,
    execute_reroll,
)
from bot.handlers.game.result_keyboard_service import refresh_result_keyboard_after
from bot.handlers.game.config import GameConstants
from bot.app.models import GameResult, TGUser

# Используем значения по умолчанию из конфигурации
_default_constants = GameConstants()
REROLL_PRICE = _default_constants.reroll_price
COINS_PER_WIN = _default_constants.coins_per_win


@pytest.mark.unit
def test_can_reroll_returns_true_when_available(mock_db_session):
    """Test can_reroll returns True when reroll is available."""
    # Setup
    game_id = 1
    year = 2024
    day = 100

    # Mock GameResult with reroll available
    mock_game_result = MagicMock()
    mock_game_result.reroll_available = True

    mock_result = MagicMock()
    mock_result.first.return_value = mock_game_result
    mock_db_session.exec.return_value = mock_result

    # Execute
    result = can_reroll(mock_db_session, game_id, year, day)

    # Verify
    assert result is True
    mock_db_session.exec.assert_called_once()


@pytest.mark.unit
def test_can_reroll_returns_false_when_not_available(mock_db_session):
    """Test can_reroll returns False when reroll is not available."""
    # Setup
    game_id = 1
    year = 2024
    day = 100

    # Mock GameResult with reroll not available
    mock_game_result = MagicMock()
    mock_game_result.reroll_available = False

    mock_result = MagicMock()
    mock_result.first.return_value = mock_game_result
    mock_db_session.exec.return_value = mock_result

    # Execute
    result = can_reroll(mock_db_session, game_id, year, day)

    # Verify
    assert result is False


@pytest.mark.unit
def test_can_reroll_returns_false_when_game_result_not_found(mock_db_session):
    """Test can_reroll returns False when GameResult doesn't exist."""
    # Setup
    game_id = 1
    year = 2024
    day = 100

    # Mock no GameResult found
    mock_result = MagicMock()
    mock_result.first.return_value = None
    mock_db_session.exec.return_value = mock_result

    # Execute
    result = can_reroll(mock_db_session, game_id, year, day)

    # Verify
    assert result is False


@pytest.mark.unit
def test_execute_reroll_updates_game_result(mock_db_session, sample_players):
    """Test execute_reroll updates GameResult with new winner."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 3  # not the new winner (id 2): regular reroll, not self-pidor
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id
    mock_game_result.reroll_available = True

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        # First call - get GameResult
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            # Second call - get old winner
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute
    current_date = date(2024, 4, 10)  # День 100 в 2024 году

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins') as mock_spend, \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора победителя
        mock_selection_result = MagicMock()
        mock_selection_result.winner = sample_players[1]
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        old_winner_result, new_winner_result, selection_result, awarded_achievements, coin_swap = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, current_date
        )

    # Verify get_config_by_game_id was called
    mock_get_config.assert_called_once_with(mock_db_session, game_id)

    # Verify spend_coins was called
    mock_spend.assert_called_once_with(
        mock_db_session, game_id, initiator_id, REROLL_PRICE, year, "reroll", auto_commit=False
    )

    # Verify add_coins was called for new winner
    mock_add.assert_called_once_with(
        mock_db_session, game_id, sample_players[1].id, COINS_PER_WIN, year, "pidor_win_reroll", auto_commit=False
    )

    # Verify GameResult was updated
    assert mock_game_result.original_winner_id == old_winner_id
    assert mock_game_result.winner_id == sample_players[1].id
    assert mock_game_result.reroll_available is False
    assert mock_game_result.reroll_initiator_id == initiator_id

    # Verify commit was called
    mock_db_session.commit.assert_called_once()

    # Verify returned values
    assert old_winner_result == old_winner
    assert new_winner_result == sample_players[1]
    assert awarded_achievements == []


@pytest.mark.unit
def test_execute_reroll_allows_same_winner(mock_db_session, sample_players):
    """Test execute_reroll allows the same person to win again (double reward)."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 2
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute - same player wins again
    current_date = date(2024, 4, 10)

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins'), \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора победителя - тот же игрок
        mock_selection_result = MagicMock()
        mock_selection_result.winner = old_winner
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        old_winner_result, new_winner_result, selection_result, awarded_achievements, coin_swap = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, current_date
        )

    # Verify add_coins was called even for the same winner (double reward)
    mock_add.assert_called_once_with(
        mock_db_session, game_id, old_winner.id, COINS_PER_WIN, year, "pidor_win_reroll", auto_commit=False
    )

    # Verify both returned winners are the same
    assert old_winner_result == old_winner
    assert new_winner_result == old_winner


@pytest.mark.unit
def test_execute_reroll_raises_error_when_no_players(mock_db_session):
    """Test execute_reroll raises ValueError when players list is empty."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 2
    players = []

    # Execute and verify
    current_date = date(2024, 4, 10)
    with pytest.raises(ValueError, match="Players list cannot be empty"):
        execute_reroll(mock_db_session, game_id, year, day, initiator_id, players, current_date)


@pytest.mark.unit
def test_execute_reroll_raises_error_when_game_result_not_found(mock_db_session, sample_players):
    """Test execute_reroll raises ValueError when GameResult doesn't exist."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 2

    # Mock no GameResult found
    mock_result = MagicMock()
    mock_result.first.return_value = None
    mock_db_session.exec.return_value = mock_result

    # Execute and verify
    current_date = date(2024, 4, 10)
    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config:
        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_get_config.return_value = mock_config

        with pytest.raises(ValueError, match="GameResult not found"):
            execute_reroll(mock_db_session, game_id, year, day, initiator_id, sample_players, current_date)


@pytest.mark.unit
def test_execute_reroll_raises_error_when_old_winner_not_found(mock_db_session, sample_players):
    """Test execute_reroll raises ValueError when old winner doesn't exist."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 2
    old_winner_id = 999  # Non-existent user

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            # Old winner not found
            mock_result.first.return_value = None

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute and verify
    current_date = date(2024, 4, 10)
    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config:
        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_get_config.return_value = mock_config

        with pytest.raises(ValueError, match="Old winner with id .* not found"):
            execute_reroll(mock_db_session, game_id, year, day, initiator_id, sample_players, current_date)


def _expired_reroll_session_factory(game_result):
    session = MagicMock()
    session.__enter__ = MagicMock(return_value=session)
    session.__exit__ = MagicMock(return_value=False)
    session.exec.return_value.first.return_value = game_result
    return lambda: session


@pytest.mark.asyncio
async def test_reroll_timeout_removes_expired_buttons():
    """Timer redraws the keyboard; with all buttons expired it is removed."""
    from bot.handlers.game.commands import current_datetime
    from bot.handlers.game.config import ChatConfig

    mock_bot = MagicMock()
    mock_bot.edit_message_reply_markup = AsyncMock()
    chat_id = 123456
    message_id = 789
    game_result = GameResult(game_id=1, winner_id=2, year=2026, day=10, reroll_available=True)
    sent_at = current_datetime() - timedelta(minutes=_default_constants.reroll_timeout_minutes + 1)
    config = ChatConfig(chat_id=chat_id, constants=GameConstants())

    with patch('bot.handlers.game.config.get_config', return_value=config):
        await refresh_result_keyboard_after(
            mock_bot, chat_id, message_id, 1, 2026, 10, sent_at, 0,
            session_factory=_expired_reroll_session_factory(game_result),
        )

    mock_bot.edit_message_reply_markup.assert_called_once_with(
        chat_id=chat_id,
        message_id=message_id,
        reply_markup=None
    )


@pytest.mark.asyncio
async def test_reroll_timeout_handles_exception():
    """Timer swallows Telegram errors (message deleted, etc.)."""
    from bot.handlers.game.commands import current_datetime
    from bot.handlers.game.config import ChatConfig

    mock_bot = MagicMock()
    mock_bot.edit_message_reply_markup = AsyncMock(side_effect=Exception("Message deleted"))
    game_result = GameResult(game_id=1, winner_id=2, year=2026, day=10, reroll_available=True)
    sent_at = current_datetime() - timedelta(hours=1)
    config = ChatConfig(chat_id=123456, constants=GameConstants())

    # Execute - should not raise exception
    with patch('bot.handlers.game.config.get_config', return_value=config):
        await refresh_result_keyboard_after(
            mock_bot, 123456, 789, 1, 2026, 10, sent_at, 0,
            session_factory=_expired_reroll_session_factory(game_result),
        )

    mock_bot.edit_message_reply_markup.assert_called_once()


@pytest.mark.unit
def test_execute_reroll_preserves_old_winner_coins(mock_db_session, sample_players):
    """Test execute_reroll does NOT remove coins from old winner."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 3
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute
    current_date = date(2024, 4, 10)

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins') as mock_spend, \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора победителя
        mock_selection_result = MagicMock()
        mock_selection_result.winner = sample_players[1]
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        _, _, _, _, _ = execute_reroll(mock_db_session, game_id, year, day, initiator_id, sample_players, current_date)

    # Verify spend_coins was called ONLY for initiator, NOT for old winner
    assert mock_spend.call_count == 1
    mock_spend.assert_called_with(
        mock_db_session, game_id, initiator_id, REROLL_PRICE, year, "reroll", auto_commit=False
    )

    # Verify add_coins was called ONLY for new winner
    assert mock_add.call_count == 1
    mock_add.assert_called_with(
        mock_db_session, game_id, sample_players[1].id, COINS_PER_WIN, year, "pidor_win_reroll", auto_commit=False
    )


@pytest.mark.unit
def test_execute_reroll_with_immunity_protection(mock_db_session, sample_players):
    """Test execute_reroll respects immunity - protected player is not selected."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 2
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Protected player (будет выбран первым, но защищён)
    protected_player = sample_players[1]
    protected_player.id = 2

    # Final winner (будет выбран после перевыбора)
    final_winner = sample_players[2]
    final_winner.id = 3

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute
    current_date = date(2024, 4, 10)

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins') as mock_spend, \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора: защита сработала, перевыбран другой игрок
        # immunity_buyer_id=None — старое поведение (обратная совместимость)
        mock_selection_result = MagicMock()
        mock_selection_result.winner = final_winner
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = True  # Защита сработала!
        mock_selection_result.protected_player = protected_player
        mock_selection_result.immunity_buyer_id = None
        mock_select.return_value = mock_selection_result

        mock_config.constants.immunity_buyer_reward = 30

        old_winner_result, new_winner_result, selection_result, awarded_achievements, coin_swap = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, current_date
        )

    # Verify selection was called with correct parameters
    mock_select.assert_called_once_with(
        mock_db_session, game_id, sample_players, current_date, True
    )

    # Verify coins were added to protected player (immunity reward)
    assert mock_add.call_count == 2
    # First call - immunity reward for protected player
    mock_add.assert_any_call(
        mock_db_session, game_id, protected_player.id, COINS_PER_WIN, year, "immunity_save_reroll", auto_commit=False
    )
    # Second call - win reward for final winner
    mock_add.assert_any_call(
        mock_db_session, game_id, final_winner.id, COINS_PER_WIN, year, "pidor_win_reroll", auto_commit=False
    )

    # Verify GameResult was updated with final winner
    assert mock_game_result.winner_id == final_winner.id

    # Verify returned values
    assert old_winner_result == old_winner
    assert new_winner_result == final_winner


@pytest.mark.unit
def test_execute_reroll_with_double_chance(mock_db_session, sample_players):
    """Test execute_reroll respects double chance - player appears twice in pool."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 3
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Winner with double chance
    double_chance_winner = sample_players[1]
    double_chance_winner.id = 2

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute
    current_date = date(2024, 4, 10)

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins') as mock_spend, \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора: победитель с двойным шансом
        mock_selection_result = MagicMock()
        mock_selection_result.winner = double_chance_winner
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.had_double_chance = True  # Двойной шанс сработал!
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        old_winner_result, new_winner_result, selection_result, awarded_achievements, coin_swap = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, current_date
        )

    # Verify selection was called (it handles double chance internally)
    mock_select.assert_called_once_with(
        mock_db_session, game_id, sample_players, current_date, True
    )

    # Verify coins were added to winner
    assert mock_add.call_count == 1
    mock_add.assert_called_with(
        mock_db_session, game_id, double_chance_winner.id, COINS_PER_WIN, year, "pidor_win_reroll", auto_commit=False
    )

    # Verify GameResult was updated
    assert mock_game_result.winner_id == double_chance_winner.id

    # Verify returned values
    assert old_winner_result == old_winner
    assert new_winner_result == double_chance_winner

    # Verify selection_result contains correct double_chance flag
    assert selection_result.had_double_chance is True
    assert selection_result.winner == double_chance_winner


@pytest.mark.unit
def test_execute_reroll_when_all_protected(mock_db_session, sample_players):
    """Test execute_reroll when all players are protected - selects random player."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 3
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Random winner (будет выбран случайно, т.к. все защищены)
    random_winner = sample_players[1]

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute
    current_date = date(2024, 4, 10)

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins') as mock_spend, \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select, \
         patch('random.choice', return_value=random_winner) as mock_random:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора: все защищены
        mock_selection_result = MagicMock()
        mock_selection_result.winner = None  # Нет победителя
        mock_selection_result.all_protected = True  # Все защищены!
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        old_winner_result, new_winner_result, selection_result, awarded_achievements, coin_swap = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, current_date
        )

    # Verify selection was called
    mock_select.assert_called_once_with(
        mock_db_session, game_id, sample_players, current_date, True
    )

    # Verify random.choice was called as fallback
    mock_random.assert_called_once_with(sample_players)

    # Verify coins were added to random winner
    assert mock_add.call_count == 1
    mock_add.assert_called_with(
        mock_db_session, game_id, random_winner.id, COINS_PER_WIN, year, "pidor_win_reroll", auto_commit=False
    )

    # Verify GameResult was updated with random winner
    assert mock_game_result.winner_id == random_winner.id

    # Verify returned values
    assert old_winner_result == old_winner
    assert new_winner_result == random_winner


@pytest.mark.unit
def test_reroll_returns_correct_selection_result(mock_db_session, sample_players):
    """Test execute_reroll returns SelectionResult that matches the actual winner."""
    # Setup
    game_id = 1
    year = 2024
    day = 100
    initiator_id = 3
    old_winner_id = 1

    # Mock GameResult
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner_id

    # Mock old winner
    old_winner = sample_players[0]
    old_winner.id = old_winner_id

    # Winner with double chance
    double_chance_winner = sample_players[1]
    double_chance_winner.id = 2

    # Mock database queries
    def exec_side_effect(stmt):
        mock_result = MagicMock()
        if not hasattr(exec_side_effect, 'call_count'):
            exec_side_effect.call_count = 0
        exec_side_effect.call_count += 1

        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = old_winner

        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    # Execute
    current_date = date(2024, 4, 10)

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins'), \
         patch('bot.handlers.game.reroll_service.add_coins'), \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:

        # Мокаем конфигурацию
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        # Мокаем результат выбора: победитель с двойным шансом
        mock_selection_result = MagicMock()
        mock_selection_result.winner = double_chance_winner
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.had_double_chance = True  # Двойной шанс сработал!
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        old_winner_result, new_winner_result, selection_result, awarded_achievements, coin_swap = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, current_date
        )

    # Verify selection_result matches the actual winner
    assert selection_result.winner == new_winner_result, \
        "SelectionResult.winner should match new_winner"
    assert selection_result.winner == double_chance_winner, \
        "SelectionResult.winner should be the double_chance_winner"

    # Verify selection_result.had_double_chance corresponds to the actual winner
    assert selection_result.had_double_chance is True, \
        "SelectionResult.had_double_chance should be True for double_chance_winner"

    # Verify selection_result.had_immunity is correct
    assert selection_result.had_immunity is False, \
        "SelectionResult.had_immunity should be False when no immunity triggered"

    # Verify selection_result.all_protected is correct
    assert selection_result.all_protected is False, \
        "SelectionResult.all_protected should be False when winner was selected"

    # Verify selection_result.protected_player is None when no immunity
    assert selection_result.protected_player is None, \
        "SelectionResult.protected_player should be None when no immunity triggered"


@pytest.mark.unit
def test_execute_reroll_awards_achievements_to_new_winner_before_commit(mock_db_session, sample_players):
    """Achievements are checked for the new winner before commit and returned as 4th element."""
    game_id, year, day, initiator_id = 1, 2024, 100, 3

    mock_game_result = MagicMock()
    mock_game_result.winner_id = sample_players[0].id
    old_winner = sample_players[0]

    results = iter([mock_game_result, old_winner])

    def exec_side_effect(stmt):
        mock_result = MagicMock()
        mock_result.first.return_value = next(results)
        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    calls = []
    mock_db_session.commit.side_effect = lambda: calls.append("commit")
    achievements = [MagicMock(name="first_blood")]

    def award(*args, **kwargs):
        # winner_id must already be updated when achievements are checked
        assert mock_game_result.winner_id == sample_players[1].id
        calls.append("achievements")
        return achievements

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', side_effect=award) as mock_check_ach, \
         patch('bot.handlers.game.reroll_service.spend_coins'), \
         patch('bot.handlers.game.reroll_service.add_coins'), \
         patch('bot.handlers.game.prediction_service.process_predictions_for_reroll', return_value=[]), \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_get_config.return_value = mock_config

        mock_selection_result = MagicMock()
        mock_selection_result.winner = sample_players[1]
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        result = execute_reroll(
            mock_db_session, game_id, year, day, initiator_id, sample_players, date(2024, 4, 10)
        )

    mock_check_ach.assert_called_once_with(mock_db_session, game_id, sample_players[1].id, year, day)
    assert calls == ["achievements", "commit"]
    assert len(result) == 5
    assert result[3] is achievements


@pytest.mark.unit
def test_execute_reroll_does_not_resolve_duels(mock_db_session, sample_players):
    """Reroll must not replay duels of the day."""
    mock_game_result = MagicMock()
    mock_game_result.winner_id = sample_players[0].id

    def exec_side_effect(stmt):
        mock_result = MagicMock()
        exec_side_effect.call_count = getattr(exec_side_effect, 'call_count', 0) + 1
        if exec_side_effect.call_count == 1:
            mock_result.first.return_value = mock_game_result
        elif exec_side_effect.call_count == 2:
            mock_result.first.return_value = sample_players[0]
        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]), \
         patch('bot.handlers.game.reroll_service.spend_coins'), \
         patch('bot.handlers.game.reroll_service.add_coins'), \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select, \
         patch('bot.handlers.game.duel_service.resolve_duels_for_day') as mock_resolve:
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_config.constants.duel_enabled = True
        mock_get_config.return_value = mock_config

        mock_selection_result = MagicMock()
        mock_selection_result.winner = sample_players[1]
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        execute_reroll(mock_db_session, 1, 2024, 100, 3, sample_players, date(2024, 4, 10))

    mock_resolve.assert_not_called()


# --- Self-pidor in reroll (new winner == initiator) ---

SELF_PIDOR_MULTIPLIER = _default_constants.self_pidor_multiplier


@pytest.mark.unit
@pytest.mark.parametrize(
    ("new_winner_id", "initiator_id", "multiplier", "expected"),
    [
        (2, 3, 2, (10, False)),
        (2, 2, 2, (20, True)),
        (2, 2, 3, (30, True)),
    ],
)
def test_reroll_winner_reward(new_winner_id, initiator_id, multiplier, expected):
    from bot.handlers.game.reroll_service import reroll_winner_reward

    constants = GameConstants(coins_per_win=10, self_pidor_multiplier=multiplier)
    assert reroll_winner_reward(constants, new_winner_id, initiator_id) == expected


def _run_execute_reroll(mock_db_session, sample_players, old_winner, new_winner, initiator_id,
                        coin_swap_enabled=False, swap_result=None, compute_side_effect=None):
    mock_game_result = MagicMock()
    mock_game_result.winner_id = old_winner.id
    results = iter([mock_game_result, old_winner])

    def exec_side_effect(stmt):
        mock_result = MagicMock()
        mock_result.first.return_value = next(results)
        return mock_result

    mock_db_session.exec.side_effect = exec_side_effect

    with patch('bot.handlers.game.reroll_service.get_config_by_game_id') as mock_get_config, \
         patch('bot.handlers.game.reroll_service.check_and_award_achievements', return_value=[]), \
         patch('bot.handlers.game.reroll_service.spend_coins') as mock_spend, \
         patch('bot.handlers.game.reroll_service.add_coins') as mock_add, \
         patch('bot.handlers.game.reroll_service.compute_redistribution_swap',
               return_value=swap_result, side_effect=compute_side_effect) as mock_compute, \
         patch('bot.handlers.game.prediction_service.process_predictions_for_reroll', return_value=[]), \
         patch('bot.handlers.game.selection_service.select_winner_with_effects') as mock_select:
        mock_config = MagicMock()
        mock_config.constants.reroll_enabled = True
        mock_config.constants.reroll_price = REROLL_PRICE
        mock_config.constants.coins_per_win = COINS_PER_WIN
        mock_config.constants.self_pidor_multiplier = SELF_PIDOR_MULTIPLIER
        mock_config.constants.coin_swap_enabled = coin_swap_enabled
        mock_get_config.return_value = mock_config

        mock_selection_result = MagicMock()
        mock_selection_result.winner = new_winner
        mock_selection_result.all_protected = False
        mock_selection_result.had_immunity = False
        mock_selection_result.protected_player = None
        mock_select.return_value = mock_selection_result

        result = execute_reroll(
            mock_db_session, 1, 2024, 100, initiator_id, sample_players, date(2024, 4, 10)
        )
    return result, mock_add, mock_spend, mock_compute


@pytest.mark.unit
def test_execute_reroll_self_pidor_gets_multiplied_reward(mock_db_session, sample_players):
    initiator = sample_players[1]
    result, mock_add, _, mock_compute = _run_execute_reroll(
        mock_db_session, sample_players, sample_players[0], initiator, initiator.id
    )

    mock_add.assert_called_once_with(
        mock_db_session, 1, initiator.id, COINS_PER_WIN * SELF_PIDOR_MULTIPLIER, 2024,
        "self_pidor_win_reroll", auto_commit=False
    )
    mock_compute.assert_not_called()
    assert result[4] is None


@pytest.mark.unit
def test_execute_reroll_regular_winner_gets_base_reward(mock_db_session, sample_players):
    result, mock_add, _, mock_compute = _run_execute_reroll(
        mock_db_session, sample_players, sample_players[0], sample_players[1], sample_players[2].id,
        coin_swap_enabled=True,
    )

    mock_add.assert_called_once_with(
        mock_db_session, 1, sample_players[1].id, COINS_PER_WIN, 2024, "pidor_win_reroll", auto_commit=False
    )
    # coin swap only applies to self-pidor
    mock_compute.assert_not_called()
    assert result[4] is None


@pytest.mark.unit
def test_execute_reroll_old_winner_initiator_and_new_winner_same(mock_db_session, sample_players):
    """Old winner rerolls and wins again: the general self-pidor rule applies."""
    player = sample_players[0]
    _, mock_add, mock_spend, _ = _run_execute_reroll(
        mock_db_session, sample_players, player, player, player.id
    )

    mock_spend.assert_called_once_with(
        mock_db_session, 1, player.id, REROLL_PRICE, 2024, "reroll", auto_commit=False
    )
    mock_add.assert_called_once_with(
        mock_db_session, 1, player.id, COINS_PER_WIN * SELF_PIDOR_MULTIPLIER, 2024,
        "self_pidor_win_reroll", auto_commit=False
    )


@pytest.mark.unit
def test_execute_reroll_self_pidor_coin_swap(mock_db_session, sample_players):
    import bot.handlers.game.reroll_service as reroll_service

    initiator = sample_players[1]
    rich = sample_players[2]
    swap = (rich, 5, 100, 95)
    seen = {}

    def compute(db_session, game_id, year, winner, players, include_deposits=False):
        # Patched mocks are live here: record what was charged/awarded before the swap
        seen['spent'] = [c.args[5] for c in reroll_service.spend_coins.call_args_list]
        seen['added'] = [c.args[5] for c in reroll_service.add_coins.call_args_list]
        assert include_deposits is True
        assert winner is initiator
        return swap

    result, mock_add, mock_spend, mock_compute = _run_execute_reroll(
        mock_db_session, sample_players, sample_players[0], initiator, initiator.id,
        coin_swap_enabled=True, compute_side_effect=compute,
    )

    mock_compute.assert_called_once()
    # balances: after the reroll price, before any reroll reward
    assert seen == {'spent': ["reroll"], 'added': []}
    assert result[4] == swap

    mock_add.assert_any_call(mock_db_session, 1, initiator.id, 95, 2024, "coin_swap_receive", auto_commit=False)
    mock_spend.assert_any_call(mock_db_session, 1, rich.id, 95, 2024, "coin_swap_give", auto_commit=False)
    mock_add.assert_any_call(
        mock_db_session, 1, initiator.id, COINS_PER_WIN * SELF_PIDOR_MULTIPLIER, 2024,
        "self_pidor_win_reroll", auto_commit=False
    )


@pytest.mark.unit
def test_execute_reroll_self_pidor_no_swap_when_not_eligible(mock_db_session, sample_players):
    initiator = sample_players[1]
    result, mock_add, mock_spend, mock_compute = _run_execute_reroll(
        mock_db_session, sample_players, sample_players[0], initiator, initiator.id,
        coin_swap_enabled=True, swap_result=None,
    )

    mock_compute.assert_called_once()
    assert result[4] is None
    assert [c.args[5] for c in mock_add.call_args_list] == ["self_pidor_win_reroll"]
    assert [c.args[5] for c in mock_spend.call_args_list] == ["reroll"]
