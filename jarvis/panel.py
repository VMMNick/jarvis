"""Вікно налаштувань: python -m jarvis --settings"""

import asyncio
import itertools
import logging
import os
import queue
import shutil
import sqlite3
import subprocess
import threading
import tomllib
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk
from pydantic import ValidationError

from jarvis import __version__, autostart, launcher, update, vault, windows
from jarvis.config import Config, LLMConfig, ScenarioConfig, StepConfig, TTSConfig, load_config
from jarvis.executor import Executor, Tool, ToolArgs, ToolError
from jarvis.icon import FILE as ICON
from jarvis.memory import Memory
from jarvis.scenarios import ACTIONS, NAME, problem
from jarvis.settings import (
    app_key,
    hotkey_from_keys,
    hotkey_title,
    join_arguments,
    local_addresses,
    save,
    split_arguments,
    with_defaults,
)
from jarvis.store import Store
from jarvis.tools import all_tools, build_tools, home, mail
from jarvis.tools.calendar import Calendars, clean_address
from jarvis.tools.profile import MAX_TOTAL
from jarvis.tools.profile import problem as fact_problem
from jarvis.windows import is_known_folder

VOICES = {
    "Остап (природний)": "holos-ostap",
    "Данило (природний)": "holos-danylo",
    "Соломія (природний)": "holos-solomiia",
    "Дарина (природний)": "holos-daryna",
    "Тетяна": "uk_UA-tetiana-high",
    "Олекса": "uk_UA-oleksa-high",
    "Микита": "uk_UA-mykyta-high",
    "Лада (найшвидший)": "uk_UA-lada-medium",
}
SPEECH_MODELS = {
    "Українська (процесор)": "parakeet-uk",
    "Whisper turbo (відеокарта)": "turbo",
    "Whisper large-v2 (відеокарта)": "large-v2",
    "Whisper small (процесор)": "small",
}
DEVICES = {"Відеокарта NVIDIA": "cuda", "Процесор": "cpu"}
LANGUAGES = {"Українська": "uk", "Англійська": "en", "Польська": "pl", "Німецька": "de"}
PRECISIONS = {
    "Економна (int8)": "int8",
    "Збалансована (int8_float32)": "int8_float32",
    "Висока (float16)": "float16",
    "Найвища (float32)": "float32",
}
WAKE_SENSITIVITIES = {"Низька": "low", "Звичайна": "normal", "Висока": "high"}
HOTKEY_MODES = {"Утримувати": "hold", "Натиснути двічі": "toggle"}
LENGTHS = {"Якнайкоротші": "short", "Звичайні": "normal", "Докладні": "detailed"}
FORMS = {"На «ви»": True, "На «ти»": False}
ALLOW, ASK, OFF = "Дозволено", "Питати", "Вимкнено"
THEMES = {"Як у Windows": "system", "Світла": "light", "Темна": "dark"}
SCALES = {f"{percent}%": percent / 100 for percent in (80, 90, 100, 110, 125, 150)}
KEEP_DAYS = {"Завжди": 0, "Тиждень": 7, "Місяць": 30, "Рік": 365}
ANSWER_LIMITS = {"Без обмеження": 0, "256 токенів": 256, "512 токенів": 512, "1024 токени": 1024}
KEEP_ALIVE = {"Не тримати": 0, "5 хвилин": 5, "30 хвилин": 30, "2 години": 120, "Добу": 1440}
DEFAULT_DEVICE = {"Типовий у Windows": ""}
WIDGET_MODES = {
    "Лише під час розмови": "active",
    "Завжди на екрані": "always",
    "Не показувати": "off",
}
STEP_KINDS = {action.title: key for key, action in ACTIONS.items()}
# Заготовки, які користувач змінює під себе.
SCENARIO_TEMPLATES = {
    "Порожній": ("", [("open_app", "")]),
    "Робочий режим": (
        "Робочий режим",
        [("open_app", "VS Code"), ("open_app", "Chrome"), ("volume", "30")],
    ),
    "Доброго ранку": (
        "Доброго ранку",
        [("say", "Доброго ранку!"), ("weather", ""), ("reminders", "")],
    ),
    "Відпочинок": ("Відпочинок", [("open_website", "https://youtube.com"), ("volume", "50")]),
    "Кінець роботи": ("Кінець роботи", [("close_app", "VS Code"), ("shutdown", "")]),
}
ADD_SCENARIO = "Додати сценарій"
RECORD_SECONDS = 3
CALENDAR_SETTINGS = "https://calendar.google.com/calendar/r/settings"
MAIL_PASSWORDS = "https://myaccount.google.com/apppasswords"
HOME_ASSISTANT = "https://www.home-assistant.io/installation/"
JOURNAL_LINES = 100

SAMPLE = "Привіт! Я Джарвіс. Так звучатиме мій голос."

MUTED = ("gray40", "gray65")
CARD = ("gray95", "gray17")
ERROR = ("#b3261e", "#ff8a80")
# Колір кожного розділу: білий текст на ньому читається, а другий відтінок видно на темному.
ACCENTS = {
    "Характер": ("#8a3fa8", "#cf8fe6"),
    "Голос": ("#1f6aa5", "#6db3e8"),
    "Розпізнавання": ("#0f766e", "#4fc4b8"),
    "Уміння": ("#4f55c0", "#a0a5f5"),
    "Сценарії": ("#5c6818", "#b9c95c"),
    "Програми": ("#b4500f", "#f0a064"),
    "Погода й файли": ("#0e7490", "#5cc3de"),
    "Календар і пошта": ("#7a5230", "#d6ab86"),
    "Розумний дім": ("#9a3b26", "#ef9a84"),
    "Сайти": ("#2f7a3b", "#7bcb88"),
    "Мовна модель": ("#a8326e", "#ee8fbd"),
    "Пам'ять": ("#8a6100", "#dfb24e"),
    "Система": ("#52606d", "#a5b4c3"),
}
PERMISSION_COLORS = {ALLOW: "#2f7a3b", ASK: "#96610a", OFF: "#a63a35"}
# Стільки рядків тексту вміщує картка поруч із полем керування.
HINT_WIDTH = 330

log = logging.getLogger(__name__)


class Choice(ctk.CTkOptionMenu):
    """Список, де видно зрозумілу назву, а зберігається значення з config.toml."""

    def __init__(self, master, options: Mapping[str, Any], value: Any, command=None) -> None:
        super().__init__(master, width=230, dynamic_resizing=False, command=command)
        self.set_options(options, value)

    def set_options(self, options: Mapping[str, Any], value: Any) -> None:
        # Значення, вписане в config.toml вручну, не губимо.
        self._choices = dict(options)
        if value not in self._choices.values():
            self._choices[str(value)] = value
        self.configure(values=list(self._choices))
        self.set(next(title for title, item in self._choices.items() if item == value))

    def value(self) -> Any:
        return self._choices[self.get()]


class Permission(ctk.CTkSegmentedButton):
    """Дозвіл для вміння: колір вибраного видно, не читаючи напису."""

    def set(self, value: str, **options) -> None:
        color = PERMISSION_COLORS[value]
        self.configure(selected_color=color, selected_hover_color=color)
        super().set(value, **options)


