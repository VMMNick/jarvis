"""Сценарії: одна фраза виконує кілька дій, записаних у config.toml.

Назву сценарію впізнає код, а не модель, тому «Робочий режим» спрацьовує одразу. Якщо прохання
складніше, модель може викликати той самий сценарій функцією run_scenario.
"""

import asyncio
import difflib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, ValidationError

from jarvis.config import ScenarioConfig, StepConfig
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import words
from jarvis.tools.computer import ComputerArgs, MediaArgs, VolumeArgs
from jarvis.tools.device import BrightnessArgs, WirelessArgs
from jarvis.tools.files import OpenFileArgs
from jarvis.tools.home import NAME as HOME
from jarvis.tools.home import NOT_CONNECTED, HomeArgs, connected
from jarvis.tools.notes import RemindersArgs
from jarvis.tools.online import WeatherArgs
from jarvis.tools.programs import CloseAppArgs, OpenAppArgs
from jarvis.tools.web import OpenWebsiteArgs

NAME = "run_scenario"

log = logging.getLogger(__name__)


class SayArgs(ToolArgs):
    text: str = Field(min_length=1, max_length=500)


class WaitArgs(ToolArgs):
    seconds: float = Field(gt=0, le=60)


def _reminders(text: str) -> str:
    """Список для читання вголос: без номерів, одним рядком."""
    return "; ".join(re.sub(r"^\d+\. ", "", line) for line in text.splitlines()).rstrip(".") + "."


@dataclass(frozen=True)
class Action:
    title: str
    tool: str
    args: type[ToolArgs]
    # Аргумент, у який іде значення з поля; порожньо, якщо дія значення не потребує.
    field: str = ""
    fixed: tuple[tuple[str, str], ...] = ()
    hint: str = ""
    required: bool = True
    # Результат, який варто сказати вголос. Для решти дій досить «виконано».
    tell: Callable[[str], str] | None = None
    # Закривати вже закриту програму не помилка.
    may_fail: bool = False

    def arguments(self, value: str) -> ToolArgs:
        data: dict[str, Any] = dict(self.fixed)
        if self.field:
            data[self.field] = value.strip().rstrip("%").strip() if self.numeric else value.strip()
        return self.args.model_validate(data)

    @property
    def numeric(self) -> bool:
        return self.field in ("level", "seconds")


def _computer(title: str, action: str) -> Action:
    return Action(title, "computer", ComputerArgs, fixed=(("action", action),))


# Ключі збігаються з config.StepConfig.do; порядок такий, як у вікні налаштувань.
ACTIONS: dict[str, Action] = {
    "open_app": Action("Відкрити програму", "open_app", OpenAppArgs, "name", hint="Назва, як-от Discord"),
    "open_website": Action(
        "Відкрити сайт", "open_website", OpenWebsiteArgs, "url", hint="Адреса або посилання на відео"
    ),
    "open_file": Action(
        "Відкрити файл або папку", "open_file", OpenFileArgs, "name", hint="Назва або повний шлях"
    ),
    "close_app": Action(
        "Закрити програму", "close_app", CloseAppArgs, "name", hint="Назва програми", may_fail=True
    ),
    "media": Action(
        "Музика: пауза або грати", "media", MediaArgs, fixed=(("action", "play_pause"),)
    ),
    "volume": Action(
        "Гучність", "volume", VolumeArgs, "level", (("action", "set"),), "Від 0 до 100"
    ),
    "brightness": Action(
        "Яскравість екрана", "brightness", BrightnessArgs, "level", (("action", "set"),),
        "Від 0 до 100",
    ),
    "say": Action("Сказати", "", SayArgs, "text", hint="Текст", tell=str),
    "weather": Action(
        "Розповісти погоду", "weather", WeatherArgs, "city", hint="Місто або порожньо",
        required=False, tell=str,
    ),
    "reminders": Action(
        "Прочитати нагадування", "reminders", RemindersArgs, fixed=(("action", "list"),),
        tell=_reminders,
    ),
    "wait": Action("Зачекати, секунд", "", WaitArgs, "seconds", hint="Від 1 до 60"),
    "show_desktop": _computer("Згорнути всі вікна", "show_desktop"),
    "bluetooth_on": Action(
        "Увімкнути Bluetooth", "wireless", WirelessArgs,
        fixed=(("device", "bluetooth"), ("state", "on")),
    ),
    "home_on": Action(
        "Увімкнути вдома", HOME, HomeArgs, "device", (("action", "on"),), "Як-от світло в спальні"
    ),
    "home_off": Action(
        "Вимкнути вдома", HOME, HomeArgs, "device", (("action", "off"),), "Як-от світло"
    ),
    "screen_off": _computer("Вимкнути екран", "screen_off"),
    "lock": _computer("Заблокувати комп'ютер", "lock"),
    "sleep": _computer("Перевести в сон", "sleep"),
    "shutdown": _computer("Вимкнути комп'ютер", "shutdown"),
}  # fmt: skip


def describe(step: StepConfig) -> str:
    title = ACTIONS[step.do].title
    return f"{title}: {step.value}" if ACTIONS[step.do].field and step.value else title


def problem(step: StepConfig) -> str | None:
    """Що не так зі значенням дії або None."""
    action = ACTIONS[step.do]
    if action.field and action.required and not step.value.strip():
        return f"«{action.title}»: заповніть поле."
    try:
        action.arguments(step.value)
    except ValidationError:
        return f"«{action.title}»: значення «{step.value}» не підходить. {action.hint}."
    return None


