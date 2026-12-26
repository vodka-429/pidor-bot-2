"""
Работа с Telegram-титулами и тегами участников, включая статусные плашки:
«зек» > «должник» > «участковый». Состояние плашки хранится в GamePlayer.
"""
import logging
from typing import Optional

from sqlmodel import select
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

from bot.app.models import (
    CREDIT_STATUS_OPEN,
    STATUS_TAG_DEBTOR,
    STATUS_TAG_JAILED,
    STATUS_TAG_OFFICER,
    STATUS_TAGS,
    CoinCredit,
    GamePlayer,
    JailSentence,
    OfficerTerm,
    TGUser,
)

logger = logging.getLogger(__name__)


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


def get_wanted_tag(db_session, game_id: int, user_id: int) -> Optional[str]:
    """Какая плашка положена игроку прямо сейчас (или None)."""
    from bot.handlers.game import credit_service, jail_service

    if jail_service.get_active_sentence(db_session, game_id, user_id) is not None:
        return STATUS_TAG_JAILED
    if credit_service.get_credit_block(db_session, game_id, user_id) == "overdue":
        return STATUS_TAG_DEBTOR
    officer = jail_service.get_officer(db_session, game_id)
    if officer is not None and officer.user_id == user_id:
        return STATUS_TAG_OFFICER
    return None


async def _hang_tag(bot, chat_id: int, db_session, link: GamePlayer, user: TGUser, tag: str) -> None:
    if not link.is_active:
        # Вышедшему плашку не вешаем, но уже недействительную (например, «зек» после срока) снимаем.
        if link.status_tag is not None and link.status_tag != tag:
            await _remove_tag(bot, chat_id, db_session, link, user)
        return
    member = await bot.get_chat_member(chat_id, user.tg_id)
    # status_tag здесь только ставится: снять повешенное надо, даже если сейчас тега
    # не видно (например, игрока сделали админом). Наличие тега по факту - status_tag_visible.
    if _is_gone(member):
        link.status_tag_visible = False
    elif _current_title(member) == tag:
        link.status_tag = tag
        link.status_tag_visible = True
    elif manual_title_required(member):
        link.status_tag_visible = False
    else:
        try:
            _, previous = await apply_title(bot, chat_id, user.tg_id, member, tag)
        except (TelegramError, PermissionError) as error:
            logger.warning("Status tag not set for user %s: %s", user.id, error)
            link.status_tag_visible = False
        else:
            # Купленный титул вернём из GamePlayer.telegram_title, запоминаем только остальное.
            # При смене одной плашки на другую исходный тег не перезаписываем.
            if (
                not link.status_tag and previous
                and previous not in STATUS_TAGS and previous != link.telegram_title
            ):
                link.status_tag_previous = previous
            link.status_tag = tag
            link.status_tag_visible = True
    db_session.add(link)
    db_session.commit()


async def _remove_tag(bot, chat_id: int, db_session, link: GamePlayer, user: TGUser) -> None:
    member = await bot.get_chat_member(chat_id, user.tg_id)
    # Владельцу и нередактируемому админу бот титул не меняет: повторим на следующем розыгрыше.
    if not _is_gone(member) and manual_title_required(member):
        return
    current = _current_title(member)
    # Тег, изменённый руками на другой, не трогаем.
    if not _is_gone(member) and current in ("",) + STATUS_TAGS:
        target = link.telegram_title or link.status_tag_previous or ""
        if target != current:
            await apply_title(bot, chat_id, user.tg_id, member, target)
    link.status_tag = None
    link.status_tag_visible = False
    link.status_tag_previous = None
    db_session.add(link)
    db_session.commit()


def _status_user_ids(db_session, game_id: int) -> list:
    """Все, у кого плашка висит или может быть положена."""
    queries = (
        select(GamePlayer.user_id).where(
            GamePlayer.game_id == game_id, GamePlayer.status_tag.is_not(None),
        ),
        select(CoinCredit.user_id).where(
            CoinCredit.game_id == game_id,
            CoinCredit.status == CREDIT_STATUS_OPEN,
            CoinCredit.overdue_since.is_not(None),
        ),
        select(JailSentence.user_id).where(
            JailSentence.game_id == game_id, JailSentence.released_at.is_(None),
        ),
        select(OfficerTerm.user_id).where(
            OfficerTerm.game_id == game_id, OfficerTerm.ended_at.is_(None),
        ),
    )
    user_ids = set()
    for query in queries:
        user_ids.update(db_session.exec(query).all())
    return sorted(user_ids)


async def sync_status_tags(bot, chat_id: int, db_session, game_id: int, user_id: Optional[int] = None) -> None:
    """
    Привести статусные плашки чата к положенным: повесить, заменить или снять.

    Вызывается на каждом розыгрыше (это же повтор неудачных попыток и возврат тега, снятого
    руками), после погашения, посадки и залога. Ошибка по одному игроку не мешает остальным.
    Не зависит от telegram_title_enabled и работает при выключенных фичах.
    """
    user_ids = [user_id] if user_id is not None else _status_user_ids(db_session, game_id)
    for current_id in user_ids:
        try:
            link = _game_player(db_session, game_id, current_id)
            user = db_session.get(TGUser, current_id)
            if link is None or user is None:
                continue
            wanted = get_wanted_tag(db_session, game_id, current_id)
            if wanted is not None:
                await _hang_tag(bot, chat_id, db_session, link, user, wanted)
            elif link.status_tag is not None:
                await _remove_tag(bot, chat_id, db_session, link, user)
        except Exception as error:
            logger.warning("Status tag sync failed in game %s: %s", game_id, error)
            db_session.rollback()
