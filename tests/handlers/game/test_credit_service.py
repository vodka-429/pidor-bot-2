"""Tests for coin credits: limits, money conservation, settlement, restrictions."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import func
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    ChatBank,
    CoinCredit,
    CoinDeposit,
    CoinDuel,
    Game,
    GamePlayer,
    PidorCoinTransaction,
    TGUser,
)
from bot.handlers.game.coin_service import (
    compute_redistribution_swap,
    get_balance,
    get_leaderboard,
    get_leaderboard_with_deposits,
    get_open_credit_debts,
)
from bot.handlers.game.config import ChatConfig, GameConstants, get_config
from bot.handlers.game.credit_service import (
    EVENT_GRACE,
    EVENT_OVERDUE,
    EVENT_PARTIAL,
    EVENT_REMINDER,
    EVENT_REPAID,
    calc_credit_interest,
    calc_penalty,
    extend_credit,
    format_credits_block,
    get_action_block,
    get_credit_block,
    get_credit_options,
    get_debt_left,
    get_earned_30d,
    get_issued_total,
    get_open_credit,
    get_unmarked_debtor_ids,
    open_credit,
    repay_credit,
    settle_credits,
)
from bot.handlers.game.deposit_service import open_deposit
from bot.handlers.game.duel_service import create_duel, get_duel_targets, get_duel_wealths
from bot.handlers.game.economy_pilot_service import execute_coin_rain
from bot.handlers.game.membership_service import deactivate_player, reactivate_player
from bot.handlers.game.reroll_service import execute_reroll
from bot.handlers.game.roulette_service import open_table, place_bet
from bot.handlers.game.shop_service import process_purchase
from bot.handlers.game.toast_service import execute_toast
from bot.handlers.game.transfer_service import can_transfer, execute_transfer

YEAR = 2026
TODAY = date(2026, 6, 15)
# Кошельки игроков (причина "pidor_win" - это заработок для лимита)
SEED = [100, 300, 100, 50, 20]
BANK_START = 500


@pytest.fixture
def credit_session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=-1001)
        session.add(game)
        session.commit()
        session.refresh(game)

        players = []
        for index, amount in enumerate(SEED):
            player = TGUser(tg_id=4000 + index, username=f"player{index}", first_name=f"Player {index}")
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
            session.add(PidorCoinTransaction(
                game_id=game.id, user_id=player.id, amount=amount, year=YEAR, reason="pidor_win",
            ))
            players.append(player)
        session.add(ChatBank(game_id=game.id, balance=BANK_START))
        session.commit()
        yield session, game, players


@pytest.fixture
def env():
    """Все фичи включены, ставка 21%, без запросов к ЦБ."""
    config = ChatConfig(
        chat_id=-1001,
        constants=GameConstants(
            credit_enabled=True, credit_terms=[1, 7, 14], deposit_enabled=True, duel_enabled=True,
            roulette_enabled=True, coin_rain_enabled=True,
        ),
    )
    modules = (
        "credit_service", "deposit_service", "duel_service", "transfer_service", "toast_service",
        "economy_pilot_service", "roulette_service", "reroll_service",
    )
    patches = [
        patch(f"bot.handlers.game.{module}.get_config_by_game_id", return_value=config)
        for module in modules
    ]
    patches += [
        patch("bot.handlers.game.credit_service.get_key_rate", return_value=21.0),
        patch("bot.handlers.game.deposit_service.get_key_rate", return_value=21.0),
        patch(
            "bot.handlers.game.shop_service.calculate_commission_amount",
            side_effect=lambda amount: max(1, amount // 10),
        ),
    ]
    for item in patches:
        item.start()
    yield SimpleNamespace(config=config, c=config.constants)
    for item in reversed(patches):
        item.stop()


def _bank(session, game):
    return session.exec(select(ChatBank).where(ChatBank.game_id == game.id)).first().balance


def _total_money(session, game):
    """Кошельки + свободный банк + открытые вклады (тело и резерв) + резервы дуэлей."""
    wallets = session.exec(
        select(func.sum(PidorCoinTransaction.amount)).where(PidorCoinTransaction.game_id == game.id)
    ).first() or 0
    deposits = sum(
        d.amount + d.interest
        for d in session.exec(select(CoinDeposit).where(CoinDeposit.status == "open")).all()
    )
    duels = sum(
        d.challenger_stake + d.target_stake - d.target_deposit_part
        for d in session.exec(select(CoinDuel).where(CoinDuel.status == "pending")).all()
    )
    return wallets + _bank(session, game) + deposits + duels


def _give(session, game, player, amount, reason="seed", year=YEAR):
    session.add(PidorCoinTransaction(
        game_id=game.id, user_id=player.id, amount=amount, year=year, reason=reason,
    ))
    session.commit()


def _take(session, game, player, amount=50, term=7, day=TODAY):
    success, reason, credit = open_credit(session, game.id, player.id, amount, term, day)
    assert (success, reason) == (True, "success")
    return credit


def _empty_wallet(session, game, player):
    _give(session, game, player, -get_balance(session, game.id, player.id))


def _settle(session, game, day):
    events = settle_credits(session, game.id, day, day.year)
    session.commit()
    return events


def _make_overdue(session, game, player, amount=50):
    credit = _take(session, game, player, amount=amount, term=1)
    _empty_wallet(session, game, player)
    _settle(session, game, TODAY + timedelta(days=1))
    session.refresh(credit)
    assert credit.overdue_since == TODAY + timedelta(days=1)
    return credit


# ─── Формулы и конфиг ────────────────────────────────────────────────────────

@pytest.mark.parametrize("amount, term, expected", [
    (10, 7, 1), (10, 14, 2), (25, 7, 3), (25, 14, 5), (50, 7, 5), (50, 14, 11), (10, 1, 1),
])
def test_interest_is_twice_the_deposit_rate(amount, term, expected):
    assert calc_credit_interest(amount, 2100, term) == expected


def test_penalty_has_minimum_one():
    assert calc_penalty(3, 10) == 1
    assert calc_penalty(55, 10) == 6
    assert calc_penalty(55, 0) == 0


def test_config_defaults_and_overrides_are_copied(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(
        '{"enabled_chats": [-1001], "chat_overrides": {"-1001": '
        '{"credit_enabled": true, "credit_terms": [1, 7, 14]}}}'
    )
    monkeypatch.setattr("bot.handlers.game.config._global_config", None)
    monkeypatch.setenv("GAME_CONFIG_PATH", str(path))

    constants = get_config(-1001).constants
    assert constants.credit_enabled is True
    assert constants.credit_terms == [1, 7, 14]
    assert constants.credit_amounts == [10, 25, 50]
    constants.credit_terms.append(99)
    assert get_config(-1001).constants.credit_terms == [1, 7, 14]

    other = get_config(-2002).constants
    assert other.credit_enabled is False
    assert other.credit_terms == [7, 14]


# ─── Выдача и лимиты ─────────────────────────────────────────────────────────

def test_open_credit_moves_money_from_bank(credit_session, env):
    session, game, players = credit_session
    before = _total_money(session, game)

    credit = _take(session, game, players[0], amount=50, term=7)

    assert get_balance(session, game.id, players[0].id) == 150
    assert _bank(session, game) == BANK_START - 50
    assert (credit.principal, credit.interest, credit.due_on) == (50, 5, TODAY + timedelta(days=7))
    assert get_issued_total(session, game.id) == 50
    assert _total_money(session, game) == before


def test_earnings_whitelist_and_30_day_border(credit_session, env):
    session, game, players = credit_session
    player = players[4]  # заработано 20
    now = datetime(2026, 6, 15, 12, 0)
    for transaction in session.exec(select(PidorCoinTransaction)).all():
        transaction.created_at = now - timedelta(days=1)
        session.add(transaction)
    rows = [
        (7, "achievement_first_blood", now - timedelta(days=30)),
        (100, "pidor_win", now - timedelta(days=30, seconds=1)),
        (100, "duel_win", now),
        (100, "credit_issue", now),
        (100, "achievementX", now),
        (-5, "pidor_win", now),
    ]
    for amount, reason, created_at in rows:
        session.add(PidorCoinTransaction(
            game_id=game.id, user_id=player.id, amount=amount, year=YEAR,
            reason=reason, created_at=created_at,
        ))
    session.commit()

    assert get_earned_30d(session, game.id, player.id, now) == 27


def test_player_limit_and_bank_share(credit_session, env):
    session, game, players = credit_session
    assert get_credit_options(session, game.id, players[4].id) == ([10], "", 20)
    # 30% от 500 = 150: три кредита по 50, четвёртому банк не даёт
    for player in players[:3]:
        _take(session, game, player, amount=50)
    assert get_credit_options(session, game.id, players[3].id)[:2] == ([], "bank_limit")
    assert open_credit(session, game.id, players[3].id, 10, 7, TODAY)[1] == "bank_limit"


def test_open_credit_refusals(credit_session, env):
    session, game, players = credit_session
    assert open_credit(session, game.id, players[4].id, 25, 7, TODAY)[1] == "limit_exceeded"
    assert open_credit(session, game.id, players[0].id, 11, 7, TODAY)[1] == "invalid_amount"
    assert open_credit(session, game.id, players[0].id, 10, 30, TODAY)[1] == "invalid_term"
    _take(session, game, players[0], amount=10)
    assert open_credit(session, game.id, players[0].id, 10, 7, TODAY)[1] == "already_open"

    link = session.exec(select(GamePlayer).where(GamePlayer.user_id == players[1].id)).first()
    link.is_active = False
    session.add(link)
    session.commit()
    assert open_credit(session, game.id, players[1].id, 10, 7, TODAY)[1] == "not_registered"

    env.c.credit_enabled = False
    assert open_credit(session, game.id, players[2].id, 10, 7, TODAY)[1] == "feature_disabled"


# ─── Погашение и продление ───────────────────────────────────────────────────

def test_early_repayment_pays_full_interest_with_flag_off(credit_session, env):
    session, game, players = credit_session
    before = _total_money(session, game)
    credit = _take(session, game, players[0])
    env.c.credit_enabled = False

    success, reason, _, paid = repay_credit(session, game.id, players[0].id, TODAY)

    assert (success, reason, paid) == (True, "repaid", 55)
    assert credit.status == "repaid"
    assert _bank(session, game) == BANK_START + 5
    assert get_balance(session, game.id, players[0].id) == 95
    assert get_credit_block(session, game.id, players[0].id) is None
    assert _total_money(session, game) == before


def test_partial_repayment_goes_to_principal_first(credit_session, env):
    session, game, players = credit_session
    credit = _take(session, game, players[0])
    _give(session, game, players[0], -130)  # на руках 20

    assert repay_credit(session, game.id, players[0].id, TODAY)[1:4:2] == ("partial", 20)
    assert (credit.principal_paid, credit.interest_paid, get_debt_left(credit)) == (20, 0, 35)
    assert repay_credit(session, game.id, players[0].id, TODAY)[1] == "insufficient_funds"


def test_extension_once(credit_session, env):
    session, game, players = credit_session
    credit = _take(session, game, players[0])
    before = _total_money(session, game)

    success, reason, _, paid = extend_credit(session, game.id, players[0].id, TODAY)

    assert (success, reason, paid) == (True, "success", 5)
    assert (credit.interest, credit.interest_paid) == (10, 5)
    assert credit.due_on == TODAY + timedelta(days=14)
    assert get_debt_left(credit) == 55
    assert _total_money(session, game) == before
    assert extend_credit(session, game.id, players[0].id, TODAY)[1] == "already_extended"


def test_extension_cannot_leave_an_open_credit_with_zero_debt(credit_session, env):
    session, game, players = credit_session
    player = players[0]
    credit = _take(session, game, player)
    _give(session, game, player, -SEED[0])
    assert repay_credit(session, game.id, player.id, TODAY)[1] == "partial"
    assert get_debt_left(credit) == credit.interest
    _give(session, game, player, credit.interest)

    before = _total_money(session, game)
    success, reason, _, paid = extend_credit(session, game.id, player.id, TODAY)
    assert (success, reason, paid) == (False, "only_interest", 0)
    assert credit.extended_on is None
    assert get_balance(session, game.id, player.id) == credit.interest
    assert repay_credit(session, game.id, player.id, TODAY)[1] == "repaid"
    assert get_credit_block(session, game.id, player.id) is None
    assert _total_money(session, game) == before


@pytest.mark.parametrize("new_loan", [False, True])
def test_paid_credit_is_closed_on_draw_or_new_loan(credit_session, env, new_loan):
    session, game, players = credit_session
    player = players[0]
    credit = _take(session, game, player)
    repay_credit(session, game.id, player.id, TODAY)
    # Состояние после продления кредита с погашенным телом в прежней версии.
    credit.status = "open"
    credit.closed_at = None
    credit.extended_on = TODAY
    session.add(credit)
    session.commit()
    before = _bank(session, game), get_balance(session, game.id, player.id)

    assert get_open_credit(session, game.id, player.id) is None
    assert get_credit_block(session, game.id, player.id) is None
    if new_loan:
        new_credit = _take(session, game, player, amount=10)
        assert new_credit.id != credit.id
        assert (_bank(session, game), get_balance(session, game.id, player.id)) == (before[0] - 10, before[1] + 10)
    else:
        assert _settle(session, game, TODAY + timedelta(days=1)) == []
        assert (_bank(session, game), get_balance(session, game.id, player.id)) == before
    assert credit.status == "repaid" and credit.closed_at is not None


def test_extension_is_refused_on_due_day_and_when_overdue(credit_session, env):
    session, game, players = credit_session
    _take(session, game, players[0], term=1)
    assert extend_credit(session, game.id, players[0].id, TODAY + timedelta(days=1))[1] == "too_late"
    _make_overdue(session, game, players[1])
    assert extend_credit(session, game.id, players[1].id, TODAY + timedelta(days=1))[1] == "overdue"


# ─── Списание на розыгрыше ───────────────────────────────────────────────────

def test_reminder_then_full_collection(credit_session, env):
    session, game, players = credit_session
    credit = _take(session, game, players[0], term=7)
    before = _total_money(session, game)

    assert _settle(session, game, TODAY + timedelta(days=5)) == []
    assert [e.kind for e in _settle(session, game, TODAY + timedelta(days=6))] == [EVENT_REMINDER]
    assert _settle(session, game, TODAY + timedelta(days=6)) == []
    assert [e.kind for e in _settle(session, game, TODAY + timedelta(days=7))] == [EVENT_REPAID]
    assert _settle(session, game, TODAY + timedelta(days=8)) == []

    session.refresh(credit)
    assert credit.status == "repaid"
    assert _total_money(session, game) == before


def test_shortfall_gives_penalty_once(credit_session, env):
    session, game, players = credit_session
    credit = _take(session, game, players[0], term=7)
    _give(session, game, players[0], -130)  # на руках 20
    before = _total_money(session, game)

    events = _settle(session, game, TODAY + timedelta(days=9))  # пропущенные дни

    assert [(e.kind, e.paid, e.penalty, e.left) for e in events] == [(EVENT_OVERDUE, 20, 4, 39)]
    session.refresh(credit)
    assert credit.overdue_since == TODAY + timedelta(days=9)
    assert _total_money(session, game) == before

    assert _settle(session, game, TODAY + timedelta(days=10)) == []
    _give(session, game, players[0], 10)
    assert [e.kind for e in _settle(session, game, TODAY + timedelta(days=11))] == [EVENT_PARTIAL]
    session.refresh(credit)
    assert (credit.penalty, get_debt_left(credit)) == (4, 29)


def get_debt_total(credit):
    return credit.principal + credit.interest + credit.penalty


def test_deposit_is_broken_to_collect(credit_session, env):
    session, game, players = credit_session
    assert open_deposit(session, game.id, players[0].id, 90, 30, TODAY)[0]
    credit = _take(session, game, players[0], term=1)
    _give(session, game, players[0], -60)  # на руках 0, на вкладе 90
    before = _total_money(session, game)

    events = _settle(session, game, TODAY + timedelta(days=1))

    assert [(e.kind, e.deposit_closed) for e in events] == [(EVENT_REPAID, True)]
    session.refresh(credit)
    assert get_balance(session, game.id, players[0].id) == 90 - get_debt_total(credit)
    assert session.exec(select(CoinDeposit)).first().status == "collected"
    assert _total_money(session, game) == before


def test_arrested_deposit_gives_one_grace(credit_session, env):
    session, game, players = credit_session
    debtor = players[0]
    assert open_deposit(session, game.id, debtor.id, 90, 30, TODAY)[0]
    credit = _take(session, game, debtor, term=1)
    _empty_wallet(session, game, debtor)
    deposit = session.exec(select(CoinDeposit)).first()
    session.add(CoinDuel(
        game_id=game.id, challenger_id=players[2].id, target_id=debtor.id,
        created_year=YEAR, created_day=167, year=YEAR, day=170,
        challenger_stake=0, target_stake=10, target_deposit_id=deposit.id, target_deposit_part=10,
    ))
    session.commit()

    assert [e.kind for e in _settle(session, game, TODAY + timedelta(days=1))] == [EVENT_GRACE]
    session.refresh(credit)
    assert (credit.grace_used, credit.overdue_since, credit.penalty) == (True, None, 0)
    session.refresh(deposit)
    assert deposit.status == "open"

    assert [e.kind for e in _settle(session, game, TODAY + timedelta(days=2))] == [EVENT_OVERDUE]


@pytest.mark.parametrize("draw_while_away", [False, True])
def test_credit_pause_follows_recorded_membership_even_between_draws(credit_session, env, mocker, draw_while_away):
    session, game, players = credit_session
    player = players[0]
    loan = _take(session, game, player)
    original_due = loan.due_on
    left = TODAY + timedelta(days=2)
    returned = original_due + timedelta(days=1)
    clock = mocker.patch("bot.handlers.game.commands.current_datetime")
    clock.return_value = datetime.combine(left, datetime.min.time())
    deactivate_player(session, game.id, player.id)
    assert loan.frozen_on == left
    clock.return_value += timedelta(days=1)
    deactivate_player(session, game.id, player.id)
    if draw_while_away:
        assert _settle(session, game, original_due) == []
    assert loan.frozen_on == left
    clock.return_value = datetime.combine(returned, datetime.min.time())
    reactivate_player(session, game.id, player.id)
    clock.return_value += timedelta(days=1)
    reactivate_player(session, game.id, player.id)
    assert loan.frozen_on is None
    assert loan.due_on == original_due + (returned - left)
    assert _settle(session, game, returned + timedelta(days=1)) == []
    assert get_debt_left(loan) == 55
    assert [event.kind for event in _settle(session, game, loan.due_on)] == [EVENT_REPAID]


def test_absent_player_is_frozen(credit_session, env):
    session, game, players = credit_session
    credit = _take(session, game, players[0], term=7)
    link = session.exec(select(GamePlayer).where(GamePlayer.user_id == players[0].id)).first()
    link.is_active = False
    session.add(link)
    session.commit()

    assert _settle(session, game, TODAY + timedelta(days=3)) == []
    assert _settle(session, game, TODAY + timedelta(days=20)) == []

    link.is_active = True
    session.add(link)
    session.commit()
    _settle(session, game, TODAY + timedelta(days=23))
    session.refresh(credit)
    assert credit.due_on == TODAY + timedelta(days=27)
    assert (credit.frozen_on, credit.status) == (None, "open")


def test_year_boundary_transactions_and_leaderboard(credit_session, env):
    session, game, players = credit_session
    opened = date(2026, 12, 31)
    _take(session, game, players[0], term=1, day=opened)

    assert get_open_credit_debts(session, game.id) == {players[0].id: 51}
    board = {user.id: coins for user, coins in get_leaderboard_with_deposits(session, game.id)}
    assert board[players[0].id] == 99      # кошелёк 150 - долг 51

    _settle(session, game, date(2027, 1, 1))

    rows = session.exec(select(PidorCoinTransaction.reason, PidorCoinTransaction.year).where(
        PidorCoinTransaction.reason.in_(["credit_issue", "credit_repay", "credit_interest"])
    )).all()
    assert sorted(tuple(row) for row in rows) == [
        ("credit_interest", 2027), ("credit_issue", 2026), ("credit_repay", 2026),
    ]
    assert get_open_credit_debts(session, game.id) == {}
    totals = {user.id: coins for user, coins in get_leaderboard(session, game.id)}
    assert totals[players[0].id] == 99     # 100 + 50 - 50 - 1, транзакции обоих лет


def test_swap_after_repaying_last_year_credit_uses_all_time_balance(credit_session, env):
    """Кредит взят в 2026 и закрыт в 2027: своп считает транзакции обоих лет вместе."""
    session, game, players = credit_session
    rich = players[0]
    extra = []
    for index in range(6):
        user = TGUser(tg_id=6000 + index, username=f"late{index}", first_name="Late")
        session.add(user)
        session.commit()
        session.refresh(user)
        session.add(GamePlayer(game_id=game.id, user_id=user.id, is_active=True))
        session.commit()
        extra.append(user)
    _take(session, game, rich, amount=50)
    _empty_wallet(session, game, rich)
    _give(session, game, rich, 400, reason="pidor_win", year=2027)
    assert repay_credit(session, game.id, rich.id, date(2027, 1, 5))[1] == "repaid"
    assert get_balance(session, game.id, rich.id) == 345
    poor = extra[-1]  # без транзакций, последний в списке

    result = compute_redistribution_swap(session, game.id, poor, players + extra)

    rich_user, before, rich_coins, delta = result
    assert (rich_user.id, before, rich_coins, delta) == (rich.id, 0, 345, 345)


def test_swap_is_capped_by_wallet_when_rich_holds_last_year_deposit(credit_session, env):
    """Вклад из прошлого года входит в богатство, но своп двигает только кошелёк."""
    session, game, players = credit_session
    rich = players[1]
    extra = []
    for index in range(6):
        user = TGUser(tg_id=6000 + index, username=f"late{index}", first_name="Late")
        session.add(user)
        session.commit()
        session.refresh(user)
        session.add(GamePlayer(game_id=game.id, user_id=user.id, is_active=True))
        session.commit()
        extra.append(user)
    assert open_deposit(session, game.id, rich.id, 100, 7, date(2026, 12, 30))[1] == "success"
    poor = extra[-1]

    result = compute_redistribution_swap(
        session, game.id, poor, players + extra, include_deposits=True,
    )

    rich_user, before, rich_coins, delta = result
    assert (rich_user.id, before, rich_coins, delta) == (rich.id, 0, 300, 200)


def test_returned_player_can_extend_before_the_next_draw(credit_session, env):
    session, game, players = credit_session
    credit = _take(session, game, players[0], term=7)
    link = session.exec(select(GamePlayer).where(GamePlayer.user_id == players[0].id)).first()
    link.is_active = False
    session.add(link)
    session.commit()
    _settle(session, game, TODAY + timedelta(days=3))
    link.is_active = True
    session.add(link)
    session.commit()

    success, reason, _, _ = extend_credit(session, game.id, players[0].id, TODAY + timedelta(days=20))

    assert (success, reason) == (True, "success")
    session.refresh(credit)
    assert (credit.due_on, credit.frozen_on) == (TODAY + timedelta(days=31), None)
    _settle(session, game, TODAY + timedelta(days=21))
    session.refresh(credit)
    assert credit.due_on == TODAY + timedelta(days=31)


def test_new_debtor_is_marked_in_the_top_right_away(credit_session, env):
    from bot.handlers.game.commands import build_coins_table

    session, game, players = credit_session
    _make_overdue(session, game, players[0])

    debtors = get_unmarked_debtor_ids(session, game.id)
    board = get_leaderboard_with_deposits(session, game.id)

    assert debtors == {players[0].id}
    table = build_coins_table(board, {}, debtors)
    assert [line for line in table.splitlines() if "должник" in line and "player0" in line]


def test_credits_block_mentions_untagged_debtor(credit_session, env):
    session, game, players = credit_session
    _make_overdue(session, game, players[0])

    block = format_credits_block(session, game.id, [])

    assert "должник: player0" in block
    assert format_credits_block(session, game.id, []) == block


# ─── Богатство и своп ────────────────────────────────────────────────────────

def test_leaderboard_subtracts_debt(credit_session, env):
    session, game, players = credit_session
    _take(session, game, players[0])

    totals = {u.id: c for u, c in get_leaderboard_with_deposits(session, game.id)}

    assert totals[players[0].id] == 95


def test_duel_wealth_keeps_debt_for_challenger_only(credit_session, env):
    session, game, players = credit_session
    _take(session, game, players[0])  # кошелёк 150, долг 55
    ids = [players[0].id, players[2].id]

    assert get_duel_wealths(session, game.id, ids, players[0].id)[players[0].id] == 150
    assert get_duel_wealths(session, game.id, ids, players[2].id)[players[0].id] == 95
    targets = get_duel_targets(session, game.id, players[2].id, players)
    assert players[0].id not in [player.id for player, _ in targets]


def test_swap_uses_net_value_and_caps_by_wallet(credit_session, env):
    session, game, players = credit_session
    extra = []
    for index in range(6):
        user = TGUser(tg_id=5000 + index, username=f"extra{index}", first_name="Extra")
        session.add(user)
        session.commit()
        session.refresh(user)
        session.add(GamePlayer(game_id=game.id, user_id=user.id, is_active=True))
        _give(session, game, user, 60 + index, reason="pidor_win")
        extra.append(user)
    poor = players[4]
    _take(session, game, poor, amount=10)  # кошелёк 30, долг 11
    _give(session, game, poor, -30)        # чистыми -11

    result = compute_redistribution_swap(session, game.id, poor, players + extra)

    rich, before, rich_coins, delta = result
    assert (rich.id, before, rich_coins, delta) == (players[1].id, -11, 300, 300)


# ─── Запреты ─────────────────────────────────────────────────────────────────

def test_open_credit_does_not_restrict_spending(credit_session, env, mocker):
    session, game, players = credit_session
    debtor, friend = players[:2]
    for name in ("transfer_service.calculate_commission", "toast_service.calculate_toast_commission"):
        mocker.patch(f"bot.handlers.game.{name}", return_value=1)
    _take(session, game, debtor)
    _give(session, game, debtor, 200)

    assert get_credit_block(session, game.id, debtor.id) == "open"
    assert get_action_block(session, game.id, debtor.id) is None
    assert can_transfer(session, game.id, debtor.id, YEAR, 166) == (True, "ok")
    assert execute_transfer(session, game.id, debtor.id, friend.id, 10, YEAR, 166) == (10, 9, 1)
    execute_toast(session, game.id, debtor.id, friend.id, YEAR)
    assert open_deposit(session, game.id, debtor.id, 50, 7, TODAY)[1] == "success"
    assert execute_coin_rain(session, game.id, debtor.id, players, YEAR, 166)[0]
    assert get_debt_left(get_open_credit(session, game.id, debtor.id)) == 55


def test_deposit_opened_on_credit_still_repays_the_debt(credit_session, env):
    session, game, players = credit_session
    debtor = players[0]
    _take(session, game, debtor, term=1)
    assert open_deposit(session, game.id, debtor.id, 60, 7, TODAY)[0]
    _empty_wallet(session, game, debtor)

    events = _settle(session, game, TODAY + timedelta(days=1))

    assert [event.kind for event in events] == [EVENT_REPAID]
    assert get_open_credit(session, game.id, debtor.id) is None


def test_overdue_credit_restricts_spending(credit_session, env):
    session, game, players = credit_session
    debtor = players[0]
    _make_overdue(session, game, debtor)
    _give(session, game, debtor, 200)

    assert get_credit_block(session, game.id, debtor.id) == "overdue"
    assert can_transfer(session, game.id, debtor.id, YEAR, 166) == (False, "credit_overdue")
    with pytest.raises(ValueError):
        execute_transfer(session, game.id, debtor.id, players[1].id, 10, YEAR, 166)
    with pytest.raises(ValueError):
        execute_toast(session, game.id, debtor.id, players[1].id, YEAR)
    assert open_deposit(session, game.id, debtor.id, 50, 7, TODAY)[1] == "credit_overdue"
    assert execute_coin_rain(session, game.id, debtor.id, players, YEAR, 166)[1] == "credit_overdue"


def test_overdue_credit_closes_the_shop(credit_session, env):
    session, game, players = credit_session
    debtor = players[0]
    _make_overdue(session, game, debtor)
    _give(session, game, debtor, 200)

    assert process_purchase(session, game.id, debtor.id, 10, YEAR, "immunity")[1] == "credit_overdue"
    assert create_duel(session, game.id, debtor.id, players[1].id, 5, TODAY)[1] == "credit_overdue"
    assert open_table(session, game.id, debtor.id, TODAY)[1] == "credit_overdue"
    assert place_bet(session, game.id, debtor.id, 1, "red", TODAY)[1] == "credit_overdue"
    with pytest.raises(ValueError, match="overdue"):
        execute_reroll(session, game.id, YEAR, 166, debtor.id, players, TODAY)


def test_open_but_not_overdue_may_shop(credit_session, env):
    session, game, players = credit_session
    _take(session, game, players[0])

    assert process_purchase(session, game.id, players[0].id, 10, YEAR, "immunity")[0] is True


# ─── Сбой списания не ломает розыгрыш ────────────────────────────────────────

@pytest.mark.asyncio
async def test_settle_failure_does_not_break_the_draw(
    mock_update, mock_context, mock_game, sample_players, mocker
):
    from bot.handlers.game.commands import pidor_cmd

    mock_game.players = sample_players
    mock_context.game = mock_game
    mock_context.tg_user = sample_players[0]
    mock_context.db_session.query.return_value.filter_by.return_value.one_or_none.return_value = None
    mock_context.db_session.query.return_value.filter_by.return_value.one.return_value = mock_game
    mock_context.db_session.begin_nested.return_value.__exit__.return_value = False
    mocker.patch(
        "bot.handlers.game.commands.current_datetime", return_value=datetime(2026, 6, 15, 12, 0),
    )
    mocker.patch("bot.handlers.game.commands.get_active_players", return_value=sample_players)
    mocker.patch("bot.handlers.game.commands.get_missed_days_count", return_value=0)
    mocker.patch("bot.handlers.game.changelog_service.send_current_changelog", new_callable=AsyncMock)
    mocker.patch(
        "bot.handlers.game.selection_service.select_winner_with_effects",
        return_value=MagicMock(
            winner=sample_players[1], all_protected=False, had_immunity=False,
            had_double_chance=False, had_birthday_bonus=False, birthday_players=[],
        ),
    )
    mocker.patch("bot.handlers.game.game_effects_service.reset_double_chance")
    mocker.patch("bot.handlers.game.prediction_service.process_predictions", return_value=[])
    mocker.patch("bot.handlers.game.prediction_service.award_correct_predictions")
    mocker.patch("bot.handlers.game.roulette_service.spin_open_table", return_value=None)
    mocker.patch("bot.handlers.game.deposit_service.settle_matured_deposits", return_value=[])
    mocker.patch("bot.handlers.game.achievement_service.check_and_award_achievements", return_value=[])
    mocker.patch("bot.handlers.game.achievement_service.is_first_game_of_month", return_value=False)
    mocker.patch(
        "bot.handlers.game.economy_pilot_service.get_custom_victory_message", return_value="победа",
    )
    settle = mocker.patch(
        "bot.handlers.game.credit_service.settle_credits", side_effect=RuntimeError("boom"),
    )
    sync = mocker.patch(
        "bot.handlers.game.telegram_title_service.sync_status_tags", new_callable=AsyncMock,
    )
    send_result = mocker.patch(
        "bot.handlers.game.commands.send_result_with_reroll_button", new_callable=AsyncMock,
    )
    mocker.patch("asyncio.sleep", new_callable=AsyncMock)
    mocker.patch(
        "bot.handlers.game.commands.get_config",
        return_value=ChatConfig(chat_id=-1001, constants=GameConstants(random_start_enabled=False)),
    )

    await pidor_cmd(mock_update, mock_context)

    settle.assert_called_once()
    mock_context.db_session.commit.assert_called()
    send_result.assert_awaited_once()
    sync.assert_awaited_once()
