import logging

from telegram import Update
from telegram.ext import Application, filters, \
    CallbackQueryHandler, InlineQueryHandler, MessageHandler, \
    ChatJoinRequestHandler, PollHandler

from bot.command_handler import AliasCommandHandler as CommandHandler

# Получаем логгер для этого модуля
logger = logging.getLogger(__name__)

from bot.handlers.about.commands import about_cmd
from bot.handlers.db.handlers import open_db_session, \
    tg_user_middleware_handler, close_db_session_handler
from bot.handlers.game.commands import pidor_cmd, pidorules_cmd, pidoreg_cmd, \
    pidorbirthday_cmd, \
    pidorunreg_cmd, pidorremove_cmd, pidorstats_cmd, pidorall_cmd, pidorme_cmd, \
    pidoryearresults_cmd, pidoregmany_cmd, pidormissed_cmd, \
    pidorfinalstatus_cmd, handle_final_voting_open_callback, handle_vote_callback, \
    pidorcoinsme_cmd, pidorcoinsstats_cmd, pidornews_cmd, pidorshop_cmd, \
    handle_shop_immunity_callback, handle_shop_immunity_target_callback, handle_shop_double_callback, \
    handle_shop_predict_callback, handle_shop_predict_select_callback, \
    handle_shop_predict_confirm_callback, handle_shop_predict_cancel_callback, \
    handle_shop_double_confirm_callback, handle_reroll_callback, \
    handle_give_coins_callback, \
    handle_shop_transfer_callback, handle_shop_transfer_select_callback, \
    handle_shop_transfer_amount_callback, handle_shop_bank_callback, handle_shop_help_callback, \
    handle_shop_back_callback, \
    handle_shop_achievements_callback, \
    handle_shop_toast_callback, handle_shop_toast_select_callback, \
    handle_shop_totalizator_callback, handle_tot_create_callback, \
    handle_tot_create_cancel_callback, \
    handle_tot_resolve_callback, handle_tot_resolve_confirm_callback, \
    handle_tot_bet_callback
from bot.handlers.game.economy_pilot_handlers import (
    handle_shop_draft_cancel_callback,
    handle_shop_phrase_callback,
    handle_shop_phrase_clear_callback,
    handle_shop_phrase_confirm_callback,
    handle_shop_phrase_position_callback,
    handle_shop_rain_callback,
    handle_shop_rain_confirm_callback,
    handle_shop_text_input,
    handle_shop_title_callback,
    handle_shop_title_clear_callback,
    handle_shop_title_confirm_callback,
    handle_shop_title_input_callback,
    handle_shop_title_verify_callback,
)
from bot.handlers.game.bank_party_handlers import bankparty_cmd, handle_bank_party_callback
from bot.handlers.game.credit_handlers import (
    handle_shop_credit_amount_callback,
    handle_shop_credit_callback,
    handle_shop_credit_extend_callback,
    handle_shop_credit_extend_confirm_callback,
    handle_shop_credit_repay_callback,
    handle_shop_credit_take_callback,
    handle_shop_credit_term_callback,
)
from bot.handlers.game.deposit_handlers import (
    handle_shop_deposit_callback,
    handle_shop_deposit_open_callback,
    handle_shop_deposit_term_callback,
    handle_shop_deposit_withdraw_callback,
    handle_shop_deposit_withdraw_confirm_callback,
)
from bot.handlers.game.duel_handlers import (
    handle_shop_duel_callback,
    handle_shop_duel_stake_callback,
    handle_shop_duel_target_callback,
    handle_shop_police_callback,
    handle_shop_police_confirm_callback,
)
from bot.handlers.game.jail_handlers import (
    handle_jail_admin_callback,
    handle_jail_admin_confirm_callback,
    handle_jail_admin_page_callback,
    handle_jail_admin_toggle_callback,
    handle_jail_bail_callback,
    handle_jail_put_callback,
    handle_shop_jail_callback,
)
from bot.handlers.game.roulette_handlers import (
    handle_pinned_service_message,
    handle_roulette_callback,
    handle_roulette_open_callback,
    roulette_cmd,
)
from bot.handlers.kvstore.commands import get_cmd, set_cmd, del_cmd, list_cmd
from bot.handlers.meme.commands import meme_cmd, memeru_cmd, \
    meme_refresh_callback, memeru_refresh_callback, meme_save_callback, \
    memeru_save_callback
