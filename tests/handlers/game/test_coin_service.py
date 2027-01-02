"""Tests for coin service functionality."""
import pytest
from unittest.mock import MagicMock, Mock, patch
from datetime import datetime

from sqlmodel import Session, SQLModel, create_engine

from bot.handlers.game.coin_service import (
    add_coins,
    get_balance,
    get_leaderboard,
    compute_redistribution_swap,
)
from bot.app.models import Game, GamePlayer, PidorCoinTransaction, TGUser


def _make_player(player_id: int) -> MagicMock:
    p = MagicMock(spec=TGUser)
    p.id = player_id
    return p


@pytest.mark.unit
def test_add_coins_creates_transaction(mock_db_session):
    """Test add_coins creates a new transaction record."""
    # Setup
    game_id = 1
    user_id = 1
    amount = 1
    year = 2024
    reason = "pidor_win"

    # Mock the transaction creation
    mock_transaction = MagicMock()
    mock_db_session.add = MagicMock()
    mock_db_session.refresh = MagicMock()

    # Execute
    result = add_coins(mock_db_session, game_id, user_id, amount, year, reason)

    # Verify transaction was created with correct parameters
    mock_db_session.add.assert_called_once()
    added_transaction = mock_db_session.add.call_args[0][0]

    assert isinstance(added_transaction, PidorCoinTransaction)
    assert added_transaction.game_id == game_id
    assert added_transaction.user_id == user_id
    assert added_transaction.amount == amount
    assert added_transaction.year == year
    assert added_transaction.reason == reason
    assert added_transaction.created_at is not None

    # Verify commit and refresh were called
    mock_db_session.commit.assert_called_once()
    mock_db_session.refresh.assert_called_once_with(added_transaction)

    # Verify the function returns the transaction
    assert result == added_transaction


@pytest.mark.unit
def test_add_coins_saves_year_and_reason(mock_db_session):
    """Test add_coins correctly saves year and reason parameters."""
    # Setup
    game_id = 1
    user_id = 1
    amount = 1
    year = 2023
    reason = "bonus"

    # Execute
    result = add_coins(mock_db_session, game_id, user_id, amount, year, reason)

    # Verify transaction has correct year and reason
    mock_db_session.add.assert_called_once()
    added_transaction = mock_db_session.add.call_args[0][0]

    assert added_transaction.year == year
    assert added_transaction.reason == reason


@pytest.mark.unit
def test_get_balance_sums_all_transactions(mock_db_session):
    """Test get_balance returns sum of all transactions for user."""
    # Setup
    game_id = 1
    user_id = 1
    expected_balance = 7  # 1 + 3 + 3 = 7

    # Mock exec result - func.sum() возвращает скалярное значение, а не кортеж
    mock_result = MagicMock()
    mock_result.first.return_value = expected_balance

    mock_db_session.exec.return_value = mock_result

    # Execute
    result = get_balance(mock_db_session, game_id, user_id)

    # Verify exec was called
    mock_db_session.exec.assert_called_once()

    # Verify correct balance is returned
    assert result == expected_balance


@pytest.mark.unit
def test_get_balance_zero_when_no_transactions(mock_db_session):
    """Test get_balance returns 0 when user has no transactions."""
    # Setup
    game_id = 1
    user_id = 1

    # Mock exec returning None (no transactions)
    mock_result = MagicMock()
    mock_result.first.return_value = None

    mock_db_session.exec.return_value = mock_result

    # Execute
    result = get_balance(mock_db_session, game_id, user_id)

    # Verify 0 is returned for no transactions
    assert result == 0


@pytest.mark.unit
def test_get_balance_zero_when_none_sum(mock_db_session):
    """Test get_balance returns 0 when sum is None."""
    # Setup
    game_id = 1
    user_id = 1

    # Mock exec returning None (func.sum() возвращает None при отсутствии данных)
    mock_result = MagicMock()
    mock_result.first.return_value = None

    mock_db_session.exec.return_value = mock_result

    # Execute
    result = get_balance(mock_db_session, game_id, user_id)

    # Verify 0 is returned for None sum
    assert result == 0


@pytest.mark.unit
def test_get_leaderboard_returns_top_users(mock_db_session, sample_players):
    """Test get_leaderboard returns top users by total coins."""
    # Setup
    game_id = 1
    limit = 3

    # Mock exec result with user balances
    mock_result = MagicMock()
    mock_result.all.return_value = [
        (sample_players[0], 15),  # Player 1 with 15 coins
        (sample_players[1], 10),  # Player 2 with 10 coins
        (sample_players[2], 5)    # Player 3 with 5 coins
    ]

    mock_db_session.exec.return_value = mock_result

    # Execute
    result = get_leaderboard(mock_db_session, game_id, limit)

    # Verify exec was called
    mock_db_session.exec.assert_called_once()

    # Verify correct leaderboard is returned
    assert len(result) == 3
    assert result[0] == (sample_players[0], 15)
    assert result[1] == (sample_players[1], 10)
    assert result[2] == (sample_players[2], 5)


