"""Глобальна гаряча клавіша, яку треба утримувати."""

from collections.abc import Callable, Hashable, Iterable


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

    def release(self, key: Hashable) -> None:
        self._pressed.discard(key)
        if self._active and key in self._keys:
            self._active = False
            self._on_up()


def listen(combination: str, on_down: Callable[[], None], on_up: Callable[[], None]):
    """Запускає слухач клавіатури. combination у форматі pynput: <ctrl>+<shift>+<space>."""
    from pynput import keyboard

    detector = HoldDetector(keyboard.HotKey.parse(combination), on_down, on_up)
    listener = keyboard.Listener(
        on_press=lambda key: detector.press(listener.canonical(key)),
        on_release=lambda key: detector.release(listener.canonical(key)),
    )
    listener.start()
    listener.wait()
    return listener
