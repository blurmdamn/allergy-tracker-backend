from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import Any

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.services.reminder_actions import is_reminder_callback, process_reminder_callback
from app.services.reminder_sender import send_due_reminders
from app.services.telegram_service import (
    extract_command,
    extract_start_token,
    get_telegram_updates,
    is_telegram_configured,
    process_callback_query,
    process_command,
    process_telegram_start_message,
)

logger = logging.getLogger(__name__)


class BackgroundTasksManager:
    def __init__(self) -> None:
        self._tasks: list[asyncio.Task] = []
        self._telegram_offset: int | None = None

    async def start(self) -> None:
        if not settings.TELEGRAM_ENABLED:
            logger.info("[telegram] disabled")
            return

        if not is_telegram_configured():
            logger.warning("[telegram] TELEGRAM_BOT_TOKEN is not configured")
            return

        if settings.TELEGRAM_POLLING_ENABLED:
            self._tasks.append(asyncio.create_task(self._telegram_polling_loop()))
            logger.info("[telegram] polling started")

        self._tasks.append(asyncio.create_task(self._reminder_loop()))
        logger.info("[reminders] sender loop started")

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()

        for task in self._tasks:
            with suppress(asyncio.CancelledError):
                await task

        self._tasks.clear()

    async def _handle_update(self, update: dict[str, Any]) -> None:
        callback_query = update.get("callback_query")
        if callback_query:
            async with AsyncSessionLocal() as db:
                if is_reminder_callback(callback_query.get("data")):
                    await process_reminder_callback(db, callback_query)
                else:
                    await process_callback_query(db, callback_query)
            return

        message = update.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if not chat_id:
            return

        text = message.get("text")
        from_user = message.get("from") or {}
        telegram_language = from_user.get("language_code")

        async with AsyncSessionLocal() as db:
            token = extract_start_token(text)
            if token:
                await process_telegram_start_message(
                    db,
                    chat_id=int(chat_id),
                    token=token,
                    username=from_user.get("username"),
                    first_name=from_user.get("first_name"),
                    language_code=telegram_language,
                )
                return

            command = extract_command(text)
            if command:
                await process_command(
                    db,
                    chat_id=int(chat_id),
                    command=command,
                    telegram_language=telegram_language,
                )

    async def _telegram_polling_loop(self) -> None:
        while True:
            try:
                # long polling: запрос сам ждёт новых апдейтов,
                # пауза нужна только после ошибки
                updates = await get_telegram_updates(offset=self._telegram_offset)
            except Exception:
                logger.exception("[telegram] polling error")
                updates = None

            if updates is None:
                await asyncio.sleep(settings.TELEGRAM_POLLING_INTERVAL_SECONDS)
                continue

            for update in updates:
                update_id = update.get("update_id")
                if update_id is not None:
                    self._telegram_offset = int(update_id) + 1

                # ошибка в одном апдейте не должна блокировать остальные
                try:
                    await self._handle_update(update)
                except Exception:
                    logger.exception("[telegram] failed to process update_id=%s", update_id)

    async def _reminder_loop(self) -> None:
        while True:
            try:
                async with AsyncSessionLocal() as db:
                    sent_count = await send_due_reminders(db)

                if sent_count:
                    logger.info("[reminders] sent: %s", sent_count)

            except Exception:
                logger.exception("[reminders] sender error")

            await asyncio.sleep(settings.TELEGRAM_REMINDER_INTERVAL_SECONDS)


background_tasks = BackgroundTasksManager()
