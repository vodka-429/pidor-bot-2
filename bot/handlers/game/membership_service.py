"""
Сервис проверки членства пользователей в чате.
Деактивирует игроков, которые вышли из чата или были кикнуты.
"""
import asyncio

from sqlmodel import select
from telegram.error import BadRequest

from bot.app.models import Game, GamePlayer, TGUser


def get_active_players(db_session, game_id: int) -> list:
    """Возвращает список активных игроков (TGUser) для указанной игры."""
    stmt = (
        select(TGUser)
        .join(GamePlayer, (GamePlayer.user_id == TGUser.id) & (GamePlayer.game_id == game_id))
        .where(GamePlayer.is_active == True)
    )
    return db_session.exec(stmt).all()


def get_deactivated_player_ids(db_session, game_id: int) -> set:
    """Возвращает множество user_id деактивированных игроков."""
    stmt = select(GamePlayer.user_id).where(
        GamePlayer.game_id == game_id,
        GamePlayer.is_active == False,
    )
    return set(db_session.exec(stmt).all())


def _set_player_active(db_session, game_id: int, user_id: int, active: bool) -> None:
    """Смена статуса и пауза кредита фиксируются одной транзакцией."""
    from bot.handlers.game.commands import current_datetime
    from bot.handlers.game.credit_service import get_open_credit, sync_credit_activity

    db_session.exec(select(Game.id).where(Game.id == game_id).with_for_update()).first()
    player = db_session.exec(
        select(GamePlayer).where(
            GamePlayer.game_id == game_id,
            GamePlayer.user_id == user_id,
        ).execution_options(populate_existing=True)
    ).first()
    if player is None or player.is_active == active:
        return
    player.is_active = active
    db_session.add(player)
    credit = get_open_credit(db_session, game_id, user_id)
    if credit is not None:
        sync_credit_activity(db_session, credit, active, current_datetime().date())
    db_session.commit()


def deactivate_player(db_session, game_id: int, user_id: int) -> None:
    """Деактивирует игрока в данной игре."""
    _set_player_active(db_session, game_id, user_id, False)


def reactivate_player(db_session, game_id: int, user_id: int) -> None:
    """Реактивирует деактивированного игрока."""
    _set_player_active(db_session, game_id, user_id, True)


async def check_player_membership(bot, chat_id: int, db_session, game_id: int, player) -> None:
    """
    Проверяет членство одного игрока в чате через Telegram API.
    При ошибке API — оставляет активным (safe default).
    Деактивирует только при явном статусе 'left' или 'kicked'.
    """
    try:
        member = await bot.get_chat_member(chat_id=chat_id, user_id=player.tg_id)
        if member.status in ('left', 'kicked'):
            deactivate_player(db_session, game_id, player.id)
    except Exception:
        pass  # safe default: keep active on any API error


async def batch_check_membership(bot, chat_id: int, db_session, game_id: int, players: list) -> None:
    """
    Проверяет членство всех переданных игроков в чате.
    Выполняет запросы параллельно.
    """
    await asyncio.gather(*[
        check_player_membership(bot, chat_id, db_session, game_id, player)
        for player in players
    ])


async def remove_inactive_players(bot, chat_id: int, db_session, game_id: int) -> list:
    """
    Проверяет всех активных игроков через Telegram API и деактивирует вышедших.
    Возвращает список деактивированных TGUser.
    """
    players = get_active_players(db_session, game_id)
    deactivated = []
    for player in players:
        try:
            member = await bot.get_chat_member(chat_id=chat_id, user_id=player.tg_id)
            if member.status in ('left', 'kicked'):
                deactivate_player(db_session, game_id, player.id)
                deactivated.append(player)
        except BadRequest as e:
            # Только "user not found" — точно вышел из чата
            # Прочие BadRequest (приватность, права бота) — оставляем активным
            if 'user not found' in str(e).lower():
                deactivate_player(db_session, game_id, player.id)
                deactivated.append(player)
        except Exception:
            pass  # прочие ошибки: оставляем активным
    return deactivated
