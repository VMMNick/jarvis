"""Розширені параметри з вікна налаштувань справді змінюють поведінку."""

import asyncio
from pathlib import Path

import numpy as np
import pytest

from jarvis import autostart
from jarvis.channels.voice import VoiceChannel
from jarvis.character import describe
from jarvis.config import AppConfig, AssistantConfig, Config, LLMConfig, ToolsConfig, VoiceConfig
from jarvis.core import Assistant
from jarvis.executor import Executor
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.settings import join_arguments, split_arguments
from jarvis.tools import build_tools


def test_default_character_leaves_the_prompt_alone():
    assert describe(AssistantConfig()) == ""


def test_character_reaches_the_model(fake_ollama):
    fake_ollama.say("Привіт")
    character = AssistantConfig(name="Коля", formal=False, instructions="Жартуй.")
    assistant = Assistant(LLM(fake_ollama.config), Executor([]), Memory(":memory:"), 6, character)
    asyncio.run(assistant.ask("Привіт", "console", None))
    prompt = fake_ollama.requests[0]["messages"][0]["content"]
    assert all(part in prompt for part in ("Коля", "на «ти»", "Жартуй."))


def test_tools_can_be_switched_off_or_ask():
    config = Config(
        llm=LLMConfig(model="a"),
        apps={"x": AppConfig(title="X", path="x")},
        tools=ToolsConfig(off=["check_url", "колишня"], ask=["open_app"]),
    )
    tools = {tool.name: tool for tool in build_tools(config)}
    assert "check_url" not in tools
    assert tools["open_app"].dangerous
    assert not tools["system_info"].dangerous


def test_model_limits_are_sent(fake_ollama):
    fake_ollama.say("Так")
    config = fake_ollama.config.model_copy(update={"max_tokens": 256, "keep_alive_minutes": 5})
    asyncio.run(LLM(config).chat([{"role": "user", "content": "?"}], []))
    request = fake_ollama.requests[0]
    assert request["options"]["num_predict"] == 256
    assert request["keep_alive"] == "5m"


@pytest.mark.parametrize(("mode", "presses"), [("hold", 1), ("toggle", 2)])
def test_recording_ends_as_the_mode_says(mode, presses):
    class Microphone:
        stopped_after = None

        def start(self):
            pass

        def stop(self):
            Microphone.stopped_after = pressed
            return np.zeros(0, dtype=np.float32)

    pressed = 0

    async def scenario():
        nonlocal pressed
        channel = VoiceChannel(None, Microphone(), None, None, config=VoiceConfig(mode=mode))
        task = asyncio.create_task(channel.run())
        for _ in range(presses):
            pressed += 1
            channel.key_down()
            await asyncio.sleep(0.01)
            channel.key_up()
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(scenario())
    assert Microphone.stopped_after == presses


def test_only_old_history_is_deleted():
    memory = Memory(":memory:")
    for days in (0, 10):
        memory.log_tool("voice", f"день_{days}", {}, "ok", "")
        memory._db.execute(
            "UPDATE tool_log SET created_at = datetime('now', ?) WHERE tool = ?",
            (f"-{days} days", f"день_{days}"),
        )
    memory.delete(older_than_days=7)
    assert [row[1] for row in memory.recent_tools(10)] == ["день_0"]
    memory.delete()
    assert memory.recent_tools(10) == []


@pytest.mark.parametrize("arguments", [[], ["-n", r"C:\Мої файли\a.txt"], ["--x=1", ""]])
def test_arguments_survive_the_window(arguments):
    assert split_arguments(join_arguments(arguments)) == arguments


def test_autostart_command_names_this_config():
    command = autostart.command(Path("config.toml"))
    assert "--tray" in command
    assert str(Path("config.toml").resolve()) in command


@pytest.mark.skipif(not autostart.available(), reason="лише Windows")
def test_autostart_can_be_switched(tmp_path, monkeypatch):
    import winreg

    monkeypatch.setattr(autostart, "_KEY", r"Software\JarvisTest")
    path = tmp_path / "config.toml"
    try:
        assert not autostart.enabled(path)
        autostart.enable(path)
        assert autostart.enabled(path)
        assert not autostart.enabled(tmp_path / "інший.toml")
        autostart.disable()
        autostart.disable()
        assert not autostart.enabled(path)
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\JarvisTest")
