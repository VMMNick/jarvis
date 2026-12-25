"""Повертає розпізнаним на слух іноземним назвам їхній запис: «віяскот» стає «VS Code»."""

import re
from collections.abc import Mapping
from difflib import SequenceMatcher

# Лише після слів про запуск, щоб не чіпати звичайну мову: «курс» схожий на Cursor.
_LAUNCH = re.compile(r"\b(?:відкри|відки|запус|вруб|увімкн|вмикн|закри|перемкн)\w*", re.IGNORECASE)
_WORD = re.compile(r"[\w'’]+")
_LONGEST = 4
_SIMILAR = 0.82
# Звуки, які найчастіше плутаються.
_FOLD = str.maketrans("дбзґгжйїия", "тпсххшіііе", "ь'’- ")


def _fold(text: str) -> str:
    return re.sub(r"(.)\1", r"\1", text.lower().replace("є", "іе").translate(_FOLD))


def restore_names(text: str, pronounce: Mapping[str, str]) -> str:
    """``pronounce`` відповідає розділу [tts.pronounce]: назва та її вимова."""
    launch = _LAUNCH.search(text)
    if not launch:
        return text
    words = list(_WORD.finditer(text, launch.end()))
    names = [(name, _fold(spoken)) for name, spoken in pronounce.items() if len(spoken) > 3]
    # За однакової схожості беремо довшу назву: «гугл хром» це Google Chrome, а не Google.
    best, found = (_SIMILAR, 0), None
    for first in range(len(words)):
        for last in range(first, min(first + _LONGEST, len(words))):
            start, end = words[first].start(), words[last].end()
            heard = _fold(text[start:end])
            for name, spoken in names:
                score = SequenceMatcher(None, heard, spoken).ratio()
                if (score, len(spoken)) > best:
                    best, found = (score, len(spoken)), (start, end, name)
    if not found:
        return text
    start, end, name = found
    return text[:start] + name + text[end:]
