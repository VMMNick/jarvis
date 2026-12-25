"""Порівняння назв і узгодження слів із числами."""

import difflib
import re


def plural(number: float, one: str, few: str, many: str) -> str:
    """1 хвилина, 2 хвилини, 5 хвилин, 1,5 хвилини."""
    if number != int(number):
        return few
    tail = int(abs(number)) % 100
    if tail % 10 == 1 and tail != 11:
        return one
    if tail % 10 in (2, 3, 4) and tail not in (12, 13, 14):
        return few
    return many


def number(value: float, digits: int = 2) -> str:
    """Число з комою й без зайвих нулів."""
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return ("0" if text == "-0" else text).replace(".", ",")


_CYRILLIC = dict(
    zip(
        "абвгґдезіийклмнопрстуфц",
        "a b v g g d e z i i i k l m n o p r s t u f ts".split(),
        strict=True,
    )
) | {
    "є": "e", "ж": "zh", "ї": "i", "х": "k", "ч": "ch", "ш": "sh", "щ": "sh", "ь": "", "ъ": "",
    "ю": "u", "я": "a", "ы": "i", "э": "e", "ё": "e",
}  # fmt: skip
_SOUNDS = [
    ("ph", "f"), ("sch", "sh"), ("ch", "c"), ("ck", "k"), ("ea", "i"), ("ee", "i"), ("oo", "u"),
    ("x", "ks"), ("c", "k"), ("q", "k"), ("w", "v"), ("y", "i"), ("j", "dzh"),
]  # fmt: skip


def words(name: str) -> list[str]:
    """Слова назви, записані за звучанням: «Стім» і Steam дають те саме."""
    result = []
    for word in re.findall(r"\w+", re.sub(r"['’ʼ]", "", name.lower())):
        word = "".join(_CYRILLIC.get(letter, letter) for letter in word)
        for spelled, sound in _SOUNDS:
            word = word.replace(spelled, sound)
        result.append(re.sub(r"([a-z])\1", r"\1", word))
    return result


def similarity(query: str, name: str) -> float:
    """Наскільки name схоже на те, що попросили: від 0 до 1."""
    asked, known = words(query), words(name)
    if not asked or not known:
        return 0
    if "".join(asked) == "".join(known):
        return 1
    if all(any(_same(word, other) for other in known) for word in asked):
        # «Хром» підходить до «Google Chrome»; що менше зайвих слів, то краще.
        return 0.95 - 0.02 * min(len(known) - 1, 5)
    return difflib.SequenceMatcher(None, "".join(asked), "".join(known)).ratio()


def _same(asked: str, known: str) -> bool:
    if asked == known:
        return True
    if min(len(asked), len(known)) < 4:
        return False
    return difflib.SequenceMatcher(None, asked, known).ratio() >= 0.8


def mentions(query: str, text: str) -> bool:
    """Чи є в тексті всі слова запиту в будь-якому відмінку: «Нової пошти» і Nova Poshta."""
    asked = [word for word in words(query) if len(word) > 2]
    known = words(text)
    return bool(asked) and all(any(_same_stem(word, other) for other in known) for word in asked)


def _same_stem(asked: str, known: str) -> bool:
    # Закінчення відкидаємо; всередині слова збіг має бути довшим: «банку» і PrivatBank.
    if known.startswith(asked[: max(3, len(asked) - 2)]):
        return True
    if len(asked) == 3 and len(known) <= 4:
        # «Олі» й «Оля» відрізняються останньою з трьох літер.
        return known.startswith(asked[:2])
    return len(asked) > 4 and asked[:-1] in known
