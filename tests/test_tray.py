import sys
import tkinter as tk

import pytest
from PIL import Image

from jarvis import icon, launcher
from jarvis.channels.view import State
from jarvis.widget import COLORS, Widget, place, shorten

SCREEN = (0, 0, 1920, 1040)


def test_widget_sits_above_the_taskbar_and_stays_on_screen():
    assert place(None, (300, 50), SCREEN, 16) == (1604, 974)
    # Кут, збережений на моніторі, якого вже немає.
    assert place((5000, 3000), (300, 50), SCREEN, 16) == (1620, 990)
    # Довга відповідь біля лівого верхнього краю.
    assert place((60, 40), (300, 90), SCREEN, 16) == (0, 0)


def test_long_answer_is_cut_at_a_word():
    text = shorten("слово " * 100)
    assert len(text) <= 161 and text.endswith("слово…")
    assert shorten("Готово.\n Далі") == "Готово. Далі"


@pytest.mark.parametrize("size", [16, 32, 64])
def test_every_state_has_its_own_icon(size):
    pictures = {icon.draw(size, color).tobytes() for color in COLORS.values()}
    assert set(COLORS) == set(State)
    assert len(pictures) == len(State)


def test_icon_file_matches_the_drawing():
    with Image.open(icon.FILE) as file:
        assert file.info["sizes"] == {(size, size) for size in icon.SIZES}
        file.size = (32, 32)
        assert file.convert("RGBA").tobytes() == icon.draw(32).tobytes()


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["pythonw.exe", "-m", "jarvis", "--tray", "--config", "c"], True),
        (["python.exe", "-m", "jarvis", "--config", "c", "--voice", "--pause"], True),
        (["pythonw.exe", "-m", "jarvis", "--settings"], False),
        (["python.exe", "-m", "jarvis"], False),
        (["notepad.exe", "--tray"], False),
    ],
)
def test_other_listeners_are_recognised(arguments, expected):
    assert launcher._is_voice(arguments) is expected


@pytest.fixture
def widget(tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"немає екрана: {error}")
    clicks = []
    yield Widget(root, "active", tmp_path / "data" / "widget.json", lambda: clicks.append(1))
    root.destroy()


def test_widget_appears_only_during_a_conversation(widget):
    widget.show(State.LISTENING)
    assert widget._visible and "Слухаю" in widget._label.cget("text")
    widget.show(State.SPEAKING, "Вітаю!")
    widget.show(State.READY)
    # Відповідь ще видно, доки її дочитують.
    assert widget._visible and widget._label.cget("text") == "Вітаю!"
    widget._settle()
    assert not widget._visible


def test_widget_modes(widget):
    widget.show(State.READY)
    widget._settle()
    widget.set_mode("always")
    assert widget._visible
    widget.set_mode("off")
    assert not widget._visible
    widget.show(State.SPEAKING, "Вітаю!")
    assert not widget._visible


def test_broken_position_file_is_ignored(widget, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")
    widget._position = path
    assert widget._load_corner() is None


@pytest.mark.skipif(sys.platform != "win32", reason="лише Windows")
def test_showing_the_widget_keeps_focus_elsewhere(widget):
    import ctypes

    before = ctypes.windll.user32.GetForegroundWindow()
    widget.show(State.SPEAKING, "Вітаю!")
    widget._root.update()
    assert ctypes.windll.user32.GetForegroundWindow() == before
