"""Участковый и тюрьма: сроки, пул розыгрыша, назначение, посадка, залог, запреты и плашки."""
import importlib.util
import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

from bot.app.models import (
    ChatBank,
    CoinCredit,
    CoinDuel,
    Game,
    GamePlayer,
    DoubleChancePurchase,
    GamePlayerEffect,
    GameResult,
    GiveCoinsClick,
    JailSentence,
    OfficerTerm,
    PidorCoinTransaction,
    RouletteBet,
    RouletteTable,
    TGUser,
)
from bot.handlers.game import duel_service, jail_service
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.config import ChatConfig, GameConstants
from bot.handlers.game.credit_service import (
    get_action_block,
    get_unmarked_debtor_ids,
    open_credit,
    repay_credit,
)
from bot.handlers.game.deposit_service import is_deposit_arrested, open_deposit
from bot.handlers.game.duel_service import create_duel, format_duels_block, resolve_duels_for_day
from bot.handlers.game.economy_pilot_service import execute_coin_rain, validate_telegram_title
from bot.handlers.game.reroll_service import execute_reroll
from bot.handlers.game.roulette_service import open_table, place_bet
from bot.handlers.game.selection_service import select_winner_with_effects
from bot.handlers.game.shop_service import buy_double_chance, buy_immunity, process_purchase
from bot.handlers.game.telegram_title_service import sync_status_tags
from bot.handlers.game.toast_service import execute_toast
from bot.handlers.game.transfer_service import can_transfer, execute_transfer

CHAT_ID = -1001
YEAR = 2026
TODAY = date(2026, 6, 17)  # среда
MONDAY = date(2026, 6, 15)
NOW = datetime(2026, 6, 17, 9, 0)  # UTC naive
FAR = datetime(2099, 1, 1)
DAY_OF_YEAR = TODAY.timetuple().tm_yday

CONFIG_MODULES = (
    "jail_service", "credit_service", "deposit_service", "duel_service", "transfer_service",
    "toast_service", "economy_pilot_service", "roulette_service", "reroll_service", "shop_service",
)


@pytest.fixture
def config(mocker):
    config = ChatConfig(
        chat_id=CHAT_ID,
        constants=GameConstants(
            jail_enabled=True, credit_enabled=True, deposit_enabled=True, duel_enabled=True,
            roulette_enabled=True, coin_rain_enabled=True,
        ),
    )
    for module in CONFIG_MODULES:
        mocker.patch(f"bot.handlers.game.{module}.get_config_by_game_id", return_value=config)
    mocker.patch("bot.handlers.game.credit_service.get_key_rate", return_value=21.0)
    mocker.patch("bot.handlers.game.deposit_service.get_key_rate", return_value=21.0)
    mocker.patch("bot.handlers.game.shop_service.calculate_commission_amount", return_value=1)
    return config


@pytest.fixture
def db(config):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=CHAT_ID)
        session.add(game)
        session.commit()
        players = []
        for index in range(5):
            player = TGUser(tg_id=5000 + index, username=f"p{index}", first_name=f"P{index}")
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
            session.add(PidorCoinTransaction(
                game_id=game.id, user_id=player.id, amount=100, year=YEAR, reason="pidor_win",
                created_at=datetime(2026, 1, 10),
            ))
            players.append(player)
        session.add(ChatBank(game_id=game.id, balance=500))
        session.commit()
        yield SimpleNamespace(session=session, game=game, players=players, config=config)


def _sentence(db, player, reason="duel", jailed_on=TODAY, expires_at=FAR, **kwargs):
    sentence = JailSentence(
        game_id=db.game.id, user_id=player.id, officer_id=db.players[0].id, reason=reason,
        jailed_on=jailed_on, created_at=NOW - (TODAY - jailed_on), expires_at=expires_at, **kwargs,
    )
    db.session.add(sentence)
    db.session.commit()
    db.session.refresh(sentence)
    return sentence


def _draw(db, day=TODAY, at=NOW):
    result = GameResult(
        game_id=db.game.id, winner_id=db.players[0].id, year=day.year, day=day.timetuple().tm_yday,
        created_at=at,
    )
    db.session.add(result)
    db.session.commit()
    return result


def _officer(db, player, week=MONDAY):
    if not db.session.exec(select(GameResult)).first():
        _draw(db, TODAY - timedelta(days=1), NOW - timedelta(hours=20))
    term = OfficerTerm(game_id=db.game.id, user_id=player.id, week_start=week, score=1, started_at=NOW)
    db.session.add(term)
    db.session.commit()
    return term


def _duel(db, challenger, target, day=DAY_OF_YEAR, status="pending", created_at=NOW, created_day=None):
    duel = CoinDuel(
        game_id=db.game.id, challenger_id=challenger.id, target_id=target.id, created_year=YEAR,
        created_day=created_day or day, year=YEAR, day=day, challenger_stake=2, target_stake=2,
        status=status, created_at=created_at,
    )
    db.session.add(duel)
    db.session.commit()
    db.session.refresh(duel)
    return duel


def _overdue(db, player, **kwargs):
    values = dict(
        game_id=db.game.id, user_id=player.id, rate_bp=2100, term_days=7, principal=10, interest=1,
        opened_date=MONDAY, due_on=MONDAY, overdue_since=MONDAY,
    )
    values.update(kwargs)
    credit = CoinCredit(**values)
    db.session.add(credit)
    db.session.commit()
    db.session.refresh(credit)
    return credit


def _wallet(db, player):
    return get_balance(db.session, db.game.id, player.id)


def _bank(db):
    return db.session.exec(select(ChatBank)).first().balance


def _transaction(db, player, reason, created_at, amount=-1):
    db.session.add(PidorCoinTransaction(
        game_id=db.game.id, user_id=player.id, amount=amount, year=YEAR, reason=reason,
        created_at=created_at,
    ))
    db.session.commit()


# ─── Срок и пул розыгрыша ────────────────────────────────────────────────────

def test_split_and_finish_skip_exactly_one_draw(db):
    prisoner = db.players[1]
    sentence = _sentence(db, prisoner)

    draw, excluded = jail_service.split_draw_players(db.session, db.game.id, db.players, NOW)
    assert prisoner.id not in [p.id for p in draw] and excluded == {prisoner.id}

    served = jail_service.finish_draw(db.session, db.game.id, excluded, YEAR, DAY_OF_YEAR, NOW)
    db.session.commit()

    assert served == [prisoner.id]
    db.session.refresh(sentence)
    assert (sentence.release_reason, sentence.skipped_day) == ("served", DAY_OF_YEAR)
    draw, excluded = jail_service.split_draw_players(db.session, db.game.id, db.players, NOW)
    assert prisoner.id in [p.id for p in draw] and excluded == set()


