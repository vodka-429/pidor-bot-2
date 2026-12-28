"""Tests for roulette (casino) service."""
from datetime import date, datetime, timedelta
from unittest.mock import patch
import random

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    ChatBank,
    Game,
    GamePlayer,
    GameResult,
    PidorCoinTransaction,
    RouletteBet,
    RouletteTable,
    TGUser,
)
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.roulette_service import (
    ALL_FIELDS,
    FIELD_MULTIPLIERS,
    RED_NUMBERS,
    can_open_table,
    field_wins,
    get_last_numbers,
    get_open_table,
    get_roulette_reserve,
    get_table_totals,
    get_user_bets,
    get_user_chip,
    open_table,
    payout_by_number,
    place_bet,
    reserve_limit,
    set_chip,
    spin_open_table,
    withdraw_bets,
    worst_case_need,
)
from bot.handlers.game.transfer_service import get_or_create_chat_bank

YEAR = 2026
TODAY = date(2026, 6, 15)  # day 166
TODAY_DAY = 166
SEED = [100, 100, 100, 3]
BANK = 1000


def _config(**overrides):
    values = {"roulette_enabled": True}
    values.update(overrides)
    return ChatConfig(chat_id=-1001, constants=GameConstants(**values))


@pytest.fixture
def env():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=-1001)
        session.add(game)
        session.commit()
        session.refresh(game)
        players = []
        for index, amount in enumerate(SEED):
            player = TGUser(tg_id=3000 + index, username=f"p{index}", first_name=f"P{index}")
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
            session.add(PidorCoinTransaction(
                game_id=game.id, user_id=player.id, amount=amount, year=YEAR, reason="seed",
            ))
            players.append(player)
        session.add(ChatBank(game_id=game.id, balance=BANK))
        session.commit()
        holder = {"config": _config()}
        with patch(
            "bot.handlers.game.roulette_service.get_config_by_game_id",
            side_effect=lambda db, gid: holder["config"],
        ):
            yield session, game, players, holder


def _table(session, game, players, **kwargs):
    table = RouletteTable(game_id=game.id, opener_id=players[0].id, opened_year=YEAR, opened_day=TODAY_DAY, **kwargs)
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _bank(session, game):
    session.expire_all()
    return get_or_create_chat_bank(session, game.id).balance


def _set_chip(session, game, player, chip):
    link = session.exec(select(GamePlayer).where(
        GamePlayer.game_id == game.id, GamePlayer.user_id == player.id)).first()
    link.roulette_chip = chip
    session.add(link)
    session.commit()


def _bet(session, game, player, table, code, chip=None):
    if chip is not None:
        _set_chip(session, game, player, chip)
    return place_bet(session, game.id, player.id, table.id, code, TODAY)


# ---------------------------------------------------------------- pure

def test_field_wins_covers_all_37_numbers():
    for n in range(37):
        expected_red = n in RED_NUMBERS
        assert field_wins("red", n) is expected_red
        assert field_wins("black", n) is (n != 0 and not expected_red)
        assert field_wins("even", n) is (n != 0 and n % 2 == 0)
        assert field_wins("odd", n) is (n % 2 == 1)
        assert field_wins("low", n) is (1 <= n <= 18)
        assert field_wins("high", n) is (19 <= n <= 36)
        assert field_wins("d1", n) is (1 <= n <= 12)
        assert field_wins("d2", n) is (13 <= n <= 24)
        assert field_wins("d3", n) is (25 <= n <= 36)
        for m in range(37):
            assert field_wins(f"n{m}", n) is (m == n)


def test_zero_loses_all_outside_fields():
    for code in ("red", "black", "even", "odd", "low", "high", "d1", "d2", "d3"):
        assert field_wins(code, 0) is False
    assert field_wins("n0", 0) is True


def test_unknown_field_never_wins():
    assert field_wins("zzz", 5) is False
    assert "n37" not in ALL_FIELDS


def test_red_numbers_are_standard_wheel():
    assert len(RED_NUMBERS) == 18
    assert 0 not in RED_NUMBERS


def test_each_field_has_fair_payout():
    # Мат. ожидание внешней ставки без зеро: 36/37 при любом множителе
    for code in ALL_FIELDS:
        wins = sum(field_wins(code, n) for n in range(37))
        assert wins * (FIELD_MULTIPLIERS[code] + 1) == 36


