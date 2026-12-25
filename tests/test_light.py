import asyncio

import pytest

from jarvis.core import Assistant, current_time
from jarvis.executor import Executor, Tool, ToolArgs, ToolError
from jarvis.light import BATCH, kept_exchanges
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.quick import asks_time, understand
from jarvis.store import Store


class AnyArgs(ToolArgs):
    name: str = ""
    action: str = ""
    level: int = 0
    day: str = ""


def tool(name, result="Готово.", **options):
    async def run(args):
        if isinstance(result, Exception):
            raise result
        return result

    return Tool(name, "Опис", AnyArgs, run, **options)


async def yes(*_):
    return True


@pytest.fixture
def world(fake_ollama):
    fake_ollama.config.light = True
    memory, store = Memory(":memory:"), Store(":memory:")

    def assistant(*tools, light=True, about_user=True):
        fake_ollama.config.light = light
        return Assistant(
            LLM(fake_ollama.config),
            Executor(list(tools)),
            memory,
            6,
            about_user=store if about_user else None,
        )

    assistant.store = store
    return assistant


def ask(assistant, text):
    return asyncio.run(assistant.ask(text, "voice", yes, spoken=True))


@pytest.mark.parametrize(
    ("text", "tool", "arguments"),
    [
        ("Відкрий хром", "open_app", {"name": "хром"}),
        ("Джарвіс, запусти, будь ласка, VS Code!", "open_app", {"name": "vs code"}),
        ("Можеш запустити блокнот?", "open_app", {"name": "блокнот"}),
        ("Закрий Steam", "close_app", {"name": "steam"}),
        ("Зроби тихіше", "volume", {"action": "down"}),
        ("Гучність на 30%", "volume", {"action": "set", "level": 30}),
        ("Зроби гучність 100 відсотків.", "volume", {"action": "set", "level": 100}),
        ("пауза", "media", {"action": "play_pause"}),
        ("Постав музику на паузу", "media", {"action": "play_pause"}),
        ("Заблокуй комп'ютер", "computer", {"action": "lock"}),
        ("Постав таймер на 10 хвилин", "set_reminder", {"in_minutes": 10}),
        ("Яка зараз погода?", "weather", {"day": "today"}),
        ("Яка погода завтра?", "weather", {"day": "tomorrow"}),
        ("Який курс долара?", "currency", {"source": "USD"}),
    ],
)
def test_simple_commands_need_no_model(text, tool, arguments):
    command = understand(text)
    assert (command.tool, command.arguments) == (tool, arguments)


@pytest.mark.parametrize(
    "text",
    [
        "Відкрий папку завантажень",
        "Відкрий файл резюме.pdf",
        "Відкрий github.com",
        "Відкрий налаштування звуку",
        "Відкрий хром і зроби тихіше",
        "Не відкривай хром",
        "Закрий це",
        "Закрий усе",
        "Мені треба порахувати, відкрий калькулятор",
        "Гучність 300",
        "Постав таймер на 0 хвилин",
        "Постав таймер на 10 хвилин для пасти",
        "Вимкни комп'ютер",
        "Яка погода у Львові?",
        "Чому музика на паузі?",
        "Привіт",
        "",
    ],
)
def test_anything_else_is_left_to_the_model(text):
    assert understand(text) is None
    assert not asks_time(text)


def test_simple_command_runs_without_the_model(world, fake_ollama):
    assert ask(world(tool("volume", "Гучність 40%.")), "Зроби тихіше") == "Гучність 40%."
    assert ask(world(), "Котра година?").startswith("Зараз ")
    assert not fake_ollama.requests


def test_model_tries_when_the_program_is_not_found(world, fake_ollama):
    fake_ollama.call("notes", action="list")
    fake_ollama.say("Ось ваші нотатки.")
    assistant = world(tool("open_app", ToolError("не знайдено")), tool("notes", "молоко"))
    assert ask(assistant, "Відкрий щоденничок") == "Ось ваші нотатки."


def test_disabled_ability_is_not_run(world, fake_ollama):
    fake_ollama.say("Цього не вмію.")
    assert ask(world(), "Зроби тихіше") == "Цього не вмію."


def test_weather_is_left_to_the_model_when_facts_may_name_another_city(world, fake_ollama):
    world.store.add_fact("Ви живете в Одесі")
    fake_ollama.say("В Одесі сонячно.")
    assert ask(world(tool("weather")), "Яка погода?") == "В Одесі сонячно."


def test_nothing_changes_without_light_mode(world, fake_ollama):
    fake_ollama.call("volume", action="down")
    fake_ollama.say("Зробив тихіше.")
    assistant = world(tool("volume", readable=True), light=False)
    assert ask(assistant, "Зроби тихіше") == "Зробив тихіше."
    request = fake_ollama.requests[0]
    assert [message["role"] for message in request["messages"]] == ["system", "user"]
    assert current_time()[:20] in request["messages"][0]["content"]
    assert "num_batch" not in request["options"]


def test_start_of_the_request_stays_the_same(world, fake_ollama):
    """Усе, що прочитано наперед, має збігатися з початком кожного наступного запиту."""
    world.store.add_fact("Ви п'єте чай")
    assistant = world(tool("volume"))
    for _ in range(2):
        fake_ollama.say("")
    asyncio.run(assistant.prepare(spoken=True))
    for number in range(3):
        fake_ollama.say(f"Відповідь {number}")
        ask(assistant, f"Запитання {number}")
    first, second, *asked = fake_ollama.requests
    assert first["messages"] == second["messages"][:1]
    assert first["options"]["num_predict"] == 1
    for request in asked:
        assert request["messages"][:2] == second["messages"]
        assert request["tools"] == first["tools"]
        assert request["options"]["num_batch"] == BATCH
        now, question = request["messages"][-2:]
        assert now == {"role": "system", "content": current_time()}
        assert question["content"].startswith("Запитання")
    before = asked[1]["messages"][:-2]
    assert asked[2]["messages"][: len(before)] == before


def test_readable_result_is_not_retold(world, fake_ollama):
    fake_ollama.call("weather", day="monday")
    assistant = world(tool("weather", "Київ, понеділок: ясно.", readable=True))
    assert ask(assistant, "Чи буде сонце в понеділок?") == "Київ, понеділок: ясно."


def test_history_starts_at_the_same_place_for_several_turns():
    starts = [count - kept_exchanges(count, 6) for count in range(30)]
    assert all(0 <= count - start <= 6 for count, start in enumerate(starts))
    assert starts == sorted(starts)
    # Після кожного зсуву початок тримається чотири розмови.
    assert starts[7:15] == [4] * 4 + [8] * 4
    assert [kept_exchanges(5, limit) for limit in (0, 1)] == [0, 1]


def test_brief_schema_drops_only_limits():
    from jarvis.tools.online import CurrencyArgs

    async def run(_):
        return ""

    item = Tool("currency", "Курс", CurrencyArgs, run)
    full, brief = item.schema(), item.schema(brief=True)
    assert "pattern" in str(full) and "pattern" not in str(brief)
    properties = brief["function"]["parameters"]["properties"]
    assert set(properties) == {"amount", "source", "target"}
    assert properties["target"]["default"] == "UAH"
