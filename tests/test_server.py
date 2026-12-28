import asyncio
import subprocess

import pytest

from jarvis import server
from jarvis.config import LLMConfig
from jarvis.llm import LLM, LLMError


@pytest.mark.parametrize(
    ("host", "ours"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:11434/", True),
        ("localhost", True),
        ("http://127.0.0.1:8080", False),
        ("http://192.168.1.5:11434", False),
    ],
)
def test_only_the_usual_local_ollama_is_started(host, ours):
    assert server.is_ours(host) is ours


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Тека Ollama, у якій програми лише записують, що їх запустили."""
    (tmp_path / "ollama app.exe").touch()
    (tmp_path / "ollama.exe").touch()
    monkeypatch.setattr(server, "folder", lambda: tmp_path)
    monkeypatch.setattr(server, "is_ours", lambda host: True)
    monkeypatch.setattr(server, "_PAUSE_SECONDS", 0.001)
    monkeypatch.setattr(server, "_FALLBACK_SECONDS", 0.05)
    monkeypatch.setattr(server, "_WAIT_SECONDS", 0.3)
    return tmp_path


@pytest.fixture
def runs(monkeypatch):
    names = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda command, **_: names.append((command[0].name, *command[1:]))
    )
    return names


def closed(fake_ollama, runs, opens_with):
    """Модель, що не відповідає, доки не запустять потрібну програму."""
    llm = LLM(fake_ollama.config)
    for name in ("list", "chat"):
        real = getattr(llm._client, name)

        async def call(*args, real=real, **options):
            if not any(run[0] == opens_with for run in runs):
                raise ConnectionError
            return await real(*args, **options)

        setattr(llm._client, name, call)
    return llm


APP = ("ollama app.exe", "--hide", "--fast-startup")


def test_closed_ollama_starts_with_jarvis(fake_ollama, home, runs):
    asyncio.run(closed(fake_ollama, runs, "ollama app.exe").check())
    assert runs == [APP]


def test_running_ollama_is_left_alone(fake_ollama, home, runs):
    asyncio.run(LLM(fake_ollama.config).check())
    assert runs == []


def test_server_is_started_directly_when_the_app_does_not_help(fake_ollama, home, runs):
    asyncio.run(closed(fake_ollama, runs, "ollama.exe").check())
    assert runs == [APP, ("ollama.exe", "serve")]


def test_ollama_closed_during_work_is_started_again(fake_ollama, home, runs):
    fake_ollama.say("Вітаю!")
    llm = closed(fake_ollama, runs, "ollama app.exe")
    message = asyncio.run(llm.chat([{"role": "user", "content": "Привіт"}], []))
    assert message.content == "Вітаю!" and runs == [APP]


def test_two_requests_start_it_once(fake_ollama, home, runs):
    llm = closed(fake_ollama, runs, "ollama app.exe")

    async def both():
        await asyncio.gather(llm.check(), llm.check())

    asyncio.run(both())
    assert runs == [APP]


def test_failure_says_what_to_do(fake_ollama, home, runs, monkeypatch):
    llm = closed(fake_ollama, runs, "інша програма")
    with pytest.raises(LLMError, match="вручну"):
        asyncio.run(llm.check())
    monkeypatch.setattr(server, "folder", lambda: None)
    with pytest.raises(LLMError, match=r"ollama\.com"):
        asyncio.run(llm.check())


def test_ollama_on_another_computer_is_not_started(runs):
    llm = LLM(LLMConfig(model="test:4b", host="http://127.0.0.1:1"))
    with pytest.raises(LLMError, match="не відповідає"):
        asyncio.run(llm.check())
    assert runs == []
