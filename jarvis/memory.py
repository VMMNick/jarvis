"""Історія розмови та журнал викликів функцій у SQLite."""

import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    channel TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL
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

    def add_exchange(self, channel: str, user: str, assistant: str) -> None:
        """Записує запит і відповідь разом, щоб в історії не лишалося запитів без відповіді."""
        with self._db:
            self._db.executemany(
                "INSERT INTO messages (channel, role, content) VALUES (?, ?, ?)",
                [(channel, "user", user), (channel, "assistant", assistant)],
            )

    def last_id(self) -> int:
        return self._db.execute("SELECT coalesce(max(id), 0) FROM messages").fetchone()[0]

    def history(self, channel: str, limit: int, after_id: int = 0) -> list[dict[str, str]]:
        rows = self._db.execute(
            "SELECT role, content FROM messages WHERE channel = ? AND id > ? "
            "ORDER BY id DESC LIMIT ?",
            (channel, after_id, limit),
        ).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]

    def log_tool(
        self, channel: str, tool: str, arguments: Mapping[str, Any], status: str, result: str
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO tool_log (channel, tool, arguments, status, result) "
                "VALUES (?, ?, ?, ?, ?)",
                (channel, tool, json.dumps(dict(arguments), ensure_ascii=False), status, result),
            )

    def close(self) -> None:
        self._db.close()
