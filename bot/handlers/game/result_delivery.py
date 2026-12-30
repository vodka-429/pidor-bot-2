"""Доставка результата уже проведённой операции: сбой Telegram не должен её скрывать."""
import asyncio
import logging

from telegram import Update
from telegram.error import BadRequest

logger = logging.getLogger(__name__)

# Обновления обрабатываются по одному, а вотчдог перезапускает процесс через 120 секунд.
# Три вызова подряд (ответ, правка, новое сообщение) должны уложиться с запасом.
TELEGRAM_CALL_TIMEOUT = 20.0


async def safe_answer(query, *args, **kwargs) -> bool:
    """Ответить на нажатие кнопки, не прерывая обработчик при ошибке Telegram."""
    try:
        await asyncio.wait_for(query.answer(*args, **kwargs), TELEGRAM_CALL_TIMEOUT)
        return True
    except Exception as error:
        logger.warning("Failed to answer callback query: %s: %s", type(error).__name__, error)
        return False


async def deliver_result(update: Update, *args, toast=None, show_alert=False, **kwargs) -> bool:
    """
    Показать итог операции, которая уже сохранена в БД.

    Правит сообщение с кнопками, а если не вышло - отправляет итог новым сообщением.
    args и kwargs уходят в edit_message_text и send_message без изменений.

    Args:
        update: Обновление с нажатием кнопки
        toast: Текст всплывающего уведомления (None - пустой ответ)
        show_alert: Показать уведомление окном

    Returns:
        True, если игрок получил текст итога
    """
    query = update.callback_query
    if toast is None:
        await safe_answer(query)
    elif show_alert:
        await safe_answer(query, toast, show_alert=True)
    else:
        await safe_answer(query, toast)

    try:
        await asyncio.wait_for(query.edit_message_text(*args, **kwargs), TELEGRAM_CALL_TIMEOUT)
        return True
    except Exception as error:
        if isinstance(error, BadRequest) and "not modified" in str(error).lower():
            return True
        logger.warning(
            "Failed to edit message with result, sending a new one: %s: %s", type(error).__name__, error,
        )

    try:
        await asyncio.wait_for(update.effective_chat.send_message(*args, **kwargs), TELEGRAM_CALL_TIMEOUT)
        return True
    except Exception as error:
        logger.error("Failed to deliver result: %s: %s", type(error).__name__, error)
        return False