def test_jailed_during_draw_pauses_stays_until_next_draw(db):
    _, excluded = jail_service.split_draw_players(db.session, db.game.id, db.players, NOW)
    sentence = _sentence(db, db.players[1])

    assert jail_service.finish_draw(db.session, db.game.id, excluded, YEAR, DAY_OF_YEAR, NOW) == []
    db.session.refresh(sentence)
    assert sentence.released_at is None


def test_sentence_expires_without_draws(db):
    _sentence(db, db.players[1], expires_at=NOW + timedelta(hours=72))
    player_id = db.players[1].id

    before = NOW + timedelta(hours=71)
    after = NOW + timedelta(hours=73)
    assert jail_service.get_active_sentence(db.session, db.game.id, player_id, before) is not None
    assert jail_service.get_active_sentence(db.session, db.game.id, player_id, after) is None


def test_disabled_flag_frees_everyone(db):
    _sentence(db, db.players[1])
    db.config.constants.jail_enabled = False

    assert jail_service.get_active_sentence(db.session, db.game.id, db.players[1].id) is None
    assert get_action_block(db.session, db.game.id, db.players[1].id, "open") is None


def test_all_jailed_play(db):
    for index, player in enumerate(db.players[:2]):
        _sentence(db, player, jailed_on=TODAY - timedelta(days=index))

    draw, excluded = jail_service.split_draw_players(db.session, db.game.id, db.players[:2], NOW)

    assert draw == db.players[:2]
    assert excluded == {p.id for p in db.players[:2]}


@pytest.mark.parametrize("year", [2026, 2028])
def test_december_31_in_moscow_keeps_all_players_and_releases_prisoners(db, year):
    midnight = datetime(year, 12, 30, 21)  # 00:00 МСК 31 декабря
    day = date(year, 12, 31).timetuple().tm_yday
    prisoners = db.players[1:4]
    sentences = [
        _sentence(db, player, reason=reason, jailed_on=date(year, 12, 29))
        for player, reason in zip(prisoners, ("duel", "credit", "admin"))
    ]
    before, _ = jail_service.split_draw_players(db.session, db.game.id, db.players, midnight - timedelta(seconds=1))
    assert before == [db.players[0], db.players[4]]

    pool, serving = jail_service.split_draw_players(db.session, db.game.id, db.players, midnight)
    assert pool == db.players
    assert serving == {p.id for p in prisoners}
    assert all(s.released_at is None for s in sentences)
    assert not jail_service.get_reroll_excluded_ids(db.session, db.game.id, year, day, midnight)

    served = jail_service.finish_draw(db.session, db.game.id, serving, year, day, midnight)
    db.session.commit()
    assert set(served) == serving
    for sentence in sentences:
        assert (sentence.release_reason, sentence.released_at) == ("served", midnight)
        assert (sentence.skipped_year, sentence.skipped_day) == (None, None)


@pytest.mark.parametrize("year", [2026, 2028])
def test_can_buy_double_chance_for_prisoner_on_december_31_but_not_from_jail(db, year):
    today = date(year, 12, 30)
    buyer, prisoner = db.players[1:3]
    _draw(db, today, datetime(year, 12, 30, 8))
    _sentence(db, prisoner, jailed_on=today)

    assert buy_double_chance(db.session, db.game.id, prisoner.id, buyer.id, year, today)[1] == "jailed"
    assert buy_immunity(db.session, db.game.id, buyer.id, prisoner.id, year, today)[1] == "year_end"
    assert _wallet(db, prisoner) == _wallet(db, buyer) == 100
    assert buy_double_chance(db.session, db.game.id, buyer.id, prisoner.id, year, today)[0]
    purchase = db.session.exec(select(DoubleChancePurchase)).one()
    assert (purchase.target_id, purchase.year, purchase.day) == (
        prisoner.id, year, date(year, 12, 31).timetuple().tm_yday,
    )
    assert _wallet(db, buyer) == 100 - db.config.constants.double_chance_price
    assert _wallet(db, prisoner) == 100


@pytest.mark.parametrize("played, skipped", [(False, TODAY), (True, TODAY + timedelta(days=1))])
def test_skipped_draw_depends_on_todays_result(db, played, skipped):
    prisoner = db.players[1]
    _sentence(db, prisoner)
    if played:
        db.session.add(GameResult(
            game_id=db.game.id, winner_id=db.players[2].id, year=YEAR, day=DAY_OF_YEAR,
        ))
        db.session.commit()

    def _skips(value):
        return jail_service.is_skipping_day(
            db.session, db.game.id, prisoner.id, value.year, value.timetuple().tm_yday, TODAY,
        )

    assert _skips(skipped) is True
    assert _skips(skipped + timedelta(days=1)) is False


def test_skipped_draw_on_new_year(db):
    _sentence(db, db.players[1])
    new_year_eve = date(2026, 12, 31)
    db.session.add(GameResult(game_id=db.game.id, winner_id=db.players[2].id, year=2026, day=365))
    db.session.commit()

    assert jail_service.is_skipping_day(
        db.session, db.game.id, db.players[1].id, 2027, 1, new_year_eve,
    ) is True


def test_no_immunity_or_double_chance_for_prisoner(db):
    buyer, prisoner = db.players[1], db.players[2]
    _sentence(db, prisoner)
    db.session.add(GameResult(game_id=db.game.id, winner_id=buyer.id, year=YEAR, day=DAY_OF_YEAR))
    db.session.commit()

    assert buy_immunity(db.session, db.game.id, buyer.id, prisoner.id, YEAR, TODAY)[1] == "target_jailed"
    assert buy_double_chance(
        db.session, db.game.id, buyer.id, prisoner.id, YEAR, TODAY,
    )[1] == "target_jailed"
    assert _wallet(db, buyer) == 100


def test_reroll_skips_prisoners_and_served(db, mocker):
    served, sitting = db.players[1], db.players[2]
    _sentence(
        db, served, jailed_on=TODAY - timedelta(days=1), released_at=NOW,
        skipped_year=YEAR, skipped_day=DAY_OF_YEAR,
    )
    _sentence(db, sitting)
    excluded = jail_service.get_reroll_excluded_ids(db.session, db.game.id, YEAR, DAY_OF_YEAR, NOW)
    assert excluded == {served.id, sitting.id}

    db.session.add(GameResult(
        game_id=db.game.id, winner_id=db.players[3].id, year=YEAR, day=DAY_OF_YEAR,
    ))
    db.session.commit()
    select_winner = mocker.patch(
        "bot.handlers.game.selection_service.select_winner_with_effects",
        return_value=MagicMock(
            winner=db.players[4], all_protected=False, had_immunity=False,
        ),
    )
    mocker.patch("bot.handlers.game.reroll_service.check_and_award_achievements", return_value=[])

    execute_reroll(
        db.session, db.game.id, YEAR, DAY_OF_YEAR, db.players[0].id, db.players, TODAY,
        excluded_ids=excluded,
    )

    pool = select_winner.call_args.args[2]
    assert [p.id for p in pool] == [db.players[0].id, db.players[3].id, db.players[4].id]


