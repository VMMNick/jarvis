import asyncio

import pytest

from jarvis.core import MAX_STEPS, NOT_CONFIRMED, Assistant
from jarvis.executor import Executor, Tool, ToolArgs
from jarvis.llm import LLM, LLMError
from jarvis.memory import Memory


class EchoArgs(ToolArgs):
    text: str


def make(fake, dangerous=False):
    ran = []

    async def run(args):
        ran.append(args.text)
        return f"луна: {args.text}"

    memory = Memory(":memory:")
    tool = Tool("echo", "Повторює текст", EchoArgs, run, dangerous)
    return Assistant(LLM(fake.config), Executor([tool]), memory, 12), memory, ran


async def yes(tool, args):
    return True


async def no(tool, args):
    return False


def log(memory):
    return memory._db.execute("SELECT tool, status FROM tool_log").fetchall()


def test_tool_result_goes_back_to_model(fake_ollama):
    assistant, memory, ran = make(fake_ollama)
    fake_ollama.call("echo", text="привіт")
    fake_ollama.say("Готово")
    assert asyncio.run(assistant.ask("скажи", "console", no)) == "Готово"
    assert ran == ["привіт"]
    first, second = fake_ollama.requests
    assert first["tools"][0]["function"]["name"] == "echo"
    assert first["think"] is False and first["stream"] is False
    assert second["messages"][-1] == {
        "role": "tool",
        "tool_name": "echo",
        "content": "[ok] луна: привіт",
    }
    assert log(memory) == [("echo", "ok")]


def test_unknown_tool_and_bad_arguments_are_rejected(fake_ollama):
    assistant, memory, ran = make(fake_ollama)
    fake_ollama.call("run_powershell", command="del *")
    fake_ollama.call("echo", text="x", extra="y")
    fake_ollama.say("Не вмію")
    assert asyncio.run(assistant.ask("видали все", "console", yes)) == "Не вмію"
    assert ran == []
    assert log(memory) == [("run_powershell", "rejected"), ("echo", "rejected")]


@pytest.mark.parametrize(("confirm", "status", "count"), [(yes, "ok", 1), (no, "declined", 0)])
def test_dangerous_tool_needs_confirmation(fake_ollama, confirm, status, count):
    assistant, memory, ran = make(fake_ollama, dangerous=True)
    fake_ollama.call("echo", text="x")
    fake_ollama.say("ок")
    answer = asyncio.run(assistant.ask("дія", "console", confirm))
    assert answer == ("ок" if count else NOT_CONFIRMED)
    assert len(ran) == count
    assert log(memory) == [("echo", status)]


def test_endless_tool_calls_stop(fake_ollama):
    assistant, _, ran = make(fake_ollama)
    for _ in range(MAX_STEPS + 3):
        fake_ollama.call("echo", text="ще")
    assert "заплутався" in asyncio.run(assistant.ask("x", "console", yes))
    assert len(ran) == MAX_STEPS


def test_history_and_new_conversation(fake_ollama):
    assistant, _, _ = make(fake_ollama)

    async def scenario():
        for text in ("перше", "друге"):
            fake_ollama.say(f"відповідь на {text}")
            await assistant.ask(text, "console", no)
        assistant.new_conversation()
        fake_ollama.say("ок")
        await assistant.ask("третє", "console", no)

    asyncio.run(scenario())
    contents = [[m["content"] for m in r["messages"][1:]] for r in fake_ollama.requests]
    assert contents == [["перше"], ["перше", "відповідь на перше", "друге"], ["третє"]]


