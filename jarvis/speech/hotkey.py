"""Глобальна гаряча клавіша, яку треба утримувати."""

from collections.abc import Callable, Hashable, Iterable

_KEY_DOWN = (0x0100, 0x0104)  # WM_KEYDOWN, WM_SYSKEYDOWN


class HoldDetector:
    """Повідомляє, коли всі клавіші комбінації натиснуто і коли першу з них відпущено."""

    def __init__(
        self, keys: Iterable[Hashable], on_down: Callable[[], None], on_up: Callable[[], None]
    ) -> None:
        self._keys = frozenset(keys)
        self._pressed: set[Hashable] = set()
        self._active = False
        self._on_down, self._on_up = on_down, on_up

    def press(self, key: Hashable) -> None:
        if key in self._keys:
            self._pressed.add(key)
            # Windows повторює натискання, поки клавішу утримують.
            if self._pressed == self._keys and not self._active:
                self._active = True
                self._on_down()

    def completes(self, key: Hashable) -> bool:
        return self._pressed | {key} == self._keys

    def release(self, key: Hashable) -> None:
        self._pressed.discard(key)
        if self._active and key in self._keys:
            self._active = False
            self._on_up()


class KeyGuard:
    """Не пропускає останню клавішу комбінації далі, до активного вікна.

    Інакше Ctrl+Shift+Пробіл замінив би виділений текст пробілом.
    """

    def __init__(self, detector: HoldDetector, key: Hashable) -> None:
        self._detector, self._key = detector, key
        self._held = False

    def takes(self, down: bool) -> bool:
        if not down:
            taken, self._held = self._held, False
            if taken:
                self._detector.release(self._key)
            return taken
        if self._detector.completes(self._key):
            self._held = True
            self._detector.press(self._key)
        # Модифікатори вже могли відпустити, а Windows далі повторює саму клавішу.
        return self._held


def listen(combination: str, on_down: Callable[[], None], on_up: Callable[[], None]):
    """Запускає слухач клавіатури. combination у форматі pynput: <ctrl>+<shift>+<space>."""
    from pynput import keyboard

    keys = keyboard.HotKey.parse(combination)
    detector = HoldDetector(keys, on_down, on_up)
    # Клавіші з кодом, як-от пробіл чи F9; модифікатори й літери сюди не входять.
    guards = {key.vk: KeyGuard(detector, key) for key in keys if getattr(key, "vk", None)}

    def filter_event(message: int, data) -> None:
        guard = guards.get(data.vkCode)
        if guard and guard.takes(message in _KEY_DOWN):
            listener.suppress_event()

    listener = keyboard.Listener(
        on_press=lambda key: detector.press(listener.canonical(key)),
        on_release=lambda key: detector.release(listener.canonical(key)),
        win32_event_filter=filter_event,
    )
    listener.start()
    listener.wait()
    return listener
