"""Виділений текст будь-якої програми: копіювання й вставлення через буфер обміну Windows.

Те, що користувач сам скопіював раніше, після роботи повертається в буфер.
"""

import ctypes
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass

from jarvis import windows

_TEXT = 13  # CF_UNICODETEXT
# Дескриптори GDI й дані, які малює власник буфера: їх не можна скопіювати як байти.
# Для зображень Windows сама тримає поруч CF_DIB.
_NOT_BYTES = {2, 3, 9, 14, 0x80, 0x81, 0x82, 0x83, 0x8E, *range(0x200, 0x400)}
# Посилання на об'єкти програми, яка копіювала; без неї вони не діють.
_LINKS = {"DataObject", "Ole Private Data"}
# Журнал буфера (Win+V) не записує вміст із цією позначкою.
_HIDDEN = "ExcludeClipboardContentFromMonitorProcessing"
# Сюди браузери й редактори на Chromium записують власні дані, серед них і VS Code.
_EDITOR = "Chromium Web Custom MIME Data Format"
_LIMIT = 64 * 1024 * 1024

_CTRL, _SHIFT, _ALT, _INSERT, _V = 0x11, 0x10, 0x12, 0x2D, 0x56
_MODIFIERS = (_CTRL, _SHIFT, _ALT, 0x5B, 0x5C)
_RENDER = 0x0305  # WM_RENDERFORMAT

_COPY_SECONDS = 0.8
_PASTE_SECONDS = 2.0
# Програма може читати буфер кілька разів поспіль або заповнювати його частинами.
_SETTLE_SECONDS = 0.3


@dataclass(frozen=True)
class Selection:
    text: str
    # VS Code без виділення копіює весь рядок і позначає це.
    whole_line: bool = False
    # Скопійовано саме з редактора коду, а не з вбудованого в нього термінала.
    editor: bool = False


class ClipboardError(OSError):
    """Буфер обміну зайняла інша програма."""


def _user32():
    user32, pointer = ctypes.windll.user32, ctypes.c_void_p
    user32.OpenClipboard.argtypes = [pointer]
    user32.GetClipboardData.restype = pointer
    user32.SetClipboardData.argtypes = [ctypes.c_uint, pointer]
    user32.SetClipboardData.restype = pointer
    user32.GetOpenClipboardWindow.restype = pointer
    user32.GetForegroundWindow.restype = pointer
    user32.GetWindowThreadProcessId.argtypes = [pointer, pointer]
    user32.DefWindowProcW.argtypes = [pointer, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.CreateWindowExW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                       ctypes.c_ulong, *[ctypes.c_int] * 4, *[pointer] * 4]  # fmt: skip
    user32.CreateWindowExW.restype = pointer
    user32.DestroyWindow.argtypes = [pointer]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    return user32


def _kernel32():
    kernel32, pointer = ctypes.windll.kernel32, ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalSize.argtypes = [pointer]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [pointer]
    kernel32.GlobalFree.argtypes = kernel32.GetModuleHandleW.argtypes = [pointer]
    kernel32.GlobalAlloc.restype = kernel32.GlobalLock.restype = pointer
    kernel32.GetModuleHandleW.restype = pointer
    return kernel32


@contextmanager
def _window(kind: str = "STATIC"):
    """Невидиме вікно лише для повідомлень: без власника буфер не приймає даних."""
    user32 = _user32()
    window = user32.CreateWindowExW(0, kind, None, 0, 0, 0, 0, 0, -3, None, None, None)
    try:
        yield window
    finally:
        user32.DestroyWindow(window)


@contextmanager
def _opened(owner: int | None = None):
    user32 = _user32()
    for _ in range(50):
        if user32.OpenClipboard(owner):
            break
        time.sleep(0.02)
    else:
        raise ClipboardError("Буфер обміну зайнятий іншою програмою.")
    try:
        yield user32
    finally:
        user32.CloseClipboard()


def _get(user32, kind: int) -> bytes | None:
    kernel32 = _kernel32()
    handle = user32.GetClipboardData(kind)
    if not handle or not (size := kernel32.GlobalSize(handle)) or size > _LIMIT:
        return None
    if not (address := kernel32.GlobalLock(handle)):
        return None
    try:
        return ctypes.string_at(address, size)
    finally:
        kernel32.GlobalUnlock(handle)


def _set(user32, kind: int, data: bytes) -> None:
    kernel32 = _kernel32()
    handle = kernel32.GlobalAlloc(0x0002, len(data))
    if not handle:
        raise MemoryError
    ctypes.memmove(kernel32.GlobalLock(handle), data, len(data))
    kernel32.GlobalUnlock(handle)
    if not user32.SetClipboardData(kind, handle):
        kernel32.GlobalFree(handle)


def _format(name: str) -> int:
    return ctypes.windll.user32.RegisterClipboardFormatW(name)


def _snapshot() -> dict[int, bytes]:
    skipped = _NOT_BYTES | {_format(name) for name in _LINKS}
    saved, kind = {}, 0
    with _opened() as user32:
        while kind := user32.EnumClipboardFormats(kind):
            if kind not in skipped and (data := _get(user32, kind)) is not None:
                saved[kind] = data
    return saved


