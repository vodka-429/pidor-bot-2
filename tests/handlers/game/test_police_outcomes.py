"""Tests for police call outcomes: normal, caught, ignored, shakedown."""
import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import func
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import (
    ChatBank,
    CoinDeposit,
    CoinDuel,
    Game,
    GamePlayer,
    PidorCoinTransaction,
    PoliceCall,
    TGUser,
)
from bot.handlers.game import changelog_service
from bot.handlers.game.coin_service import get_balance
from bot.handlers.game.config import (
    ChatConfig,
    GameConstants,
    police_outcomes_enabled,
)
from bot.handlers.game.deposit_service import open_deposit
from bot.handlers.game.duel_service import (
    POLICE_OUTCOME_CAUGHT,
    POLICE_OUTCOME_IGNORED,
    POLICE_OUTCOME_NORMAL,
    POLICE_OUTCOME_SHAKEDOWN,
    PoliceResult,
    call_police,
    choose_police_outcome,
    create_duel,
    format_police_announcement_html,
    get_police_cooldown_end,
    resolve_duels_for_day,
)
from bot.handlers.game.shop_service import get_shop_items
from bot.handlers.game.text_static import format_days_ru, police_shop_description

YEAR = 2026
TODAY = date(2026, 6, 15)          # day 166
TOMORROW_DAY = 167
SEED = [100, 100, 100, 100, 100, 100]
CHOOSE = "bot.handlers.game.duel_service.choose_police_outcome"