def test_birthday_double_chance_and_protection_do_not_return_prisoner(db):
    free, prisoner = db.players[0], db.players[1]
    _sentence(db, prisoner)
    prisoner.birth_month, prisoner.birth_day = TODAY.month, TODAY.day
    db.session.add(prisoner)
    db.session.add(DoubleChancePurchase(
        game_id=db.game.id, buyer_id=free.id, target_id=prisoner.id, year=YEAR, day=DAY_OF_YEAR,
    ))
    for player in db.players[2:]:
        db.session.add(GamePlayerEffect(
            game_id=db.game.id, user_id=player.id, immunity_year=YEAR, immunity_day=DAY_OF_YEAR,
            immunity_buyer_id=player.id,
        ))
    db.session.commit()
    draw, _ = jail_service.split_draw_players(db.session, db.game.id, db.players, NOW)

    for _ in range(30):
        result = select_winner_with_effects(
            db.session, db.game.id, draw, TODAY, True, birthday_multiplier=4,
        )
        assert result.winner.id == free.id
        assert result.birthday_players == []


# ─── Участковый ──────────────────────────────────────────────────────────────

def test_activity_is_one_point_per_category_per_day(db):
    player, target = db.players[1], db.players[2]
    yesterday = datetime(2026, 6, 16, 12, 0)
    for reason in ("shop_immunity", "shop_prediction", "toast_to_3", "coin_rain"):
        _transaction(db, player, reason, yesterday)
    _transaction(db, player, "duel_stake", yesterday)
    _transaction(db, player, "command_execution", yesterday, amount=1)
    _transaction(db, player, "command_execution", yesterday, amount=1)
    _duel(db, player, target, created_at=yesterday)
    db.session.add(GiveCoinsClick(
        game_id=db.game.id, user_id=player.id, year=YEAR, day=167, is_winner=False, amount=1,
        created_at=yesterday,
    ))
    table = RouletteTable(game_id=db.game.id, opener_id=target.id, opened_year=YEAR, opened_day=167)
    db.session.add(table)
    db.session.commit()
    db.session.add(RouletteBet(
        table_id=table.id, user_id=player.id, field="red", amount=2, year=YEAR, created_at=yesterday,
    ))
    db.session.commit()

    activity = jail_service.calc_activity(db.session, db.game.id, TODAY)

    # запуск, покупка, дуэль, кнопка, казино; цели дуэли очка нет
    assert activity == {player.id: (5, 1)}


@pytest.mark.parametrize("created_at, counted", [
    (datetime(2026, 6, 9, 20, 59), False),  # 09.06 23:59 МСК - раньше окна
    (datetime(2026, 6, 9, 21, 0), True),    # 10.06 00:00 МСК
    (datetime(2026, 6, 16, 20, 59), True),  # 16.06 23:59 МСК
    (datetime(2026, 6, 16, 21, 0), False),  # сегодня по МСК
])
def test_activity_window_uses_moscow_days(db, created_at, counted):
    _transaction(db, db.players[1], "shop_immunity", created_at)

    assert bool(jail_service.calc_activity(db.session, db.game.id, TODAY)) is counted


def _activity(db, player, *days):
    for day in days:
        _transaction(db, player, "shop_immunity", datetime(2026, 6, day, 12, 0))


def _rotate(db, today=TODAY, excluded=frozenset()):
    rotation = jail_service.rotate_officer(db.session, db.game.id, today, excluded, NOW)
    db.session.commit()
    return rotation


def test_most_active_player_becomes_officer_once_a_week(db):
    _activity(db, db.players[1], 14, 15, 16)
    _activity(db, db.players[2], 16)

    assert _rotate(db).officer_id == db.players[1].id
    assert _rotate(db) is None


def test_tie_is_broken_by_active_days(db):
    _activity(db, db.players[1], 15, 16)
    _transaction(db, db.players[2], "shop_immunity", datetime(2026, 6, 16, 12, 0))
    _transaction(db, db.players[2], "command_execution", datetime(2026, 6, 16, 12, 0), amount=1)

    assert _rotate(db).officer_id == db.players[1].id


def test_empty_week_has_no_officer(db):
    assert _rotate(db) is None
    assert jail_service.get_officer(db.session, db.game.id, NOW) is None


def test_no_two_terms_in_a_row(db):
    _officer(db, db.players[1], week=MONDAY - timedelta(days=7))
    _activity(db, db.players[1], 14, 15, 16)
    _activity(db, db.players[2], 16)

    assert _rotate(db).officer_id == db.players[2].id


def test_officer_who_lost_powers_is_replaced(db):
    fired = db.players[1]
    _officer(db, fired)
    _activity(db, fired, 14, 15, 16)
    _activity(db, db.players[2], 16)
    _overdue(db, fired)
    assert jail_service.get_officer(db.session, db.game.id, NOW) is None

    rotation = _rotate(db)

    assert (rotation.removed_id, rotation.officer_id) == (fired.id, db.players[2].id)


def test_just_released_player_is_not_appointed(db):
    _activity(db, db.players[1], 16)

    assert _rotate(db, excluded={db.players[1].id}) is None


# ─── Посадка ─────────────────────────────────────────────────────────────────

def _jail(db, target, reason="duel", officer=None, today=TODAY):
    return jail_service.jail_player(
        db.session, db.game.id, (officer or db.players[0]).id, target.id, reason, today, NOW,
    )[1]


def test_officer_jails_duel_challenger_once_per_draw(db):
    officer, challenger, target, other = db.players[:4]
    _officer(db, officer)
    duel = _duel(db, challenger, target)
    _duel(db, other, officer)

    assert _jail(db, challenger, officer=target) == "not_officer"
    assert _jail(db, target) == "no_reason"
    assert _jail(db, challenger) == "success"
    sentence = db.session.exec(select(JailSentence)).one()
    assert (sentence.duel_id, sentence.expires_at) == (duel.id, NOW + timedelta(hours=72))
    assert _jail(db, other) == "draw_limit"


