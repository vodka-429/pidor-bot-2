import asyncio
import json
import functools
import logging
import random
from datetime import datetime
from typing import List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, null, text
from sqlmodel import select
from telegram import Update
from telegram.ext import CallbackContext

from bot.app.models import Game, GamePlayer, TGUser, GameResult, FinalVoting, KVItem
from bot.handlers.db.handlers import tg_user_from_text
from bot.handlers.game.phrases import stage1, stage2, stage3, stage4
from bot.handlers.game.text_static import STATS_PERSONAL, \
    STATS_CURRENT_YEAR, \
    STATS_ALL_TIME, STATS_LIST_ITEM, STATS_LIST_ITEM_INACTIVE, REGISTRATION_SUCCESS, \
    ERROR_ALREADY_REGISTERED, ERROR_ZERO_PLAYERS, ERROR_NOT_ENOUGH_PLAYERS, \
    CURRENT_DAY_GAME_RESULT, \
    YEAR_RESULTS_MSG, YEAR_RESULTS_ANNOUNCEMENT, REGISTRATION_MANY_SUCCESS, \
    ERROR_ALREADY_REGISTERED_MANY, VOTING_ENDED_RESPONSE, \
    FINAL_VOTING_CLOSE_ERROR_NOT_AUTHORIZED, COIN_INFO, \
    COINS_PERSONAL, COINS_CURRENT_YEAR, COINS_ALL_TIME, COINS_LIST_ITEM, COIN_EARNED, COIN_INFO_SELF_PIDOR, COIN_SWAP_MESSAGE, \
    PLAYER_REMOVE_SUCCESS, PLAYER_REMOVE_NONE, PLAYER_REMOVE_NOT_ADMIN
from bot.handlers.game.membership_service import (
    get_active_players, get_deactivated_player_ids, reactivate_player, remove_inactive_players
)
from bot.handlers.game.voting_helpers import get_player_weights, get_year_leaders
from bot.handlers.game.config import is_test_chat, get_config
from bot.handlers.game.draw_schedule_service import (
    as_utc, choose_next_draw_at, format_draw_locked, format_next_draw,
)
from bot.handlers.game.coin_service import add_coins, get_balance, get_leaderboard, get_leaderboard_by_year, get_leaderboard_by_year_with_deposits, compute_redistribution_swap
from bot.handlers.game.shop_service import is_leap_year, get_days_in_year, spend_coins
from bot.utils import escape_markdown2, escape_word, format_number, ECallbackContext, get_allowed_final_voting_closers

# Получаем логгер для этого модуля
logger = logging.getLogger(__name__)

MOSCOW_TZ = ZoneInfo('Europe/Moscow')


def current_datetime():
    return datetime.now(tz=MOSCOW_TZ)


def get_missed_days_count(db_session, game_id: int, current_year: int, current_day: int) -> int:
    """Подсчёт пропущенных дней с последнего розыгрыша"""
    # Получаем последний результат игры в текущем году
    last_result = db_session.query(GameResult).filter_by(
        game_id=game_id,
        year=current_year
    ).order_by(GameResult.day.desc()).first()

    if last_result is None:
        # Если игр в этом году не было, считаем все дни с начала года
        return current_day - 1

    # Считаем пропущенные дни между последней игрой и текущим днём
    missed = current_day - last_result.day - 1
    return max(0, missed)


def get_all_missed_days(db_session, game_id: int, current_year: int, current_day: int) -> list[int]:
    """Получение списка всех пропущенных дней в году"""
    # Получаем все дни, когда проводились игры в текущем году
    played_days = db_session.query(GameResult.day).filter_by(
        game_id=game_id,
        year=current_year
    ).all()

    played_days_set = {day[0] for day in played_days}

    # Все дни от 1 до текущего дня, которые не были сыграны
    all_days = set(range(1, current_day))
    missed_days = sorted(all_days - played_days_set)

    return missed_days


def get_dramatic_message(days_count: int) -> str:
    """Выбор драматического сообщения по количеству пропущенных дней"""
    from bot.handlers.game.text_static import (
        MISSED_DAYS_1, MISSED_DAYS_2_3, MISSED_DAYS_4_7,
        MISSED_DAYS_8_14, MISSED_DAYS_15_30, MISSED_DAYS_31_PLUS
    )

    if days_count == 1:
        return MISSED_DAYS_1
    elif 2 <= days_count <= 3:
        return MISSED_DAYS_2_3.format(days=days_count)
    elif 4 <= days_count <= 7:
        return MISSED_DAYS_4_7.format(days=days_count)
    elif 8 <= days_count <= 14:
        return MISSED_DAYS_8_14.format(days=days_count)
    elif 15 <= days_count <= 30:
        return MISSED_DAYS_15_30.format(days=days_count)
    else:  # 31+
        return MISSED_DAYS_31_PLUS.format(days=days_count)


def day_to_date(year: int, day: int) -> datetime:
    """Преобразование номера дня в дату"""
    from datetime import timedelta
    return datetime(year, 1, 1, tzinfo=MOSCOW_TZ) + timedelta(days=day - 1)


class GECallbackContext(ECallbackContext):
    """Extended bot context with additional game `Game` field"""
    game: Game


async def run_tiebreaker(update: Update, context: GECallbackContext, leaders: List[TGUser], year: int):
    """
    Запустить tie-breaker розыгрыш между лидерами года.

    Args:
        update: Telegram Update объект
        context: Расширенный контекст с игрой
        leaders: Список лидеров года (TGUser объекты)
        year: Год для которого проводится tie-breaker
    """
    from bot.handlers.game.text_static import TIEBREAKER_ANNOUNCEMENT, TIEBREAKER_RESULT

    logger.info(f"Starting tie-breaker for year {year} with {len(leaders)} leaders")

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)

    # Сообщение о tie-breaker
    leaders_names = ', '.join([escape_markdown2(leader.full_username()) for leader in leaders])
    await update.effective_chat.send_message(
        TIEBREAKER_ANNOUNCEMENT.format(count=len(leaders), leaders=leaders_names),
        parse_mode="MarkdownV2"
    )
    await asyncio.sleep(config.constants.game_result_time_delay)

    # Выбор победителя
    winner = random.choice(leaders)
    logger.info(f"Tie-breaker winner: {winner.full_username()}")

    # Определяем специальный день для tie-breaker
    tiebreaker_day = get_days_in_year(year) + 1

    # У дополнительного результата года нет времени основного розыгрыша для казино.
    context.game.results.append(
        GameResult(game_id=context.game.id, year=year, day=tiebreaker_day, winner=winner, created_at=null())
    )

    # Начислить койны победителю tie-breaker'а (без коммита)
    add_coins(context.db_session, context.game.id, winner.id, config.constants.coins_per_win, year, "tiebreaker_win", auto_commit=False)
    logger.debug(f"Awarded {config.constants.coins_per_win} coins to tie-breaker winner {winner.id}")

    logger.debug("Committing tie-breaker result and coin transaction to DB")
    context.db_session.commit()
    logger.info(f"Created tie-breaker GameResult for day {tiebreaker_day}")

    # Объявление победителя года
    await update.effective_chat.send_message(
        TIEBREAKER_RESULT.format(
            year=year,
            username=escape_markdown2(winner.full_username())
        ),
        parse_mode="MarkdownV2"
    )
    logger.info(f"Tie-breaker completed for year {year}, winner: {winner.full_username()}")


async def send_result_with_reroll_button(
    update: Update,
    context: GECallbackContext,
    stage4_message: str,
    cur_year: int,
    cur_day: int
):
    """
    Отправить финальное сообщение с живыми кнопками и таймерами на перерисовку клавиатуры.

    Args:
        update: Telegram Update объект
        context: Расширенный контекст с игрой
        stage4_message: Текст финального сообщения
        cur_year: Текущий год
        cur_day: Текущий день года
    """
    from bot.handlers.game.result_keyboard_service import (
        LAST_RESULT_MESSAGE, build_result_keyboard, get_expiry_times, refresh_result_keyboard_after,
        safe_edit_reply_markup,
    )
    from bot.handlers.game.roulette_service import latest_draw
    from bot.handlers.game.config import get_config

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)

    game_result = context.db_session.query(GameResult).filter_by(
        game_id=context.game.id, year=cur_year, day=cur_day
    ).one()

    # Клавиатура строится из живых кнопок: включены в чате, доступны и не истекли.
    now = current_datetime()
    action_keyboard = build_result_keyboard(game_result, config, sent_at=now, now=now)

    # Отправляем финальное сообщение с доступными действиями
    result_message = await update.effective_chat.send_message(
        stage4_message,
        parse_mode="HTML",
        reply_markup=action_keyboard
    )

    if action_keyboard:
        # Сохраняем ID сообщения для перерисовки кнопок по таймауту
        game_result.reroll_message_id = result_message.message_id
        context.db_session.commit()

        # Короткие кнопки отсчитываются от публикации, даже если стол открыли командой.
        sent_at = result_message.date if isinstance(result_message.date, datetime) else now
        if getattr(context, "chat_data", None) is not None:
            context.chat_data[LAST_RESULT_MESSAGE] = (game_result.id, sent_at)
        for expires_at in get_expiry_times(config, sent_at, game_result=game_result):
            delay_seconds = max(0.0, (expires_at - as_utc(current_datetime())).total_seconds()) + 1
            asyncio.create_task(refresh_result_keyboard_after(
                context.bot,
                update.effective_chat.id,
                result_message.message_id,
                context.game.id,
                cur_year,
                cur_day,
                sent_at,
                delay_seconds,
            ))

    if config.constants.roulette_enabled:
        # После публикации нового результата закрываем старую клавиатуру.
        previous = latest_draw(context.db_session, context.game.id, previous=True)
        if previous is not None and previous.reroll_message_id:
            await safe_edit_reply_markup(
                context.bot.edit_message_reply_markup, None, chat_id=update.effective_chat.id,
                message_id=previous.reroll_message_id,
            )

    n_buttons = sum(len(row) for row in action_keyboard.inline_keyboard) if action_keyboard else 0
    logger.info(
        f"Sent result message with {n_buttons} action button(s), "
        f"message_id: {result_message.message_id}"
    )


def ensure_game(func):
    @functools.wraps(func)
    async def wrapper(update: Update, context: ECallbackContext):
        game: Game = context.db_session.query(Game).filter_by(chat_id=update.effective_chat.id).one_or_none()
        if game is None:
            game = Game(chat_id=update.effective_chat.id)
            context.db_session.add(game)
            context.db_session.commit()
            context.db_session.refresh(game)
        context.game = game
        return await func(update, context)

    return wrapper


