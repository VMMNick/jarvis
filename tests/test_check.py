import asyncio

import pytest

from jarvis.check import check_model, placement
from jarvis.config import AppConfig, Config


def config(fake_ollama):
    app = AppConfig(title="Блокнот", path="C:/notepad.exe")
    return Config(llm=fake_ollama.config, apps={"notepad": app})


def test_check_reports_time_and_placement(fake_ollama, capsys):
    fake_ollama.say("Привіт")
    fake_ollama.call("system_info")
    asyncio.run(check_model(config(fake_ollama)))
    output = capsys.readouterr().out
    assert "повністю на відеокарті" in output
    assert "Увага" not in output


def test_check_warns_when_the_model_misses_the_function(fake_ollama, capsys):
    fake_ollama.say("Привіт")
    fake_ollama.say("Не знаю")
    asyncio.run(check_model(config(fake_ollama)))
    assert "Увага" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("share", "expected"),
    [(None, "невідоме"), (0, "на процесорі"), (0.6, "60%"), (1, "повністю на відеокарті")],
)
def test_placement(share, expected):
    class FakeLLM:
        async def gpu_share(self):
            return share

    assert expected in asyncio.run(placement(FakeLLM()))