@pytest.mark.parametrize("rotate", [False, True])
def test_last_minute_arrest_does_not_consume_the_next_draw(db, rotate):
    old, new, challenger, target = db.players[:4]
    term = _officer(db, old)
    _duel(db, challenger, target)
    assert _jail(db, challenger) == "success"
    later = NOW + timedelta(seconds=13)
    assert jail_service.finish_draw(
        db.session, db.game.id, {challenger.id}, YEAR, DAY_OF_YEAR, later,
    ) == [challenger.id]
    draw = _draw(db, TODAY, later)
    if rotate:
        term.ended_at = later
        db.session.commit()
        _officer(db, new)
    current = new if rotate else old
    accused = old if rotate else new
    _duel(db, accused, target, day=DAY_OF_YEAR + 1, created_day=DAY_OF_YEAR)
    ok, _, sentence = jail_service.jail_player(
        db.session, db.game.id, current.id, accused.id, "duel", TODAY, later + timedelta(hours=4),
    )
    assert ok and sentence.officer_draw_id == draw.id
    assert [s.jailed_on for s in db.session.exec(select(JailSentence)).all()] == [TODAY, TODAY]


@pytest.mark.parametrize("reason", ["bail", "repaid", "expired"])
def test_only_a_main_draw_renews_the_arrest_after_release(db, reason):
    officer, player, other, payer = db.players[:4]
    _officer(db, officer)
    _overdue(db, other)
    if reason == "repaid":
        _overdue(db, player)
        assert _jail(db, player, "credit") == "success"
        assert repay_credit(db.session, db.game.id, player.id, TODAY)[0]
    else:
        _duel(db, player, payer)
        assert _jail(db, player) == "success"
        if reason == "bail":
            assert _bail(db, db.session.exec(select(JailSentence)).one(), payer) == "success"
    draw = db.session.exec(select(GameResult)).one()
    draw.original_winner_id = draw.winner_id
    draw.winner_id = payer.id
    draw.reroll_available = False
    db.session.commit()
    later = NOW + timedelta(days=4)
    assert not jail_service.get_active_sentences(db.session, db.game.id, later)
    for days in (1, 4):
        assert jail_service.jail_player(
            db.session, db.game.id, officer.id, other.id, "credit",
            TODAY + timedelta(days=days), NOW + timedelta(days=days),
        )[1] == "draw_limit"
    _draw(db, TODAY + timedelta(days=4), later)
    assert jail_service.jail_player(
        db.session, db.game.id, officer.id, other.id, "credit", TODAY + timedelta(days=4), later,
    )[0]


def test_legacy_arrests_only_consume_the_draw_they_followed(db):
    officer, first, second = db.players[:3]
    _officer(db, officer)
    _sentence(db, first, released_at=NOW)
    _overdue(db, second)
    assert _jail(db, second, "credit") == "draw_limit"
    _draw(db, TODAY, NOW + timedelta(seconds=13))
    assert jail_service.jail_player(
        db.session, db.game.id, officer.id, second.id, "credit", TODAY, NOW + timedelta(minutes=1),
    )[0]


def test_officer_and_roulette_share_the_same_draw_across_the_new_year(db):
    from sqlalchemy import null
    from bot.handlers.game.roulette_service import can_open_table

    first = TODAY.replace(month=12, day=30)
    first_at = NOW.replace(month=12, day=30)
    next_year = first + timedelta(days=2)
    draw = _draw(db, first, first_at)
    # Зачёт пропущенного дня и чужой чат не начинают игру.
    db.session.add(GameResult(
        game_id=db.game.id, winner_id=db.players[2].id, year=first.year,
        day=draw.day + 1, created_at=null(),
    ))
    another = Game(chat_id=CHAT_ID - 1)
    db.session.add(another)
    db.session.flush()
    db.session.add(GameResult(
        game_id=another.id, winner_id=db.players[1].id, year=next_year.year, day=1,
    ))
    db.session.commit()

    def check(expected):
        free = jail_service.available_officer_draw(db.session, db.game.id)
        assert free.id == expected.id
        assert can_open_table(
            db.session, db.game.id, next_year, db.config.constants, first_at + timedelta(days=2),
        ) == (True, "success", (free.year, free.day))

    check(draw)
    check(_draw(db, next_year, first_at + timedelta(days=2)))


def test_one_duel_one_sentence(db):
    officer, challenger, target = db.players[:3]
    _officer(db, officer)
    duel = _duel(db, challenger, target)
    _sentence(db, challenger, jailed_on=TODAY - timedelta(days=1), released_at=NOW, duel_id=duel.id)

    assert _jail(db, challenger) == "no_reason"


@pytest.mark.parametrize("status, day", [
    ("resolved", DAY_OF_YEAR), ("cancelled", DAY_OF_YEAR), ("pending", DAY_OF_YEAR - 1),
])
def test_finished_or_past_duel_is_no_reason(db, status, day):
    _officer(db, db.players[0])
    _duel(db, db.players[1], db.players[2], day=day, status=status)

    assert _jail(db, db.players[1]) == "no_reason"


@pytest.mark.parametrize("days_ago, expected", [(6, "no_reason"), (7, "success")])
def test_debtor_cooldown(db, days_ago, expected):
    debtor = db.players[1]
    _officer(db, db.players[0])
    _overdue(db, debtor)
    _sentence(
        db, debtor, reason="credit", jailed_on=TODAY - timedelta(days=days_ago), released_at=NOW,
    )

    assert _jail(db, debtor, "credit") == expected


def test_only_overdue_and_not_frozen_debtor_can_be_jailed(db):
    _officer(db, db.players[0])
    _overdue(db, db.players[1], overdue_since=None)
    _overdue(db, db.players[2], frozen_on=MONDAY)

    assert _jail(db, db.players[1], "credit") == "no_reason"
    assert _jail(db, db.players[2], "credit") == "no_reason"


def test_fully_paid_legacy_loan_cannot_consume_the_arrest(db):
    officer, player = db.players[:2]
    _officer(db, officer)
    credit = _overdue(db, player)
    draw = jail_service.available_officer_draw(db.session, db.game.id)
    case = (credit.id, draw.year, draw.day)
    credit.principal_paid = credit.principal
    credit.interest_paid = credit.interest
    db.session.commit()
    assert get_action_block(db.session, db.game.id, player.id, "overdue") is None
    assert jail_service.jail_player(
        db.session, db.game.id, officer.id, player.id, "credit", TODAY, NOW, expected_case=case,
    )[:2] == (False, "stale_case")
    assert jail_service.get_jail_candidates(db.session, db.game.id, TODAY, NOW) == []
    assert jail_service.available_officer_draw(db.session, db.game.id).id == draw.id


def test_expired_unreleased_sentence_does_not_block_new_one(db):
    officer, challenger, target = db.players[:3]
    _officer(db, officer)
    _duel(db, challenger, target)
    old = _sentence(
        db, challenger, jailed_on=TODAY - timedelta(days=5), expires_at=NOW - timedelta(hours=1),
    )

    assert _jail(db, challenger) == "success"
    db.session.refresh(old)
    assert old.release_reason == "expired"


# ─── Залог и выход ───────────────────────────────────────────────────────────

def _bail(db, sentence, payer):
    return jail_service.pay_bail(db.session, db.game.id, sentence.id, payer.id, YEAR, NOW)[1]