# Прохання увімкнути сценарій, ввічливі слова й «режим» на вибір сценарію не впливають.
# Порівнюємо літери, а не звучання: інакше «ввімкни» і «вимкни» були б одним словом.
_EXTRA = set(
    "увімкни ввімкни вімкни вмикай включи включай запусти запускай активуй виконай почни починай "
    "зроби вруби постав перейди переходь давай можеш увімкнути ввімкнути включити запустити "
    "виконати будь ласка прошу мені нам у в на сценарій сценарію режим режиму".split()
)
_ASSISTANT = words("джарвіс")[0]


def _key_words(text: str) -> list[str]:
    spoken = re.findall(r"[\w'’ʼ]+", text.lower())
    main = words(" ".join(word for word in spoken if word not in _EXTRA))
    return [word for word in main if _ratio(word, _ASSISTANT) < 0.7] or words(text)


def _ratio(first: str, second: str) -> float:
    return difflib.SequenceMatcher(None, first, second).ratio()


def _match(asked: list[str], known: list[str]) -> float:
    # Однакова кількість слів: «не вмикай робочий режим» і запитання про нього не підходять.
    if not asked or len(asked) != len(known):
        return 0
    if any(_ratio(*pair) < 0.7 for pair in zip(asked, known, strict=True)):
        return 0
    return _ratio("".join(asked), "".join(known))


def find(text: str, scenarios: list[ScenarioConfig]) -> str | None:
    """Назва сценарію, якщо фраза просить саме його й нічого більше."""
    asked = _key_words(text)
    scores = [
        (_match(asked, _key_words(phrase)), scenario.name)
        for scenario in scenarios
        for phrase in (scenario.name, *scenario.phrases)
    ]
    score, name = max(scores, key=lambda item: item[0], default=(0, None))
    return name if score >= 0.8 else None


_STOP = re.compile(
    r"\b(?:не|вимкни|вимкнути|вимикай|зупини|зупинити|припини|скасуй|скасувати|відміни)\b",
    re.IGNORECASE,
)
_START = re.compile(r"\b(?:увімкни|ввімкни|включи|запусти|активуй|виконай)\b", re.IGNORECASE)


def asks_to_stop(text: str) -> bool:
    """«Вимкни робочий режим»: мала модель у відповідь інколи запускає сценарій."""
    return bool(_STOP.search(text)) and not _START.search(text)


def find_stopped(text: str, scenarios: list[ScenarioConfig]) -> str | None:
    """Назва сценарію, який просять вимкнути або не вмикати."""
    return find(_STOP.sub(" ", text), scenarios) if asks_to_stop(text) else None


def cannot_stop(name: str) -> str:
    return f"Сценарій «{name}» не вимикається: він лише раз виконує свої дії."


def scenario_tool(scenarios: list[ScenarioConfig], tools: list[Tool]) -> Tool:
    """tools: лише дозволені функції, тож сценарій не обходить заборон з налаштувань."""
    by_name = {scenario.name: scenario for scenario in scenarios}
    allowed = {tool.name: tool for tool in tools}

    class RunScenarioArgs(ToolArgs):
        name: Literal[tuple(by_name)] = Field(description="Назва сценарію")

    def risky(name: str) -> list[StepConfig]:
        return [
            step
            for step in by_name[name].steps
            if (tool := allowed.get(ACTIONS[step.do].tool))
            and not problem(step)
            and tool.needs_confirmation(ACTIONS[step.do].arguments(step.value))
        ]

    def question(args: RunScenarioArgs) -> str:
        steps = "\n".join(f"• {describe(step)}" for step in risky(args.name))
        return f"Виконати сценарій «{args.name}»? Він має дії, які потребують дозволу:\n\n{steps}"

    async def perform(step: StepConfig) -> str:
        if wrong := problem(step):
            raise ToolError(wrong)
        action = ACTIONS[step.do]
        args = action.arguments(step.value)
        if isinstance(args, SayArgs):
            return args.text
        if isinstance(args, WaitArgs):
            await asyncio.sleep(args.seconds)
            return ""
        if action.tool not in allowed:
            if action.tool == HOME and not connected():
                raise ToolError(NOT_CONNECTED)
            raise ToolError(f"Дію «{action.title}» вимкнено в налаштуваннях.")
        return await allowed[action.tool].run(args)

    async def run(args: RunScenarioArgs) -> str:
        told, failed, done = [], [], 0
        for step in by_name[args.name].steps:
            action = ACTIONS[step.do]
            try:
                result = await perform(step)
            except ToolError as error:
                if not action.may_fail or action.tool not in allowed:
                    failed.append(str(error))
                    continue
                result = ""
            except Exception:
                # Решта дій від цієї не залежить.
                log.exception("Дія сценарію «%s» завершилася з помилкою", action.title)
                failed.append(f"Дія «{action.title}» не вдалася.")
                continue
            done += 1
            if action.tell:
                told.append(action.tell(result))
        if failed and not done:
            raise ToolError(f"Сценарій «{args.name}» не вдався. {' '.join(failed)}")
        if failed:
            return " ".join([*told, f"Сценарій «{args.name}» виконано не повністю.", *failed])
        return " ".join(told) or f"Сценарій «{args.name}» виконано."

    return Tool(
        name=NAME,
        title="Сценарії",
        description="Виконує збережений сценарій користувача. "
        "Лише коли просять увімкнути його за назвою. Вимкнути сценарій не можна.",
        args=RunScenarioArgs,
        run=run,
        dangerous=lambda args: bool(risky(args.name)),
        question=question,
        direct=True,
    )