class Slider(ctk.CTkFrame):
    """Повзунок із підписаним значенням."""

    def __init__(
        self,
        master,
        low: float,
        high: float,
        step: float,
        value: float,
        show: Callable[[float], str],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._whole = isinstance(step, int)
        self._show = show
        # Межі розширюємо, якщо в config.toml уже стоїть незвичне значення.
        low, high = min(low, value), max(high, value)
        self._label = ctk.CTkLabel(self, width=64, anchor="e")
        self._slider = ctk.CTkSlider(
            self,
            from_=low,
            to=high,
            width=166,
            number_of_steps=max(1, round((high - low) / step)),
            command=lambda _: self._refresh(),
        )
        self._slider.pack(side="left")
        self._label.pack(side="left")
        self._slider.set(value)
        self._refresh()

    def value(self) -> float:
        value = self._slider.get()
        return round(value) if self._whole else round(value, 2)

    def _refresh(self) -> None:
        self._label.configure(text=self._show(self.value()))


def _darker(color: str) -> str:
    return "#" + "".join(f"{int(color[i : i + 2], 16) * 4 // 5:02x}" for i in (1, 3, 5))


def _tint(widget, accent: tuple[str, str]) -> None:
    """Фарбує поля керування всередині widget у колір розділу."""
    color, light = accent
    hover = _darker(color)
    match widget:
        case Rows():
            widget.accent = accent
        case Steps():
            widget.tint(accent)
        case ctk.CTkOptionMenu():
            widget.configure(fg_color=color, button_color=hover, button_hover_color=hover)
        case ctk.CTkSwitch():
            widget.configure(progress_color=accent)
        case ctk.CTkSlider():
            widget.configure(progress_color=accent, button_color=accent, button_hover_color=light)
        case ctk.CTkButton() if widget.cget("fg_color") != "transparent":
            widget.configure(fg_color=color, hover_color=hover)
        case ctk.CTkSegmentedButton():
            return  # його кнопки мають власні кольори
    for child in widget.winfo_children():
        _tint(child, accent)


class HotkeyButton(ctk.CTkButton):
    """Натисніть кнопку, потім потрібну комбінацію."""

    def __init__(self, master, value: str, report: Callable[[str], None]) -> None:
        super().__init__(master, width=230, command=self._listen)
        self._value, self._report = value, report
        self._pressed: set[str] = set()
        self._listening = False
        self.bind("<KeyPress>", self._press)
        self.bind("<KeyRelease>", lambda event: self._pressed.discard(event.keysym))
        self.bind("<FocusOut>", lambda _: self._finish())
        self._finish()

    def value(self) -> str:
        return self._value

    def _listen(self) -> None:
        self._pressed.clear()
        self._listening = True
        self.configure(text="Натисніть клавіші…")
        self.focus_set()

    def _press(self, event) -> str | None:
        if not self._listening:
            return None
        if event.keysym == "Escape":
            self._finish()
            return "break"
        self._pressed.add(event.keysym)
        if event.keysym.endswith(("_L", "_R")):
            return "break"
        if combination := hotkey_from_keys(self._pressed):
            self._value = combination
            self._finish()
            self._report("")
        else:
            self._report("Підійдуть F1–F12, Insert або Пробіл разом із Ctrl.")
        self._pressed.clear()
        return "break"

    def _finish(self) -> None:
        self._listening = False
        self.configure(text=hotkey_title(self._value))


class Rows(ctk.CTkFrame):
    """Редагований список рядків: програми або вимова назв. Шлях завжди в другому полі."""

    def __init__(
        self, master, hints: tuple[str, ...], widths: tuple[int, ...], browse=False
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._hints, self._widths, self._browse = hints, widths, browse
        self._rows: list[tuple[ctk.CTkFrame, str, list[ctk.CTkEntry]]] = []
        self.accent: tuple[str, str] | None = None

    def add(self, *texts: str, key: str = "") -> None:
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=3)
        entries = []
        for hint, width, text in itertools.zip_longest(self._hints, self._widths, texts):
            entry = ctk.CTkEntry(row, width=width, placeholder_text=hint)
            if text:
                entry.insert(0, text)
            entry.pack(side="left", padx=(0, 8))
            entries.append(entry)
        item = (row, key, entries)
        if self._browse:
            ctk.CTkButton(
                row, text="Огляд…", width=70, command=lambda: self._pick(entries[1])
            ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            row,
            text="✕",
            width=30,
            fg_color="transparent",
            text_color=MUTED,
            hover_color=("gray80", "gray30"),
            command=lambda: self._remove(item),
        ).pack(side="left")
        self._rows.append(item)
        if self.accent:
            _tint(row, self.accent)

    def rows(self) -> list[tuple[str, ...]]:
        """(ключ, поля...) без порожніх рядків."""
        rows = [
            (key, *(entry.get().strip() for entry in entries)) for _, key, entries in self._rows
        ]
        return [row for row in rows if any(row[1:])]

    def _remove(self, item) -> None:
        self._rows.remove(item)
        item[0].destroy()

    def _pick(self, entry: ctk.CTkEntry) -> None:
        if path := pick_program():
            entry.delete(0, "end")
            entry.insert(0, path)


class Steps(ctk.CTkFrame):
    """Дії сценарію по черзі: що зробити й, якщо треба, з чим."""

    def __init__(self, master) -> None:
        super().__init__(master, fg_color="transparent")
        self._rows: list[tuple[ctk.CTkFrame, Choice, ctk.CTkEntry]] = []
        self._accent: tuple[str, str] | None = None

    def add(self, do: str = "open_app", value: str = "") -> None:
        row = ctk.CTkFrame(self, fg_color="transparent")
        # Поле ховається, а кнопки лишаються на місці.
        row.grid_columnconfigure(1, minsize=268)
        entry = ctk.CTkEntry(row, width=260)
        kinds = STEP_KINDS
        if not do.startswith("home_") and not home.connected():
            kinds = {name: key for name, key in kinds.items() if not key.startswith("home_")}
        choice = Choice(row, kinds, do, command=lambda _: self._match(choice, entry))
        self._match(choice, entry)
        if value:
            entry.insert(0, value)
        item = (row, choice, entry)
        choice.grid(row=0, column=0, padx=(0, 8))
        for column, (text, command) in enumerate(
            (("↑", self._raise), ("✕", self._remove)), start=2
        ):
            ctk.CTkButton(
                row,
                text=text,
                width=30,
                fg_color="transparent",
                text_color=MUTED,
                hover_color=("gray80", "gray30"),
                command=lambda command=command: command(item),
            ).grid(row=0, column=column)
        row.pack(anchor="w", pady=3)
        self._rows.append(item)
        if self._accent:
            _tint(row, self._accent)

    def tint(self, accent: tuple[str, str]) -> None:
        self._accent = accent

    def values(self) -> list[dict[str, str]]:
        return [
            {
                "do": choice.value(),
                "value": entry.get().strip() if ACTIONS[choice.value()].field else "",
            }
            for _, choice, entry in self._rows
        ]

    def _match(self, choice: Choice, entry: ctk.CTkEntry) -> None:
        action = ACTIONS[choice.value()]
        if action.field:
            entry.configure(placeholder_text=action.hint)
            entry.grid(row=0, column=1, sticky="w")
        else:
            entry.grid_remove()

    def _raise(self, item) -> None:
        index = self._rows.index(item)
        if index:
            above = self._rows[index - 1]
            self._rows[index - 1], self._rows[index] = item, above
            item[0].pack(before=above[0], anchor="w", pady=3)

    def _remove(self, item) -> None:
        self._rows.remove(item)
        item[0].destroy()


class ScenarioCard(ctk.CTkFrame):
    """Один сценарій: назва, інші фрази, дії."""

    def __init__(
        self,
        master,
        scenario: ScenarioConfig | None,
        test: Callable[["ScenarioCard"], None],
        remove: Callable[["ScenarioCard"], None],
    ) -> None:
        super().__init__(master, fg_color=CARD)
        self._name = self._field("Назва", "Скажіть її, щоб запустити", scenario and scenario.name)
        phrases = ", ".join(scenario.phrases) if scenario else ""
        self._phrases = self._field("Інші фрази", "Через кому, необов'язково", phrases)
        self.steps = Steps(self)
        self.steps.pack(fill="x", padx=16, pady=(6, 0))
        for step in scenario.steps if scenario else ():
            self.steps.add(step.do, step.value)
        line = ctk.CTkFrame(self, fg_color="transparent")
        line.pack(fill="x", padx=16, pady=(8, 16))
        ctk.CTkButton(line, text="Додати дію", width=120, command=self.steps.add).pack(side="left")
        self.test = ctk.CTkButton(line, text="Спробувати", width=120, command=lambda: test(self))
        self.test.pack(side="left", padx=8)
        ctk.CTkButton(
            line,
            text="Видалити сценарій",
            width=140,
            fg_color="transparent",
            text_color=MUTED,
            hover_color=("gray80", "gray30"),
            command=lambda: remove(self),
        ).pack(side="right")

    def values(self) -> dict[str, Any]:
        phrases = (phrase.strip() for phrase in self._phrases.get().split(","))
        return {
            "name": self._name.get().strip(),
            "phrases": [phrase for phrase in phrases if phrase],
            "steps": self.steps.values(),
        }

    def _field(self, title: str, hint: str, text: str | None) -> ctk.CTkEntry:
        line = ctk.CTkFrame(self, fg_color="transparent")
        line.pack(fill="x", padx=16, pady=(12 if title == "Назва" else 6, 0))
        ctk.CTkLabel(line, text=title, width=90, anchor="w").pack(side="left")
        entry = ctk.CTkEntry(line, width=408, placeholder_text=hint)
        if text:
            entry.insert(0, text)
        entry.pack(side="left")
        return entry


def _use_icon(window: ctk.CTk) -> None:
    if os.name != "nt":
        return
    import ctypes

    # Без власного ідентифікатора панель завдань показала б іконку Python.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jarvis.Settings")
    window.iconbitmap(default=str(ICON))


def pick_program() -> str:
    path = filedialog.askopenfilename(
        title="Виберіть програму", filetypes=[("Програми", "*.exe"), ("Усі файли", "*.*")]
    )
    return os.path.normpath(path) if path else ""


class InvalidSettings(Exception):
    """Поле заповнено неправильно; текст показуємо користувачеві."""


class Panel(ctk.CTk):
    def __init__(self, path: Path, config: Config) -> None:
        super().__init__()
        self.title("Налаштування Jarvis")
        _use_icon(self)
        self.geometry("900x700")
        self.minsize(860, 520)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind_all("<Control-KeyPress>", _shortcut_in_any_layout, add=True)

        self._path = path
        self._results: queue.Queue[Callable[[], None]] = queue.Queue()
        self._pages: dict[str, ctk.CTkScrollableFrame] = {}
        self._buttons: dict[str, ctk.CTkButton] = {}
        self._speaker: tuple[tuple[TTSConfig, str], Any] | None = None
        self._stop_speaking = threading.Event()

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._footer()
        _apply_theme(config.ui.theme, config.ui.scale)
        self._config = config
        self._saved: dict[str, Any] = {}
        # Усе з відновленої копії або типових значень, доки його не збережено.
        self._draft: dict[str, Any] = {}
        # Факти про користувача, показані на сторінці «Пам'ять»: вони живуть у базі.
        self._known_facts: list[str] = []
        self._sidebar = ctk.CTkFrame(self, width=180, corner_radius=0)
        self._sidebar.grid(row=0, column=0, rowspan=2, sticky="ns")
        ctk.CTkLabel(self._sidebar, text="Jarvis", font=ctk.CTkFont(size=22, weight="bold")).pack(
            anchor="w", padx=20, pady=(20, 16)
        )
        for title in _PAGES:
            self._buttons[title] = self._page_button(title)
        self.show(next(iter(_PAGES)))
        self._poll()

    def _open_page(self, title: str) -> None:
        """Будує сторінку, коли її відкривають уперше: так вікно з'являється одразу."""
        build, values = _PAGES[title]
        build(self, self._config)
        _tint(self._pages[title], ACCENTS[title])
        if not self._draft:
            # Значення саме з полів: повзунок міг округлити число з config.toml.
            self._saved |= values(self)

    # Сторінки

    def _character_page(self, config: Config) -> None:
        page = self._page("Характер")
        self._name = ctk.CTkEntry(
            self._row(page, "Ваше ім'я", "Як Jarvis звертатиметься до вас."),
            width=230,
            placeholder_text="Не вказано",
        )
        if config.assistant.name:
            self._name.insert(0, config.assistant.name)
        self._formal = Choice(self._row(page, "Звертання"), FORMS, config.assistant.formal)
        self._length = Choice(
            self._row(page, "Відповіді", "Докладні довше озвучувати."),
            LENGTHS,
            config.assistant.length,
        )
        for widget in (self._name, self._formal, self._length):
            widget.pack()
        card = self._card(
            page,
            "Власні правила",
            "Напишіть звичайними словами, як Jarvis має поводитися. "
            "Наприклад: «Жартуй» або «Я живу у Львові». Довгі правила можуть плутати модель.",
        )
        self._instructions = self._textbox(card, config.assistant.instructions, 150)

    def _voice_page(self, config: Config) -> None:
        page = self._page("Голос")
        self._hotkey = HotkeyButton(
            self._row(page, "Клавіші для розмови", "Клацніть і натисніть нову комбінацію."),
            config.voice.hotkey,
            lambda text: self._say(text, error=True),
        )
        self._mode = Choice(
            self._row(page, "Як говорити", "Утримувати клавіші або натиснути до і після фрази."),
            HOTKEY_MODES,
            config.voice.mode,
        )
        self._wake = self._switch(
            self._row(
                page,
                "Відгукуватися на «Hey Jarvis»",
                "Мікрофон буде ввімкнений постійно, але звук не покидає ПК і не зберігається.",
            ),
            config.voice.wake,
        )
        self._sensitivity = Choice(
            self._row(
                page,
                "Чутливість до «Hey Jarvis»",
                "Вища, якщо Jarvis вас не чує, нижча, якщо озивається без потреби.",
            ),
            WAKE_SENSITIVITIES,
            config.voice.wake_sensitivity,
        )
        self._max_seconds = Slider(
            self._row(page, "Найдовша фраза", "Після цього запис зупиняється сам."),
            5,
            120,
            5,
            config.voice.max_seconds,
            "{:.0f} с".format,
        )
        self._speak = self._switch(
            self._row(page, "Озвучувати відповіді", "Вимкніть, щоб лише читати їх на екрані."),
            config.voice.speak,
        )
        self._voice = Choice(
            self._row(page, "Голос", "Новий голос один раз завантажиться з інтернету."),
            VOICES,
            config.tts.voice,
        )
        self._speed = Slider(
            self._row(page, "Швидкість мовлення"),
            0.5,
            2.0,
            0.05,
            config.tts.speed,
            "{:.2f}×".format,
        )
        self._volume = Slider(
            self._row(page, "Гучність"), 0.0, 1.0, 0.05, config.tts.volume, "{:.0%}".format
        )
        self._tts = config.tts
        self._preview = ctk.CTkButton(
            self._row(page, "Перевірка", "Прочитає коротку фразу з вибраними налаштуваннями."),
            text="Прослухати",
            width=230,
            command=self._listen,
        )
        self._speakers = Choice(self._row(page, "Динаміки"), DEFAULT_DEVICE, config.voice.speakers)
        self._microphone = Choice(
            self._row(page, "Мікрофон"), DEFAULT_DEVICE, config.voice.microphone
        )
        self._record = ctk.CTkButton(
            self._row(
                page,
                "Перевірка мікрофона",
                f"Запише {RECORD_SECONDS} секунди й одразу відтворить. Запис не зберігається.",
            ),
            text="Записати",
            width=230,
            command=self._test_microphone,
        )
        for widget in (
            self._hotkey,
            self._mode,
            self._wake,
            self._sensitivity,
            self._max_seconds,
            self._speak,
            self._voice,
            self._speed,
            self._volume,
            self._preview,
            self._speakers,
            self._microphone,
            self._record,
        ):
            widget.pack()
        self._load_devices()

        card = self._card(
            page, "Вимова назв", "Як читати іноземні слова. Решту Jarvis читає по літерах."
        )
        self._pronounce = Rows(card, ("Як пишеться", "Як вимовляти"), (230, 230))
        for name, spoken in config.tts.pronounce.items():
            self._pronounce.add(name, spoken)
        self._pronounce.pack(fill="x", padx=16)
        self._add_button(card, "Додати слово", self._pronounce.add)

    def _speech_page(self, config: Config) -> None:
        page = self._page("Розпізнавання")
        self._stt_model = Choice(
            self._row(
                page,
                "Модель",
                "Українська точніша для звичайної мови, але решта параметрів сторінки не для неї. "
                "Whisper можна підказати свої слова.",
            ),
            SPEECH_MODELS,
            config.stt.model,
        )
        self._device = Choice(
            self._row(
                page,
                "Де розпізнавати",
                "Лише для моделей Whisper: на процесорі вони значно повільніші.",
            ),
            DEVICES,
            config.stt.device,
        )
        self._precision = Choice(
            self._row(page, "Точність обчислень", "Вища займає більше пам'яті."),
            PRECISIONS,
            config.stt.compute_type,
        )
        self._device.configure(command=self._match_precision)
        self._language = Choice(self._row(page, "Мова команд"), LANGUAGES, config.stt.language)
        self._beam = Slider(
            self._row(
                page, "Ретельність", "Скільки варіантів фрази порівнювати. Більше повільніше."
            ),
            1,
            10,
            1,
            config.stt.beam_size,
            "{:.0f}".format,
        )
        for widget in (self._stt_model, self._device, self._precision, self._language, self._beam):
            widget.pack()
        card = self._card(
            page,
            "Приклади ваших команд",
            "Підказка лише для моделей Whisper: команди й назви, які вони погано розуміють.",
        )
        self._prompt = self._textbox(card, config.stt.prompt, 150)

    def _tools_page(self, config: Config) -> None:
        page = self._page("Уміння")
        ctk.CTkLabel(
            page,
            text="«Питати» означає, що Jarvis щоразу попросить дозволу. "
            "Вимкнених умінь модель не бачить.",
            text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 6))
        self._tools: dict[str, Permission] = {}
        tools = _known_tools(config)
        # Такі функції питають завжди; ті, що вирішують за аргументами, можна й дозволити.
        self._dangerous = {tool.name for tool in tools if tool.dangerous is True}
        for tool in sorted(tools, key=lambda tool: tool.title or tool.name):
            hint = ""
            if tool.name in self._dangerous:
                hint = "Завжди з підтвердженням."
            elif tool.dangerous:
                hint = "Небезпечні дії завжди з підтвердженням."
            switch = Permission(
                self._row(page, tool.title or tool.name, hint),
                values=[ASK, OFF] if tool.name in self._dangerous else [ALLOW, ASK, OFF],
            )
            if tool.name in config.tools.off:
                switch.set(OFF)
            else:
                asks = tool.name in self._dangerous or tool.name in config.tools.ask
                switch.set(ASK if asks else ALLOW)
            switch.pack()
            self._tools[tool.name] = switch

    def _scenarios_page(self, config: Config) -> None:
        page = self._page("Сценарії")
        ctk.CTkLabel(
            page,
            text="Одна фраза виконує кілька дій по черзі. Скажіть «Увімкни робочий режим» "
            "або просто назву. Щоб увімкнути музику, додайте «Відкрити сайт» із посиланням "
            "на відео чи плейлист YouTube.",
            text_color=MUTED,
            wraplength=620,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 6))
        self._cards: list[ScenarioCard] = []
        self._cards_frame = ctk.CTkFrame(page, fg_color="transparent")
        self._cards_frame.pack(fill="x")
        for scenario in config.scenarios:
            self._add_card(scenario)
        self._templates = ctk.CTkOptionMenu(
            page, width=230, values=list(SCENARIO_TEMPLATES), command=self._add_template
        )
        self._templates.set(ADD_SCENARIO)
        self._templates.pack(anchor="w", padx=8, pady=(8, 16))

    def _add_card(self, scenario: ScenarioConfig | None) -> ScenarioCard:
        card = ScenarioCard(self._cards_frame, scenario, self._try_scenario, self._remove_card)
        card.pack(fill="x", padx=8, pady=4)
        _tint(card, ACCENTS["Сценарії"])
        self._cards.append(card)
        return card

    def _add_template(self, title: str) -> None:
        self._templates.set(ADD_SCENARIO)
        name, steps = SCENARIO_TEMPLATES[title]
        steps = [{"do": do, "value": value} for do, value in steps]
        # Порожня назва дозволена лише тут, до збереження.
        self._add_card(ScenarioConfig.model_construct(name=name, phrases=[], steps=[]))
        for step in steps:
            self._cards[-1].steps.add(**step)

    def _remove_card(self, card: ScenarioCard) -> None:
        self._cards.remove(card)
        card.destroy()

    def _scenarios_values(self) -> dict[str, Any]:
        return {"scenarios": [card.values() for card in self._cards]}

    def _try_scenario(self, card: ScenarioCard) -> None:
        scenario = card.values()
        try:
            _check_scenarios([scenario])
        except InvalidSettings as error:
            self._say(str(error), error=True)
            return
        # Решта налаштувань збережені: незбережене на інших сторінках тут не діє.
        config = self._config.model_copy(
            update={"scenarios": [ScenarioConfig.model_validate(scenario)]}
        )
        card.test.configure(state="disabled", text="Виконую…")

        def work():
            store = Store(config.memory.path)
            try:
                executor = Executor(build_tools(config, store))
                return asyncio.run(executor.execute(NAME, {"name": scenario["name"]}, _confirm))
            finally:
                store.close()

        def done(result, error: Exception | None) -> None:
            if card.winfo_exists():
                card.test.configure(state="normal", text="Спробувати")
            if error:
                self._say(f"Не вдалося виконати: {error}", error=True)
            else:
                self._say(result.text, error=result.status != "ok")

        self._background(work, done)

    def _apps_page(self, config: Config) -> None:
        page = self._page("Програми")
        self._start_menu = self._switch(
            self._row(
                page,
                "Програми й ігри з меню «Пуск»",
                "Якщо вимкнути, Jarvis відкриватиме лише те, що є в списку нижче.",
            ),
            config.programs.start_menu,
        )
        self._start_menu.pack()
        card = self._card(
            page,
            "Власний список",
            "Програми, яких немає в меню «Пуск», або з іншим шляхом. Цей список важливіший.",
        )
        self._apps = Rows(card, ("Назва", "Шлях до .exe", "Аргументи"), (150, 220, 90), browse=True)
        for key, app in config.apps.items():
            self._apps.add(app.title, app.path, join_arguments(app.args), key=key)
        self._apps.pack(fill="x", padx=16)
        self._add_button(card, "Додати програму", self._add_app)

    def _data_page(self, config: Config) -> None:
        page = self._page("Погода й файли")
        self._city = ctk.CTkEntry(
            self._row(page, "Ваше місто", "Для запитів на кшталт «Яка погода?»."), width=230
        )
        self._city.insert(0, config.weather.city)
        self._city.pack()
        card = self._card(
            page,
            "Папки для пошуку файлів",
            "По одній у рядку. Desktop, Documents, Downloads, Pictures, Videos і Music є "
            "стандартними папками, для інших укажіть повний шлях.",
        )
        self._folders = self._textbox(card, "\n".join(config.files.folders), 150)

    def _model_page(self, config: Config) -> None:
        page = self._page("Мовна модель")
        self._llm_model = Choice(
            self._row(
                page, "Модель Ollama", "Перевірено з qwen3.5:4b. Інші можуть помилятися частіше."
            ),
            {},
            config.llm.model,
        )
        self._light = self._switch(
            self._row(
                page,
                "Режим для слабкого ПК",
                "Якщо немає потужної відеокарти: прості команди без моделі, швидші відповіді. "
                "Після запуску Jarvis кілька хвилин готується.",
            ),
            config.llm.light,
        )
        self._think = self._switch(
            self._row(page, "Роздуми", "Відповіді точніші, але значно повільніші."),
            config.llm.think,
        )
        self._temperature = Slider(
            self._row(
                page, "Різноманітність відповідей", "Менше значення дає стабільніший вибір дій."
            ),
            0.0,
            1.0,
            0.05,
            config.llm.temperature,
            "{:.2f}".format,
        )
        self._context = Choice(
            self._row(page, "Розмір контексту", "Більший займає більше відеопам'яті."),
            {str(size): size for size in (8192, 16384, 32768)},
            config.llm.context,
        )
        self._llm_timeout = Slider(
            self._row(page, "Скільки чекати відповіді"),
            30,
            300,
            10,
            config.llm.timeout_seconds,
            "{:.0f} с".format,
        )
        self._max_tokens = Choice(
            self._row(page, "Найдовша відповідь", "Довшу модель обірве на півслові."),
            ANSWER_LIMITS,
            config.llm.max_tokens,
        )
        self._keep_alive = Choice(
            self._row(
                page, "Тримати модель у пам'яті", "Потім відеопам'ять звільниться, напр. для ігор."
            ),
            KEEP_ALIVE,
            config.llm.keep_alive_minutes,
        )
        self._host = ctk.CTkEntry(
            self._row(page, "Адреса Ollama", "Змінюйте, лише якщо Ollama на іншому ПК."), width=230
        )
        self._host.insert(0, config.llm.host)
        for widget in (
            self._llm_model,
            self._light,
            self._think,
            self._temperature,
            self._context,
            self._llm_timeout,
            self._max_tokens,
            self._keep_alive,
            self._host,
        ):
            widget.pack()
        self._load_models(config.llm)

        card = self._card(
            page,
            "Завантажити іншу модель",
            "Назва з ollama.com/library, наприклад qwen3.5:2b. Моделі займають кілька гігабайтів.",
        )
        line = ctk.CTkFrame(card, fg_color="transparent")
        line.pack(anchor="w", padx=16, pady=(0, 16))
        self._new_model = ctk.CTkEntry(line, width=230, placeholder_text="Назва моделі")
        self._new_model.pack(side="left", padx=(0, 8))
        self._pull = ctk.CTkButton(line, text="Завантажити", width=150, command=self._pull_model)
        self._pull.pack(side="left")

    def _accounts_page(self, config: Config) -> None:
        """Підключення зберігає одразу сховище паролів Windows, а не config.toml."""
        page = self._page("Календар і пошта")
        ctk.CTkLabel(
            page,
            text="Jarvis лише читає: нічого не надсилає, не змінює й не видаляє. "
            "Адреса й пароль зберігаються у сховищі паролів Windows на цьому ПК.",
            text_color=MUTED,
            wraplength=2 * HINT_WIDTH - 60,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 6))
        card = self._card(
            page,
            "Календар",
            "У Google Календарі відкрийте на комп'ютері налаштування, виберіть ліворуч свій "
            "календар, далі «Інтеграція календаря» і скопіюйте «Таємна адреса у форматі iCal». "
            "Підійде й адреса iCal з іншого календаря. Можна додати кілька.",
        )
        self._calendars = ctk.CTkFrame(card, fg_color="transparent")
        self._calendars.pack(fill="x", padx=16)
        self._calendar_address = self._secret(card, "Таємна адреса: https://…/basic.ics")
        self._calendar_button = self._connect_buttons(
            card, self._connect_calendar, "Налаштування Google Календаря", CALENDAR_SETTINGS
        )
        card = self._card(
            page,
            "Пошта",
            "Jarvis бачить лише від кого лист, тему й час. Для Gmail потрібна двоетапна перевірка "
            "й окремий пароль програми: створіть його на сторінці Google і вставте сюди. "
            "Він дає повний доступ до пошти, тому нікому його не показуйте; "
            "відкликати можна там само.",
        )
        self._mail_state = ctk.CTkFrame(card, fg_color="transparent")
        self._mail_state.pack(fill="x", padx=16)
        self._mail_address = ctk.CTkEntry(card, placeholder_text="Адреса: name@gmail.com")
        self._mail_address.pack(fill="x", padx=16, pady=(8, 0))
        self._mail_password = self._secret(card, "Пароль програми")
        self._mail_server = ctk.CTkEntry(
            card, placeholder_text="Сервер IMAP, якщо Jarvis не визначить його сам"
        )
        self._mail_server.pack(fill="x", padx=16, pady=(8, 0))
        self._mail_button = self._connect_buttons(
            card, self._connect_mail, "Створити пароль Google", MAIL_PASSWORDS
        )
        self._show_accounts()

    def _home_page(self, config: Config) -> None:
        """Додаткова можливість: доки тут порожньо, Jarvis про розумний дім не згадує."""
        page = self._page("Розумний дім")
        ctk.CTkLabel(
            page,
            text="Необов'язково. Якщо вдома є розумні лампи, розетки чи інші пристрої, "
            "підключіть їх, і Jarvis керуватиме ними голосом. Якщо немає, нічого робити не треба. "
            "Замків, воріт і сигналізації він не відчиняє й не вимикає.",
            text_color=MUTED,
            wraplength=2 * HINT_WIDTH - 60,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 6))
        card = self._card(
            page,
            "Home Assistant",
            "Безкоштовна програма, яка об'єднує пристрої майже всіх марок: Tuya, Xiaomi, "
            "Philips Hue, IKEA, Aqara. Якщо вона у вас уже працює, відкрийте в ній свій профіль, "
            "вкладку «Безпека», створіть довгостроковий токен доступу і вставте сюди. "
            "Він зберігається у сховищі паролів Windows.",
        )
        self._hub_state = ctk.CTkFrame(card, fg_color="transparent")
        self._hub_state.pack(fill="x", padx=16)
        self._hub_address = ctk.CTkEntry(
            card, placeholder_text="Адреса: http://homeassistant.local:8123"
        )
        self._hub_address.pack(fill="x", padx=16, pady=(8, 0))
        self._hub_token = self._secret(card, "Токен доступу")
        self._hub_button = self._connect_buttons(
            card, self._connect_hub, "Що таке Home Assistant", HOME_ASSISTANT
        )
        card = self._card(
            page,
            "Лампи й розетки Wi-Fi",
            "Shelly і Tasmota працюють без Home Assistant. Адресу пристрою видно в його застосунку "
            "або в роутері; закріпіть її там, щоб не змінювалася. "
            "Назвіть пристрій так, як казатимете вголос.",
        )
        self._devices = ctk.CTkFrame(card, fg_color="transparent")
        self._devices.pack(fill="x", padx=16)
        self._device_name = ctk.CTkEntry(card, placeholder_text="Назва: лампа у спальні")
        self._device_name.pack(fill="x", padx=16, pady=(8, 0))
        self._device_address = ctk.CTkEntry(card, placeholder_text="Адреса: 192.168.1.50")
        self._device_address.pack(fill="x", padx=16, pady=(8, 0))
        line = ctk.CTkFrame(card, fg_color="transparent")
        line.pack(fill="x", padx=16, pady=(8, 16))
        self._device_button = ctk.CTkButton(
            line, text="Додати", width=150, command=self._connect_device
        )
        self._device_button.pack(side="left")
        self._show_home()

    def _secret(self, card, hint: str) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(card, placeholder_text=hint, show="•")
        entry.pack(fill="x", padx=16, pady=(8, 0))
        return entry

    def _connect_buttons(
        self, card, connect: Callable[[], None], help_text: str, address: str
    ) -> ctk.CTkButton:
        line = ctk.CTkFrame(card, fg_color="transparent")
        line.pack(fill="x", padx=16, pady=(8, 16))
        button = ctk.CTkButton(line, text="Підключити", width=150, command=connect)
        button.pack(side="left")
        ctk.CTkButton(
            line, text=help_text, width=230, command=lambda: webbrowser.open(address)
        ).pack(side="left", padx=8)
        return button

    def _sites_page(self, config: Config) -> None:
        page = self._page("Сайти")
        self._web_timeout = Slider(
            self._row(page, "Скільки чекати сайт"),
            2,
            60,
            1,
            config.web.timeout_seconds,
            "{:.0f} с".format,
        )
        self._web_timeout.pack()
        card = self._card(
            page,
            "Дозволені локальні адреси",
            "Адреси цього ПК й домашньої мережі заблоковані, крім указаних тут. "
            "По одній у рядку, наприклад localhost:3000.",
        )
        self._local = self._textbox(card, "\n".join(config.web.allow_local), 120)

    def _memory_page(self, config: Config) -> None:
        page = self._page("Пам'ять")
        self._history = Slider(
            self._row(page, "Пам'ять розмови", "Скільки останніх запитів Jarvis враховує."),
            0,
            20,
            1,
            config.memory.history_exchanges,
            "{:.0f}".format,
        )
        self._keep_days = Choice(
            self._row(page, "Зберігати історію", "Старіше видаляється під час запуску Jarvis."),
            KEEP_DAYS,
            config.memory.keep_days,
        )
        delete = self._button(
            self._row(
                page,
                "Видалити історію",
                "Розмови й журнал. Нотатки, нагадування й відоме про вас лишаться.",
            ),
            "Видалити…",
            self._delete_history,
        )
        for widget in (self._history, self._keep_days, delete):
            widget.pack()
        self._about_user = self._switch(
            self._row(
                page,
                "Пам'ятати про мене",
                "Уподобання, звички й програми, які ви відкриваєте найчастіше. Лише на цьому ПК.",
            ),
            config.memory.about_user,
        )
        self._about_user.pack()
        card = self._card(
            page,
            "Що Jarvis знає про вас",
            "Один факт у рядку. Можна виправляти, видаляти й дописувати свої.",
        )
        self._facts = self._textbox(card, "", 140)
        self._show_facts()
        card = self._card(page, "Журнал дій", "Що Jarvis робив останнім часом.")
        self._journal = self._textbox(card, "", 260)
        self._show_journal()

    def _system_page(self, config: Config) -> None:
        page = self._page("Система")
        slot = self._row(
            page, "Запускати разом із Windows", "Jarvis чекатиме біля годинника. Діє одразу."
        )
        self._autostart = self._switch(
            slot, autostart.available() and autostart.enabled(self._path), self._toggle_autostart
        )
        self._widget_mode = Choice(
            self._row(page, "Віджет на екрані", "Показує, що Jarvis слухає, думає чи відповідає."),
            WIDGET_MODES,
            config.widget.show,
        )
        self._theme = Choice(
            self._row(page, "Тема вікна"), THEMES, config.ui.theme, self._preview_theme
        )
        self._scale = Choice(
            self._row(page, "Розмір тексту й кнопок"), SCALES, config.ui.scale, self._preview_theme
        )
        self._updater = self._button(
            self._row(
                page, "Оновлення", f"У вас версія {__version__}. Налаштування й розмови лишаться."
            ),
            "Перевірити оновлення",
            self._check_update,
        )
        buttons = (
            self._updater,
            self._button(
                self._row(page, "Файл налаштувань", "Тут є все, навіть чого немає у вікні."),
                "Відкрити config.toml",
                lambda: self._open("notepad.exe", self._path),
            ),
            self._button(
                self._row(page, "Дані Jarvis", "Історія та завантажені голоси."),
                "Відкрити папку",
                lambda: self._open("explorer.exe", config.memory.path.parent),
            ),
            self._button(
                self._row(page, "Резервна копія", "Збережені налаштування одним файлом."),
                "Зберегти копію…",
                self._export,
            ),
            self._button(
                self._row(page, "Відновити з копії", "Заповнить вікно, далі натисніть «Зберегти»."),
                "Вибрати файл…",
                self._import,
            ),
            self._button(
                self._row(
                    page,
                    "Типові значення",
                    "Програми, вимова й вибрані моделі лишаться. Далі натисніть «Зберегти».",
                ),
                "Повернути типові",
                self._reset,
            ),
        )
        for widget in (self._autostart, self._widget_mode, self._theme, self._scale, *buttons):
            widget.pack()

    # Складники сторінок

    def _switch(self, slot, value: bool, command=None) -> ctk.CTkSwitch:
        switch = ctk.CTkSwitch(slot, text="", width=48)
        if value:
            switch.select()
        switch.configure(command=command)
        return switch

    def _button(self, slot, text: str, command: Callable[[], None]) -> ctk.CTkButton:
        return ctk.CTkButton(slot, text=text, width=230, command=command)

    def _page(self, title: str) -> ctk.CTkScrollableFrame:
        page = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        page.accent = ACCENTS[title]
        ctk.CTkLabel(
            page, text=title, text_color=page.accent, font=ctk.CTkFont(size=20, weight="bold")
        ).pack(anchor="w", padx=8, pady=(12, 8))
        self._pages[title] = page
        return page

    def _page_button(self, title: str) -> ctk.CTkButton:
        row = ctk.CTkFrame(self._sidebar, fg_color="transparent")
        row.pack(padx=(8, 10), pady=2)
        self._stripe(row, ACCENTS[title], 8)
        button = ctk.CTkButton(
            row,
            text=title,
            width=152,
            height=34,
            anchor="w",
            command=lambda: self.show(title),
        )
        button.pack(side="left", padx=(6, 0))
        return button

    def _stripe(self, master, accent: tuple[str, str], pady: int) -> None:
        ctk.CTkFrame(master, width=4, height=10, corner_radius=2, fg_color=accent).pack(
            side="left", fill="y", padx=(6, 0), pady=pady
        )

    def show(self, title: str) -> None:
        if title not in self._pages:
            self._open_page(title)
        for name, page in self._pages.items():
            if name == title:
                page.grid(row=0, column=1, sticky="nsew", padx=(12, 4))
            else:
                page.grid_forget()
        for name, button in self._buttons.items():
            if name == title:
                color = ACCENTS[name][0]
                button.configure(fg_color=color, hover_color=color, text_color="white")
            else:
                button.configure(
                    fg_color="transparent",
                    hover_color=("gray75", "gray30"),
                    text_color=("gray10", "gray90"),
                )

    def _row(self, page, title: str, hint: str = "") -> ctk.CTkFrame:
        """Картка з назвою ліворуч; повертає місце праворуч для поля керування."""
        card = ctk.CTkFrame(page, fg_color=CARD)
        card.pack(fill="x", padx=8, pady=4)
        self._stripe(card, page.accent, 10)
        slot = ctk.CTkFrame(card, fg_color="transparent")
        slot.pack(side="right", padx=16, pady=12)
        texts = ctk.CTkFrame(card, fg_color="transparent")
        texts.pack(side="left", fill="x", padx=16, pady=8)
        self._texts(texts, title, hint, HINT_WIDTH)
        return slot

    def _card(self, page, title: str, hint: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(page, fg_color=CARD)
        card.pack(fill="x", padx=8, pady=4)
        self._stripe(card, page.accent, 10)
        texts = ctk.CTkFrame(card, fg_color="transparent")
        texts.pack(fill="x", padx=16, pady=8)
        self._texts(texts, title, hint, 2 * HINT_WIDTH - 100)
        return card

    def _texts(self, master, title: str, hint: str, width: int) -> None:
        ctk.CTkLabel(master, text=title, height=22).pack(anchor="w")
        if hint:
            ctk.CTkLabel(
                master,
                text=hint,
                height=18,
                text_color=MUTED,
                font=ctk.CTkFont(size=12),
                wraplength=width,
                justify="left",
            ).pack(anchor="w")

    def _textbox(self, card, text: str, height: int) -> ctk.CTkTextbox:
        box = ctk.CTkTextbox(card, height=height, wrap="word", border_width=1)
        box.insert("1.0", text)
        box.pack(fill="x", padx=16, pady=(0, 16))
        return box

    def _add_button(self, card, text: str, command: Callable[[], None]) -> None:
        ctk.CTkButton(card, text=text, width=150, command=command).pack(
            anchor="w", padx=16, pady=(8, 16)
        )

    def _footer(self) -> None:
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=1, column=1, sticky="ew", padx=20, pady=12)
        ctk.CTkButton(
            footer, text="Зберегти й запустити голос", width=210, command=self._save_and_start
        ).pack(side="right")
        ctk.CTkButton(
            footer,
            text="Зберегти",
            width=100,
            command=self.save,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            hover_color=("gray80", "gray30"),
        ).pack(side="right", padx=8)
        self._status = ctk.CTkLabel(footer, text="", anchor="w", justify="left", wraplength=290)
        self._status.pack(side="left", fill="x", expand=True)

    # Дії

    def collect(self) -> dict[str, Any]:
        """Значення відкритих сторінок у будові config.toml; решта сторінок не змінювалася."""
        values = dict(self._draft)
        for title in self._pages:
            values |= _PAGES[title][1](self)
        return values

    def _character_values(self) -> dict[str, Any]:
        return {
            "assistant": {
                "name": self._name.get().strip(),
                "formal": self._formal.value(),
                "length": self._length.value(),
                "instructions": self._instructions.get("1.0", "end").strip(),
            },
        }

    def _voice_values(self) -> dict[str, Any]:
        return {
            "voice": {
                "hotkey": self._hotkey.value(),
                "mode": self._mode.value(),
                "wake": bool(self._wake.get()),
                "wake_sensitivity": self._sensitivity.value(),
                "max_seconds": self._max_seconds.value(),
                "speak": bool(self._speak.get()),
                "microphone": self._microphone.value(),
                "speakers": self._speakers.value(),
            },
            "tts": {
                "voice": self._voice.value(),
                "speed": self._speed.value(),
                "volume": self._volume.value(),
                "pronounce": self._collect_pronounce(),
            },
        }

    def _speech_values(self) -> dict[str, Any]:
        return {
            "stt": {
                "model": self._stt_model.value(),
                "device": self._device.value(),
                "compute_type": self._precision.value(),
                "language": self._language.value(),
                "beam_size": self._beam.value(),
                "prompt": self._prompt.get("1.0", "end").strip(),
            },
        }

    def _tools_values(self) -> dict[str, Any]:
        return {
            "tools": self._collect_tools(),
        }

    def _apps_values(self) -> dict[str, Any]:
        return {
            "apps": self._collect_apps(),
            "programs": {"start_menu": bool(self._start_menu.get())},
        }

    def _data_values(self) -> dict[str, Any]:
        return {
            "files": {"folders": self._collect_folders()},
            "weather": {"city": self._collect_city()},
        }

    def _collect_folders(self) -> list[str]:
        folders = [line.strip().strip('"') for line in self._folders.get("1.0", "end").splitlines()]
        folders = [folder for folder in folders if folder]
        for folder in folders:
            if not is_known_folder(folder) and not Path(os.path.expandvars(folder)).is_dir():
                raise InvalidSettings(f"Погода й файли: папки «{folder}» немає.")
        return folders

    def _collect_city(self) -> str:
        if city := self._city.get().strip():
            return city
        raise InvalidSettings("Погода й файли: укажіть місто.")

    def _sites_values(self) -> dict[str, Any]:
        return {
            "web": {
                "timeout_seconds": self._web_timeout.value(),
                "allow_local": local_addresses(self._local.get("1.0", "end")),
            },
        }

    def _model_values(self) -> dict[str, Any]:
        return {
            "llm": {
                "model": self._llm_model.value(),
                "light": bool(self._light.get()),
                "context": self._context.value(),
                "think": bool(self._think.get()),
                "temperature": self._temperature.value(),
                "timeout_seconds": self._llm_timeout.value(),
                "max_tokens": self._max_tokens.value(),
                "keep_alive_minutes": self._keep_alive.value(),
                "host": self._collect_host(),
            },
        }

    def _memory_values(self) -> dict[str, Any]:
        return {
            "memory": {
                "history_exchanges": self._history.value(),
                "keep_days": self._keep_days.value(),
                "about_user": bool(self._about_user.get()),
            },
        }

    def _system_values(self) -> dict[str, Any]:
        return {
            "ui": {"theme": self._theme.value(), "scale": self._scale.value()},
            "widget": {"show": self._widget_mode.value()},
        }

    def _collect_host(self) -> str:
        host = self._host.get().strip().rstrip("/")
        if not host:
            return LLMConfig.model_fields["host"].default
        return host if "://" in host else f"http://{host}"

    def _collect_tools(self) -> dict[str, list[str]]:
        # Функції, яких у цій версії немає, лишаємо в config.toml як були.
        unknown = {
            name: [item for item in getattr(self._config.tools, name) if item not in self._tools]
            for name in ("off", "ask")
        }
        chosen = {name: switch.get() for name, switch in self._tools.items()}
        ask = [n for n, value in chosen.items() if value == ASK and n not in self._dangerous]
        off = [n for n, value in chosen.items() if value == OFF]
        return {"off": sorted(unknown["off"] + off), "ask": sorted(unknown["ask"] + ask)}

    def _match_precision(self, _: str) -> None:
        """float16 і int8_float32 на процесорі не працюють або не мають сенсу."""
        value = "int8" if self._device.value() == "cpu" else "int8_float32"
        self._precision.set_options(PRECISIONS, value)

    def _collect_pronounce(self) -> dict[str, str]:
        rows = self._pronounce.rows()
        for _, name, spoken in rows:
            if not (name and spoken):
                raise InvalidSettings(f"Вимова: заповніть обидва поля для «{name or spoken}».")
        return {name: spoken for _, name, spoken in rows}

    def _collect_apps(self) -> dict[str, dict[str, Any]]:
        rows = self._apps.rows()
        apps: dict[str, dict[str, Any]] = {}
        taken = {row[0] for row in rows if row[0]}
        for key, title, path, arguments in rows:
            path = path.strip('"')
            if not (title and path):
                raise InvalidSettings(f"Програми: заповніть назву й шлях для «{title or path}».")
            if not key:
                key = app_key(path, taken)
                taken.add(key)
            apps[key] = {"title": title, "path": path}
            if arguments or (key in self._config.apps and self._config.apps[key].args):
                apps[key]["args"] = split_arguments(arguments)
        return apps

    def save(self) -> bool:
        try:
            values = self.collect()
            _check_scenarios(values.get("scenarios", []))
            facts = self._collect_facts()
            save(self._path, self._saved, values)
            self._save_facts(facts)
        except InvalidSettings as error:
            self._say(str(error), error=True)
            return False
        except (OSError, ValueError, sqlite3.Error) as error:
            self._say(f"Не вдалося зберегти: {error}", error=True)
            return False
        self._saved, self._draft = self._saved | values, {}
        self._config = load_config(self._path)
        missing = [
            app["title"]
            for app in values.get("apps", {}).values()
            if not Path(os.path.expandvars(app["path"])).is_file()
        ]
        if missing:
            self._say(f"Збережено, але не знайдено файл: {', '.join(missing)}.", error=True)
        else:
            self._say("Збережено. Подіє після перезапуску Jarvis.")
        return True

    def _save_and_start(self) -> None:
        if not self.save():
            return
        try:
            launcher.restart(self._path)
        except OSError as error:
            self._say(f"Не вдалося запустити: {error}", error=True)
            return
        self._say("Збережено. Jarvis запускається у фоні, його іконка біля годинника.")

    def _add_app(self) -> None:
        if path := pick_program():
            self._apps.add(Path(path).stem, path)

    def _listen(self) -> None:
        config = self._tts.model_copy(
            update={
                "voice": self._voice.value(),
                "speed": self._speed.value(),
                "volume": self._volume.value(),
            }
        )
        speakers = self._speakers.value()
        self._preview.configure(state="disabled", text="Готую голос…")

        def work() -> None:
            from jarvis.speech.tts import TextToSpeech

            if self._speaker is None or self._speaker[0] != (config, speakers):
                self._speaker = ((config, speakers), TextToSpeech(config, speakers))
            self._speaker[1].speak(SAMPLE, self._stop_speaking)

        def done(_, error: Exception | None) -> None:
            self._preview.configure(state="normal", text="Прослухати")
            if error:
                self._say(f"Не вдалося озвучити: {error}", error=True)

        self._background(work, done)

    def _test_microphone(self) -> None:
        microphone, speakers = self._microphone.value(), self._speakers.value()
        self._record.configure(state="disabled", text="Говоріть…")

        def work() -> float:
            import numpy as np
            import sounddevice

            from jarvis.speech.devices import find
            from jarvis.speech.stt import SAMPLE_RATE

            audio = sounddevice.rec(
                RECORD_SECONDS * SAMPLE_RATE,
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                device=find(microphone, "input"),
                blocking=True,
            )
            sounddevice.play(audio, SAMPLE_RATE, device=find(speakers, "output"), blocking=True)
            return float(np.abs(audio).max())

        def done(peak: float | None, error: Exception | None) -> None:
            self._record.configure(state="normal", text="Записати")
            if error:
                self._say(f"Мікрофон недоступний: {error}", error=True)
            elif peak < 0.01:
                self._say("Тиша. Виберіть інший мікрофон або ввімкніть його у Windows.", error=True)
            else:
                self._say("Мікрофон працює.")

        self._background(work, done)

    def _load_devices(self) -> None:
        def work() -> tuple[dict[str, str], dict[str, str]]:
            from jarvis.speech.devices import names

            return names("input"), names("output")

        def done(
            found: tuple[dict[str, str], dict[str, str]] | None, error: Exception | None
        ) -> None:
            for widget, devices in zip(
                (self._microphone, self._speakers), found or ({}, {}), strict=True
            ):
                widget.set_options(DEFAULT_DEVICE | devices, widget.value())

        self._background(work, done)

    def _pull_model(self) -> None:
        name, host = self._new_model.get().strip(), self._collect_host()
        if not name:
            self._say("Впишіть назву моделі.", error=True)
            return
        self._pull.configure(state="disabled", text="Завантажую…")

        def report(text: str) -> None:
            self._results.put(lambda: self._pull.configure(text=text))

        def work() -> None:
            import ollama

            client = ollama.Client(host=host, trust_env=False)
            shown = -1
            for step in client.pull(name, stream=True):
                percent = int(100 * (step.completed or 0) / step.total) if step.total else -1
                if percent > shown or (percent >= 0 and percent < shown - 5):
                    shown = percent
                    report(f"Завантажую… {percent}%")

        def done(_, error: Exception | None) -> None:
            self._pull.configure(state="normal", text="Завантажити")
            if error:
                self._say(f"Не вдалося завантажити {name}: {error}", error=True)
            else:
                self._say(f"Модель {name} готова, її можна вибрати вгорі.")
                self._load_models(self._config.llm.model_copy(update={"host": host}))

        self._background(work, done)

    def _show_journal(self) -> None:
        titles = {tool.name: tool.title or tool.name for tool in _known_tools(self._config)}
        statuses = {"ok": "виконано", "declined": "не дозволено", "rejected": "відхилено"}
        lines = []
        if self._config.memory.path.is_file():
            memory = Memory(self._config.memory.path)
            try:
                for created, tool, status, result in memory.recent_tools(JOURNAL_LINES):
                    time = datetime.fromisoformat(created).replace(tzinfo=UTC).astimezone()
                    first = result.splitlines()[0] if result else ""
                    state = statuses.get(status, "помилка")
                    lines.append(f"{time:%d.%m %H:%M}  {titles.get(tool, tool)}, {state}: {first}")
            finally:
                memory.close()
        self._journal.configure(state="normal")
        self._journal.delete("1.0", "end")
        self._journal.insert("1.0", "\n".join(lines) or "Поки порожньо.")
        self._journal.configure(state="disabled")

    def _show_facts(self) -> None:
        store = Store(self._config.memory.path)
        try:
            self._known_facts = [fact.text for fact in store.facts()]
        finally:
            store.close()
        self._facts.delete("1.0", "end")
        self._facts.insert("1.0", "\n".join(self._known_facts))

    def _collect_facts(self) -> list[str]:
        if "Пам'ять" not in self._pages:
            return self._known_facts
        lines = [" ".join(line.split()) for line in self._facts.get("1.0", "end").splitlines()]
        facts = list(dict.fromkeys(line for line in lines if line))
        for fact in facts:
            if fact not in self._known_facts and (wrong := fact_problem(fact)):
                raise InvalidSettings(f"Пам'ять, «{fact[:40]}»: {wrong}")
        if facts != self._known_facts and sum(map(len, facts)) > MAX_TOTAL:
            raise InvalidSettings(
                f"Пам'ять: усі факти разом мають вміститися в {MAX_TOTAL} символів."
            )
        return facts

    def _save_facts(self, facts: list[str]) -> None:
        """Лише зміни: Jarvis міг запам'ятати щось нове, поки вікно відкрите."""
        if facts == self._known_facts:
            return
        store = Store(self._config.memory.path)
        try:
            stored = store.facts()
            for fact in stored:
                if fact.text in self._known_facts and fact.text not in facts:
                    store.delete_fact(fact.id)
            for text in facts:
                if text not in self._known_facts and text not in [fact.text for fact in stored]:
                    store.add_fact(text)
        finally:
            store.close()
        self._show_facts()

    def _show_accounts(self) -> None:
        for frame in (self._calendars, self._mail_state):
            for child in frame.winfo_children():
                child.destroy()
            # Порожня рамка сама не зменшується.
            frame.configure(height=1)
        try:
            calendars, letters = vault.read(vault.CALENDARS) or [], vault.read(vault.MAIL)
        except vault.VaultError as error:
            self._say(str(error), error=True)
            return
        for item in calendars:
            self._connected(self._calendars, item["name"], lambda item=item: self._drop(item))
        if letters:
            self._connected(self._mail_state, letters["address"], lambda: self._drop(None))

    def _show_home(self) -> None:
        for frame in (self._hub_state, self._devices):
            for child in frame.winfo_children():
                child.destroy()
            frame.configure(height=1)
        try:
            hub, devices = vault.read(vault.HOME), vault.read(vault.DEVICES) or []
        except vault.VaultError as error:
            self._say(str(error), error=True)
            return
        page = "Розумний дім"
        if hub:
            self._connected(self._hub_state, hub["address"], lambda: self._drop_home(None), page)
        for item in devices:
            name = f"{item['name']} ({item['address']})"
            self._connected(self._devices, name, lambda item=item: self._drop_home(item), page)

    def _drop_home(self, device: dict[str, str] | None) -> None:
        """Відключає один пристрій або Home Assistant, якщо device не вказано."""
        try:
            if device is None:
                vault.delete(vault.HOME)
            else:
                known = vault.read(vault.DEVICES) or []
                self._keep_devices([item for item in known if item != device])
        except vault.VaultError as error:
            self._say(str(error), error=True)
            return
        self._show_home()
        self._say("Відключено.")

    def _keep_devices(self, devices: list[dict[str, str]]) -> None:
        if devices:
            vault.write(vault.DEVICES, devices)
        else:
            vault.delete(vault.DEVICES)

    def _connect_hub(self) -> None:
        entered = self._hub_address.get(), self._hub_token.get()

        def work() -> dict[str, Any]:
            saved, count = asyncio.run(home.check(*entered))
            if not count:
                raise ToolError("Home Assistant відповів, але пристроїв у ньому ще немає.")
            return saved

        self._connect_home(
            self._hub_button,
            work,
            lambda saved: vault.write(vault.HOME, saved),
            [self._hub_address, self._hub_token],
        )

    def _connect_device(self) -> None:
        name, address = self._device_name.get(), self._device_address.get()

        def keep(found: list[dict[str, str]]) -> None:
            known = vault.read(vault.DEVICES) or []
            others = [item for item in known if item["address"] != found[0]["address"]]
            self._keep_devices([*others, *found])

        self._connect_home(
            self._device_button,
            lambda: asyncio.run(home.check_device(name, address)),
            keep,
            [self._device_name, self._device_address],
        )

    def _connect_home(
        self,
        button: ctk.CTkButton,
        work: Callable[[], Any],
        keep: Callable[[Any], None],
        fields: list[ctk.CTkEntry],
    ) -> None:
        # Запущений Jarvis дізнається про вміння лише під час запуску, а про нові пристрої одразу.
        first = not home.connected()
        ready = (
            "Підключено. Щоб почати, натисніть «Зберегти й запустити голос»."
            if first
            else "Підключено. Можна одразу вмикати."
        )
        self._connect(button, work, keep, fields, self._show_home, ready)

    def _connected(
        self,
        frame,
        name: str,
        disconnect: Callable[[], None],
        page: str = "Календар і пошта",
    ) -> None:
        line = ctk.CTkFrame(frame, fg_color="transparent")
        line.pack(fill="x", pady=2)
        ctk.CTkLabel(line, text=f"Підключено: {name}", anchor="w").pack(side="left")
        button = ctk.CTkButton(line, text="Відключити", width=110, command=disconnect)
        button.pack(side="right")
        _tint(line, ACCENTS[page])

    def _drop(self, calendar: dict[str, str] | None) -> None:
        """Відключає один календар або пошту, якщо calendar не вказано."""
        try:
            if calendar is None:
                vault.delete(vault.MAIL)
            else:
                known = vault.read(vault.CALENDARS) or []
                self._keep_calendars([item for item in known if item != calendar])
        except vault.VaultError as error:
            self._say(str(error), error=True)
            return
        self._show_accounts()
        self._say("Відключено.")

    def _keep_calendars(self, calendars: list[dict[str, str]]) -> None:
        if calendars:
            vault.write(vault.CALENDARS, calendars)
        else:
            vault.delete(vault.CALENDARS)

    def _connect_calendar(self) -> None:
        entered = self._calendar_address.get()

        def work() -> dict[str, str]:
            address = clean_address(entered)
            name = asyncio.run(Calendars(mail.TIMEOUT).name(address))
            return {"name": name[:80], "address": address}

        def keep(item: dict[str, str]) -> None:
            known = vault.read(vault.CALENDARS) or []
            others = [other for other in known if other["address"] != item["address"]]
            self._keep_calendars([*others, item])

        self._connect(self._calendar_button, work, keep, [self._calendar_address])

    def _connect_mail(self) -> None:
        entered = [
            field.get() for field in (self._mail_address, self._mail_password, self._mail_server)
        ]

        def work() -> dict[str, str]:
            who = mail.account(*entered)
            mail.check(who)
            return asdict(who)

        self._connect(
            self._mail_button,
            work,
            lambda item: vault.write(vault.MAIL, item),
            [self._mail_address, self._mail_password, self._mail_server],
        )

    def _connect(
        self,
        button: ctk.CTkButton,
        work: Callable[[], Any],
        keep: Callable[[Any], None],
        fields: list[ctk.CTkEntry],
        show: Callable[[], None] | None = None,
        ready: str = "Підключено. Можна одразу питати, перезапуск не потрібен.",
    ) -> None:
        """Перевіряє підключення у фоні й зберігає лише те, що працює."""
        button.configure(state="disabled")
        self._say("Перевіряю підключення…")

        def attempt() -> Any:
            # Очікувані відмови повертаємо текстом: у журналі їм робити нічого.
            try:
                return work()
            except ToolError as error:
                return str(error)

        def done(result: Any, error: Exception | None) -> None:
            if not button.winfo_exists():
                return
            button.configure(state="normal")
            if error or isinstance(result, str):
                self._say(result or "Не вдалося підключити.", error=True)
                return
            try:
                keep(result)
            except vault.VaultError as problem:
                self._say(str(problem), error=True)
                return
            for field in fields:
                field.delete(0, "end")
            (show or self._show_accounts)()
            self._say(ready)

        self._background(attempt, done)

    def _delete_history(self) -> None:
        question = "Видалити всі розмови й журнал дій? Скасувати це не можна."
        if not messagebox.askyesno("Налаштування Jarvis", question, icon="warning", default="no"):
            return
        memory = Memory(self._config.memory.path)
        try:
            memory.delete()
        finally:
            memory.close()
        self._show_journal()
        self._say("Історію видалено.")

    def _toggle_autostart(self) -> None:
        try:
            if not autostart.available():
                raise OSError("доступно лише у Windows")
            if self._autostart.get():
                autostart.enable(self._path)
                self._say("Jarvis запускатиметься після входу у Windows.")
            else:
                autostart.disable()
                self._say("Автозапуск вимкнено.")
        except OSError as error:
            self._autostart.deselect()
            self._say(f"Не вдалося змінити автозапуск: {error}", error=True)

    def _preview_theme(self, _: str) -> None:
        _apply_theme(self._theme.value(), self._scale.value())

    def _open(self, program: str, path: Path) -> None:
        try:
            subprocess.Popen([program, str(path)])
        except OSError as error:
            self._say(f"Не вдалося відкрити: {error}", error=True)

    def _check_update(self) -> None:
        self._updater.configure(state="disabled", text="Перевіряю…")

        def done(release: update.Release | None, error: Exception | None) -> None:
            self._updater.configure(state="normal", text="Перевірити оновлення")
            if error:
                self._say(str(error), error=True)
            elif release is None:
                self._say("У вас найновіша версія.")
            elif not update.installed():
                self._say(
                    f"Є версія {release.version}. Цю копію запущено з коду, оновіть її через git."
                )
            else:
                self._updater.configure(
                    text=f"Оновити до {release.version}",
                    command=lambda: self._download_update(release),
                )
                self._say(f"Є версія {release.version}. Jarvis закриється на кілька хвилин.")

        self._background(update.latest, done)

    def _download_update(self, release: update.Release) -> None:
        self._updater.configure(state="disabled", text="Завантажую…")

        def report(percent: int) -> None:
            self._results.put(lambda: self._updater.configure(text=f"Завантажую… {percent}%"))

        def ready(error: Exception | None = None) -> None:
            self._updater.configure(state="normal", text=f"Оновити до {release.version}")
            if error:
                self._say(str(error), error=True)

        def downloaded(setup: Path | None, error: Exception | None) -> None:
            if error or not self._keep_changes():
                ready(error)
                return
            self._updater.configure(text="Закриваю Jarvis…")
            self._background(lambda: update.start(setup, self._path), started)

        def started(_, error: Exception | None) -> None:
            if error:
                ready(error)
            else:
                self._leave()

        self._background(lambda: update.download(release, report), downloaded)

    def _export(self) -> None:
        target = filedialog.asksaveasfilename(
            title="Зберегти копію налаштувань",
            initialfile="jarvis-config.toml",
            defaultextension=".toml",
            filetypes=[("Налаштування", "*.toml")],
        )
        if not target:
            return
        try:
            shutil.copyfile(self._path, target)
        except OSError as error:
            self._say(f"Не вдалося зберегти копію: {error}", error=True)
        else:
            self._say("Копію збережено. Незбережених змін у ній немає.")

    def _import(self) -> None:
        source = filedialog.askopenfilename(
            title="Копія налаштувань", filetypes=[("Налаштування", "*.toml")]
        )
        if not source:
            return
        try:
            config = load_config(Path(source))
        except (OSError, ValueError) as error:
            self._say(f"Це не схоже на налаштування Jarvis: {error}", error=True)
            return
        self._fill(config)

    def _reset(self) -> None:
        try:
            values = _dump(self._config)
            for section, fields in self.collect().items():
                values[section] = (
                    fields if section in ("apps", "scenarios") else values[section] | fields
                )
            current = Config.model_validate(values)
        except (InvalidSettings, ValueError) as error:
            self._say(str(error), error=True)
            return
        self._fill(with_defaults(current))

    def _fill(self, config: Config) -> None:
        """Заповнює вікно значеннями config, нічого не зберігаючи."""
        if not self._draft:
            self._saved = _dump(load_config(self._path))
        # Папки даних лишаються від цієї копії Jarvis.
        config.memory.path, config.tts.folder = self._config.memory.path, self._config.tts.folder
        for page in self._pages.values():
            page.destroy()
        self._pages.clear()
        self._config, self._draft = config, _dump(config)
        _apply_theme(config.ui.theme, config.ui.scale)
        self.show("Система")
        self._say("Заповнено. Натисніть «Зберегти», щоб застосувати.")

    def _load_models(self, config: LLMConfig) -> None:
        def work() -> list[str]:
            import ollama

            client = ollama.Client(host=config.host, timeout=5, trust_env=False)
            return sorted(model.model for model in client.list().models if model.model)

        def done(models: list[str] | None, error: Exception | None) -> None:
            if models:
                current = self._llm_model.value()
                self._llm_model.set_options({name: name for name in models}, current)
            elif error:
                self._say("Ollama не відповідає, тому список її моделей неповний.", error=True)

        self._background(work, done)

    def _background(self, work: Callable[[], Any], done: Callable[[Any, Any], None]) -> None:
        """Виконує work у потоці, а done у потоці вікна: Tk не можна чіпати з інших."""

        def run() -> None:
            try:
                result, error = work(), None
            except Exception as caught:  # noqa: BLE001 - записує finish
                result, error = None, caught
            self._results.put(lambda: finish(result, error))

        def finish(result: Any, error: Exception | None) -> None:
            # Журнал пише потік вікна: інакше потік, що тримає журнал і прибирає
            # об'єкти Tk, чекав би на вікно, а вікно чекало б на журнал.
            if error:
                log.warning("Помилка у фоні", exc_info=error)
            done(result, error)

        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        while not self._results.empty():
            self._results.get()()
        self.after(100, self._poll)

    def _say(self, text: str, error: bool = False) -> None:
        self._status.configure(text=text, text_color=ERROR if error else MUTED)

    def _close(self) -> None:
        if self._keep_changes():
            self._leave()

    def _keep_changes(self) -> bool:
        """Питає про незбережені зміни; False означає, що вікно закривати не можна."""
        try:
            changed = self.collect() != self._saved or self._collect_facts() != self._known_facts
        except InvalidSettings:
            changed = True
        if not changed:
            return True
        answer = messagebox.askyesnocancel("Налаштування Jarvis", "Зберегти зміни?")
        return answer is not None and (not answer or self.save())

    def _leave(self) -> None:
        self._stop_speaking.set()
        self.destroy()