@pytest.fixture
def session_env():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=-1001)
        session.add(game)
        session.commit()
        session.refresh(game)
        players = []
        for index, amount in enumerate(SEED):
            player = TGUser(tg_id=5000 + index, username=f"p{index}", first_name=f"P{index}")
            session.add(player)
            session.commit()
            session.refresh(player)
            session.add(GamePlayer(game_id=game.id, user_id=player.id, is_active=True))
            session.add(PidorCoinTransaction(
                game_id=game.id, user_id=player.id, amount=amount, year=YEAR, reason="seed",
            ))
            players.append(player)
        session.add(ChatBank(game_id=game.id, balance=500))
        session.commit()
        config = ChatConfig(chat_id=-1001, constants=GameConstants(
            duel_enabled=True, deposit_enabled=True,
        ))
        with patch(
            "bot.handlers.game.duel_service.get_config_by_game_id", return_value=config,
        ), patch(
            "bot.handlers.game.deposit_service.get_config_by_game_id", return_value=config,
        ), patch(
            "bot.handlers.game.deposit_service.get_key_rate", return_value=21.0,
        ), patch(
            "bot.handlers.game.duel_service.calculate_commission_amount",
            side_effect=lambda amount: max(1, amount // 10),
        ), patch(
            "bot.handlers.game.shop_service.calculate_commission_amount",
            side_effect=lambda amount: max(1, amount // 10),
        ):
            yield session, game, players, config


def _bank(session, game):
    return session.exec(select(ChatBank).where(ChatBank.game_id == game.id)).first().balance


def _total_money(session, game):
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


def _wallet(session, game, player):
    return get_balance(session, game.id, player.id)


def _two_duels(session, game, players):
    """Две дуэли: p0 -> p1 и p2 -> p3 (ставка 5, равное богатство => цель не богаче)."""
    # делаем цели богаче
    for index in (1, 3):
        session.add(PidorCoinTransaction(
            game_id=game.id, user_id=players[index].id, amount=50, year=YEAR, reason="seed",
        ))
    session.commit()
    ok1 = create_duel(session, game.id, players[0].id, players[1].id, 5, TODAY)
    ok2 = create_duel(session, game.id, players[2].id, players[3].id, 5, TODAY)
    assert ok1[0] and ok2[0], (ok1, ok2)
    return ok1[2], ok2[2]


def _call(session, game, caller, outcome, day=TODAY):
    with patch(CHOOSE, return_value=outcome):
        return call_police(session, game.id, caller.id, day)


# --- choose_police_outcome ---

@pytest.mark.unit
def test_choose_defaults_to_normal():
    assert choose_police_outcome(GameConstants()) == POLICE_OUTCOME_NORMAL


@pytest.mark.unit
def test_choose_all_zero_and_negative_is_normal():
    c = GameConstants(
        police_weight_normal=0, police_weight_caught=-5,
        police_weight_ignored=0, police_weight_shakedown=-1,
    )
    assert choose_police_outcome(c) == POLICE_OUTCOME_NORMAL


@pytest.mark.unit
@pytest.mark.parametrize("field,outcome", [
    ("police_weight_caught", POLICE_OUTCOME_CAUGHT),
    ("police_weight_ignored", POLICE_OUTCOME_IGNORED),
    ("police_weight_shakedown", POLICE_OUTCOME_SHAKEDOWN),
])
def test_choose_single_positive_weight(field, outcome):
    c = GameConstants(police_weight_normal=0, **{field: 3})
    for _ in range(20):
        assert choose_police_outcome(c) == outcome


@pytest.mark.unit
def test_choose_passes_weights_to_random_choices():
    c = GameConstants(
        police_weight_normal=40, police_weight_caught=20,
        police_weight_ignored=-3, police_weight_shakedown=20,
    )
    with patch("bot.handlers.game.duel_service.random.choices", return_value=["caught"]) as mock:
        assert choose_police_outcome(c) == "caught"
    assert mock.call_args.kwargs["weights"] == [40, 20, 0, 20]


@pytest.mark.unit
def test_police_outcomes_enabled_helper():
    assert not police_outcomes_enabled(GameConstants())
    assert not police_outcomes_enabled(GameConstants(police_weight_normal=0))
    assert police_outcomes_enabled(GameConstants(police_weight_ignored=1))


# --- normal ---

@pytest.mark.unit
def test_normal_outcome_refunds_and_records(session_env):
    session, game, players, _ = session_env
    d1, d2 = _two_duels(session, game, players)
    before = _total_money(session, game)

    success, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_NORMAL)

    assert success and result.outcome == "normal" and result.duels == 2
    assert {d.status for d in session.exec(select(CoinDuel)).all()} == {"cancelled"}
    call = session.exec(select(PoliceCall)).one()
    assert (call.outcome, call.refunded_duels) == ("normal", 2)
    assert _total_money(session, game) == before - 27       # цена 30, комиссия 3 в банк


# --- caught ---

@pytest.mark.unit
def test_caught_splits_burned_with_remainder_by_duel_order(session_env):
    session, game, players, config = session_env
    config.constants.police_price = 30
    d1, d2 = _two_duels(session, game, players)
    # Цена 30, комиссия 3, сгорело 27 -> четыре получателя: 7, 7, 7, 6
    before = _total_money(session, game)
    wallets = [_wallet(session, game, p) for p in players]

    success, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_CAUGHT)

    assert success and result.outcome == "caught"
    assert result.shares == [
        (players[0].id, 7), (players[1].id, 7), (players[2].id, 7), (players[3].id, 6),
    ]
    assert result.amount == 27
    assert result.cooldown_days == 14
    # Ставки вернулись + доля
    assert _wallet(session, game, players[0]) == wallets[0] + 5 + 7
    assert _wallet(session, game, players[3]) == wallets[3] + d2.target_stake + 6
    assert _total_money(session, game) == before
    call = session.exec(select(PoliceCall)).one()
    assert call.outcome == "caught"


@pytest.mark.unit
def test_caught_caller_duelist_is_excluded_from_shares(session_env):
    session, game, players, _ = session_env
    _two_duels(session, game, players)

    _, _, result, _ = _call(session, game, players[0], POLICE_OUTCOME_CAUGHT)

    assert players[0].id not in {user_id for user_id, _ in result.shares}
    assert result.amount == 27
    assert [amount for _, amount in result.shares] == [9, 9, 9]


@pytest.mark.unit
def test_caught_empty_day_burns_and_sets_long_cooldown(session_env):
    session, game, players, _ = session_env
    bank_before = _bank(session, game)

    success, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_CAUGHT)

    assert success and result.duels == 0 and result.shares == [] and result.amount == 0
    assert _bank(session, game) == bank_before + 3
    # 14 дней кулдауна
    ok, reason, _, _ = call_police(session, game.id, players[5].id, date(2026, 6, 28))
    assert not ok and reason == "cooldown:2026-06-29"
    with patch(CHOOSE, return_value=POLICE_OUTCOME_NORMAL):
        ok, _, _, _ = call_police(session, game.id, players[5].id, date(2026, 6, 29))
    assert ok