@pytest.mark.unit
def test_get_leaderboard_empty_when_no_transactions(mock_db_session):
    """Test get_leaderboard returns empty list when no transactions."""
    # Setup
    game_id = 1
    limit = 10

    # Mock exec returning empty result
    mock_result = MagicMock()
    mock_result.all.return_value = []

    mock_db_session.exec.return_value = mock_result

    # Execute
    result = get_leaderboard(mock_db_session, game_id, limit)

    # Verify empty list is returned
    assert result == []


@pytest.mark.unit
def test_add_coins_negative_amount_raises_error(mock_db_session):
    """Test add_coins raises ValueError for negative amounts."""
    # Setup
    game_id = 1
    user_id = 1
    amount = -2  # Negative amount should raise error
    year = 2024
    reason = "penalty"

    # Execute and verify ValueError is raised
    with pytest.raises(ValueError, match="Amount must be positive"):
        add_coins(mock_db_session, game_id, user_id, amount, year, reason)

    # Verify no transaction was created
    mock_db_session.add.assert_not_called()
    mock_db_session.commit.assert_not_called()


@pytest.mark.unit
def test_get_balance_handles_negative_transactions(mock_db_session):
    """Test get_balance correctly handles negative transactions."""
    # Setup
    game_id = 1
    user_id = 1
    expected_balance = 3  # 10 + (-5) + (-2) = 3

    # Mock exec returning balance after deductions
    mock_result = MagicMock()
    mock_result.first.return_value = expected_balance

    mock_db_session.exec.return_value = mock_result

    # Execute
    result = get_balance(mock_db_session, game_id, user_id)

    # Verify correct balance is returned after deductions
    assert result == expected_balance


# ---- compute_redistribution_swap ----

@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_balance", return_value=100)
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_compute_redistribution_swap_basic(mock_leaderboard, mock_balance, mock_db_session):
    """Winner is the poorest of 11 players — swaps with richest."""
    players = [_make_player(i) for i in range(1, 12)]  # 11 players
    winner = players[-1]  # poorest

    # leaderboard descending: richest first, winner last (post-win balance = 22)
    board = [(players[i], 100 - i * 5) for i in range(10)] + [(winner, 22)]
    mock_leaderboard.return_value = board

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)

    assert result is not None
    rich_user, winner_final, rich_coins, delta = result
    assert rich_user.id == players[0].id   # richest = player 1
    assert winner_final == 22
    assert rich_coins == 100
    assert delta == 78  # 100 - 22


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_compute_redistribution_swap_too_few_players(mock_leaderboard, mock_db_session):
    """Returns None when active_players <= 10."""
    players = [_make_player(i) for i in range(1, 11)]  # exactly 10 players
    winner = players[-1]

    board = [(players[i], 50 - i * 4) for i in range(9)] + [(winner, 1)]
    mock_leaderboard.return_value = board

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)
    assert result is None


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_compute_redistribution_swap_winner_not_in_bottom(mock_leaderboard, mock_db_session):
    """Returns None when winner is not in bottom-N."""
    players = [_make_player(i) for i in range(1, 12)]
    winner = players[0]  # richest player

    board = [(winner, 200)] + [(players[i], 100 - i * 8) for i in range(1, 11)]
    mock_leaderboard.return_value = board

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)
    assert result is None


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_compute_redistribution_swap_delta_zero(mock_leaderboard, mock_db_session):
    """Returns None when winner_final >= rich_coins (delta <= 0)."""
    players = [_make_player(i) for i in range(1, 12)]
    winner = players[-1]

    # winner has same coins as richest
    board = [(players[i], 50) for i in range(10)] + [(winner, 50)]
    mock_leaderboard.return_value = board

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)
    assert result is None


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_balance", return_value=100)
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_compute_redistribution_swap_zero_coins_player(mock_leaderboard, mock_balance, mock_db_session):
    """Player with 0 coins (not in leaderboard) is added to board correctly."""
    players = [_make_player(i) for i in range(1, 12)]
    winner = players[-1]  # not in leaderboard → 0 coins

    # leaderboard only has first 10 players, winner missing
    board = [(players[i], 100 - i * 5) for i in range(10)]
    mock_leaderboard.return_value = board

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)

    assert result is not None
    rich_user, winner_final, rich_coins, delta = result
    assert winner_final == 0
    assert rich_user.id == players[0].id
    assert delta == 100  # 100 - 0


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_balance", return_value=190)
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_compute_redistribution_swap_correct_index_mapping(mock_leaderboard, mock_balance, mock_db_session):
    """2nd-to-last maps to 2nd richest (swap_size=2 with 20 players)."""
    players = [_make_player(i) for i in range(1, 21)]  # 20 players → swap_size=2
    winner = players[-2]  # 2nd poorest

    board = sorted(
        [(players[i], (20 - i) * 10) for i in range(20)],
        key=lambda x: x[1], reverse=True
    )
    mock_leaderboard.return_value = board

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)

    assert result is not None
    rich_user, _, _, _ = result
    # 2nd-to-last (winner_idx=1 in bottom ascending) → maps to board[1] = 2nd richest
    assert rich_user.id == players[1].id


