import asyncio

import pytest

from jarvis.config import Config
from jarvis.core import Assistant
from jarvis.executor import Executor
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.store import Store
from jarvis.tools import build_tools
from jarvis.tools.profile import MAX_TOTAL, forget_tool, remember_tool, said_by_user


async def yes(tool, args):
    return True


async def no(tool, args):
    return False


def make(fake):
    store, memory = Store(":memory:"), Memory(":memory:")
    executor = Executor([remember_tool(store), forget_tool(store)])
    assistant = Assistant(LLM(fake.config), executor, memory, 6, about_user=store)
    return assistant, store, memory


def texts(store):
    return [fact.text for fact in store.facts()]


def run(tool, **arguments):
    return asyncio.run(Executor([tool]).execute(tool.name, arguments, no))


def test_fact_is_known_in_the_next_conversation(fake_ollama):
    assistant, store, _ = make(fake_ollama)

    async def talk():
        fake_ollama.call("remember", facts=["П'є каву без цукру."])
        fake_ollama.say("Гаразд, без цукру.")
        await assistant.ask("Запам'ятай, що я п'ю каву без цукру", "voice", no)
        assistant.new_conversation()
        fake_ollama.say("Без цукру.")
        await assistant.ask("Яку каву я п'ю?", "voice", no)

    asyncio.run(talk())
    assert texts(store) == ["П'є каву без цукру"]
    assert "знаєш про користувача" not in fake_ollama.requests[0]["messages"][0]["content"]
    messages = fake_ollama.requests[-1]["messages"]
    assert len(messages) == 2
    assert "1. П'є каву без цукру\n" in messages[0]["content"]


@pytest.mark.parametrize(
    ("asked", "facts", "expected"),
    [
        ("Запам'ятай пароль qwerty", ["Пароль qwerty"], "Паролів"),
        ("Мою сестру звати Оля, запам'ятай", ["Вишивка"], "Не вдалося"),
        ("Мій кіт хворий", ["Вишивка"], "Не вдалося"),
    ],
)
def test_failed_memory_is_never_called_done(fake_ollama, asked, facts, expected):
    assistant, store, _ = make(fake_ollama)
    fake_ollama.call("remember", facts=facts)
    fake_ollama.say("Гаразд, запам'ятав.")
    assert asyncio.run(assistant.ask(asked, "voice", no)).startswith(expected)
    assert texts(store) == []


def test_invented_fact_is_rejected(fake_ollama):
    assistant, store, _ = make(fake_ollama)
    fake_ollama.call("remember", facts=["Любить футбол і живе в Одесі"])
    fake_ollama.say("Сьогодні сонячно.")
    asyncio.run(assistant.ask("Яка погода?", "voice", no))
    assert texts(store) == []


@pytest.mark.parametrize(
    ("fact", "said", "expected"),
    [
        ("Користувача звати Коля", ["мене звати Коля"], True),
        ("Любить грати в Dota", ["я люблю грати в Доту"], True),
        ("Працює вчителем", ["запам'ятай це", "я працюю вчителем"], True),
        ("Живе в Одесі", ["Я переїхав до Одеси"], True),
        ("Живе у Львові", ["Я живу у Львові, яка погода?"], True),
        ("Живе в Києві", ["я люблю каву"], False),
        ("Користувач має дівчину", ["Як звати мою дівчину?"], False),
    ],
)
def test_said_by_user(fact, said, expected):
    assert said_by_user([fact, "Боїться висоти"], said) == ([fact] if expected else [])


def test_model_is_asked_again_when_it_ignores_a_fact(fake_ollama):
    assistant, store, _ = make(fake_ollama)

    async def talk():
        fake_ollama.say("Рано!")
        fake_ollama.call("remember", facts=["Ви прокидаєтеся о 7:00"])
        fake_ollama.say("Запам'ятав, о сьомій.")
        first = await assistant.ask("Я прокидаюся о сьомій", "voice", no)
        fake_ollama.say("Смачного!")
        fake_ollama.say("Нічого не змінилося.")
        return first, await assistant.ask("Мені подобається цей суп", "voice", no)

    assert asyncio.run(talk()) == ("Запам'ятав, о сьомій.", "Смачного!")
    assert texts(store) == ["Ви прокидаєтеся о 7:00"]


def test_changed_fact_replaces_the_old_one():
    store = Store(":memory:")
    store.add_fact("Ви живете в Києві")
    store.add_fact("Вас звати Коля")
    tool = remember_tool(store)
    assert run(tool, facts=["Ви тепер живете у Львові", "Вашу дівчину звати Оля"]).status == "ok"
    assert run(tool, facts=["ви тепер живете у Львові"]).text == "Це вже відомо."
    assert run(tool, facts=["Ви любите чай"]).status == "ok"
    assert run(tool, facts=["Ви любите каву"]).status == "ok"
    assert texts(store) == [
        "Вас звати Коля", "Ви тепер живете у Львові", "Вашу дівчину звати Оля",
        "Ви любите чай", "Ви любите каву",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "question",
    [
        "Що ти про мене знаєш?",
        "Джарвіс, що ти пам'ятаєш про мене",
        "а що ти вже про мене запам'ятав",
    ],
)
def test_known_facts_are_told_without_the_model(fake_ollama, question):
    assistant, store, _ = make(fake_ollama)
    assert asyncio.run(assistant.ask(question, "voice", no)).startswith("Поки нічого")
    store.add_fact("Ви живете в Одесі")
    store.add_fact("вас звати Коля")
    answer = asyncio.run(assistant.ask(question, "voice", no))
    assert answer == "Ось що я знаю. Ви живете в Одесі. Вас звати Коля."
    assert fake_ollama.requests == []


