"""Виклики Windows API: вікна, клавіші, повідомлення, стандартні папки."""

import ctypes
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import psutil

try:
    from _ctypes import COMError
except ImportError:  # не Windows

    class COMError(Exception):
        pass


AVAILABLE = sys.platform == "win32"

_WM_CLOSE = 0x0010
_KEY_UP = 0x0002
_EXTENDED = 0x0001
_YES = 6
_ASK = 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000  # «Так/Ні», увага, типово «Ні», поверх вікон
_INFO = 0x40 | 0x40000  # без захоплення фокуса, щоб не закрити його випадковим Enter

KEYS = {
    "play_pause": (0xB3,),
    "next": (0xB0,),
    "previous": (0xB1,),
    "screenshot": (0x5B, 0x2C),  # Win + PrintScreen
    "show_desktop": (0x5B, 0x44),  # Win + D
}


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    process: str
    kind: str


def _message_box(text: str, title: str, flags: int, seconds: int) -> int:
    box = ctypes.windll.user32.MessageBoxTimeoutW
    box.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
                    ctypes.c_ushort, ctypes.c_uint]  # fmt: skip
    return box(None, text, title, flags, 0, seconds * 1000)


def ask(text: str, seconds: int = 30) -> bool:
    """Вікно «Так/Ні». Без відповіді за цей час вважається, що «Ні»."""
    return _message_box(text, "Jarvis: підтвердження", _ASK, seconds) == _YES


def notify(text: str) -> None:
    """Показує повідомлення й не чекає, доки його закриють."""
    threading.Thread(
        target=_message_box, args=(text, "Jarvis: нагадування", _INFO, 3600), daemon=True
    ).start()


def press(name: str) -> None:
    codes = KEYS[name]
    for code in codes:
        ctypes.windll.user32.keybd_event(code, 0, _EXTENDED, 0)
    for code in reversed(codes):
        ctypes.windll.user32.keybd_event(code, 0, _EXTENDED | _KEY_UP, 0)


def lock() -> bool:
    return bool(ctypes.windll.user32.LockWorkStation())


def sleep() -> bool:
    return bool(ctypes.windll.powrprof.SetSuspendState(0, 0, 0))


def windows() -> list[Window]:
    """Видимі вікна верхнього рівня."""
    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found: list[Window] = []

    def add(handle, _) -> bool:
        handle = ctypes.c_void_p(handle)
        if not user32.IsWindowVisible(handle):
            return True
        title, kind = ctypes.create_unicode_buffer(512), ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(handle, title, 512)
        user32.GetClassNameW(handle, kind, 256)
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        try:
            process = psutil.Process(owner.value).name()
        except psutil.Error:
            return True
        if title.value:
            found.append(Window(handle.value, title.value, process, kind.value))
        return True

    user32.EnumWindows(callback(add), None)
    return found


def cloaked(window: Window) -> bool:
    """Призупинені програми Windows мають вікно, якого користувач не бачить."""
    value = ctypes.c_int()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(
        ctypes.c_void_p(window.handle), 14, ctypes.byref(value), ctypes.sizeof(value)
    )
    return bool(value.value)


def close(window: Window) -> None:
    """Просить вікно закритися, як хрестик: програма ще може запитати про збереження."""
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(window.handle), _WM_CLOSE, None, None)


_FOLDERS = {
    "Desktop": "Desktop",
    "Documents": "Personal",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Pictures": "My Pictures",
    "Videos": "My Video",
    "Music": "My Music",
}


def known_folder(name: str) -> Path:
    """Стандартна папка; її могли перенести на інший диск або в OneDrive."""
    if AVAILABLE:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as folders:
                return Path(os.path.expandvars(winreg.QueryValueEx(folders, _FOLDERS[name])[0]))
        except OSError:
            pass
    return Path.home() / name


def is_known_folder(name: str) -> bool:
    return name in _FOLDERS


def _window(handle: int) -> Window | None:
    return next((window for window in windows() if window.handle == handle), None)


def active() -> Window | None:
    """Вікно, з яким зараз працює користувач; консоль самого Jarvis не рахується."""
    user32, own = ctypes.windll.user32, ctypes.windll.kernel32.GetConsoleWindow
    user32.GetForegroundWindow.restype = own.restype = ctypes.c_void_p
    handle = user32.GetForegroundWindow()
    return _window(handle) if handle and handle != own() else None


