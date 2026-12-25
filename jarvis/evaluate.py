"""Порівняння моделей на українських командах. Функції при цьому не виконуються.

Запуск: python -m jarvis.evaluate --model qwen3.5:4b
"""

import argparse
import asyncio
import statistics
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jarvis.config import load_config
from jarvis.core import one_question
from jarvis.executor import Executor, ToolError
from jarvis.llm import LLM, LLMError
from jarvis.text import similarity
from jarvis.tools import build_tools

# Тут достатньо збігу частини: https:// в адресі або інші слова в тексті не є помилкою.
_PARTIAL = {"url", "text", "query", "topic", "city", "facts", "language", "instruction", "sender"}
_GREETING = {"role": "user", "content": "Привіт"}
CASES = Path(__file__).with_name("commands.toml")


@dataclass(frozen=True)
class Case:
    text: str
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)


def load_cases(path: Path = CASES) -> list[Case]:
    with path.open("rb") as file:
        return [Case(**case) for case in tomllib.load(file)["case"]]


def judge(case: Case, calls: list[tuple[str, dict[str, Any]]], executor: Executor) -> str | None:
    """Повертає None, якщо все правильно, інакше пояснення помилки.

    Виклики, які виконавець відхилив би, не рахуються як дія.
    """
    allowed = []
    for name, arguments in calls:
        try:
            _, checked = executor.validate(name, arguments)
        except ToolError:
            continue
        # Пропущений аргумент дорівнює типовому значенню, як і під час справжнього виклику.
        allowed.append((name, checked.model_dump()))
    if case.tool is None:
        return f"зайвий виклик {allowed}" if allowed else None
    if len(allowed) != 1:
        return f"очікувався один виклик {case.tool}, отримано {calls or 'текст'}"
    name, arguments = allowed[0]
    if name != case.tool:
        return f"викликано {name} замість {case.tool}"
    for key, expected in case.args.items():
        actual = str(arguments.get(key, ""))
        if not _matches(key, actual, expected):
            return f"{key}={actual!r} замість {expected!r}"
    return None


def _matches(key: str, actual: str, expected: Any) -> bool:
    """Список expected означає, що підходить будь-яке з його значень."""
    if isinstance(expected, list):
        return any(_matches(key, actual, item) for item in expected)
    if isinstance(expected, int | float):
        try:
            return float(actual) == expected
        except ValueError:
            return False
    if key == "name":
        return similarity(actual, expected) >= 0.85
    if key in _PARTIAL:
        return expected.lower() in actual.lower()
    return actual == expected


async def evaluate(llm: LLM, executor: Executor, cases: list[Case]) -> int:
    await llm.check()
    # Перший запит завантажує модель у пам'ять, тому в статистику часу він не входить.
    print(f"Завантажую {llm.config.model}...")
    light = llm.config.light
    schemas = executor.schemas(brief=light)
    await llm.chat(
        one_question("Привіт", light) if light else [_GREETING], schemas if light else []
    )
    passed, times = 0, []
    for number, case in enumerate(cases, 1):
        started = time.perf_counter()
        reply = await llm.chat(one_question(case.text, light), schemas)
        times.append(time.perf_counter() - started)
        calls = [
            (call.function.name, dict(call.function.arguments)) for call in reply.tool_calls or []
        ]
        problem = judge(case, calls, executor)
        passed += problem is None
        mark = "+" if problem is None else "-"
        print(f"{mark} {number:2}. {case.text} ({times[-1]:.1f} с)")
        if problem:
            print(f"      {problem}")
    print(
        f"\n{llm.config.model}: правильно {passed} із {len(cases)}, "
        f"медіана {statistics.median(times):.1f} с, найдовше {max(times):.1f} с"
    )
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(prog="jarvis.evaluate")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--model")
    parser.add_argument("--cases", type=Path, default=CASES, help="інший файл із командами")
    options = parser.parse_args()
    config = load_config(options.config)
    if options.model:
        config.llm.model = options.model
    try:
        asyncio.run(
            evaluate(LLM(config.llm), Executor(build_tools(config)), load_cases(options.cases))
        )
    except LLMError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