# Сторінки в порядку меню: як побудувати і як прочитати значення.
_PAGES: dict[str, tuple[Callable[[Panel, Config], None], Callable[[Panel], dict[str, Any]]]] = {
    "Характер": (Panel._character_page, Panel._character_values),
    "Голос": (Panel._voice_page, Panel._voice_values),
    "Розпізнавання": (Panel._speech_page, Panel._speech_values),
    "Уміння": (Panel._tools_page, Panel._tools_values),
    "Сценарії": (Panel._scenarios_page, Panel._scenarios_values),
    "Програми": (Panel._apps_page, Panel._apps_values),
    "Погода й файли": (Panel._data_page, Panel._data_values),
    "Календар і пошта": (Panel._accounts_page, lambda panel: {}),
    "Розумний дім": (Panel._home_page, lambda panel: {}),
    "Сайти": (Panel._sites_page, Panel._sites_values),
    "Мовна модель": (Panel._model_page, Panel._model_values),
    "Пам'ять": (Panel._memory_page, Panel._memory_values),
    "Система": (Panel._system_page, Panel._system_values),
}


async def _confirm(tool: Tool, args: ToolArgs) -> bool:
    return await asyncio.to_thread(windows.ask, tool.confirmation(args))


def _check_scenarios(scenarios: list[dict[str, Any]]) -> None:
    names = set()
    for scenario in scenarios:
        name = scenario["name"]
        if not name:
            raise InvalidSettings("Сценарії: дайте назву кожному сценарію.")
        if name.lower() in names:
            raise InvalidSettings(f"Сценарії: назва «{name}» повторюється.")
        names.add(name.lower())
        if not scenario["steps"]:
            raise InvalidSettings(f"Сценарії: додайте хоча б одну дію до «{name}».")
        for step in scenario["steps"]:
            if wrong := problem(StepConfig(**step)):
                raise InvalidSettings(f"Сценарій «{name}». {wrong}")


