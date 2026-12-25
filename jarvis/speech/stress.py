"""Наголоси за словником.

Словник і його формат узято з https://github.com/lang-uk/ukrainian-word-stress
(ліцензія MIT, Copyright (c) 2022 lang-uk). Сам пакет тягне за собою PyTorch, а для
пошуку в словнику досить marisa-trie.
"""

import lzma
import re
from pathlib import Path

from jarvis.speech.stress_words import MARKED

ACUTE = "\u0301"

_DICTIONARY = Path(__file__).with_name("stress.trie.xz")
_WORD = re.compile(rf"[^\W\d_{ACUTE}](?:[^\W\d_]|{ACUTE})*(?:['-](?:[^\W\d_]|{ACUTE})+)*")
_TAGS, _RECORD = b"\xfe", b"\xff"

_PREFERRED = {marked.replace(ACUTE, ""): marked for marked in MARKED}
# Те саме слово звучить по-різному залежно від сусідів.
_PHRASES = [
    (re.compile(r"\b(градус\w*\s+)тепла\b", re.IGNORECASE), r"\1тепла́"),
    (re.compile(r"\b([Нн])е за що\b"), r"\1е́ за що"),
    (re.compile(r"\b([Вв]) основному\b"), r"\1 осно́вному"),
]
# «Що далі?»: односкладове слово, з якого починається запитання, теж наголошене.
_ASKING = re.compile(
    r"(?:^|[.!?…,])\W*(?:(?:а|і|й|то|ну)\s+)?(?:що|хто|де|як|чим|ким)(?=\s[^.!…]*\?|\?)",
    re.IGNORECASE,
)
_LAST_VOWEL = re.compile(r"([оеяиОЕЯИ])(?=\w?$)")


class Stress:
    def __init__(self) -> None:
        import marisa_trie

        self._words = marisa_trie.BytesTrie().frombytes(lzma.decompress(_DICTIONARY.read_bytes()))

    def __call__(self, text: str) -> str:
        """Ставить знак наголосу після наголошеної голосної. Уже позначені слова не змінює."""
        text = re.sub("[’ʼ`]", "'", text)
        for phrase, marked in _PHRASES:
            text = phrase.sub(marked, text)
        text = _ASKING.sub(lambda match: _LAST_VOWEL.sub(rf"\1{ACUTE}", match[0]), text)
        return _WORD.sub(lambda match: self._mark(match[0], _starts(text, match.start())), text)

    def knows(self, word: str) -> bool:
        """Чи є таке українське слово. Словник містить і частину русизмів."""
        word = re.sub("[’ʼ`]", "'", word)
        if self._positions(word) is not None:
            return True
        return "-" in word and all(map(self.knows, word.split("-")))

    def _mark(self, word: str, first: bool = False) -> str:
        if ACUTE in word:
            return word
        if marked := _PREFERRED.get(word.lower()):
            # Велика літера лишається: з неї починається речення.
            return word[0] + marked[1:]
        positions = self._positions(word, first)
        if positions is None and "-" in word:
            return "-".join(map(self._mark, word.split("-")))
        # Словник інколи дає обидва припустимі наголоси, а вимовити можна лише один.
        for position in (positions or ())[-1:]:
            word = word[:position] + ACUTE + word[position:]
        return word

    def _positions(self, word: str, first: bool = False) -> list[int] | None:
        # На початку речення велика літера не означає, що це власна назва.
        forms = (word, word.lower(), word.capitalize(), word.title())
        for form in (word.lower(), *forms) if first else forms:
            if form in self._words:
                break
        else:
            return None
        value = self._words[form][0]
        if _RECORD in value:
            # Наголос залежить від частини мови; беремо перший варіант.
            value = next(filter(None, value.split(_RECORD)), b"").partition(_TAGS)[0]
        return list(value)


def _starts(text: str, position: int) -> bool:
    return not text[:position].strip(' «"') or text[:position].rstrip(' «"')[-1] in ".!?…:"