@pytest.mark.unit
def test_caught_small_burned_still_splits_with_remainder(session_env):
    session, game, players, config = session_env
    config.constants.police_price = 7   # комиссия 1, сгорает 6 - четверо получателей: 2, 2, 1, 1
    _two_duels(session, game, players)
    _, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_CAUGHT)
    assert [a for _, a in result.shares] == [2, 2, 1, 1]


@pytest.mark.unit
def test_caught_burned_less_than_recipients_skips_zero(session_env):
    session, game, players, config = session_env
    config.constants.police_price = 2   # комиссия 1, сгорает 1
    _two_duels(session, game, players)

    _, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_CAUGHT)

    assert result.shares == [(players[0].id, 1)]
    assert result.amount == 1
    text = format_police_announcement_html(session, "caller", result)
    assert "+0" not in text


@pytest.mark.unit
def test_cooldown_is_seven_days_after_normal(session_env):
    session, game, players, _ = session_env
    _call(session, game, players[5], POLICE_OUTCOME_NORMAL)
    ok, reason, _, _ = call_police(session, game.id, players[5].id, date(2026, 6, 21))
    assert not ok and reason == "cooldown:2026-06-22"
    assert get_police_cooldown_end(session, game.id, players[5].id, 7, 2) == date(2026, 6, 22)


# --- ignored ---

@pytest.mark.unit
def test_ignored_keeps_duels_and_blocks_new_ones(session_env):
    session, game, players, _ = session_env
    d1, d2 = _two_duels(session, game, players)
    wallets = [_wallet(session, game, p) for p in players]
    bank_before = _bank(session, game)

    success, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_IGNORED)

    assert success and result.outcome == "ignored" and result.duels == 0
    assert {d.status for d in session.exec(select(CoinDuel)).all()} == {"pending"}
    assert [_wallet(session, game, p) for p in players[:4]] == wallets[:4]
    assert _wallet(session, game, players[5]) == wallets[5] - 30
    assert _bank(session, game) == bank_before + 3
    call = session.exec(select(PoliceCall)).one()
    assert (call.outcome, call.refunded_duels) == ("ignored", 0)

    # Дуэли разыгрываются
    with patch("bot.handlers.game.duel_service.secrets.randbelow", side_effect=[5, 0, 5, 0]):
        duels = resolve_duels_for_day(session, game.id, YEAR, TOMORROW_DAY, YEAR)
    session.commit()
    assert len(duels) == 2 and {d.status for d in duels} == {"resolved"}

    # Новая дуэль - свой код ошибки; повторный звонок - already_called
    ok, reason, _ = create_duel(session, game.id, players[4].id, players[1].id, 5, TODAY)
    assert (ok, reason) == (False, "police_called")
    assert call_police(session, game.id, players[4].id, TODAY)[1] == "already_called"


@pytest.mark.unit
def test_other_outcomes_block_with_police_on_duty(session_env):
    session, game, players, _ = session_env
    _call(session, game, players[5], POLICE_OUTCOME_SHAKEDOWN)
    session.add(PidorCoinTransaction(
        game_id=game.id, user_id=players[1].id, amount=50, year=YEAR, reason="seed",
    ))
    session.commit()
    ok, reason, _ = create_duel(session, game.id, players[0].id, players[1].id, 5, TODAY)
    assert (ok, reason) == (False, "police_on_duty")


# --- shakedown ---

@pytest.mark.unit
def test_shakedown_moves_all_stakes_to_bank(session_env):
    session, game, players, _ = session_env
    d1, d2 = _two_duels(session, game, players)
    stakes = d1.challenger_stake + d1.target_stake + d2.challenger_stake + d2.target_stake
    bank_before = _bank(session, game)
    before = _total_money(session, game)

    success, _, result, _ = _call(session, game, players[0], POLICE_OUTCOME_SHAKEDOWN)

    assert success and result.outcome == "shakedown" and result.duels == 2
    # Банк: прежний + комиссия 3 + все ставки (в том числе звонившего-дуэлянта)
    assert _bank(session, game) == bank_before + 3 + stakes
    assert {d.status for d in session.exec(select(CoinDuel)).all()} == {"cancelled"}
    assert {uid for uid, _, _ in result.seizures} == {p.id for p in players[:4]}
    assert all(not closed for _, _, closed in result.seizures)
    assert _total_money(session, game) == before - 27
    call = session.exec(select(PoliceCall)).one()
    assert (call.outcome, call.refunded_duels) == ("shakedown", 2)