# PIDOR Game
@ensure_game
async def pidor_cmd(update: Update, context: GECallbackContext):
    logger.info(f"pidor_cmd started for chat {update.effective_chat.id}")
    logger.info(f"Game {context.game.id} of the day started")

    current_dt = current_datetime()
    from bot.handlers.game.changelog_service import send_current_changelog
    await send_current_changelog(update, context, mark_as_seen=True)

    players: List[TGUser] = get_active_players(context.db_session, context.game.id)

    if len(players) < 2:
        await update.effective_chat.send_message(ERROR_NOT_ENOUGH_PLAYERS)
        return

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)

    cur_year, cur_day = current_dt.year, current_dt.timetuple().tm_yday
    current_date = current_dt.date()
    last_day = current_dt.month == 12 and current_dt.day >= 31
    scheduled = config.constants.random_start_enabled

    game_result: GameResult = context.db_session.query(GameResult).filter_by(game_id=context.game.id, year=cur_year, day=cur_day).one_or_none()
    if game_result:
        result_text = CURRENT_DAY_GAME_RESULT.format(
            username=escape_markdown2(game_result.winner.full_username()))
        if scheduled and context.game.next_draw_at is not None:
            result_text += "\n\n" + escape_markdown2(format_next_draw(context.game.next_draw_at))
        await update.message.reply_markdown_v2(result_text)
    else:
        if (
            scheduled
            and context.game.next_draw_at is not None
            and as_utc(current_dt) < as_utc(context.game.next_draw_at)
        ):
            await update.effective_chat.send_message(format_draw_locked(context.game.next_draw_at, current_dt))
            return

        # Не сообщаем о пропущенных днях до открытия или после сыгранного розыгрыша.
        missed_days = get_missed_days_count(context.db_session, context.game.id, cur_year, cur_day)
        if missed_days > 0:
            logger.info(f"Missed {missed_days} days since last game")
            dramatic_msg = get_dramatic_message(missed_days)
            await update.effective_chat.send_message(dramatic_msg, parse_mode="MarkdownV2")
            await asyncio.sleep(config.constants.game_result_time_delay)

        logger.debug("Creating new game result")

        # Импорты для работы с эффектами и предсказаниями
        from bot.handlers.game.game_effects_service import (
            reset_double_chance, is_immunity_enabled
        )
        from bot.handlers.game.selection_service import select_winner_with_effects
        from bot.handlers.game.prediction_service import (
            process_predictions, format_predictions_summary, award_correct_predictions
        )
        from bot.handlers.game.text_static import get_immunity_messages, get_double_chance_messages

        # Получаем сообщения для эффектов
        immunity_msgs = get_immunity_messages(config)
        double_chance_msgs = get_double_chance_messages(config)

        # Проверяем, включена ли защита (не последний день года)
        immunity_enabled = is_immunity_enabled(current_dt)

        # Зеки не участвуют в выборе. Порог игроков и своп считаются по полному списку.
        draw_players, jailed_ids = players, set()
        if config.constants.jail_enabled:
            from bot.handlers.game import jail_service
            draw_players, jailed_ids = jail_service.split_draw_players(
                context.db_session, context.game.id, players,
            )

        # Выбираем победителя с учётом всех эффектов
        birthday_multiplier = (
            config.constants.birthday_bonus_multiplier
            if config.constants.birthday_enabled else 1
        )
        selection_result = select_winner_with_effects(
            context.db_session, context.game.id, draw_players, current_date,
            immunity_enabled, birthday_multiplier=birthday_multiplier,
        )

        # Если все игроки защищены - отправляем специальное сообщение
        if selection_result.all_protected:
            await update.effective_chat.send_message(
                "🛡️ *Невероятно\\!* Все игроки защищены\\! Сегодня пидора дня не будет\\. Наслаждайтесь свободой\\! 🎉",
                parse_mode="MarkdownV2"
            )
            logger.warning(f"All players are protected in game {context.game.id}")
            return

        winner = selection_result.winner
        winner_had_double_chance = selection_result.had_double_chance
        is_self_pidor = winner.id == context.tg_user.id

        # Пару и сумму свопа определяют балансы до всех наград этого розыгрыша.
        coin_swap = None
        if is_self_pidor and config.constants.coin_swap_enabled:
            coin_swap = compute_redistribution_swap(
                context.db_session, context.game.id, cur_year, winner, players,
                include_deposits=True,
            )
            if coin_swap:
                rich_user, _, _, delta = coin_swap
                add_coins(context.db_session, context.game.id, winner.id, delta, cur_year, "coin_swap_receive", auto_commit=False)
                spend_coins(context.db_session, context.game.id, rich_user.id, delta, cur_year, "coin_swap_give", auto_commit=False)
                logger.info(f"Coin swap: {winner.id} +{delta}, {rich_user.id} -{delta}")

        # Если сработала защита - показываем сообщение и начисляем койны
        if selection_result.had_immunity and selection_result.protected_player:
            protected_player = selection_result.protected_player
            buyer_id = selection_result.immunity_buyer_id

            # Начисляем койны защищённому игроку
            add_coins(context.db_session, context.game.id, protected_player.id, config.constants.coins_per_win, cur_year, "immunity_save", auto_commit=False)
            logger.debug(f"Awarded {config.constants.coins_per_win} coins to protected player {protected_player.id}")

            # Начисляем бонус покупателю (может совпадать с защищённым при самозащите)
            if buyer_id:
                add_coins(context.db_session, context.game.id, buyer_id, config.constants.immunity_buyer_reward, cur_year, "immunity_buyer_reward", auto_commit=False)
                logger.debug(f"Awarded {config.constants.immunity_buyer_reward} coins to immunity buyer {buyer_id}")

            # Показываем сообщение о срабатывании защиты
            from html import escape as html_escape
            from sqlmodel import select as sa_select
            buyer_username = protected_player.full_username()
            if buyer_id and buyer_id != protected_player.id:
                stmt = sa_select(TGUser).where(TGUser.id == buyer_id)
                buyer_user = context.db_session.exec(stmt).first()
                if buyer_user:
                    buyer_username = buyer_user.full_username()

            await update.effective_chat.send_message(
                immunity_msgs['activated_in_game'].format(
                    protected_username=html_escape(protected_player.full_username()),
                    protected_username_plain=protected_player.full_username(),
                    protected_amount=config.constants.coins_per_win,
                    buyer_username_plain=buyer_username,
                    buyer_amount=config.constants.immunity_buyer_reward
                ),
                parse_mode="HTML"
            )
            await asyncio.sleep(config.constants.game_result_time_delay)

        # Сбрасываем двойной шанс у победителя (если был активен)
        reset_double_chance(context.db_session, context.game.id, winner.id, current_date)

        context.game.results.append(GameResult(game_id=context.game.id, year=cur_year, day=cur_day, winner=winner))

        if is_self_pidor:
            # Начислить специальные койны с множителем
            self_pidor_coins = config.constants.coins_per_win * config.constants.self_pidor_multiplier
            add_coins(context.db_session, context.game.id, winner.id, self_pidor_coins, cur_year, "self_pidor_win", auto_commit=False)
            logger.debug(f"Awarded {self_pidor_coins} coins to self-pidor winner {winner.id}")
        else:
            # Начислить койны победителю (без коммита)
            add_coins(context.db_session, context.game.id, winner.id, config.constants.coins_per_win, cur_year, "pidor_win", auto_commit=False)
            logger.debug(f"Awarded {config.constants.coins_per_win} coins to winner {winner.id}")

            # Начислить койны игроку, который запустил команду (без коммита)
            add_coins(context.db_session, context.game.id, context.tg_user.id, config.constants.coins_per_command, cur_year, "command_execution", auto_commit=False)
            logger.debug(f"Awarded {config.constants.coins_per_command} coin to command executor {context.tg_user.id}")

        # Обрабатываем предсказания на текущий день
        predictions_results = process_predictions(
            context.db_session, context.game.id, cur_year, cur_day, winner.id
        )

        # Начисляем койны за правильные предсказания
        award_correct_predictions(context.db_session, context.game.id, cur_year, predictions_results)

        # Раз на раз: разборки этого дня решаются только в основном розыгрыше (не в перевыборах)
        duels_block = ""
        if config.constants.duel_enabled:
            from bot.handlers.game.duel_service import resolve_duels_for_day, format_duels_block
            duel_results = resolve_duels_for_day(
                context.db_session, context.game.id, cur_year, cur_day, cur_year
            )
            if duel_results:
                duels_block = format_duels_block(context.db_session, duel_results)

        # Казино: единственный открытый стол крутится в основном розыгрыше (не в перевыборах).
        # Флаг не проверяем: открытый стол докручивается всегда. Сбой казино не должен ломать розыгрыш.
        roulette_spin = None
        from bot.handlers.game.roulette_service import spin_open_table
        try:
            with context.db_session.begin_nested():
                roulette_spin = spin_open_table(
                    context.db_session, context.game.id, cur_year, cur_day, cur_year
                )
        except Exception as e:
            logger.error(f"Roulette spin failed in game {context.game.id}: {e}", exc_info=True)
            roulette_spin = None

        # Вклады: выплата созревших (после дуэлей - арестованные вклады сначала разбираются).
        # Работает и при выключенном флаге: койны на вкладе не должны зависнуть.
        from datetime import date as _date, timedelta as _timedelta
        from bot.handlers.game.deposit_service import settle_matured_deposits, format_deposit_payouts_block
        paid_deposits = settle_matured_deposits(
            context.db_session, context.game.id,
            _date(cur_year, 1, 1) + _timedelta(days=cur_day - 1),
        )
        deposits_block = format_deposit_payouts_block(context.db_session, paid_deposits)

        # Проверяем и выдаём достижения (если включены)
        from bot.handlers.game.achievement_service import check_and_award_achievements
        awarded_achievements = check_and_award_achievements(
            context.db_session, context.game.id, winner.id, cur_year, cur_day
        )

        # Проверяем, первый ли это розыгрыш в месяце
        from bot.handlers.game.achievement_service import (
            is_first_game_of_month, check_monthly_achievements, get_previous_month
        )

        current_month = current_dt.month
        if is_first_game_of_month(context.db_session, context.game.id, cur_year, current_month, current_dt.day):
            # Выдаём достижения за прошлый месяц
            prev_year, prev_month = get_previous_month(cur_year, current_month)
            monthly_achievements = check_monthly_achievements(
                context.db_session, context.game.id, prev_year, prev_month
            )
            awarded_achievements.extend(monthly_achievements)
            logger.info(f"Awarded {len(monthly_achievements)} monthly achievements for {prev_year}-{prev_month:02d}")

        # Кредиты - последними: сначала все выплаты этого розыгрыша (дуэли, рулетка, вклады,
        # достижения), потом списание. Сбой кредитов не должен ломать розыгрыш.
        credits_block = ""
        from bot.handlers.game import credit_service
        try:
            with context.db_session.begin_nested():
                credit_events = credit_service.settle_credits(
                    context.db_session, context.game.id,
                    _date(cur_year, 1, 1) + _timedelta(days=cur_day - 1), cur_year,
                )
                credits_block = credit_service.format_credits_block(
                    context.db_session, context.game.id, credit_events
                )
        except Exception as e:
            logger.error(f"Credit settlement failed in game {context.game.id}: {e}", exc_info=True)
            credits_block = ""

        # Участок - после кредитов: просрочка этого розыгрыша уже известна.
        # Сбой участка не должен ломать розыгрыш.
        jail_block = ""
        if config.constants.jail_enabled:
            served_ids, rotation = [], None
            try:
                with context.db_session.begin_nested():
                    served_ids = jail_service.finish_draw(
                        context.db_session, context.game.id, jailed_ids, cur_year, cur_day,
                    )
            except Exception as e:
                logger.error(f"Jail release failed in game {context.game.id}: {e}", exc_info=True)
                served_ids = []
            try:
                with context.db_session.begin_nested():
                    rotation = jail_service.rotate_officer(
                        context.db_session, context.game.id, current_date, excluded_ids=jailed_ids,
                    )
            except Exception as e:
                logger.error(f"Officer rotation failed in game {context.game.id}: {e}", exc_info=True)
                rotation = None
            try:
                jail_block = jail_service.format_jail_block(context.db_session, served_ids, rotation)
            except Exception as e:
                logger.error(f"Jail block failed in game {context.game.id}: {e}", exc_info=True)

        if scheduled:
            context.game.next_draw_at = choose_next_draw_at(current_dt)
            context.db_session.add(context.game)

        # Коммит всех изменений одним запросом (включая достижения и расписание)
        context.db_session.commit()
        logger.debug("Committed game result, coin transactions, and achievements")
        if scheduled:
            logger.info("Next draw scheduled: game_id=%s next_draw_at=%s", context.game.id, context.game.next_draw_at)

        if last_day:
            logger.debug("Sending year results announcement")
            await update.effective_chat.send_message(YEAR_RESULTS_ANNOUNCEMENT.format(year=cur_year), parse_mode="MarkdownV2")

        # Анонс именинников (если есть и фича включена)
        if selection_result.birthday_players:
            from html import escape as html_escape
            from bot.handlers.game.text_static import (
                BIRTHDAY_ANNOUNCEMENT_SINGLE, BIRTHDAY_ANNOUNCEMENT_MULTIPLE
            )
            names = ", ".join(html_escape(p.full_username()) for p in selection_result.birthday_players)
            template = (BIRTHDAY_ANNOUNCEMENT_SINGLE
                        if len(selection_result.birthday_players) == 1
                        else BIRTHDAY_ANNOUNCEMENT_MULTIPLE)
            await update.effective_chat.send_message(
                template.format(names=names, mult=birthday_multiplier),
                parse_mode="HTML"
            )
            await asyncio.sleep(config.constants.game_result_time_delay)

        # Вращение рулетки: до объявления пидора дня
        if roulette_spin is not None:
            from bot.handlers.game.roulette_handlers import announce_roulette_spin, load_spin_names
            try:
                spin_names = load_spin_names(context.db_session, roulette_spin)
                await announce_roulette_spin(
                    context.bot, update.effective_chat.id, roulette_spin, spin_names
                )
            except Exception as e:
                logger.error(f"Roulette announcement failed in game {context.game.id}: {e}")
            if not roulette_spin.empty:
                await asyncio.sleep(config.constants.game_result_time_delay)

        logger.debug("Sending stage 1 message")
        if scheduled and update.message.is_from_offline is True:
            await update.effective_chat.send_message(
                "🚨 <b>ОТЛОЖЕНКУ КИДАЮТ ПИДОРЫ!</b>",
                parse_mode="HTML",
            )
        else:
            await update.effective_chat.send_message(random.choice(stage1.phrases))
        await asyncio.sleep(config.constants.game_result_time_delay)
        logger.debug("Sending stage 2 message")
        await update.effective_chat.send_message(random.choice(stage2.phrases))
        await asyncio.sleep(config.constants.game_result_time_delay)
        logger.debug("Sending stage 3 message")
        await update.effective_chat.send_message(random.choice(stage3.phrases))
        await asyncio.sleep(config.constants.game_result_time_delay)
        logger.debug("Sending stage 4 message")
        from bot.handlers.game.economy_pilot_service import get_custom_victory_message
        stage4_message = get_custom_victory_message(
            context.db_session, context.game.id, winner
        ) or random.choice(stage4.phrases).format(
            username=winner.full_username(mention=True))

        # Добавить информацию о койнах в зависимости от ситуации
        if is_self_pidor:
            self_pidor_coins = config.constants.coins_per_win * config.constants.self_pidor_multiplier
            stage4_message += COIN_INFO_SELF_PIDOR.format(amount=self_pidor_coins)
        else:
            stage4_message += COIN_INFO.format(
                winner_username=winner.full_username(),
                amount=config.constants.coins_per_win,
                executor_username=context.tg_user.full_username(),
                executor_amount=config.constants.coins_per_command
            )

        # Добавить информацию о двойном шансе (если сработал)
        if winner_had_double_chance:
            from html import escape as html_escape
            stage4_message += f"\n\n🎲 <b>{html_escape(winner.full_username())}</b> использовал(а) двойной шанс и победил(а)! Эффект израсходован."
            logger.info(f"Double chance was used by winner {winner.id} ({winner.full_username()})")

        # Добавить плашку победы в свой ДР
        if selection_result.had_birthday_bonus:
            from html import escape as html_escape
            from bot.handlers.game.text_static import BIRTHDAY_WIN_SUFFIX
            stage4_message += BIRTHDAY_WIN_SUFFIX.format(username=html_escape(winner.full_username()))
            logger.info(f"Birthday bonus triggered for winner {winner.id} ({winner.full_username()})")

        # Добавить информацию о предсказаниях (если есть)
        if predictions_results:
            predictions_summary = format_predictions_summary(predictions_results, context.db_session)
            if predictions_summary:
                # Конвертируем MarkdownV2 в HTML для единообразия
                # Убираем заголовок и экранирование, форматируем для HTML
                from bot.handlers.game.prediction_service import format_predictions_summary_html
                predictions_html = format_predictions_summary_html(predictions_results, context.db_session)
                stage4_message += f"\n\n{predictions_html}"
                logger.info(f"Added predictions summary with {len(predictions_results)} predictions to stage4 message")

        # Добавить результаты разборок «раз на раз» (если были)
        if duels_block:
            stage4_message += f"\n\n{duels_block}"

        # Добавить выплаты по вкладам (если были)
        if deposits_block:
            stage4_message += f"\n\n{deposits_block}"

        # Добавить события по кредитам (если были)
        if credits_block:
            stage4_message += f"\n\n{credits_block}"

        # Участок: кто отсидел и кто новый участковый
        if jail_block:
            stage4_message += f"\n\n{jail_block}"

        # Пидор дня остался в минусе на рулетке
        if roulette_spin is not None and winner.id in roulette_spin.loser_ids:
            from bot.handlers.game.text_static import ROULETTE_PIDOR_LOST_LINE
            stage4_message += ROULETTE_PIDOR_LOST_LINE

        # Добавить информацию о полученных достижениях (если есть)
        if awarded_achievements:
            from bot.handlers.game.achievement_service import format_achievements_block
            achievements_block = format_achievements_block(awarded_achievements)
            if achievements_block:
                stage4_message += achievements_block
                logger.info(f"Added {len(awarded_achievements)} achievements to stage4 message")

        # Отправляем финальное сообщение с кнопкой перевыбора
        if scheduled:
            stage4_message += "\n\n" + format_next_draw(context.game.next_draw_at)
        await send_result_with_reroll_button(update, context, stage4_message, cur_year, cur_day)

        # Сообщение о свопе монет (если сработал)
        if coin_swap:
            from html import escape as html_escape
            rich_user, winner_before, rich_coins, delta = coin_swap
            await update.effective_chat.send_message(
                COIN_SWAP_MESSAGE.format(
                    poor_name=html_escape(winner.full_username()),
                    rich_name=html_escape(rich_user.full_username()),
                    poor_before=winner_before,
                    poor_after=winner_before + delta,
                    rich_before=rich_coins,
                    rich_after=rich_coins - delta,
                ),
                parse_mode="HTML"
            )

        # Статусные плашки: после коммита и финального сообщения
        from bot.handlers.game.telegram_title_service import sync_status_tags
        try:
            await sync_status_tags(
                context.bot, update.effective_chat.id, context.db_session, context.game.id
            )
        except Exception as e:
            logger.warning(f"Status tags sync failed in game {context.game.id}: {e}")

        # Уведомление о просроченных тотализаторах
        if config.constants.totalizator_enabled:
            from bot.handlers.game.totalizator_service import get_expired_unresolved
            expired_tots = get_expired_unresolved(context.db_session, context.game.id, cur_year, cur_day)
            if expired_tots:
                from sqlmodel import select as sa_select
                if len(expired_tots) == 1:
                    tot = expired_tots[0]
                    creator_stmt = sa_select(TGUser).where(TGUser.id == tot.creator_id)
                    creator = context.db_session.exec(creator_stmt).first()
                    creator_name = creator.full_username() if creator else "?"
                    notify_text = f"⚠️ Тотализатор от {creator_name} «{tot.title}» ожидает завершения! Зайди в /pidorshop"
                else:
                    lines = []
                    for tot in expired_tots:
                        creator_stmt = sa_select(TGUser).where(TGUser.id == tot.creator_id)
                        creator = context.db_session.exec(creator_stmt).first()
                        creator_name = creator.full_username() if creator else "?"
                        lines.append(f"• «{tot.title}» (от {creator_name})")
                    notify_text = f"⚠️ {len(expired_tots)} тотализатора(-ов) ожидают завершения:\n" + "\n".join(lines)
                await update.effective_chat.send_message(notify_text, parse_mode="HTML")

        # Проверка на tie-breaker в последний день года
        if last_day:
            logger.debug("Checking for tie-breaker situation")
            # Получаем веса всех игроков
            player_weights = get_player_weights(context.db_session, context.game.id, cur_year)

            # Получаем только лидеров
            year_leaders = get_year_leaders(player_weights)

            # Если лидеров больше одного - запускаем tie-breaker
            if len(year_leaders) > 1:
                logger.info(f"Multiple leaders detected ({len(year_leaders)}), starting tie-breaker")
                # Извлекаем только объекты TGUser
                leaders = [player for player, wins in year_leaders]
                await run_tiebreaker(update, context, leaders, cur_year)
                return  # Завершаем выполнение, tie-breaker уже объявил результат
            else:
                logger.debug("Single leader detected, no tie-breaker needed")


async def pidorules_cmd(update: Update, _context: CallbackContext):
    """Показать правила игры с актуальными ценами из конфигурации"""
    from bot.handlers.game.text_static import get_rules_message

    logger.info("Game rules requested")

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)

    # Генерируем сообщение с правилами с актуальными ценами
    rules_message = get_rules_message(config)

    await update.effective_chat.send_message(
        rules_message,
        parse_mode="MarkdownV2"
    )


@ensure_game
async def pidoreg_cmd(update: Update, context: GECallbackContext):
    players: List[TGUser] = context.game.players

    if len(players) == 0:
        await update.effective_chat.send_message(
            ERROR_ZERO_PLAYERS.format(username=update.message.from_user.name))

    if context.tg_user not in context.game.players:
        context.game.players.append(context.tg_user)
        context.db_session.commit()
        await update.effective_message.reply_markdown_v2(REGISTRATION_SUCCESS)
    else:
        # Игрок уже в списке — проверяем, не был ли он деактивирован
        # Используем exec() вместо query() чтобы не конфликтовать с query-моками в тестах
        stmt = select(GamePlayer).where(
            GamePlayer.game_id == context.game.id,
            GamePlayer.user_id == context.tg_user.id,
        )
        game_player = context.db_session.exec(stmt).first()
        if game_player is not None and not game_player.is_active:
            reactivate_player(context.db_session, context.game.id, context.tg_user.id)
            await update.effective_message.reply_markdown_v2(REGISTRATION_SUCCESS)
        else:
            await update.effective_message.reply_markdown_v2(ERROR_ALREADY_REGISTERED)


@ensure_game
async def pidoregmany_cmd(update: Update, context: GECallbackContext):
    import os
    from dotenv import load_dotenv
    from telegram import Bot

    load_dotenv()
    bot = Bot(os.environ['TELEGRAM_BOT_API_SECRET'])

    users = update.message.text.split()[1:]
    for user_id in users:
        try:
            user_status = await bot.get_chat_member(chat_id=update.message.chat.id, user_id=user_id)
            tg_user_from_text(user_status.user, update, context)

            if context.tg_user not in context.game.players:
                context.game.players.append(context.tg_user)
                context.db_session.commit()
                await update.effective_message.reply_markdown_v2(REGISTRATION_MANY_SUCCESS.format(username=context.tg_user.full_username()))
            else:
                await update.effective_message.reply_markdown_v2(ERROR_ALREADY_REGISTERED_MANY.format(username=context.tg_user.full_username()))
        except Exception:
            logger.exception("Exception with user {}".format(user_id))
            await update.effective_message.reply_markdown_v2('Хуйня с {}'.format(user_id))


def _parse_birthday(text: str) -> tuple[int, int] | None:
    """Парсит 'DD.MM' → (month, day). Возвращает None если невалидно."""
    parts = text.replace('-', '.').replace('/', '.').split('.')
    if len(parts) != 2:
        return None
    try:
        day = int(parts[0])
        month = int(parts[1])
    except ValueError:
        return None
    # Используем 2024 (високосный) — чтобы 29.02 считалось валидным
    try:
        datetime(2024, month, day)
    except ValueError:
        return None
    return month, day


async def pidorbirthday_cmd(update: Update, context: GECallbackContext):
    """Установить/очистить/посмотреть день рождения текущего пользователя.

    Установка ДР не требует наличия игры — это персональная настройка юзера.
    """
    from bot.handlers.game.text_static import (
        BIRTHDAY_SET, BIRTHDAY_CLEARED, BIRTHDAY_INVALID,
        BIRTHDAY_INFO_SET, BIRTHDAY_INFO_NONE, BIRTHDAY_DISABLED,
    )

    config = get_config(update.effective_chat.id)
    if not config.constants.birthday_enabled:
        await update.effective_message.reply_text(BIRTHDAY_DISABLED)
        return

    args = update.message.text.split(maxsplit=1)
    user = context.tg_user

    if len(args) < 2:
        # Показать текущее
        if user.birth_month and user.birth_day:
            date_str = f"{user.birth_day:02d}.{user.birth_month:02d}"
            await update.effective_message.reply_text(BIRTHDAY_INFO_SET.format(date=date_str))
        else:
            await update.effective_message.reply_text(BIRTHDAY_INFO_NONE)
        return

    arg = args[1].strip().lower()

    if arg in ('clear', 'сброс', 'очистить', 'удалить', '-'):
        user.birth_month = None
        user.birth_day = None
        context.db_session.add(user)
        context.db_session.commit()
        await update.effective_message.reply_text(BIRTHDAY_CLEARED)
        return

    parsed = _parse_birthday(arg)
    if parsed is None:
        await update.effective_message.reply_text(BIRTHDAY_INVALID)
        return

    month, day = parsed
    user.birth_month = month
    user.birth_day = day
    context.db_session.add(user)
    context.db_session.commit()
    date_str = f"{day:02d}.{month:02d}"
    await update.effective_message.reply_text(
        BIRTHDAY_SET.format(date=date_str, mult=config.constants.birthday_bonus_multiplier)
    )


@ensure_game
async def pidorunreg_cmd(update: Update, context: GECallbackContext):
    await update.effective_message.reply_markdown_v2('Хуй там плавал')
    # if context.tg_user in context.game.players:
    #     context.game.players.remove(context.tg_user)
    #     context.db_session.commit()
    #     update.effective_message.reply_markdown_v2(REMOVE_REGISTRATION)
    # else:
    #     update.effective_message.reply_markdown_v2(REMOVE_REGISTRATION_ERROR)