# ---- compute_redistribution_swap with deposits ----

@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_balance", return_value=50)
@patch("bot.handlers.game.coin_service.get_open_deposit_amounts")
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_swap_counts_deposits_and_caps_delta_by_rich_wallet(
    mock_leaderboard, mock_deposits, mock_balance, mock_db_session
):
    """Тело вклада считается в балансе, но своп двигает только кошелёк богатого."""
    players = [_make_player(i) for i in range(1, 12)]
    winner = players[-1]
    board = [(players[i], 100 - i * 5) for i in range(10)] + [(winner, 22)]
    mock_leaderboard.return_value = board
    mock_deposits.return_value = {players[0].id: 20}

    result = compute_redistribution_swap(
        mock_db_session, 1, winner, players, include_deposits=True
    )

    rich_user, winner_final, rich_coins, delta = result
    assert rich_user.id == players[0].id
    assert (winner_final, rich_coins) == (22, 120)     # 100 по транзакциям + 20 на вкладе
    assert delta == 50                                 # не больше кошелька (get_balance = 50)


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_balance", return_value=100)
@patch("bot.handlers.game.coin_service.get_open_deposit_amounts")
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_swap_ignores_deposits_when_disabled(
    mock_leaderboard, mock_deposits, mock_balance, mock_db_session
):
    players = [_make_player(i) for i in range(1, 12)]
    winner = players[-1]
    mock_leaderboard.return_value = [(players[i], 100 - i * 5) for i in range(10)] + [(winner, 22)]
    mock_deposits.return_value = {players[0].id: 20}

    result = compute_redistribution_swap(mock_db_session, 1, winner, players)

    mock_deposits.assert_not_called()
    assert result[2:] == (100, 78)


@pytest.mark.unit
@patch("bot.handlers.game.coin_service.get_balance", return_value=0)
@patch("bot.handlers.game.coin_service.get_open_deposit_amounts")
@patch("bot.handlers.game.coin_service.get_leaderboard")
def test_swap_skipped_when_rich_wallet_is_empty(
    mock_leaderboard, mock_deposits, mock_balance, mock_db_session
):
    players = [_make_player(i) for i in range(1, 12)]
    winner = players[-1]
    mock_leaderboard.return_value = [(players[i], 100 - i * 5) for i in range(10)] + [(winner, 22)]
    mock_deposits.return_value = {players[0].id: 100}

    assert compute_redistribution_swap(
        mock_db_session, 1, winner, players, include_deposits=True
    ) is None


# ---- баланс за всё время на SQLite ----

@pytest.fixture
def sqlite_game():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=-1001)
        session.add(game)
        session.commit()
        session.refresh(game)
        yield session, game


def _add_player(session, game, index, coins_by_year, is_active=True):
    player = TGUser(tg_id=7000 + index, username=f"p{index}", first_name=f"P{index}")
    session.add(player)
    session.commit()
    session.refresh(player)
    session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=is_active))
    for year, amount in coins_by_year.items():
        session.add(PidorCoinTransaction(
            game_id=game.id, user_id=player.id, amount=amount, year=year, reason="seed",
        ))
    session.commit()
    return player


@pytest.mark.unit
def test_leaderboard_sums_coins_from_different_years(sqlite_game):
    session, game = sqlite_game
    veteran = _add_player(session, game, 1, {2025: 70, 2026: 50})
    newcomer = _add_player(session, game, 2, {2026: 100})

    board = [(user.id, coins) for user, coins in get_leaderboard(session, game.id)]

    assert board == [(veteran.id, 120), (newcomer.id, 100)]


@pytest.mark.unit
def test_swap_picks_rich_by_previous_years_savings(sqlite_game):
    session, game = sqlite_game
    saver = _add_player(session, game, 1, {2025: 500})
    current_leader = _add_player(session, game, 2, {2026: 100})
    others = [_add_player(session, game, i, {2026: 40 + i}) for i in range(3, 11)]
    winner = _add_player(session, game, 11, {2026: 5})
    players = [saver, current_leader, *others, winner]

    rich_user, before, rich_coins, delta = compute_redistribution_swap(session, game.id, winner, players)

    assert (rich_user.id, before, rich_coins, delta) == (saver.id, 5, 500, 495)


@pytest.mark.unit
def test_swap_uses_real_balance_of_poor_player_behind_many_inactive_players(sqlite_game):
    """Ушедшие богачи не должны вытеснять активного бедняка из выборки."""
    session, game = sqlite_game
    for i in range(100, 125):
        _add_player(session, game, i, {2025: 1000}, is_active=False)
    rich = _add_player(session, game, 1, {2025: 500})
    others = [_add_player(session, game, i, {2026: 100 + i}) for i in range(2, 11)]
    winner = _add_player(session, game, 11, {2026: 7})
    players = [rich, *others, winner]

    rich_user, before, rich_coins, delta = compute_redistribution_swap(session, game.id, winner, players)

    assert (rich_user.id, before, rich_coins, delta) == (rich.id, 7, 500, 493)
