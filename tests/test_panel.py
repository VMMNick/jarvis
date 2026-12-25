import shutil
import tkinter
from pathlib import Path

import pytest

from jarvis.config import load_config

PROJECT_CONFIG = Path(__file__).parent.parent / "config.toml"


@pytest.fixture
def panel(tmp_path, fake_ollama):
    from jarvis.panel import Panel

    path = Path(shutil.copy(PROJECT_CONFIG, tmp_path / "config.toml"))
    config = load_config(path)
    config.llm.host = fake_ollama.config.host
    try:
        window = Panel(path, config)
    except tkinter.TclError as error:
        pytest.skip(f"немає екрана: {error}")
    window.withdraw()
    yield window
    window.destroy()


def test_saving_untouched_window_keeps_the_file(panel):
    source = panel._path.read_bytes()
    assert panel.save()
    assert panel._path.read_bytes() == source


def test_edits_reach_the_config(panel):
    panel._voice.set("Олекса")
    panel._stt_model.set("Whisper large-v2 (відеокарта)")
    panel._device.set("Процесор")
    panel._think.select()
    panel._local.insert("1.0", "http://localhost:3000/\n")
    panel._pronounce.add("Steam", "стім")
    panel._apps.add("Telegram", r'"C:\Apps\Telegram.exe"')
    panel._apps._remove(panel._apps._rows[0])
    assert panel.save()

    config = load_config(panel._path)
    assert config.tts.voice == "uk_UA-oleksa-high"
    assert (config.stt.model, config.stt.device, config.stt.compute_type) == (
        "large-v2",
        "cpu",
        "int8",
    )
    assert config.llm.think is True
    assert config.web.allow_local == ["localhost:3000"]
    assert config.tts.pronounce["Steam"] == "стім"
    assert config.apps["telegram"].path == r"C:\Apps\Telegram.exe"
    assert "vscode" not in config.apps


def test_incomplete_row_is_reported_and_not_saved(panel):
    source = panel._path.read_bytes()
    panel._apps.add("Без шляху", "")
    assert not panel.save()
    assert "Без шляху" in panel._status.cget("text")
    assert panel._path.read_bytes() == source


def test_value_unknown_to_the_window_survives(panel):
    from jarvis.panel import Choice

    choice = Choice(panel, {"Перша": "a"}, "власна")
    assert choice.value() == "власна"
