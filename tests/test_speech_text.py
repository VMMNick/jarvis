import pytest

from jarvis.speech.ipa_uk import ipa
from jarvis.speech.numerals import cardinal, ordinal, plural, spell_numbers
from jarvis.speech.stress import Stress
from jarvis.speech.tts import speakable


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Зараз 15:45.", "Зараз п'ятнадцята сорок п'ять."),
        ("Зараз 9:05.", "Зараз дев'ята нуль п'ять."),
        ("Зараз 12:00.", "Зараз дванадцята година."),
        ("Нагадаю о 18:30.", "Нагадаю о вісімнадцятій тридцять."),
        ("Сьогодні 25 грудня 2026 року.", "Сьогодні двадцять п'ятого грудня дві тисячі"),
        ("Дата 25.12.2026.", "Дата двадцять п'ятого грудня дві тисячі"),
        ("Надворі -3 °C.", "Надворі мінус три градуси."),
        ("Гучність 40%.", "Гучність сорок відсотків."),
        ("Модель qwen3.5", "Модель qwen три крапка п'ять"),
        ("Адреса 192.168.0.1", "Адреса сто дев'яносто два крапка сто шістдесят вісім крапка нуль"),
        ("За 2 хвилини", "За дві хвилини"),
        ("Нагріта до 57 °C.", "Нагріта до п'ятдесяти семи градусів."),
        ("Вільно 3.4 з 16 ГБ", "Вільно три і чотири десятих з шістнадцяти гігабайтів"),
        ("Чекаю до 9:05", "Чекаю до дев'ятої нуль п'ять"),
        ("На 15:00", "На п'ятнадцяту годину"),
        ("Через 1 хвилину", "Через одну хвилину"),
        ("Є 1 вікно", "Є одне вікно"),
        ("Це 3 млн", "Це три мільйони"),
    ],
)
def test_spell_numbers(text, expected):
    assert " ".join(spell_numbers(text).split()).startswith(expected)


def test_number_words():
    assert cardinal(2_001_015) == "два мільйони тисяча п'ятнадцять"
    assert ordinal(23, "ого") == "двадцять третього"
    assert [plural(n, ("файл", "файли", "файлів")) for n in (1, 3, 11, 25)] == [
        "файл",
        "файли",
        "файлів",
        "файлів",
    ]


@pytest.mark.parametrize(
    "text, expected",
    [
        (r"Файл C:\Users\Omen\notes.txt збережено", "Файл нотес збережено"),
        (r"На диску C:\ тісно", "На диску це тісно"),
        ("Дивіться https://example.com/a/b?x=1&y=2 тут", "Дивіться ексампле крапка ком тут"),
        ("Диски C і D, 57 °C", "Диски це і де, п'ятдесят сім градусів"),
        ("Wi-Fi, SSD і ПК", "вай-фай, ес ес ді і пе ка"),
        ("Вікна:\nперше\nдруге", "Вікна:\nперше. друге"),
        ("Кіт — це тварина", "Кіт, це тварина"),
        ("Функція `open_app` готова", "Функція опен апп готова"),
    ],
)
def test_speech_leaves_out_technical_details(text, expected):
    assert speakable(text) == expected


def test_stress_and_phonemes():
    assert Stress()("Доброго ранку, вона вдома").count("\u0301") >= 3
    assert "ˈ" in ipa(Stress()("молоко"))


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Мені чому вибачте", "Мені́ чому́ ви́бачте"),
        ("п'ять градусів тепла", "п'ять гра́дусів тепла́"),
        ("затримок коштує також", "за́тримок ко́штує тако́ж"),
        ("Не за що.", "Не́ за що."),
    ],
)
def test_common_words_are_stressed_correctly(text, expected):
    assert Stress()(text) == expected


def test_every_word_has_at_most_one_stress():
    text = "роки зимовий державі користувач військовий мабуть перевірка залишити"
    assert all(word.count("\u0301") == 1 for word in Stress()(text).split())
