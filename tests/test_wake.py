import asyncio

import numpy as np
import pytest
from test_voice import make

from jarvis.config import VoiceConfig
from jarvis.speech.stt import SAMPLE_RATE
from jarvis.speech.wake import BLOCK, PhraseCatcher, addressed

STEP = BLOCK / SAMPLE_RATE


@pytest.mark.parametrize(
    ("heard", "command"),
    [
        # Так parakeet-uk почув синтезовані «Гей, Джарвіс» різними голосами.
        ("Гей Джарвіс, відкрий YouTube.", "відкрий YouTube."),
        ("Гейтжарвіс відкриє YouTube.", "відкриє YouTube."),
        ("Гейджар віз котра година", "котра година"),
        ("Гей, Джерві з котра година.", "з котра година."),
        ("Кейт Жарвіс", ""),
        ("Гейтжар віз", ""),
        ("Гей Джаргс", ""),
        ("Hey Jarvis", ""),
        ("Hei, Jarvis! Котра година?", "Котра година?"),
        # Перед звертанням хтось говорив.
        ("Ну добре. Гей, Джарвіс, зроби тихіше", "зроби тихіше"),
        ("Гей, сервіс! Де моє замовлення?", None),
        ("Гей, джаз сьогодні чудовий", None),
        ("Гей, Марічко, ходи сюди", None),
        ("Ця фраза взагалі не про те", None),
        ("", None),
    ],
)
def test_command_follows_the_name(heard, command):
    assert addressed(heard) == command


def catch(script, max_seconds=30):
    """script: для кожних 80 мс «!» звертання, «г» мовлення, «.» тиша."""
    events = []
    now = ""
    catcher = PhraseCatcher(
        lambda _: float(now == "!"),
        lambda _: float(now == "г"),
        0.5,
        max_seconds,
        lambda: events.append("wake"),
        lambda audio: events.append(None if audio is None else len(audio) // BLOCK),
    )
    for now in script:
        catcher.feed(np.zeros(BLOCK, np.float32))
    return events, catcher


def test_phrase_ends_with_silence_and_keeps_the_greeting():
    events, _ = catch("." * 50 + "!" + "г" * 20 + "." * 5 + "г" * 5 + "." * 12)
    # 20 блоків до спрацювання разом із ним, 30 блоків фрази з короткою паузою і тиша в кінці.
    assert events == ["wake", 20 + 30 + 12]


def test_pause_before_the_command_is_allowed():
    # Кінець слова «Jarvis» ще звучить, далі дві секунди тиші.
    events, _ = catch("!гг" + "." * 25 + "г" * 10 + "." * 12)
    assert events == ["wake", 1 + 2 + 25 + 10 + 12]


def test_short_command_after_a_pause():
    events, _ = catch("!г" + "." * 10 + "гг" + "." * 12)
    assert events == ["wake", 1 + 1 + 10 + 2 + 12]


def test_nothing_said_after_the_greeting():
    events, _ = catch("!г" + "." * 70)
    assert events == ["wake", None]


def test_endless_noise_is_cut():
    events, _ = catch("!" + "г" * 100, max_seconds=4)
    assert events == ["wake", 1 + round(4 / STEP)]


def test_pause_drops_the_unfinished_phrase():
    events, catcher = catch("!" + "г" * 10)
    catcher.cancel()
    catcher.cancel()
    assert events == ["wake", None]


def test_one_greeting_wakes_once():
    # Модель пам'ятає почуте, доки її не скинуто.
    sure, events = [True], []
    catcher = PhraseCatcher(
        lambda _: float(sure[0]),
        lambda _: 0.0,
        0.5,
        30,
        lambda: events.append("wake"),
        events.append,
        lambda: sure.__setitem__(0, False),
    )
    for _ in range(200):
        catcher.feed(np.zeros(BLOCK, np.float32))
    assert events == ["wake", None]


SPEECH = np.zeros(SAMPLE_RATE, np.float32)


def run_wake(channel, audio, before=None):
    async def scenario():
        turns = asyncio.create_task(channel.run())
        await asyncio.sleep(0)
        channel.wake_heard()
        await asyncio.sleep(0.01)
        if before:
            before()
        channel.wake_phrase(audio)
        async with asyncio.timeout(5):
            while channel._turn.locked() or not channel._keys.empty():
                await asyncio.sleep(0.01)
            await channel.wait_speech()
        turns.cancel()

    asyncio.run(scenario())


def test_command_is_answered_without_the_greeting(fake_ollama):
    channel, _, tts = make(fake_ollama, text="Гей, Джарвіс, що думаєш")
    fake_ollama.say("Вітаю!")
    run_wake(channel, SPEECH)
    assert tts.spoken == ["Вітаю!"]
    assert fake_ollama.requests[0]["messages"][-1]["content"] == "що думаєш"


@pytest.mark.parametrize(
    ("audio", "text"), [(None, ""), (SPEECH, "Гей, сервіс, що думаєш"), (SPEECH, "Гей, Джарвіс")]
)
def test_false_alarm_stays_silent(fake_ollama, audio, text):
    channel, _, tts = make(fake_ollama, text=text)
    run_wake(channel, audio)
    assert tts.spoken == [] and fake_ollama.requests == []


def test_keys_win_over_the_greeting(fake_ollama):
    channel, stt, tts = make(fake_ollama, text="що думаєш")
    fake_ollama.say("Вітаю!")

    def press():
        channel.key_down()
        channel.key_up()

    run_wake(channel, None, before=press)
    # Після клавіш «Джарвіс» у фразі не потрібен.
    assert stt.calls == 1 and tts.spoken == ["Вітаю!"]


def test_greeting_is_ignored_on_pause_and_during_a_turn(fake_ollama):
    channel, _, _ = make(fake_ollama)

    async def scenario():
        channel.paused = True
        channel.wake_heard()
        channel.paused = False
        async with channel._turn:
            channel.wake_heard()
        channel.wake_phrase(SPEECH)
        assert channel._keys.empty() and channel._phrase is None

    asyncio.run(scenario())


def test_microphone_is_not_always_on_by_default():
    assert not VoiceConfig().wake
