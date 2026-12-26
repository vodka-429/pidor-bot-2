"""
Работа с Telegram-титулами и тегами участников, включая плашку «должник».
"""
import logging
from typing import Optional

from sqlmodel import select
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

from bot.app.models import CREDIT_STATUS_OPEN, CoinCredit, GamePlayer, TGUser

logger = logging.getLogger(__name__)

# До 16 символов, без emoji (ограничение Telegram)
DEBTOR_TAG = "должник"


async def apply_title(bot, chat_id: int, tg_id: int, member, title: str) -> tuple[str, str]:
    """Return (mode, previous value). mode is admin or member."""
    if member.status == ChatMemberStatus.ADMINISTRATOR:
        previous = getattr(member, "custom_title", None) or ""
        await bot.set_chat_administrator_custom_title(
            chat_id=chat_id,
            user_id=tg_id,
            custom_title=title,
        )
        return "admin", previous

    bot_member = await bot.get_chat_member(chat_id, bot.id)
    if not getattr(bot_member, "can_manage_tags", False):
        raise PermissionError("bot_cannot_manage_tags")
    previous = getattr(member, "tag", None) or ""
    await bot.set_chat_member_tag(
        chat_id=chat_id,
        user_id=tg_id,
        tag=title,
    )
    return "member", previous


async def restore_title(bot, chat_id: int, tg_id: int, mode: str, previous: str) -> None:
    try:
        if mode == "admin":
            await bot.set_chat_administrator_custom_title(
                chat_id=chat_id,
                user_id=tg_id,
                custom_title=previous,
            )
        else:
            await bot.set_chat_member_tag(
                chat_id=chat_id,
                user_id=tg_id,
                tag=previous,
            )
    except TelegramError:
        logger.exception("Failed to restore Telegram title after database failure")


def manual_title_required(member) -> bool:
    return (
        member.status == ChatMemberStatus.OWNER
        or (
            member.status == ChatMemberStatus.ADMINISTRATOR
            and not getattr(member, "can_be_edited", False)
        )
    )


def _current_title(member) -> str:
    field = "custom_title" if member.status in (
        ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER
    ) else "tag"
    return getattr(member, field, None) or ""


def _is_gone(member) -> bool:
    return member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)


def _game_player(db_session, game_id: int, user_id: int) -> Optional[GamePlayer]:
    return db_session.exec(
        select(GamePlayer).where(GamePlayer.game_id == game_id, GamePlayer.user_id == user_id)
    ).first()


async def _hang_tag(bot, chat_id: int, db_session, credit: CoinCredit) -> None:
    link = _game_player(db_session, credit.game_id, credit.user_id)
    user = db_session.get(TGUser, credit.user_id)
    if link is None or not link.is_active or user is None:
        return
    member = await bot.get_chat_member(chat_id, user.tg_id)
    # tag_applied здесь только поднимается: снять повешенное надо, даже если сейчас тега
    # не видно (например, должника сделали админом). Наличие тега по факту - tag_visible.
    if _is_gone(member):
        credit.tag_visible = False
    elif _current_title(member) == DEBTOR_TAG:
        credit.tag_applied = True
        credit.tag_visible = True
    elif manual_title_required(member):
        credit.tag_visible = False
    else:
        try:
            _, previous = await apply_title(bot, chat_id, user.tg_id, member, DEBTOR_TAG)
        except (TelegramError, PermissionError) as error:
            logger.warning("Debtor tag not set for user %s: %s", credit.user_id, error)
            credit.tag_visible = False
        else:
            # Купленный титул вернём из GamePlayer.telegram_title, запоминаем только остальное.
            if not credit.tag_applied and previous and previous not in (DEBTOR_TAG, link.telegram_title):
                credit.previous_tag = previous
            credit.tag_applied = True
            credit.tag_visible = True
    db_session.add(credit)
    db_session.commit()


async def _remove_tag(bot, chat_id: int, db_session, credit: CoinCredit) -> None:
    link = _game_player(db_session, credit.game_id, credit.user_id)
    user = db_session.get(TGUser, credit.user_id)
    if user is not None:
        member = await bot.get_chat_member(chat_id, user.tg_id)
        # Владельцу и нередактируемому админу бот титул не меняет: повторим на следующем розыгрыше.
        if not _is_gone(member) and manual_title_required(member):
            return
        current = _current_title(member)
        # Тег, изменённый руками на другой, не трогаем.
        if not _is_gone(member) and current in ("", DEBTOR_TAG):
            target = (link.telegram_title if link else None) or credit.previous_tag or ""
            if target != current:
                await apply_title(bot, chat_id, user.tg_id, member, target)
    credit.tag_applied = False
    credit.tag_visible = False
    db_session.add(credit)
    db_session.commit()


async def sync_debtor_tags(bot, chat_id: int, db_session, game_id: int, user_id: Optional[int] = None) -> None:
    """
    Повесить тег «должник» всем просроченным и снять у погасивших.

    Вызывается на каждом розыгрыше (это же повтор неудачных попыток и возврат тега, снятого
    руками) и после погашения кнопкой. Ошибка по одному игроку не мешает остальным.
    Не зависит от telegram_title_enabled.
    """
    overdue_query = select(CoinCredit).where(
        CoinCredit.game_id == game_id,
        CoinCredit.status == CREDIT_STATUS_OPEN,
        CoinCredit.overdue_since.is_not(None),
    )
    tagged_query = select(CoinCredit).where(
        CoinCredit.game_id == game_id,
        CoinCredit.tag_applied == True,  # noqa: E712
    )
    if user_id is not None:
        overdue_query = overdue_query.where(CoinCredit.user_id == user_id)
        tagged_query = tagged_query.where(CoinCredit.user_id == user_id)
    overdue = {credit.user_id: credit for credit in db_session.exec(overdue_query).all()}
    stale = [
        credit for credit in db_session.exec(tagged_query).all()
        if not (credit.status == CREDIT_STATUS_OPEN and credit.overdue_since is not None)
    ]

    jobs = []
    for credit in stale:
        current = overdue.get(credit.user_id)
        if current is None:
            jobs.append((_remove_tag, credit))
            continue
        # Старая плашка не снялась, а уже новая просрочка: тег переходит к новому кредиту.
        current.previous_tag = current.previous_tag or credit.previous_tag
        current.tag_applied = True
        credit.tag_applied = False
        db_session.add(current)
        db_session.add(credit)
        db_session.commit()
    jobs.extend((_hang_tag, credit) for credit in overdue.values())

    for job, credit in jobs:
        try:
            await job(bot, chat_id, db_session, credit)
        except Exception as error:
            logger.warning("Debtor tag sync failed in game %s: %s", game_id, error)
            db_session.rollback()