def _restore(saved: dict[int, bytes]) -> None:
    with _window() as window, _opened(window) as user32:
        user32.EmptyClipboard()
        for kind, data in saved.items():
            _set(user32, kind, data)
        _set(user32, _format(_HIDDEN), b"\0")


def _encoded(text: str) -> bytes:
    return (re.sub(r"\r?\n", "\r\n", text) + "\0").encode("utf-16-le")


def put(text: str) -> None:
    """Лишає текст у буфері, щоб користувач вставив його сам."""
    with _window() as window, _opened(window) as user32:
        user32.EmptyClipboard()
        _set(user32, _TEXT, _encoded(text))


def _press(modifier: int, key: int) -> None:
    """Натискає комбінацію, дочекавшись, доки користувач відпустить клавіші голосу."""
    user32 = _user32()
    deadline = time.monotonic() + 2
    while any(user32.GetAsyncKeyState(code) < 0 for code in _MODIFIERS):
        if time.monotonic() > deadline:
            raise ClipboardError("Відпустіть клавіші й повторіть.")
        time.sleep(0.02)
    extended = 1 if key == _INSERT else 0
    windows.send_keys([(modifier, 0), (key, extended), (key, extended | 2), (modifier, 2)])


def copy_selection() -> Selection | None:
    """Виділене в активному вікні або None, якщо нічого не виділено.

    Ctrl+Insert, а не Ctrl+C: у терміналі Ctrl+C зупинив би програму, яка там працює.
    """
    user32 = _user32()
    saved = _snapshot()
    before = number = user32.GetClipboardSequenceNumber()
    _press(_CTRL, _INSERT)
    changed = deadline = time.monotonic() + _COPY_SECONDS
    while (now := time.monotonic()) < deadline or number != before:
        if (current := user32.GetClipboardSequenceNumber()) != number:
            number, changed = current, now
        if number != before and now - changed > _SETTLE_SECONDS:
            break
        time.sleep(0.02)
    if number == before:
        return None
    try:
        with _opened():
            data = _get(user32, _TEXT) or b""
            extra = _get(user32, _format(_EDITOR)) or b""
    finally:
        _restore(saved)
    text = data.decode("utf-16-le", "replace").split("\0", 1)[0]
    marks = extra.decode("utf-16-le", "ignore")
    return Selection(
        text.replace("\r\n", "\n"),
        '"isFromEmptySelection":true' in marks,
        "vscode-editor-data" in marks,
    )


_PROCEDURE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t
)


class _WindowClass(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("procedure", _PROCEDURE),
        ("class_extra", ctypes.c_int),
        ("window_extra", ctypes.c_int),
        ("instance", ctypes.c_void_p),
        ("icon", ctypes.c_void_p),
        ("cursor", ctypes.c_void_p),
        ("background", ctypes.c_void_p),
        ("menu", ctypes.c_wchar_p),
        ("name", ctypes.c_wchar_p),
    ]


def _process(user32, window: int | None) -> int:
    owner = ctypes.c_ulong()
    if window:
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
    return owner.value


def paste(text: str) -> bool:
    """Вставляє текст замість виділеного. False, якщо програма його не взяла.

    У буфер іде лише обіцянка тексту. Windows просить сам текст, коли його хтось читає:
    так видно, чи взяла його програма. Якщо ні, текст лишається в буфері.
    """
    user32, kernel32 = _user32(), _kernel32()
    target = _process(user32, user32.GetForegroundWindow())
    taken = False

    def handle(window, message, first, second):
        nonlocal taken
        if message == _RENDER:
            reader = _process(user32, user32.GetOpenClipboardWindow())
            _set(user32, first, _encoded(text))
            # Менеджер буфера теж міг прочитати текст, це не вставлення.
            taken = taken or reader in (0, target)
            return 0
        return user32.DefWindowProcW(window, message, first, second)

    instance = kernel32.GetModuleHandleW(None)
    name = f"JarvisPaste{time.monotonic_ns()}"
    kind = _WindowClass(procedure=_PROCEDURE(handle), instance=instance, name=name)
    user32.RegisterClassW(ctypes.byref(kind))
    saved = _snapshot()
    try:
        with _window(name) as window:
            with _opened(window):
                user32.EmptyClipboard()
                user32.SetClipboardData(_TEXT, None)
                _set(user32, _format(_HIDDEN), b"\0")
            _press(_CTRL, _V)
            _pump(user32, _PASTE_SECONDS, lambda: taken)
            _pump(user32, _SETTLE_SECONDS if taken else 0, lambda: False)
            if taken:
                _restore(saved)
            else:
                put(text)
    except ClipboardError:
        _restore(saved)
        raise
    finally:
        user32.UnregisterClassW(name, ctypes.c_void_p(instance))
    return taken


def _pump(user32, seconds: float, done) -> None:
    message = (ctypes.c_byte * 64)()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not done():
        while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user32.DispatchMessageW(ctypes.byref(message))
        time.sleep(0.01)