def test_bail_moves_coins_to_bank_once(db):
    prisoner, payer = db.players[1], db.players[2]
    sentence = _sentence(db, prisoner)

    assert _bail(db, sentence, prisoner) == "self"
    assert _bail(db, sentence, payer) == "success"
    assert _bail(db, sentence, payer) == "released"

    assert (_wallet(db, payer), _wallet(db, prisoner), _bank(db)) == (90, 100, 510)
    db.session.refresh(sentence)
    assert (sentence.release_reason, sentence.bail_payer_id, sentence.bail_amount) == (
        "bail", payer.id, 10,
    )


def test_bail_restrictions(db):
    debtor_prisoner, jailed_payer, overdue_payer, poor = db.players[1:5]
    credit_sentence = _sentence(db, debtor_prisoner, reason="credit")
    assert _bail(db, credit_sentence, poor) == "not_bailable"

    sentence = _sentence(db, jailed_payer, jailed_on=TODAY - timedelta(days=1))
    other = _sentence(db, db.players[0], jailed_on=TODAY - timedelta(days=2))
    assert _bail(db, other, jailed_payer) == "payer_jailed"
    _overdue(db, overdue_payer)
    assert _bail(db, sentence, overdue_payer) == "payer_overdue"
    _transaction(db, poor, "seed", NOW, amount=-95)
    assert _bail(db, sentence, poor) == "insufficient_funds"
    assert _bank(db) == 500


def test_full_repayment_frees_the_debtor(db):
    debtor = db.players[1]
    _overdue(db, debtor)
    sentence = _sentence(db, debtor, reason="credit")

    assert repay_credit(db.session, db.game.id, debtor.id, TODAY)[1] == "repaid"

    db.session.refresh(sentence)
    assert sentence.release_reason == "repaid"


# ─── Запреты ─────────────────────────────────────────────────────────────────

def _call(db, action):
    s, gid = db.session, db.game.id
    me, other = db.players[1], db.players[2]
    actions = {
        "purchase": lambda: process_purchase(s, gid, me.id, 3, YEAR, "shop_prediction")[1],
        "immunity": lambda: buy_immunity(s, gid, me.id, me.id, YEAR, TODAY)[1],
        "double": lambda: buy_double_chance(s, gid, me.id, me.id, YEAR, TODAY)[1],
        "duel": lambda: create_duel(s, gid, me.id, other.id, 2, TODAY)[1],
        "roulette_open": lambda: open_table(s, gid, me.id, TODAY)[1],
        "roulette_bet": lambda: place_bet(s, gid, me.id, 1, "red", TODAY)[1],
        "transfer": lambda: can_transfer(s, gid, me.id, YEAR, DAY_OF_YEAR)[1],
        "deposit": lambda: open_deposit(s, gid, me.id, 50, 7, TODAY)[1],
        "rain": lambda: execute_coin_rain(s, gid, me.id, db.players, YEAR, DAY_OF_YEAR)[1],
        "credit": lambda: open_credit(s, gid, me.id, 10, 7, TODAY)[1],
    }
    return actions[action]()


@pytest.mark.parametrize("action", [
    "purchase", "immunity", "double", "duel", "roulette_open", "roulette_bet", "transfer",
    "deposit", "rain", "credit",
])
def test_prisoner_is_blocked(db, action):
    _sentence(db, db.players[1])

    assert _call(db, action) == "jailed"
    assert _wallet(db, db.players[1]) == 100


@pytest.mark.parametrize("action", ["transfer", "toast", "reroll"])
def test_prisoner_cannot_execute(db, action):
    me, other = db.players[1], db.players[2]
    _sentence(db, me)
    calls = {
        "transfer": lambda: execute_transfer(db.session, db.game.id, me.id, other.id, 10, YEAR, DAY_OF_YEAR),
        "toast": lambda: execute_toast(db.session, db.game.id, me.id, other.id, YEAR),
        "reroll": lambda: execute_reroll(
            db.session, db.game.id, YEAR, DAY_OF_YEAR, me.id, db.players, TODAY,
        ),
    }

    with pytest.raises(ValueError, match="jailed"):
        calls[action]()


def test_allowed_without_flag(db):
    _sentence(db, db.players[1])
    db.config.constants.jail_enabled = False

    assert _call(db, "purchase") == "success"


def test_officer_cannot_challenge_but_can_be_challenged(db):
    officer = db.players[1]
    _officer(db, officer)
    _transaction(db, officer, "seed", NOW, amount=100)

    assert create_duel(db.session, db.game.id, officer.id, db.players[2].id, 2, TODAY)[1] == "officer"
    assert create_duel(db.session, db.game.id, db.players[3].id, officer.id, 2, TODAY)[1] == "success"


def test_jailed_target_cannot_be_challenged_until_release(db):
    challenger, target = db.players[1:3]
    _transaction(db, target, "seed", NOW, amount=200)
    sentence = _sentence(db, target, reason="admin")
    args = (db.session, db.game.id, challenger.id, target.id, 20, TODAY)
    assert create_duel(*args)[1] == "target_jailed"
    assert not db.session.exec(select(CoinDuel)).all()
    assert (_wallet(db, challenger), _wallet(db, target)) == (100, 300)

    assert jail_service.pay_bail(db.session, db.game.id, sentence.id, db.players[3].id, YEAR, NOW)[0]
    assert create_duel(*args)[0]


@pytest.mark.parametrize("role,reason", [("challenger", "duel"), ("target", "credit"), ("both", "admin")])
def test_only_duels_with_prisoners_are_refunded_once(db, mocker, role, reason):
    _, challenger, target, other, rival = db.players
    challenger.username = "A&B"
    _transaction(db, target, "seed", NOW, amount=200)
    _transaction(db, rival, "seed", NOW, amount=100)
    _, _, cancelled = create_duel(db.session, db.game.id, challenger.id, target.id, 20, TODAY)
    _, _, played = create_duel(db.session, db.game.id, other.id, rival.id, 10, TODAY)
    assert (_wallet(db, challenger), _wallet(db, target)) == (80, 240)
    if role in ("challenger", "both"):
        _sentence(db, challenger, reason=reason)
    if role in ("target", "both"):
        _sentence(db, target, reason=reason)
    roll = mocker.patch.object(duel_service, "roll_die", side_effect=[6, 1])
    mocker.patch.object(duel_service, "calculate_commission_amount", return_value=2)
    args = (db.session, db.game.id, YEAR, DAY_OF_YEAR + 1, YEAR)
    results = resolve_duels_for_day(*args)
    db.session.commit()

    assert results == [cancelled, played]
    assert cancelled.status == "cancelled" and cancelled.resolved_at is not None
    assert cancelled.winner_id is cancelled.challenger_roll is cancelled.target_roll is None
    assert cancelled.commission == 0
    assert played.status == "resolved" and played.winner_id == other.id and roll.call_count == 2
    assert (_wallet(db, challenger), _wallet(db, target), _bank(db)) == (100, 300, 502)
    text = format_duels_block(db.session, results)
    assert "A&amp;B" in text and "p2" in text and "ставки вернули" in text.lower()
    assert text.count("🎲") == 2 and "None" not in text
    assert resolve_duels_for_day(*args) == []
    refunds = db.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "duel_refund")).all()
    assert sorted(tx.amount for tx in refunds) == [20, 60]