def test_payout_by_number():
    payouts = payout_by_number([("red", 10), ("n1", 2)])
    assert payouts[1] == 20 + 72
    assert payouts[3] == 20
    assert payouts[2] == 0
    assert payouts[0] == 0


def test_worst_case_need_cases():
    assert worst_case_need([]) == 0
    assert worst_case_need([("n5", 5)]) == 175
    # одиночная красная: выплата 20 при ставках 10 -> резерв 10
    assert worst_case_need([("red", 10)]) == 10
    assert worst_case_need([("red", 10), ("black", 10)]) == 0
    # красное и число-красное: худший исход — число 1: 20 + 72 - 12
    assert worst_case_need([("red", 10), ("n1", 2)]) == 20 + 72 - 12
    assert worst_case_need([("d1", 10)]) == 30 - 10


def test_reserve_limit():
    assert reserve_limit(100, 0, 50) == 50
    assert reserve_limit(60, 40, 50) == 50
    assert reserve_limit(0, 0, 50) == 0


# ---------------------------------------------------------------- bets

def test_place_bet_debits_wallet_with_year_and_reason(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    ok, reason, result = _bet(session, game, players[0], table, "red", 5)
    assert (ok, reason) == (True, "success")
    assert result.amount == 5 and result.capped is False
    assert result.balance == 95 and result.user_total == 5 and result.field_total == 5
    tx = session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.reason == "roulette_bet")).one()
    assert (tx.amount, tx.year, tx.user_id) == (-5, TODAY.year, players[0].id)
    assert get_table_totals(session, table.id) == {"red": 5}


