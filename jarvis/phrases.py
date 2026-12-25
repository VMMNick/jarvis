"""Варіанти коротких відповідей, щоб Jarvis не повторював щоразу те саме."""

import random

_last: dict[tuple[str, ...], str] = {}


def vary(*options: str) -> str:
    """Один із варіантів, але не той, що прозвучав минулого разу."""
    fresh = [option for option in options if option != _last.get(options)]
    chosen = random.choice(fresh or options)
    _last[options] = chosen
    return chosen
