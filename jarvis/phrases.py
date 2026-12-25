"""Варіанти коротких відповідей, щоб Jarvis не повторював щоразу те саме."""

import random

_last: dict[tuple[str, ...], str] = {}


def vary(*options: str) -> str:
    """Один із варіантів, але не той, що прозвучав минулого разу."""
    chosen = random.choice([option for option in options if option != _last.get(options)])
    _last[options] = chosen
    return chosen
