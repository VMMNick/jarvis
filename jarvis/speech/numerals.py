"""Числа, час і дати словами: голос читає лише літери."""

import re
from functools import partial

_UNITS = (
    "нуль один два три чотири п'ять шість сім вісім дев'ять десять одинадцять дванадцять "
    "тринадцять чотирнадцять п'ятнадцять шістнадцять сімнадцять вісімнадцять дев'ятнадцять"
).split()
_TENS = "двадцять тридцять сорок п'ятдесят шістдесят сімдесят вісімдесят дев'яносто".split()
_HUNDREDS = "сто двісті триста чотириста п'ятсот шістсот сімсот вісімсот дев'ятсот".split()
# Родовий відмінок, як після «до», «від» чи «з»: до п'ятдесяти семи градусів.
_UNITS_OF = (
    "нуля одного двох трьох чотирьох п'яти шести семи восьми дев'яти десяти одинадцяти дванадцяти "
    "тринадцяти чотирнадцяти п'ятнадцяти шістнадцяти сімнадцяти вісімнадцяти дев'ятнадцяти"
).split()
_TENS_OF = (
    "двадцяти тридцяти сорока п'ятдесяти шістдесяти сімдесяти вісімдесяти дев'яноста"
).split()
_HUNDREDS_OF = (
    "ста двохсот трьохсот чотирьохсот п'ятисот шестисот семисот восьмисот дев'ятисот"
).split()
_SCALES = [
    (10**9, ("мільярд", "мільярди", "мільярдів", "мільярда"), False),
    (10**6, ("мільйон", "мільйони", "мільйонів", "мільйона"), False),
    (10**3, ("тисяча", "тисячі", "тисяч", "тисячі"), True),
]
# Основи порядкових числівників; третій має м'яке закінчення.
_ORDINALS = (
    "нульов перш друг трет четверт п'ят шост сьом восьм дев'ят десят одинадцят дванадцят "
    "тринадцят чотирнадцят п'ятнадцят шістнадцят сімнадцят вісімнадцят дев'ятнадцят"
).split()
_ORDINAL_TENS = (
    "двадцят тридцят сороков п'ятдесят шістдесят сімдесят вісімдесят дев'яност"
).split()

_MONTHS = "січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня"
# Одиниці, після яких стоїть скорочення або знак: одна, дві, п'ять і дробова форма.
_SIGNS = [
    (r"%", ("відсоток", "відсотки", "відсотків", "відсотка"), False),
    (r"°\s*[CС]?", ("градус", "градуси", "градусів", "градуса"), False),
    (r"(?:ГБ|GB)\b", ("гігабайт", "гігабайти", "гігабайтів", "гігабайта"), False),
    (r"(?:МБ|MB)\b", ("мегабайт", "мегабайти", "мегабайтів", "мегабайта"), False),
    (r"(?:мс|ms)\b", ("мілісекунда", "мілісекунди", "мілісекунд", "мілісекунди"), True),
    (r"км/год\b", ("кілометр", "кілометри", "кілометрів", "кілометра"), False),
    (r"м/с\b", ("метр", "метри", "метрів", "метра"), False),
    (r"км\b", ("кілометр", "кілометри", "кілометрів", "кілометра"), False),
    (r"мм\b", ("міліметр", "міліметри", "міліметрів", "міліметра"), False),
    (r"(?:грн\b\.?|₴)", ("гривня", "гривні", "гривень", "гривні"), True),
    (r"(?:дол\b\.?|\$|USD\b)", ("долар", "долари", "доларів", "долара"), False),
    (r"(?:€|EUR\b)", ("євро",) * 4, False),
    (r"млн\b\.?", ("мільйон", "мільйони", "мільйонів", "мільйона"), False),
    (r"млрд\b\.?", ("мільярд", "мільярди", "мільярдів", "мільярда"), False),
    (r"тис\b\.?", ("тисяча", "тисячі", "тисяч", "тисячі"), True),
    (r"(?:сек|с)\b\.?", ("секунда", "секунди", "секунд", "секунди"), True),
    (r"хв\b\.?", ("хвилина", "хвилини", "хвилин", "хвилини"), True),
    (r"год\b\.?", ("година", "години", "годин", "години"), True),
]
_SUFFIX = {r"км/год\b": " на годину", r"м/с\b": " на секунду"}
_NUMBER = r"(?<![\w.,])([-−+]?)(\d{1,3}(?:[  ]\d{3})+|\d+)(?:[.,](\d{1,3}))?"
_FEMININE = (
    r"(?=\s+(?:годин|хвилин|секунд|програм|сторін|гривн|папк|вкладк|помил|пісн|справ|"
    r"людин|тисяч|копій|нотат|новин|команд|поді|сестр|гр[ау]\b)\w*)"
)
_NEUTER = re.compile(r"\s+(?:вікн|повідомлен|нагадуван|завдан|слов|фото|відео|місц|оновлен)\w*")
_ACCUSATIVE = re.compile(r"\s+(?!\w*(?:му|ому)\b)\w+[ую]\b")
_OF = re.compile(
    r"(?:^|[\s(«])(?:до|від|із|зі|з|після|близько|біля|без|більше|менше|вище|нижче)\s+$",
    re.IGNORECASE,
)
_ON = re.compile(r"(?:^|[\s(«])(?:на|за|через|під)\s+$", re.IGNORECASE)