@ensure_game
async def pidorremove_cmd(update: Update, context: GECallbackContext):
    """Проверяет всех игроков через Telegram API и деактивирует вышедших (только для администраторов)."""
    try:
        chat_member = await context.bot.get_chat_member(
            chat_id=update.effective_chat.id,
            user_id=update.effective_user.id,
        )
        is_admin = chat_member.status in ('creator', 'administrator')
    except Exception:
        is_admin = False

    if not is_admin:
        await update.effective_message.reply_markdown_v2(PLAYER_REMOVE_NOT_ADMIN)
        return

    deactivated = await remove_inactive_players(
        context.bot, update.effective_chat.id, context.db_session, context.game.id
    )

    if not deactivated:
        await update.effective_message.reply_markdown_v2(PLAYER_REMOVE_NONE)
        return

    usernames = ', '.join(escape_markdown2(p.full_username()) for p in deactivated)
    await update.effective_message.reply_markdown_v2(
        PLAYER_REMOVE_SUCCESS.format(count=len(deactivated), usernames=usernames)
    )


def build_player_table(player_list: list[tuple[TGUser, int]], inactive_ids: set = None) -> str:
    result = []
    inactive_ids = inactive_ids or set()
    for number, (tg_user, amount) in enumerate(player_list, 1):
        if tg_user.id in inactive_ids:
            result.append(STATS_LIST_ITEM_INACTIVE.format(number=number,
                                                          username=escape_markdown2(tg_user.full_username()),
                                                          amount=format_number(amount)))
        else:
            result.append(STATS_LIST_ITEM.format(number=number,
                                                 username=escape_markdown2(tg_user.full_username()),
                                                 amount=format_number(amount)))
    return ''.join(result)


@ensure_game
async def pidoryearresults_cmd(update: Update, context: GECallbackContext):
    result_year: int = int(update.effective_message.text.removeprefix('/pidor')[:4])

    stmt = select(TGUser, func.count(GameResult.winner_id).label('count')) \
        .join(TGUser, GameResult.winner_id == TGUser.id) \
        .filter(GameResult.game_id == context.game.id, GameResult.year == result_year) \
        .group_by(TGUser) \
        .order_by(text('count DESC')) \
        .limit(50)
    db_results = context.db_session.exec(stmt).all()

    if len(db_results) == 0:
        await update.effective_chat.send_message(
            ERROR_ZERO_PLAYERS.format(
                username=update.message.from_user.name))
        return

    player_table = build_player_table(db_results)
    answer = YEAR_RESULTS_MSG.format(username=escape_markdown2(db_results[0][0].full_username()), year=result_year, player_list=player_table)
    await update.effective_chat.send_message(answer, parse_mode="MarkdownV2")


@ensure_game
async def pidorstats_cmd(update: Update, context: GECallbackContext):
    cur_year = current_datetime().year
    stmt = select(TGUser, func.count(GameResult.winner_id).label('count')) \
        .join(TGUser, GameResult.winner_id == TGUser.id) \
        .filter(GameResult.game_id == context.game.id, GameResult.year == cur_year) \
        .group_by(TGUser) \
        .order_by(text('count DESC')) \
        .limit(50)
    db_results = context.db_session.exec(stmt).all()

    inactive_ids = get_deactivated_player_ids(context.db_session, context.game.id)
    player_table = build_player_table(db_results, inactive_ids)
    active_count = len(get_active_players(context.db_session, context.game.id))
    answer = STATS_CURRENT_YEAR.format(player_stats=player_table,
                                       player_count=active_count)
    await update.effective_chat.send_message(answer, parse_mode="MarkdownV2")


@ensure_game
async def pidorall_cmd(update: Update, context: GECallbackContext):
    stmt = select(TGUser, func.count(GameResult.winner_id).label('count')) \
        .join(TGUser, GameResult.winner_id == TGUser.id) \
        .filter(GameResult.game_id == context.game.id) \
        .group_by(TGUser) \
        .order_by(text('count DESC')) \
        .limit(50)
    db_results = context.db_session.exec(stmt).all()

    inactive_ids = get_deactivated_player_ids(context.db_session, context.game.id)
    player_table = build_player_table(db_results, inactive_ids)
    active_count = len(get_active_players(context.db_session, context.game.id))
    answer = STATS_ALL_TIME.format(player_stats=player_table,
                                   player_count=active_count)
    await update.effective_chat.send_message(answer, parse_mode="MarkdownV2")


@ensure_game
async def pidorme_cmd(update: Update, context: GECallbackContext):
    stmt = select(TGUser, func.count(GameResult.winner_id).label('count')) \
        .join(TGUser, GameResult.winner_id == TGUser.id) \
        .filter(GameResult.game_id == context.game.id, GameResult.winner_id == context.tg_user.id) \
        .group_by(TGUser) \
        .order_by(text('count DESC'))
    tg_user, count = context.db_session.exec(stmt).one()

    await update.effective_chat.send_message(STATS_PERSONAL.format(
        username=tg_user.full_username(), amount=count),
        parse_mode="MarkdownV2")


@ensure_game
async def pidormissed_cmd(update: Update, context: GECallbackContext):
    """Показать пропущенные дни в текущем году"""
    from bot.handlers.game.text_static import MISSED_DAYS_INFO_WITH_LIST, MISSED_DAYS_INFO_COUNT_ONLY

    logger.info(f"pidormissed_cmd started for chat {update.effective_chat.id}")

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)

    # Получаем текущий год и день
    current_dt = current_datetime()
    cur_year, cur_day = current_dt.year, current_dt.timetuple().tm_yday

    # Получаем список всех пропущенных дней
    missed_days = get_all_missed_days(context.db_session, context.game.id, cur_year, cur_day)
    missed_count = len(missed_days)

    if missed_count == 0:
        await update.effective_chat.send_message(
            "✅ В этом году не пропущено ни одного дня\\! Отличная работа\\! 🎉",
            parse_mode="MarkdownV2"
        )
        return

    # Если пропущено меньше max_missed_days_for_final_voting дней - показываем список с датами
    if missed_count < config.constants.max_missed_days_for_final_voting:
        days_list_items = []
        for day_num in missed_days:
            date = day_to_date(cur_year, day_num)
            # Форматируем дату как "1 января", "2 февраля" и т.д.
            date_str = date.strftime("%d %B").lstrip('0')
            # Экранируем для Markdown V2
            date_str_escaped = escape_markdown2(date_str)
            days_list_items.append(f"• {date_str_escaped}")

        days_list = '\n'.join(days_list_items)
        message = MISSED_DAYS_INFO_WITH_LIST.format(count=missed_count, days_list=days_list)
    else:
        # Если больше или равно max_missed_days_for_final_voting - показываем только количество
        message = MISSED_DAYS_INFO_COUNT_ONLY.format(count=missed_count)

    await update.effective_chat.send_message(message, parse_mode="MarkdownV2")
    logger.info(f"Showed {missed_count} missed days for game {context.game.id}")


@ensure_game
async def pidorfinal_cmd(update: Update, context: GECallbackContext):
    """Запустить финальное голосование для распределения пропущенных дней"""
    from bot.handlers.game.text_static import (
        FINAL_VOTING_ERROR_DATE,
        FINAL_VOTING_ERROR_TOO_MANY, FINAL_VOTING_ERROR_ALREADY_EXISTS
    )
    from bot.handlers.game.voting_helpers import (
        create_voting_keyboard, get_player_weights, format_weights_message, get_year_leaders,
        format_voting_rules_message, calculate_max_votes, calculate_voting_params
    )

    logger.info(f"pidorfinal_cmd started for chat {update.effective_chat.id}")

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)

    # Получаем текущую дату
    current_dt = current_datetime()
    cur_year, cur_day = current_dt.year, current_dt.timetuple().tm_yday

    # Получаем список пропущенных дней
    missed_days = get_all_missed_days(context.db_session, context.game.id, cur_year, cur_day)

    # Рассчитываем эффективное количество дней и максимальное количество голосов
    effective_missed_days, max_votes = calculate_voting_params(len(missed_days), update.effective_chat.id)

    # Ограничиваем список пропущенных дней до effective_missed_days
    missed_days = missed_days[:effective_missed_days]
    missed_count = effective_missed_days

    # Получаем веса игроков (количество побед в году)
    player_weights = get_player_weights(context.db_session, context.game.id, cur_year)

    # Определяем всех лидеров года (игроки с максимальным количеством побед)
    year_leaders = get_year_leaders(player_weights)

    # Проверяем, что пропущено меньше max_missed_days_for_final_voting дней (пропускаем для тестового чата)
    if not is_test_chat(update.effective_chat.id):
        if effective_missed_days >= config.constants.max_missed_days_for_final_voting:
            await update.effective_chat.send_message(
                FINAL_VOTING_ERROR_TOO_MANY.format(
                    count=effective_missed_days,
                    max_days=config.constants.max_missed_days_for_final_voting
                ),
                parse_mode="MarkdownV2"
            )
            logger.warning(f"Too many missed days for final voting: {effective_missed_days}")
            return

    # Проверяем, что сейчас 29 или 30 декабря (пропускаем для тестового чата)
    # TODO: избавиться от дублирования логики
    if not is_test_chat(update.effective_chat.id):
        if not (current_dt.month == 12 and current_dt.day in [29, 30]):
            if len(player_weights) > 0:
                # Формируем информационное сообщение с правилами
                rules_message = format_voting_rules_message(
                    player_weights,
                    effective_missed_days,
                    max_votes,
                    excluded_leaders=year_leaders
                )

                await update.effective_chat.send_message(
                    rules_message,
                    parse_mode="MarkdownV2"
                )
                logger.info(f"Showed voting rules for chat {update.effective_chat.id} on {current_dt.date()}")
            else:
                # Если нет игр в году, показываем стандартную ошибку о дате
                await update.effective_chat.send_message(
                    FINAL_VOTING_ERROR_DATE,
                    parse_mode="MarkdownV2"
                )
                logger.warning(f"Attempt to start final voting on wrong date: {current_dt.date()}")
            return

    # Проверяем, что голосование ещё не запущено
    existing_voting = context.db_session.query(FinalVoting).filter_by(
        game_id=context.game.id,
        year=cur_year
    ).one_or_none()

    if existing_voting is not None:
        await update.effective_chat.send_message(
            FINAL_VOTING_ERROR_ALREADY_EXISTS,
            parse_mode="MarkdownV2"
        )
        logger.warning(f"Final voting already exists for game {context.game.id}, year {cur_year}")
        return

    if len(player_weights) == 0:
        await update.effective_chat.send_message(
            "❌ *Ошибка\\!* В этом году ещё не было ни одного розыгрыша\\. Финальное голосование невозможно\\.",
            parse_mode="MarkdownV2"
        )
        logger.warning(f"No games played in year {cur_year} for game {context.game.id}")
        return

    # Создаем список ID исключенных лидеров
    excluded_leader_ids = [leader.id for leader, _ in year_leaders]

    # Исключаем деактивированных игроков из кандидатов
    deactivated_ids = get_deactivated_player_ids(context.db_session, context.game.id)

    # Создаем список кандидатов, исключая всех лидеров и деактивированных
    candidates = [player for player, _ in player_weights if player.id not in excluded_leader_ids and player.id not in deactivated_ids]

    # Создаём словарь с количеством побед для каждого игрока
    player_wins = {player.id: wins for player, wins in player_weights}

    # Подготавливаем информацию об исключенных лидерах для сохранения
    excluded_leaders_data = [{"player_id": leader.id, "wins": wins} for leader, wins in year_leaders]

    # Сначала создаём запись FinalVoting без voting_message_id
    # Конвертируем current_dt в UTC naive для хранения в БД
    started_at_utc = current_dt.astimezone(ZoneInfo('UTC')).replace(tzinfo=None)

    final_voting = FinalVoting(
        game_id=context.game.id,
        year=cur_year,
        poll_id='',  # Больше не используется для кастомного голосования
        poll_message_id=0,  # Временное значение, будет обновлено
        started_at=started_at_utc,
        missed_days_count=effective_missed_days,
        missed_days_list=json.dumps(missed_days),
        votes_data='{}',  # Инициализируем пустым JSON объектом
        is_results_hidden=True,  # Скрываем результаты до завершения
        voting_message_id=None  # Будет установлено после отправки сообщения
    )
    context.db_session.add(final_voting)
    context.db_session.flush()  # Получаем ID для использования в callback_data

    # Создаём клавиатуру с кнопками кандидатов, исключая всех лидеров
    keyboard = create_voting_keyboard(
        candidates,
        voting_id=final_voting.id,
        votes_per_row=2,
        chat_id=update.effective_chat.id,
        player_wins=player_wins,
        excluded_players=excluded_leader_ids
    )

    logger.info(f"Created keyboard with {len(keyboard.inline_keyboard)} rows")
    logger.info(f"FinalVoting ID: {final_voting.id}")

    # Формируем и отправляем объединённое сообщение с информацией и кнопками голосования
    # Включаем информацию об исключенных лидерах
    message_text = format_weights_message(
        player_weights,
        missed_count,
        max_votes,
        excluded_leaders=year_leaders
    )
    voting_message = await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text=message_text,
        parse_mode="MarkdownV2",
        reply_markup=keyboard
    )

    # Обновляем запись с ID сообщения голосования
    final_voting.voting_message_id = voting_message.message_id

    # Сохраняем информацию об исключенных лидерах в новое поле excluded_leaders_data
    final_voting.excluded_leaders_data = json.dumps(excluded_leaders_data)
    context.db_session.commit()

    logger.info(f"Final voting created for game {context.game.id}, year {cur_year}, voting_message_id {voting_message.message_id}")
    logger.info(f"Excluded leaders: {excluded_leader_ids}")