@pytest.mark.parametrize("enabled", [False, True])
def test_disabled_jail_or_expired_sentence_does_not_block_or_cancel_duel(db, mocker, enabled):
    challenger, target = db.players[1:3]
    mocker.patch.object(jail_service, "datetime", wraps=datetime).utcnow.return_value = NOW
    _transaction(db, target, "seed", NOW, amount=100)
    _sentence(db, target, reason="admin", expires_at=NOW if enabled else FAR)
    db.config.constants.jail_enabled = enabled
    _, _, duel = create_duel(db.session, db.game.id, challenger.id, target.id, 10, TODAY)
    mocker.patch.object(duel_service, "roll_die", side_effect=[2, 5])
    mocker.patch.object(duel_service, "calculate_commission_amount", return_value=1)
    resolve_duels_for_day(db.session, db.game.id, YEAR, DAY_OF_YEAR + 1, YEAR)
    assert duel.status == "resolved" and duel.winner_id == target.id


@pytest.mark.parametrize("bail", [False, True])
def test_officer_can_arrest_own_challenger_and_bail_saves_the_duel(db, mocker, bail):
    officer, challenger, payer = db.players[:3]
    mocker.patch.object(jail_service, "datetime", wraps=datetime).utcnow.return_value = NOW
    _officer(db, officer)
    _transaction(db, officer, "seed", NOW, amount=200)
    _, _, duel = create_duel(db.session, db.game.id, challenger.id, officer.id, 20, TODAY)
    assert _jail(db, challenger) == "success"
    assert duel.status == "pending" and _wallet(db, officer) == 240
    sentence = db.session.exec(select(JailSentence)).one()
    if bail:
        assert jail_service.pay_bail(db.session, db.game.id, sentence.id, payer.id, YEAR, NOW)[0]
    roll = mocker.patch.object(duel_service, "roll_die", side_effect=[6, 1])
    mocker.patch.object(duel_service, "calculate_commission_amount", return_value=2)
    resolve_duels_for_day(db.session, db.game.id, YEAR, DAY_OF_YEAR + 1, YEAR)
    db.session.commit()
    if bail:
        assert duel.status == "resolved" and duel.winner_id == challenger.id
        assert _wallet(db, challenger) == 158 and _bank(db) == 500 + db.config.constants.jail_bail_price + 2
    else:
        roll.assert_not_called()
        assert duel.status == "cancelled" and _wallet(db, challenger) == 100
        assert _wallet(db, officer) == 300 and _bank(db) == 500


@pytest.mark.parametrize("wallet", [0, 5])
def test_refund_releases_deposit_and_returns_only_wallet_part_in_original_year(db, mocker, wallet):
    challenger, target = db.players[1:3]
    today = TODAY.replace(month=12, day=31)
    tomorrow = today + timedelta(days=1)
    _transaction(db, challenger, "adjustment", NOW, amount=-50)
    _transaction(db, target, "seed", NOW, amount=wallet)
    _, _, deposit = open_deposit(db.session, db.game.id, target.id, 100, 7, today)
    before_bank = _bank(db)
    _, _, duel = create_duel(db.session, db.game.id, challenger.id, target.id, 10, today)
    assert duel.target_deposit_part == duel.target_stake - wallet > 0
    assert is_deposit_arrested(db.session, deposit, tomorrow)
    _sentence(db, target, reason="admin", jailed_on=today)
    args = (db.session, db.game.id, tomorrow.year, 1, tomorrow.year)
    roll = mocker.patch.object(duel_service, "roll_die", side_effect=AssertionError("unexpected roll"))
    resolve_duels_for_day(*args)
    db.session.rollback()
    assert duel.status == "pending" and is_deposit_arrested(db.session, deposit, tomorrow)
    assert (_wallet(db, challenger), _wallet(db, target)) == (40, 0)
    resolve_duels_for_day(*args)
    db.session.commit()
    roll.assert_not_called()
    assert not is_deposit_arrested(db.session, deposit, tomorrow) and deposit.status == "open"
    assert (_wallet(db, challenger), _wallet(db, target), _bank(db)) == (50, wallet, before_bank)
    refunds = db.session.exec(select(PidorCoinTransaction).where(PidorCoinTransaction.reason == "duel_refund")).all()
    assert all(tx.year == today.year for tx in refunds) and sum(tx.amount for tx in refunds) == 10 + wallet


@pytest.mark.parametrize("title", ["зек", "Участковый", "должник"])
def test_status_titles_are_reserved(title):
    with pytest.raises(ValueError, match="reserved"):
        validate_telegram_title(title)


# ─── Плашки ──────────────────────────────────────────────────────────────────

class _Chat:
    """Бот, который помнит тег участника."""

    def __init__(self, tag="", status=ChatMemberStatus.MEMBER):
        self.tag = tag
        self.status = status
        self.bot = MagicMock()
        self.bot.id = 999
        self.bot.get_chat_member = AsyncMock(side_effect=self._member)
        self.bot.set_chat_member_tag = AsyncMock(side_effect=self._set)

    async def _member(self, chat_id, user_id):
        if user_id == self.bot.id:
            return SimpleNamespace(can_manage_tags=True)
        return SimpleNamespace(status=self.status, tag=self.tag, custom_title=self.tag, can_be_edited=False)

    async def _set(self, chat_id, user_id, tag):
        self.tag = tag


async def _sync(db, chat, player):
    await sync_status_tags(chat.bot, CHAT_ID, db.session, db.game.id, user_id=player.id)


def _link(db, player):
    link = db.session.exec(select(GamePlayer).where(GamePlayer.user_id == player.id)).one()
    db.session.refresh(link)
    return link


@pytest.mark.asyncio
async def test_tag_priority_keeps_the_original_tag(db):
    player = db.players[1]
    chat = _Chat(tag="Старый")
    credit = _overdue(db, player)
    await _sync(db, chat, player)
    assert chat.tag == "должник"

    sentence = _sentence(db, player, reason="credit")
    await _sync(db, chat, player)
    assert chat.tag == "зек"
    assert get_unmarked_debtor_ids(db.session, db.game.id) == {player.id}

    sentence.released_at = NOW
    db.session.add(sentence)
    db.session.commit()
    await _sync(db, chat, player)
    assert chat.tag == "должник"

    credit.status = "repaid"
    db.session.add(credit)
    db.session.commit()
    await _sync(db, chat, player)
    assert chat.tag == "Старый"
    link = _link(db, player)
    assert (link.status_tag, link.status_tag_previous) == (None, None)