from bot.handlers.meme.text_callback import MEME_REFRESH, MEMERU_REFRESH, \
    MEME_SAVE, MEMERU_SAVE
from bot.handlers.misc.commands import hello_cmd, echo_cmd, slap_cmd, me_cmd, \
    shrug_cmd, google_cmd, pin_message_cmd, text_inline_cmd
from bot.handlers.misc.error import bot_error_handler
from bot.handlers.tiktok.commands import tt_video_cmd, tt_depersonalize_cmd, \
    tt_inline_cmd
from bot.handlers.game.config import get_enabled_chats


# TODO: Refactor this function to automatically scan for handlers ending with
#  '_cmd' in the bot/handlers folder
def init_dispatcher(application: Application, db_engine):
    """Register handlers."""
    logger.info("=== INITIALIZING DISPATCHER ===")
    chats = get_enabled_chats()
    logger.info(f"Chat whitelist: {chats}")
    if chats:
        ne = ~filters.UpdateType.EDITED_MESSAGE & filters.Chat(chats)
    else:
        ne = ~filters.UpdateType.EDITED_MESSAGE

    # Middlewares setup
    # В v20+ используем MessageHandler с filters.ALL для middleware
    # Также добавляем middleware для CallbackQueryHandler
    application.add_handler(MessageHandler(filters.ALL, open_db_session(db_engine)), group=-100)
    application.add_handler(CallbackQueryHandler(open_db_session(db_engine)), group=-100)

    application.add_handler(MessageHandler(filters.ALL, tg_user_middleware_handler), group=-99)
    application.add_handler(CallbackQueryHandler(tg_user_middleware_handler), group=-99)

    application.add_handler(MessageHandler(filters.ALL, close_db_session_handler), group=100)
    application.add_handler(CallbackQueryHandler(close_db_session_handler), group=100)

    # About handler
    # dp.add_handler(CommandHandler('about', about_cmd, filters=ne))

    # Tiktok handlers
    # dp.add_handler(CommandHandler('ttvideo', tt_video_cmd, filters=ne))
    # dp.add_handler(CommandHandler('ttlink', tt_depersonalize_cmd, filters=ne))
    # dp.add_handler(InlineQueryHandler(tt_inline_cmd, pattern=r'https://.+tiktok\.com.+'))

    # Meme handlers
    # dp.add_handler(CommandHandler('meme', meme_cmd, filters=ne))
    # dp.add_handler(CallbackQueryHandler(meme_save_callback, pattern=MEME_SAVE))
    # dp.add_handler(
    #     CallbackQueryHandler(meme_refresh_callback, pattern=MEME_REFRESH))
    # dp.add_handler(CommandHandler('memeru', memeru_cmd, filters=ne))
    # dp.add_handler(
    #     CallbackQueryHandler(memeru_save_callback, pattern=MEMERU_SAVE))
    # dp.add_handler(
    #     CallbackQueryHandler(memeru_refresh_callback, pattern=MEMERU_REFRESH))

    # Game handlers
    application.add_handler(CommandHandler('pidor', pidor_cmd, filters=ne))
    application.add_handler(MessageHandler(filters.Regex(r'/pidor\d\d\d\d(?:@.+)?') & ne, pidoryearresults_cmd))
    application.add_handler(
        CommandHandler('pidorules', pidorules_cmd, filters=ne))
    application.add_handler(CommandHandler('pidoreg', pidoreg_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorbirthday', pidorbirthday_cmd, filters=ne))
    application.add_handler(CommandHandler('pidoregmany', pidoregmany_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorunreg', pidorunreg_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorremove', pidorremove_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorstats', pidorstats_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorall', pidorall_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorme', pidorme_cmd, filters=ne))
    application.add_handler(CommandHandler('pidormissed', pidormissed_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorfinalstatus', pidorfinalstatus_cmd, filters=ne))

    # PidorCoin handlers
    application.add_handler(CommandHandler('pidorcoinsme', pidorcoinsme_cmd, filters=ne))
    application.add_handler(CommandHandler('pidorcoinsstats', pidorcoinsstats_cmd, filters=ne))
    application.add_handler(CommandHandler('pidornews', pidornews_cmd, filters=ne))

    # PidorShop handlers
    application.add_handler(CommandHandler('pidorshop', pidorshop_cmd, filters=ne))
    application.add_handler(CallbackQueryHandler(handle_shop_immunity_callback, pattern=r'^shop_immunity_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_immunity_target_callback, pattern=r'^shop_immunity_target_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_double_callback, pattern=r'^shop_double_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_double_confirm_callback, pattern=r'^shop_double_confirm_\d+_\d+(_\d+)?$'))
    application.add_handler(CallbackQueryHandler(handle_shop_predict_callback, pattern=r'^shop_predict_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_predict_select_callback, pattern=r'^shop_predict_select_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_predict_confirm_callback, pattern=r'^shop_predict_confirm_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_predict_cancel_callback, pattern=r'^shop_cancel_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_transfer_callback, pattern=r'^shop_transfer_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_transfer_select_callback, pattern=r'^shop_transfer_select_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(
        handle_shop_transfer_amount_callback,
        pattern=r'^(?:shop_pay_\d+_\d+_\d+_\d+|shop_transfer_amount_\d+_\d+_\d+)$',
    ))
    application.add_handler(CallbackQueryHandler(handle_shop_bank_callback, pattern=r'^shop_bank_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_help_callback, pattern=r'^shop_help_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_achievements_callback, pattern=r'^shop_achievements_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_back_callback, pattern=r'^shop_back_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_toast_callback, pattern=r'^shop_toast_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_toast_select_callback, pattern=r'^shop_toast_select_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_rain_callback, pattern=r'^shop_rain_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_rain_confirm_callback, pattern=r'^shop_rain_confirm_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_phrase_callback, pattern=r'^shop_phrase_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_phrase_position_callback, pattern=r'^shop_phrase_(start|end)_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_phrase_confirm_callback, pattern=r'^shop_phrase_confirm_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_phrase_clear_callback, pattern=r'^shop_phrase_clear_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_title_callback, pattern=r'^shop_title_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_title_input_callback, pattern=r'^shop_title_input_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_title_confirm_callback, pattern=r'^shop_title_confirm_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_title_verify_callback, pattern=r'^shop_title_verify_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_title_clear_callback, pattern=r'^shop_title_clear_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_draft_cancel_callback, pattern=r'^shop_(phrase|title)_clear_draft_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_duel_callback, pattern=r'^shop_duel_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_duel_target_callback, pattern=r'^shop_duel_t_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_duel_stake_callback, pattern=r'^shop_duel_x_\d+_\d+_(?:\d+_\d+_\d+_)?\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_police_callback, pattern=r'^shop_police_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_police_confirm_callback, pattern=r'^shop_police_ok_(?:\d+_\d+_\d+_)?\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_deposit_callback, pattern=r'^shop_deposit_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_deposit_term_callback, pattern=r'^shop_deposit_t_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_deposit_open_callback, pattern=r'^shop_deposit_x_\d+_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_deposit_withdraw_callback, pattern=r'^shop_deposit_w_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_deposit_withdraw_confirm_callback, pattern=r'^shop_deposit_w_ok_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_callback, pattern=r'^shop_credit_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_term_callback, pattern=r'^shop_credit_t_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_amount_callback, pattern=r'^shop_credit_a_\d+_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_take_callback, pattern=r'^shop_credit_x_\d+_\d+_(?:\d+_\d+_\d+_\d+_)?\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_repay_callback, pattern=r'^shop_credit_r_(?:\d+_\d+_\d+_)?\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_extend_callback, pattern=r'^shop_credit_e_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_shop_credit_extend_confirm_callback, pattern=r'^shop_credit_e_ok_(?:\d+_\d+_\d+_\d+_\d+_)?\d+$'))

    application.add_handler(CallbackQueryHandler(handle_shop_jail_callback, pattern=r'^shop_jail_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_jail_put_callback, pattern=r'^jail_put_\d+_(duel|credit)_(?:\d+_\d+_\d+_)?\d+$'))
    application.add_handler(CallbackQueryHandler(handle_jail_admin_callback, pattern=r'^jail_adm_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_jail_admin_toggle_callback, pattern=r'^jail_adm_t_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_jail_admin_page_callback, pattern=r'^jail_adm_p_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_jail_admin_confirm_callback, pattern=r'^jail_adm_ok_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_jail_bail_callback, pattern=r'^jail_bail_\d+$'))

    # Roulette (casino) handlers
    application.add_handler(CommandHandler('roulette', roulette_cmd, filters=ne))
    application.add_handler(CallbackQueryHandler(handle_roulette_open_callback, pattern=r'^rlopen_\d+_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_roulette_callback, pattern=r'^rl_\d+_[a-z0-9]+$'))
    application.add_handler(MessageHandler(filters.StatusUpdate.PINNED_MESSAGE & ne, handle_pinned_service_message))

    # Bank party (one-off event) handlers
    application.add_handler(CommandHandler('bankparty', bankparty_cmd, filters=ne))
    application.add_handler(CallbackQueryHandler(handle_bank_party_callback, pattern=r'^bankparty_\d+_(wall|table)$'))

    # Totalizator shop handler
    application.add_handler(CallbackQueryHandler(handle_shop_totalizator_callback, pattern=r'^shop_totalizator_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_tot_create_callback, pattern=r'^tot_create_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_tot_create_cancel_callback, pattern=r'^tot_create_cancel_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_tot_resolve_callback, pattern=r'^tot_resolve_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_tot_resolve_confirm_callback, pattern=r'^tot_resolve_\d+_(yes|no|cancel)_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_tot_bet_callback, pattern=r'^tot_bet_\d+_(yes|no)$'))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & ne, handle_shop_text_input))

    # Reroll handler
    application.add_handler(CallbackQueryHandler(handle_reroll_callback, pattern=r'^reroll_'))

    # Give coins handler
    application.add_handler(CallbackQueryHandler(handle_give_coins_callback, pattern=r'^givecoins_'))

    # Регистрируем CallbackQueryHandler для голосования
    # В python-telegram-bot v21+ CallbackQueryHandler не поддерживает filters параметр
    # Фильтрация чатов должна выполняться внутри обработчика
    application.add_handler(CallbackQueryHandler(handle_final_voting_open_callback, pattern=r'^finalopen_\d+_\d+_\d+$'))
    application.add_handler(CallbackQueryHandler(handle_vote_callback, pattern=r'^vote_'))

    # Key-Value storage handlers
    application.add_handler(CommandHandler('get', get_cmd, filters=ne))
    application.add_handler(CommandHandler('list', list_cmd, filters=ne))
    application.add_handler(CommandHandler('set', set_cmd, filters=ne))
    application.add_handler(CommandHandler('del', del_cmd, filters=ne))

    # Misc handlers
    # dp.add_handler(CommandHandler("hello", hello_cmd, filters=ne))
    # dp.add_handler(CommandHandler("echo", echo_cmd, filters=ne))
    # dp.add_handler(CommandHandler('slap', slap_cmd, filters=ne))
    # dp.add_handler(CommandHandler('me', me_cmd, filters=ne))
    # dp.add_handler(CommandHandler('shrug', shrug_cmd, filters=ne))
    # dp.add_handler(CommandHandler('google', google_cmd, filters=ne))
    # dp.add_handler(CommandHandler('pin', pin_message_cmd, filters=ne))
    # dp.add_handler(InlineQueryHandler(text_inline_cmd))

    application.add_error_handler(bot_error_handler)
