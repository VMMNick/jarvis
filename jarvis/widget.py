"""Невеликий віджет поверх вікон: слухаю, думаю, відповідаю. Не забирає фокус у роботи."""

import json
import math
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw, ImageTk

from jarvis.channels.view import State

COLORS = {
    State.LOADING: "#8a93a3",
    State.READY: "#4c8dff",
    State.LISTENING: "#ff5a5f",
    State.THINKING: "#f5b83d",
    State.SPEAKING: "#36c98f",
    State.ERROR: "#ff8a80",
}
_BACKGROUND = "#171a21"
_TEXT = "#eef1f6"
_MUTED = "#9aa3b2"

_FRAMES = 24
_FRAME_MS = 50
_ORB = 30
_TEXT_WIDTH = 300
_MARGIN = 16
_MAX_TEXT = 160
# Скільки повідомлення ще видно, коли Jarvis закінчив.
_LINGER_MS = {State.READY: 3000, State.ERROR: 10000}

_DRAG_PIXELS = 4


def orb(color: str, size: int, pulse: float = 0.0) -> Image.Image:
    """Кулька з ореолом; pulse від 0 до 1 визначає розмір ореола."""
    scale = 4
    side = size * scale
    image = Image.new("RGBA", (side, side))
    draw = ImageDraw.Draw(image)
    center = side / 2

    def disc(radius: float, alpha: int) -> None:
        box = (center - radius, center - radius, center + radius, center + radius)
        layer = Image.new("RGBA", image.size)
        ImageDraw.Draw(layer).ellipse(box, fill=(*_rgb(color), alpha))
        image.alpha_composite(layer)

    disc(center * (0.62 + 0.36 * pulse), 70)
    disc(center * 0.56, 255)
    shine = center * 0.16
    x = y = center * 0.8
    draw = ImageDraw.Draw(image)
    draw.ellipse((x - shine, y - shine, x + shine, y + shine), fill=(255, 255, 255, 200))
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _rgb(color: str) -> tuple[int, ...]:
    return tuple(bytes.fromhex(color[1:]))


