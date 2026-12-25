import shutil
from pathlib import Path

import pytest

from jarvis.adapt import adapt, installed_apps
from jarvis.config import load_config

PROJECT_CONFIG = Path(__file__).parent.parent / "config.toml"


@pytest.fixture
def path(tmp_path):
    return Path(shutil.copy(PROJECT_CONFIG, tmp_path / "config.toml"))


def having(*names):
    return lambda path: path.endswith(names)


def test_apps_missing_on_this_pc_are_removed(path):
    adapt(path, installed=having("explorer.exe", "notepad.exe"))
    assert set(load_config(path).apps) == {"explorer", "notepad"}


def test_only_one_browser_is_added():
    found = installed_apps({}, having("firefox.exe", "msedge.exe", "Telegram.exe"))
    assert set(found) == {"firefox", "telegram"}


def test_browser_from_the_config_is_kept():
    chrome = {"title": "Мій браузер", "path": r"D:\chrome.exe"}
    assert installed_apps({"chrome": chrome}, having("chrome.exe", "msedge.exe")) == {
        "chrome": chrome
    }


def test_models_for_a_pc_without_nvidia(path):
    adapt(path, "qwen3.5:2b", "small", "cpu", having("notepad.exe"))
    config = load_config(path)
    assert config.llm.model == "qwen3.5:2b"
    assert config.llm.timeout_seconds == 600
    assert (config.stt.model, config.stt.device, config.stt.compute_type) == (
        "small",
        "cpu",
        "int8",
    )
    # Коментарі й решта налаштувань лишаються.
    assert "# Утримуйте цю комбінацію" in path.read_text("utf-8")
    assert config.tts.pronounce["GitHub"] == "гітхаб"
