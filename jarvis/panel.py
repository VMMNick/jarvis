"""Вікно налаштувань: python -m jarvis --settings"""

import logging
import os
import queue
import threading
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk
from pydantic import ValidationError

from jarvis import launcher
from jarvis.config import Config, TTSConfig, load_config
from jarvis.settings import app_key, hotkey_from_keys, hotkey_title, local_addresses, save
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
SAMPLE = "Привіт! Я Джарвіс. Так звучатиме мій голос."

MUTED = ("gray40", "gray65")
CARD = ("gray95", "gray17")
ERROR = ("#b3261e", "#ff8a80")
# Стільки рядків тексту вміщує картка поруч із полем керування.
HINT_WIDTH = 330

log = logging.getLogger(__name__)


class Choice(ctk.CTkOptionMenu):
    """Список, де видно зрозумілу назву, а зберігається значення з config.toml."""

    def __init__(self, master, options: Mapping[str, Any], value: Any) -> None:
        super().__init__(master, width=230, dynamic_resizing=False)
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


class Pairs(ctk.CTkFrame):
    """Редагований список рядків із двох полів: програми або вимова назв."""

    def __init__(
        self, master, hints: tuple[str, str], widths: tuple[int, int], browse=False
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._hints, self._widths, self._browse = hints, widths, browse
        self._rows: list[tuple[ctk.CTkFrame, str, ctk.CTkEntry, ctk.CTkEntry]] = []

    def add(self, first: str = "", second: str = "", key: str = "") -> None:
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=3)
        entries = []
        for hint, width, text in zip(self._hints, self._widths, (first, second), strict=True):
            entry = ctk.CTkEntry(row, width=width, placeholder_text=hint)
            if text:
                entry.insert(0, text)
            entry.pack(side="left", padx=(0, 8))
            entries.append(entry)
        item = (row, key, *entries)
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

    def rows(self) -> list[tuple[str, str, str]]:
        """(ключ, перше поле, друге поле) без порожніх рядків."""
        rows = [
            (key, first.get().strip(), second.get().strip()) for _, key, first, second in self._rows
        ]
        return [row for row in rows if row[1] or row[2]]

    def _remove(self, item) -> None:
        self._rows.remove(item)
        item[0].destroy()

    def _pick(self, entry: ctk.CTkEntry) -> None:
        if path := pick_program():
            entry.delete(0, "end")
            entry.insert(0, path)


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
        self.geometry("860x640")
        self.minsize(820, 480)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind_all("<Control-KeyPress>", _shortcut_in_any_layout, add=True)

        self._path = path
        self._results: queue.Queue[Callable[[], None]] = queue.Queue()
        self._pages: dict[str, ctk.CTkScrollableFrame] = {}
        self._buttons: dict[str, ctk.CTkButton] = {}
        self._speaker: tuple[TTSConfig, Any] | None = None
        self._stop_speaking = threading.Event()

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._sidebar = ctk.CTkFrame(self, width=180, corner_radius=0)
        self._sidebar.grid(row=0, column=0, rowspan=2, sticky="ns")
        ctk.CTkLabel(self._sidebar, text="Jarvis", font=ctk.CTkFont(size=22, weight="bold")).pack(
            anchor="w", padx=20, pady=(20, 16)
        )
        self._voice_page(config)
        self._speech_page(config)
        self._apps_page(config)
        self._data_page(config)
        self._model_page(config)
        self._sites_page(config)
        self._footer()
        self.show("Голос")

        self._saved = self.collect()
        self._load_models(config)
        self._poll()

    # Сторінки

    def _voice_page(self, config: Config) -> None:
        page = self._page("Голос")
        self._hotkey = HotkeyButton(
            self._row(page, "Клавіші для розмови", "Утримуйте їх, поки говорите."),
            config.voice.hotkey,
            lambda text: self._say(text, error=True),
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
        for widget in (self._hotkey, self._voice, self._speed, self._volume, self._preview):
            widget.pack()

        card = self._card(
            page, "Вимова назв", "Як читати іноземні слова. Решту Jarvis читає по літерах."
        )
        self._pronounce = Pairs(card, ("Як пишеться", "Як вимовляти"), (230, 230))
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
                "Українська точніша для звичайної мови, Whisper можна підказати свої слова.",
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
        self._stt_model.pack()
        self._device.pack()
        self._compute_type = (config.stt.device, config.stt.compute_type)
        card = self._card(
            page,
            "Приклади ваших команд",
            "Підказка лише для моделей Whisper: команди й назви, які вони погано розуміють.",
        )
        self._prompt = self._textbox(card, config.stt.prompt, 150)

    def _apps_page(self, config: Config) -> None:
        page = self._page("Програми")
        self._start_menu = ctk.CTkSwitch(
            self._row(
                page,
                "Програми й ігри з меню «Пуск»",
                "Якщо вимкнути, Jarvis відкриватиме лише те, що є в списку нижче.",
            ),
            text="",
            width=48,
        )
        if config.programs.start_menu:
            self._start_menu.select()
        self._start_menu.pack()
        card = self._card(
            page,
            "Власний список",
            "Програми, яких немає в меню «Пуск», або з іншим шляхом. Цей список важливіший.",
        )
        self._apps = Pairs(card, ("Назва", "Шлях до .exe"), (170, 250), browse=True)
        for key, app in config.apps.items():
            self._apps.add(app.title, app.path, key)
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
        self._think = ctk.CTkSwitch(
            self._row(page, "Роздуми", "Відповіді точніші, але значно повільніші."),
            text="",
            width=48,
        )
        if config.llm.think:
            self._think.select()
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
        self._history = Slider(
            self._row(page, "Пам'ять розмови", "Скільки останніх запитів Jarvis враховує."),
            0,
            20,
            1,
            config.memory.history_exchanges,
            "{:.0f}".format,
        )
        self._context = Choice(
            self._row(page, "Розмір контексту", "Більший займає більше відеопам'яті."),
            {str(size): size for size in (4096, 8192, 16384, 32768)},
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
        for widget in (
            self._llm_model,
            self._think,
            self._temperature,
            self._history,
            self._context,
            self._llm_timeout,
        ):
            widget.pack()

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

    # Складники сторінок

    def _page(self, title: str) -> ctk.CTkScrollableFrame:
        page = ctk.CTkScrollableFrame(self, fg_color="transparent", corner_radius=0)
        ctk.CTkLabel(page, text=title, font=ctk.CTkFont(size=20, weight="bold")).pack(
            anchor="w", padx=8, pady=(12, 8)
        )
        button = ctk.CTkButton(
            self._sidebar,
            text=title,
            width=160,
            height=34,
            anchor="w",
            text_color=("gray10", "gray90"),
            hover_color=("gray75", "gray30"),
            command=lambda: self.show(title),
        )
        button.pack(padx=10, pady=2)
        self._pages[title], self._buttons[title] = page, button
        return page

    def show(self, title: str) -> None:
        for name, page in self._pages.items():
            if name == title:
                page.grid(row=0, column=1, sticky="nsew", padx=(12, 4))
            else:
                page.grid_forget()
            self._buttons[name].configure(
                fg_color=("gray75", "gray30") if name == title else "transparent"
            )

    def _row(self, page, title: str, hint: str = "") -> ctk.CTkFrame:
        """Картка з назвою ліворуч; повертає місце праворуч для поля керування."""
        card = ctk.CTkFrame(page, fg_color=CARD)
        card.pack(fill="x", padx=8, pady=4)
        slot = ctk.CTkFrame(card, fg_color="transparent")
        slot.pack(side="right", padx=16, pady=12)
        texts = ctk.CTkFrame(card, fg_color="transparent")
        texts.pack(side="left", fill="x", padx=16, pady=8)
        self._texts(texts, title, hint, HINT_WIDTH)
        return slot

    def _card(self, page, title: str, hint: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(page, fg_color=CARD)
        card.pack(fill="x", padx=8, pady=4)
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
        """Поточні значення полів у будові config.toml."""
        return {
            "llm": {
                "model": self._llm_model.value(),
                "context": self._context.value(),
                "think": bool(self._think.get()),
                "temperature": self._temperature.value(),
                "timeout_seconds": self._llm_timeout.value(),
            },
            "memory": {"history_exchanges": self._history.value()},
            "web": {
                "timeout_seconds": self._web_timeout.value(),
                "allow_local": local_addresses(self._local.get("1.0", "end")),
            },
            "programs": {"start_menu": bool(self._start_menu.get())},
            "files": {"folders": self._collect_folders()},
            "weather": {"city": self._collect_city()},
            "voice": {"hotkey": self._hotkey.value()},
            "stt": {
                "model": self._stt_model.value(),
                "device": self._device.value(),
                "compute_type": self._compute(),
                "prompt": self._prompt.get("1.0", "end").strip(),
            },
            "tts": {
                "voice": self._voice.value(),
                "speed": self._speed.value(),
                "volume": self._volume.value(),
                "pronounce": self._collect_pronounce(),
            },
            "apps": self._collect_apps(),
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

    def _compute(self) -> str:
        device, compute_type = self._compute_type
        if self._device.value() == device:
            return compute_type
        return "int8" if self._device.value() == "cpu" else "int8_float32"

    def _collect_pronounce(self) -> dict[str, str]:
        rows = self._pronounce.rows()
        for _, name, spoken in rows:
            if not (name and spoken):
                raise InvalidSettings(f"Вимова: заповніть обидва поля для «{name or spoken}».")
        return {name: spoken for _, name, spoken in rows}

    def _collect_apps(self) -> dict[str, dict[str, str]]:
        rows = self._apps.rows()
        apps: dict[str, dict[str, str]] = {}
        taken = {key for key, _, _ in rows if key}
        for key, title, path in rows:
            path = path.strip('"')
            if not (title and path):
                raise InvalidSettings(f"Програми: заповніть назву й шлях для «{title or path}».")
            if not key:
                key = app_key(path, taken)
                taken.add(key)
            apps[key] = {"title": title, "path": path}
        return apps

    def save(self) -> bool:
        try:
            values = self.collect()
            save(self._path, self._saved, values)
        except InvalidSettings as error:
            self._say(str(error), error=True)
            return False
        except (OSError, ValueError) as error:
            self._say(f"Не вдалося зберегти: {error}", error=True)
            return False
        self._saved = values
        missing = [
            app["title"]
            for app in values["apps"].values()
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
        self._preview.configure(state="disabled", text="Готую голос…")

        def work() -> None:
            from jarvis.speech.tts import TextToSpeech

            if self._speaker is None or self._speaker[0] != config:
                self._speaker = (config, TextToSpeech(config))
            self._speaker[1].speak(SAMPLE, self._stop_speaking)

        def done(_, error: Exception | None) -> None:
            self._preview.configure(state="normal", text="Прослухати")
            if error:
                self._say(f"Не вдалося озвучити: {error}", error=True)

        self._background(work, done)

    def _load_models(self, config: Config) -> None:
        def work() -> list[str]:
            import ollama

            client = ollama.Client(host=config.llm.host, timeout=5, trust_env=False)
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
            except Exception as caught:
                log.warning("Помилка у фоні", exc_info=True)
                result, error = None, caught
            self._results.put(lambda: done(result, error))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        while not self._results.empty():
            self._results.get()()
        self.after(100, self._poll)

    def _say(self, text: str, error: bool = False) -> None:
        self._status.configure(text=text, text_color=ERROR if error else MUTED)

    def _close(self) -> None:
        try:
            changed = self.collect() != self._saved
        except InvalidSettings:
            changed = True
        if changed:
            answer = messagebox.askyesnocancel("Налаштування Jarvis", "Зберегти зміни?")
            if answer is None or (answer and not self.save()):
                return
        self._stop_speaking.set()
        self.destroy()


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
