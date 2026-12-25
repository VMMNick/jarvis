from datetime import datetime

import pytest

from jarvis.config import AssistantConfig
from jarvis.smalltalk import small_talk

MORNING = datetime(2026, 12, 25, 8)


@pytest.mark.parametrize(
    "text",
    [
        "Привіт, Джарвіс!",
        "Привіт, як справи?",
        "дякую",
        "Дякую, ти молодець!",
        "Добраніч",
        "Що ти вмієш?",
        "Розкажи анекдот",
        "розкажи щось цікаве",
        "Мені сумно сьогодні",
        "ти тут?",
        "Доброго ранку",
    ],
)
@pytest.mark.parametrize("formal", [True, False])
def test_small_talk_is_answered_in_the_chosen_form(text, formal):
    for _ in range(8):
        answer = small_talk(text, AssistantConfig(formal=formal), MORNING)
        assert answer and "{" not in answer and "|" not in answer
        words = set(answer.lower().replace("?", " ").replace(".", " ").split())
        assert not words & ({"тобі", "тебе", "твій"} if formal else {"вам", "вас", "ваш"})


@pytest.mark.parametrize(
    "text",
    [
        "Привіт, відкрий хром",
        "дякую, а тепер закрий блокнот",
        "як справи з погодою",
        "що ти думаєш про каву",
        "Як англійською буде «дякую»?",
        "так",
        "",
    ],
)
def test_real_requests_are_left_to_the_model(text):
    assert small_talk(text, AssistantConfig()) is None


def test_own_instructions_switch_small_talk_off():
    assert small_talk("Привіт", AssistantConfig(instructions="Говори як пірат")) is None


def test_name_is_used_in_greeting():
    said = {small_talk("Привіт", AssistantConfig(name="Оля"), MORNING) for _ in range(20)}
    assert "Привіт, Оля! Чим допомогти?" in said and any("Доброго ранку" in s for s in said)
