"""Прості команди, які на слабкому ПК виконує код: миттєво, без мовної моделі.

Правило: збігатися має вся фраза. Усе, що сказано інакше або складніше, лишається моделі.
"""

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Command:
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    # Якщо не вийшло, помилку назвати одразу; інакше спробує зрозуміти модель.
    certain: bool = True


# Звертання й слова ввічливості, які нічого не змінюють.
_BEFORE = re.compile(
    r"^(?:(?:джарвіс|jarvis|hey|привіт|ну|а|слухай|прошу|давай|можеш|можете|зараз|"
    r"скажи|підкажи)\s+)+"
)
_AFTER = re.compile(r"(?:\s+(?:джарвіс|jarvis|прошу|зараз))+$")

_TIME = re.compile(r"(?:котра|яка)(?: зараз)? година|котра|скільки(?: зараз)? часу|час")

_OPEN = re.compile(r"(?:відкрий|відкрити|відкрийте|запусти|запустити|запустіть|вруби) (?P<name>.+)")
_CLOSE = re.compile(r"(?:закрий|закрити|закрийте) (?P<name>.+)")
# Папки, файли, сайти й уточнення потребують іншої функції або розуміння.
_NOT_A_PROGRAM = re.compile(
    r"\b(?:пап\w+|файл\w*|сайт\w*|сторінк\w+|вкладк\w+|вікн\w+|вікон|налаштуван\w+|параметр\w+|"
    r"документ\w*|завантажен\w+|зображен\w+|фото\w*|картинк\w+|відео|музик\w*|пісн\w+|"
    r"стіл|столі|кошик\w*|пошт\w+|лист\w*|календар\w*|нотатк\w+|нагадуван\w+|меню|"
    r"його|її|їх|це|цей|цю|все|усе|всі|усі|щось|"
    r"і|й|та|або|чи|не|на|в|у|з|із|зі|до|для|через|потім|мені|мій|мою|моє|мої)\b|\.\w"
)
_MAX_NAME_WORDS = 3

_LEVEL = r"(?P<level>\d{1,2}|100)(?: ?%| відсот\w+)?"
_PHRASES: list[tuple[re.Pattern[str], str, dict[str, Any]]] = [
    (re.compile(pattern), tool, arguments)
    for pattern, tool, arguments in [
        (r"(?:зроби |зробити )?(?:тихіше|звук тихіше)", "volume", {"action": "down"}),
        (r"(?:зроби |зробити )?(?:гучніше|голосніше|звук гучніше)", "volume", {"action": "up"}),
        (r"(?:вимкни|вимкнути) звук", "volume", {"action": "mute"}),
        (r"(?:увімкни|ввімкни|включи|поверни) звук", "volume", {"action": "unmute"}),
        (rf"(?:зроби |постав )?(?:гучність|звук)(?: на)? {_LEVEL}", "volume", {"action": "set"}),
        (r"(?:постав |поставити )?(?:музику |відео )?(?:на )?пауз[ау]", "media", {"action": "play_pause"}),
        (r"(?:увімкни |перемкни на )?наступн(?:а|у|ий) (?:пісн[яю]|трек)", "media", {"action": "next"}),
        (r"(?:увімкни |перемкни на )?попередн(?:я|ю|ій) (?:пісн[яю]|трек)", "media", {"action": "previous"}),
        (r"(?:зроби |зробити )?(?:скриншот|скріншот|знімок екрана)", "computer", {"action": "screenshot"}),
        (r"згорни (?:всі|усі) вікна", "computer", {"action": "show_desktop"}),
        (r"заблокуй (?:комп['’ʼ]ютер|комп|екран)", "computer", {"action": "lock"}),
        (r"(?:зроби |зробити )?(?:екран )?(?:яскравіше|яскравішим)", "brightness", {"action": "up"}),
        (r"(?:зроби |зробити )?(?:екран )?(?:темніше|темнішим)", "brightness", {"action": "down"}),
        (rf"(?:зроби |постав )?яскравість(?: на)? {_LEVEL}", "brightness", {"action": "set"}),
        (r"(?:постав |поставити )?таймер на (?P<in_minutes>[1-9]\d{0,2}) хвилин[иу]?", "set_reminder", {}),
        (r"(?:яка )?(?:сьогодні |зараз |там )?погода(?: сьогодні)?", "weather", {"day": "today"}),
        (r"(?:яка )?(?:буде )?(?:завтра )?погода (?:буде )?(?:на )?завтра", "weather", {"day": "tomorrow"}),
        (r"яка завтра (?:буде )?погода", "weather", {"day": "tomorrow"}),
        (r"(?:який |скажи )?(?:сьогодні )?курс долара", "currency", {"source": "USD"}),
        (r"(?:який |скажи )?(?:сьогодні )?курс євро", "currency", {"source": "EUR"}),
    ]
]  # fmt: skip


def plain(text: str) -> str:
    """Фраза малими літерами, без розділових знаків і ввічливих слів."""
    text = re.sub(r"[,!?;…]|\.(?=\s|$)", " ", text.lower())
    text = " ".join(" ".join(text.split()).replace("будь ласка", " ").split())
    return _AFTER.sub("", _BEFORE.sub("", text))


def asks_time(text: str) -> bool:
    return bool(_TIME.fullmatch(plain(text)))


def understand(text: str) -> Command | None:
    said = plain(text)
    for pattern, tool, arguments in _PHRASES:
        if found := pattern.fullmatch(said):
            values = {name: int(value) for name, value in found.groupdict().items()}
            return Command(tool, arguments | values)
    for pattern, tool in ((_OPEN, "open_app"), (_CLOSE, "close_app")):
        if found := pattern.fullmatch(said):
            name = found["name"]
            if len(name.split()) <= _MAX_NAME_WORDS and not _NOT_A_PROGRAM.search(name):
                return Command(tool, {"name": name}, certain=tool == "close_app")
    return None