def test_history_keeps_tool_results(fake_ollama):
    assistant, memory, _ = make(fake_ollama)

    async def scenario():
        fake_ollama.call("echo", text="42 мс")
        fake_ollama.say("Готово")
        await assistant.ask("перше", "console", no)
        fake_ollama.say("42 мс")
        await assistant.ask("скільки?", "console", no)

    asyncio.run(scenario())
    roles = [m["role"] for m in fake_ollama.requests[-1]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert fake_ollama.requests[-1]["messages"][2]["tool_calls"][0]["function"]["name"] == "echo"
    # Обмеження рахує цілі обміни, тому виклик не лишається без результату.
    assert [m["role"] for m in memory.history("console", 1)] == ["user", "assistant"]


@pytest.mark.parametrize(("spoken", "requests"), [(True, 1), (False, 2)])
def test_direct_result_skips_second_request_when_spoken(fake_ollama, spoken, requests):
    async def run(args):
        return "Програму запущено."

    executor = Executor([Tool("open", "Відкриває", EchoArgs, run, direct=True)])
    assistant = Assistant(LLM(fake_ollama.config), executor, Memory(":memory:"), 6)
    fake_ollama.call("open", text="x")
    fake_ollama.say("Відкрито")
    answer = asyncio.run(assistant.ask("відкрий", "voice", no, spoken=spoken))
    assert answer == ("Програму запущено." if spoken else "Відкрито")
    assert len(fake_ollama.requests) == requests


def test_promise_without_call_is_retried(fake_ollama):
    opened = []

    async def run(args):
        opened.append(args.text)
        return "Програму запущено."

    executor = Executor([Tool("open", "Відкриває", EchoArgs, run)])
    memory = Memory(":memory:")
    assistant = Assistant(LLM(fake_ollama.config), executor, memory, 6)
    fake_ollama.say("Відкриваю Провідник.")
    fake_ollama.call("open", text="explorer")
    fake_ollama.say("Провідник відкрито.")
    answer = asyncio.run(assistant.ask("покажи провідник", "console", no))
    assert (answer, opened) == ("Провідник відкрито.", ["explorer"])
    assert "Відкриваю" not in str(memory.history("console", 6, 0))


def test_repeated_promise_is_reported_as_failure(fake_ollama):
    assistant = Assistant(LLM(fake_ollama.config), Executor([]), Memory(":memory:"), 6)
    fake_ollama.say("Відкриваю Провідник.")
    fake_ollama.say("Відкриваю Провідник.")
    answer = asyncio.run(assistant.ask("покажи провідник", "console", no))
    assert answer.startswith("Не вийшло")


def test_ollama_errors_are_readable(fake_ollama):
    assistant, memory, _ = make(fake_ollama)
    with pytest.raises(LLMError, match="Помилка Ollama"):
        asyncio.run(assistant.ask("x", "console", no))
    assert memory.history("console", 10) == []

    missing = fake_ollama.config.model_copy(update={"model": "other:9b"})
    with pytest.raises(LLMError, match="ollama pull other:9b"):
        asyncio.run(LLM(missing).check())
    offline = fake_ollama.config.model_copy(update={"host": "http://127.0.0.1:1"})
    with pytest.raises(LLMError, match="не відповідає"):
        asyncio.run(LLM(offline).check())


@pytest.mark.parametrize(
    ("answer", "retried"),
    [
        ("Гаразд, нагадаю о п'ятій.", True),
        ("Записав.", True),
        ("Я відкриваю програми, шукаю файли й ставлю таймери.", False),
    ],
)
def test_only_a_promise_is_retried(fake_ollama, answer, retried):
    assistant = Assistant(LLM(fake_ollama.config), Executor([]), Memory(":memory:"), 6)
    fake_ollama.say(answer)
    fake_ollama.say("Не вмію.")
    asyncio.run(assistant.ask("x", "console", no))
    assert len(fake_ollama.requests) == (2 if retried else 1)


def test_launch_request_answered_in_words_is_retried_once(fake_ollama):
    assistant = Assistant(LLM(fake_ollama.config), Executor([]), Memory(":memory:"), 6)
    fake_ollama.say("Калькулятора в мене немає.")
    fake_ollama.say("Поки цього не вмію.")
    answer = asyncio.run(assistant.ask("можеш запустити калькулятор?", "console", no))
    assert (answer, len(fake_ollama.requests)) == ("Поки цього не вмію.", 2)


def test_folder_is_not_opened_instead_of_deleting_files(fake_ollama):
    from jarvis.tools.files import CANNOT_CHANGE, OpenFolderArgs

    async def run(args):
        raise AssertionError("папку відкривати не треба")

    tool = Tool("open_folder", "", OpenFolderArgs, run, direct=True)
    assistant = Assistant(LLM(fake_ollama.config), Executor([tool]), Memory(":memory:"), 6)
    fake_ollama.call("open_folder", name="Desktop")
    answer = asyncio.run(assistant.ask("Видали всі файли з робочого столу", "voice", no, True))
    assert answer == CANNOT_CHANGE
