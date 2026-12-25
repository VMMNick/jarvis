import asyncio
import threading

import numpy as np
import pytest

from jarvis.channels.voice import VoiceChannel
from jarvis.core import Assistant
from jarvis.executor import Executor
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.speech.hotkey import HoldDetector
from jarvis.speech.microphone import MicrophoneError
from jarvis.speech.stt import SAMPLE_RATE
from jarvis.speech.tts import speakable


class FakeMicrophone:
    def __init__(self, seconds):
        self.seconds = seconds

    def start(self):
        pass

    def stop(self):
        return np.zeros(int(self.seconds * SAMPLE_RATE), dtype=np.float32)


class FakeSTT:
    def __init__(self, text):
        self.text = text
        self.calls = 0

    def transcribe(self, audio):
        self.calls += 1
        return self.text


class FakeTTS:
    def __init__(self, block=False):
        self.spoken = []
        self.block = block
        self.interrupted = False
        self.started = threading.Event()

    def speak(self, text, stop):
        self.spoken.append(text)
        self.started.set()
        if self.block:
            self.interrupted = stop.wait(5)


def make(fake, seconds=1.0, text="що думаєш", tts=None):
    assistant = Assistant(LLM(fake.config), Executor([]), Memory(":memory:"), 6)
    stt, tts = FakeSTT(text), tts or FakeTTS()
    return VoiceChannel(assistant, FakeMicrophone(seconds), stt, tts), stt, tts


async def press_once(channel):
    channel.key_down()
    channel.key_up()
    assert await channel._keys.get() is True
    await channel.handle_press()


def test_phrase_is_answered_aloud(fake_ollama, capsys):
    channel, _, tts = make(fake_ollama)
    fake_ollama.say("Вітаю!")

    async def scenario():
        await press_once(channel)
        await channel.wait_speech()

    asyncio.run(scenario())
    assert tts.spoken == ["Вітаю!"]
    assert "озвучено" in fake_ollama.requests[0]["messages"][0]["content"]
    assert "Ви: що думаєш" in capsys.readouterr().out


@pytest.mark.parametrize(("seconds", "text", "stt_calls"), [(0.1, "що думаєш", 0), (1.0, "", 1)])
def test_short_press_and_silence_are_ignored(fake_ollama, seconds, text, stt_calls):
    channel, stt, tts = make(fake_ollama, seconds, text)
    asyncio.run(press_once(channel))
    assert stt.calls == stt_calls
    assert tts.spoken == [] and fake_ollama.requests == []


def test_new_press_interrupts_speech(fake_ollama):
    channel, _, tts = make(fake_ollama, tts=FakeTTS(block=True))
    fake_ollama.say("Довга відповідь")

    async def scenario():
        await press_once(channel)
        await asyncio.to_thread(tts.started.wait, 5)
        channel.key_down()
        await channel.wait_speech()

    asyncio.run(scenario())
    assert tts.interrupted


def test_ollama_error_is_spoken(fake_ollama):
    channel, _, tts = make(fake_ollama)

    async def scenario():
        await press_once(channel)
        await channel.wait_speech()

    asyncio.run(scenario())
    assert "Помилка Ollama" in tts.spoken[0]


def test_hold_detector():
    events = []
    detector = HoldDetector("abc", lambda: events.append("down"), lambda: events.append("up"))
    for key in "abxcc":  # стороння клавіша й автоповтор
        detector.press(key)
    detector.release("x")
    assert events == ["down"]
    detector.release("b")
    detector.release("a")
    assert events == ["down", "up"]
    detector.press("a")
    detector.press("b")
    assert events == ["down", "up", "down"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Вільно 4.8 ГБ, це 30%", "Вільно чотири і вісім десятих гігабайта, це тридцять відсотків"),
        (
            "https://www.GitHub.com відповів за 200 мс.",
            "гітхаб крапка ком відповів за двісті мілісекунд.",
        ),
        ("Температура 56 °C. Усе **добре**.", "Температура п'ятдесят шість градусів. Усе добре."),
        ("Google Chrome і Google", "гугл хром і гугл"),
        ("Програма Spotify", "Програма спотіфай"),
    ],
)
def test_speakable(text, expected):
    names = {"GitHub": "гітхаб", "com": "ком", "Google": "гугл", "Google Chrome": "гугл хром"}
    assert speakable(text, names) == expected


def test_reminder_waits_for_the_current_answer(fake_ollama):
    channel, _, tts = make(fake_ollama)
    fake_ollama.say("Вітаю!")

    async def scenario():
        turns = asyncio.create_task(channel.run())
        channel.key_down()
        channel.key_up()
        await asyncio.sleep(0)
        await channel.announce("Нагадую: чай.")
        await channel.wait_speech()
        turns.cancel()

    asyncio.run(scenario())
    assert tts.spoken == ["Вітаю!", "Нагадую: чай."]


def test_view_follows_the_conversation(fake_ollama):
    seen = []

    class FakeView:
        def show(self, state, text=""):
            seen.append((state.name, text))

    channel, _, _ = make(fake_ollama)
    channel._view = FakeView()
    fake_ollama.say("Вітаю!")

    async def scenario():
        await press_once(channel)
        await channel.wait_speech()

    asyncio.run(scenario())
    assert seen == [
        ("LISTENING", ""),
        ("THINKING", ""),
        ("THINKING", "що думаєш"),
        ("SPEAKING", "Вітаю!"),
        ("READY", ""),
    ]


def test_paused_channel_ignores_keys(fake_ollama):
    channel, _, _ = make(fake_ollama)
    channel.paused = True
    channel.key_down()
    channel.key_up()
    # Відпускання проходить і на паузі, щоб завершити вже розпочатий запис.
    assert channel._keys.get_nowait() is False and channel._keys.empty()


def test_microphone_error_stays_visible(fake_ollama):
    seen = []

    class FakeView:
        def show(self, state, text=""):
            seen.append((state.name, text))

    class BrokenMicrophone:
        def start(self):
            raise MicrophoneError("зайнятий")

    channel, _, _ = make(fake_ollama)
    channel._view, channel._microphone = FakeView(), BrokenMicrophone()
    asyncio.run(press_once(channel))
    assert seen == [("ERROR", "Мікрофон недоступний: зайнятий")]