async def handle_vote_callback(update: Update, context: ECallbackContext):
    """Обработчик нажатий на кнопки голосования"""
    from bot.handlers.game.voting_helpers import parse_vote_callback_data

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Vote callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения voting_id и candidate_id
        voting_id, candidate_id = parse_vote_callback_data(query.data)
        logger.info(f"Parsed callback: voting_id={voting_id}, candidate_id={candidate_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        query.answer("❌ Ошибка обработки голоса")
        return

    # Загружаем FinalVoting по voting_id
    final_voting = context.db_session.query(FinalVoting).filter_by(
        id=voting_id
    ).one_or_none()

    if final_voting is None:
        logger.warning(f"FinalVoting not found for id {voting_id}")
        query.answer("❌ Голосование не найдено")
        return

    # Проверяем, что голосование ещё активно
    if final_voting.ended_at is not None:
        logger.info(f"Voting {voting_id} already ended")
        await query.answer(VOTING_ENDED_RESPONSE)
        return

    # Загружаем текущие голоса из votes_data
    votes_data = json.loads(final_voting.votes_data)
    user_id = str(query.from_user.id)  # Используем строковый ключ для JSON

    # Получаем список голосов пользователя (или создаём пустой)
    user_votes = votes_data.get(user_id, [])

    # Рассчитываем максимальное количество выборов для данного голосования
    from bot.handlers.game.voting_helpers import calculate_max_votes
    max_votes = calculate_max_votes(final_voting.missed_days_count, update.effective_chat.id)

    # Toggle логика: добавляем или удаляем candidate_id
    if candidate_id in user_votes:
        # Удаляем голос
        user_votes.remove(candidate_id)
        answer_text = "✅ Голос отменён"
        logger.info(f"User {user_id} removed vote for candidate {candidate_id}")
    else:
        # Проверяем лимит выборов перед добавлением
        if len(user_votes) >= max_votes:
            answer_text = f"❌ Превышен лимит выборов ({max_votes})"
            logger.info(f"User {user_id} exceeded vote limit {max_votes}")
            await query.answer(answer_text)
            return

        # Добавляем голос
        user_votes.append(candidate_id)
        answer_text = "✅ Голос учтён"
        logger.info(f"User {user_id} added vote for candidate {candidate_id}")

    # Обновляем голоса пользователя
    votes_data[user_id] = user_votes

    # Сохраняем обновлённые голоса обратно в votes_data
    final_voting.votes_data = json.dumps(votes_data)
    context.db_session.commit()

    # Отвечаем на callback
    await query.answer(answer_text)

    logger.info(f"Vote processed for voting {voting_id}, user {user_id}, candidate {candidate_id}")


@ensure_game
async def pidorfinalstatus_cmd(update: Update, context: GECallbackContext):
    """Показать статус финального голосования"""
    from bot.handlers.game.text_static import (
        FINAL_VOTING_STATUS_NOT_STARTED,
        FINAL_VOTING_STATUS_ACTIVE,
        FINAL_VOTING_STATUS_ACTIVE_WITH_VOTERS,
        FINAL_VOTING_STATUS_COMPLETED
    )
    from bot.handlers.game.voting_helpers import count_voters

    logger.info(f"pidorfinalstatus_cmd started for chat {update.effective_chat.id}")

    # Получаем текущий год
    current_dt = current_datetime()
    cur_year = current_dt.year

    # Находим запись FinalVoting для текущего года и игры
    final_voting = context.db_session.query(FinalVoting).filter_by(
        game_id=context.game.id,
        year=cur_year
    ).one_or_none()

    # Если запись не найдена - показываем статус "не запущено"
    if final_voting is None:
        await update.effective_chat.send_message(
            FINAL_VOTING_STATUS_NOT_STARTED,
            parse_mode="MarkdownV2"
        )
        logger.info(f"Final voting not started for game {context.game.id}, year {cur_year}")
        return

    # Если ended_at is None - показываем статус "активно"
    if final_voting.ended_at is None:
        # Конвертируем started_at для отображения
        # Проверяем, является ли started_at timezone-aware
        if final_voting.started_at.tzinfo is None:
            # Если naive, предполагаем что это уже Moscow time (для совместимости с тестами)
            started_at_moscow = final_voting.started_at.replace(tzinfo=MOSCOW_TZ)
        else:
            # Если уже aware, конвертируем в Moscow TZ
            started_at_moscow = final_voting.started_at.astimezone(MOSCOW_TZ)
        # Форматируем дату для вывода
        started_str = started_at_moscow.strftime("%d\\.%m\\.%Y %H:%M МСК")

        # Подсчитываем количество проголосовавших
        voters_count = count_voters(final_voting.votes_data)

        message = FINAL_VOTING_STATUS_ACTIVE_WITH_VOTERS.format(
            started_at=started_str,
            missed_days=final_voting.missed_days_count,
            voters_count=voters_count
        )
        await update.effective_chat.send_message(message, parse_mode="MarkdownV2")
        logger.info(f"Final voting active for game {context.game.id}, year {cur_year}, voters: {voters_count}")
        return

    # Если ended_at is not None - показываем статус "завершено"
    # Загружаем информацию о победителях из winners_data
    try:
        winners_data = json.loads(final_voting.winners_data)
        if winners_data:
            # Загружаем объекты победителей
            winner_names = []
            for winner_info in winners_data:
                winner = context.db_session.query(TGUser).filter_by(id=winner_info['winner_id']).one()
                winner_names.append(escape_markdown2(winner.full_username()))
            winners_text = ', '.join(winner_names)
        else:
            # Fallback на старое поле winner_id
            winners_text = escape_markdown2(final_voting.winner.full_username()) if final_voting.winner else "Нет победителей"
    except (json.JSONDecodeError, KeyError):
        # Fallback на старое поле winner_id
        winners_text = escape_markdown2(final_voting.winner.full_username()) if final_voting.winner else "Нет победителей"

    # Конвертируем ended_at для отображения
    # Проверяем, является ли ended_at timezone-aware
    if final_voting.ended_at.tzinfo is None:
        # Если naive, предполагаем что это уже Moscow time (для совместимости с тестами)
        ended_at_moscow = final_voting.ended_at.replace(tzinfo=MOSCOW_TZ)
    else:
        # Если уже aware, конвертируем в Moscow TZ
        ended_at_moscow = final_voting.ended_at.astimezone(MOSCOW_TZ)
    ended_str = ended_at_moscow.strftime("%d\\.%m\\.%Y %H:%M МСК")

    message = FINAL_VOTING_STATUS_COMPLETED.format(
        winner=winners_text,
        ended_at=ended_str,
        missed_days=final_voting.missed_days_count
    )
    await update.effective_chat.send_message(message, parse_mode="MarkdownV2")

    # Логируем всех победителей
    winners_log = winners_text.replace('\\', '')  # Убираем экранирование для лога
    logger.info(f"Final voting completed for game {context.game.id}, year {cur_year}, winners: {winners_log}")


@ensure_game
async def pidorfinalclose_cmd(update: Update, context: GECallbackContext):
    """Завершить финальное голосование вручную (только для администраторов)"""
    from bot.handlers.game.text_static import (
        FINAL_VOTING_CLOSE_SUCCESS,
        FINAL_VOTING_CLOSE_ERROR_NOT_ADMIN,
        FINAL_VOTING_CLOSE_ERROR_NOT_ACTIVE,
        FINAL_VOTING_RESULTS
    )
    from bot.handlers.game.voting_helpers import finalize_voting, format_voting_results

    logger.info(f"pidorfinalclose_cmd started for chat {update.effective_chat.id}")

    # Получаем текущий год
    current_dt = current_datetime()
    cur_year = current_dt.year

    # Находим активное голосование для текущего года
    final_voting = context.db_session.query(FinalVoting).filter_by(
        game_id=context.game.id,
        year=cur_year
    ).one_or_none()

    # Проверяем, что голосование существует и активно
    if final_voting is None or final_voting.ended_at is not None:
        await update.effective_chat.send_message(
            FINAL_VOTING_CLOSE_ERROR_NOT_ACTIVE,
            parse_mode="MarkdownV2"
        )
        logger.warning(f"No active voting found for game {context.game.id}, year {cur_year}")
        return

    # Проверяем, что команду вызвал администратор чата
    try:
        chat_member = await context.bot.get_chat_member(
            chat_id=update.effective_chat.id,
            user_id=update.effective_user.id
        )
        is_admin = chat_member.status in ['creator', 'administrator']
    except Exception as e:
        logger.error(f"Failed to check admin status: {e}")
        is_admin = False

    if not is_admin:
        await update.effective_chat.send_message(
            FINAL_VOTING_CLOSE_ERROR_NOT_ADMIN,
            parse_mode="MarkdownV2"
        )
        logger.warning(f"Non-admin user {update.effective_user.id} tried to close voting")
        return

    # Проверяем, что команду вызвал разрешенный пользователь
    allowed_closers = get_allowed_final_voting_closers()
    user_username = context.tg_user.full_username()

    # Если список разрешенных пользователей не пуст, проверяем username
    if allowed_closers and user_username not in allowed_closers:
        await update.effective_chat.send_message(
            FINAL_VOTING_CLOSE_ERROR_NOT_AUTHORIZED,
            parse_mode="MarkdownV2"
        )
        logger.warning(f"User {update.effective_user.id} with username '{user_username}' tried to close voting")
        return

    # Проверяем, что прошло не менее 24 часов с момента старта голосования (пропускаем для тестового чата)
    if not is_test_chat(update.effective_chat.id):
        from datetime import timedelta
        min_voting_duration = timedelta(hours=24)

        # Конвертируем started_at и current_dt для корректного сравнения
        # Проверяем, является ли started_at timezone-aware
        if final_voting.started_at.tzinfo is None:
            # Если naive, предполагаем что это уже Moscow time (для совместимости с тестами)
            started_at_moscow = final_voting.started_at.replace(tzinfo=MOSCOW_TZ)
        else:
            # Если уже aware, конвертируем в Moscow TZ
            started_at_moscow = final_voting.started_at.astimezone(MOSCOW_TZ)

        # Также проверяем current_dt (может быть naive в тестах)
        if current_dt.tzinfo is None:
            # Если naive, предполагаем что это Moscow TZ
            current_dt_aware = current_dt.replace(tzinfo=MOSCOW_TZ)
        else:
            current_dt_aware = current_dt

        time_since_start = current_dt_aware - started_at_moscow

        if time_since_start < min_voting_duration:
            remaining_time = min_voting_duration - time_since_start
            hours_remaining = int(remaining_time.total_seconds() // 3600)
            minutes_remaining = int((remaining_time.total_seconds() % 3600) // 60)

            await update.effective_chat.send_message(
                f"❌ *Ошибка\\!* Голосование можно завершить только через 24 часа после старта\\.\n\n"
                f"Осталось: *{format_number(hours_remaining)}* ч\\. *{format_number(minutes_remaining)}* мин\\.",
                parse_mode="MarkdownV2"
            )
            logger.warning(f"Attempt to close voting too early. Time since start: {time_since_start}")
            return

    # Отправляем сообщение о начале подсчёта
    await update.effective_chat.send_message(
        FINAL_VOTING_CLOSE_SUCCESS,
        parse_mode="MarkdownV2"
    )

    # Загружаем информацию обо всех исключенных лидерах из excluded_leaders_data
    # Проверяем, что excluded_leaders_data - это строка, а не MagicMock (для тестов)
    if isinstance(final_voting.excluded_leaders_data, str):
        excluded_leaders_data = json.loads(final_voting.excluded_leaders_data or '[]')
    else:
        # Для тестов, когда excluded_leaders_data мокается
        excluded_leaders_data = []
    excluded_leader_ids = [leader['player_id'] for leader in excluded_leaders_data]
    logger.info(f"Excluded leaders from voting: {excluded_leader_ids}")

    deactivated_ids = get_deactivated_player_ids(context.db_session, context.game.id)

    # Вызываем функцию подсчёта результатов с передачей списка исключенных лидеров и деактивированных
    winners, results = finalize_voting(final_voting, context, excluded_player_ids=excluded_leader_ids, deactivated_player_ids=deactivated_ids)

    # Создаем записи GameResult для победителей
    from bot.handlers.game.voting_helpers import create_game_results_for_winners
    missed_days_list = json.loads(final_voting.missed_days_list)
    create_game_results_for_winners(
        winners,
        missed_days_list,
        final_voting.game_id,
        final_voting.year,
        context.db_session,
        winners_data=final_voting.winners_data
    )

    # Форматируем результаты голосования с отображением процентов
    winners_text, voting_results_text, days_distribution_text = format_voting_results(
        winners, results, final_voting.missed_days_count, context.db_session
    )

    # Получаем итоговую статистику года
    stmt_final = select(TGUser, func.count(GameResult.winner_id).label('count')) \
        .join(TGUser, GameResult.winner_id == TGUser.id) \
        .filter(GameResult.game_id == final_voting.game_id, GameResult.year == final_voting.year) \
        .group_by(TGUser) \
        .order_by(text('count DESC')) \
        .limit(10)
    final_stats = context.db_session.exec(stmt_final).all()

    year_stats_list = build_player_table(final_stats)

    # Формируем итоговое сообщение
    results_message = FINAL_VOTING_RESULTS.format(
        winners=winners_text,
        voting_results=voting_results_text,
        days_distribution=days_distribution_text,
        year_stats=year_stats_list
    )
    logger.info(f"pidorfinalclose_cmd send message {results_message}")

    # Отправляем сообщение с результатами
    await update.effective_chat.send_message(
        results_message,
        parse_mode="MarkdownV2"
    )

    # Формируем строку с именами победителей для логирования
    winners_log = ', '.join([winner.full_username() for _, winner in winners])
    logger.info(f"Final voting manually closed for game {context.game.id}, year {cur_year}, winners: {winners_log}")


def build_coins_table(
    player_list: list[tuple[TGUser, int]], deposits: Optional[dict] = None, debtor_ids: Optional[set] = None
) -> str:
    """
    Построить таблицу для отображения топа по койнам (deposits: user_id -> тело открытого вклада,
    debtor_ids: должники без Telegram-тега).
    """
    from bot.handlers.game.text_static import COINS_LIST_DEPOSIT, CREDIT_DEBTOR_MARK
    deposits = deposits or {}
    debtor_ids = debtor_ids or set()
    result = []
    for number, (tg_user, amount) in enumerate(player_list, 1):
        deposit_amount = deposits.get(tg_user.id, 0)
        deposit = COINS_LIST_DEPOSIT.format(amount=format_number(deposit_amount)) if deposit_amount > 0 else ""
        if tg_user.id in debtor_ids:
            deposit += CREDIT_DEBTOR_MARK
        result.append(COINS_LIST_ITEM.format(number=number,
                                             username=escape_markdown2(tg_user.full_username()),
                                             # долг по кредиту может увести сумму в минус
                                             amount=format_number(amount).replace('-', '\\-'),
                                             deposit=deposit))
    return ''.join(result)


@ensure_game
async def pidorcoinsme_cmd(update: Update, context: GECallbackContext):
    """Показать личный баланс пидор-койнов"""
    logger.info(f"pidorcoinsme_cmd started for chat {update.effective_chat.id}")

    # Получаем баланс текущего пользователя
    from bot.handlers.game.deposit_service import settle_matured_deposits
    from bot.handlers.game.coin_service import get_open_deposit_amounts
    from bot.handlers.game.text_static import COINS_PERSONAL_DEPOSIT

    # Созревшие вклады выплачиваются тихо, до подсчёта баланса
    settle_matured_deposits(
        context.db_session, context.game.id, current_datetime().date(), auto_commit=True
    )
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    deposit_amount = get_open_deposit_amounts(context.db_session, context.game.id).get(context.tg_user.id, 0)

    message = COINS_PERSONAL.format(
        username=escape_markdown2(context.tg_user.full_username()),
        amount=format_number(balance)
    )
    if deposit_amount > 0:
        from bot.handlers.game.deposit_service import get_open_deposit
        from bot.handlers.game.shop_helpers import format_date_readable
        deposit = get_open_deposit(context.db_session, context.game.id, context.tg_user.id)
        matures = format_date_readable(
            deposit.matures_on.year, deposit.matures_on.timetuple().tm_yday
        ) if deposit is not None else ""
        message += COINS_PERSONAL_DEPOSIT.format(
            amount=format_number(deposit_amount), matures=escape_markdown2(matures),
        )
    from bot.handlers.game import credit_service
    credit = credit_service.get_open_credit(context.db_session, context.game.id, context.tg_user.id)
    if credit is not None:
        from bot.handlers.game.shop_helpers import format_date_readable
        from bot.handlers.game.text_static import COINS_PERSONAL_CREDIT, COINS_PERSONAL_CREDIT_OVERDUE
        template = COINS_PERSONAL_CREDIT_OVERDUE if credit.overdue_since else COINS_PERSONAL_CREDIT
        due_on = credit_service.get_due_on(credit, current_datetime().date())
        message += template.format(
            amount=format_number(credit_service.get_debt_left(credit)),
            due=escape_markdown2(format_date_readable(due_on.year, due_on.timetuple().tm_yday)),
        )
    await update.effective_chat.send_message(message, parse_mode="MarkdownV2")
    logger.info(f"Showed coin balance for user {context.tg_user.id}: {balance} coins")


@ensure_game
async def pidorcoinsstats_cmd(update: Update, context: GECallbackContext):
    """Показать топ по пидор-койнам за текущий год"""
    logger.info(f"pidorcoinsstats_cmd started for chat {update.effective_chat.id}")

    # Получаем текущий год
    cur_year = current_datetime().year

    # Получаем топ по койнам за текущий год
    # Тела открытых вкладов считаются в годовом топе независимо от флага: койны нельзя спрятать на вкладе
    leaderboard = get_leaderboard_by_year_with_deposits(context.db_session, context.game.id, cur_year, limit=50)

    if len(leaderboard) == 0:
        await update.effective_chat.send_message(
            "📊 В этом году ещё нет пидор\\-койнов\\!",
            parse_mode="MarkdownV2"
        )
        return

    from bot.handlers.game.coin_service import get_open_deposit_amounts
    deposits = get_open_deposit_amounts(context.db_session, context.game.id)
    from bot.handlers.game import credit_service
    debtor_ids = credit_service.get_unmarked_debtor_ids(context.db_session, context.game.id)
    player_table = build_coins_table(leaderboard, deposits, debtor_ids)
    answer = COINS_CURRENT_YEAR.format(player_stats=player_table,
                                       player_count=len(context.game.players))
    await update.effective_chat.send_message(answer, parse_mode="MarkdownV2")
    logger.info(f"Showed coin stats for year {cur_year}, {len(leaderboard)} players")


@ensure_game
async def pidornews_cmd(update: Update, context: GECallbackContext):
    """Показать актуальную запись changelog по запросу."""
    from bot.handlers.game.changelog_service import send_current_changelog

    sent = await send_current_changelog(update, context, mark_as_seen=False)
    if not sent:
        await update.effective_chat.send_message(
            "ℹ️ Новости PidorBot пока недоступны в этом чате."
        )


@ensure_game
async def pidorshop_cmd(update: Update, context: GECallbackContext):
    """Открыть магазин пидор-койнов с интерактивным меню"""
    from bot.handlers.game.shop_helpers import create_shop_keyboard, format_shop_menu_message
    from bot.handlers.game.shop_service import get_active_effects
    from bot.handlers.game.config import get_config

    logger.info(f"pidorshop_cmd started for chat {update.effective_chat.id}, user {context.tg_user.id}")

    from bot.handlers.game.deposit_service import add_deposit_status, settle_matured_deposits

    current_dt = current_datetime()
    current_date = current_dt.date()
    config = get_config(update.effective_chat.id)

    # Созревшие вклады выплачиваются тихо, до подсчёта баланса
    settle_matured_deposits(context.db_session, context.game.id, current_date, auto_commit=True)

    # Получаем баланс текущего пользователя
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    logger.debug(f"User {context.tg_user.id} balance: {balance}")

    # Получаем информацию об активных эффектах
    active_effects = get_active_effects(
        context.db_session, context.game.id, context.tg_user.id,
        current_date, immunity_cooldown_days=config.constants.immunity_cooldown_days
    )
    if config.constants.deposit_enabled:
        add_deposit_status(context.db_session, context.game.id, context.tg_user.id, active_effects)

    from bot.handlers.game import credit_service
    credit_service.add_credit_status(
        context.db_session, context.game.id, context.tg_user.id, active_effects, current_date
    )

    from bot.handlers.game.jail_handlers import build_prisoner_view
    prisoner = build_prisoner_view(
        context.db_session, context.game.id, context.tg_user.id, context.tg_user.tg_id,
        config.constants, balance=balance, active_effects=active_effects,
    )
    if prisoner is not None:
        await update.effective_chat.send_message(
            text=prisoner[0], parse_mode="HTML", reply_markup=prisoner[1],
        )
        return

    # Создаём клавиатуру магазина с owner_user_id для проверки прав и информацией об активных эффектах
    # ВАЖНО: используем tg_id (Telegram ID), а не id (внутренний ID БД)
    logger.info(f"Creating shop keyboard with owner_user_id (tg_id): {context.tg_user.tg_id}")
    keyboard = create_shop_keyboard(owner_user_id=context.tg_user.tg_id, chat_id=update.effective_chat.id, active_effects=active_effects)

    # Форматируем сообщение с балансом, именем пользователя, списком товаров и информацией об активных эффектах
    user_name = context.tg_user.full_username()
    message_text = format_shop_menu_message(balance, update.effective_chat.id, user_name, active_effects)

    # Отправляем сообщение с inline-кнопками
    await update.effective_chat.send_message(
        text=message_text,
        parse_mode="MarkdownV2",
        reply_markup=keyboard
    )

    logger.info(f"Shop menu sent to user {context.tg_user.id} with balance {balance}")


@ensure_game
async def handle_shop_immunity_callback(update: Update, context: GECallbackContext):
    """Обработчик нажатия кнопки защиты — показывает выбор игрока"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_double_chance_keyboard
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_immunity_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop immunity callback from user {query.from_user.id} in chat {update.effective_chat.id}")

    try:
        item_type, owner_user_id = parse_shop_callback_data(query.data)
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    config = get_config(update.effective_chat.id)
    immunity_msgs = get_immunity_messages(config)

    players = get_active_players(context.db_session, context.game.id)

    if len(players) < 1:
        await query.answer("❌ Нет игроков для защиты", show_alert=True)
        return

    # Переиспользуем клавиатуру двойного шанса с другим callback_prefix
    keyboard = create_double_chance_keyboard(
        players, owner_user_id=context.tg_user.tg_id, callback_prefix="shop_immunity_target"
    )

    try:
        await query.edit_message_text(
            text=immunity_msgs['select_player'],
            parse_mode="MarkdownV2",
            reply_markup=keyboard
        )
        await query.answer()
        logger.info(f"Showed immunity player selection for user {context.tg_user.id}")
    except Exception as e:
        logger.error(f"Failed to show immunity selection: {e}")
        await query.answer("❌ Ошибка при отображении списка игроков")


@ensure_game
async def handle_shop_immunity_target_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора цели для защиты и покупки"""
    from bot.handlers.game.shop_service import buy_immunity
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_immunity_messages
    from bot.handlers.game.shop_helpers import format_date_readable
    from bot.handlers.game.shop_service import get_or_create_player_effects
    from sqlmodel import select as sa_select

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop immunity target callback from user {query.from_user.id}, data: {query.data}")

    try:
        # Формат: shop_immunity_target_{target_user_id}_{owner_user_id}
        parts = query.data.split('_')
        owner_user_id = int(parts[-1])
        target_user_id = int(parts[-2])
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    from bot.handlers.game.config import get_config
    config = get_config(update.effective_chat.id)
    immunity_msgs = get_immunity_messages(config)
    current_dt = current_datetime()
    current_date = current_dt.date()
    cur_year = current_dt.year

    success, message, commission = buy_immunity(
        context.db_session,
        context.game.id,
        context.tg_user.id,
        target_user_id,
        cur_year,
        current_date
    )

    if success:
        balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
        target_effect = get_or_create_player_effects(context.db_session, context.game.id, target_user_id)
        date_str = escape_markdown2(format_date_readable(target_effect.immunity_year, target_effect.immunity_day))

        if target_user_id == context.tg_user.id:
            response_text = immunity_msgs['purchase_success'].format(
                date=date_str,
                balance=format_number(balance),
                commission=format_number(commission)
            )
            await query.answer("✅ Защита куплена!", show_alert=True)
        else:
            stmt = sa_select(TGUser).where(TGUser.id == target_user_id)
            target_user = context.db_session.exec(stmt).first()
            target_username = escape_markdown2(target_user.full_username()) if target_user else str(target_user_id)
            response_text = immunity_msgs['purchase_success_for_other'].format(
                target_username=target_username,
                date=date_str,
                balance=format_number(balance),
                commission=format_number(commission)
            )
            await query.answer("✅ Защита куплена!", show_alert=True)

        logger.info(f"User {context.tg_user.id} bought immunity for {target_user_id} in game {context.game.id}")
        try:
            await query.edit_message_text(text=response_text, parse_mode="MarkdownV2")
        except Exception as e:
            logger.error(f"Failed to update message: {e}")
    else:
        if message == "insufficient_funds":
            balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
            response_text = immunity_msgs['error_insufficient_funds'].format(balance=format_number(balance))
        elif message in ("jailed", "target_jailed"):
            from bot.handlers.game.text_static import JAIL_BLOCKED, JAIL_TARGET_JAILED
            response_text = escape_markdown2(
                JAIL_BLOCKED if message == "jailed" else JAIL_TARGET_JAILED
            )
        elif message == "credit_overdue":
            from bot.handlers.game.text_static import CREDIT_BLOCK_OVERDUE
            response_text = escape_markdown2(CREDIT_BLOCK_OVERDUE)
        elif message.startswith("already_protected:"):
            existing_buyer_id = int(message.split(":")[1])
            stmt = sa_select(TGUser).where(TGUser.id == existing_buyer_id)
            buyer_user = context.db_session.exec(stmt).first()
            buyer_username = escape_markdown2(buyer_user.full_username()) if buyer_user else str(existing_buyer_id)
            stmt2 = sa_select(TGUser).where(TGUser.id == target_user_id)
            target_user = context.db_session.exec(stmt2).first()
            target_username = escape_markdown2(target_user.full_username()) if target_user else str(target_user_id)
            response_text = immunity_msgs['error_already_protected'].format(
                target_username=target_username,
                buyer_username=buyer_username
            )
        elif message.startswith("cooldown:"):
            cooldown_date = message.split(":")[1]
            from datetime import datetime as dt_class
            date_obj = dt_class.fromisoformat(cooldown_date)
            date_str = escape_markdown2(format_date_readable(date_obj.year, date_obj.timetuple().tm_yday))
            response_text = immunity_msgs['error_cooldown'].format(date=date_str)
        else:
            response_text = "❌ Произошла ошибка при покупке"

        await query.answer("❌ Не удалось купить", show_alert=True)
        logger.warning(f"User {context.tg_user.id} failed to buy immunity for {target_user_id}: {message}")
        try:
            await query.edit_message_text(text=response_text, parse_mode="MarkdownV2")
        except Exception as e:
            logger.error(f"Failed to update message with error: {e}")


def build_double_chance_keyboard(db_session, game_id, config, players, owner_user_id, current_dt):
    """Клавиатура выбора цели двойного шанса с актуальными ценами на завтрашний день."""
    from bot.handlers.game.shop_helpers import create_double_chance_keyboard
    from bot.handlers.game.shop_service import (
        calculate_double_chance_price, calculate_next_day, get_double_chance_counts,
    )

    constants = config.constants
    next_year, next_day = calculate_next_day(current_dt.date(), current_dt.year)
    counts = get_double_chance_counts(db_session, game_id, next_year, next_day)
    prices = {
        player.id: (
            counts.get(player.id, 0),
            calculate_double_chance_price(constants, counts.get(player.id, 0)),
        )
        for player in players
    }
    return create_double_chance_keyboard(
        players,
        owner_user_id=owner_user_id,
        double_chance_prices=prices,
        show_counts=constants.double_chance_price_step > 0,
    )


@ensure_game
async def handle_shop_double_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора игрока для двойного шанса"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_double_chance_keyboard
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_double_chance_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop double chance callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
        logger.info(f"Callback data: {query.data}")
        logger.info(f"Query from user ID: {query.from_user.id}")
        logger.info(f"Owner user ID: {owner_user_id}")
        logger.info(f"Match check: {query.from_user.id} == {owner_user_id} -> {query.from_user.id == owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # ВАЖНО: Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        logger.warning(f"Callback data was: {query.data}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем конфигурацию и сообщения
    config = get_config(update.effective_chat.id)
    double_chance_msgs = get_double_chance_messages(config)

    # Получаем список игроков из игры
    players = get_active_players(context.db_session, context.game.id)

    if len(players) < 2:
        await query.answer("❌ Недостаточно игроков для двойного шанса", show_alert=True)
        logger.warning(f"Not enough players for double chance in game {context.game.id}")
        return

    # Создаём клавиатуру с игроками (с ценами на завтра)
    keyboard = build_double_chance_keyboard(
        context.db_session, context.game.id, config, players,
        owner_user_id=context.tg_user.tg_id, current_dt=current_datetime(),
    )

    # Отправляем сообщение с выбором игрока
    try:
        await query.edit_message_text(
            text=double_chance_msgs['select_player'],
            parse_mode="MarkdownV2",
            reply_markup=keyboard
        )
        await query.answer()
        logger.info(f"Showed double chance player selection for user {context.tg_user.id}")
    except Exception as e:
        logger.error(f"Failed to show double chance selection: {e}")
        await query.answer("❌ Ошибка при отображении списка игроков")


@ensure_game
async def handle_shop_predict_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора кандидатов для предсказания"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_prediction_keyboard
    from bot.handlers.game.prediction_service import calculate_candidates_count, get_or_create_prediction_draft
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop predict callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # ВАЖНО: Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем список игроков из игры
    players = get_active_players(context.db_session, context.game.id)

    if len(players) < 2:
        await query.answer("❌ Недостаточно игроков для предсказания", show_alert=True)
        logger.warning(f"Not enough players for prediction in game {context.game.id}")
        return

    # Рассчитываем количество кандидатов
    candidates_count = calculate_candidates_count(len(players))
    logger.info(f"Calculated {candidates_count} candidates for {len(players)} players")

    # Создаём или получаем черновик в БД
    draft = get_or_create_prediction_draft(
        context.db_session,
        context.game.id,
        context.tg_user.id,
        candidates_count
    )

    # Получаем текущий выбор из черновика
    import json
    selected_ids = json.loads(draft.selected_user_ids)

    # Создаём клавиатуру с игроками для множественного выбора
    keyboard = create_prediction_keyboard(
        players,
        owner_user_id=context.tg_user.tg_id,
        candidates_count=candidates_count,
        selected_ids=selected_ids
    )

    # Формируем сообщение
    message_text = (
        f"🔮 *Предсказание пидора дня*\n\n"
        f"Выберите *{candidates_count}* кандидат{'а' if candidates_count < 5 else 'ов'} "
        f"из {len(players)} игроков\\.\n\n"
        f"Если любой из них станет пидором — вы получите *\\+30* 💰\\!"
    )

    # Отправляем сообщение с выбором кандидатов
    try:
        await query.edit_message_text(
            text=message_text,
            parse_mode="MarkdownV2",
            reply_markup=keyboard
        )
        await query.answer()
        logger.info(f"Showed prediction candidates selection for user {context.tg_user.id}")
    except Exception as e:
        logger.error(f"Failed to show prediction selection: {e}")
        await query.answer("❌ Ошибка при отображении списка игроков")


@ensure_game
async def handle_shop_predict_select_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора кандидата для предсказания"""
    from bot.handlers.game.shop_helpers import create_prediction_keyboard
    from bot.handlers.game.prediction_service import calculate_candidates_count, get_prediction_draft, update_prediction_draft
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP
    import json

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Predict select callback from user {query.from_user.id}")
    logger.info(f"Callback data: {query.data}")

    # Парсим callback_data: shop_predict_select_{player_id}_{owner_user_id}
    try:
        parts = query.data.split('_')
        if len(parts) < 4:
            raise ValueError(f"Invalid callback_data format: {query.data}")

        player_id = int(parts[3])
        owner_user_id = int(parts[4])

        logger.info(f"Parsed: player_id={player_id}, owner_user_id={owner_user_id}")
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем права
    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем черновик из БД
    draft = get_prediction_draft(context.db_session, context.game.id, context.tg_user.id)

    if not draft:
        await query.answer("❌ Черновик не найден", show_alert=True)
        logger.error(f"Draft not found for user {context.tg_user.id} in game {context.game.id}")
        return

    # Получаем текущий выбор из черновика
    selected = json.loads(draft.selected_user_ids)

    # Рассчитываем нужное количество кандидатов
    players = get_active_players(context.db_session, context.game.id)
    candidates_count = calculate_candidates_count(len(players))

    # Добавляем/убираем кандидата
    if player_id in selected:
        selected.remove(player_id)
        await query.answer("❌ Кандидат убран")
    elif len(selected) < candidates_count:
        selected.append(player_id)
        await query.answer(f"✅ Кандидат добавлен ({len(selected)}/{candidates_count})")
    else:
        await query.answer(f"❌ Уже выбрано {candidates_count} кандидатов", show_alert=True)
        return

    # Обновляем черновик в БД
    update_prediction_draft(context.db_session, draft.id, selected)

    # Обновляем клавиатуру
    keyboard = create_prediction_keyboard(
        players,
        owner_user_id=context.tg_user.tg_id,
        candidates_count=candidates_count,
        selected_ids=selected
    )

    # Формируем обновлённое сообщение
    message_text = (
        f"🔮 *Предсказание пидора дня*\n\n"
        f"Выберите *{candidates_count}* кандидат{'а' if candidates_count < 5 else 'ов'} "
        f"из {len(players)} игроков\\.\n\n"
        f"Выбрано: *{len(selected)}/{candidates_count}*\n\n"
        f"Если любой из них станет пидором — вы получите *\\+30* 💰\\!"
    )

    try:
        await query.edit_message_text(
            text=message_text,
            parse_mode="MarkdownV2",
            reply_markup=keyboard
        )
    except Exception as e:
        logger.error(f"Failed to update prediction selection: {e}")


@ensure_game
async def handle_shop_predict_confirm_callback(update: Update, context: GECallbackContext):
    """Обработчик подтверждения предсказания с несколькими кандидатами"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data
    from bot.handlers.game.shop_service import create_prediction
    from bot.handlers.game.prediction_service import get_prediction_draft, delete_prediction_draft
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_prediction_messages
    from bot.handlers.game.config import get_config
    import json

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop predict confirm callback from user {query.from_user.id}")
    logger.info(f"Callback data: {query.data}")

    # Парсим callback_data: shop_predict_confirm_{owner_user_id}
    try:
        parts = query.data.split('_')
        if len(parts) < 3:
            raise ValueError(f"Invalid callback_data format: {query.data}")

        owner_user_id = int(parts[-1])
        logger.info(f"Parsed callback: owner_user_id={owner_user_id}")
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем права
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем конфигурацию и сообщения
    config = get_config(update.effective_chat.id)
    prediction_msgs = get_prediction_messages(config)

    # Получаем черновик из БД
    draft = get_prediction_draft(context.db_session, context.game.id, context.tg_user.id)

    if not draft:
        await query.answer("❌ Черновик не найден", show_alert=True)
        logger.error(f"Draft not found for user {context.tg_user.id} in game {context.game.id}")
        return

    # Получаем выбранных кандидатов из черновика
    selected = json.loads(draft.selected_user_ids)

    if not selected:
        await query.answer("❌ Выберите кандидатов!", show_alert=True)
        return

    # Получаем текущую дату
    current_dt = current_datetime()
    current_date = current_dt.date()
    cur_year = current_dt.year

    # Вычисляем завтрашний день (день действия предсказания)
    from bot.handlers.game.shop_service import calculate_next_day
    target_year, target_day = calculate_next_day(current_date, cur_year)

    # Вызываем функцию создания предсказания со списком кандидатов
    success, message, commission = create_prediction(
        context.db_session,
        context.game.id,
        context.tg_user.id,
        selected,  # Передаём список ID кандидатов
        target_year,
        target_day
    )

    if success:
        # Удаляем черновик после успешного создания предсказания
        delete_prediction_draft(context.db_session, context.game.id, context.tg_user.id)

        # Получаем новый баланс
        balance = get_balance(context.db_session, context.game.id, context.tg_user.id)

        # Получаем имена кандидатов
        candidate_names = []
        for player in get_active_players(context.db_session, context.game.id):
            if player.id in selected:
                candidate_names.append(escape_markdown2(player.full_username()))

        # Вычисляем завтрашний день для отображения
        from bot.handlers.game.shop_helpers import format_date_readable
        date_str = escape_markdown2(format_date_readable(target_year, target_day))

        # Формируем сообщение
        candidates_text = ', '.join(candidate_names)
        response_text = (
            f"🔮 *Предсказание создано\\!*\n\n"
            f"Ваши кандидаты на {date_str}:\n"
            + '\n'.join(f"• {name}" for name in candidate_names) +
            f"\n\nЕсли любой из них станет пидором — вы получите *\\+30* 💰\\!\n\n"
            f"Списано: 3 койна\n"
            f"Комиссия в банк: {format_number(commission)} 🪙\n"
            f"💰 Ваш баланс: *{format_number(balance)}* 🪙"
        )

        await query.answer("✅ Предсказание создано!", show_alert=True)
        logger.info(f"User {context.tg_user.id} created prediction for users {selected} in game {context.game.id}")

        # Очищаем выбор из памяти (на случай если он там был)
        if 'prediction_selection' in context.user_data:
            context.user_data['prediction_selection'] = []

        # Отправляем сообщение с результатом
        await query.edit_message_text(
            text=response_text,
            parse_mode="MarkdownV2"
        )
    else:
        # Обрабатываем ошибки
        if message == "insufficient_funds":
            balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
            response_text = prediction_msgs['error_insufficient_funds'].format(balance=format_number(balance))
        elif message in ("jailed", "target_jailed"):
            from bot.handlers.game.text_static import JAIL_BLOCKED, JAIL_TARGET_JAILED
            response_text = escape_markdown2(
                JAIL_BLOCKED if message == "jailed" else JAIL_TARGET_JAILED
            )
        elif message == "credit_overdue":
            from bot.handlers.game.text_static import CREDIT_BLOCK_OVERDUE
            response_text = escape_markdown2(CREDIT_BLOCK_OVERDUE)
        elif message == "already_exists":
            response_text = prediction_msgs['error_already_exists']
        elif message == "self_prediction":
            response_text = prediction_msgs['error_self']
        else:
            response_text = "❌ Произошла ошибка при создании предсказания"

        await query.answer("❌ Не удалось создать предсказание", show_alert=True)
        logger.warning(f"User {context.tg_user.id} failed to create prediction: {message}")

        # Отправляем сообщение с ошибкой
        try:
            await query.edit_message_text(
                text=response_text,
                parse_mode="MarkdownV2"
            )
        except Exception as e:
            logger.error(f"Failed to update message with error: {e}")


@ensure_game
async def handle_shop_double_confirm_callback(update: Update, context: GECallbackContext):
    """Обработчик подтверждения покупки двойного шанса"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data
    from bot.handlers.game.shop_service import buy_double_chance
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_double_chance_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop double confirm callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    # Парсим callback_data с помощью единой функции парсинга
    try:
        # Форматы: shop_double_confirm_{target}_{owner} (старый, без цены)
        # и shop_double_confirm_{target}_{owner}_{price}
        if not query.data.startswith('shop_double_confirm_'):
            raise ValueError(f"Invalid callback_data format: {query.data}")

        parts = query.data.split('_')
        if len(parts) == 5:
            target_user_id = int(parts[3])
            owner_user_id = int(parts[4])
            callback_price = None
        elif len(parts) == 6:
            target_user_id = int(parts[3])
            owner_user_id = int(parts[4])
            callback_price = int(parts[5])
        else:
            raise ValueError(f"Invalid callback_data format: {query.data}")

        logger.info(f"Parsed callback: target_user_id={target_user_id}, owner_user_id={owner_user_id}")
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # ВАЖНО: Проверяем, что нажавший кнопку - это владелец магазина
    logger.info(f"Shop double confirm callback - Query from user ID: {query.from_user.id}")
    logger.info(f"Shop double confirm callback - Owner user ID: {owner_user_id}")
    logger.info(f"Shop double confirm callback - Match check: {query.from_user.id} == {owner_user_id} -> {query.from_user.id == owner_user_id}")

    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch in double confirm: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        logger.warning(f"Callback data was: {query.data}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем конфигурацию и сообщения
    config = get_config(update.effective_chat.id)
    double_chance_msgs = get_double_chance_messages(config)

    # Получаем текущую дату
    current_dt = current_datetime()
    current_date = current_dt.date()
    cur_year = current_dt.year

    # Старая кнопка без цены: ждём базовую цену (при выросшей цене — «цена изменилась»)
    expected_price = callback_price if callback_price is not None else config.constants.double_chance_price

    # Вызываем функцию покупки двойного шанса с target_user_id
    success, message, commission = buy_double_chance(
        context.db_session,
        context.game.id,
        context.tg_user.id,
        target_user_id,
        cur_year,
        current_date,
        expected_price=expected_price,
    )

    if not success and message.startswith("price_changed:"):
        new_price = int(message.split(":", 1)[1])
        await query.answer(
            double_chance_msgs['error_price_changed'].format(price=new_price), show_alert=True
        )
        players = get_active_players(context.db_session, context.game.id)
        keyboard = build_double_chance_keyboard(
            context.db_session, context.game.id, config, players,
            owner_user_id=owner_user_id, current_dt=current_dt,
        )
        try:
            await query.edit_message_text(
                text=double_chance_msgs['select_player'],
                parse_mode="MarkdownV2",
                reply_markup=keyboard,
            )
        except Exception as e:
            logger.error(f"Failed to refresh double chance keyboard: {e}")
        return

    if success:
        paid_price = expected_price
        # Получаем новый баланс покупателя
        balance = get_balance(context.db_session, context.game.id, context.tg_user.id)

        # Вычисляем завтрашний день для отображения
        from bot.handlers.game.shop_helpers import format_date_readable
        from bot.handlers.game.shop_service import calculate_next_day
        next_year, next_day = calculate_next_day(current_date, cur_year)
        date_str = escape_markdown2(format_date_readable(next_year, next_day))

        # Проверяем, купил ли игрок для себя или для другого
        if target_user_id == context.tg_user.id:
            response_text = double_chance_msgs['purchase_success_self'].format(
                price=paid_price,
                date=date_str,
                balance=format_number(balance),
                commission=format_number(commission)
            )
            await query.answer("✅ Двойной шанс куплен!", show_alert=True)
        else:
            # Получаем имя целевого игрока
            target_user = context.db_session.query(TGUser).filter_by(id=target_user_id).one()
            target_username = escape_markdown2(target_user.full_username())
            buyer_username = escape_markdown2(context.tg_user.full_username())
            response_text = double_chance_msgs['purchase_success_other'].format(
                price=paid_price,
                buyer_username=buyer_username,
                target_username=target_username,
                date=date_str,
                balance=format_number(balance),
                commission=format_number(commission)
            )
            await query.answer("✅ Двойной шанс подарен!", show_alert=True)

        logger.info(f"User {context.tg_user.id} bought double chance for user {target_user_id} in game {context.game.id}")

        # Отправляем сообщение с результатом
        await query.edit_message_text(
            text=response_text,
            parse_mode="MarkdownV2"
        )
    else:
        # Обрабатываем ошибки
        if message == "insufficient_funds":
            balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
            response_text = double_chance_msgs['error_insufficient_funds'].format(
                price=expected_price, balance=format_number(balance)
            )
        elif message in ("jailed", "target_jailed"):
            from bot.handlers.game.text_static import JAIL_BLOCKED, JAIL_TARGET_JAILED
            response_text = escape_markdown2(
                JAIL_BLOCKED if message == "jailed" else JAIL_TARGET_JAILED
            )
        elif message == "credit_overdue":
            from bot.handlers.game.text_static import CREDIT_BLOCK_OVERDUE
            response_text = escape_markdown2(CREDIT_BLOCK_OVERDUE)
        elif message == "already_bought_today":
            response_text = double_chance_msgs['error_already_bought_today']
        else:
            response_text = "❌ Произошла ошибка при покупке"

        await query.answer("❌ Не удалось купить", show_alert=True)
        logger.warning(f"User {context.tg_user.id} failed to buy double chance for user {target_user_id}: {message}")

        # Отправляем сообщение с ошибкой
        try:
            await query.edit_message_text(
                text=response_text,
                parse_mode="MarkdownV2"
            )
        except Exception as e:
            logger.error(f"Failed to update message with error: {e}")


@ensure_game
async def handle_reroll_callback(update: Update, context: GECallbackContext):
    """Обработчик нажатия кнопки перевыбора."""
    from bot.handlers.game.reroll_service import can_reroll, execute_reroll, reroll_winner_reward
    from bot.handlers.game.shop_service import can_afford
    from bot.handlers.game.coin_service import get_balance
    from bot.handlers.game.text_static import get_reroll_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    # Получаем конфигурацию для чата
    config = get_config(update.effective_chat.id)
    reroll_msgs = get_reroll_messages(config)

    logger.info(f"Reroll callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    # Старая кнопка может остаться в чате после отключения фичи.
    if not config.constants.reroll_enabled:
        await query.answer(reroll_msgs['error_disabled'], show_alert=True)
        logger.info(f"Reroll is disabled for chat {update.effective_chat.id}")
        return

    # Парсим callback_data: reroll_{game_id}_{year}_{day}
    parts = query.data.split('_')
    if len(parts) != 4:
        logger.error(f"Invalid callback_data format: {query.data}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    try:
        game_id = int(parts[1])
        year = int(parts[2])
        day = int(parts[3])
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что перевыбор ещё доступен
    if not can_reroll(context.db_session, game_id, year, day):
        await query.answer(reroll_msgs['error_already_used'], show_alert=True)
        logger.info(f"Reroll already used for game {game_id}, {year}-{day}")
        return

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, game_id, context.tg_user.id, "overdue")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    # Проверяем баланс
    if not can_afford(context.db_session, game_id, context.tg_user.id, config.constants.reroll_price):
        balance = get_balance(context.db_session, game_id, context.tg_user.id)
        await query.answer(
            reroll_msgs['error_insufficient_funds'].format(balance=balance),
            show_alert=True
        )
        logger.info(f"User {context.tg_user.id} has insufficient funds for reroll")
        return

    # Выполняем перевыбор
    players = get_active_players(context.db_session, context.game.id)

    # Получаем текущую дату и проверяем, включена ли защита
    from bot.handlers.game.game_effects_service import is_immunity_enabled
    current_dt = current_datetime()
    current_date = current_dt.date()
    immunity_enabled = is_immunity_enabled(current_dt)

    from bot.handlers.game import jail_service
    excluded_ids = jail_service.get_reroll_excluded_ids(context.db_session, game_id, year, day)

    old_winner, new_winner, selection_result, awarded_achievements, coin_swap = execute_reroll(
        context.db_session, game_id, year, day,
        context.tg_user.id, players, current_date, immunity_enabled, excluded_ids=excluded_ids
    )

    # Отправляем уведомление о перевыборе
    await query.answer(reroll_msgs['success_notification'], show_alert=True)

    # При доступном казино переносим живые кнопки к новому результату.
    from bot.handlers.game.result_keyboard_service import (
        build_result_keyboard, load_game_result, safe_edit_reply_markup,
    )
    try:
        game_result = load_game_result(context.db_session, game_id, year, day)
        keyboard = (
            build_result_keyboard(game_result, config, query.message.date, current_datetime())
            if game_result is not None else None
        )
    except Exception as e:
        # Не смогли собрать клавиатуру - убираем её целиком, как раньше.
        logger.error(f"Failed to build result keyboard after reroll: {e}")
        keyboard = None
    move_keyboard = keyboard is not None and any(
        (button.callback_data or "").startswith("rlopen_")
        for row in keyboard.inline_keyboard for button in row
    )
    if not move_keyboard:
        await safe_edit_reply_markup(query.edit_message_reply_markup, keyboard)

    # Объявляем результат перевыбора
    from html import escape as html_escape
    initiator_name = html_escape(context.tg_user.full_username())
    old_winner_name = html_escape(old_winner.full_username())
    new_winner_name = html_escape(new_winner.full_username())
    from bot.handlers.game.economy_pilot_service import get_custom_victory_message
    winner_announcement = get_custom_victory_message(
        context.db_session, game_id, new_winner
    ) or f"✅ Новый пидор дня: {new_winner_name}!"

    # Формируем дополнительную информацию о защите, двойном шансе и предсказаниях
    protection_info = ""
    double_chance_info = ""
    predictions_info = ""

    # Информация о защите (если сработала при перевыборе)
    if selection_result.had_immunity and selection_result.protected_player:
        protected_player = selection_result.protected_player
        buyer_id = selection_result.immunity_buyer_id
        buyer_info = ""
        if buyer_id and buyer_id != protected_player.id:
            stmt = select(TGUser).where(TGUser.id == buyer_id)
            buyer_user = context.db_session.exec(stmt).first()
            if buyer_user:
                buyer_info = f", {html_escape(buyer_user.full_username())} получил(а) +{config.constants.immunity_buyer_reward} 💰 за покупку защиты"
        elif buyer_id == protected_player.id:
            buyer_info = f" и получил(а) ещё +{config.constants.immunity_buyer_reward} 💰 как покупатель"
        protection_info = f"\n\n🛡️ <b>Защита сработала!</b> {html_escape(protected_player.full_username())} был(а) защищён(а) и получил(а) +{config.constants.coins_per_win} 💰{buyer_info}"

    # Информация о двойном шансе (если сработал при перевыборе)
    if selection_result.had_double_chance:
        double_chance_info = f"\n\n🎲 <b>Двойной шанс!</b> {new_winner_name} использовал(а) двойной шанс при перевыборе!"

    # Информация о предсказаниях (если сбылись при перевыборе)
    from bot.handlers.game.prediction_service import get_predictions_for_day, get_predicted_user_ids
    predictions = get_predictions_for_day(context.db_session, game_id, year, day)

    if predictions:
        correct_predictions = []
        for prediction in predictions:
            predicted_ids = get_predicted_user_ids(prediction)
            if new_winner.id in predicted_ids:
                stmt = select(TGUser).where(TGUser.id == prediction.user_id)
                predictor = context.db_session.exec(stmt).one()
                correct_predictions.append(
                    f"• {html_escape(predictor.full_username())}: +30 💰"
                )

        if correct_predictions:
            predictions_info = "\n\n🔮 <b>Предсказания сбылись!</b>\n" + "\n".join(correct_predictions)

    from bot.handlers.game.achievement_service import format_achievements_block
    achievements_info = format_achievements_block(awarded_achievements)

    # Награда нового победителя: при самопидоре — с множителем и отдельной строкой
    new_winner_coins, is_self_pidor = reroll_winner_reward(
        config.constants, new_winner.id, context.tg_user.id
    )
    if is_self_pidor:
        new_winner_coins_line = reroll_msgs['self_pidor_coins_line'].format(amount=new_winner_coins)
    else:
        new_winner_coins_line = reroll_msgs['new_winner_coins_line'].format(
            new_winner_name=new_winner_name, amount=new_winner_coins
        )

    announcement = await update.effective_chat.send_message(
        reroll_msgs['announcement'].format(
            initiator_name=initiator_name,
            old_winner_name=old_winner_name,
            winner_announcement=winner_announcement,
            new_winner_coins_line=new_winner_coins_line,
            protection_info=protection_info,
            double_chance_info=double_chance_info,
            predictions_info=predictions_info,
            achievements_info=achievements_info
        ),
        parse_mode="HTML",
        reply_markup=keyboard if move_keyboard else None,
    )
    if move_keyboard:
        # Таймер выдачи койнов уже запущен от исходного сообщения. Не продлеваем его.
        game_result.reroll_message_id = announcement.message_id
        context.db_session.commit()
        await safe_edit_reply_markup(query.edit_message_reply_markup, None)

    # Сообщение о свопе монет (если сработал), как в /pidor
    if coin_swap:
        rich_user, winner_before, rich_coins, delta = coin_swap
        await update.effective_chat.send_message(
            COIN_SWAP_MESSAGE.format(
                poor_name=new_winner_name,
                rich_name=html_escape(rich_user.full_username()),
                poor_before=winner_before,
                poor_after=winner_before + delta,
                rich_before=rich_coins,
                rich_after=rich_coins - delta,
            ),
            parse_mode="HTML"
        )

    logger.info(
        f"Reroll completed: initiator {context.tg_user.id}, "
        f"old winner {old_winner.id}, new winner {new_winner.id}"
    )




@ensure_game
async def handle_give_coins_callback(update: Update, context: GECallbackContext):
    """Обработчик нажатия кнопки 'Дайте койнов'."""
    from bot.handlers.game.give_coins_service import (
        has_claimed_today, claim_coins, get_day_winner_ids
    )
    from bot.handlers.game.text_static import (
        GIVE_COINS_SUCCESS,
        GIVE_COINS_ALREADY_CLAIMED,
        GIVE_COINS_ERROR_DISABLED,
        GIVE_COINS_ERROR_NOT_REGISTERED
    )
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Give coins callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    # Старая кнопка может остаться в чате после отключения фичи.
    if not get_config(update.effective_chat.id).constants.give_coins_enabled:
        await query.answer(GIVE_COINS_ERROR_DISABLED, show_alert=True)
        logger.info(f"Give coins is disabled for chat {update.effective_chat.id}")
        return

    # Парсим callback_data: givecoins_{game_id}_{year}_{day}_{winner_id}
    parts = query.data.split('_')
    if len(parts) != 5:
        logger.error(f"Invalid callback_data format: {query.data}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    try:
        game_id = int(parts[1])
        year = int(parts[2])
        day = int(parts[3])
        winner_id = int(parts[4])
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что игрок зарегистрирован в игре
    if context.tg_user not in context.game.players:
        await query.answer(GIVE_COINS_ERROR_NOT_REGISTERED, show_alert=True)
        logger.info(f"User {context.tg_user.id} is not registered in game {game_id}")
        return

    # Проверяем, не получал ли уже койны сегодня
    if has_claimed_today(context.db_session, game_id, context.tg_user.id, year, day):
        await query.answer(GIVE_COINS_ALREADY_CLAIMED, show_alert=True)
        logger.info(f"User {context.tg_user.id} already claimed coins today ({year}-{day})")
        return

    # Пидоры дня - текущий и исходный (если были перевыборы).
    # Без результата за день доверяем winner_id из callback.
    winner_ids = get_day_winner_ids(context.db_session, game_id, year, day)
    if winner_ids is None:
        winner_ids = {winner_id}
    is_winner = context.tg_user.id in winner_ids

    # Получаем койны
    success, amount = claim_coins(
        context.db_session,
        game_id,
        context.tg_user.id,
        year,
        day,
        is_winner
    )

    if success:
        # Получаем новый баланс
        balance = get_balance(context.db_session, game_id, context.tg_user.id)

        # Отправляем уведомление
        await query.answer(
            GIVE_COINS_SUCCESS.format(amount=amount, balance=balance),
            show_alert=True
        )
        logger.info(
            f"User {context.tg_user.id} claimed {amount} coins in game {game_id}, "
            f"new balance: {balance}"
        )
    else:
        # Это не должно произойти, так как мы уже проверили has_claimed_today
        await query.answer(GIVE_COINS_ALREADY_CLAIMED, show_alert=True)
        logger.warning(f"Unexpected failure to claim coins for user {context.tg_user.id}")


@ensure_game
async def handle_shop_transfer_callback(update: Update, context: GECallbackContext):
    """Обработчик кнопки 'Передать койны' в магазине"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_double_chance_keyboard
    from bot.handlers.game.cbr_service import calculate_commission_percent
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_transfer_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop transfer callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    # Получаем конфигурацию и сообщения
    config = get_config(update.effective_chat.id)
    if not config.constants.transfer_enabled:
        await query.answer("Переводы отключены в этом чате", show_alert=True)
        return

    # Получаем список игроков из игры, исключая отправителя
    players = [p for p in get_active_players(context.db_session, context.game.id) if p.id != context.tg_user.id]

    if len(players) < 1:
        await query.answer("❌ Нет других игроков для передачи", show_alert=True)
        logger.warning(f"No other players for transfer in game {context.game.id}")
        return

    # Создаём клавиатуру с игроками (используем create_double_chance_keyboard для единообразия)
    keyboard = create_double_chance_keyboard(players, owner_user_id=context.tg_user.tg_id, callback_prefix="shop_transfer_select")
    transfer_msgs = get_transfer_messages(config, calculate_commission_percent())

    # Отправляем сообщение с выбором получателя
    try:
        await query.edit_message_text(
            text=transfer_msgs['select_player'],
            parse_mode="MarkdownV2",
            reply_markup=keyboard
        )
        await query.answer()
        logger.info(f"Showed transfer player selection for user {context.tg_user.id}")
    except Exception as e:
        logger.error(f"Failed to show transfer selection: {e}")
        await query.answer("❌ Ошибка при отображении списка игроков")


@ensure_game
async def handle_shop_transfer_select_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора получателя — показывает клавиатуру с выбором суммы"""
    from bot.handlers.game.credit_service import get_action_block, get_block_text
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop transfer select callback from user {query.from_user.id}")
    logger.info(f"Callback data: {query.data}")

    # Парсим callback_data: shop_transfer_select_{receiver_id}_{owner_user_id}
    try:
        parts = query.data.split('_')
        if len(parts) < 4:
            raise ValueError(f"Invalid callback_data format: {query.data}")

        owner_user_id = int(parts[-1])
        receiver_id = int(parts[-2])

        logger.info(f"Parsed callback: receiver_id={receiver_id}, owner_user_id={owner_user_id}")
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    config = get_config(update.effective_chat.id)
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    await _show_transfer_amounts(update, context, config, receiver_id, balance)


async def _show_transfer_amounts(update, context, config, receiver_id: int, balance: int, *, refresh=False):
    """Показать суммы отправки и получения, рассчитанные по одной ставке."""
    from bot.handlers.game.cbr_service import calculate_commission_percent
    from bot.handlers.game.shop_helpers import create_transfer_amount_keyboard
    from bot.handlers.game.text_static import get_transfer_messages

    query = update.callback_query
    if not config.constants.transfer_enabled:
        await query.answer("Переводы отключены в этом чате", show_alert=True)
        return
    minimum = config.constants.transfer_min_amount
    if balance < minimum:
        await query.answer(f"❌ Недостаточно койнов для передачи (минимум {minimum})", show_alert=True)
        return

    receiver = context.db_session.query(TGUser).filter_by(id=receiver_id).one()
    rate = calculate_commission_percent()
    transfer_msgs = get_transfer_messages(config, rate)
    keyboard = create_transfer_amount_keyboard(
        balance, receiver_id, context.tg_user.tg_id, update.effective_chat.id, commission_percent=rate,
    )
    if refresh:
        await query.answer("Условия перевода обновились. Койны не списаны. Выбери сумму заново.", show_alert=True)
    else:
        await query.answer()
    await query.edit_message_text(
        text=transfer_msgs['select_amount'].format(
            receiver_name=escape_markdown2(receiver.full_username()),
            balance=format_number(balance)
        ),
        parse_mode="MarkdownV2",
        reply_markup=keyboard
    )
    logger.info(f"Showed transfer amount selection for user {context.tg_user.id}, receiver {receiver_id}")


@ensure_game
async def handle_shop_transfer_amount_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора суммы для передачи койнов"""
    from bot.handlers.game.transfer_service import (
        TransferCommissionChanged, can_transfer, execute_transfer, get_or_create_chat_bank
    )
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_transfer_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop transfer amount callback from user {query.from_user.id}")
    logger.info(f"Callback data: {query.data}")

    # Старые кнопки обещали фиксированные 10% и не содержат показанную комиссию.
    try:
        parts = query.data.split('_')
        if parts[:2] == ["shop", "pay"]:
            receiver_id, amount, owner_user_id, expected_commission = map(int, parts[2:])
        else:
            receiver_id, amount, owner_user_id = map(int, parts[3:])
            expected_commission = None

        logger.info(f"Parsed callback: receiver_id={receiver_id}, amount={amount}, owner_user_id={owner_user_id}")
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем конфигурацию и сообщения
    config = get_config(update.effective_chat.id)
    transfer_msgs = get_transfer_messages(config)

    # Получаем текущую дату
    current_dt = current_datetime()
    cur_year = current_dt.year
    cur_day = current_dt.timetuple().tm_yday

    # Проверяем кулдаун (по year+day)
    can_do, error = can_transfer(context.db_session, context.game.id, context.tg_user.id, cur_year, cur_day)
    if not can_do:
        if error in ("credit_open", "jailed"):
            from bot.handlers.game.credit_service import get_block_text
            await query.answer(get_block_text(error), show_alert=True)
        elif error == "already_transferred_today":
            await query.answer("❌ Вы уже совершали перевод сегодня", show_alert=True)
            await query.edit_message_text(
                text=transfer_msgs['error_cooldown'],
                parse_mode="MarkdownV2"
            )
        return

    # Проверяем баланс
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    if balance < amount:
        await query.answer(f"❌ Недостаточно койнов! Баланс: {balance}", show_alert=True)
        return

    if (
        expected_commission is None or amount < config.constants.transfer_min_amount
        or not config.constants.transfer_enabled
    ):
        await _show_transfer_amounts(update, context, config, receiver_id, balance, refresh=True)
        return
    try:
        amount_sent, amount_received, commission = execute_transfer(
            context.db_session, context.game.id, context.tg_user.id, receiver_id,
            amount, cur_year, cur_day, expected_commission=expected_commission,
        )
    except TransferCommissionChanged:
        await _show_transfer_amounts(update, context, config, receiver_id, balance, refresh=True)
        return

    # Получаем обновлённые балансы
    sender_balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    receiver = context.db_session.query(TGUser).filter_by(id=receiver_id).one()
    receiver_balance = get_balance(context.db_session, context.game.id, receiver.id)
    bank = get_or_create_chat_bank(context.db_session, context.game.id)

    # Формируем сообщение об успехе
    sender_name = escape_markdown2(context.tg_user.full_username())
    receiver_name = escape_markdown2(receiver.full_username())

    response_text = transfer_msgs['success'].format(
        sender_name=sender_name,
        receiver_name=receiver_name,
        amount_sent=format_number(amount_sent),
        amount_received=format_number(amount_received),
        commission=format_number(commission),
        sender_balance=format_number(sender_balance),
        receiver_balance=format_number(receiver_balance),
        bank_balance=format_number(bank.balance)
    )

    await query.answer("✅ Перевод выполнен!", show_alert=True)
    await query.edit_message_text(
        text=response_text,
        parse_mode="MarkdownV2"
    )

    logger.info(
        f"Transfer completed: sender {context.tg_user.id}, receiver {receiver_id}, "
        f"amount {amount_sent}, commission {commission}"
    )

@ensure_game
async def handle_shop_bank_callback(update: Update, context: GECallbackContext):
    """Обработчик кнопки 'Банк чата' в магазине"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data
    from bot.handlers.game.transfer_service import get_or_create_chat_bank
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, BANK_INFO

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop bank callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем баланс банка
    bank = get_or_create_chat_bank(context.db_session, context.game.id)

    # Формируем сообщение
    response_text = BANK_INFO.format(balance=format_number(bank.balance))

    # Вклады: тела и зарезервированные проценты лежат вне свободной части банка
    from bot.handlers.game.deposit_service import get_bank_deposit_totals
    from bot.handlers.game.text_static import BANK_INFO_DEPOSITS
    deposits_amount, deposits_interest = get_bank_deposit_totals(context.db_session, context.game.id)
    if deposits_amount > 0 or deposits_interest > 0:
        response_text += BANK_INFO_DEPOSITS.format(
            amount=format_number(deposits_amount), interest=format_number(deposits_interest),
        )

    # Казино: резерв выплат открытого стола тоже лежит вне свободной части банка
    from bot.handlers.game.roulette_service import get_roulette_reserve
    from bot.handlers.game.text_static import BANK_INFO_ROULETTE
    roulette_reserve = get_roulette_reserve(context.db_session, context.game.id)
    if roulette_reserve > 0:
        response_text += BANK_INFO_ROULETTE.format(amount=format_number(roulette_reserve))

    from bot.handlers.game import credit_service
    from bot.handlers.game.text_static import BANK_INFO_CREDITS
    issued = credit_service.get_issued_total(context.db_session, context.game.id)
    if issued > 0:
        response_text += BANK_INFO_CREDITS.format(amount=format_number(issued))

    await query.answer()
    await query.edit_message_text(
        text=response_text,
        parse_mode="MarkdownV2"
    )

    logger.info(f"Showed bank info for game {context.game.id}, balance: {bank.balance}")


@ensure_game
async def handle_shop_help_callback(update: Update, context: GECallbackContext):
    """Показать единый справочник по всем доступным товарам магазина."""
    from bot.handlers.game.shop_helpers import (
        create_shop_help_keyboard,
        format_shop_help_message,
        parse_shop_callback_data,
    )
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP

    query = update.callback_query
    if query is None:
        logger.error("callback_query is None!")
        return

    try:
        item_type, owner_user_id = parse_shop_callback_data(query.data)
    except ValueError as error:
        logger.error(f"Failed to parse shop help callback_data: {error}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    if item_type != "help":
        logger.error(f"Unexpected shop help item_type: {item_type}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    await query.answer()
    await query.edit_message_text(
        text=format_shop_help_message(update.effective_chat.id),
        parse_mode="HTML",
        reply_markup=create_shop_help_keyboard(owner_user_id),
    )
    logger.info(
        f"Showed shop help to user {context.tg_user.id} "
        f"in chat {update.effective_chat.id}"
    )


@ensure_game
async def handle_shop_predict_cancel_callback(update: Update, context: GECallbackContext):
    """Обработчик кнопки 'Отмена' при выборе предсказания"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_shop_keyboard, format_shop_menu_message
    from bot.handlers.game.shop_service import get_active_effects
    from bot.handlers.game.prediction_service import delete_prediction_draft
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop predict cancel callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Удаляем черновик предсказания из БД
    current_dt = current_datetime()
    cur_year = current_dt.year
    cur_day = current_dt.timetuple().tm_yday

    # Вычисляем завтрашний день (день действия предсказания)
    from bot.handlers.game.shop_service import calculate_next_day
    current_date = current_dt.date()
    target_year, target_day = calculate_next_day(current_date, cur_year)

    delete_prediction_draft(context.db_session, context.game.id, context.tg_user.id)
    logger.info(f"Deleted prediction draft for user {context.tg_user.id} in game {context.game.id}")

    # Очищаем выбор из памяти (на случай если он там был)
    if 'prediction_selection' in context.user_data:
        context.user_data['prediction_selection'] = []

    # Получаем баланс текущего пользователя
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)

    # Получаем информацию об активных эффектах
    config = get_config(update.effective_chat.id)
    active_effects = get_active_effects(
        context.db_session, context.game.id, context.tg_user.id,
        current_date, immunity_cooldown_days=config.constants.immunity_cooldown_days
    )

    from bot.handlers.game import credit_service
    credit_service.add_credit_status(
        context.db_session, context.game.id, context.tg_user.id, active_effects, current_date
    )

    from bot.handlers.game.jail_handlers import build_prisoner_view
    prisoner = build_prisoner_view(
        context.db_session, context.game.id, context.tg_user.id, context.tg_user.tg_id,
        config.constants, balance=balance, active_effects=active_effects,
    )
    if prisoner is not None:
        await query.answer("❌ Предсказание отменено")
        await query.edit_message_text(
            text=prisoner[0], parse_mode="HTML", reply_markup=prisoner[1],
        )
        return

    # Создаём клавиатуру магазина
    keyboard = create_shop_keyboard(owner_user_id=context.tg_user.tg_id, chat_id=update.effective_chat.id, active_effects=active_effects)

    # Форматируем сообщение
    user_name = context.tg_user.full_username()
    message_text = format_shop_menu_message(balance, update.effective_chat.id, user_name, active_effects)

    # Обновляем сообщение
    await query.answer("❌ Предсказание отменено")
    await query.edit_message_text(
        text=message_text,
        parse_mode="MarkdownV2",
        reply_markup=keyboard
    )

    logger.info(f"Cancelled prediction and returned to shop menu for user {context.tg_user.id}")


@ensure_game
async def handle_shop_back_callback(update: Update, context: GECallbackContext):
    """Обработчик кнопки 'Назад в магазин'"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_shop_keyboard, format_shop_menu_message
    from bot.handlers.game.shop_service import get_active_effects
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop back callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    from bot.handlers.game.deposit_service import add_deposit_status, settle_matured_deposits

    current_dt = current_datetime()
    current_date = current_dt.date()
    config = get_config(update.effective_chat.id)

    # Созревшие вклады выплачиваются тихо, до подсчёта баланса
    settle_matured_deposits(context.db_session, context.game.id, current_date, auto_commit=True)

    # Получаем баланс текущего пользователя
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)

    # Получаем информацию об активных эффектах
    active_effects = get_active_effects(
        context.db_session, context.game.id, context.tg_user.id,
        current_date, immunity_cooldown_days=config.constants.immunity_cooldown_days
    )
    if config.constants.deposit_enabled:
        add_deposit_status(context.db_session, context.game.id, context.tg_user.id, active_effects)

    from bot.handlers.game import credit_service
    credit_service.add_credit_status(
        context.db_session, context.game.id, context.tg_user.id, active_effects, current_date
    )

    from bot.handlers.game.jail_handlers import build_prisoner_view
    prisoner = build_prisoner_view(
        context.db_session, context.game.id, context.tg_user.id, context.tg_user.tg_id,
        config.constants, balance=balance, active_effects=active_effects,
    )
    if prisoner is not None:
        await query.answer()
        await query.edit_message_text(
            text=prisoner[0], parse_mode="HTML", reply_markup=prisoner[1],
        )
        return

    # Создаём клавиатуру магазина
    keyboard = create_shop_keyboard(owner_user_id=context.tg_user.tg_id, chat_id=update.effective_chat.id, active_effects=active_effects)

    # Форматируем сообщение
    user_name = context.tg_user.full_username()
    message_text = format_shop_menu_message(balance, update.effective_chat.id, user_name, active_effects)

    # Обновляем сообщение
    await query.answer()
    await query.edit_message_text(
        text=message_text,
        parse_mode="MarkdownV2",
        reply_markup=keyboard
    )

    logger.info(f"Returned to shop menu for user {context.tg_user.id}")


@ensure_game
async def handle_shop_achievements_callback(update: Update, context: GECallbackContext):
    """Обработчик кнопки 'Мои достижения' в магазине"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data
    from bot.handlers.game.achievement_service import get_user_achievements
    from bot.handlers.game.achievement_constants import ACHIEVEMENTS
    from bot.handlers.game.text_static import (
        SHOP_ERROR_NOT_YOUR_SHOP,
        ACHIEVEMENTS_HEADER,
        ACHIEVEMENT_EARNED_FORMAT,
        ACHIEVEMENT_NOT_EARNED_FORMAT,
        ACHIEVEMENTS_TOTAL_COINS,
        ACHIEVEMENTS_EMPTY
    )
    from bot.handlers.game.shop_helpers import format_date_readable
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop achievements callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        # Парсим callback_data для получения item_type и owner_user_id
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Проверяем, что нажавший кнопку - это владелец магазина
    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    # Получаем достижения пользователя
    user_achievements = get_user_achievements(context.db_session, context.game.id, context.tg_user.id)

    # Формируем сообщение
    user_name = context.tg_user.full_username()
    message_lines = [ACHIEVEMENTS_HEADER.format(user_name=escape_markdown2(user_name))]
    message_lines.append("")

    if not user_achievements:
        # Если нет достижений
        message_lines.append(ACHIEVEMENTS_EMPTY)
    else:
        # Создаём словарь полученных достижений для быстрого поиска
        earned_codes = {ach.achievement_code: ach for ach in user_achievements}
        total_coins = 0

        duel_enabled = get_config(update.effective_chat.id).constants.duel_enabled

        # Проходим по всем возможным достижениям
        for code, achievement_data in ACHIEVEMENTS.items():
            if code == 'police_caller' and not duel_enabled and code not in earned_codes:
                continue
            if code in earned_codes:
                # Достижение получено
                earned_ach = earned_codes[code]
                date_str = format_date_readable(earned_ach.year, earned_ach.earned_at.timetuple().tm_yday)
                message_lines.append(
                    ACHIEVEMENT_EARNED_FORMAT.format(
                        name=escape_markdown2(achievement_data['name']),
                        date=escape_markdown2(date_str)
                    )
                )
                total_coins += achievement_data['reward']
            else:
                # Достижение не получено
                message_lines.append(
                    ACHIEVEMENT_NOT_EARNED_FORMAT.format(
                        name=escape_markdown2(achievement_data['name'])
                    )
                )

        # Добавляем общую сумму заработанных койнов
        if total_coins > 0:
            message_lines.append(ACHIEVEMENTS_TOTAL_COINS.format(total=format_number(total_coins)))

    message_text = "\n".join(message_lines)

    # Создаём кнопку "Назад в магазин"
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "⬅️ Назад в магазин",
            callback_data=f"shop_back_{owner_user_id}"
        )
    ]])

    await query.answer()
    await query.edit_message_text(
        text=message_text,
        parse_mode="MarkdownV2",
        reply_markup=keyboard
    )

    logger.info(f"Showed achievements for user {context.tg_user.id}, total: {len(user_achievements)}")