def plural(number: int, forms: tuple[str, ...]) -> str:
    if number % 10 == 1 and number % 100 != 11:
        return forms[0]
    if number % 10 in (2, 3, 4) and number % 100 not in (12, 13, 14):
        return forms[1]
    return forms[2]


def _plural_of(number: int, forms: tuple[str, ...]) -> str:
    return forms[3] if number % 10 == 1 and number % 100 != 11 else forms[2]


def cardinal(number: int, feminine: bool = False, genitive: bool = False) -> str:
    units, tens, hundreds, agree = _UNITS, _TENS, _HUNDREDS, plural
    one, two = "одна", "дві"
    if genitive:
        units, tens, hundreds, agree = _UNITS_OF, _TENS_OF, _HUNDREDS_OF, _plural_of
        one, two = "однієї", "двох"
    if number >= 10**12:
        return " ".join(_UNITS[int(digit)] for digit in str(number))
    words = []
    for scale, forms, scale_feminine in _SCALES:
        count, number = divmod(number, scale)
        if count:
            # «Тисяча двісті», а не «одна тисяча двісті».
            words += [] if count == 1 else [cardinal(count, scale_feminine, genitive)]
            words.append(agree(count, forms))
    if number >= 100:
        words.append(hundreds[number // 100 - 1])
        number %= 100
    if number >= 20:
        words.append(tens[number // 10 - 2])
        number %= 10
    if number or not words:
        words.append({1: one, 2: two}.get(number, "") if feminine else "")
        words[-1] = words[-1] or units[number]
    return " ".join(words)


def ordinal(number: int, ending: str) -> str:
    """Порядковий числівник до 9999; ending: «а», «ій», «ої», «у», «ого», «ому»."""
    if number >= 100 and number % 100:
        return f"{cardinal(number - number % 100)} {ordinal(number % 100, ending)}"
    if 20 < number < 100 and number % 10:
        return f"{_TENS[number // 10 - 2]} {ordinal(number % 10, ending)}"
    if number == 2000:
        return f"двотисячн{ending}"
    if number >= 100:
        return cardinal(number)
    stem = _ORDINALS[number] if number < 20 else _ORDINAL_TENS[number // 10 - 2]
    if stem == "трет":
        ending = {"а": "я", "ій": "ій", "ої": "ьої", "у": "ю", "ого": "ього", "ому": "ьому"}[ending]
    return stem + ending


def _time(match: re.Match) -> str:
    before, hours, minutes = match[1] or "", int(match[2]), int(match[3])
    ending, hour = "а", "година"
    if before.strip().lower() in ("о", "об"):
        before = "об " if hours == 11 else "о "
        ending, hour = "ій", ""
    elif _OF.search(match.string[: match.start()]):
        ending, hour = "ої", "години"
    elif _ON.search(match.string[: match.start()]):
        ending, hour = "у", "годину"
    spoken = ordinal(hours, ending)
    if minutes:
        spoken += f" {'нуль ' if minutes < 10 else ''}{cardinal(minutes, feminine=True)}"
    elif hour:
        spoken += f" {hour}"
    return before + spoken


def _number(match: re.Match, forms: tuple[str, ...] | None, feminine: bool, suffix="") -> str:
    sign = {"": "", "+": "плюс "}.get(match[1], "мінус ")
    whole, fraction = int(re.sub(r"\D", "", match[2])), (match[3] or "").rstrip("0")
    before, after = match.string[: match.start()], match.string[match.end() :]
    genitive = bool(_OF.search(before)) and not match[1]
    if fraction:
        # «5,2» як «п'ять і дві десятих»: так кажуть у розмові.
        if len(fraction) == 1:
            tenths = cardinal(int(fraction), True, genitive)
            spoken = f"{cardinal(whole, genitive=genitive)} і {tenths} десят"
            spoken += "а" if fraction == "1" and not genitive else "их"
            spoken = spoken.replace("однієї десятих", "однієї десятої")
        else:
            zeros = "нуль " * (len(fraction) - len(fraction.lstrip("0")))
            spoken = f"{cardinal(whole)} кома {zeros}{cardinal(int(fraction))}"
        return sign + spoken + (f" {forms[3]}" if forms else "") + suffix
    spoken = cardinal(whole, feminine, genitive)
    if forms:
        # «Через одну хвилину», а не «через одна хвилина».
        moved = feminine and spoken.endswith("одна") and _ON.search(before)
        unit = (_plural_of if genitive else plural)(whole, forms)
        if moved:
            spoken, unit = spoken[:-1] + "у", unit[:-1] + ("ю" if unit.endswith("я") else "у")
        return f"{sign}{spoken} {unit}{suffix}"
    if spoken.endswith("одна") and _ACCUSATIVE.match(after):
        spoken = spoken[:-1] + "у"
    elif spoken.endswith("один") and _NEUTER.match(after):
        spoken = spoken[:-2] + "не"
    return sign + spoken + suffix


def _date(match: re.Match) -> str:
    day, month, year = int(match[1]), int(match[2]), match[3]
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return match[0]
    return f"{day} {_MONTHS.split('|')[month - 1]}" + (f" {year} року" if year else "")


def _dotted(match: re.Match) -> str:
    return " " + " крапка ".join(cardinal(int(part)) for part in match[0].split("."))


def spell_numbers(text: str) -> str:
    text = re.sub(r"(?<![\w.])(\d{1,2})\.(\d\d)\.(\d{4})(?![\w]|\.\d)", _date, text)
    text = re.sub(r"(?<=\()(\d\d)\.(\d\d)()(?=\))", _date, text)
    # Версії й адреси, наприклад qwen3.5 або 192.168.0.1, не є дробами.
    text = re.sub(r"(?<=[A-Za-z])\d+(?:\.\d+)+|\b\d+(?:\.\d+){2,}", _dotted, text)
    text = re.sub(r"\b((?:об?|Об?)\s+)?([01]?\d|2[0-3]):([0-5]\d)(?::\d\d)?\b", _time, text)
    text = re.sub(
        rf"\b(\d{{1,2}})(?=\s+(?:{_MONTHS})\b)", lambda m: ordinal(int(m[1]), "ого"), text
    )
    text = re.sub(
        r"\b(\d{4})(?=\s+(?:року|р\.))", lambda m: ordinal(int(m[1]), "ого"), text
    ).replace(" р.", " року")
    text = re.sub(r"\b(\d{4})(?=\s+році\b)", lambda m: ordinal(int(m[1]), "ому"), text)
    for pattern, forms, feminine in _SIGNS:
        text = re.sub(
            rf"{_NUMBER}\s*{pattern}",
            partial(_number, forms=forms, feminine=feminine, suffix=_SUFFIX.get(pattern, "")),
            text,
        )
    text = re.sub(_NUMBER + _FEMININE, lambda m: _number(m, None, True), text)
    text = re.sub(_NUMBER, lambda m: _number(m, None, False), text)
    # Решта цифр стоїть усередині назв, наприклад qwen3.
    return re.sub(r"\d+", lambda m: f" {cardinal(int(m[0]))} ", text)