def shorten(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= _MAX_TEXT:
        return text
    return text[:_MAX_TEXT].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


def place(
    corner: tuple[int, int] | None,
    size: tuple[int, int],
    area: tuple[int, int, int, int],
    margin: int,
) -> tuple[int, int]:
    """Лівий верхній кут вікна. corner - його правий нижній кут, вибраний користувачем."""
    left, top, right, bottom = area
    x, y = corner or (right - margin, bottom - margin)
    # Монітор могли від'єднати, а довга відповідь може не вміститися біля краю.
    x = max(left + size[0], min(x, right))
    y = max(top + size[1], min(y, bottom))
    return x - size[0], y - size[1]


class Widget:
    """Працює в потоці Tk. mode: active, always або off."""

    def __init__(
        self, root: tk.Tk, mode: str, position: Path, on_click: Callable[[], None]
    ) -> None:
        self._root, self._mode, self._position, self._on_click = root, mode, position, on_click
        self._scale = root.winfo_fpixels("1i") / 96
        self._state = State.LOADING
        self._text = ""
        self._visible = False
        self._corner = self._load_corner()
        self._hide_job: str | None = None
        self._animation: str | None = None
        self._frame = 0
        self._drag: tuple[int, int, int, int] | None = None
        self._moved = False
        self._build()

    def show(self, state: State, text: str = "") -> None:
        # Після відповіді її текст ще трохи лишається на екрані.
        if state is not State.READY or text:
            self._text = shorten(text) or f"{state}…"
        self._state = state
        self._cancel(self._hide_job)
        self._hide_job = None
        if state in _LINGER_MS:
            self._hide_job = self._root.after(_LINGER_MS[state], self._settle)
        self._render()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        if mode == "always" or self._hide_job is None and self._state is not State.READY:
            self._render()
        elif mode == "off" or self._state is State.READY:
            self._set_visible(False)

    def _settle(self) -> None:
        """Розмову закінчено: лишаємо саму кульку або ховаємося."""
        self._hide_job = None
        self._text = ""
        self._render()

    def _build(self) -> None:
        root = self._root
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=_BACKGROUND)
        gap = self._px(10)
        self._orb = tk.Label(root, bg=_BACKGROUND, bd=0)
        self._orb.pack(side="left", padx=gap, pady=gap)
        self._label = tk.Label(
            root,
            bg=_BACKGROUND,
            bd=0,
            font=("Segoe UI", 10),
            justify="left",
            wraplength=self._px(_TEXT_WIDTH),
        )
        size = self._px(_ORB)
        self._images = {
            state: [
                ImageTk.PhotoImage(
                    orb(color, size, 0.5 - 0.5 * math.cos(2 * math.pi * frame / _FRAMES)),
                    master=root,
                )
                for frame in range(_FRAMES)
            ]
            for state, color in COLORS.items()
        }
        for part in (root, self._orb, self._label):
            part.bind("<ButtonPress-1>", self._press)
            part.bind("<B1-Motion>", self._move)
            part.bind("<ButtonRelease-1>", self._release)
        root.update_idletasks()
        self._window = _native_window(root)

    def _render(self) -> None:
        visible = self._mode == "always" or self._mode == "active" and bool(self._text)
        if visible:
            if self._text:
                muted = self._state in (State.LOADING, State.LISTENING, State.THINKING)
                self._label.configure(text=self._text, fg=_MUTED if muted else _TEXT)
                self._label.pack(side="left", padx=(0, self._px(14)), pady=self._px(8))
            else:
                self._label.pack_forget()
            self._draw()
            self._root.update_idletasks()
            size = self._root.winfo_reqwidth(), self._root.winfo_reqheight()
            x, y = place(self._corner, size, self._area(), self._px(_MARGIN))
            self._root.geometry(f"{size[0]}x{size[1]}+{x}+{y}")
        self._set_visible(visible)

    def _set_visible(self, visible: bool) -> None:
        if visible != self._visible:
            self._visible = visible
            self._window.show(visible)
        moving = visible and self._state not in (State.READY, State.ERROR)
        if moving and self._animation is None:
            self._animate()
        elif not moving:
            self._cancel(self._animation)
            self._animation = None

    def _animate(self) -> None:
        self._frame = (self._frame + 1) % _FRAMES
        self._draw()
        self._animation = self._root.after(_FRAME_MS, self._animate)

    def _draw(self) -> None:
        still = self._state in (State.READY, State.ERROR)
        self._orb.configure(image=self._images[self._state][0 if still else self._frame])

    def _press(self, event) -> None:
        self._drag = event.x_root, event.y_root, self._root.winfo_x(), self._root.winfo_y()
        self._moved = False

    def _move(self, event) -> None:
        if self._drag is None:
            return
        from_x, from_y, x, y = self._drag
        dx, dy = event.x_root - from_x, event.y_root - from_y
        # Рука тремтить: невеликий зсув лишається клацанням.
        if self._moved or max(abs(dx), abs(dy)) >= self._px(_DRAG_PIXELS):
            self._moved = True
            self._root.geometry(f"+{x + dx}+{y + dy}")

    def _release(self, event) -> None:
        self._drag = None
        if not self._moved:
            self._on_click()
            return
        self._root.update_idletasks()
        self._corner = (
            self._root.winfo_x() + self._root.winfo_width(),
            self._root.winfo_y() + self._root.winfo_height(),
        )
        self._position.parent.mkdir(parents=True, exist_ok=True)
        self._position.write_text(json.dumps(self._corner), encoding="utf-8")

    def _area(self) -> tuple[int, int, int, int]:
        """Екран без панелі завдань, а для перетягнутого віджета всі монітори разом."""
        if sys.platform == "win32":
            return _desktop() if self._corner else _work_area()
        return 0, 0, self._root.winfo_screenwidth(), self._root.winfo_screenheight()

    def _load_corner(self) -> tuple[int, int] | None:
        try:
            x, y = json.loads(self._position.read_text(encoding="utf-8"))
            return int(x), int(y)
        except (OSError, ValueError, TypeError):
            return None

    def _px(self, value: int) -> int:
        return round(value * self._scale)

    def _cancel(self, job: str | None) -> None:
        if job is not None:
            self._root.after_cancel(job)


class _TkWindow:
    def __init__(self, root: tk.Tk) -> None:
        self._root = root

    def show(self, visible: bool) -> None:
        if visible:
            self._root.deiconify()
        else:
            self._root.withdraw()


class _WindowsWindow:
    """Показує вікно без активації: Tk сам забрав би фокус у програми, де ви працюєте."""

    def __init__(self, root: tk.Tk) -> None:
        import ctypes

        self._user32 = ctypes.windll.user32
        self._root = root
        # Tk створює справжнє вікно лише під час першого показу, тому показуємо його прозорим.
        focused = self._user32.GetForegroundWindow()
        root.attributes("-alpha", 0.0)
        root.deiconify()
        root.update()
        self._handle = int(root.wm_frame(), 16)
        # Без кнопки на панелі завдань (TOOLWINDOW) і без активації клацанням (NOACTIVATE).
        style = self._user32.GetWindowLongW(self._handle, -20)
        self._user32.SetWindowLongW(self._handle, -20, style | 0x80 | 0x08000000)
        # Заокруглені кути Windows 11; старіша Windows просто поверне помилку.
        rounded = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(self._handle, 33, ctypes.byref(rounded), 4)
        self.show(False)
        root.attributes("-alpha", 0.96)
        if focused:
            self._user32.SetForegroundWindow(focused)

    def show(self, visible: bool) -> None:
        self._user32.ShowWindow(self._handle, 4 if visible else 0)
        if visible:
            # Поверх вікон, без зміни розміру, місця й активності.
            self._user32.SetWindowPos(self._handle, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)


def _native_window(root: tk.Tk):
    return _WindowsWindow(root) if sys.platform == "win32" else _TkWindow(root)


def _work_area() -> tuple[int, int, int, int]:
    import ctypes
    from ctypes import wintypes

    area = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)
    return area.left, area.top, area.right, area.bottom


def _desktop() -> tuple[int, int, int, int]:
    import ctypes

    x, y, width, height = (ctypes.windll.user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
    return x, y, x + width, y + height
