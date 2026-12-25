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


def test_quick_check_rejects_settings_this_version_cannot_read(tmp_path, monkeypatch, capsys):
    pytest.importorskip("pystray")
    from jarvis import check

    path = tmp_path / "config.toml"
    monkeypatch.setattr("sys.argv", ["check", "--quick", "--config", str(path)])
    path.write_text('[llm]\nmodel = "a"\n', encoding="utf-8")
    assert check.main() == 0
    path.write_text('[llm]\nmodel = "a"\nunknown = 1\n', encoding="utf-8")
    assert check.main() == 1
    assert capsys.readouterr().err.count("\n") == 1
