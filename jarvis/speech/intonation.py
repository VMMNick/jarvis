"""Мелодика речення: запитання, продовження перед комою, жвавість і паузи.

Модель сама читає майже все з однаковим спадом наприкінці, тож запитання звучать як твердження.
Тут її висоту голосу змінюємо за правилами української інтонації.
"""

import re

import numpy as np

_VOWELS = "aɑɐeɛiɪɔoʊu"
_STRESS = "ˈ"
_QUESTION_WORDS = frozenset(
    "хто кого кому ким що чого чому чим де куди звідки коли як який яка яке які якого якої якій "
    "яким яку яких скільки котра котрий котру котрій чий чия чиє чиї навіщо нащо відколи доки"
    " щодо".split()
)
# Після дієслова ці слова вимовляють без наголосу думки: «Закри́ти його?»
_WEAK = frozenset(
    "його її їх йому їй їм це цього цю ці вас вам мені мене нас нам вами ним нею них там тут же ж "
    "би б вже уже ще раз".split()
)
_WORD = re.compile(r"[^\W\d_]+(?:['\u0301-]+[^\W\d_]+)*\u0301?")

# Півтони відносно середньої висоти голосу.
_BEFORE_PEAK, _PEAK, _AFTER_PEAK, _OPEN_END = -1.0, 7.0, -3.0, 5.0
_CONTINUATION = 2.5
_BEFORE_QUIETER = 0.6
_LIVELY = 1.12  # ширша мелодика в окликах і запитаннях
_VOICED = 40.0  # Гц: нижче модель позначає глухі звуки
_SHCH, _SHCH_FRAMES = "ʃt͡ʃ", (3, 1, 1, 3)
_MIN_PAUSE = 5  # кадрів, коли кома ділить довге речення


def nucleus(sentence: str) -> int | None:
    """Номер слова, на якому підіймається голос у запитанні «так чи ні».

    None означає твердження або запитання зі словом «де», «коли»: там голос спадає.
    """
    if not sentence.rstrip(" »\"'").endswith(("?", "?!", "?..")):
        return None
    words = [word.replace("\u0301", "").lower() for word in _WORD.findall(sentence)]
    clause = _WORD.findall(sentence.rsplit(",", 1)[-1])
    first = len(words) - len(clause)
    if _QUESTION_WORDS.intersection(words[:3]) or _QUESTION_WORDS.intersection(words[first:][:2]):
        return None
    last = len(words) - 1
    # «Зараз чи завтра?»: голос підіймається на першому варіанті, а на другому спадає.
    if "чи" in words[1:]:
        last = words.index("чи", 1) - 1
    chosen = last
    while chosen > 0 and words[chosen] in _WEAK:
        chosen -= 1
    return last if words[chosen] in _WEAK else chosen


def stretch_pauses(phonemes: str, durations: np.ndarray) -> np.ndarray:
    """Дає вдихнути після коми, якщо перед нею сказано хоча б три слова."""
    durations = durations.copy()
    start = 0
    for place, symbol in enumerate(phonemes):
        if symbol not in ",;:—" or place + 1 >= len(phonemes):
            continue
        if len(phonemes[start:place].split()) >= 3:
            pause = durations[place] + durations[place + 1]
            durations[place + 1] += max(0, _MIN_PAUSE - pause)
        start = place + 1
    return durations


def clear_start(phonemes: str, durations: np.ndarray) -> np.ndarray:
    """Рівно ділить «щ» на початку речення: інакше «Що» чути як «о» або «в»."""
    place = phonemes.find(_SHCH)
    if not 0 <= place <= 1 or len(durations) < place + 5:
        return durations
    durations = durations.copy()
    durations[place : place + 4] = _SHCH_FRAMES
    durations[place + 4] = np.clip(durations[place + 4], 4, 6)
    return durations


def shape(
    pitch: np.ndarray, phonemes: str, durations: np.ndarray, sentence: str, liveliness: float
) -> np.ndarray:
    """Нова висота голосу. ``durations`` відповідають символам ``phonemes``, у кадрах ``pitch``."""
    voiced = pitch > _VOICED
    if voiced.sum() < 4:
        return pitch
    middle = np.median(np.log2(pitch[voiced]))
    tones = np.where(voiced, 12 * (np.log2(np.maximum(pitch, 1)) - middle), 0)
    peak = nucleus(sentence)
    tones *= liveliness * (_LIVELY if sentence.rstrip(" »\"'").endswith(("!", "?")) else 1)

    ends = np.cumsum(durations)
    starts = ends - durations
    for comma in _places(phonemes, ","):
        if comma + 2 < len(phonemes):
            _raise_before(tones, phonemes, starts, comma)
    if peak is not None:
        syllables = _stressed_vowels(phonemes)
        if peak in syllables:
            _question(tones, phonemes, starts, ends, peak, syllables[peak])
    return np.where(voiced, 2 ** (middle + tones / 12), pitch).astype(pitch.dtype)


def _places(text: str, symbol: str) -> list[int]:
    return [place for place, char in enumerate(text) if char == symbol]


def _stressed_vowels(phonemes: str) -> dict[int, int]:
    """Для кожного слова місце його наголошеної, а без наголосу останньої голосної."""
    found = {}
    for number, word in enumerate(re.finditer(r"\S+", phonemes)):
        vowels = [place for place, char in enumerate(word[0]) if char in _VOWELS]
        if not vowels:
            continue
        accent = word[0].find(_STRESS)
        after = [place for place in vowels if place > accent >= 0]
        found[number] = word.start() + (after[0] if after else vowels[-1])
    return found


def _raise_before(tones: np.ndarray, phonemes: str, starts: np.ndarray, comma: int) -> None:
    """Перед комою думка не закінчена, тож голос не падає, а трохи підіймається."""
    accent = phonemes.rfind(_STRESS, 0, comma)
    if accent < 0:
        return
    first, last = starts[accent], starts[comma]
    if last - first > 2:
        tones[first:last] += _CONTINUATION * np.linspace(0, 1, last - first)


def _question(
    tones: np.ndarray, phonemes: str, starts: np.ndarray, ends: np.ndarray, word: int, vowel: int
) -> None:
    spans = [match.span() for match in re.finditer(r"\S+", phonemes)]
    more = any(char in _VOWELS for char in phonemes[vowel + 1 :])
    clause_end = len(phonemes)
    if len(spans) > word + 1 and "?" not in phonemes[spans[word][0] : spans[word][1]]:
        # Друга половина «... чи ...?» має власний спад, її не чіпаємо.
        rest = phonemes[spans[word][1] :]
        if re.match(r"\s*ˈ?t͡ʃɪ\b", rest):
            clause_end = spans[word][1]
            more = any(char in _VOWELS for char in phonemes[vowel + 1 : clause_end])
    begin = starts[max(phonemes.rfind(" ", 0, vowel), 0)]
    rise, top = starts[vowel], starts[vowel] + 0.75 * (ends[vowel] - starts[vowel])
    finish = ends[clause_end - 1]
    after = min(ends[vowel] + 0.35 * (finish - ends[vowel]), finish)
    marks = [(begin, tones[begin]), (rise, _BEFORE_PEAK), (top, _PEAK)]
    marks += [(after, 0.0), (finish, _AFTER_PEAK)] if more else [(finish, _OPEN_END)]
    # Попередні слова не мають перекрикувати головне.
    tones[:begin] = np.where(tones[:begin] > 0, tones[:begin] * _BEFORE_QUIETER, tones[:begin])
    frames = np.arange(begin, finish)
    places, heights = zip(*marks, strict=True)
    tones[begin:finish] = np.interp(frames, places, heights)
