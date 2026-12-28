"""Фоновий режим: іконка біля годинника й віджет замість вікна консолі."""

import asyncio
import contextlib
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections.abc import Awaitable, Callable
from pathlib import Path

import pystray

from jarvis import icon, launcher
from jarvis.channels.view import State
from jarvis.config import Config, load_config
from jarvis.llm import LLMError
from jarvis.settings import save
from jarvis.widget import COLORS, PAUSED, Widget

MODES = {
    "active": "Лише під час розмови",
    "always": "Завжди на екрані",
    "off": "Не показувати",
}
_RETRY_SECONDS = 10
# Windows бере іконку саме такого розміру й зменшує її до розміру панелі.
_ICON_SIZE = 32
_POLL_MS = 50
_LOG_LIMIT = 1_000_000
# Windows відкидає довші підказки іконки.
_MAX_TITLE = 120

log = logging.getLogger(__name__)

Run = Callable[["Tray"], Awaitable[None]]


class Tray:
    """Реалізує View. Вікно живе в головному потоці, помічник і меню - у своїх."""

    def __init__(self, path: Path, config: Config, run: Run) -> None:
        self._path, self._run = path.resolve(), run
        self._mode = config.widget.show
        self._data = config.memory.path.parent
        self._calls: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._channel = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._state = State.LOADING
        self._paused = False
        self._icons = {state: icon.draw(_ICON_SIZE, color) for state, color in COLORS.items()}
        self._pause_icon = icon.draw(_ICON_SIZE, PAUSED)
        self._icon = pystray.Icon("jarvis", self._icons[State.LOADING], self._title(), self._menu())

    # View: викликається з потоку помічника

    def show(self, state: State, text: str = "") -> None:
        self._calls.put(lambda: self._show(state, text))

    def started(self, channel, hint: str) -> None:
        self._channel = channel
        channel.paused = self._paused
        self.show(State.READY, f"Готовий. {hint}")

    # Головний потік

    def main(self) -> int:
        _use_real_pixels()
        self._root = tk.Tk()
        self._root.title(launcher.WINDOW_TITLE)
        # Так новий Jarvis просить попередній закритися.
        self._root.protocol("WM_DELETE_WINDOW", self._root.quit)
        self._widget = Widget(
            self._root, self._mode, self._data / "widget.json", self._stop_speaking
        )
        self._show(State.LOADING, "")
        self._icon.run_detached()
        worker = threading.Thread(target=self._work, daemon=True)
        worker.start()
        self._poll()
        try:
            self._root.mainloop()
        finally:
            self._cancel_work()
            worker.join(timeout=3)
            self._icon.stop()
            # Потік іконки прибирає її з панелі сам, йому треба мить.
            time.sleep(0.2)
        return 0

    def _poll(self) -> None:
        while not self._calls.empty():
            try:
                self._calls.get()()
            except Exception:
                log.exception("Помилка у вікні")
        self._root.after(_POLL_MS, self._poll)

    def _show(self, state: State, text: str) -> None:
        self._widget.show(state, text)
        if state is not self._state:
            self._state = state
            self._refresh()

    def _refresh(self) -> None:
        ready = self._paused and self._state is State.READY
        self._icon.icon = self._pause_icon if ready else self._icons[self._state]
        self._icon.title = self._title()
        self._icon.update_menu()

    def _title(self) -> str:
        state = "На паузі" if self._paused and self._state is State.READY else self._state
        return f"Jarvis: {state.lower()}"[:_MAX_TITLE]

    # Потік помічника

    def _work(self) -> None:
        async def work() -> None:
            self._loop, self._task = asyncio.get_running_loop(), asyncio.current_task()
            while True:
                try:
                    await self._run(self)
                    return
                except LLMError as error:
                    # Ollama ще може з'явитися: її встановлюють, оновлюють або запускають вручну.
                    log.warning("%s", error)
                    self.show(State.ERROR, str(error))
                    await asyncio.sleep(_RETRY_SECONDS)

        try:
            asyncio.run(work())
        except asyncio.CancelledError:
            pass
        except Exception as error:
            log.exception("Jarvis зупинився")
            self.show(State.ERROR, f"Jarvis зупинився: {error}")

    def _cancel_work(self) -> None:
        if self._loop is not None and self._task is not None:
            with contextlib.suppress(RuntimeError):  # цикл уже закрито
                self._loop.call_soon_threadsafe(self._task.cancel)
        self._stop_speaking()

    def _stop_speaking(self) -> None:
        if self._channel is not None:
            self._channel.stop_speaking()

    # Меню: pystray викликає ці методи зі свого потоку

    def _menu(self) -> pystray.Menu:
        def later(action: Callable[[], None]):
            return lambda _icon, _item: self._calls.put(action)

        def mode_item(mode: str, title: str) -> pystray.MenuItem:
            return pystray.MenuItem(
                title,
                later(lambda: self._set_mode(mode)),
                checked=lambda _: self._mode == mode,
                radio=True,
            )

        return pystray.Menu(
            pystray.MenuItem(lambda _: self._title(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Не слухати", later(self._toggle_pause), checked=lambda _: self._paused
            ),
            pystray.MenuItem("Нова розмова", later(self._new_conversation)),
            pystray.MenuItem("Віджет", pystray.Menu(*(mode_item(*item) for item in MODES.items()))),
            pystray.MenuItem("Налаштування", later(self._open_settings), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Перезапустити", later(lambda: launcher.restart(self._path))),
            pystray.MenuItem("Вийти", later(self._root_quit)),
        )

    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        if self._channel is not None:
            self._channel.paused = self._paused
        self._widget.set_paused(self._paused)
        self._refresh()

    def _new_conversation(self) -> None:
        if self._channel is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._channel.new_conversation)
            self._widget.show(State.READY, "Почали нову розмову.")

    def _set_mode(self, mode: str) -> None:
        before, self._mode = self._mode, mode
        self._widget.set_mode(mode)
        self._icon.update_menu()
        try:
            save(self._path, {"widget": {"show": before}}, {"widget": {"show": mode}})
        except (OSError, ValueError):
            log.exception("Не вдалося записати вибір віджета")

    def _open_settings(self) -> None:
        subprocess.Popen(
            [sys.executable, "-m", "jarvis", "--settings", "--config", str(self._path)],
            cwd=self._path.parent,
        )

    def _root_quit(self) -> None:
        self._root.quit()


def _use_real_pixels() -> None:
    """Без цього Windows розтягує вікно на екранах із масштабом, і текст розмитий."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)


def _log_to(path: Path) -> None:
    """У pythonw немає консолі, а бібліотеки й далі пишуть у stdout і stderr."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "w" if path.is_file() and path.stat().st_size > _LOG_LIMIT else "a"
    sys.stdout = sys.stderr = path.open(mode, encoding="utf-8", buffering=1)
    logging.basicConfig(
        level=logging.WARNING, format="%(asctime)s %(name)s: %(message)s", force=True
    )


def run_tray(path: Path, model: str | None, replace: bool, run: Callable) -> int:
    """run(config, view) запускає помічника й голос."""
    if replace:
        launcher.close_running()
    elif launcher.running():
        _message("Jarvis уже працює: його іконка біля годинника.")
        return 0
    try:
        config = load_config(path)
        if model:
            config.llm.model = model
        _log_to(config.memory.path.parent / "jarvis.log")
        code = Tray(path, config, lambda view: run(config, view)).main()
    except Exception as error:
        log.exception("Не вдалося запустити")
        _message(f"Jarvis не запустився:\n\n{error}")
        code = 1
    # Розпізнавання у фоновому потоці перервати не можна, тому виходимо, не чекаючи на нього.
    sys.stdout and sys.stdout.flush()
    os._exit(code)


def _message(text: str) -> None:
    if sys.platform == "win32":
        import ctypes

        # Значок «i», поверх інших вікон.
        ctypes.windll.user32.MessageBoxW(None, text, "Jarvis", 0x40 | 0x40000 | 0x10000)
    else:
        print(text)
