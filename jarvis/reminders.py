"""Чекає на час нагадувань, поки Jarvis працює."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from jarvis import windows
from jarvis.store import Reminder, Store

LATE = timedelta(minutes=2)

log = logging.getLogger(__name__)


def message(reminder: Reminder, now: datetime) -> str:
    if now - reminder.due < LATE:
        return f"Нагадую: {reminder.text}."
    day = "" if reminder.due.date() == now.date() else f" {reminder.due:%d.%m}"
    return f"Пропущене нагадування{day} на {reminder.due:%H:%M}: {reminder.text}."


async def watch(store: Store, say: Callable[[str], Awaitable[None]], interval: float = 1) -> None:
    """Показує нагадування вікном і передає його в канал: у консоль або голосом."""
    while True:
        try:
            now = datetime.now()
            for reminder in store.take_due(now):
                text = message(reminder, now)
                if windows.AVAILABLE:
                    windows.notify(text)
                await say(text)
        except Exception:
            log.exception("Не вдалося показати нагадування")
        await asyncio.sleep(interval)
