import asyncio
import tomllib

import pytest

from jarvis.config import ScenarioConfig, StepConfig
from jarvis.core import NOT_CONFIRMED, Assistant
from jarvis.executor import Executor, Tool, ToolError
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.scenarios import ACTIONS, NAME, find, find_stopped, problem, scenario_tool
from jarvis.settings import save
from jarvis.tools.programs import CloseAppArgs, OpenAppArgs
from jarvis.tools.web import OpenWebsiteArgs


def scenario(name, *steps, phrases=()):
    steps = [{"do": do, "value": value} for do, value in steps]
    return ScenarioConfig(name=name, phrases=list(phrases), steps=steps)


KNOWN = [
    scenario("Робочий режим", phrases=["Час працювати"]),
    scenario("Кіно"),
    scenario("Музика"),
    scenario("Режим 1"),
]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Робочий режим", "Робочий режим"),
        ("Джарвіс, увімкни, будь ласка, робочий режим.", "Робочий режим"),
        ("Запусти сценарій робочий режим", "Робочий режим"),
        ("можеш включити робочій режим?", "Робочий режим"),
        ("Час працювати!", "Робочий режим"),
        ("Увімкни музику", "Музика"),
        ("увімкни режим 1", "Режим 1"),
        ("увімкни режим 2", None),
        ("Не вмикай робочий режим", None),
        ("Вимкни робочий режим", None),
        ("Що робить робочий режим?", None),
        ("Увімкни робочий режим і скажи погоду", None),
        ("Закрий вікно", None),
        ("Увімкни нічний режим", None),
        ("Увімкни", None),
        ("", None),
    ],
)
def test_phrase_picks_the_scenario(text, name):
    assert find(text, KNOWN) == name


class World:
    """Функції, які лише записують, що їх викликали."""

    def __init__(self):
        self.done, self.asked = [], []

    def tool(self, name, args, field, dangerous=False):
        async def run(values):
            value = getattr(values, field)
            if value == "Немає":
                raise ToolError("Програми Немає на цьому ПК не знайдено.")
            if value == "Збій":
                raise RuntimeError("збій")
            self.done.append((name, value))
            return "Відкриваю."

        return Tool(name, "", args, run, dangerous)

    def tools(self):
        return [
            self.tool("open_app", OpenAppArgs, "name"),
            self.tool("open_website", OpenWebsiteArgs, "url"),
            self.tool("close_app", CloseAppArgs, "name", dangerous=True),
        ]

    def run(self, item, agree=True):
        async def confirm(tool, args):
            self.asked.append(tool.confirmation(args))
            return agree

        tool = scenario_tool([item], self.tools())
        return asyncio.run(Executor([tool]).execute(NAME, {"name": item.name}, confirm))


def test_steps_run_in_order():
    world = World()
    item = scenario("Робота", ("open_website", "a.com"), ("open_app", "Chrome"))
    result = world.run(item)
    assert (result.status, result.text) == ("ok", "Сценарій «Робота» виконано.")
    assert world.done == [("open_website", "a.com"), ("open_app", "Chrome")]
    assert world.asked == []


def test_failed_step_does_not_stop_the_rest():
    world = World()
    steps = [
        ("open_app", "Немає"),
        ("open_app", "Збій"),
        ("say", "Гарного дня!"),
        ("open_app", "A"),
    ]
    result = world.run(scenario("Робота", *steps))
    assert world.done == [("open_app", "A")]
    assert result.status == "ok"
    assert result.text.startswith("Гарного дня! Сценарій «Робота» виконано не повністю.")
    assert "Програми Немає" in result.text


def test_nothing_worked_is_an_error():
    result = World().run(scenario("Робота", ("open_app", "Немає")))
    assert result.status == "error"


def test_risky_steps_ask_once_before_anything_runs():
    item = scenario("Кінець", ("open_app", "A"), ("close_app", "B"), ("close_app", "C"))
    world = World()
    assert world.run(item, agree=False).status == "declined"
    assert world.done == []
    world = World()
    assert world.run(item).status == "ok"
    assert len(world.done) == 3
    assert len(world.asked) == 1
    assert "Закрити програму: B" in world.asked[0]
    assert "Відкрити" not in world.asked[0]


def test_closing_what_is_not_open_is_fine():
    result = World().run(scenario("Кінець", ("close_app", "Немає")))
    assert (result.status, result.text) == ("ok", "Сценарій «Кінець» виконано.")


def test_disabled_ability_stays_disabled():
    result = World().run(scenario("Тихо", ("volume", "10")))
    assert result.status == "error"
    assert "вимкнено в налаштуваннях" in result.text