@pytest.mark.unit
def test_shakedown_empty_day(session_env):
    session, game, players, _ = session_env
    bank_before = _bank(session, game)
    _, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_SHAKEDOWN)
    assert result.duels == 0 and result.seizures == []
    assert _bank(session, game) == bank_before + 3
    text = format_police_announcement_html(session, "caller", result)
    assert "Звонок впустую" in text


def _deposit_duel(session, game, players):
    """p1 кладёт всё на вклад (100), p4 вызывает: недостача уходит на арест вклада."""
    ok, reason, deposit = open_deposit(session, game.id, players[1].id, 100, 7, date(2026, 6, 8))
    assert (ok, reason) == (True, "success")
    session.add(PidorCoinTransaction(
        game_id=game.id, user_id=players[1].id, amount=10, year=YEAR, reason="seed",
    ))
    session.commit()
    # богатство p1 110 против 100 - ставка 20 -> 22: кошелёк 10 + вклад 12
    ok, reason, duel = create_duel(session, game.id, players[4].id, players[1].id, 20, TODAY)
    assert ok, reason
    assert duel.target_deposit_part > 0
    return deposit, duel


@pytest.mark.unit
def test_shakedown_closes_arrested_deposit(session_env):
    session, game, players, _ = session_env
    deposit, duel = _deposit_duel(session, game, players)
    part = duel.target_deposit_part
    wallet_part = duel.target_stake - part
    interest = deposit.interest
    body = deposit.amount
    before = _total_money(session, game)
    wallet_before = _wallet(session, game, players[1])
    bank_before = _bank(session, game)

    _, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_SHAKEDOWN)

    session.refresh(deposit)
    assert deposit.status == "collected"
    assert _wallet(session, game, players[1]) == wallet_before + (body - part)
    assert _bank(session, game) == bank_before + 3 + duel.challenger_stake + wallet_part + part + interest
    seized = {uid: (amount, closed) for uid, amount, closed in result.seizures}
    assert seized[players[1].id] == (wallet_part + part, True)
    assert _total_money(session, game) == before - 27
    text = format_police_announcement_html(session, "caller", result)
    assert "(вклад закрыт досрочно)" in text


@pytest.mark.unit
def test_shakedown_skips_deposit_that_is_not_open(session_env):
    session, game, players, _ = session_env
    deposit, duel = _deposit_duel(session, game, players)
    part = duel.target_deposit_part
    deposit.status = "withdrawn"
    session.add(deposit)
    session.commit()
    bank_before = _bank(session, game)

    _, _, result, _ = _call(session, game, players[5], POLICE_OUTCOME_SHAKEDOWN)

    session.refresh(deposit)
    assert deposit.status == "withdrawn"
    assert _bank(session, game) == bank_before + 3 + duel.challenger_stake + (duel.target_stake - part)
    assert all(not closed for _, _, closed in result.seizures)


@pytest.mark.unit
def test_caught_with_deposit_duel_conserves_money(session_env):
    session, game, players, _ = session_env
    deposit, duel = _deposit_duel(session, game, players)
    before = _total_money(session, game)

    _call(session, game, players[5], POLICE_OUTCOME_CAUGHT)

    session.refresh(deposit)
    assert deposit.status == "open"
    assert _total_money(session, game) == before


# --- texts ---

@pytest.mark.unit
def test_announcement_texts_have_no_long_dash_or_tomorrow_and_escape_names(session_env):
    session, game, players, _ = session_env
    players[0].username = None
    players[0].first_name = "<b>Evil</b>"
    session.add(players[0])
    session.commit()
    results = [
        PoliceResult(),
        PoliceResult(outcome="caught", duels=1, amount=7, shares=[(players[0].id, 7)], cooldown_days=14),
        PoliceResult(outcome="caught", duels=0, cooldown_days=14),
        PoliceResult(outcome="caught", duels=1, cooldown_days=14),
        PoliceResult(outcome="ignored", duels=0),
        PoliceResult(outcome="shakedown", duels=1, seizures=[(players[0].id, 50, True), (players[1].id, 10, False)]),
        PoliceResult(outcome="shakedown", duels=0),
    ]
    for result in results:
        text = format_police_announcement_html(session, "caller", result)
        assert "—" not in text
        assert "завтра" not in text.lower()
        assert "<b>Evil</b>" not in text
    caught = format_police_announcement_html(session, "caller", results[1])
    assert "&lt;b&gt;Evil&lt;/b&gt; +7" in caught
    assert "через 14 дней" in caught
    shake = format_police_announcement_html(session, "caller", results[5])
    assert "-50 (вклад закрыт досрочно)" in shake and "-10" in shake
    ignored = format_police_announcement_html(session, "caller", PoliceResult(outcome="ignored", duels=2))
    assert "Разборки в силе." in ignored
    empty = format_police_announcement_html(session, "caller", results[4])
    assert "Да там и пусто." in empty


