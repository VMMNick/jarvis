"""Виконавець функцій: білий список, перевірка аргументів, підтвердження.

Модель лише просить викликати функцію. Усі рішення про дозвіл ухвалює цей код.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

log = logging.getLogger(__name__)


class ToolArgs(BaseModel):
    """Базовий клас аргументів: зайві поля заборонені."""

    model_config = ConfigDict(extra="forbid")


class ToolError(Exception):
    """Очікувана відмова або помилка, текст якої можна показати користувачеві."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[ToolArgs]
    run: Callable[[Any], Awaitable[str]]
    dangerous: bool = False
    # Результат уже є готовою відповіддю: у голосовому режимі модель не переказує його,
    # і відповідь звучить на секунду швидше.
    direct: bool = False

    def schema(self) -> dict[str, Any]:
        """Опис функції у форматі, який приймає Ollama."""
        parameters = self.args.model_json_schema()
        parameters.pop("title", None)
        parameters.pop("description", None)
        parameters.pop("additionalProperties", None)
        parameters.setdefault("properties", {})
        for prop in parameters["properties"].values():
            prop.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }


@dataclass(frozen=True)
class ToolResult:
    status: str  # ok | rejected | declined | error
    text: str


Confirm = Callable[[Tool, ToolArgs], Awaitable[bool]]


class Executor:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = {tool.name: tool for tool in tools}

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    def is_direct(self, name: str) -> bool:
        return name in self._tools and self._tools[name].direct

    def validate(self, name: str, arguments: Mapping[str, Any]) -> tuple[Tool, ToolArgs]:
        """Перевіряє виклик, нічого не виконуючи. Кидає ToolError, якщо він заборонений."""
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError(f"Функції «{name}» немає в білому списку.")
        try:
            return tool, tool.args.model_validate(dict(arguments))
        except ValidationError as error:
            details = "; ".join(
                f"{'.'.join(map(str, item['loc'])) or 'аргументи'}: {item['msg']}"
                for item in error.errors()
            )
            raise ToolError(f"Неприпустимі аргументи для {name}: {details}") from error

    async def execute(
        self, name: str, arguments: Mapping[str, Any], confirm: Confirm
    ) -> ToolResult:
        try:
            tool, args = self.validate(name, arguments)
        except ToolError as error:
            return ToolResult("rejected", str(error))
        if tool.dangerous and not await confirm(tool, args):
            return ToolResult("declined", "Користувач не підтвердив дію.")
        try:
            return ToolResult("ok", await tool.run(args))
        except ToolError as error:
            return ToolResult("error", str(error))
        except Exception:
            log.exception("Функція %s завершилася з помилкою", name)
            return ToolResult("error", f"Внутрішня помилка функції {name}, подробиці в журналі.")
