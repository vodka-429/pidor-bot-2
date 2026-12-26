"""
Работа с Telegram-титулами и тегами участников.
"""
import logging
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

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