@pytest.mark.asyncio
async def test_officer_tag_returns_bought_title_when_flag_is_off(db):
    officer = db.players[1]
    link = _link(db, officer)
    link.telegram_title = "Барон"
    db.session.add(link)
    db.session.commit()
    _officer(db, officer)
    chat = _Chat(tag="Барон")

    await sync_status_tags(chat.bot, CHAT_ID, db.session, db.game.id)
    assert chat.tag == "участковый"

    db.config.constants.jail_enabled = False
    await sync_status_tags(chat.bot, CHAT_ID, db.session, db.game.id)
    assert chat.tag == "Барон"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR])
async def test_owner_and_uneditable_admin_get_no_tag(db, status):
    player = db.players[1]
    _sentence(db, player)
    chat = _Chat(status=status)

    await _sync(db, chat, player)

    chat.bot.set_chat_member_tag.assert_not_awaited()
    chat.bot.set_chat_administrator_custom_title.assert_not_called()
    assert _link(db, player).status_tag_visible is False


@pytest.mark.asyncio
async def test_failed_tag_is_retried(db):
    player = db.players[1]
    _sentence(db, player)
    chat = _Chat()
    chat.bot.set_chat_member_tag.side_effect = TelegramError("nope")
    await _sync(db, chat, player)
    assert _link(db, player).status_tag is None

    chat.bot.set_chat_member_tag.side_effect = chat._set
    await _sync(db, chat, player)
    assert chat.tag == "зек"


@pytest.mark.asyncio
async def test_inactive_debtor_loses_stale_jail_tag(db):
    player = db.players[1]
    _overdue(db, player)
    link = _link(db, player)
    link.is_active = False
    link.status_tag = "зек"
    link.status_tag_visible = True
    link.status_tag_previous = "Старый"
    db.session.add(link)
    db.session.commit()
    chat = _Chat(tag="зек")

    await _sync(db, chat, player)

    assert chat.tag == "Старый"
    link = _link(db, player)
    assert (link.status_tag, link.status_tag_visible) == (None, False)

    link.is_active = True
    db.session.add(link)
    db.session.commit()
    await _sync(db, chat, player)
    assert chat.tag == "должник"
    assert _link(db, player).status_tag_previous == "Старый"


# ─── Миграция ────────────────────────────────────────────────────────────────

def test_migration_transfers_debtor_tags(db):
    path = os.path.join(
        os.path.dirname(__file__), "..", "..", "..", "migrations", "versions", "x9y0z1a2b3c4_add_jail.py",
    )
    spec = importlib.util.spec_from_file_location("jail_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    tagged, clean = db.players[1], db.players[2]
    _overdue(db, tagged, tag_applied=True, tag_visible=True, previous_tag="Старый")
    _overdue(db, clean)

    db.session.connection().execute(text(migration.TRANSFER_DEBTOR_TAGS_SQL))
    db.session.commit()

    link = _link(db, tagged)
    assert (link.status_tag, link.status_tag_visible, link.status_tag_previous) == (
        "должник", True, "Старый",
    )
    assert _link(db, clean).status_tag is None


# ─── Админский арест ─────────────────────────────────────────────────────────

def _arrest(db, admin, targets, today=TODAY, now=NOW):
    return jail_service.jail_by_admin(
        db.session, db.game.id, admin.id, [p.id for p in targets], today, now,
    )


def test_admin_arrest_jails_batch_without_spending_officer_limit(db):
    admin, officer, challenger, target = db.players[:4]
    _officer(db, officer)
    _duel(db, challenger, target)

    success, code, sentences = _arrest(db, admin, [admin, target, target])

    assert (success, code) == (True, "success")
    assert [(s.user_id, s.officer_id, s.reason) for s in sentences] == [
        (admin.id, admin.id, "admin"), (target.id, admin.id, "admin"),
    ]
    assert all(s.expires_at == NOW + timedelta(hours=72) for s in sentences)
    assert jail_service.available_officer_draw(db.session, db.game.id) is not None
    assert jail_service.jail_player(
        db.session, db.game.id, officer.id, challenger.id, "duel", TODAY, NOW,
    )[1] == "success"
    assert jail_service.get_active_sentence(db.session, db.game.id, target.id, NOW) is not None


def test_admin_arrest_works_after_officer_jailing(db):
    officer, challenger, other = db.players[:3]
    _officer(db, officer)
    _duel(db, challenger, other)
    jail_service.jail_player(db.session, db.game.id, officer.id, challenger.id, "duel", TODAY, NOW)

    success, _, sentences = _arrest(db, db.players[3], [challenger, other])

    assert success
    assert [s.user_id for s in sentences] == [other.id]


@pytest.mark.parametrize("days, code", [(0, "admin_cooldown"), (6, "admin_cooldown"), (7, "success")])
def test_admin_arrest_cooldown(db, days, code):
    admin = db.players[0]
    assert _arrest(db, admin, [db.players[1]])[0]

    result = _arrest(
        db, admin, [db.players[2]], TODAY + timedelta(days=days), NOW + timedelta(days=days),
    )

    assert result[1] == code
    assert jail_service.get_admin_arrest_next_date(
        db.session, db.game.id, TODAY,
    ) is not None


def test_admin_arrest_refusals(db):
    admin, one = db.players[0], db.players[1]
    link = _link(db, db.players[2])
    link.is_active = False
    db.session.add(link)
    db.session.commit()
    _sentence(db, one)

    assert _arrest(db, admin, [])[1] == "admin_empty"
    assert _arrest(db, db.players[2], [admin])[1] == "not_registered"
    assert _arrest(db, admin, [one, db.players[2]])[1] == "admin_nobody"
    db.config.constants.jail_admin_max_targets = 1
    assert _arrest(db, admin, db.players[3:])[1] == "admin_too_many"
    db.config.constants.jail_enabled = False
    assert _arrest(db, admin, [db.players[3]])[1] == "feature_disabled"
    assert len(db.session.exec(select(JailSentence)).all()) == 1


def test_admin_arrest_skips_jailed_and_replaces_expired(db):
    admin, sitting, expired = db.players[:3]
    _sentence(db, sitting)
    old = _sentence(db, expired, jailed_on=TODAY - timedelta(days=4), expires_at=NOW)

    success, _, sentences = _arrest(db, admin, [sitting, expired])

    assert success and [s.user_id for s in sentences] == [expired.id]
    db.session.refresh(old)
    assert old.release_reason == "expired"


def test_admin_arrest_of_everyone_still_leaves_a_draw(db):
    db.config.constants.jail_admin_max_targets = 5
    _officer(db, db.players[1])
    assert _arrest(db, db.players[0], db.players)[0]

    draw, excluded = jail_service.split_draw_players(db.session, db.game.id, db.players, NOW)

    assert draw == db.players and excluded == {p.id for p in db.players}
    assert jail_service.get_officer(db.session, db.game.id, NOW) is None
    assert jail_service.get_admin_targets(db.session, db.game.id, NOW) == []
    served = jail_service.finish_draw(db.session, db.game.id, excluded, YEAR, DAY_OF_YEAR, NOW)
    assert sorted(served) == sorted(p.id for p in db.players)


def test_admin_sentence_is_bailable_and_not_closed_by_repayment(db):
    admin, debtor, payer = db.players[:3]
    _overdue(db, debtor)
    sentence = _arrest(db, admin, [debtor])[2][0]

    jail_service.release_on_repay(db.session, db.game.id, debtor.id, NOW)
    db.session.commit()
    db.session.refresh(sentence)
    assert sentence.released_at is None

    assert jail_service.pay_bail(
        db.session, db.game.id, sentence.id, debtor.id, YEAR, NOW,
    )[1] == "self"
    assert jail_service.pay_bail(
        db.session, db.game.id, sentence.id, admin.id, YEAR, NOW,
    )[1] == "success"
    assert (_wallet(db, admin), _bank(db)) == (90, 510)


def test_admin_arrest_does_not_start_debtor_cooldown(db):
    admin, debtor = db.players[:2]
    _overdue(db, debtor)
    _sentence(db, debtor, reason="admin", released_at=NOW)

    candidates = jail_service.get_jail_candidates(db.session, db.game.id, TODAY, NOW)

    assert [(c.user_id, c.reason) for c in candidates] == [(debtor.id, "credit")]


def test_officer_draw_limit_is_unique_in_db(db):
    draw = _draw(db)
    _sentence(db, db.players[1], officer_draw_id=draw.id, released_at=NOW)
    _sentence(db, db.players[2], reason="admin")
    _sentence(db, db.players[3], reason="admin")

    with pytest.raises(IntegrityError):
        _sentence(db, db.players[4], reason="credit", jailed_on=TODAY + timedelta(days=1), officer_draw_id=draw.id)


def _migration(name):
    path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "migrations", "versions", name)
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _insert_sentence(connection, user_id, reason, day="2026-06-17", released=None):
    connection.execute(text(
        "INSERT INTO jailsentence (game_id, user_id, officer_id, reason, jailed_on, created_at,"
        " expires_at, released_at, bail_amount) VALUES (1, :user_id, 1, :reason, :day,"
        " '2026-06-17 09:00:00', '2099-01-01 00:00:00', :released, 0)"
    ), {"user_id": user_id, "reason": reason, "day": day, "released": released})