@ensure_game
async def handle_shop_toast_callback(update: Update, context: GECallbackContext):
    """Обработчик кнопки '🍻 Тост' в магазине — показывает список игроков"""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data, create_double_chance_keyboard
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_toast_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop toast callback from user {query.from_user.id} in chat {update.effective_chat.id}")
    logger.info(f"Callback data: {query.data}")

    try:
        item_type, owner_user_id = parse_shop_callback_data(query.data)
        logger.info(f"Parsed callback: item_type={item_type}, owner_user_id={owner_user_id}")
    except ValueError as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    config = get_config(update.effective_chat.id)
    toast_msgs = get_toast_messages(config)

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    # Проверяем баланс заранее
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    if balance < config.constants.toast_price:
        await query.answer(
            toast_msgs['error_insufficient_funds'].replace('\\', '').format(balance=balance),
            show_alert=True
        )
        return

    # Все игроки включая отправителя (self-toast разрешён)
    players = get_active_players(context.db_session, context.game.id)

    if len(players) < 1:
        await query.answer("❌ Нет игроков для тоста", show_alert=True)
        return

    keyboard = create_double_chance_keyboard(players, owner_user_id=context.tg_user.tg_id, callback_prefix="shop_toast_select")

    try:
        await query.edit_message_text(
            text=toast_msgs['select_player'],
            parse_mode="MarkdownV2",
            reply_markup=keyboard
        )
        await query.answer()
        logger.info(f"Showed toast player selection for user {context.tg_user.id}")
    except Exception as e:
        logger.error(f"Failed to show toast selection: {e}")
        await query.answer("❌ Ошибка при отображении списка игроков")


