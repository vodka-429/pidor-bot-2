"""Tests for the «должник» Telegram tag."""
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import Session, SQLModel, create_engine, select
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

from bot.app.models import STATUS_TAG_DEBTOR as DEBTOR_TAG, CoinCredit, Game, GamePlayer, TGUser
from bot.handlers.game.credit_service import get_unmarked_debtor_ids
from bot.handlers.game.telegram_title_service import sync_status_tags

CHAT_ID = -1001
DAY = date(2026, 6, 15)


@pytest.fixture
def tag_session():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        game = Game(chat_id=CHAT_ID)
        user = TGUser(tg_id=777, username="debtor", first_name="Debtor")
        session.add(game)
        session.add(user)
        session.commit()
        link = GamePlayer(game_id=game.id, user_id=user.id, is_active=True)
        credit = CoinCredit(
            game_id=game.id, user_id=user.id, rate_bp=2100, term_days=7, principal=10,
            interest=1, opened_date=DAY, due_on=DAY, overdue_since=DAY,
        )
        session.add(link)
        session.add(credit)
        session.commit()
        yield session, game, link, credit


def _member(status=ChatMemberStatus.MEMBER, tag="", custom_title="", can_be_edited=False):
    return SimpleNamespace(
        status=status, tag=tag, custom_title=custom_title, can_be_edited=can_be_edited,
    )


def _bot(member, can_manage_tags=True):
    bot = MagicMock()
    bot.id = 999

    async def get_chat_member(chat_id, user_id):
        if user_id == bot.id:
            return SimpleNamespace(can_manage_tags=can_manage_tags)
        return member

    bot.get_chat_member = AsyncMock(side_effect=get_chat_member)
    bot.set_chat_member_tag = AsyncMock()
    bot.set_chat_administrator_custom_title = AsyncMock()
    return bot


def _repay(session, credit):
    credit.status = "repaid"
    session.add(credit)
    session.commit()


@pytest.mark.asyncio
async def test_tag_is_set_for_member_and_previous_remembered(tag_session):
    session, game, link, _ = tag_session
    bot = _bot(_member(tag="Старый"))

    await sync_status_tags(bot, CHAT_ID, session, game.id)

    bot.set_chat_member_tag.assert_awaited_once_with(chat_id=CHAT_ID, user_id=777, tag=DEBTOR_TAG)
    session.refresh(link)
    assert (link.status_tag, link.status_tag_previous) == (DEBTOR_TAG, "Старый")


@pytest.mark.asyncio
async def test_tag_is_set_for_editable_admin(tag_session):
    session, game, link, _ = tag_session
    bot = _bot(_member(ChatMemberStatus.ADMINISTRATOR, can_be_edited=True))

    await sync_status_tags(bot, CHAT_ID, session, game.id)

    bot.set_chat_administrator_custom_title.assert_awaited_once_with(
        chat_id=CHAT_ID, user_id=777, custom_title=DEBTOR_TAG,
    )
    session.refresh(link)
    assert link.status_tag == DEBTOR_TAG


@pytest.mark.asyncio
@pytest.mark.parametrize("member, can_manage_tags", [
    (_member(ChatMemberStatus.OWNER), True),
    (_member(ChatMemberStatus.ADMINISTRATOR, can_be_edited=False), True),
    (_member(), False),
])
async def test_tag_not_possible(tag_session, member, can_manage_tags):
    session, game, link, _ = tag_session
    bot = _bot(member, can_manage_tags)

    await sync_status_tags(bot, CHAT_ID, session, game.id)

    bot.set_chat_member_tag.assert_not_awaited()
    bot.set_chat_administrator_custom_title.assert_not_awaited()
    session.refresh(link)
    assert (link.status_tag, link.status_tag_visible) == (None, False)


@pytest.mark.asyncio
async def test_manually_removed_tag_is_hung_again(tag_session):
    session, game, link, _ = tag_session
    link.status_tag = DEBTOR_TAG
    link.status_tag_previous = "Старый"
    session.add(link)
    session.commit()
    bot = _bot(_member(tag=""))

    await sync_status_tags(bot, CHAT_ID, session, game.id)

    bot.set_chat_member_tag.assert_awaited_once_with(chat_id=CHAT_ID, user_id=777, tag=DEBTOR_TAG)
    session.refresh(link)
    assert link.status_tag_previous == "Старый"


@pytest.mark.asyncio
async def test_bought_title_returns_after_repayment(tag_session):
    session, game, link, credit = tag_session
    link.telegram_title = "Барон"
    session.add(link)
    session.commit()
    await sync_status_tags(_bot(_member(tag="Барон")), CHAT_ID, session, game.id)
    session.refresh(link)
    assert link.status_tag_previous is None
    _repay(session, credit)

    bot = _bot(_member(tag=DEBTOR_TAG))
    await sync_status_tags(bot, CHAT_ID, session, game.id)

    bot.set_chat_member_tag.assert_awaited_once_with(chat_id=CHAT_ID, user_id=777, tag="Барон")
    session.refresh(link)
    assert link.status_tag is None
    assert session.exec(select(GamePlayer)).first().telegram_title == "Барон"


@pytest.mark.asyncio
async def test_failed_removal_is_retried(tag_session):
    session, game, link, credit = tag_session
    link.status_tag = DEBTOR_TAG
    session.add(link)
    _repay(session, credit)
    bot = _bot(_member(tag=DEBTOR_TAG))
    bot.set_chat_member_tag.side_effect = TelegramError("nope")

    await sync_status_tags(bot, CHAT_ID, session, game.id)
    session.refresh(link)
    assert link.status_tag == DEBTOR_TAG

    bot.set_chat_member_tag.side_effect = None
    await sync_status_tags(bot, CHAT_ID, session, game.id)
    session.refresh(link)
    assert link.status_tag is None
    bot.set_chat_member_tag.assert_awaited_with(chat_id=CHAT_ID, user_id=777, tag="")


@pytest.mark.asyncio
@pytest.mark.parametrize("promoted", [
    _member(ChatMemberStatus.OWNER),
    _member(ChatMemberStatus.ADMINISTRATOR, can_be_edited=False),
])
async def test_promoted_debtor_keeps_cleanup_pending_and_gets_the_mark(tag_session, promoted):
    session, game, link, credit = tag_session
    await sync_status_tags(_bot(_member()), CHAT_ID, session, game.id)
    assert get_unmarked_debtor_ids(session, game.id) == set()

    await sync_status_tags(_bot(promoted), CHAT_ID, session, game.id)

    session.refresh(link)
    assert (link.status_tag, link.status_tag_visible) == (DEBTOR_TAG, False)
    assert get_unmarked_debtor_ids(session, game.id) == {credit.user_id}

    _repay(session, credit)
    await sync_status_tags(_bot(promoted), CHAT_ID, session, game.id)
    session.refresh(link)
    assert link.status_tag == DEBTOR_TAG

    demoted = _bot(_member(tag=DEBTOR_TAG))
    await sync_status_tags(demoted, CHAT_ID, session, game.id)
    demoted.set_chat_member_tag.assert_awaited_once_with(chat_id=CHAT_ID, user_id=777, tag="")
    session.refresh(link)
    assert link.status_tag is None
