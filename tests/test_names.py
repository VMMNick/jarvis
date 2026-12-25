from pathlib import Path

import pytest

from jarvis.config import load_config
from jarvis.speech.names import restore_names

NAMES = load_config(Path(__file__).parents[1] / "config.toml").tts.pronounce


@pytest.mark.parametrize(
    "heard, meant",
    [
        ("Відкрий віяскот.", "Відкрий VS Code."),
        ("Відкрий вієс-код.", "Відкрий VS Code."),
        ("Відкривій есь код.", "Відкривій VS Code."),
        ("Відкривій Ескот.", "Відкривій VS Code."),
        ("Запусти кувсор.", "Запусти Cursor."),
        ("Запусти курсор, будь ласка", "Запусти Cursor, будь ласка"),
        ("Відкрий гугл хром", "Відкрий Google Chrome"),
        ("Відкрий візуал студія код", "Відкрий Visual Studio Code"),
    ],
)
def test_misheard_names_are_restored(heard, meant):
    assert restore_names(heard, NAMES) == meant


@pytest.mark.parametrize(
    "text",
    [
        "Який курс долара?",
        "Відкрий блокнот.",
        "Відкрий калькулятор",
        "Відкрий провідник і покажи документи",
        "Відкрий папку Завантаження",
        "Запусти Telegram",
        "Відкрий VS Code",
        "Відкрий новини про економіку",
        "Відкрий рахунки за комуналку",
        "Увімкни музику для роботи",
        "Вруби нічний режим",
        "Привіт, як справи?",
    ],
)
def test_other_words_stay(text):
    assert restore_names(text, NAMES) == text
