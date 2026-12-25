"""Нагадування, таймери й нотатки."""

import re
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import Field

from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.phrases import vary
from jarvis.store import Reminder, Store, next_due
from jarvis.text import number, plural

MAX_MINUTES = 60 * 24 * 366

_REPEATS = {"daily": "щодня", "weekdays": "у будні", "weekly": "щотижня"}


class SetReminderArgs(ToolArgs):
    text: str = Field(
        "час вийшов", max_length=500, description="Про що нагадати. Для таймера не вказуй"
    )
    in_minutes: float | None = Field(
        None, gt=0, le=MAX_MINUTES, description="Через скільки хвилин. 30 секунд це 0.5"
    )
    at: str | None = Field(
        None, pattern=r"^\d{1,2}:\d{2}$", description="Або точний час, наприклад 18:30"
    )
    date: str | None = Field(
        None,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="День для at, якщо не сьогодні: 2026-05-31",
    )
    repeat: Literal["daily", "weekdays", "weekly"] | None = Field(
        None, description="Лише якщо просять повторювати"
    )


def due_time(args: SetReminderArgs, now: datetime) -> datetime:
    if args.in_minutes is not None:
        return now + timedelta(minutes=args.in_minutes)
    if args.at is None:
        raise ToolError("Не вказано, коли нагадати. Запитай у користувача час.")
    hour, minute = map(int, args.at.split(":"))
    try:
        day = date.fromisoformat(args.date) if args.date else now.date()
        due = datetime(day.year, day.month, day.day, hour, minute)
    except ValueError as error:
        raise ToolError("Такої дати або часу не існує.") from error
    if due <= now:
        if args.date and day != now.date():
            raise ToolError("Цей час уже минув.")
        due += timedelta(days=1)
    return next_due(due, args.repeat, now) if args.repeat else due


def when(due: datetime, now: datetime) -> str:
    days = (due.date() - now.date()).days
    day = {0: "сьогодні", 1: "завтра"}.get(days, f"{due:%d.%m}")
    return f"{day} о {due:%H:%M}"


def _duration(minutes: float) -> str:
    if minutes < 1:
        seconds = round(minutes * 60)
        return f"{seconds} {plural(seconds, 'секунду', 'секунди', 'секунд')}"
    if minutes >= 60 and minutes % 30 == 0:
        hours = minutes / 60
        return f"{number(hours)} {plural(hours, 'годину', 'години', 'годин')}"
    return f"{number(minutes)} {plural(minutes, 'хвилину', 'хвилини', 'хвилин')}"


def set_reminder_tool(store: Store) -> Tool:
    async def run(args: SetReminderArgs) -> str:
        now = datetime.now()
        due = due_time(args, now)
        text = args.text.strip().rstrip(".") or "час вийшов"
        store.add_reminder(due, text, args.repeat)
        if args.repeat:
            return f"Гаразд, нагадуватиму {_REPEATS[args.repeat]} о {due:%H:%M}."
        if args.in_minutes is not None and args.in_minutes < 24 * 60:
            return f"Гаразд, нагадаю через {_duration(args.in_minutes)}."
        return f"Гаразд, нагадаю {when(due, now)}."

    return Tool(
        name="set_reminder",
        title="Ставити нагадування й таймери",
        description="Ставить таймер або нагадування, зокрема будильник.",
        args=SetReminderArgs,
        run=run,
        direct=True,
    )


class RemindersArgs(ToolArgs):
    action: Literal["list", "cancel"] = Field(description="list: показати, cancel: скасувати")
    query: str | None = Field(
        None, max_length=200, description="Для cancel: слово з тексту або номер; усі: all"
    )


def _line(item: Reminder, now: datetime) -> str:
    repeat = f", {_REPEATS[item.repeat]}" if item.repeat else ""
    return f"{item.id}. {when(item.due, now)}{repeat}: {item.text}"


def choose(items: list, query: str | None, missing: str) -> list:
    """Записи за номером або словом; без уточнення підходить лише єдиний."""
    if not items:
        raise ToolError(missing)
    query = (query or "").strip().lower()
    if query in ("all", "усі", "всі"):
        return items
    if query.isdigit():
        found = [item for item in items if item.id == int(query)]
    elif query:
        parts = [word[:-1] if len(word) > 4 else word for word in re.findall(r"\w+", query)]
        found = [item for item in items if all(part in item.text.lower() for part in parts)]
    else:
        found = items
    if len(found) == 1:
        return found
    listed = "; ".join(f"{item.id}. {item.text}" for item in (found or items)[:10])
    raise ToolError(f"Уточніть, який запис потрібен: {listed}.")


def reminders_tool(store: Store) -> Tool:
    async def run(args: RemindersArgs) -> str:
        items = store.reminders()
        if args.action == "list":
            now = datetime.now()
            return "\n".join(_line(item, now) for item in items) or "Нагадувань немає."
        chosen = choose(items, args.query, "Нагадувань немає.")
        for item in chosen:
            store.delete_reminder(item.id)
        return "Скасував: " + "; ".join(item.text for item in chosen) + "."

    return Tool(
        name="reminders",
        title="Список нагадувань",
        description="Показує або скасовує вже поставлені нагадування й таймери.",
        args=RemindersArgs,
        run=run,
    )


class AddNoteArgs(ToolArgs):
    text: str = Field(min_length=1, max_length=2000, description="Текст нотатки")


def add_note_tool(store: Store) -> Tool:
    async def run(args: AddNoteArgs) -> str:
        store.add_note(args.text.strip())
        return vary("Записав.", "Занотував.", "Є, записав.")

    return Tool(
        name="add_note",
        title="Записувати нотатки",
        description="Записує нотатку, думку або пункт списку, щоб не забути. "
        "Якщо названо час, потрібен set_reminder.",
        args=AddNoteArgs,
        run=run,
        direct=True,
    )


class NotesArgs(ToolArgs):
    action: Literal["list", "delete"] = Field(description="list: показати, delete: видалити")
    query: str | None = Field(
        None, max_length=200, description="Для delete: слово з нотатки або номер; усі: all"
    )


def notes_tool(store: Store) -> Tool:
    async def run(args: NotesArgs) -> str:
        items = store.notes()
        if args.action == "list":
            lines = [f"{item.id}. {item.text} ({item.created:%d.%m})" for item in items[-30:]]
            return "\n".join(lines) or "Нотаток немає."
        chosen = choose(items, args.query, "Нотаток немає.")
        for item in chosen:
            store.delete_note(item.id)
        return "Видалив: " + "; ".join(item.text for item in chosen) + "."

    def question(args: NotesArgs) -> str:
        if args.action == "list":
            return "Показати нотатки?"
        chosen = choose(store.notes(), args.query, "Нотаток немає.")
        return "Видалити нотатки?\n\n" + "\n".join(item.text for item in chosen[:10])

    return Tool(
        name="notes",
        title="Список нотаток",
        description="Показує або видаляє записані нотатки.",
        args=NotesArgs,
        run=run,
        dangerous=lambda args: args.action == "delete",
        question=question,
    )