def _known_tools(config: Config) -> list[Tool]:
    """Опис усіх функцій. База нагадувань для цього не потрібна."""
    return all_tools(config, Store(":memory:"))


def _dump(config: Config) -> dict[str, Any]:
    """Усі значення, крім папок: їх вікно не змінює."""
    return config.model_dump(exclude={"memory": {"path"}, "tts": {"folder"}}, exclude_none=True)


def _apply_theme(theme: str, scale: float) -> None:
    ctk.set_appearance_mode(theme)
    ctk.set_widget_scaling(scale)
    ctk.set_window_scaling(scale)


def _shortcut_in_any_layout(event) -> None:
    """Ctrl+C, V, X, A з українською розкладкою: Tk зважає на літеру, а не на клавішу."""
    actions = {65: "<<SelectAll>>", 67: "<<Copy>>", 86: "<<Paste>>", 88: "<<Cut>>"}
    if event.keycode in actions and event.keysym.lower() not in set("acvx"):
        event.widget.event_generate(actions[event.keycode])


def run_panel(path: Path) -> int:
    try:
        config = load_config(path)
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        root = ctk.CTk()
        root.withdraw()
        messagebox.showerror("Налаштування Jarvis", f"Не вдалося прочитати {path}:\n\n{error}")
        return 1
    Panel(path, config).mainloop()
    return 0