_SHOW = {"minimize": 6, "maximize": 3, "restore": 9}


def arrange(window: Window, action: str) -> None:
    user32, handle = ctypes.windll.user32, ctypes.c_void_p(window.handle)
    if action in _SHOW:
        user32.ShowWindow(handle, _SHOW[action])
    if action == "minimize":
        return
    if action == "switch" and user32.IsIconic(handle):
        user32.ShowWindow(handle, _SHOW["restore"])
    if action in ("left", "right"):
        user32.ShowWindow(handle, _SHOW["restore"])
        area = _work_area(handle)
        half = (area.right - area.left) // 2
        left = area.left + (half if action == "right" else 0)
        user32.MoveWindow(handle, left, area.top, half, area.bottom - area.top, True)
    # Windows дозволяє змінити активне вікно лише програмі, яка щойно надіслала введення.
    # Код 0xFC не відповідає жодній клавіші; Alt тут відкривав би меню й ковтав першу літеру.
    user32.keybd_event(0xFC, 0, 0, 0)
    user32.keybd_event(0xFC, 0, _KEY_UP, 0)
    user32.SetForegroundWindow(handle)


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]


class _Monitor(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_ulong),
        ("whole", _Rect),
        ("work", _Rect),
        ("flags", ctypes.c_ulong),
    ]


def _work_area(handle: ctypes.c_void_p) -> _Rect:
    """Екран, на якому стоїть вікно, без панелі завдань."""
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = ctypes.c_void_p
    info = _Monitor(size=ctypes.sizeof(_Monitor))
    monitor = ctypes.c_void_p(user32.MonitorFromWindow(handle, 2))
    user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    return info.work


class _Keyboard(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("scan", ctypes.c_ushort),
        ("flags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("extra", ctypes.c_size_t),
    ]


class _Input(ctypes.Structure):
    # Доповнення до розміру найбільшого варіанта INPUT (миша).
    _fields_ = [("type", ctypes.c_ulong), ("key", _Keyboard), ("padding", ctypes.c_ubyte * 8)]


def type_text(text: str) -> None:
    """Вводить символи Unicode напряму, тому розкладка клавіатури не важлива."""
    data = text.encode("utf-16-le")
    events = []
    for index in range(0, len(data), 2):
        unit = int.from_bytes(data[index : index + 2], "little")
        for flags in (0x0004, 0x0004 | _KEY_UP):
            events.append(_Keyboard(scan=unit, flags=flags))
    _send(events)


def send_keys(keys: list[tuple[int, int]]) -> None:
    """Клавіші одним пакетом: (код, прапорці), тож інше введення не потрапить між ними."""
    _send([_Keyboard(code=code, flags=flags) for code, flags in keys])


def _send(events: list[_Keyboard]) -> None:
    batch = (_Input * len(events))(*(_Input(type=1, key=event) for event in events))
    ctypes.windll.user32.SendInput(len(events), batch, ctypes.sizeof(_Input))


def _brightness_objects(kind: str) -> list:
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    service = comtypes.client.CoGetObject(r"winmgmts:\\.\root\wmi", dynamic=True)
    found = list(service.ExecQuery(f"SELECT * FROM {kind} WHERE Active = TRUE"))
    if not found:
        raise OSError("немає екрана з керованою яскравістю")
    return found


def brightness() -> int:
    screen = _brightness_objects("WmiMonitorBrightness")[0]
    return int(screen.Properties_.Item("CurrentBrightness").Value)


def set_brightness(level: int) -> None:
    for screen in _brightness_objects("WmiMonitorBrightnessMethods"):
        values = screen.Methods_.Item("WmiSetBrightness").InParameters.SpawnInstance_()
        values.Properties_.Item("Timeout").Value = 1
        values.Properties_.Item("Brightness").Value = level
        screen.ExecMethod_("WmiSetBrightness", values)


def turn_screen_off() -> None:
    """Екран увімкнеться від руху миші або клавіші."""
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(0xFFFF), 0x0112, 0xF170, 2)


def empty_recycle_bin() -> bool:
    # 7: без власного вікна, перебігу та звуку. Порожній кошик теж повертає помилку.
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7) == 0
