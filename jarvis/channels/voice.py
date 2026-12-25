"""Голосовий режим: утримуйте клавіші, говоріть, відпустіть."""

import asyncio
import contextlib
import logging
import threading
from typing import Protocol

import numpy as np

from jarvis import windows
from jarvis.channels import console
from jarvis.channels.view import ConsoleView, State, View
from jarvis.config import VoiceConfig
from jarvis.core import Assistant
from jarvis.executor import Tool, ToolArgs
from jarvis.llm import LLMError
from jarvis.reminders import watch
from jarvis.speech.microphone import MicrophoneError
from jarvis.speech.stt import SAMPLE_RATE
from jarvis.store import Store

MIN_SECONDS = 0.3

log = logging.getLogger(__name__)


async def confirm(tool: Tool, args: ToolArgs) -> bool:
    """Кнопкою, а не голосом: «так» розпізнавання може почути помилково."""
    if windows.AVAILABLE:
        return await asyncio.to_thread(windows.ask, tool.confirmation(args))
    return await console.confirm(tool, args)


class Recorder(Protocol):
    def start(self) -> None: ...
    def stop(self) -> np.ndarray: ...


class Transcriber(Protocol):
    def transcribe(self, audio: np.ndarray) -> str: ...


class Speaker(Protocol):
    def speak(self, text: str, stop: threading.Event) -> None: ...


class VoiceChannel:
    def __init__(
        self,
        assistant: Assistant,
        microphone: Recorder,
        stt: Transcriber,
        tts: Speaker | None,
        view: View | None = None,
        config: VoiceConfig | None = None,
    ) -> None:
        self._config = config or VoiceConfig()
        self._assistant = assistant
        self._microphone = microphone
        self._stt = stt
        self._tts = tts
        self._view = view or ConsoleView()
        self.paused = False
        self._keys: asyncio.Queue[bool] = asyncio.Queue()
        self._stop_speaking = threading.Event()
        self._speech: asyncio.Task | None = None
        # Нагадування не звучить, поки користувач говорить або чекає на відповідь.
        self._turn = asyncio.Lock()

    def key_down(self) -> None:
        if self.paused:
            return
        # Натискання одразу перериває озвучення попередньої відповіді.
        self.stop_speaking()
        self._keys.put_nowait(True)

    def key_up(self) -> None:
        self._keys.put_nowait(False)

    def stop_speaking(self) -> None:
        self._stop_speaking.set()

    def new_conversation(self) -> None:
        self._assistant.new_conversation()

    async def run(self) -> None:
        while True:
            if await self._keys.get():
                async with self._turn:
                    await self.handle_press()

    async def announce(self, text: str) -> None:
        """Озвучує нагадування, щойно закінчиться поточна розмова."""
        async with self._turn:
            await self.wait_speech()
            self._start_speaking(text)

    async def handle_press(self) -> None:
        """Один оберт: запис, розпізнавання, відповідь, початок озвучення."""
        await self.wait_speech()
        audio = await self._record()
        if audio is None:
            return
        if len(audio) < MIN_SECONDS * SAMPLE_RATE:
            self._view.show(State.READY)
            return
        self._view.show(State.THINKING)
        text = await asyncio.to_thread(self._stt.transcribe, audio)
        if not text:
            self._view.show(State.READY, "Не розчув, спробуйте ще раз.")
            return
        self._view.show(State.THINKING, text)
        try:
            answer = await self._assistant.ask(text, "voice", confirm, spoken=True)
        except LLMError as error:
            answer = str(error)
        self._start_speaking(answer)

    def _start_speaking(self, text: str) -> None:
        self._view.show(State.SPEAKING, text)
        self._stop_speaking.clear()
        self._speech = asyncio.create_task(self._speak(text))

    async def _speak(self, text: str) -> None:
        try:
            # Без озвучення відповідь лише показуємо.
            if self._tts is not None:
                await asyncio.to_thread(self._tts.speak, text, self._stop_speaking)
        finally:
            self._view.show(State.READY)

    async def wait_speech(self) -> None:
        if self._speech is not None:
            try:
                await self._speech
            except Exception:
                log.exception("Не вдалося озвучити відповідь")
            self._speech = None

    async def _record(self) -> np.ndarray | None:
        try:
            self._microphone.start()
        except MicrophoneError as error:
            self._view.show(State.ERROR, f"Мікрофон недоступний: {error}")
            return None
        self._view.show(State.LISTENING)
        with contextlib.suppress(TimeoutError):
            # Запис завершує відпускання клавіш, а в режимі toggle друге натискання.
            finish = self._config.mode == "toggle"
            async with asyncio.timeout(self._config.max_seconds):
                while await self._keys.get() is not finish:
                    pass
        return self._microphone.stop()


async def run_voice(assistant: Assistant, config, store: Store, view: View | None = None) -> None:
    from jarvis.speech.hotkey import listen
    from jarvis.speech.microphone import Microphone
    from jarvis.speech.stt import SpeechToText
    from jarvis.speech.tts import TextToSpeech

    view = view or ConsoleView()
    view.show(State.LOADING, "Завантажую розпізнавання й голос...")
    preparing = (
        asyncio.create_task(console.prepare(assistant, spoken=True)) if config.llm.light else None
    )
    stt = await asyncio.to_thread(SpeechToText, config.stt, config.tts.pronounce)
    voice = config.voice
    tts = None
    if voice.speak:
        tts = await asyncio.to_thread(TextToSpeech, config.tts, voice.speakers)
    channel = VoiceChannel(assistant, Microphone(voice.microphone), stt, tts, view, voice)
    loop = asyncio.get_running_loop()
    hotkey = config.voice.hotkey
    listener = listen(
        hotkey,
        lambda: loop.call_soon_threadsafe(channel.key_down),
        lambda: loop.call_soon_threadsafe(channel.key_up),
    )
    shown = hotkey.replace("<", "").replace(">", "").title()
    if voice.mode == "toggle":
        how = f"Натисніть {shown}, говоріть, натисніть ще раз."
    else:
        how = f"Утримуйте {shown}, говоріть, відпустіть."
    if preparing is not None and not preparing.done():
        how += " Прості команди працюють одразу, а до розмови я ще кілька хвилин готуюся."
    view.started(channel, how)
    reminders = asyncio.create_task(watch(store, channel.announce))
    try:
        await channel.run()
    finally:
        reminders.cancel()
        if preparing is not None:
            preparing.cancel()
        listener.stop()