@ensure_game
async def handle_shop_toast_select_callback(update: Update, context: GECallbackContext):
    """Обработчик выбора получателя тоста — выполняет тост"""
    from bot.handlers.game.toast_service import execute_toast, get_or_create_chat_bank
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP, get_toast_messages
    from bot.handlers.game.config import get_config

    query = update.callback_query

    if query is None:
        logger.error("callback_query is None!")
        return

    logger.info(f"Shop toast select callback from user {query.from_user.id}")
    logger.info(f"Callback data: {query.data}")

    # Парсим callback_data: shop_toast_select_{receiver_id}_{owner_user_id}
    try:
        parts = query.data.split('_')
        if len(parts) < 4:
            raise ValueError(f"Invalid callback_data format: {query.data}")
        owner_user_id = int(parts[-1])
        receiver_id = int(parts[-2])
        logger.info(f"Parsed callback: receiver_id={receiver_id}, owner_user_id={owner_user_id}")
    except (ValueError, IndexError) as e:
        logger.error(f"Failed to parse callback_data: {e}")
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        logger.warning(f"Shop ownership mismatch: User {query.from_user.id} tried to use shop of user {owner_user_id}")
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    config = get_config(update.effective_chat.id)
    toast_msgs = get_toast_messages(config)

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    # Проверяем баланс
    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    if balance < config.constants.toast_price:
        await query.answer(
            toast_msgs['error_insufficient_funds'].replace('\\', '').format(balance=balance),
            show_alert=True
        )
        return

    current_dt = current_datetime()
    cur_year = current_dt.year

    # Выполняем тост
    amount_sent, amount_received, commission = execute_toast(
        context.db_session, context.game.id,
        context.tg_user.id, receiver_id,
        cur_year
    )

    # Получаем обновлённые балансы
    sender_balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    receiver = context.db_session.query(TGUser).filter_by(id=receiver_id).one()
    receiver_balance = get_balance(context.db_session, context.game.id, receiver.id)

    sender_name = escape_markdown2(context.tg_user.full_username())
    receiver_name = escape_markdown2(receiver.full_username())

    response_text = toast_msgs['success'].format(
        sender_name=sender_name,
        receiver_name=receiver_name,
        amount_sent=format_number(amount_sent),
        amount_received=format_number(amount_received),
        commission=format_number(commission),
        sender_balance=format_number(sender_balance),
        receiver_balance=format_number(receiver_balance),
    )

    await query.answer("🍻 Тост поднят!", show_alert=True)
    await query.edit_message_text(
        text=response_text,
        parse_mode="MarkdownV2"
    )

    logger.info(
        f"Toast completed: sender {context.tg_user.id}, receiver {receiver_id}, "
        f"amount {amount_sent}, commission {commission}"
    )