def test_repeated_old_fact_does_not_come_back(fake_ollama):
    assistant, store, _ = make(fake_ollama)

    async def talk():
        facts = []
        for text, fact in (
            ("Я живу у Львові", "Ви живете у Львові"),
            ("Я переїхав до Одеси", "Ви переїхали до Одеси"),
            ("Мені подобається рок", "Вам подобається рок"),
        ):
            facts.append(fact)
            fake_ollama.call("remember", facts=list(facts))
            fake_ollama.say("Добре.")
            await assistant.ask(text, "voice", no)

    asyncio.run(talk())
    assert texts(store) == ["Ви переїхали до Одеси", "Вам подобається рок"]


def test_moving_changes_where_the_user_lives():
    store = Store(":memory:")
    for text in ("Ви живете у Львові", "Вас звати Коля"):
        store.add_fact(text)
    # Модель часто повторює й відомі факти.
    facts = ["Ви живете у Львові", "Ви переїхали до Одеси"]
    assert run(remember_tool(store), facts=facts).status == "ok"
    assert texts(store) == ["Вас звати Коля", "Ви переїхали до Одеси"]
    run(forget_tool(store), query="де ви живете")
    assert texts(store) == ["Вас звати Коля"]


def test_one_fact_does_not_erase_everything(fake_ollama):
    assistant, store, _ = make(fake_ollama)
    store.add_fact("Ви живете в Одесі")
    store.add_fact("Вас звати Коля")
    fake_ollama.call("forget", query="все")
    fake_ollama.call("forget", query="1")
    fake_ollama.say("Забув, де ви живете.")
    assert asyncio.run(assistant.ask("Забудь, де я живу", "voice", yes)).startswith("Забув")
    assert texts(store) == ["Вас звати Коля"]


@pytest.mark.parametrize(
    "fact", ["Пароль від пошти qwerty", "Картка 4111 1111 1111 1111", "Любить " + "ще " * 90]
)
def test_secrets_and_long_texts_are_not_stored(fact):
    store = Store(":memory:")
    assert run(remember_tool(store), facts=[fact]).status == "error"
    assert texts(store) == []


def test_memory_has_a_limit():
    store = Store(":memory:")
    store.add_fact("а" * (MAX_TOTAL - 5))
    assert run(remember_tool(store), facts=["Любить каву"]).status == "error"


def test_forgetting_everything_needs_confirmation():
    store = Store(":memory:")
    for text in ("Живе в Києві", "Любить каву", "Має кота"):
        store.add_fact(text)
    tool = forget_tool(store)
    assert run(tool, query="2").text == "Забув: Любить каву."
    assert run(tool, query="all").status == "declined"
    assert texts(store) == ["Живе в Києві", "Має кота"]
    result = asyncio.run(Executor([tool]).execute("forget", {"query": "all"}, yes))
    assert result.status == "ok" and texts(store) == []


@pytest.mark.parametrize(
    ("query", "forgotten"),
    [("де я живу", "Ви живете в Києві"), ("про каву", "Ви любите каву"), ("роботу", None)],
)
def test_fact_is_found_by_words(query, forgotten):
    store = Store(":memory:")
    facts = ["Ви живете в Києві", "Ви любите каву", "Ви любите чай"]
    for text in facts:
        store.add_fact(text)
    run(forget_tool(store), query=query)
    assert texts(store) == [text for text in facts if text != forgotten]


def test_usual_programs_are_those_opened_on_several_days(fake_ollama):
    assistant, _, memory = make(fake_ollama)
    for result, days in (("Відкриваю Chrome.", (1, 2, 5)), ("Відкриваю Word.", (1, 1, 1, 40))):
        for ago in days:
            memory.log_tool("voice", "open_app", {}, "ok", result)
            memory._db.execute(
                "UPDATE tool_log SET created_at = datetime('now', ?) WHERE id = last_insert_rowid()",
                (f"-{ago} days",),
            )
    assert memory.usual_programs() == ["Chrome"]
    fake_ollama.say("Привіт!")
    asyncio.run(assistant.ask("Що думаєш?", "voice", no))
    prompt = fake_ollama.requests[0]["messages"][0]["content"]
    assert "Найчастіше відкриває програми: Chrome\n" in prompt


def test_memory_can_be_turned_off(tmp_path):
    config = Config.model_validate({"llm": {"model": "test"}})
    config.memory.path = tmp_path / "jarvis.db"
    assert {"remember", "forget"} <= {tool.name for tool in build_tools(config)}
    config.memory.about_user = False
    assert not {"remember", "forget"} & {tool.name for tool in build_tools(config)}
