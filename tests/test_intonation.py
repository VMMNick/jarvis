import itertools

import numpy as np
import pytest

from jarvis.phrases import vary
from jarvis.speech.intonation import clear_start, nucleus, shape, stretch_pauses


@pytest.mark.parametrize(
    "sentence, word",
    [
        ("Закрити програму?", 1),
        ("Закрити його?", 0),
        ("Нагадати завтра чи післязавтра?", 1),
        ("Допомогти вам ще?", 0),
        ("Котра зараз година?", None),
        ("Гаразд, що саме знайти?", None),
        ("Відкриваю хром.", None),
        ("Готово!", None),
    ],
)
def test_voice_rises_on_the_right_word(sentence, word):
    assert nucleus(sentence) == word


def _contour(phonemes, sentence):
    durations = np.full(len(phonemes), 8)
    pitch = np.linspace(140, 80, durations.sum()).astype(np.float32)
    pitch[:4] = 0
    return pitch, shape(pitch, phonemes, durations, sentence, 1.0)


def test_question_rises_and_statement_falls():
    phonemes = "zɐˈkrɪtɪ prɔˈɦramʊ?"
    before, question = _contour(phonemes, "Закрити програму?")
    _, statement = _contour(phonemes.replace("?", "."), "Закрити програму.")
    vowel = phonemes.index("a") * 8
    assert question[vowel : vowel + 8].max() > 1.3 * before[vowel]
    assert question[vowel + 6] > question[-1]
    np.testing.assert_allclose(statement, before, rtol=0.01)
    assert (question[:4] == 0).all() and question.dtype == before.dtype


def test_silent_or_wordless_pitch_is_left_alone():
    silent = np.zeros(8, np.float32)
    assert shape(silent, "ʃʃ", np.array([4, 4]), "Ш?", 1.0) is silent


def test_long_phrase_gets_a_breath_after_comma():
    phonemes = "a b c, d"
    durations = np.ones(len(phonemes), int)
    assert stretch_pauses(phonemes, durations)[phonemes.index(",") + 1] == 4
    assert stretch_pauses("a, d", np.ones(4, int)).tolist() == [1, 1, 1, 1]


def test_first_sound_of_a_question_is_clear():
    phonemes = "ˈʃt͡ʃɔ da?"
    durations = np.array([0, 1, 1, 1, 5, 14, 1, 2, 3, 1])
    assert clear_start(phonemes, durations).tolist() == [0, 3, 1, 1, 3, 6, 1, 2, 3, 1]
    assert clear_start("da?", np.array([1, 2, 1])).tolist() == [1, 2, 1]


def test_answers_do_not_repeat():
    said = [vary("Готово.", "Є.") for _ in range(6)]
    assert all(first != second for first, second in itertools.pairwise(said))
