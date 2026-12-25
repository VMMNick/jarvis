"""Нотатки, нагадування й факти про користувача в тій самій базі SQLite, що й історія розмов."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY,
    due TEXT NOT NULL,
    text TEXT NOT NULL,
    repeat TEXT
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    text TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Note:
    id: int
    created: datetime
    text: str


@dataclass(frozen=True)
class Reminder:
    id: int
    due: datetime
    text: str
    repeat: str | None = None


@dataclass(frozen=True)
class Fact:
    id: int
    text: str


def next_due(due: datetime, repeat: str, now: datetime) -> datetime:
    """Найближчий повтор після now; пропущені не накопичуються."""
    step = timedelta(days=7 if repeat == "weekly" else 1)
    while due <= now or (repeat == "weekdays" and due.weekday() >= 5):
        due += step
    return due


class Store:
    """Базу відкриває лише перше звернення, тому створення об'єкта нічого не змінює на диску."""

    def __init__(self, path: Path | str) -> None:
        self._path = path
        self._opened: sqlite3.Connection | None = None

    @property
    def _db(self) -> sqlite3.Connection:
        if self._opened is None:
            if self._path != ":memory:":
                Path(self._path).parent.mkdir(parents=True, exist_ok=True)
            self._opened = sqlite3.connect(self._path)
            self._opened.executescript(_SCHEMA)
        return self._opened

    def close(self) -> None:
        if self._opened is not None:
            self._opened.close()
            self._opened = None

    def add_note(self, text: str) -> int:
        with self._db:
            now = datetime.now().isoformat(timespec="seconds")
            return self._db.execute(
                "INSERT INTO notes (created_at, text) VALUES (?, ?)", (now, text)
            ).lastrowid

    def notes(self) -> list[Note]:
        rows = self._db.execute("SELECT id, created_at, text FROM notes ORDER BY id").fetchall()
        return [Note(id, datetime.fromisoformat(created), text) for id, created, text in rows]

    def delete_note(self, id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM notes WHERE id = ?", (id,))

    def add_fact(self, text: str) -> int:
        with self._db:
            now = datetime.now().isoformat(timespec="seconds")
            return self._db.execute(
                "INSERT INTO facts (created_at, text) VALUES (?, ?)", (now, text)
            ).lastrowid

    def facts(self) -> list[Fact]:
        rows = self._db.execute("SELECT id, text FROM facts ORDER BY id").fetchall()
        return [Fact(*row) for row in rows]

    def delete_fact(self, id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM facts WHERE id = ?", (id,))

    def add_reminder(self, due: datetime, text: str, repeat: str | None = None) -> int:
        with self._db:
            return self._db.execute(
                "INSERT INTO reminders (due, text, repeat) VALUES (?, ?, ?)",
                (due.isoformat(timespec="seconds"), text, repeat),
            ).lastrowid

    def reminders(self) -> list[Reminder]:
        rows = self._db.execute(
            "SELECT id, due, text, repeat FROM reminders ORDER BY due, id"
        ).fetchall()
        return [Reminder(id, datetime.fromisoformat(due), *rest) for id, due, *rest in rows]

    def delete_reminder(self, id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM reminders WHERE id = ?", (id,))

    def take_due(self, now: datetime) -> list[Reminder]:
        """Нагадування, час яких настав. Кожне отримає лише один із запущених Jarvis."""
        taken = []
        for reminder in self.reminders():
            if reminder.due > now:
                break
            due = reminder.due.isoformat(timespec="seconds")
            with self._db:
                if reminder.repeat:
                    following = next_due(reminder.due, reminder.repeat, now)
                    changed = self._db.execute(
                        "UPDATE reminders SET due = ? WHERE id = ? AND due = ?",
                        (following.isoformat(timespec="seconds"), reminder.id, due),
                    ).rowcount
                else:
                    changed = self._db.execute(
                        "DELETE FROM reminders WHERE id = ? AND due = ?", (reminder.id, due)
                    ).rowcount
            if changed:
                taken.append(reminder)
        return taken