def test_default_chip_used_when_not_chosen(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    ok, _, result = _bet(session, game, players[0], table, "black")
    assert ok and result.amount == 5


def test_invalid_stored_chip_falls_back_to_default(env):
    session, game, players, holder = env
    _set_chip(session, game, players[0], 7)
    assert get_user_chip(session, game.id, players[0].id, holder["config"].constants) == 5


def test_set_chip_persists_and_validates(env):
    session, game, players, _ = env
    assert set_chip(session, game.id, players[0].id, 10) == (True, "success")
    assert set_chip(session, game.id, players[0].id, 7) == (False, "invalid_chip")
    session.expire_all()
    link = session.exec(select(GamePlayer).where(GamePlayer.user_id == players[0].id)).one()
    assert link.roulette_chip == 10


def test_feature_disabled_rejects_bet(env):
    session, game, players, holder = env
    table = _table(session, game, players)
    holder["config"] = _config(roulette_enabled=False)
    assert _bet(session, game, players[0], table, "red")[:2] == (False, "feature_disabled")


def test_inactive_player_rejected(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    link = session.exec(select(GamePlayer).where(GamePlayer.user_id == players[1].id)).one()
    link.is_active = False
    session.add(link)
    session.commit()
    assert _bet(session, game, players[1], table, "red")[:2] == (False, "not_registered")


def test_closed_table_rejects_bet(env):
    session, game, players, _ = env
    table = _table(session, game, players, status="spun")
    assert _bet(session, game, players[0], table, "red")[:2] == (False, "table_closed")
    assert place_bet(session, game.id, players[0].id, 9999, "red", TODAY)[:2] == (False, "table_closed")


def test_invalid_field_rejected(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "n37")[:2] == (False, "invalid_field")


def test_insufficient_funds(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert _bet(session, game, players[3], table, "red", 5)[:2] == (False, "insufficient_funds")
    assert get_balance(session, game.id, players[3].id) == 3


def test_number_limit_caps_chip_to_room(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    ok, _, first = _bet(session, game, players[0], table, "n7", 2)
    assert ok and first.amount == 2
    ok, _, second = _bet(session, game, players[0], table, "n7", 5)
    assert ok and second.amount == 3 and second.capped is True
    assert second.user_field_total == 5
    assert _bet(session, game, players[0], table, "n7", 2)[:2] == (False, "number_limit")
    # другое число доступно
    assert _bet(session, game, players[0], table, "n8", 5)[0] is True
    assert get_user_bets(session, table.id, players[0].id) == {"n7": 5, "n8": 5}


def test_number_limit_is_per_player(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "n7", 5)[0] is True
    ok, _, result = _bet(session, game, players[1], table, "n7", 5)
    assert ok and result.amount == 5 and result.field_total == 10


def test_number_limit_does_not_apply_to_outside_fields(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    for _ in range(5):
        assert _bet(session, game, players[0], table, "red", 10)[0] is True


def test_player_limit_rejects_without_trim(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    for _ in range(2):
        assert _bet(session, game, players[0], table, "red", 20)[0] is True
    ok, reason, _ = _bet(session, game, players[0], table, "black", 20)
    assert (ok, reason) == (False, "player_limit")  # 40 + 20 > 50
    assert _bet(session, game, players[0], table, "black", 10)[0] is True  # ровно 50
    assert get_balance(session, game.id, players[0].id) == 50


def test_reserve_moves_from_bank_on_bet(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "n5", 5)[0] is True
    session.refresh(table)
    assert table.reserve == 175
    assert _bank(session, game) == BANK - 175


def test_hedged_bets_need_no_extra_reserve(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "red", 10)[0] is True
    assert _bet(session, game, players[1], table, "black", 10)[0] is True
    session.refresh(table)
    assert table.reserve == 0
    assert _bank(session, game) == BANK


def test_first_bet_with_empty_bank_rejected_then_hedge_accepted(env):
    session, game, players, _ = env
    bank = get_or_create_chat_bank(session, game.id)
    bank.balance = 0
    session.add(bank)
    session.commit()
    table = _table(session, game, players)
    # на пустом банке первая ставка требует резерв -> bank_limit
    assert _bet(session, game, players[0], table, "red", 10)[:2] == (False, "bank_limit")
    assert _bank(session, game) == 0

    # при ненулевом банке: красная берёт резерв 10, чёрная хеджирует и возвращает его в банк
    bank = get_or_create_chat_bank(session, game.id)
    bank.balance = 20
    session.add(bank)
    session.commit()
    assert _bet(session, game, players[0], table, "red", 10)[0] is True
    assert _bank(session, game) == 10
    assert _bet(session, game, players[1], table, "black", 10)[0] is True
    session.refresh(table)
    assert table.reserve == 0
    assert _bank(session, game) == 20
    # а ставка на число при таком банке отклоняется
    assert _bet(session, game, players[2], table, "n5", 5)[:2] == (False, "bank_limit")
    assert _bank(session, game) == 20


def test_bank_limit_rejects_without_any_changes(env):
    session, game, players, _ = env
    bank = get_or_create_chat_bank(session, game.id)
    bank.balance = 300  # 50% = 150 < 175
    session.add(bank)
    session.commit()
    table = _table(session, game, players)
    ok, reason, _ = _bet(session, game, players[0], table, "n5", 5)
    assert (ok, reason) == (False, "bank_limit")
    session.refresh(table)
    assert table.reserve == 0
    assert _bank(session, game) == 300
    assert get_balance(session, game.id, players[0].id) == 100
    assert session.exec(select(RouletteBet)).all() == []


def test_reserve_limit_counts_existing_reserve(env):
    session, game, players, _ = env
    bank = get_or_create_chat_bank(session, game.id)
    bank.balance = 400  # лимит 200 для пустого стола
    session.add(bank)
    session.commit()
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "n5", 5)[0] is True  # резерв 175, банк 225
    # (225 + 175) * 50% = 200: то же число у другого игрока (нужно 350) не проходит
    assert _bet(session, game, players[1], table, "n5", 5)[:2] == (False, "bank_limit")


# ---------------------------------------------------------------- withdraw

def test_withdraw_refunds_by_bet_year_and_restores_reserve(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "n5", 5)[0] is True
    with_new_year = date(2027, 1, 1)
    assert place_bet(session, game.id, players[0].id, table.id, "n6", with_new_year)[0] is True
    ok, reason, refunded = withdraw_bets(session, game.id, players[0].id, table.id)
    assert (ok, reason, refunded) == (True, "success", 10)
    refunds = session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.reason == "roulette_refund")).all()
    assert sorted((t.year, t.amount) for t in refunds) == [(2026, 5), (2027, 5)]
    assert get_balance(session, game.id, players[0].id) == 100
    session.refresh(table)
    assert table.reserve == 0
    assert _bank(session, game) == BANK
    assert get_table_totals(session, table.id) == {}


def test_withdraw_keeps_other_players_and_recomputes_reserve(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "n5", 5)
    _bet(session, game, players[1], table, "red", 10)
    withdraw_bets(session, game.id, players[0].id, table.id)
    session.refresh(table)
    # остаётся одиночная red 10: выплата 20 при ставках 10 -> резерв 10
    assert table.reserve == 10
    assert _bank(session, game) == BANK - 10
    assert get_table_totals(session, table.id) == {"red": 10}


def _set_bank(session, game, balance):
    bank = get_or_create_chat_bank(session, game.id)
    bank.balance = balance
    session.add(bank)
    session.commit()


def test_withdraw_hedge_rejected_when_bank_cannot_cover_reserve(env):
    session, game, players, _ = env
    _set_bank(session, game, 20)  # лимит резерва 50% банка: 10 из 20
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "red", 10)[0] is True  # резерв 10, банк 10
    assert _bet(session, game, players[1], table, "black", 10)[0] is True  # хедж: резерв 0, банк 20
    _set_bank(session, game, 5)  # банк потратился на сторону
    ok, reason, refunded = withdraw_bets(session, game.id, players[1].id, table.id)
    assert (ok, reason, refunded) == (False, "bank_limit_withdraw", 0)
    session.refresh(table)
    assert table.reserve == 0
    assert _bank(session, game) == 5
    assert get_balance(session, game.id, players[1].id) == 90
    assert get_table_totals(session, table.id) == {"red": 10, "black": 10}


def test_withdraw_hedge_passes_when_bank_is_enough_and_reserve_grows(env):
    session, game, players, _ = env
    _set_bank(session, game, 20)
    table = _table(session, game, players)
    assert _bet(session, game, players[0], table, "red", 10)[0] is True
    assert _bet(session, game, players[1], table, "black", 10)[0] is True
    ok, reason, refunded = withdraw_bets(session, game.id, players[1].id, table.id)
    assert (ok, reason, refunded) == (True, "success", 10)
    session.refresh(table)
    assert table.reserve == 10
    assert _bank(session, game) == 10
    assert get_balance(session, game.id, players[1].id) == 100


def test_place_bet_never_drives_bank_negative(env):
    session, game, players, _ = env
    _set_bank(session, game, 20)
    table = _table(session, game, players)
    for player, code, chip in [(players[0], "n5", 5), (players[0], "red", 10), (players[1], "d1", 10)]:
        _bet(session, game, player, table, code, chip)
        assert _bank(session, game) >= 0
        session.refresh(table)
        assert table.reserve >= 0


def test_withdraw_nothing(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    assert withdraw_bets(session, game.id, players[0].id, table.id) == (False, "nothing_to_withdraw", 0)


def test_withdraw_works_with_flag_off_but_not_on_closed_table(env):
    session, game, players, holder = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red")
    holder["config"] = _config(roulette_enabled=False)
    assert withdraw_bets(session, game.id, players[0].id, table.id)[0] is True
    table.status = "spun"
    session.add(table)
    session.commit()
    assert withdraw_bets(session, game.id, players[0].id, table.id)[:2] == (False, "table_closed")


# ---------------------------------------------------------------- open

def _result(session, game, players, day=TODAY_DAY, year=YEAR, created_at=None, with_created=True):
    result = GameResult(game_id=game.id, winner_id=players[0].id, year=year, day=day)
    result.created_at = created_at
    session.add(result)
    session.commit()
    if not with_created:
        # Python-default колонки подставляется при INSERT, поэтому зануляем уже после сохранения
        result.created_at = None
        session.add(result)
        session.commit()
        session.expire_all()
        assert session.get(GameResult, result.id).created_at is None
    return result


NOW = datetime(2026, 6, 15, 20, 0, 0)


def test_open_until_next_draw_even_after_midnight_and_missed_days(env):
    session, game, players, holder = env
    _result(session, game, players, created_at=NOW)
    later = TODAY + timedelta(days=3)
    now = NOW + timedelta(days=3)
    ok, _, table = open_table(session, game.id, players[0].id, later, now)
    assert ok and (table.opened_year, table.opened_day) == (YEAR, TODAY_DAY)
    assert open_table(session, game.id, players[1].id, later, now)[:2] == (False, "already_open")

    _result(session, game, players, day=TODAY_DAY + 3, created_at=now)
    assert _spin(session, game, 11, day=TODAY_DAY + 3).empty
    assert open_table(
        session, game.id, players[1].id, later, now, expected_draw=(YEAR, TODAY_DAY),
    )[:2] == (False, "stale_draw")
    assert get_open_table(session, game.id) is None
    ok, _, next_table = open_table(
        session, game.id, players[1].id, later, now, expected_draw=(YEAR, TODAY_DAY + 3),
    )
    assert ok and next_table.id != table.id
    assert next_table.opened_day == TODAY_DAY + 3


def test_legacy_config_can_still_shorten_window(env):
    session, game, players, holder = env
    holder["config"] = _config(roulette_open_window_minutes=60)
    _result(session, game, players, created_at=NOW - timedelta(minutes=59))
    constants = holder["config"].constants
    assert can_open_table(session, game.id, TODAY, constants, NOW) == (True, "success", (YEAR, TODAY_DAY))
    assert can_open_table(session, game.id, TODAY, constants, NOW + timedelta(minutes=1))[:2] == (
        False, "window_closed")


def test_open_without_result_requires_same_day(env):
    session, game, players, holder = env
    assert can_open_table(session, game.id, TODAY, holder["config"].constants, NOW)[:2] == (
        False, "window_closed")


def test_open_same_day_before_draw(env):
    session, game, players, holder = env
    holder["config"] = _config(roulette_same_day=True)
    assert can_open_table(session, game.id, TODAY, holder["config"].constants, NOW) == (
        True, "success", (YEAR, TODAY_DAY))


@pytest.mark.parametrize("with_bet", [False, True])
def test_table_spun_on_first_draw_does_not_spend_its_new_limit(env, with_bet):
    session, game, players, holder = env
    holder["config"] = _config(roulette_same_day=True)
    ok, _, early = open_table(session, game.id, players[0].id, TODAY, NOW - timedelta(minutes=5))
    assert ok
    if with_bet:
        assert _bet(session, game, players[0], early, "red")[0]
    _result(session, game, players, created_at=NOW)
    assert _spin(session, game, 11, day=TODAY_DAY).empty == (not with_bet)
    for source in (None, (YEAR, TODAY_DAY)):
        assert can_open_table(
            session, game.id, TODAY, holder["config"].constants, NOW, expected_draw=source,
        ) == (True, "success", (YEAR, TODAY_DAY))
    assert open_table(session, game.id, players[1].id, TODAY, NOW)[0]
    assert open_table(session, game.id, players[2].id, TODAY, NOW)[:2] == (False, "already_open")


def test_same_day_does_not_bypass_configured_deadline_at_midnight(env):
    session, game, players, holder = env
    holder["config"] = _config(roulette_same_day=True, roulette_open_window_minutes=60)
    _result(session, game, players, created_at=NOW)
    tomorrow = TODAY + timedelta(days=1)
    for source in ((YEAR, TODAY_DAY), None):
        assert can_open_table(
            session, game.id, tomorrow, holder["config"].constants,
            NOW + timedelta(hours=1), expected_draw=source,
        )[:2] == (False, "window_closed")


def test_same_day_after_draw_opens_until_next_draw(env):
    session, game, players, holder = env
    holder["config"] = _config(roulette_same_day=True)
    _result(session, game, players, created_at=NOW - timedelta(minutes=90))
    assert can_open_table(session, game.id, TODAY, holder["config"].constants, NOW) == (
        True, "success", (YEAR, TODAY_DAY))


def test_after_midnight_table_gets_draw_day(env):
    session, game, players, holder = env
    draw_time = datetime(2026, 6, 15, 20, 30)
    _result(session, game, players, created_at=draw_time)
    after_midnight = datetime(2026, 6, 15, 21, 10)  # UTC; игровой день уже другой
    ok, _, target = can_open_table(session, game.id, date(2026, 6, 16), holder["config"].constants, after_midnight)
    assert ok and target == (YEAR, TODAY_DAY)


@pytest.mark.asyncio
async def test_year_end_records_do_not_start_a_new_roulette_round(env, mocker):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bot.handlers.game.commands import run_tiebreaker
    from bot.handlers.game.voting_helpers import create_game_results_for_winners

    session, game, players, holder = env
    config = holder["config"]
    mocker.patch("bot.handlers.game.commands.get_config", return_value=config)
    mocker.patch("bot.handlers.game.commands.asyncio.sleep", new_callable=AsyncMock)
    last_game = _result(session, game, players, created_at=NOW)
    create_game_results_for_winners(
        [(players[1].id, players[1])], [last_game.day + 1], game.id, last_game.year, session,
    )
    await run_tiebreaker(
        SimpleNamespace(effective_chat=SimpleNamespace(id=game.chat_id, send_message=AsyncMock())),
        SimpleNamespace(db_session=session, game=game), players, last_game.year,
    )
    assert len(session.exec(select(GameResult)).all()) == 3
    assert can_open_table(session, game.id, TODAY, config.constants, NOW) == (
        True, "success", (last_game.year, last_game.day),
    )


def test_result_without_created_at_closes_window(env):
    session, game, players, holder = env
    _result(session, game, players, with_created=False)
    assert can_open_table(session, game.id, TODAY, holder["config"].constants, NOW)[:2] == (
        False, "window_closed")


def test_tables_per_day_limit(env):
    session, game, players, holder = env
    _result(session, game, players, created_at=NOW)
    _table(session, game, players, status="spun")
    constants = holder["config"].constants
    assert can_open_table(session, game.id, TODAY, constants, NOW)[:2] == (False, "table_limit")
    holder["config"] = _config(roulette_tables_per_day=2)
    assert can_open_table(session, game.id, TODAY, holder["config"].constants, NOW)[0] is True


def test_single_open_table(env):
    session, game, players, holder = env
    _result(session, game, players, created_at=NOW)
    ok, reason, table = open_table(session, game.id, players[0].id, TODAY, NOW)
    assert (ok, reason) == (True, "success")
    assert (table.opened_year, table.opened_day, table.status) == (YEAR, TODAY_DAY, "open")
    assert get_open_table(session, game.id).id == table.id
    holder["config"] = _config(roulette_tables_per_day=5)
    assert open_table(session, game.id, players[1].id, TODAY, NOW)[:2] == (False, "already_open")


def test_open_table_checks_flag_and_registration(env):
    session, game, players, holder = env
    _result(session, game, players, created_at=NOW)
    stranger = TGUser(tg_id=9999, username="x", first_name="X")
    session.add(stranger)
    session.commit()
    session.refresh(stranger)
    assert open_table(session, game.id, stranger.id, TODAY, NOW)[:2] == (False, "not_registered")
    holder["config"] = _config(roulette_enabled=False)
    assert open_table(session, game.id, players[0].id, TODAY, NOW)[:2] == (False, "feature_disabled")


# ---------------------------------------------------------------- spin

def _spin(session, game, number, year=YEAR, day=TODAY_DAY + 1, pay_year=YEAR):
    with patch("bot.handlers.game.roulette_service.secrets.randbelow", return_value=number):
        result = spin_open_table(session, game.id, year, day, pay_year)
    session.commit()
    return result


def _wallet_total(session, game, players):
    return sum(get_balance(session, game.id, p.id) for p in players)


def test_spin_pays_winners_and_returns_remainder(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    _bet(session, game, players[1], table, "n1", 5)
    table_id = table.id
    spin = _spin(session, game, 1)
    assert spin.number == 1 and spin.empty is False
    assert sorted(spin.per_user) == sorted([(players[0].id, 10, 20), (players[1].id, 5, 180)])
    assert spin.house_net == 15 - 200
    assert spin.loser_ids == []
    assert get_balance(session, game.id, players[0].id) == 110
    assert get_balance(session, game.id, players[1].id) == 100 - 5 + 180
    session.expire_all()
    table = session.get(RouletteTable, table_id)
    assert table.status == "spun" and table.result_number == 1
    assert (table.total_staked, table.total_paid, table.reserve) == (15, 200, 0)
    assert (table.spin_year, table.spin_day) == (YEAR, TODAY_DAY + 1)
    # банк: 1000 - 185 (резерв) + remainder (15 + 185 - 200 = 0)
    assert _bank(session, game) == BANK - 185


def test_spin_fills_bets_by_user_aggregating_taps(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    _bet(session, game, players[0], table, "red")
    _bet(session, game, players[0], table, "even")
    _bet(session, game, players[1], table, "black", 5)
    spin = _spin(session, game, 1)
    assert spin.bets_by_user[players[0].id] == {"red": 20, "even": 10}
    assert spin.bets_by_user[players[1].id] == {"black": 5}


def test_spin_zero_takes_outside_bets(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    _bet(session, game, players[1], table, "even", 10)
    spin = _spin(session, game, 0)
    assert spin.number == 0
    assert sorted(spin.loser_ids) == sorted([players[0].id, players[1].id])
    assert spin.house_net == 20
    assert _bank(session, game) == BANK + 20


def test_spin_net_zero_player_is_not_loser(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    _bet(session, game, players[0], table, "black", 10)
    spin = _spin(session, game, 3)
    assert spin.per_user == [(players[0].id, 20, 20)]
    assert spin.loser_ids == []


def test_spin_payout_year_and_bet_year_differ(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    _spin(session, game, 1, year=2027, day=1, pay_year=2027)
    win = session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.reason == "roulette_win")).one()
    assert (win.year, win.amount) == (2027, 20)
    bet = session.exec(select(PidorCoinTransaction).where(
        PidorCoinTransaction.reason == "roulette_bet")).one()
    assert bet.year == 2026


def test_spin_empty_table_cancels_silently(env):
    session, game, players, _ = env
    table = _table(session, game, players)
    table_id = table.id
    spin = _spin(session, game, 5)
    assert spin.empty is True and spin.number is None
    session.expire_all()
    assert session.get(RouletteTable, table_id).status == "cancelled"
    assert get_last_numbers(session, game.id) == []
    assert _bank(session, game) == BANK


def test_spin_without_open_table_returns_none_and_is_idempotent(env):
    session, game, players, _ = env
    assert _spin(session, game, 5) is None
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    assert _spin(session, game, 1) is not None
    assert _spin(session, game, 1) is None
    assert get_balance(session, game.id, players[0].id) == 110


def test_spin_works_with_flag_off(env):
    session, game, players, holder = env
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "red", 10)
    holder["config"] = _config(roulette_enabled=False)
    assert _spin(session, game, 1).number == 1


def test_last_numbers_only_spun_newest_first(env):
    session, game, players, _ = env
    for n in (7, 0, 12, 30, 5, 22):
        table = _table(session, game, players)
        _bet(session, game, players[0], table, "red", 2)
        _spin(session, game, n)
    cancelled = _table(session, game, players)
    _spin(session, game, 9)
    assert session.get(RouletteTable, cancelled.id).status == "cancelled"
    assert get_last_numbers(session, game.id) == [22, 5, 30, 12, 0]
    assert get_last_numbers(session, game.id, limit=2) == [22, 5]


def test_conservation_invariant_with_random_play(env):
    session, game, players, _ = env
    rng = random.Random(42)
    fields = sorted(ALL_FIELDS)
    for chip_player in players[:3]:
        _set_chip(session, game, chip_player, 2)
    total_before = _wallet_total(session, game, players) + BANK
    for _round in range(8):
        table = _table(session, game, players)
        for _ in range(12):
            player = rng.choice(players[:3])
            code = rng.choice(fields)
            place_bet(session, game.id, player.id, table.id, code, TODAY)
            if rng.random() < 0.15:
                withdraw_bets(session, game.id, rng.choice(players[:3]).id, table.id)
        session.expire_all()
        on_table = sum(b.amount for b in session.exec(
            select(RouletteBet).where(RouletteBet.table_id == table.id)).all())
        reserve = session.get(RouletteTable, table.id).reserve
        assert _wallet_total(session, game, players) + _bank(session, game) + on_table + reserve == total_before
        number = rng.randrange(37)
        _spin(session, game, number)
        assert session.get(RouletteTable, table.id).reserve == 0
        assert _bank(session, game) >= 0
        assert _wallet_total(session, game, players) + _bank(session, game) == total_before


def test_get_roulette_reserve_counts_only_open_tables(env):
    session, game, players, _ = env
    assert get_roulette_reserve(session, game.id) == 0
    old = _table(session, game, players, status="spun", reserve=0)
    assert old.status == "spun"
    table = _table(session, game, players)
    _bet(session, game, players[0], table, "n5", 5)
    assert get_roulette_reserve(session, game.id) == 175
    _spin(session, game, 5)
    assert get_roulette_reserve(session, game.id) == 0
