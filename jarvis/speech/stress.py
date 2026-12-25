"""Наголоси за словником.

Словник і його формат узято з https://github.com/lang-uk/ukrainian-word-stress
(ліцензія MIT, Copyright (c) 2022 lang-uk). Сам пакет тягне за собою PyTorch, а для
пошуку в словнику досить marisa-trie.
"""

import lzma
import re
from pathlib import Path

ACUTE = "\u0301"

_DICTIONARY = Path(__file__).with_name("stress.trie.xz")
_WORD = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]+)*")
_TAGS, _RECORD = b"\xfe", b"\xff"

# Поширені слова, де перший варіант словника рідкісний або помилковий, і слова, яких там немає.
_PREFERRED = {
    marked.replace(ACUTE, ""): marked
    for marked in """
    вона́ вони́ йому́ його́ її́ мого́ свої́м цьому́ того́ тому́ сама́ само́ самі́ само́го само́му са́ме
    когось я́кось нічо́го ніко́го була́ бу́ти ма́ю ма́ла чу́ти знайду́ робо́та робо́ту робо́ти робо́ті
    прошу́ дя́кую до́брий за́раз тро́хи ніко́ли коли́ пе́ред за́мість мі́сяці се́реду се́реди весни́
    лі́та пого́ди дощу́ сні́гу тепло́ те́пла мі́сця програ́ми програ́м ві́кна сторі́нки му́зика му́зику
    му́зики пісні́ слова́ ре́чення нови́ни копі́йки помилки́ мі́ста води́ ру́ки но́ги голови́ землі́ зі́рка
    зірки́ на́строю ча́ю одного́ со́рок п'я́та сьо́ма вели́ка складне́ зага́лом ско́ро усі́ така́ ці́ни
    гро́ші гро́шей вихо́дить ста́ли доро́га доро́гу па́ри обра́зи ви́года переспрямо́вує фа́йла
    джа́рвіс курсо́р гітха́б ві́ндовс юту́б телегра́м ноутбу́к
    """.split()
}


class Stress:
    def __init__(self) -> None:
        import marisa_trie

        self._words = marisa_trie.BytesTrie().frombytes(lzma.decompress(_DICTIONARY.read_bytes()))

    def __call__(self, text: str) -> str:
        """Ставить знак наголосу після наголошеної голосної. Уже позначені слова не змінює."""
        text = re.sub("[’ʼ`]", "'", text)
        return _WORD.sub(lambda match: self._mark(match[0]), text)

    def knows(self, word: str) -> bool:
        """Чи є таке українське слово. Словник містить і частину русизмів."""
        word = re.sub("[’ʼ`]", "'", word)
        if self._positions(word) is not None:
            return True
        return "-" in word and all(map(self.knows, word.split("-")))

    def _mark(self, word: str) -> str:
        if ACUTE in word:
            return word
        if marked := _PREFERRED.get(word.lower()):
            return marked
        positions = self._positions(word)
        if positions is None and "-" in word:
            return "-".join(map(self._mark, word.split("-")))
        for position in sorted(positions or (), reverse=True):
            word = word[:position] + ACUTE + word[position:]
        return word

    def _positions(self, word: str) -> list[int] | None:
        for form in (word, word.lower(), word.capitalize(), word.title()):
            if form in self._words:
                break
        else:
            return None
        value = self._words[form][0]
        if _RECORD in value:
            # Наголос залежить від частини мови; беремо перший варіант.
            value = next(filter(None, value.split(_RECORD)), b"").partition(_TAGS)[0]
        return list(value)