@pytest.mark.unit
def test_format_days_ru():
    assert [format_days_ru(n) for n in (1, 2, 5, 11, 14, 21, 22)] == [
        "1 день", "2 дня", "5 дней", "11 дней", "14 дней", "21 день", "22 дня",
    ]


@pytest.mark.unit
def test_police_shop_description_depends_on_outcomes():
    plain = police_shop_description(GameConstants())
    rich = police_shop_description(GameConstants(police_weight_shakedown=1))
    assert plain != rich
    assert "Ставки вернут" in plain
    assert "обшмонать" in rich
    for text in (plain, rich):
        assert "—" not in text and "завтра" not in text.lower()


@pytest.mark.unit
def test_shop_item_uses_outcome_aware_description():
    with patch("bot.handlers.game.shop_service.get_config") as mock_config:
        mock_config.return_value = ChatConfig(chat_id=1, constants=GameConstants(
            duel_enabled=True, police_weight_caught=5,
        ))
        items = get_shop_items(1)
    police = [item for item in items if item["callback_data"] == "shop_police"][0]
    assert police["description"] == police_shop_description(GameConstants(police_weight_caught=5))


# --- config ---

@pytest.mark.unit
def test_config_override_for_every_new_key():
    from bot.handlers.game import config as config_module
    keys = {
        "police_weight_normal": 7, "police_weight_caught": 8, "police_weight_ignored": 9,
        "police_weight_shakedown": 11, "police_caught_cooldown_mult": 3,
    }
    global_config = config_module.GlobalConfig(
        enabled_chats=[-1001], defaults=GameConstants(), chat_overrides={-1001: dict(keys)},
    )
    with patch.object(config_module, "_get_global_config", return_value=global_config):
        constants = config_module.get_config(-1001).constants
    for key, value in keys.items():
        assert getattr(constants, key) == value
    defaults_global = config_module.GlobalConfig(
        enabled_chats=[-1001],
        defaults=GameConstants(police_weight_caught=20, police_weight_normal=40),
    )
    with patch.object(config_module, "_get_global_config", return_value=defaults_global):
        constants = config_module.get_config(-1001).constants
    assert (constants.police_weight_normal, constants.police_weight_caught) == (40, 20)


@pytest.mark.unit
def test_example_json_has_new_keys():
    path = Path(__file__).resolve().parents[3] / "game_config.example.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    defaults = data.get("defaults", data)
    for key in (
        "police_weight_normal", "police_weight_caught", "police_weight_ignored",
        "police_weight_shakedown", "police_caught_cooldown_mult",
    ):
        assert key in defaults


# --- changelog ---

@pytest.mark.unit
def test_police_release_visible_only_with_outcomes():
    release = next(r for r in changelog_service.RELEASES if r.id == changelog_service.POLICE_OUTCOMES_RELEASE_ID)
    assert not release.is_enabled(GameConstants(duel_enabled=True))
    assert not release.is_enabled(GameConstants(police_weight_caught=1))
    assert release.is_enabled(GameConstants(duel_enabled=True, police_weight_caught=1))


@pytest.mark.unit
def test_police_changelog_text():
    html = changelog_service.build_police_outcomes_changelog_html(GameConstants())
    assert "через 14 дней" in html
    assert "—" not in html and "завтра" not in html.lower()
    html = changelog_service.build_police_outcomes_changelog_html(
        GameConstants(police_cooldown_days=5, police_caught_cooldown_mult=3)
    )
    assert "через 15 дней" in html


@pytest.mark.unit
def test_coin_duel_changelog_has_no_tomorrow_or_refund_promise():
    html = changelog_service.build_coin_duel_changelog_html(GameConstants())
    assert "завтра" not in html.lower() and "завтраш" not in html.lower()
    assert "ставки вернутся" not in html