# ─── Totalizator handlers ────────────────────────────────────────────────────

TOTALIZATOR_CREATION_TTL_SECONDS = 5 * 60


def _serialize_totalizator_creation_state(prompt_message_id: int, now: Optional[float] = None) -> str:
    """Serialize a short-lived totalizator creation state."""
    if now is None:
        now = current_datetime().timestamp()
    return json.dumps({
        'prompt_message_id': prompt_message_id,
        'expires_at': now + TOTALIZATOR_CREATION_TTL_SECONDS,
    })


def _parse_totalizator_creation_state(value: str, now: Optional[float] = None) -> Optional[int]:
    """Return the expected prompt message ID, or ``None`` for stale/invalid state."""
    if now is None:
        now = current_datetime().timestamp()
    try:
        state = json.loads(value)
        prompt_message_id = state['prompt_message_id']
        expires_at = float(state['expires_at'])
    except (TypeError, ValueError, KeyError, json.JSONDecodeError):
        return None

    if not isinstance(prompt_message_id, int) or isinstance(prompt_message_id, bool):
        return None
    if prompt_message_id <= 0 or expires_at <= now:
        return None
    return prompt_message_id


def _totalizator_creation_cancel_keyboard(owner_user_id: int):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "❌ Отмена",
            callback_data=f"tot_create_cancel_{owner_user_id}",
        )
    ]])


def _totalizator_creation_prompt() -> str:
    from datetime import timedelta
    from bot.handlers.game.text_static import TOTALIZATOR_CREATE_PROMPT

    example_date = (current_datetime() + timedelta(days=30)).strftime('%d.%m.%Y')
    return TOTALIZATOR_CREATE_PROMPT.format(example_date=example_date)


