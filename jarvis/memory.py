"""Історія розмови та журнал викликів функцій у SQLite."""

import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# «Відкриваю Chrome.»: у відповіді назва завжди однакова, хоч би як програму назвали.
_OPENED = "Відкриваю "

_SCHEMA = """
CREATE TABLE IF NOT EXISTS exchanges (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    channel TEXT NOT NULL,
    messages TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tool_log (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    channel TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    status TEXT NOT NULL,
    result TEXT NOT NULL
);
"""


class Memory:
    def __init__(self, path: Path | str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.executescript(_SCHEMA)

    def add_exchange(self, channel: str, messages: list[dict[str, Any]]) -> None:
        """Записує запит разом із викликами функцій, їхніми результатами й відповіддю.

        Одним рядком, щоб обмеження історії не відрізало виклик функції від її результату.
        """
        with self._db:
            self._db.execute(
                "INSERT INTO exchanges (channel, messages) VALUES (?, ?)",
                (channel, json.dumps(messages, ensure_ascii=False)),
            )

    def last_id(self) -> int:
        return self._db.execute("SELECT coalesce(max(id), 0) FROM exchanges").fetchone()[0]

    def count(self, channel: str, after_id: int = 0) -> int:
        return self._db.execute(
            "SELECT count(*) FROM exchanges WHERE channel = ? AND id > ?", (channel, after_id)
        ).fetchone()[0]

    def history(self, channel: str, limit: int, after_id: int = 0) -> list[dict[str, Any]]:
        """Повідомлення останніх limit обмінів у порядку розмови."""
        rows = self._db.execute(
            "SELECT messages FROM exchanges WHERE channel = ? AND id > ? ORDER BY id DESC LIMIT ?",
            (channel, after_id, limit),
        ).fetchall()
        return [message for (exchange,) in reversed(rows) for message in json.loads(exchange)]

    def log_tool(
        self, channel: str, tool: str, arguments: Mapping[str, Any], status: str, result: str
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO tool_log (channel, tool, arguments, status, result) "
                "VALUES (?, ?, ?, ?, ?)",
                (channel, tool, json.dumps(dict(arguments), ensure_ascii=False), status, result),
            )

    def recent_tools(self, limit: int) -> list[tuple[str, str, str, str]]:
        """(час за Гринвічем, функція, статус, результат), найновіші спершу."""
        return self._db.execute(
            "SELECT created_at, tool, status, result FROM tool_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def usual_programs(self, limit: int = 5, days: int = 30, at_least: int = 3) -> list[str]:
        """Програми, які відкривали щонайменше в at_least різних днів за останні days днів."""
        rows = self._db.execute(
            "SELECT result FROM tool_log WHERE tool = 'open_app' AND status = 'ok' "
            "AND result LIKE ? AND created_at > datetime('now', ?) GROUP BY result "
            "HAVING count(DISTINCT date(created_at)) >= ? "
            "ORDER BY count(DISTINCT date(created_at)) DESC, result LIMIT ?",
            (f"{_OPENED}%", f"-{days} days", at_least, limit),
        ).fetchall()
        return [result.removeprefix(_OPENED).rstrip(".") for (result,) in rows]

    def delete(self, older_than_days: int = 0) -> None:
        """Видаляє розмови й журнал: усі або лише старші за вказану кількість днів."""
        with self._db:
            for table in ("exchanges", "tool_log"):
                self._db.execute(
                    f"DELETE FROM {table} WHERE created_at <= datetime('now', ?)",
                    (f"-{older_than_days} days",),
                )

    def close(self) -> None:
        self._db.close()