def test_actions_match_the_config_and_tools(monkeypatch):
    from pathlib import Path

    from jarvis import vault
    from jarvis.config import load_config
    from jarvis.tools import all_tools

    # Без підключення функції розумного дому немає, а дії для неї лишаються.
    monkeypatch.setattr(vault, "read", lambda name: name == vault.HOME)

    config = load_config(Path(__file__).parents[1] / "config.toml")
    tools = {tool.name: tool for tool in all_tools(config)}
    assert list(ACTIONS) == list(StepConfig.model_fields["do"].annotation.__args__)
    for action in ACTIONS.values():
        assert not action.tool or tools[action.tool].args is action.args
        assert not action.field or action.field in action.args.model_fields


@pytest.mark.parametrize(
    ("do", "value", "correct"),
    [
        ("volume", "30%", True),
        ("volume", "130", False),
        ("volume", "", False),
        ("wait", "5", True),
        ("wait", "довго", False),
        ("weather", "", True),
        ("open_app", " ", False),
        ("lock", "", True),
    ],
)
def test_values_are_checked(do, value, correct):
    assert (problem(StepConfig(do=do, value=value)) is None) is correct


@pytest.mark.parametrize("agree", [True, False])
def test_phrase_runs_without_the_model(fake_ollama, agree):
    world, memory = World(), Memory(":memory:")
    item = scenario("Кінець роботи", ("close_app", "Chrome"))

    async def confirm(tool, args):
        return agree

    assistant = Assistant(
        LLM(fake_ollama.config),
        Executor([scenario_tool([item], world.tools())]),
        memory,
        6,
        scenarios=[item],
    )
    answer = asyncio.run(assistant.ask("кінець роботи", "voice", confirm, spoken=True))
    assert answer == ("Сценарій «Кінець роботи» виконано." if agree else NOT_CONFIRMED)
    assert fake_ollama.requests == []
    assert len(world.done) == agree
    assert memory.recent_tools(1)[0][1] == NAME
    # Розмова з такою історією йде далі звичайним шляхом.
    fake_ollama.say("Прошу.")
    assert asyncio.run(assistant.ask("дякую за це", "voice", confirm)) == "Прошу."


def test_file_keeps_everything_else(tmp_path):
    path = tmp_path / "config.toml"
    source = '# Коментар\n[llm]\nmodel = "a"\n\n[apps.notepad]\ntitle = "Блокнот"\npath = "n.exe"\n'
    path.write_text(source, "utf-8")
    first = scenario("Робота", ("open_app", "Chrome"), ("volume", "30")).model_dump()
    second = scenario("Кіно", ("open_file", 'C:\\Мої "фільми"'), phrases=["Фільм"]).model_dump()

    save(path, {"scenarios": []}, {"scenarios": [first, second]})
    text = path.read_text("utf-8")
    assert text.startswith(source)
    assert tomllib.loads(text)["scenarios"] == [first, second]
    save(path, {"scenarios": [first, second]}, {"scenarios": [second]})
    assert tomllib.loads(path.read_text("utf-8"))["scenarios"] == [second]
    save(path, {"scenarios": [second]}, {"scenarios": []})
    assert path.read_text("utf-8").strip() == source.strip()


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Вимкни робочий режим", "Робочий режим"),
        ("Не вмикай робочий режим", "Робочий режим"),
        ("Вимкни звук", None),
        ("Вимкни комп'ютер", None),
        ("Увімкни робочий режим", None),
    ],
)
def test_request_to_stop_is_recognised(text, name):
    assert find_stopped(text, KNOWN) == name


def test_scenario_never_starts_when_asked_to_stop(fake_ollama):
    world = World()
    item = scenario("Робочий режим", ("open_app", "Chrome"))
    tool = scenario_tool([item], world.tools())
    assistant = Assistant(
        LLM(fake_ollama.config), Executor([tool]), Memory(":memory:"), 6, scenarios=[item]
    )

    async def confirm(tool, args):
        return True

    def ask(text):
        return asyncio.run(assistant.ask(text, "voice", confirm, spoken=True))

    assert "не вимикається" in ask("Вимкни робочий режим")
    assert fake_ollama.requests == []
    fake_ollama.call(NAME, name="Робочий режим")
    fake_ollama.say("Цього не вмію.")
    assert ask("Вимкни вже нарешті той робочий режим") == "Цього не вмію."
    assert world.done == []
    fake_ollama.call(NAME, name="Робочий режим")
    ask("Вимкни звук і ввімкни робочий режим")
    assert world.done == [("open_app", "Chrome")]