@pytest.fixture
def admin_schema():
    jail = _migration("x9y0z1a2b3c4_add_jail.py")
    admin = _migration("y0z1a2b3c4d5_add_admin_arrest.py")
    assert admin.down_revision == jail.revision

    with create_engine("sqlite://").connect() as connection:
        for table in ("game", "tguser", "coinduel", "gameresult"):
            connection.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
        connection.execute(text(
            "CREATE TABLE coincredit (id INTEGER PRIMARY KEY, game_id INTEGER, user_id INTEGER,"
            " tag_applied BOOLEAN, tag_visible BOOLEAN, previous_tag VARCHAR)"
        ))
        connection.execute(text("CREATE TABLE gameplayer (game_id INTEGER, user_id INTEGER)"))
        with Operations.context(MigrationContext.configure(connection)):
            jail.upgrade()
            admin.upgrade()

            yield connection, admin


def test_admin_arrest_migration_upgrade_and_downgrade(admin_schema):
    connection, admin = admin_schema
    _insert_sentence(connection, 1, "duel")
    _insert_sentence(connection, 2, "admin")
    _insert_sentence(connection, 3, "admin")
    for user_id, reason in ((4, "credit"), (1, "admin")):  # лимит дня и двойной срок
        with pytest.raises(IntegrityError):
            _insert_sentence(connection, user_id, reason)

    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        admin.downgrade()
    assert connection.execute(text("SELECT COUNT(*) FROM jailsentence")).scalar() == 3

    connection.execute(text("DELETE FROM jailsentence WHERE reason = 'admin'"))
    _insert_sentence(connection, 2, "duel", day="2026-06-16", released="2026-06-16 10:00:00")
    _insert_sentence(connection, 2, "duel", day="2026-06-15", released="2026-06-15 10:00:00")
    admin.downgrade()
    with pytest.raises(IntegrityError):
        _insert_sentence(connection, 5, "admin")

@pytest.mark.parametrize("second_arrest", [False, True])
def test_draw_migration_preserves_history_and_guards_downgrade(admin_schema, second_arrest):
    connection, admin = admin_schema
    migration = _migration("z1a2b3c4d5e6_bind_actions_to_draws.py")
    assert migration.down_revision == admin.revision
    connection.execute(text("INSERT INTO gameresult (id) VALUES (10), (11)"))
    _insert_sentence(connection, 1, "duel", released="2026-06-17 10:00:00")
    _insert_sentence(connection, 2, "admin")
    migration.upgrade()

    assert connection.execute(text("SELECT result_sent_at FROM gameresult WHERE id = 10")).scalar() is None
    assert connection.execute(text("SELECT officer_draw_id FROM jailsentence")).scalars().all() == [None, None]
    connection.execute(text("UPDATE jailsentence SET officer_draw_id = 10 WHERE reason = 'duel'"))
    with pytest.raises(IntegrityError):
        _insert_sentence(connection, 2, "admin")  # Сохраняется частичный индекс на действующий срок.
    _insert_sentence(connection, 3, "credit", day="2026-06-17" if second_arrest else "2026-06-18")
    with pytest.raises(IntegrityError):
        connection.execute(text("UPDATE jailsentence SET officer_draw_id = 10 WHERE reason = 'credit'"))
    connection.execute(text("UPDATE jailsentence SET officer_draw_id = 11 WHERE reason = 'credit'"))
    if second_arrest:
        with pytest.raises(RuntimeError, match="Cannot downgrade"):
            migration.downgrade()
        assert connection.execute(text("SELECT COUNT(*) FROM jailsentence WHERE officer_draw_id IS NOT NULL")).scalar() == 2
    else:
        migration.downgrade()
        with pytest.raises(IntegrityError):
            _insert_sentence(connection, 4, "duel")
    assert connection.execute(text("SELECT COUNT(*) FROM jailsentence")).scalar() == 3
