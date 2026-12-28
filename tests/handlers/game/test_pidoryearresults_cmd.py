"""Годовая таблица по результатам одного чата, включая пропуски и дополнительный розыгрыш."""
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import null
from sqlmodel import Session, SQLModel, create_engine, select

from bot.app.models import Game, GameResult, PidorCoinTransaction, TGUser
from bot.handlers.game.commands import pidoryearresults_cmd
from bot.handlers.game.draw_schedule_service import MOSCOW_TZ


@pytest.fixture
def season(mock_update, mock_context, mocker):
    clock = mocker.patch('bot.handlers.game.commands.current_datetime',
                         return_value=datetime(2026, 12, 31, 18, tzinfo=MOSCOW_TZ))
    engine = create_engine('sqlite://')
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        players = [TGUser(tg_id=i, username=name, first_name=name)
                   for i, name in enumerate(('first_one', 'second', 'third'), 1)]
        game = Game(chat_id=mock_update.effective_chat.id, players=players)
        db.add(game)
        db.commit()
        mock_context.db_session = db
        send = mock_update.effective_chat.send_message

        def record(player, day, *, year=2026, chat=game, historical=False):
            result = GameResult(game_id=chat.id, year=year, day=day, winner_id=player.id)
            if historical:
                result.created_at = null()
            db.add(result)

        async def report(year=2026):
            db.commit()
            send.reset_mock()
            mock_update.effective_message.text = f'/pidor{year}@PidorVodkaGay'
            await pidoryearresults_cmd(mock_update, mock_context)
            assert send.await_count > 0
            return '\n'.join(call.args[0] for call in send.await_args_list)

        yield SimpleNamespace(db=db, players=players, clock=clock, record=record, report=report, send=send)
    engine.dispose()


async def test_single_leader_is_not_a_winner_until_the_draw_in_this_chat(season):
    first, second, _ = season.players
    other = Game(chat_id=-200)
    season.db.add(other)
    season.db.flush()
    season.record(first, 363)
    season.record(first, 364)
    season.record(second, 365, chat=other)
    season.record(second, 365, year=2025)

    before = await season.report()
    assert before.startswith(r'*Лидер 2026 года* — first\_one')
    assert 'после розыгрыша 31 декабря' in before
    assert 'Пидор 2026 года' not in before and 'second' not in before

    season.record(second, 365)
    after = await season.report()
    assert after.startswith(r'*Пидор 2026 года* — first\_one\!')
    assert 'после розыгрыша' not in after
    assert r'first\_one — 2' in after and 'second — 1' in after


async def test_no_arbitrary_winner_or_extra_draw_when_leaders_tie(season):
    first, second, third = season.players
    second.username = None
    second.first_name = 'Имя (с точкой.)'
    for day, player in enumerate([first, second, third, first, second], 1):
        season.record(player, day)

    text = await season.report()
    title, table = text.split('Топ\\-50')
    assert 'Лидеры 2026 года' in title and 'Пидор 2026 года' not in title
    assert r'first\_one' in title and r'Имя \(с точкой\.\)' in title and 'third' not in title
    assert table.count(r'*1\.*') == 2 and r'*3\.* third' in table
    assert await season.report() == text
    assert len(season.db.exec(select(GameResult)).all()) == 5
    assert not season.db.exec(select(PidorCoinTransaction)).all()


async def test_historical_tie_and_missed_december_31_have_no_invented_winner(season):
    first, second, _ = season.players
    season.record(first, 364, year=2025)
    missed = await season.report(2025)
    assert 'Лидер 2025 года' in missed and 'Пидор 2025 года' not in missed
    assert '31 декабря' in missed and 'после розыгрыша' not in missed

    season.record(second, 365, year=2025, historical=True)
    tied = await season.report(2025)
    assert 'Ничья' in tied and 'Пидор 2025 года' not in tied
    assert all(name in tied.split('Топ')[0] for name in (r'first\_one', 'second'))

    season.record(second, 366, year=2025, historical=True)
    assert (await season.report(2025)).startswith(r'*Пидор 2025 года* — second\!')


async def test_leap_year_counts_all_wins_but_day_365_is_not_the_final_draw(season):
    first, second, _ = season.players
    season.clock.return_value = season.clock.return_value.replace(year=2028)
    season.record(first, 1, year=2028, historical=True)
    season.record(second, 365, year=2028)
    assert 'Лидеры 2028 года' in await season.report(2028)

    season.record(second, 366, year=2028)
    assert (await season.report(2028)).startswith(r'*Пидор 2028 года* — second\!')


async def test_empty_year_does_not_name_the_caller_as_winner(season):
    assert 'нет результатов' in (await season.report()).lower()


async def test_report_does_not_create_a_game_in_a_new_chat(season, mock_update):
    mock_update.effective_chat.id = -99
    assert 'нет результатов' in (await season.report()).lower()
    assert season.db.exec(select(Game).where(Game.chat_id == -99)).first() is None


async def test_report_lists_all_leaders_even_beyond_top_50_and_fits_telegram(season):
    players = [TGUser(tg_id=1000 + i, first_name=f'Игрок{i:02} ' + '🎲' * 50) for i in range(65)]
    season.db.add_all(players)
    season.db.flush()
    for day, player in enumerate(players, 1):
        season.record(player, day)
    title, table = (await season.report()).split('Топ\\-50')
    for player in players:
        assert title.count(player.first_name) == 1
    assert table.count('Игрок') == 50
    assert season.send.await_count > 1
    for call in season.send.await_args_list:
        assert call.kwargs['parse_mode'] == 'MarkdownV2'
        assert 0 < len(call.args[0].encode('utf-16-le')) // 2 <= 4096