def _save_totalizator_creation_state(db_session, kv_item: KVItem, prompt_message_id: int):
    kv_item.value = _serialize_totalizator_creation_state(prompt_message_id)
    db_session.add(kv_item)
    db_session.commit()


def _delete_totalizator_creation_state(db_session, kv_item: KVItem):
    db_session.delete(kv_item)
    db_session.commit()


async def _reply_with_totalizator_creation_error(message, error_text: str, owner_user_id: int,
                                                  kv_item: KVItem, db_session):
    """Send a retry prompt and bind the creation state to that new message."""
    sent = await message.reply_text(
        f"{error_text}\n\n{_totalizator_creation_prompt()}",
        parse_mode="HTML",
        reply_markup=_totalizator_creation_cancel_keyboard(owner_user_id),
    )
    _save_totalizator_creation_state(db_session, kv_item, sent.message_id)


@ensure_game
async def handle_shop_totalizator_callback(update: Update, context: GECallbackContext):
    """Показать меню тотализатора: создать новый или завершить свой."""
    from bot.handlers.game.shop_helpers import parse_shop_callback_data
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP
    from bot.handlers.game.totalizator_service import get_user_open_totalizators
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    query = update.callback_query
    if query is None:
        return

    try:
        _, owner_user_id = parse_shop_callback_data(query.data)
    except ValueError:
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    my_tots = get_user_open_totalizators(context.db_session, context.game.id, context.tg_user.id)

    buttons = [[InlineKeyboardButton(
        "➕ Создать новый",
        callback_data=f"tot_create_{owner_user_id}"
    )]]
    for tot in my_tots:
        buttons.append([InlineKeyboardButton(
            f"✅ Завершить: «{tot.title[:30]}»",
            callback_data=f"tot_resolve_{tot.id}_{owner_user_id}"
        )])
    buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data=f"shop_back_{owner_user_id}")])

    keyboard = InlineKeyboardMarkup(buttons)
    await query.edit_message_text(
        "🎰 <b>Тотализатор</b>\n\nСоздайте новый или завершите существующий:",
        parse_mode="HTML",
        reply_markup=keyboard
    )
    await query.answer()


@ensure_game
async def handle_tot_create_callback(update: Update, context: GECallbackContext):
    """Начать создание тотализатора — сохранить KVItem и попросить параметры."""
    from bot.handlers.game.totalizator_service import get_open_totalizators, get_user_open_totalizators
    from bot.handlers.game.text_static import (
        SHOP_ERROR_NOT_YOUR_SHOP,
        TOTALIZATOR_CREATE_LIMIT_PLAYER, TOTALIZATOR_CREATE_LIMIT_CHAT,
    )

    query = update.callback_query
    if query is None:
        return

    # callback_data = tot_create_{owner_user_id}
    try:
        owner_user_id = int(query.data.split("_")[-1])
    except (ValueError, IndexError):
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    # Лимиты
    my_tots = get_user_open_totalizators(context.db_session, context.game.id, context.tg_user.id)
    if len(my_tots) >= 1:
        await query.answer(TOTALIZATOR_CREATE_LIMIT_PLAYER, show_alert=True)
        return

    all_open = get_open_totalizators(context.db_session, context.game.id)
    if len(all_open) >= 3:
        await query.answer(TOTALIZATOR_CREATE_LIMIT_CHAT, show_alert=True)
        return

    if query.message is None:
        await query.answer("❌ Ошибка обработки запроса")
        return

    # Сохраняем ID prompt, чтобы не перехватывать обычные сообщения в чате
    chat_id = update.effective_chat.id
    tg_user_id = context.tg_user.tg_id
    kv_key = f"tot_create_{tg_user_id}"

    existing = context.db_session.query(KVItem).filter_by(
        chat_id=chat_id, key=kv_key
    ).one_or_none()
    if existing is None:
        existing = KVItem(chat_id=chat_id, key=kv_key, value="")

    await query.edit_message_text(
        _totalizator_creation_prompt(),
        parse_mode="HTML",
        reply_markup=_totalizator_creation_cancel_keyboard(owner_user_id),
    )
    _save_totalizator_creation_state(context.db_session, existing, query.message.message_id)
    await query.answer()


@ensure_game
async def handle_tot_create_cancel_callback(update: Update, context: GECallbackContext):
    """Cancel an active totalizator creation flow."""
    from bot.handlers.game.text_static import (
        SHOP_ERROR_NOT_YOUR_SHOP, TOTALIZATOR_CREATE_CANCELLED,
    )

    query = update.callback_query
    if query is None:
        return

    try:
        owner_user_id = int(query.data.split("_")[-1])
    except (ValueError, IndexError):
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    kv_item = context.db_session.query(KVItem).filter_by(
        chat_id=update.effective_chat.id,
        key=f"tot_create_{context.tg_user.tg_id}",
    ).one_or_none()
    if kv_item is None:
        await query.answer("Режим ввода уже закрыт.", show_alert=True)
        return

    _delete_totalizator_creation_state(context.db_session, kv_item)
    await query.edit_message_text(TOTALIZATOR_CREATE_CANCELLED, parse_mode="HTML")
    await query.answer()


@ensure_game
async def handle_tot_resolve_callback(update: Update, context: GECallbackContext):
    """Показать варианты завершения тотализатора (какая сторона победила)."""
    from bot.handlers.game.text_static import SHOP_ERROR_NOT_YOUR_SHOP
    from bot.handlers.game.totalizator_service import get_totalizator_bets
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from sqlmodel import select as sa_select
    from bot.app.models import Totalizator as TotModel

    query = update.callback_query
    if query is None:
        return

    # callback_data = tot_resolve_{tot_id}_{owner_user_id}
    try:
        parts = query.data.split("_")
        tot_id = int(parts[-2])
        owner_user_id = int(parts[-1])
    except (ValueError, IndexError):
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    stmt = sa_select(TotModel).where(TotModel.id == tot_id)
    tot = context.db_session.exec(stmt).first()
    if tot is None or tot.status != "open":
        await query.answer("❌ Тотализатор не найден или уже завершён.", show_alert=True)
        return

    if tot.creator_id != context.tg_user.id:
        await query.answer("❌ Только организатор может завершить тотализатор.", show_alert=True)
        return

    current_dt = current_datetime()
    cur_year = current_dt.year
    cur_day = current_dt.timetuple().tm_yday
    if (tot.deadline_year, tot.deadline_day) > (cur_year, cur_day):
        await query.answer("⏳ Дедлайн ещё не наступил — завершить можно только в день дедлайна или после.", show_alert=True)
        return

    bets = get_totalizator_bets(context.db_session, tot_id)
    yes_count = sum(1 for b in bets if b.choice == "yes")
    no_count = sum(1 for b in bets if b.choice == "no")

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"👍 «{tot.option_yes}» победили ({yes_count})",
            callback_data=f"tot_resolve_{tot_id}_yes_{owner_user_id}"
        )],
        [InlineKeyboardButton(
            f"👎 «{tot.option_no}» победили ({no_count})",
            callback_data=f"tot_resolve_{tot_id}_no_{owner_user_id}"
        )],
        [InlineKeyboardButton(
            "❌ Отменить (вернуть ставки)",
            callback_data=f"tot_resolve_{tot_id}_cancel_{owner_user_id}"
        )],
    ])

    await query.edit_message_text(
        f"🎰 <b>Завершение тотализатора</b>\n\n«{tot.title}»\n\nВыберите результат:",
        parse_mode="HTML",
        reply_markup=keyboard
    )
    await query.answer()


@ensure_game
async def handle_tot_resolve_confirm_callback(update: Update, context: GECallbackContext):
    """Выполнить завершение тотализатора с распределением монет."""
    from bot.handlers.game.text_static import (
        SHOP_ERROR_NOT_YOUR_SHOP,
        TOTALIZATOR_RESOLVED_WIN, TOTALIZATOR_CANCELLED, TOTALIZATOR_REFUNDED,
    )
    from bot.handlers.game.totalizator_service import resolve_totalizator, format_totalizator_message, get_totalizator_bets
    from sqlmodel import select as sa_select
    from bot.app.models import Totalizator as TotModel

    query = update.callback_query
    if query is None:
        return

    # callback_data = tot_resolve_{tot_id}_{choice}_{owner_user_id}
    try:
        parts = query.data.split("_")
        owner_user_id = int(parts[-1])
        choice = parts[-2]  # "yes" | "no" | "cancel"
        tot_id = int(parts[-3])
    except (ValueError, IndexError):
        await query.answer("❌ Ошибка обработки запроса")
        return

    if query.from_user.id != owner_user_id:
        await query.answer(SHOP_ERROR_NOT_YOUR_SHOP, show_alert=True)
        return

    stmt = sa_select(TotModel).where(TotModel.id == tot_id)
    tot = context.db_session.exec(stmt).first()
    if tot is None or tot.status != "open":
        await query.answer("❌ Тотализатор уже завершён.", show_alert=True)
        return

    if tot.creator_id != context.tg_user.id:
        await query.answer("❌ Только организатор может завершить тотализатор.", show_alert=True)
        return

    current_dt = current_datetime()
    cur_year = current_dt.year

    result = resolve_totalizator(context.db_session, tot, choice, cur_year)

    # Формируем итоговое сообщение
    bets = get_totalizator_bets(context.db_session, tot_id)

    if result['cancelled']:
        outcome_text = TOTALIZATOR_CANCELLED.format(
            effective=result['effective'],
            commission=result['commission'],
        )
    elif result['refunded']:
        outcome_text = TOTALIZATOR_REFUNDED.format(
            effective=result['effective'],
            commission=result['commission'],
        )
    else:
        option_name = tot.option_yes if choice == "yes" else tot.option_no
        winner_names = []
        for bet in result['winners']:
            from sqlmodel import select as sa_select2
            u = context.db_session.exec(sa_select2(TGUser).where(TGUser.id == bet.user_id)).first()
            if u:
                winner_names.append(u.full_username())
        winners_line = f"\nПобедители: {', '.join(winner_names)}" if winner_names else ""
        outcome_text = TOTALIZATOR_RESOLVED_WIN.format(
            option=option_name,
            per_winner=result['per_winner'],
            winners_line=winners_line,
        )

    # Обновляем исходное сообщение тотализатора (если оно известно)
    tot_text = format_totalizator_message(tot, bets, context.db_session)
    final_text = tot_text + "\n\n" + "—" * 20 + "\n\n" + outcome_text

    if tot.message_id:
        try:
            await context.bot.edit_message_text(
                chat_id=update.effective_chat.id,
                message_id=tot.message_id,
                text=final_text,
                parse_mode="HTML",
            )
        except Exception:
            pass

    await query.edit_message_text(outcome_text, parse_mode="HTML")
    await query.answer()
    logger.info(f"Totalizator {tot_id} resolved by {context.tg_user.id}, choice={choice}")


@ensure_game
async def handle_tot_bet_callback(update: Update, context: GECallbackContext):
    """Принять ставку на тотализатор (любой зарегистрированный игрок)."""
    from bot.handlers.game.text_static import (
        TOTALIZATOR_ALREADY_BET, TOTALIZATOR_CLOSED, TOTALIZATOR_DEADLINE_PASSED,
        TOTALIZATOR_NOT_ENOUGH_COINS, TOTALIZATOR_NOT_REGISTERED, TOTALIZATOR_BET_PLACED,
    )
    from bot.handlers.game.totalizator_service import (
        has_user_bet, place_bet, format_totalizator_message, get_totalizator_bets,
    )
    from bot.handlers.game.coin_service import get_balance
    from sqlmodel import select as sa_select
    from bot.app.models import Totalizator as TotModel
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    query = update.callback_query
    if query is None:
        return

    # callback_data = tot_bet_{tot_id}_{choice}
    try:
        parts = query.data.split("_")
        choice = parts[-1]  # "yes" | "no"
        tot_id = int(parts[-2])
    except (ValueError, IndexError):
        await query.answer("❌ Ошибка обработки запроса")
        return

    stmt = sa_select(TotModel).where(TotModel.id == tot_id)
    tot = context.db_session.exec(stmt).first()
    if tot is None or tot.status != "open":
        await query.answer(TOTALIZATOR_CLOSED, show_alert=True)
        return

    current_dt = current_datetime()
    cur_year = current_dt.year
    cur_day = current_dt.timetuple().tm_yday

    if (tot.deadline_year, tot.deadline_day) < (cur_year, cur_day):
        await query.answer(TOTALIZATOR_DEADLINE_PASSED, show_alert=True)
        return

    # Проверка регистрации
    active_players = get_active_players(context.db_session, context.game.id)
    player_ids = {p.id for p in active_players}
    if context.tg_user.id not in player_ids:
        await query.answer(TOTALIZATOR_NOT_REGISTERED, show_alert=True)
        return

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        await query.answer(get_block_text(block), show_alert=True)
        return

    if has_user_bet(context.db_session, tot_id, context.tg_user.id):
        await query.answer(TOTALIZATOR_ALREADY_BET, show_alert=True)
        return

    balance = get_balance(context.db_session, context.game.id, context.tg_user.id)
    if balance < tot.stake:
        await query.answer(
            TOTALIZATOR_NOT_ENOUGH_COINS.format(stake=tot.stake, balance=balance),
            show_alert=True
        )
        return

    place_bet(context.db_session, tot, context.tg_user.id, choice, cur_year)

    bets = get_totalizator_bets(context.db_session, tot_id)
    updated_text = format_totalizator_message(tot, bets, context.db_session)

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"👍 {tot.option_yes} — {tot.stake} 🪙", callback_data=f"tot_bet_{tot_id}_yes"),
        InlineKeyboardButton(f"👎 {tot.option_no} — {tot.stake} 🪙", callback_data=f"tot_bet_{tot_id}_no"),
    ]])

    try:
        await query.edit_message_text(updated_text, parse_mode="HTML", reply_markup=keyboard)
    except Exception:
        pass

    option_name = tot.option_yes if choice == "yes" else tot.option_no
    await query.answer(
        TOTALIZATOR_BET_PLACED.format(stake=tot.stake, option=option_name),
        show_alert=True
    )
    logger.info(f"Bet placed: user={context.tg_user.id} tot={tot_id} choice={choice}")


@ensure_game
async def handle_totalizator_creation_text(update: Update, context: GECallbackContext):
    """Обработать текстовое сообщение с параметрами нового тотализатора."""
    from bot.handlers.game.text_static import (
        TOTALIZATOR_CREATE_BAD_FORMAT, TOTALIZATOR_CREATE_BAD_STAKE,
        TOTALIZATOR_CREATE_BAD_DATE, TOTALIZATOR_CREATE_DATE_PAST,
    )
    from bot.handlers.game.totalizator_service import create_totalizator, format_totalizator_message, get_totalizator_bets
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from datetime import datetime as _dt

    if update.message is None or update.message.text is None:
        return

    chat_id = update.effective_chat.id
    tg_user_id = context.tg_user.tg_id
    kv_key = f"tot_create_{tg_user_id}"

    kv_item = context.db_session.query(KVItem).filter_by(
        chat_id=chat_id, key=kv_key
    ).one_or_none()
    if kv_item is None:
        return  # Not in creation mode

    prompt_message_id = _parse_totalizator_creation_state(kv_item.value)
    if prompt_message_id is None:
        # Сюда же попадают legacy-флаги value="1". Удаляем их без ответа.
        _delete_totalizator_creation_state(context.db_session, kv_item)
        logger.info(
            f"Removed expired or invalid totalizator creation state for "
            f"user {context.tg_user.id} in chat {chat_id}"
        )
        return

    reply_to_message = update.message.reply_to_message
    if reply_to_message is None or reply_to_message.message_id != prompt_message_id:
        return

    from bot.handlers.game.credit_service import get_action_block, get_block_text
    block = get_action_block(context.db_session, context.game.id, context.tg_user.id, "open")
    if block is not None:
        _delete_totalizator_creation_state(context.db_session, kv_item)
        await update.message.reply_text(get_block_text(block))
        return

    text = update.message.text.strip()
    parts = text.split(None, 2)
    if len(parts) < 3:
        await _reply_with_totalizator_creation_error(
            update.message, TOTALIZATOR_CREATE_BAD_FORMAT, tg_user_id,
            kv_item, context.db_session,
        )
        return

    stake_str, date_str, title = parts

    # Парсим ставку
    try:
        stake = int(stake_str)
        if stake < 1:
            raise ValueError
    except ValueError:
        await _reply_with_totalizator_creation_error(
            update.message, TOTALIZATOR_CREATE_BAD_STAKE, tg_user_id,
            kv_item, context.db_session,
        )
        return

    from bot.handlers.game.cbr_service import calculate_commission_amount
    commission = calculate_commission_amount(stake)
    effective = stake - commission
    if effective < 1:
        await _reply_with_totalizator_creation_error(
            update.message,
            f"❌ Ставка слишком мала — после комиссии ({commission} 🪙) не остаётся монет для пула. "
            f"Попробуйте ставку ≥ {commission + 1} 🪙.",
            tg_user_id, kv_item, context.db_session,
        )
        return

    # Парсим дату ДД.ММ.ГГГГ
    try:
        deadline_dt = _dt.strptime(date_str, "%d.%m.%Y")
    except ValueError:
        await _reply_with_totalizator_creation_error(
            update.message, TOTALIZATOR_CREATE_BAD_DATE, tg_user_id,
            kv_item, context.db_session,
        )
        return

    current_dt = current_datetime()
    if deadline_dt.date() <= current_dt.date():
        await _reply_with_totalizator_creation_error(
            update.message, TOTALIZATOR_CREATE_DATE_PAST, tg_user_id,
            kv_item, context.db_session,
        )
        return

    deadline_year = deadline_dt.year
    deadline_day = deadline_dt.timetuple().tm_yday

    # Создаём тотализатор
    tot = create_totalizator(
        context.db_session,
        game_id=context.game.id,
        creator_id=context.tg_user.id,
        title=title,
        stake=stake,
        deadline_year=deadline_year,
        deadline_day=deadline_day,
    )

    # Удаляем KVItem
    _delete_totalizator_creation_state(context.db_session, kv_item)

    # Отправляем объявление с кнопками
    bets = get_totalizator_bets(context.db_session, tot.id)
    msg_text = format_totalizator_message(tot, bets, context.db_session)
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"👍 {tot.option_yes} — {stake} 🪙", callback_data=f"tot_bet_{tot.id}_yes"),
        InlineKeyboardButton(f"👎 {tot.option_no} — {stake} 🪙", callback_data=f"tot_bet_{tot.id}_no"),
    ]])

    sent = await update.effective_chat.send_message(msg_text, parse_mode="HTML", reply_markup=keyboard)

    # Сохраняем message_id
    tot.message_id = sent.message_id
    context.db_session.add(tot)
    context.db_session.commit()

    logger.info(f"Totalizator {tot.id} created by user {context.tg_user.id} in game {context.game.id}")
