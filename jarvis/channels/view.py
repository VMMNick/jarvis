"""Де голосовий режим показує, що він зараз робить: у консолі або у віджеті й треї."""

from enum import StrEnum
from typing import Protocol


class State(StrEnum):
    LOADING = "Запускаюся"
    READY = "Готовий"
    LISTENING = "Слухаю"
    THINKING = "Думаю"
    SPEAKING = "Відповідаю"
    ERROR = "Помилка"


class View(Protocol):
    def show(self, state: State, text: str = "") -> None:
        """Викликається з будь-якого потоку."""

    def started(self, channel, hint: str) -> None:
        """Голосовий режим завантажено, channel уже приймає команди."""


class ConsoleView:
    def show(self, state: State, text: str = "") -> None:
        if state is State.LISTENING:
            print("Слухаю...")
        elif state is State.SPEAKING:
            print(f"Jarvis: {text}\n")
        elif state is State.THINKING and text:
            print(f"Ви: {text}")
        elif text:
            print(f"{text}\n")

    def started(self, channel, hint: str) -> None:
        print(f"Jarvis слухає. {hint} Ctrl+C закриває програму.\n")
