"""Виконавець функцій: білий список, перевірка аргументів, підтвердження.

Модель лише просить викликати функцію. Усі рішення про дозвіл ухвалює цей код.
"""

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

log = logging.getLogger(__name__)


class ToolArgs(BaseModel):
    """Базовий клас аргументів: зайві поля заборонені."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _without_blanks(cls, data: Any) -> Any:
        """Мала модель пише null або "" там, де аргумент треба було пропустити."""
        if isinstance(data, Mapping):
            return {key: value for key, value in data.items() if value not in (None, "", "null")}
        return data


class ToolError(Exception):
    """Очікувана відмова або помилка, текст якої можна показати користувачеві."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[ToolArgs]
    run: Callable[[Any], Awaitable[str]]
    # Небезпечна дія чекає на підтвердження; рішення може залежати від аргументів.
    dangerous: bool | Callable[[Any], bool] = False
    # Запитання для вікна підтвердження зрозумілими словами.
    question: Callable[[Any], str] | None = None
    # Результат уже є готовою відповіддю: у голосовому режимі модель не переказує його,
    # і відповідь звучить на секунду швидше.
    direct: bool | Callable[[Any], bool] = False
    # Чужий текст, як-от теми листів: відповідь іде користувачеві повз модель, історію
    # розмов і журнал, тож написане в листі не може змусити Jarvis щось зробити.
    private: bool = False
    # Коротка назва для вікон, зрозуміла користувачеві.
    title: str = ""
    # Результат зрозумілий і без переказу. На слабкому ПК переказ коштував би зайвих секунд.
    readable: Callable[[Any], bool] | bool = False

    def schema(self, brief: bool = False) -> dict[str, Any]:
        """Опис функції у форматі, який приймає Ollama.

        brief прибирає обмеження довжини й формату: виконавець перевіряє їх і так,
        а процесор читає кожне зайве слово довго.
        """
        parameters = self.args.model_json_schema()
        parameters.pop("title", None)
        parameters.pop("description", None)
        parameters.pop("additionalProperties", None)
        parameters.setdefault("properties", {})
        for prop in parameters["properties"].values():
            prop.pop("title", None)
            _simplify_optional(prop)
            if brief:
                for limit in _LIMITS:
                    prop.pop(limit, None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }

    def needs_confirmation(self, args: ToolArgs) -> bool:
        return self.dangerous(args) if callable(self.dangerous) else self.dangerous

    def confirmation(self, args: ToolArgs) -> str:
        if self.question:
            return self.question(args)
        return f"Дозволити дію «{self.title or self.name}»?"


_LIMITS = "minLength maxLength pattern minimum maximum exclusiveMinimum minItems maxItems".split()


def _simplify_optional(prop: dict[str, Any]) -> None:
    """{"anyOf": [тип, null], "default": null} -> тип: менше тексту й помилок у малої моделі."""
    options = [item for item in prop.get("anyOf", []) if item != {"type": "null"}]
    if len(options) == 1:
        del prop["anyOf"]
        prop.update(options[0])
    if prop.get("default", ...) is None:
        del prop["default"]


@dataclass(frozen=True)
class ToolResult:
    status: str  # ok | rejected | declined | error
    text: str


Confirm = Callable[[Tool, ToolArgs], Awaitable[bool]]


class Executor:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = {tool.name: tool for tool in tools}

    def has(self, name: str) -> bool:
        return name in self._tools

    def schemas(self, brief: bool = False) -> list[dict[str, Any]]:
        return [tool.schema(brief) for tool in self._tools.values()]

    def is_direct(self, name: str, arguments: Mapping[str, Any]) -> bool:
        return self._says(name, arguments, "direct")

    def is_readable(self, name: str, arguments: Mapping[str, Any]) -> bool:
        return self.is_direct(name, arguments) or self._says(name, arguments, "readable")

    def _says(self, name: str, arguments: Mapping[str, Any], trait: str) -> bool:
        try:
            tool, args = self.validate(name, arguments)
        except ToolError:
            return False
        value = getattr(tool, trait)
        return value(args) if callable(value) else value

    def is_private(self, name: str) -> bool:
        return name in self._tools and self._tools[name].private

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
        try:
            if tool.needs_confirmation(args) and not await confirm(tool, args):
                return ToolResult("declined", "Користувач не підтвердив дію.")
            return ToolResult("ok", await tool.run(args))
        except ToolError as error:
            return ToolResult("error", str(error))
        except Exception:
            log.exception("Функція %s завершилася з помилкою", name)
            return ToolResult("error", f"Внутрішня помилка функції {name}, подробиці в журналі.")
